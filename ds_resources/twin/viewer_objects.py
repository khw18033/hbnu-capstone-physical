"""3D 창: 장면 물체(kind "objects") 그리기 — viewer.py 가 DRAWERS 로 늦게 불러 log(rr, msg) 를 부른다.

map/dynamic/<소스>          : 움직임 층 점 (실제 색) — 지금 배경 앞에 있는 것 (사람 · 로봇 · 옮기는 중인 물건)
map/objects/<상태>          : 물체 자리 표지 (바닥 고리 + 이름표 「이동 물체 #3 사람」) — 상태별로 켜고 끈다
map/changes                 : 옮겨짐 · 이동 시작 화살표 (전 → 후), 최근 CHANGE_KEEP 개
changes                     : 변화 기록 글 (map 밖 최상위, 최근 것이 위)
map/changes/notes           : VLM 설명 이름표 (kind "event_note", vision/twin_vlm_notes.py) — 사건 자리 위, 최근 NOTE_KEEP 개
event_note 는 같은 변화 기록 글에 「설명: …」 줄로 붙는다 — 사건(eid)을 알면 그 사건 줄 바로 아래, 모르면 맨 위.
rerun 은 부르는 쪽이 넘긴다.
"""
from __future__ import annotations

import base64
import math
import time
from collections import deque

import numpy as np

STATE_COLOR = {"이동 물체": [235, 60, 60], "이동 중": [255, 150, 40], "머묾": [250, 220, 60], "배경": [120, 160, 255]}
CHANGE_COLOR = {"옮겨짐": [80, 170, 255], "이동 시작": [255, 150, 40], "이동 물체로": [235, 60, 60],
                "나타남": [250, 220, 60], "배경이 됨": [150, 150, 150], "움직임": [255, 150, 40]}
SHOW_CHANGES = ("옮겨짐", "이동 시작", "이동 물체로", "배경이 됨")   # 글 기록에 남길 사건 (나타남 · 움직임은 많아 뺀다)
CHANGE_KEEP = 30
NOTE_KEEP = 10
NOTE_CHARS = 40             # 지도 위 이름표에 보일 설명 글자 수 (전체는 변화 기록 글 칸에)
LOG = deque(maxlen=200)
ARROWS = deque(maxlen=CHANGE_KEEP)
NOTES = deque(maxlen=NOTE_KEEP)
EID_LINE = {}               # 사건 eid → 변화 기록 줄 (설명을 그 아래에 붙인다)
_states_seen = set()


def _unb64(s, dtype, cols=3):
    return np.frombuffer(base64.b64decode(s), dtype=dtype).reshape(-1, cols)


def _ring(xy, r, z=0.03, n=24):
    return [[xy[0] + r * math.cos(2 * math.pi * i / n), xy[1] + r * math.sin(2 * math.pi * i / n), z] for i in range(n + 1)]


def name_of(o):
    cls = o.get("cls")
    return "%s #%d%s" % (o["state"], o["id"], (" " + cls) if cls else "")


def _log_text(rr):
    rr.log("changes", rr.TextDocument("\n".join(LOG) if LOG else "(아직 변화 없음)"))


def log_note(rr, msg):
    """kind event_note — VLM 설명을 변화 기록 글과 지도 위 이름표로"""
    text = str(msg.get("text") or "").strip()
    if not text:
        return
    xy = msg.get("xy") or None
    line = "    설명: %s" % text
    at = EID_LINE.get(msg.get("eid"))
    if at is None and msg.get("id") is not None:            # objects 의 사건엔 eid 가 없다 — 종류 · 물체 번호로
        at = EID_LINE.get("%s#%s" % (msg.get("type"), msg.get("id")))
    if at is not None and at in LOG:                        # 그 사건 줄 바로 아래
        LOG.insert(LOG.index(at) + 1, line)
    else:
        where = (" (%.1f, %.1f)" % (xy[0], xy[1])) if xy else ""
        LOG.appendleft("%s 설명: %s%s — %s" % (time.strftime("%H:%M:%S"), msg.get("type") or "변화", where, text))
    if xy:
        NOTES.append((xy, text, msg.get("type")))
        short = [n[1] if len(n[1]) <= NOTE_CHARS else n[1][:NOTE_CHARS] + "…" for n in NOTES]
        rr.log("map/changes/notes", rr.Points3D([[n[0][0], n[0][1], 1.2] for n in NOTES],
                                                colors=[CHANGE_COLOR.get(n[2], [200, 200, 200]) for n in NOTES],
                                                radii=0.03, labels=short, show_labels=True))
    _log_text(rr)


