#!/usr/bin/env python3
"""DS 기록 적재기 — 데이터 스트림(DS)이 파일 · Redis 에 남기는 기록 3 · 4 · 5 · 6 을 PostgreSQL(mk2)에 쌓는다 (v1 · 261204).

늘 돈다(WSL systemd 서비스 ds-history — 임무 이력 서버처럼 WSL 이 켜지면 같이 뜬다).
DS 가 꺼져 있으면 새 기록이 없어 쉬고, DS 가 켜지면 몇 초마다 새로 생긴 것만 넣는다.
DS 의 파일 · Redis 는 읽기만 한다. DS 의 잠금 파일을 잡지 않는다 — DS 는 상태 파일을 임시 파일 → 이름 바꾸기로 쓰므로
읽는 쪽은 늘 온전한 파일을 본다. nav_audit.jsonl 은 덧붙이기만 하므로 줄바꿈으로 끝난 줄까지만 읽는다.

읽는 곳 → 표 (표 정의 · 설명은 ds_history_schema_v1.sql)
  Redis orchestration_stream (orch/1)      → ds_orch_events      항목마다 한 줄, event_id 로 겹침을 거른다
  Redis node_resource_stream (node/1)      → ds_node_events      항목마다 한 줄, 항목 번호로 겹침을 거른다
  state/orchestrator_state.json            → ds_orch_requests · ds_orch_units   바뀐 것만 덮어쓴다
  state/resource_memory.json               → ds_resource_nodes · ds_resource_combos   바뀐 것만 덮어쓴다
  state/nav_audit.jsonl                    → ds_nav_events       새 줄만, 줄 내용 해시로 겹침을 거른다
  state/tasks/<id>/task.json · log.txt     → ds_tasks            바뀐 것만 덮어쓴다 (로그는 마지막 40줄)
  어디까지 읽었나                           → ds_ingest_marks     (다시 시작해도 이어 읽는다)

환경변수
  MK2_TSDB_HOST / _PORT / _DB / _USER / _PASSWORD   임무 이력 서버와 같은 값 — ~/mission_history/mission-history.env
  DS_STATE_DIR     DS 상태 폴더 (기본 ~/data_stream/state)
  DS_REDIS_URL     DS Redis (기본 redis://127.0.0.1:6380/0)
  DSH_POLL_S       몇 초마다 볼지 (기본 5)
  DSH_ENV_FILES    손으로 돌릴 때 먼저 읽을 환경 파일 (콜론으로 나눔. 기본 ~/mission_history/mission-history.env:~/ds_history/ds-history.env)
                   — 이미 있는 환경변수(systemd 가 넣은 것)는 덮지 않는다

실행
  python ds_history_ingester.py           계속 돈다 (systemd)
  python ds_history_ingester.py --once    한 번만 읽고 끝 (시험)
로그는 표준 출력(systemd 면 journalctl -u ds-history -f). 넣은 것은 1분에 한 줄로 모아 적고(DS 가 도는 동안 몇 초마다
적지 않게), 같은 오류는 바뀔 때만 한 줄 남긴다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

import psycopg
import redis
from psycopg.types.json import Jsonb

LOG = logging.getLogger("ds-history")

ORCH_STREAM = "orchestration_stream"
NODE_STREAM = "node_resource_stream"
#: 스트림 항목 안에서 JSON 글자로 들어 있는 칸 — doc 에는 풀어서 넣는다 (못 풀면 글자 그대로)
JSON_FIELDS = {ORCH_STREAM: ("request", "plan", "detail"), NODE_STREAM: ("gpu", "baseline")}
BATCH = 500                       # 스트림을 한 번에 읽는 항목 수
NAV_READ_MAX = 8 * 1024 * 1024    # nav_audit.jsonl 을 한 번에 읽는 최대 바이트 (넘으면 다음 차례에 이어서)
LOG_TAIL_LINES = 40               # 작업 로그 꼬리 줄 수 (ds_resources/tasks.py TAIL_LOG 와 같다)
LOG_TAIL_BYTES = 64 * 1024
LOG_EVERY_S = 60.0                # 넣은 수를 모아 적는 간격


# ---------------------------------------------------------------- 도우미
def load_env_files(spec: str) -> None:
    """KEY=VALUE 줄을 읽어 없는 환경변수만 채운다 (# 줄 · 빈 줄은 건너뛴다)."""
    for raw in (spec or "").split(":"):
        if not raw.strip():
            continue
        p = Path(raw.strip()).expanduser()
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


def parse_ts(v):
    """ISO 시각 글자 → datetime (시간대가 없거나 못 읽으면 None)."""
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    return d if d.tzinfo is not None else None


def empty_none(v):
    return None if v in (None, "") else v


def clean(v):
    """PostgreSQL 이 받지 않는 NUL 글자를 뺀다 (JSONB · TEXT 모두)."""
    if isinstance(v, str):
        return v.replace("\x00", "")
    if isinstance(v, dict):
        return {clean(k): clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [clean(x) for x in v]
    return v


def stream_doc(stream: str, fields: dict) -> dict:
    doc = dict(fields)
    for k in JSON_FIELDS.get(stream, ()):
        if isinstance(doc.get(k), str):
            try:
                doc[k] = json.loads(doc[k])
            except ValueError:
                pass
    return clean(doc)


def id_tuple(rid: str):
    try:
        a, b = rid.split("-", 1)
        return int(a), int(b)
    except (ValueError, AttributeError):
        return (0, 0)


def file_key(p: Path):
    """바뀌었나를 볼 열쇠 — (수정 시각 ns, 크기). 없으면 None."""
    try:
        st = p.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def log_tail(p: Path) -> str | None:
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL_BYTES))
            data = f.read()
    except OSError:
        return None
    lines = data.decode("utf-8", "replace").splitlines()
    if size > LOG_TAIL_BYTES and lines:
        lines = lines[1:]                       # 잘린 첫 줄은 버린다
    return clean("\n".join(lines[-LOG_TAIL_LINES:]))


