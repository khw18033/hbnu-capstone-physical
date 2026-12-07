#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""twin_vlm_notes.py — 트윈 변화 사건 설명(VLM 설명 작업자): 사건 사진(전 | 지금)을 Qwen3-VL 에 보여 무엇이 바뀌었는지 글로 적는다.

트윈 러너가 규칙(깊이 차 · 이동 거리 · 면적)으로 변화 사건을 판정하고 사진을 남기면, 이 작업자가 **설명만** 붙인다.
VLM 은 이상인지 아닌지 판정하지 않는다 — 판정은 사건 줄의 숫자 근거가 한다. 질문(NOTE_PROMPT)에도 판정을 묻지 않는다.

  입력  Redis twin_events:<zone> 항목 {"data": 사건 줄 JSON, "dir": 맵 폴더 절대 경로} (러너가 vlm "pending" 인 것만 넣는다)
        또는 --events <맵 폴더>/events.jsonl — 저장된 맵을 다시 처리 (vlm "pending" 인데 설명 줄이 없는 사건 전부)
  사진  <dir>/<images.pair> — 왼쪽 BEFORE(전, 배경 층 색) · 오른쪽 NOW(지금), 물체 자리에 상자
  출력  <dir>/events.jsonl 에 설명 줄 {"kind":"note","eid","ts_ms","text","model","ms","prompt"} 덧붙임
        + Redis twin_stream:<zone> 에 kind "event_note" (3D 창이 「변화 기록」 글 칸 · 지도 위 이름표로 보인다)

부하 단계: Redis 키 ds_pressure(ds_resources/pressure.py)의 level 이 2(경고) 이상이면 설명을 **미룬다** — 버리지 않고
  --defer-s 초 뒤 다시 본다. 미룬 동안 들어온 사건은 줄에 쌓인다.
밀린 줄: **최근 것부터** 설명한다 (운영자가 보고 있는 지금 변화가 먼저). 줄이 --max-queue 를 넘으면 가장 오래된 것을
  줄에서 뺀다 — 사건 줄은 events.jsonl 에 vlm "pending" 으로 남아 있어 나중에 --events 로 다시 설명할 수 있다.
속도: 1분에 --per-min 건까지 (VLM 한 건 1~3 초 · GPU 를 트윈 지도와 나눠 쓴다). twin_stream 에 낼 때는 다른 구독자
  (Robot-FMS 웹)의 200 항목 창을 밀어내지 않게 STREAM_MAX_PER_MIN(6) 건까지로 더 묶는다.

  python vision/twin_vlm_notes.py --zone twin --quant 4bit                      # 실시간 (런처: 트윈 + VLM 을 함께 고르면)
  python vision/twin_vlm_notes.py --events maps/twin/<map_id>/events.jsonl      # 저장된 맵 다시 처리
  python vision/twin_vlm_notes.py --image pair.jpg --type 옮겨짐 --numbers '{"moved_m": 1.2}'   # 사진 한 장 시험 (Redis 없이)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "vision"))
sys.path.insert(0, str(REPO))

MODEL = "qwen3_vl_2b"
STREAM_MAXLEN = 200
#: twin_stream 에는 구독자가 있다 (Robot-FMS 웹이 twin_stream:twin 의 최근 200 항목을 거슬러 snapshot · coverage · labels ·
#   robot_pose · hud 를 찾고, 모르는 kind 는 건너뛴다). event_note 가 많으면 그것들이 200 항목 창 밖으로 밀리므로,
#   twin_stream 에 낼 때는 1분에 이 건수를 넘지 않게 묶는다 (--per-min 을 더 크게 줘도). 기존 kind 의 칸은 건드리지 않는다.
STREAM_MAX_PER_MIN = 6
PRESSURE_DEFER = 2          # 이 단계(경고) 이상이면 미룬다
UNKNOWN = "알 수 없음"
NO_CHANGE = "달라진 것 없음"

