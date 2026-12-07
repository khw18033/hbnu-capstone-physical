"""사람 · 로봇 궤적 기록 (익명) — 시뮬레이션 agent 학습(5단계)의 재료.

입력 (새 탐지를 돌리지 않는다 — 이미 지도 좌표로 바뀐 것만):
  - 비전 추적 → labels.py Labeler.trails {(소스, 추적 번호): {"name", "pts": [(ts, xyz)]}}
  - 장면 물체(scene_objects.py) 중 스스로 움직이는 것(상태 "이동 물체") · 사람(cls person)
  - 로봇 위치 특정(localize.py robot_pose) — 로봇은 이름 그대로
관측 하나 = observe(source, local_id, t, xy, cls, err). 같은 대상을 여러 소스가 보거나 추적 번호가 바뀌어도
위치 · 속도로 한 궤적에 잇는다 (GATE_M + 속도 × 시간, 같은 종류만).

익명 (2026-12-07 사용자 결정):
  - 사진 · 외모 · 얼굴은 남기지 않는다. 위치 · 움직임만.
  - 사람 · 물체 번호는 실행마다 새로 (run 접두어가 무작위) — 다른 실행 · 날짜끼리 같은 사람으로 이어지지 않는다.
  - 개인별 궤적 파일은 RETENTION_DAYS(30)일 뒤 지운다. 모아 본 통계(stats.json)는 계속 남긴다. 로봇 궤적은 지우지 않는다.

파일 (맵 폴더 maps/<zone>/<map_id>/tracks/, 판(work · versions) 밖):
  people_<YYYYMMDD_HHMM>_<run>.jsonl   궤적 한 줄 (사람 · 스스로 움직이는 물체) — 30일 뒤 삭제
  robots_<YYYYMMDD_HHMM>_<run>.jsonl   로봇 궤적 한 줄 — 보관
  stats.json                           누적 통계: 머문 시간 열지도(0.25 m) · 드나드는 칸(0.5 m) · 속도 분포 · 시간대별 수
궤적 줄: {"schema":"twin_track/1","tid","cls","kind":"person|object|robot","t0"(초, epoch),"t1","n",
         "pts":[[t-t0, x, y], …] (5 Hz 이하, 0.1 s · 1 cm),"len_m","speed_med","err_med","sources":[…],"flags":[…]}
flags: "jump"(사람이 걸을 수 없는 속도로 건너뜀 — 그 자리에서 궤적을 끊음), "short"(쓰지 않은 짧은 궤적은 통계에만)
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import uuid

import numpy as np

RETENTION_DAYS = 30
GATE_M = 0.8            # 이어 붙이기 기본 거리
GATE_V = 1.8            # + 이 속도 × 시간 (빠른 걸음)
LINK_S = 3.0            # 이만큼 안 보이면 닫는다 — 관측 간격이 긴 궤적은 간격 × LINK_K (최대 LINK_MAX_S)
LINK_K = 2.5            # (360 깊이는 2~5 초에 한 장: 체육관 캐시 5 초 · 실시간 2.7 초)
LINK_MAX_S = 20.0
GATE_MAX = 2.5          # 이어 붙이기 거리 상한 (간격이 길어도 남의 궤적을 가로채지 않게)
MAX_SPEED = {"person": 3.0, "object": 3.0, "robot": 3.5}   # 넘으면 jump (깊이 잡음 · 잘못 이음)
MIN_DUR_S = 2.0         # 이보다 짧거나
MIN_PTS = 4             # 점이 이보다 적으면 궤적 파일에 쓰지 않는다 (통계엔 넣지 않음)
SAMPLE_S = 0.2          # 5 Hz 로 솎는다
HEAT_M = 0.25           # 머문 시간 열지도 칸
GATE_CELL_M = 0.5       # 드나드는 칸
STILL_MPS = 0.2         # 이보다 느리면 머묾
SPEED_BINS = np.round(np.arange(0.0, 3.01, 0.1), 2)


def horizon(tr):
    """이 궤적을 닫기까지 기다릴 시간 — 관측 간격(중앙값) × LINK_K, LINK_S ~ LINK_MAX_S"""
    t = tr["t"]
    if len(t) < 2:
        return 6.0                                   # 점 하나뿐 — 다음 관측을 조금 더 기다린다
    return max(LINK_S, min(LINK_MAX_S, LINK_K * float(np.median(np.diff(t[-6:])))))


def kind_of(cls):
    c = (cls or "").lower()
    if c == "person":
        return "person"
    if c in ("robot", "go1", "ep", "a2") or c.startswith("robot"):
        return "robot"
    return "object"


def _cell(xy, m):
    return "%d,%d" % (math.floor(xy[0] / m), math.floor(xy[1] / m))


class TrackRecorder:
    def __init__(self, map_dir, *, retention_days=RETENTION_DAYS, log=print, now=None):
        self.dir = os.path.join(str(map_dir), "tracks")
        os.makedirs(self.dir, exist_ok=True)
        self.log = log
        self.run = uuid.uuid4().hex[:6]
        self.n = 0
        self.live = {}            # tid → 궤적
        self.alias = {}           # (source, local_id) → tid
        self.files = {}
        self.stats_path = os.path.join(self.dir, "stats.json")
        self.stats = self._load_stats()
        self.counts = {"obs": 0, "tracks": 0, "short": 0, "jump": 0, "merged": 0, "purged": 0}
        self.counts["purged"] = purge(self.dir, retention_days, now=now)
        if self.counts["purged"]:
            log("궤적: %d일 지난 사람 궤적 파일 %d개 지움" % (retention_days, self.counts["purged"]))

    # ------------------------------------------------------------ 관측
    def observe(self, source, local_id, t, xy, cls=None, err=None):
        """관측 하나 → tid. 로봇은 local_id(이름)가 곧 tid"""
        t = float(t)
        xy = np.asarray(xy, float)[:2]
        if not np.isfinite(xy).all():
            return None
        kind = kind_of(cls)
        self.counts["obs"] += 1
        self.close_stale(t)
        if kind == "robot":
            tid = str(local_id)
        else:
            tid = self.alias.get((source, local_id))
            if tid is not None and tid not in self.live:
                tid = None
            if tid is None:
                tid = self._match(kind, t, xy)
                if tid is None:
                    self.n += 1
                    tid = "%s-%d" % (self.run, self.n)
                else:
                    self.counts["merged"] += 1
            self.alias[(source, local_id)] = tid
        tr = self.live.get(tid)
        if tr is not None:
            dt = t - tr["t"][-1]
            tr["sources"].add(str(source))
            if dt <= 0:
                return tid                                   # 같은 시각 · 거꾸로 — 버림
            if dt < SAMPLE_S * 0.9:                         # 5 Hz 로 솎음 (0.2 s 간격 관측의 반올림 여유)
                return tid
            sp = float(np.hypot(*(xy - tr["xy"][-1]))) / dt
            if sp > MAX_SPEED[kind]:                         # 건너뜀 — 끊고 새로 (사람이면 새 번호)
                self.counts["jump"] += 1
                tr["flags"].add("jump")
                self._close(tid)
                if kind != "robot":
                    self.n += 1
                    tid = "%s-%d" % (self.run, self.n)
                    self.alias[(source, local_id)] = tid
                tr = None
        if tr is None:
            tr = self.live[tid] = {"tid": tid, "cls": cls, "kind": kind, "t": [], "xy": [], "err": [],
                                   "sources": set(), "flags": set()}
        tr["t"].append(t)
        tr["xy"].append(xy)
        tr["err"].append(np.nan if err is None else float(err))
        tr["sources"].add(str(source))
        if cls and kind_of(cls) == kind:
            tr["cls"] = cls
        return tid

    def _match(self, kind, t, xy):
        best, bd = None, None
        for tid, tr in self.live.items():
            if tr["kind"] != kind:
                continue
            dt = t - tr["t"][-1]
            if dt < 0 or dt > horizon(tr):
                continue
            v = self._vel(tr)
            pred = tr["xy"][-1] + v * dt
            d = float(np.hypot(*(xy - pred)))
            if d <= min(GATE_M + GATE_V * dt, GATE_MAX) and (bd is None or d < bd):
                best, bd = tid, d
        return best

    @staticmethod
    def _vel(tr):
        if len(tr["t"]) < 2:
            return np.zeros(2)
        k = max(0, len(tr["t"]) - 4)
        dt = tr["t"][-1] - tr["t"][k]
        return (tr["xy"][-1] - tr["xy"][k]) / dt if dt > 1e-3 else np.zeros(2)

    # ------------------------------------------------------------ 닫기 · 쓰기
    def close_stale(self, now):
        for tid in [k for k, tr in self.live.items() if now - tr["t"][-1] > horizon(tr)]:
            self._close(tid)

    def close_all(self):
        for tid in list(self.live):
            self._close(tid)
        self._save_stats()

    def _close(self, tid):
        tr = self.live.pop(tid, None)
        if tr is None:
            return
        for k in [k for k, v in self.alias.items() if v == tid]:
            del self.alias[k]
        T = np.asarray(tr["t"])
        P = np.asarray(tr["xy"])
        if len(T) < MIN_PTS or T[-1] - T[0] < MIN_DUR_S:
            self.counts["short"] += 1
            return
        rec = record(tr)
        self._add_stats(rec)
        name = "robots" if tr["kind"] == "robot" else "people"
        f = self.files.get(name)
        if f is None:
            path = os.path.join(self.dir, "%s_%s_%s.jsonl" % (name, time.strftime("%Y%m%d_%H%M", time.localtime(T[0])),
                                                               self.run))
            f = self.files[name] = open(path, "a", encoding="utf-8")
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        self.counts["tracks"] += 1
        if self.counts["tracks"] % 20 == 0:
            self._save_stats()
        del P

    def close(self):
        self.close_all()
        for f in self.files.values():
            f.close()
        self.files = {}

    # ------------------------------------------------------------ 통계 (익명 누적)
    def _load_stats(self):
        try:
            with open(self.stats_path, encoding="utf-8") as f:
                s = json.load(f)
            if s.get("schema") == "twin_track_stats/1":
                return s
        except (OSError, ValueError):
            pass
        return {"schema": "twin_track_stats/1", "heat_m": HEAT_M, "gate_m": GATE_CELL_M, "kinds": {}}

    def _add_stats(self, rec):
        k = self.stats["kinds"].setdefault(rec["kind"], {
            "tracks": 0, "seconds": 0.0, "len_m": 0.0, "dwell": {}, "occupy": {}, "enter": {}, "exit": {},
            "speed_hist": [0] * (len(SPEED_BINS)), "hour": [0] * 24})
        pts = np.asarray(rec["pts"], float)
        k["tracks"] += 1
        k["seconds"] = round(k["seconds"] + rec["t1"] - rec["t0"], 1)
        k["len_m"] = round(k["len_m"] + rec["len_m"], 2)
        k["hour"][time.localtime(rec["t0"]).tm_hour] += 1
        for key, xy in (("enter", pts[0, 1:]), ("exit", pts[-1, 1:])):
            c = _cell(xy, GATE_CELL_M)
            k[key][c] = k[key].get(c, 0) + 1
        dt = np.diff(pts[:, 0])
        sp = np.hypot(*np.diff(pts[:, 1:], axis=0).T) / np.maximum(dt, 1e-3)
        for d, s, xy in zip(dt, sp, pts[1:, 1:]):
            c = _cell(xy, HEAT_M)
            k["occupy"][c] = round(k["occupy"].get(c, 0.0) + float(d), 1)
            if s < STILL_MPS:
                k["dwell"][c] = round(k["dwell"].get(c, 0.0) + float(d), 1)
            k["speed_hist"][min(int(s / 0.1), len(SPEED_BINS) - 1)] += 1

    def _save_stats(self):
        tmp = self.stats_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.stats, f, ensure_ascii=False)
        os.replace(tmp, self.stats_path)


def record(tr):
    """열린 궤적 → 궤적 줄 dict"""
    T = np.asarray(tr["t"], float)
    P = np.asarray(tr["xy"], float)
    seg = np.hypot(*np.diff(P, axis=0).T) if len(P) > 1 else np.zeros(0)
    dt = np.diff(T)
    sp = seg / np.maximum(dt, 1e-3) if len(seg) else np.zeros(0)
    err = np.asarray(tr["err"], float)
    return {"schema": "twin_track/1", "tid": tr["tid"], "cls": tr["cls"], "kind": tr["kind"],
            "t0": round(float(T[0]), 2), "t1": round(float(T[-1]), 2), "n": int(len(T)),
            "pts": [[round(float(t - T[0]), 1), round(float(x), 2), round(float(y), 2)] for t, (x, y) in zip(T, P)],
            "len_m": round(float(seg.sum()), 2), "speed_med": round(float(np.median(sp)), 2) if len(sp) else 0.0,
            "err_med": round(float(np.nanmedian(err)), 2) if np.isfinite(err).any() else None,
            "sources": sorted(tr["sources"]), "flags": sorted(tr["flags"])}


_DATE = re.compile(r"^people_(\d{8})_\d{4}_[0-9a-f]+\.jsonl$")


def purge(tracks_dir, retention_days=RETENTION_DAYS, now=None):
    """retention_days 일 지난 사람 궤적 파일을 지운다 (파일 이름의 날짜로) → 지운 수. 로봇 · 통계는 그대로"""
    if not os.path.isdir(tracks_dir) or retention_days is None or retention_days <= 0:
        return 0
    now = time.time() if now is None else now
    cut = time.strftime("%Y%m%d", time.localtime(now - retention_days * 86400))
    n = 0
    for f in os.listdir(tracks_dir):
        m = _DATE.match(f)
        if m and m.group(1) < cut:
            os.remove(os.path.join(tracks_dir, f))
            n += 1
    return n


def load(map_dir, kinds=None):
    """맵 폴더의 궤적 줄 전부 → 목록 (5단계 학습 입력)"""
    d = os.path.join(str(map_dir), "tracks")
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not f.endswith(".jsonl"):
            continue
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if kinds is None or r.get("kind") in kinds:
                    out.append(r)
    return out


class Feeds:
    """러너의 세 출처 → TrackRecorder.observe (같은 점을 두 번 넣지 않게 마지막 시각을 기억한다).
    err_of(source, xy) → 예상 수평 오차(m) 또는 None"""

    def __init__(self, rec, err_of=None):
        self.rec, self.err_of = rec, err_of or (lambda s, xy: None)
        self.seen = {}

    def labeler(self, lab):
        """비전 추적 궤적 (사람만 — 로봇은 위치 특정이, 가만히 있는 물체는 궤적이 아니다)"""
        for (src, tid), t in list(getattr(lab, "trails", {}).items()):
            if kind_of(t.get("name")) != "person":
                continue
            last = self.seen.get(("lab", src, tid), -1e18)
            for ts, xyz in list(t["pts"]):
                if ts > last:
                    self.rec.observe(src, ("trk", tid), ts, xyz[:2], "person", self.err_of(src, xyz))
                    last = ts
            self.seen[("lab", src, tid)] = last

    def scene(self, scene, source):
        """장면 물체 중 스스로 움직이는 것 · 사람 (로봇으로 보인 것은 위치 특정 몫)"""
        for o in list(getattr(scene, "objs", {}).values()):
            if not o.get("alive") or kind_of(o.get("cls")) == "robot":
                continue
            if o.get("state") != "이동 물체" and o.get("cls") != "person":
                continue
            t = float(o["t"])
            if t <= self.seen.get(("scene", o["id"]), -1e18):
                continue
            self.seen[("scene", o["id"])] = t
            self.rec.observe(source, ("obj", o["id"]), t, o["xy"], o.get("cls") or "object", self.err_of(source, o["xy"]))

    def robot_pose(self, msg):
        p = (msg.get("pose") or {}).get("xyz")
        if p is not None and msg.get("source"):
            self.rec.observe(msg["source"], msg["source"], msg.get("ts_ms", time.time() * 1000) / 1000.0, p[:2], "robot")


# ---------------------------------------------------------------- twin_stream 메시지 · 요약 (4단계)
MSG_GATES = 50          # track_stats 메시지의 드나드는 칸 수


def _center(key, m):
    ix, iy = key.split(",")
    return round((int(ix) + 0.5) * m, 3), round((int(iy) + 0.5) * m, 3)


def _sec(v):
    v = float(v)
    return round(v, 1) if v < 100 else int(round(v))


def _top_cells(d, m, n):
    """{"ix,iy": 초} → [[x, y, 초], …] 큰 순 n 개 (칸 중심 m)"""
    if n <= 0 or not d:
        return []
    items = sorted(d.items(), key=lambda kv: -float(kv[1]))[:n]
    return [[*_center(k, m), _sec(v)] for k, v in items if float(v) > 0]


def hist_median(hist, step=0.1):
    """속도 분포(0.1 m/s 칸) → 중앙값 칸 중심 (m/s). 비면 0"""
    h = np.asarray(hist or [], float)
    tot = float(h.sum())
    if tot <= 0:
        return 0.0
    i = int(np.searchsorted(np.cumsum(h), tot / 2.0))
    return round((min(i, len(h) - 1) + 0.5) * step, 2)


def gates(k, m, n=MSG_GATES):
    """enter · exit 칸 → [[x, y, 들어옴, 나감], …] 합이 큰 순 n 개"""
    en, ex = k.get("enter") or {}, k.get("exit") or {}
    keys = sorted(set(en) | set(ex), key=lambda c: (-(en.get(c, 0) + ex.get(c, 0)), c))[:n]
    return [[*_center(c, m), int(en.get(c, 0)), int(ex.get(c, 0))] for c in keys]


def stats_message(stats: dict, zone, map_id, max_cells=1500) -> dict:
    """누적 통계(stats.json) → twin_stream 메시지 kind "track_stats" (새 kind — 기존 kind 칸은 그대로).
    작게: 머문 열지도(occupy)는 모든 종류 합쳐 max_cells 칸(칸 많은 종류에 비례해 나눔), 머묾(dwell)은 그 절반,
    드나드는 칸 50개. 1500 칸이면 JSON 60 KB 아래. 구독자(Robot-FMS)가 200개를 거슬러 보므로 5분에 한 번 이하로 보낸다"""
    stats = stats or {}
    hm = float(stats.get("heat_m") or HEAT_M)
    gm = float(stats.get("gate_m") or GATE_CELL_M)
    kinds = stats.get("kinds") or {}
    sizes = {kd: len(k.get("occupy") or {}) for kd, k in kinds.items()}
    tot = sum(sizes.values())
    budget = {}
    if tot <= max_cells:
        budget = dict(sizes)
    else:                                                   # 비례로 나누되 작은 종류도 몫을 갖게
        left, rest = int(max_cells), dict(sizes)
        while rest:
            share = left / len(rest)
            small = {kd: s for kd, s in rest.items() if s <= share}
            if not small:
                for kd, s in rest.items():
                    budget[kd] = int(left * s / sum(rest.values()))
                break
            for kd, s in small.items():
                budget[kd] = s
                left -= s
                del rest[kd]
    out = {}
    for kd, k in kinds.items():
        nb = budget.get(kd, 0)
        out[kd] = {"tracks": int(k.get("tracks") or 0), "seconds": round(float(k.get("seconds") or 0.0), 1),
                   "len_m": round(float(k.get("len_m") or 0.0), 1),
                   "speed_med": hist_median(k.get("speed_hist")), "hour": [int(v) for v in (k.get("hour") or [0] * 24)],
                   "occupy": _top_cells(k.get("occupy"), hm, nb),
                   "dwell": _top_cells(k.get("dwell"), hm, max(nb // 2, min(nb, 50))),
                   "gates": gates(k, gm)}
    return {"schema": "twin/1", "kind": "track_stats", "zone": zone, "map_id": map_id,
            "ts_ms": int(time.time() * 1000), "heat_m": hm, "gate_m": gm, "kinds": out}


# ---------------------------------------------------------------- 요약 CLI
def _people_files(tracks_dir):
    """→ (사람 궤적 파일 수, 가장 오래된 날짜 YYYY-MM-DD 또는 None)"""
    if not os.path.isdir(tracks_dir):
        return 0, None
    ds = sorted(m.group(1) for m in (_DATE.match(f) for f in os.listdir(tracks_dir)) if m)
    if not ds:
        return 0, None
    return len(ds), "%s-%s-%s" % (ds[0][:4], ds[0][4:6], ds[0][6:])


def _hms(s):
    s = float(s)
    return "%.1f 시간" % (s / 3600) if s >= 3600 else ("%.1f 분" % (s / 60) if s >= 60 else "%.0f 초" % s)


def summary_lines(stats, tracks_dir=None, top=5):
    msg = stats_message(stats, None, None, max_cells=top)
    L = []
    if tracks_dir is not None:
        n, oldest = _people_files(tracks_dir)
        L.append("사람 궤적 파일 %d개%s (보관 %d일)" % (n, ", 가장 오래된 날 %s" % oldest if oldest else "", RETENTION_DAYS))
    if not msg["kinds"]:
        L.append("통계 없음")
    for kd, k in msg["kinds"].items():
        L.append("[%s] 궤적 %d개 · 합 %s · 거리 %.1f m · 속도 중앙값 %.2f m/s"
                 % (kd, k["tracks"], _hms(k["seconds"]), k["len_m"], k["speed_med"]))
        if k["dwell"]:
            L.append("  오래 머문 곳: " + " · ".join("(%.2f, %.2f) %s" % (x, y, _hms(s)) for x, y, s in k["dwell"][:top]))
        if k["gates"]:
            L.append("  드나드는 곳: " + " · ".join("(%.2f, %.2f) 들어옴 %d 나감 %d" % tuple(g) for g in k["gates"][:top]))
        hrs = sorted(range(24), key=lambda h: -k["hour"][h])
        hrs = [h for h in hrs[:3] if k["hour"][h] > 0]
        if hrs:
            L.append("  붐비는 시간: " + " · ".join("%02d시 %d개" % (h, k["hour"][h]) for h in hrs))
    return L


def _merge_kinds(stats, kind):
    """kind 하나 또는 None(로봇 뺀 전부) → (occupy, dwell, enter, exit) 합친 dict"""
    acc = [{}, {}, {}, {}]
    for kd, k in (stats.get("kinds") or {}).items():
        if (kind and kd != kind) or (not kind and kd == "robot"):
            continue
        for d, key in zip(acc, ("occupy", "dwell", "enter", "exit")):
            for c, v in (k.get(key) or {}).items():
                d[c] = d.get(c, 0) + v
    return acc


def render_png(stats, path, occ=None, kind=None, px_m=0.05, max_px=2000, top_dwell=30, top_gates=20):
    """열지도 그림 — 머문 시간(로그 색) · 오래 머문 칸 테두리 · 드나드는 칸 표시(들어옴 초록 ▲, 나감 빨강 ▼).
    occ: {"occ","res","origin"} 바닥 격자(있으면 바탕). → 쓴 경로 또는 None"""
    import cv2
    occupy, dwell, en, ex = _merge_kinds(stats, kind)
    hm = float(stats.get("heat_m") or HEAT_M)
    gm = float(stats.get("gate_m") or GATE_CELL_M)
    pts = [_center(c, hm) for c in occupy] + [_center(c, gm) for c in list(en) + list(ex)]
    if occ is not None:
        r = float(occ["res"])
        H0, W0 = occ["occ"].shape
        x0, y0 = float(occ["origin"][0]), float(occ["origin"][1])
        lo = [x0, y0]
        hi = [x0 + W0 * r, y0 + H0 * r]
        px_m = r
    else:
        lo, hi = [0.0, 0.0], [1.0, 1.0]
    if pts:
        P = np.asarray(pts, float)
        lo = [min(lo[0], P[:, 0].min() - hm), min(lo[1], P[:, 1].min() - hm)] if occ is not None else \
            [P[:, 0].min() - 1.0, P[:, 1].min() - 1.0]
        hi = [max(hi[0], P[:, 0].max() + hm), max(hi[1], P[:, 1].max() + hm)] if occ is not None else \
            [P[:, 0].max() + 1.0, P[:, 1].max() + 1.0]
    px_m = max(px_m, max(hi[0] - lo[0], hi[1] - lo[1]) / max_px)
    W = max(1, int(math.ceil((hi[0] - lo[0]) / px_m)))
    H = max(1, int(math.ceil((hi[1] - lo[1]) / px_m)))
    img = np.full((H, W, 3), 128, np.uint8)                 # 모름 · 격자 밖 = 회색 (행 0 = 가장 작은 y, 끝에 뒤집음)
    if occ is not None:
        g = np.asarray(occ["occ"])
        yy, xx = np.mgrid[0:H, 0:W]
        gx = np.floor((lo[0] + (xx + 0.5) * px_m - x0) / r).astype(int)
        gy = np.floor((lo[1] + (yy + 0.5) * px_m - y0) / r).astype(int)
        k = (gx >= 0) & (gx < W0) & (gy >= 0) & (gy < H0)
        v = np.full((H, W), 255, np.uint8)
        v[k] = g[gy[k], gx[k]]
        img[v == 0] = (235, 235, 235)
        img[v == 100] = (40, 40, 40)

    def box(cx, cy, m):
        a = (int((cx - m / 2 - lo[0]) / px_m), int((cy - m / 2 - lo[1]) / px_m))
        b = (int(math.ceil((cx + m / 2 - lo[0]) / px_m)) - 1, int(math.ceil((cy + m / 2 - lo[1]) / px_m)) - 1)
        return a, b

    if occupy:
        vmax = math.log1p(max(occupy.values()))
        heat = np.zeros((H, W), np.uint8)
        mask = np.zeros((H, W), np.uint8)
        for c, s in occupy.items():
            (ax, ay), (bx, by) = box(*_center(c, hm), hm)
            val = int(255 * math.log1p(s) / vmax) if vmax > 0 else 255
            cv2.rectangle(heat, (ax, ay), (bx, by), val, -1)
            cv2.rectangle(mask, (ax, ay), (bx, by), 1, -1)
        col = cv2.applyColorMap(heat, cv2.COLORMAP_INFERNO)
        m = mask.astype(bool)
        img[m] = (0.25 * img[m] + 0.75 * col[m]).astype(np.uint8)
    for c, s in sorted(dwell.items(), key=lambda kv: -kv[1])[:top_dwell]:
        (ax, ay), (bx, by) = box(*_center(c, hm), hm)
        cv2.rectangle(img, (ax, ay), (bx, by), (255, 255, 0), max(1, int(0.03 / px_m)))
    sz = max(6, int(0.3 / px_m))
    for x, y, ne, nx in gates({"enter": en, "exit": ex}, gm, top_gates):
        p = (int((x - lo[0]) / px_m), int((y - lo[1]) / px_m))
        if ne:                                               # 뒤집기 전이라 ▲(위) 가 그림에선 ▼ — 뒤집은 뒤 맞게
            cv2.drawMarker(img, (p[0] - sz // 3, p[1]), (60, 200, 60), cv2.MARKER_TRIANGLE_DOWN, sz, 2)
        if nx:
            cv2.drawMarker(img, (p[0] + sz // 3, p[1]), (60, 60, 230), cv2.MARKER_TRIANGLE_UP, sz, 2)
    img = np.ascontiguousarray(img[::-1])                    # 영상 행 0 = 가장 큰 y
    cv2.putText(img, "%s  max %.0fs  %.2fm/px" % (kind or "people+objects", max(occupy.values()) if occupy else 0,
                                                  px_m), (4, 14), cv2.FONT_HERSHEY_SIMPLEX, max(0.3, min(0.5, W / 600.0)), (0, 200, 255), 1)
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    return path if cv2.imwrite(path, img) else None


def _load_occ_npz(md):
    p = os.path.join(md, "work", "occupancy.npz")
    if not os.path.isfile(p):
        return None
    try:
        with np.load(p) as z:
            return {"occ": z["occ"].astype(np.uint8), "res": float(z["res"]),
                    "origin": [float(v) for v in np.asarray(z["origin"]).ravel()[:2]]}
    except (OSError, ValueError, KeyError):
        return None


def main(argv=None, out=None):
    import argparse
    import sys
    from ds_resources.twin import mapstore
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin.tracks", description="궤적 통계 요약 · 열지도 그림")
    ap.add_argument("action", choices=["summary"])
    ap.add_argument("--zone")
    ap.add_argument("--map", dest="map_id")
    ap.add_argument("--maps-dir")
    ap.add_argument("--kind", help="그림에 쓸 종류 (기본: 로봇 뺀 전부)")
    ap.add_argument("--png", help="열지도 그림 경로")
    ap.add_argument("--json", action="store_true", help="track_stats 메시지 꼴로")
    a = ap.parse_args(argv)
    if a.maps_dir:
        root = a.maps_dir
    else:
        from ds_resources.twin import persist
        root = os.environ.get("DS_TWIN_MAPS") or persist.DEFAULT_ROOT
    rows = mapstore.list_maps(root)
    if a.zone:
        rows = [r for r in rows if r["zone"] in (a.zone, mapstore._safe(a.zone))]
    if a.map_id:
        rows = [r for r in rows if r["map_id"] in (a.map_id, mapstore._safe(a.map_id))]
    if not rows:
        print("맵을 못 찾음 (zone=%s map=%s, %s)" % (a.zone, a.map_id, root), file=out)
        return 2
    row = rows[0]                                            # 가장 최근
    md = row["path"]
    td = os.path.join(md, "tracks")
    try:
        with open(os.path.join(td, "stats.json"), encoding="utf-8") as f:
            stats = json.load(f)
    except (OSError, ValueError):
        stats = {"kinds": {}}
    if a.json:
        print(json.dumps(stats_message(stats, row["zone"], row["map_id"]), ensure_ascii=False), file=out)
    else:
        print("맵 %s/%s (%s)" % (row["zone"], row["map_id"], md), file=out)
        for line in summary_lines(stats, td):
            print(line, file=out)
    if a.png:
        p = render_png(stats, a.png, occ=_load_occ_npz(md), kind=a.kind)
        print("그림: %s" % p if p else "그림 못 씀: %s" % a.png, file=out if not a.json else sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