# ---------------------------------------------------------------- 적재기
class Ingester:
    def __init__(self, state_dir: Path, redis_url: str):
        self.state_dir = state_dir
        self.redis_url = redis_url
        self.conn = None
        self.r = None
        self.seen = {}                          # 파일 → 마지막으로 넣은 때의 열쇠
        self.errors = {}                        # 단계 → 마지막 오류 글 (같은 오류를 되풀이해 적지 않는다)
        self.added = {}                         # 아직 적지 않은 넣은 수
        self.last_log = time.monotonic()

    # ---- 접속
    def db(self):
        if self.conn is None or self.conn.closed:
            self.conn = psycopg.connect(
                host=os.environ.get("MK2_TSDB_HOST", "127.0.0.1"),
                port=int(os.environ.get("MK2_TSDB_PORT", "5432")),
                dbname=os.environ.get("MK2_TSDB_DB", "mk2"),
                user=os.environ.get("MK2_TSDB_USER", "mk2_app"),
                password=os.environ.get("MK2_TSDB_PASSWORD", ""),
                connect_timeout=5, application_name="ds-history")
            self.seen.clear()                   # 다시 붙으면 파일은 한 번 다시 맞춘다 (바뀐 것만 덮어쓰므로 해가 없다)
        return self.conn

    def rds(self):
        if self.r is None:
            self.r = redis.Redis.from_url(self.redis_url, decode_responses=True, socket_timeout=5, socket_connect_timeout=5)
        return self.r

    def close(self):
        try:
            if self.conn is not None:
                self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ---- 읽은 자리
    @staticmethod
    def mark_get(cur, source):
        cur.execute("SELECT position FROM ds_ingest_marks WHERE source = %s", (source,))
        row = cur.fetchone()
        return row[0] if row else None

    @staticmethod
    def mark_set(cur, source, position):
        cur.execute("INSERT INTO ds_ingest_marks (source, position) VALUES (%s, %s) "
                    "ON CONFLICT (source) DO UPDATE SET position = EXCLUDED.position, updated_at = now()",
                    (source, position))

    def row(self, cur, sql, params, what):
        """한 줄 넣기 — 그 줄만 틀렸으면(형식 오류 등) 그 줄만 건너뛰고 나머지는 넣는다. 넣었으면 1."""
        try:
            with self.conn.transaction():
                cur.execute(sql, params)
                return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        except (psycopg.DataError, psycopg.IntegrityError) as e:
            LOG.warning("건너뜀 (%s): %s", what, str(e).splitlines()[0])
            return 0

    # ---- 한 차례
    def run_once(self) -> dict:
        counts = {}
        for name, step in (("redis", self.streams), ("orch_state", self.orch_state), ("memory", self.memory),
                           ("nav", self.nav), ("tasks", self.tasks)):
            try:
                for k, v in (step() or {}).items():
                    counts[k] = counts.get(k, 0) + v
                if self.errors.pop(name, None) is not None:
                    LOG.info("회복: %s", name)
            except psycopg.Error as e:
                self._error(name, "DB: %s" % str(e).splitlines()[0] if str(e) else type(e).__name__)
                try:
                    if self.conn is not None:
                        self.conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                if self.conn is not None and (self.conn.closed or self.conn.broken):
                    self.conn = None
            except redis.RedisError as e:
                self._error(name, "Redis(%s): %s" % (self.redis_url, e))
                self.r = None
            except Exception as e:  # noqa: BLE001 — 한 단계가 틀려도 다른 단계는 돈다
                self._error(name, "%s: %s" % (type(e).__name__, e))
                try:
                    if self.conn is not None:
                        self.conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
        for k, v in counts.items():
            if v:
                self.added[k] = self.added.get(k, 0) + v
        return counts

    def flush_log(self, force=False):
        """모아 둔 넣은 수를 한 줄로 적는다 — LOG_EVERY_S 마다 (force 면 바로)."""
        if not force and time.monotonic() - self.last_log < LOG_EVERY_S:
            return
        self.last_log = time.monotonic()
        if self.added:
            LOG.info("넣음: %s", " · ".join("%s %d" % kv for kv in sorted(self.added.items())))
            self.added = {}

    def _error(self, name, text):
        if self.errors.get(name) != text:
            LOG.warning("%s — %s (다음 차례에 다시 한다)", name, text)
            self.errors[name] = text

    # ---- 3 · 4 스트림
    def streams(self):
        r = self.rds()
        conn = self.db()
        out = {}
        with conn.cursor() as cur:
            for stream in (ORCH_STREAM, NODE_STREAM):
                source = "redis:" + stream
                last = self.mark_get(cur, source) or "0-0"
                # Redis 는 저장을 꺼 두어 다시 시작하면 비고, 번호는 시각으로 다시 매겨진다.
                # 스트림의 마지막 번호가 읽은 자리보다 작으면 다시 시작한 것으로 보고 처음부터 읽는다(겹침은 열쇠가 거른다).
                try:
                    info = r.xinfo_stream(stream)
                    lg = info.get("last-generated-id") or info.get("last_generated_id")
                    if lg and id_tuple(lg) < id_tuple(last):
                        LOG.info("%s: Redis 가 다시 시작된 것으로 보고 처음부터 읽는다 (읽은 자리 %s > 마지막 %s)", stream, last, lg)
                        last = "0-0"
                except redis.ResponseError:
                    pass                        # 스트림이 아직 없다 (DS 를 한 번도 안 켬)
                n = 0
                while True:
                    res = r.xread({stream: last}, count=BATCH)
                    if not res:
                        break
                    entries = res[0][1]
                    for rid, fields in entries:
                        n += self.put_stream(cur, stream, rid, fields)
                    last = entries[-1][0]
                    self.mark_set(cur, source, last)
                    conn.commit()
                    if len(entries) < BATCH:
                        break
                conn.commit()
                out[stream] = n
        return {"orch_events": out.get(ORCH_STREAM, 0), "node_events": out.get(NODE_STREAM, 0)}

    def put_stream(self, cur, stream, rid, fields):
        doc = stream_doc(stream, fields)
        if stream == ORCH_STREAM:
            return self.row(cur,
                            "INSERT INTO ds_orch_events (event_id, event, request_id, execution_id, mode, code, function_name, "
                            "ts, redis_id, doc) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
                            (doc.get("event_id") or "redis:" + rid, doc.get("event") or "", doc.get("request_id") or "",
                             empty_none(doc.get("execution_id")), empty_none(doc.get("mode")), empty_none(doc.get("code")),
                             empty_none(doc.get("function")), parse_ts(doc.get("ts")), rid, Jsonb(doc)),
                            "orch " + rid)
        return self.row(cur,
                        "INSERT INTO ds_node_events (redis_id, node, change, role, source, ts, doc) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (redis_id) DO NOTHING",
                        (rid, doc.get("node") or "", doc.get("change") or "", empty_none(doc.get("role")),
                         empty_none(doc.get("source")), parse_ts(doc.get("ts")), Jsonb(doc)),
                        "node " + rid)

    # ---- 파일 공통
    def changed(self, *paths):
        key = tuple(file_key(p) for p in paths)
        return key if self.seen.get(paths) != key else None

    def read_json(self, p: Path):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    # ---- 3 실행 이력 (요청 · 실행 단위)
    def orch_state(self):
        p = self.state_dir / "orchestrator_state.json"
        key = self.changed(p)
        if key is None or key[0] is None:
            return {}
        data = self.read_json(p)
        if not isinstance(data, dict):
            return {}
        conn = self.db()
        nr = nu = 0
        with conn.cursor() as cur:
            for rid, rec in sorted((data.get("requests") or {}).items()):
                rec = clean(rec if isinstance(rec, dict) else {"value": rec})
                nr += self.row(cur,
                               "INSERT INTO ds_orch_requests (request_id, status, execution_id, mode, doc) VALUES (%s, %s, %s, %s, %s) "
                               "ON CONFLICT (request_id) DO UPDATE SET status = EXCLUDED.status, execution_id = EXCLUDED.execution_id, "
                               "mode = EXCLUDED.mode, doc = EXCLUDED.doc, updated_at = now() "
                               "WHERE ds_orch_requests.doc IS DISTINCT FROM EXCLUDED.doc",
                               (rid, empty_none(rec.get("status")), empty_none(rec.get("execution_id")),
                                empty_none(rec.get("mode")), Jsonb(rec)), "request " + rid)
            for uid, rec in sorted((data.get("units") or {}).items()):
                rec = clean(rec if isinstance(rec, dict) else {"value": rec})
                nu += self.row(cur,
                               "INSERT INTO ds_orch_units (unit_id, kind, status, request_id, execution_id, node, doc) "
                               "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                               "ON CONFLICT (unit_id) DO UPDATE SET kind = EXCLUDED.kind, status = EXCLUDED.status, "
                               "request_id = EXCLUDED.request_id, execution_id = EXCLUDED.execution_id, node = EXCLUDED.node, "
                               "doc = EXCLUDED.doc, updated_at = now() WHERE ds_orch_units.doc IS DISTINCT FROM EXCLUDED.doc",
                               (uid, empty_none(rec.get("kind")), empty_none(rec.get("status")), empty_none(rec.get("request_id")),
                                empty_none(rec.get("execution_id")), empty_none(rec.get("node")), Jsonb(rec)), "unit " + uid)
        conn.commit()
        self.seen[(p,)] = key
        return {"orch_requests": nr, "orch_units": nu}

    # ---- 4 자원 기억 (지금 값)
    def memory(self):
        p = self.state_dir / "resource_memory.json"
        key = self.changed(p)
        if key is None or key[0] is None:
            return {}
        data = self.read_json(p)
        if not isinstance(data, dict):
            return {}
        conn = self.db()
        nn = nc = 0
        with conn.cursor() as cur:
            for name, rec in sorted((data.get("nodes") or {}).items()):
                nn += self.row(cur,
                               "INSERT INTO ds_resource_nodes (node, doc) VALUES (%s, %s) "
                               "ON CONFLICT (node) DO UPDATE SET doc = EXCLUDED.doc, updated_at = now() "
                               "WHERE ds_resource_nodes.doc IS DISTINCT FROM EXCLUDED.doc",
                               (name, Jsonb(clean(rec))), "node " + name)
            for ck, rec in sorted((data.get("combos") or {}).items()):
                nc += self.row(cur,
                               "INSERT INTO ds_resource_combos (combo_key, kind, doc) VALUES (%s, %s, %s) "
                               "ON CONFLICT (combo_key) DO UPDATE SET kind = EXCLUDED.kind, doc = EXCLUDED.doc, updated_at = now() "
                               "WHERE ds_resource_combos.doc IS DISTINCT FROM EXCLUDED.doc",
                               (ck, ck.split("|", 1)[0], Jsonb(clean(rec))), "combo " + ck)
        conn.commit()
        self.seen[(p,)] = key
        return {"resource_nodes": nn, "resource_combos": nc}

    # ---- 5 이동 감사
    def nav(self):
        p = self.state_dir / "nav_audit.jsonl"
        try:
            st = p.stat()
        except FileNotFoundError:
            return {}
        conn = self.db()
        n = 0
        with conn.cursor() as cur:
            source = "file:nav_audit.jsonl"
            pos = self.mark_get(cur, source) or ""
            inode, offset = st.st_ino, 0
            if ":" in pos:
                a, b = pos.split(":", 1)
                if a == str(inode) and b.isdigit() and int(b) <= st.st_size:
                    offset = int(b)                 # 같은 파일이고 줄지 않았으면 이어서 (아니면 처음부터 — 해시가 겹침을 거른다)
            if offset >= st.st_size:
                conn.commit()
                return {}
            with open(p, "rb") as f:
                f.seek(offset)
                chunk = f.read(min(st.st_size - offset, NAV_READ_MAX))
            end = chunk.rfind(b"\n")
            if end < 0:
                conn.commit()
                return {}                           # 아직 줄바꿈으로 끝난 줄이 없다
            for line in chunk[:end + 1].split(b"\n"):
                line = line.rstrip(b"\r")
                if not line.strip():
                    continue
                h = hashlib.sha256(line).hexdigest()
                text = line.decode("utf-8", "replace")
                try:
                    rec = json.loads(text)
                    if not isinstance(rec, dict):
                        rec = {"value": rec}
                except ValueError:
                    rec = {"_raw": text}
                rec = clean(rec)
                n += self.row(cur,
                              "INSERT INTO ds_nav_events (line_hash, robot, event, plan_id, source, status, ts, doc) "
                              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (line_hash) DO NOTHING",
                              (h, empty_none(rec.get("robot")), empty_none(rec.get("event")), empty_none(rec.get("plan_id")),
                               empty_none(rec.get("source")), empty_none(rec.get("status")), parse_ts(rec.get("ts")), Jsonb(rec)),
                              "nav " + h[:12])
            self.mark_set(cur, source, "%d:%d" % (inode, offset + end + 1))
        conn.commit()
        return {"nav_events": n}

    # ---- 6 작업 센터
    def tasks(self):
        d = self.state_dir / "tasks"
        if not d.is_dir():
            return {}
        conn = None
        n = 0
        for sub in sorted(d.iterdir()):
            tj, lg = sub / "task.json", sub / "log.txt"
            if not sub.is_dir():
                continue
            key = self.changed(tj, lg)
            if key is None or key[0] is None:
                continue
            try:
                rec = self.read_json(tj)
            except ValueError:
                continue                            # 쓰는 중 — 다음 차례에
            if not isinstance(rec, dict):
                continue
            rec = clean(rec)
            tid = str(rec.get("id") or sub.name)
            rc = rec.get("rc")
            conn = conn or self.db()
            with conn.cursor() as cur:
                n += self.row(cur,
                              "INSERT INTO ds_tasks (task_id, kind, title, status, rc, created, started, ended, doc, log_tail) "
                              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                              "ON CONFLICT (task_id) DO UPDATE SET kind = EXCLUDED.kind, title = EXCLUDED.title, "
                              "status = EXCLUDED.status, rc = EXCLUDED.rc, created = EXCLUDED.created, started = EXCLUDED.started, "
                              "ended = EXCLUDED.ended, doc = EXCLUDED.doc, log_tail = EXCLUDED.log_tail, updated_at = now() "
                              "WHERE ds_tasks.doc IS DISTINCT FROM EXCLUDED.doc OR ds_tasks.log_tail IS DISTINCT FROM EXCLUDED.log_tail",
                              (tid, empty_none(rec.get("kind")), empty_none(rec.get("title")), empty_none(rec.get("status")),
                               rc if isinstance(rc, int) and not isinstance(rc, bool) else None,
                               parse_ts(rec.get("created")), parse_ts(rec.get("started")), parse_ts(rec.get("ended")),
                               Jsonb(rec), log_tail(lg)), "task " + tid)
            conn.commit()
            self.seen[(tj, lg)] = key
        return {"tasks": n}