#: 설명 질문 틀 — 사건 종류(type)와 숫자 근거(facts)만 채운다. 판정(이상인가?)은 묻지 않는다.
#   2B 모델은 「무엇이 달라졌나」만 물으면 질문에 적힌 사건 종류를 그대로 따라 말한다 (2026-12-04 체육관 360 시험:
#   바뀐 것 없는 대조 사진에도 「물체가 이동했으며」). 그래서 ① 왼쪽 · 오른쪽 상자 안에 보이는 것을 각각 먼저 말하게 하고
#   ② 규칙의 판단은 「참고」로 뒤에 붙여 보이는 대로만 적게 하고 ③ 「달라진 것 없음」 · 「알 수 없음」 탈출구를 준다.
#   탈출구는 「…일 때만」으로 묶는다 — 「같아 보이면 …」 이라고만 쓰면 설명 끝에 「달라진 것 없음」을 늘 덧붙였다.
NOTE_PROMPT = ("이 사진은 같은 장소를 두 번 찍어 나란히 붙인 것입니다. 왼쪽(BEFORE)은 전, 오른쪽(NOW)은 지금이고, "
               "상자는 두 사진에서 같은 자리입니다. 왼쪽 상자 안에 보이는 것과 오른쪽 상자 안에 보이는 것을 각각 짧게 말한 뒤, "
               "달라진 점을 한국어 한두 문장으로 적어 주세요. 두 상자 안이 똑같아 보일 때만 「" + NO_CHANGE + "」, 잘 모르겠을 때만 "
               "「" + UNKNOWN + "」이라고 답하세요. (참고: 감지 규칙은 이 자리를 「{type}{hint}{facts}」로 보았지만, 사진에서 보이는 대로만 적으세요.)")

#: 사건 종류 → 규칙이 본 것 (질문에 덧붙이는 짧은 풀이)
TYPE_HINT = {
    "옮겨짐": "물체가 다른 자리로 옮겨짐",
    "나타남": "전에 없던 물체가 생김",
    "이동 시작": "머물던 물체가 움직이기 시작함",
    "이동 물체로": "움직이는 물체로 보임",
    "배경이 됨": "오래 머문 물체가 배경이 됨",
    "움직임": "움직임이 있음",
    "사라짐": "있던 물체가 없어짐",
}

#: 숫자 근거 → 질문 글 (있는 것만)
FACTS = (("moved_m", "이동 약 %.1f m"), ("area_m2", "바닥 면적 약 %.2f m²"), ("zmax_m", "높이 약 %.1f m"),
         ("depth_change_m", "깊이 차 약 %.1f m"))


def now_ms():
    return int(time.time() * 1000)


def log(s):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), s), flush=True)


def build_prompt(ev):
    """사건 줄(dict) → 질문 글. 종류와 숫자만 쓴다 — 물체 이름(cls)은 넣지 않는다 (틀린 이름을 따라 말하지 않게)"""
    typ = str(ev.get("type") or "변화")
    nums = ev.get("numbers") or {}
    facts = []
    for k, fmt in FACTS:
        v = nums.get(k)
        if isinstance(v, (int, float)):
            facts.append(fmt % v)
    return NOTE_PROMPT.format(type=typ, hint=(" — " + TYPE_HINT[typ]) if typ in TYPE_HINT else "",
                              facts=(", " + ", ".join(facts)) if facts else "")


#: 설명 끝에 붙는 모순 꼬리 — 「…로봇이 사람으로 바뀌었습니다. 달라진 것 없음」. 2B 는 탈출구 문구를 설명 뒤에 덧붙이는
#   버릇이 있다 (같은 질문 · 같은 사진에서도 실행마다 붙었다 안 붙었다 함). 탈출구는 홀로 쓸 때만 뜻이 있으므로 앞에 다른
#   글이 있으면 꼬리만 뗀다. 홀로 온 「달라진 것 없음」 · 「알 수 없음」은 그대로 둔다.
_TAIL = re.compile(r"[\s,·-]*\**\s*(달라진\s*(것|점은?)\s*없음|알\s*수\s*없음)\s*\**[.。]?\s*$")


def clean(text, limit=300):
    """모델 답 정리 — 빈 답은 「알 수 없음」, 설명 뒤 모순 꼬리는 떼고, 너무 길면 자른다"""
    t = " ".join(str(text or "").split())
    if not t:
        return UNKNOWN
    m = _TAIL.search(t)
    if m and m.start() > 0 and t[:m.start()].strip(" .,·-*"):
        t = t[:m.start()].rstrip(" ,·-*")
    return t if len(t) <= limit else t[:limit].rstrip() + "…"