def log_map(rr, msg):
    """kind map_proposal · map_confirmed (mapflow.py) — 맵 확정 제안 · 결과를 변화 기록 맨 위에"""
    now = time.strftime("%H:%M:%S")
    if msg.get("kind") == "map_proposal":
        d = msg.get("diff") or {}
        dd = (" · 확정 판과 차: 새로 앎 %.1f m², 새로 막힘 %.1f m²" % (d.get("unknown_to_known_m2") or 0,
                                                              d.get("free_to_occ_m2") or 0)) if d else ""
        LOG.appendleft("%s ★ 맵 확정 제안 (%s): %s%s — 확정은 사람이 (mapconfirm confirm)" % (
            now, msg.get("map_id"), " · ".join(msg.get("reason") or []), dd))
    elif msg.get("ok"):
        LOG.appendleft("%s ★ 맵 %s: %s %s (%s)" % (now, "확정" if msg.get("cmd") == "confirm" else "제안 거절",
                                                  msg.get("map_id"), msg.get("version") or "", msg.get("by")))
    else:
        LOG.appendleft("%s ★ 맵 확정 명령 거절: %s" % (now, msg.get("error")))
    _log_text(rr)


def log(rr, msg):
    if msg.get("kind") == "event_note":
        return log_note(rr, msg)
    if msg.get("kind") in ("map_proposal", "map_confirmed"):
        return log_map(rr, msg)
    src = msg.get("source") or "map"
    dyn = msg.get("dynamic") or {}
    if dyn.get("n"):
        P = _unb64(dyn["points_b64"], np.float16).astype(np.float32)
        C = _unb64(dyn["colors_b64"], np.uint8)
        rr.log("map/dynamic/%s" % src, rr.Points3D(P, colors=C, radii=0.025))
    else:
        rr.log("map/dynamic/%s" % src, rr.Points3D(np.zeros((0, 3))))
    by = {}
    for o in msg.get("objects") or []:
        by.setdefault(o["state"], []).append(o)
    for st in set(by) | _states_seen:                       # 이번에 없는 상태는 비운다
        os_ = by.get(st, [])
        c = STATE_COLOR.get(st, [200, 200, 200])
        path = "map/objects/%s" % st
        if not os_:
            rr.log(path, rr.Clear(recursive=True))
            continue
        strips = [_ring(o["xy"], max(0.2, math.sqrt(max(o.get("area_m2") or 0.05, 0.01) / math.pi) + 0.1)) for o in os_]
        rr.log(path + "/ring", rr.LineStrips3D(strips, colors=[c] * len(strips), radii=0.015))
        rr.log(path + "/label", rr.Points3D([[o["xy"][0], o["xy"][1], 1.9] for o in os_], colors=[c] * len(os_), radii=0.04,
                                            labels=[name_of(o) for o in os_], show_labels=True))
    _states_seen.update(by)
    now = time.strftime("%H:%M:%S")
    for e in msg.get("changes") or []:
        if e.get("type") in ("옮겨짐", "이동 시작") and e.get("frm"):
            ARROWS.append((e["frm"], e["xy"], e["type"]))
        if e.get("type") in SHOW_CHANGES:
            why = (" · 근거: " + ", ".join(e.get("evidence") or [])) if e.get("evidence") else ""
            frm = (" (%.1f, %.1f) →" % tuple(e["frm"][:2])) if e.get("frm") else ""
            LOG.appendleft("%s %s #%d%s (%.1f, %.1f)%s" % (now, e["type"], e["id"], frm, e["xy"][0], e["xy"][1], why))
            for k in (e.get("eid"), "%s#%s" % (e["type"], e["id"])):
                if k:
                    EID_LINE.pop(k, None)
                    EID_LINE[k] = LOG[0]
                while len(EID_LINE) > 2 * LOG.maxlen:
                    EID_LINE.pop(next(iter(EID_LINE)))
    if ARROWS:
        rr.log("map/changes", rr.Arrows3D(origins=[[a[0][0], a[0][1], 0.1] for a in ARROWS],
                                          vectors=[[a[1][0] - a[0][0], a[1][1] - a[0][1], 0.0] for a in ARROWS],
                                          colors=[CHANGE_COLOR.get(a[2], [200, 200, 200]) for a in ARROWS], radii=0.03))
    _log_text(rr)