# ---------------------------------------------------------------- 실행
def main(argv=None):
    ap = argparse.ArgumentParser(description="DS 기록 적재기 — DS 기록 3 · 4 · 5 · 6 을 PostgreSQL(mk2)에 쌓는다")
    ap.add_argument("--once", action="store_true", help="한 번만 읽고 끝낸다 (시험)")
    args = ap.parse_args(argv)

    load_env_files(os.environ.get("DSH_ENV_FILES", "~/mission_history/mission-history.env:~/ds_history/ds-history.env"))
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    state_dir = Path(os.environ.get("DS_STATE_DIR", "~/data_stream/state")).expanduser()
    redis_url = os.environ.get("DS_REDIS_URL", "redis://127.0.0.1:6380/0")
    poll = max(1.0, float(os.environ.get("DSH_POLL_S", "5")))
    if not os.environ.get("MK2_TSDB_PASSWORD"):
        LOG.warning("MK2_TSDB_PASSWORD 가 비어 있다 — ~/mission_history/mission-history.env 를 확인한다")
    LOG.info("시작: DS 상태 폴더 %s · Redis %s · DB %s@%s:%s/%s · %g초마다", state_dir, redis_url,
             os.environ.get("MK2_TSDB_USER", "mk2_app"), os.environ.get("MK2_TSDB_HOST", "127.0.0.1"),
             os.environ.get("MK2_TSDB_PORT", "5432"), os.environ.get("MK2_TSDB_DB", "mk2"), poll)
    if not state_dir.is_dir():
        LOG.info("DS 상태 폴더가 아직 없다 — DS 를 한 번 돌리면 생긴다(그때부터 읽는다)")

    stop = {"now": False}

    def on_signal(signum, frame):  # noqa: ARG001
        stop["now"] = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    ing = Ingester(state_dir, redis_url)
    try:
        while not stop["now"]:
            ing.run_once()
            ing.flush_log(force=args.once)
            if args.once:
                break
            t_end = time.monotonic() + poll
            while not stop["now"] and time.monotonic() < t_end:
                time.sleep(0.2)
    finally:
        ing.flush_log(force=True)
        ing.close()
        LOG.info("멈춤")
    return 0


if __name__ == "__main__":
    sys.exit(main())