def load_pair(d, ev):
    """맵 폴더 d 의 사건 사진 → bgr. pair 가 없고 before · after 가 있으면 나란히 붙인다. 없으면 None"""
    import cv2
    import numpy as np
    imgs = ev.get("images") or {}
    if imgs.get("pair"):
        im = cv2.imread(str(Path(d) / imgs["pair"]))
        if im is not None:
            return im
    if imgs.get("before") and imgs.get("after"):
        a, b = cv2.imread(str(Path(d) / imgs["before"])), cv2.imread(str(Path(d) / imgs["after"]))
        if a is not None and b is not None:
            if a.shape[0] != b.shape[0]:
                b = cv2.resize(b, (round(b.shape[1] * a.shape[0] / b.shape[0]), a.shape[0]))
            return np.hstack([a, b])
    return None


def note_line(ev, text, ms, prompt):
    return {"kind": "note", "eid": ev.get("eid"), "ts_ms": now_ms(), "text": text, "model": MODEL,
            "ms": round(float(ms), 1), "prompt": prompt}


def append_line(path, rec):
    """한 줄을 한 번의 write 로 덧붙인다 — 러너도 같은 파일에 덧붙이므로 줄이 섞이지 않게"""
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def stream_msg(ev, note, zone):
    return {"schema": "twin/1", "kind": "event_note", "zone": ev.get("zone") or zone, "map_id": ev.get("map_id"),
            "eid": ev.get("eid"), "type": ev.get("type"), "id": ev.get("id"), "xy": ev.get("xy"), "text": note["text"], "ts_ms": note["ts_ms"]}


def pending_in_file(path):
    """events.jsonl → 설명할 사건 목록 (vlm "pending" 이고 설명 줄이 아직 없는 것, 적힌 차례)"""
    evs, noted = [], set()
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if rec.get("kind") == "note":
                noted.add(rec.get("eid"))
            elif rec.get("kind") == "event" and rec.get("vlm") == "pending":
                evs.append(rec)
    return [e for e in evs if e.get("eid") not in noted]


def pressure_level(r):
    if r is None:
        return 0
    try:
        from ds_resources import pressure
        return int(pressure.read(r).get("level") or 0)
    except Exception:  # noqa: BLE001
        return 0


class Worker:
    """사건을 줄에 받아 최근 것부터 설명한다. vlm 은 describe(bgr, 질문) → 글 을 가진 것 (시험은 가짜)"""

    def __init__(self, vlm, r=None, zone="twin", per_min=6, max_queue=100, defer_s=10.0, publish=True,
                 clock=time.time, sleep=time.sleep):
        self.vlm, self.r, self.zone = vlm, r, zone
        self.q = deque()
        self.max_queue = int(max_queue)
        self.defer_s = float(defer_s)
        self.publish = publish
        if r is not None and publish:                     # twin_stream 구독자의 200 항목 창 보호
            per_min = min(float(per_min), float(STREAM_MAX_PER_MIN))
        self.gap = 60.0 / max(1e-6, float(per_min))
        self.clock, self.sleep = clock, sleep
        self.last_t = None
        self.deferred = False
        self.done = []

    def add(self, ev, d):
        if ev.get("vlm") not in (None, "pending") or not ev.get("eid"):
            return
        self.q.append((ev, str(d)))
        while len(self.q) > self.max_queue:              # 가장 오래된 것 — events.jsonl 에는 pending 으로 남는다
            old, _ = self.q.popleft()
            log("밀린 사건이 많아 %s 설명을 건너뜁니다 (나중에 --events 로 다시)" % old.get("eid"))

    def ready(self):
        """부하 단계 · 속도 제한 → 지금 하나 설명해도 되나. 안 되면 기다릴 초"""
        lv = pressure_level(self.r)
        if lv >= PRESSURE_DEFER:
            if not self.deferred:
                log("서버 부하 단계 %d — 설명을 미룹니다 (밀린 %d 건, %.0f 초 뒤 다시)" % (lv, len(self.q), self.defer_s))
            self.deferred = True
            return self.defer_s
        if self.deferred:
            log("부하 단계 %d — 설명을 다시 합니다 (밀린 %d 건)" % (lv, len(self.q)))
            self.deferred = False
        if self.last_t is not None:
            wait = self.last_t + self.gap - self.clock()
            if wait > 0:
                return wait
        return 0.0

    def step(self):
        """줄에서 가장 최근 것 하나를 설명 → 설명 줄 또는 None(줄이 비었거나 미룸). 기다려야 하면 ('wait', 초)"""
        if not self.q:
            return None
        w = self.ready()
        if w > 0:
            return ("wait", w)
        ev, d = self.q.pop()                              # 최근 것부터
        self.last_t = self.clock()
        return self.explain(ev, d)

    def explain(self, ev, d):
        img = load_pair(d, ev)
        if img is None:
            log("%s 사진이 없어 건너뜁니다 (%s)" % (ev.get("eid"), (ev.get("images") or {}).get("pair")))
            return None
        prompt = build_prompt(ev)
        t0 = time.perf_counter()
        text = clean(self.vlm.describe(img, prompt))
        ms = (time.perf_counter() - t0) * 1000
        note = note_line(ev, text, ms, prompt)
        append_line(Path(d) / "events.jsonl", note)
        if self.r is not None and self.publish:
            try:
                self.r.xadd("twin_stream:%s" % self.zone, {"data": json.dumps(stream_msg(ev, note, self.zone), ensure_ascii=False)},
                            maxlen=STREAM_MAXLEN, approximate=True)
            except Exception as e:  # noqa: BLE001
                log("twin_stream 에 넣지 못했습니다: %s" % e)
        xy = ev.get("xy") or [0, 0]
        log("%s %s (%.1f, %.1f) %.1fs: %s" % (ev.get("eid"), ev.get("type"), xy[0], xy[1], ms / 1000, text))
        self.done.append(note)
        return note

    def drain(self, stop_when_empty=True):
        """줄이 빌 때까지 (미룸 · 속도 제한은 기다린다)"""
        while self.q:
            got = self.step()
            if isinstance(got, tuple):
                self.sleep(min(got[1], 5.0))


def read_events(r, key, last, block_ms=2000, count=100):
    """twin_events:<zone> 에서 last 뒤 항목 → ([(사건, 폴더)], 새 last)"""
    got = r.xread({key: last}, count=count, block=block_ms) or []
    out = []
    for _, entries in got:
        for mid, f in entries:
            last = mid.decode() if isinstance(mid, bytes) else mid
            try:
                ev = json.loads(f.get(b"data") or f.get("data"))
                d = f.get(b"dir") or f.get("dir")
                d = d.decode() if isinstance(d, bytes) else d
            except (TypeError, ValueError):
                continue
            if d:
                out.append((ev, d))
    return out, last


def start_id(r, key, from_start):
    if from_start:
        return "0-0"
    got = r.xrevrange(key, count=1)
    if not got:
        return "0-0"
    mid = got[0][0]
    return mid.decode() if isinstance(mid, bytes) else mid


def load_vlm(a):
    log("VLM 설명 작업자 — Qwen3-VL-2B 를 올립니다 (처음 한 번 10~30 초)")
    from runners.qwen3_vl import Runner
    t0 = time.time()
    try:
        vlm = Runner({"quant": a.quant} if a.quant != "none" else {}, a.device)
    except Exception as ex:  # noqa: BLE001 — bf16 이 GPU 에 안 들어가면 (트윈과 함께) 4bit 로 내린다
        if a.quant != "none" or "out of memory" not in str(ex).lower():
            raise
        log("bf16 이 GPU 에 들어가지 않습니다 — 4bit 로 내립니다 (설명 품질이 떨어집니다)")
        import torch
        torch.cuda.empty_cache()
        a.quant = "4bit"
        vlm = Runner({"quant": "4bit"}, a.device)
    log("준비 (%.1fs)" % (time.time() - t0))
    return vlm


def main(argv=None):
    ap = argparse.ArgumentParser(description="트윈 변화 사건 설명 — 사건 사진(전 | 지금)을 VLM 으로 설명한다 (판정은 하지 않는다)")
    ap.add_argument("--zone", default="twin")
    ap.add_argument("--redis", default="redis://127.0.0.1:6380/0")
    ap.add_argument("--from-start", action="store_true", help="twin_events 의 처음부터 (기본: 새로 들어오는 것만)")
    ap.add_argument("--events", default=None, help="저장된 맵의 events.jsonl — 설명이 없는 pending 사건을 모두 설명하고 끝낸다")
    ap.add_argument("--publish", action="store_true", help="--events 때도 twin_stream 에 event_note 를 낸다")
    ap.add_argument("--once", action="store_true", help="지금 쌓인 사건만 설명하고 끝낸다")
    ap.add_argument("--image", default=None, help="사건 사진(전 | 지금) 한 장 시험 — Redis 없이")
    ap.add_argument("--type", default="옮겨짐", help="--image 때 사건 종류")
    ap.add_argument("--numbers", default="{}", help="--image 때 숫자 근거 JSON (moved_m · area_m2 · zmax_m · depth_change_m)")
    ap.add_argument("--per-min", type=float, default=6.0, help="1분에 설명할 최대 건수")
    ap.add_argument("--max-queue", type=int, default=100, help="밀린 사건 상한 — 넘으면 오래된 것부터 뺀다")
    ap.add_argument("--defer-s", type=float, default=10.0, help="부하 단계 2 이상일 때 다시 볼 간격(초)")
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--quant", default="none", help="none | 4bit (GPU 약 1.5 GB — 트윈 지도와 함께)")
    a = ap.parse_args(argv)

    if a.image:                                           # 시험: 사진 한 장
        import cv2
        img = cv2.imread(a.image)
        if img is None:
            log("사진을 읽지 못했습니다: %s" % a.image)
            return 2
        ev = {"type": a.type, "numbers": json.loads(a.numbers)}
        vlm = load_vlm(a)
        try:
            prompt = build_prompt(ev)
            print("질문: %s" % prompt, flush=True)
            t0 = time.perf_counter()
            text = clean(vlm.describe(img, prompt))
            print(json.dumps({"image": a.image, "type": a.type, "text": text,
                              "ms": round((time.perf_counter() - t0) * 1000, 1)}, ensure_ascii=False), flush=True)
        finally:
            vlm.close()
        return 0

    r = None
    if not a.events or a.publish:
        import redis
        r = redis.Redis.from_url(a.redis)
        try:
            r.ping()
        except Exception as e:  # noqa: BLE001
            if not a.events:
                log("Redis 에 닿지 못했습니다 (%s): %s" % (a.redis, e))
                return 2
            r = None
    elif a.events:                                        # 다시 처리 때도 부하 단계는 본다 (Redis 가 있으면)
        try:
            import redis
            r = redis.Redis.from_url(a.redis)
            r.ping()
        except Exception:  # noqa: BLE001
            r = None

    if a.events:
        p = Path(a.events)
        evs = pending_in_file(p)
        log("%s — 설명할 사건 %d 건" % (p, len(evs)))
        if not evs:
            return 0
        vlm = load_vlm(a)
        w = Worker(vlm, r, a.zone, a.per_min, max(a.max_queue, len(evs)), a.defer_s, publish=a.publish)
        for ev in evs:
            w.add(ev, p.parent)
        try:
            w.drain()
        except KeyboardInterrupt:
            pass
        finally:
            vlm.close()
        log("끝 — 설명 %d 건" % len(w.done))
        return 0

    key = "twin_events:%s" % a.zone
    last = start_id(r, key, a.from_start)
    vlm = load_vlm(a)
    w = Worker(vlm, r, a.zone, a.per_min, a.max_queue, a.defer_s)
    log("%s 를 기다립니다 (%s, 1분에 %.0f 건까지)" % (key, "처음부터" if a.from_start else "새 사건만", a.per_min))
    try:
        while True:
            got, last = read_events(r, key, last, block_ms=None if w.q else 2000)   # 밀린 것이 있으면 기다리지 않는다 (block=0 은 끝없이 기다림)
            if got is None:
                got = []
            for ev, d in got:
                w.add(ev, d)
            if a.once and not got and not w.q:
                break
            res = w.step()
            if isinstance(res, tuple):                    # 미룸 · 속도 제한 — 그 사이 새 사건은 다음 바퀴에 받는다
                time.sleep(min(res[1], 2.0))
    except KeyboardInterrupt:
        pass
    finally:
        vlm.close()
    log("끝 — 설명 %d 건" % len(w.done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
