"""장면 물체 — 배경 층(scene_layers)이 낸 화소 변화를 3D 물체로 묶고, 물체마다 이동 이력 · 상태 · 근거를 쌓는다.

상태
- 배경        : 움직인 적 없음 (처음엔 무엇이든 배경)
- 머묾        : 배경 앞에 새로 나타나 서 있음 (곧 배경이 되거나, 움직이면 이동 중)
- 이동 중     : 움직였다. 멈춰 머물면 다시 배경이 되고 "옮겨짐" (사람이 옮긴 의자 · 상자)
- 이동 물체   : 스스로 움직이는 것 — 근거가 있을 때만: 클래스(사람 · 로봇), 로봇 위치, 같은 물체가
                REPEAT_MOVES 번 넘게 옮겨짐. 멈춰도 배경으로 올리지 않는다 (block)
사건 (changes)
- 이동 시작   : 배경이던 물체가 자리를 떠남 (사라진 자리 + 근처에 움직이는 덩어리)
- 옮겨짐      : 배경 물체가 사라지고 근처에 비슷한 크기로 나타나 배경이 됨 (가구 이동)
- 사라짐 / 나타남 : 짝이 없는 변화
근거는 물체마다 목록으로 남긴다 ("깊이 변화", "이동 1.2 m", "로봇 위치" …) — 클래스 · 추적 · VLM 은 add_evidence 로 더한다.
"""
import math
import numpy as np

CELL = 0.10          # 바닥 격자 (m)
EXTENT = 20.0        # 지도 ±이 범위만
Z_MIN, Z_MAX = 0.15, 2.3   # 바닥 띠(깊이 잡음으로 ±10 cm)는 물체가 아니다 — 이것이 덩어리를 이어 붙였다
MIN_PTS = 60         # 덩어리 최소 점
MIN_CELLS = 3
GATE_M = 0.6         # 이어 붙이기 기본 거리
GATE_V = 1.5         # + 이 속도 × 장 사이 시간 (사람 걸음)
GATE_MAX = 2.0
REACQ_S, REACQ_M = 10.0, 1.0   # 이만큼 안 보인 자취는 마지막 자리 근처에서만 다시 잇는다 (남의 덩어리 가로채기 막기)
MAX_RANGE = 8.0      # 카메라에서 이보다 먼 덩어리는 버림 (단안 깊이 잡음 — 10 m 넘으면 벽이 덩어리로 보인다)
MOVE_M = 0.35        # 처음 자리에서 이만큼 벗어나면 움직임
MOBILE_M = 0.6       # 누적 이동이 이만큼이면 이동 물체
LOST_S = 30.0        # 이만큼 안 보이면 자취 닫음 (이동 물체는 더 오래 기억)
MOBILE_KEEP_S = 60.0
REPEAT_MOVES = 2     # 같은 물체가 이만큼 옮겨지면 이동 물체 (배경 → 떠남 → 머묾 → 다시 떠남)
SETTLED_M = 0.8      # 자리 잡은 물체와 나중 사라진 자리를 같은 물체로 볼 거리
SETTLED_KEEP_S = 3600.0
SELF_MOVE_M = 1.0    # 사람 없이 혼자 이만큼 움직이면 스스로 움직이는 것 (로봇) — 사람 탐지가 있을 때만
PERSON_NEAR_M = 0.8
REID_S = 900.0       # 사라졌던 이동 물체를 모양(높이 · 크기 · 색)으로 다시 알아보는 시간
REID_DZ, REID_AREA, REID_RGB = 0.15, 2.0, 60.0
LINK_M = 2.5         # 사라진 자리와 새 덩어리를 같은 물체로 볼 거리
LINK_S = 90.0        # 그리고 시간
SIZE_RATIO = 2.5     # 옮겨짐: 사라진 것과 나타난 것의 크기 비 한계


def blobs(P, C=None, cell=CELL, min_pts=MIN_PTS, min_cells=MIN_CELLS):
    """지도 좌표 점 → 바닥 격자 연결 덩어리. [{xy, area, zmax, n, color, cells(set)}]"""
    import cv2
    P = np.asarray(P, np.float32)
    if not len(P):
        return []
    k = (P[:, 2] > Z_MIN) & (P[:, 2] < Z_MAX) & (np.abs(P[:, 0]) < EXTENT) & (np.abs(P[:, 1]) < EXTENT)
    P = P[k]
    C = None if C is None else np.asarray(C)[k]
    if len(P) < min_pts:
        return []
    n = int(2 * EXTENT / cell)
    ij = np.floor((P[:, :2] + EXTENT) / cell).astype(np.int32)
    flat = ij[:, 0] * n + ij[:, 1]
    cnt = np.bincount(flat, minlength=n * n).reshape(n, n)
    occ = (cnt >= 2).astype(np.uint8)
    occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    nl, lab = cv2.connectedComponents(occ, connectivity=8)
    if nl <= 1:
        return []
    pl = lab[ij[:, 0], ij[:, 1]]
    out = []
    for b in range(1, nl):
        m = pl == b
        if m.sum() < min_pts:
            continue
        cells = np.flatnonzero((lab == b).ravel())
        if len(cells) < min_cells:
            continue
        q = P[m]
        out.append({"xy": q[:, :2].mean(0).astype(float), "area": len(cells) * cell * cell,
                    "zmax": float(np.percentile(q[:, 2], 95)), "n": int(m.sum()),
                    "color": None if C is None else C[m].mean(0).astype(int).tolist(), "cells": set(cells.tolist())})
    return out


class SceneObjects:
    def __init__(self, cell=CELL, origin=(0.0, 0.0), max_range=MAX_RANGE):
        self.cell = cell
        self.origin, self.max_range = np.asarray(origin, float), max_range
        self.objs = {}          # id → 물체
        self.removals = []      # 최근 사라진 배경 자리 [{t, xy, area, used}]
        self.settled = []       # 움직였다 자리 잡은 물체 [{t, xy, moves, cls, evidence}] — 다시 떠나면 이력을 잇는다
        self.next_id = 1
        self.events = []        # 모든 사건 (시간 순)
        self.person_aware = False   # 사람 클래스 근거가 들어오는가 (들어와야 '혼자 움직임'을 판정한다)

    # ---------------------------------------------------------------- 입력
    def step(self, now, dyn_P, dyn_C=None, removed_P=None, promoted_P=None, robots=None):
        """한 장. dyn_P: 움직임 층 점(지도 좌표), removed_P: 이번 장 치워진 배경 점(옛 깊이),
        promoted_P: 이번 장 배경으로 올라간 점, robots: [(이름, (x, y))]. → 이번 장 사건 목록"""
        ev = []
        for b in blobs(removed_P if removed_P is not None else [], min_pts=MIN_PTS // 2):
            if np.hypot(*(b["xy"] - self.origin)) <= self.max_range:
                self.removals.append({"t": now, "xy": b["xy"], "area": b["area"], "used": False})
        self.settled = [r for r in self.settled if now - r["t"] < SETTLED_KEEP_S]
        self.removals = [r for r in self.removals if now - r["t"] < LINK_S]
        for o in self.objs.values():                # 오래 안 보인 자취는 닫는다 (이동 물체는 더 오래)
            if o["alive"] and now - o["t"] > (MOBILE_KEEP_S if o["state"] == "이동 물체" else LOST_S):
                o["alive"] = False
        bl = [b for b in blobs(dyn_P, dyn_C) if np.hypot(*(b["xy"] - self.origin)) <= self.max_range]
        tracks = [o for o in self.objs.values() if o["alive"]]
        pairs = []
        for bi, b in enumerate(bl):
            for o in tracks:
                dt = max(0.0, now - o["t"])
                gate = REACQ_M if dt > REACQ_S else min(GATE_MAX, GATE_M + GATE_V * dt)
                d = float(np.hypot(*(b["xy"] - o["xy"])))
                if d < gate:
                    pairs.append((d, bi, o["id"]))
        pairs.sort()
        used_b, used_o = set(), set()
        for d, bi, oid in pairs:
            if bi in used_b or oid in used_o:
                continue
            used_b.add(bi); used_o.add(oid)
            ev += self._update(self.objs[oid], bl[bi], now)
        for bi, b in enumerate(bl):
            if bi not in used_b:
                ev += self._new(b, now)
        # 배경으로 올라간 덩어리: 머묾 물체가 배경이 됨 → 사라진 자리와 짝이면 옮겨짐
        for b in blobs(promoted_P if promoted_P is not None else [], min_pts=MIN_PTS // 2):
            ev += self._settled(b, now)
        if robots:
            for name, xy in robots:
                for o in self.objs.values():
                    if o["alive"] and np.hypot(*(np.asarray(xy) - o["xy"])) < 0.6:
                        ev += self.add_evidence(o["id"], "로봇 위치 (%s)" % name, mobile=True, cls=name, now=now)
        self.events += ev
        return ev

    def add_evidence(self, oid, what, mobile=False, cls=None, now=None):
        """다른 기능의 근거 (클래스 탐지 · 추적 · 로봇 위치 · VLM). mobile=True 면 바로 이동 물체"""
        o = self.objs.get(oid)
        if o is None:
            return []
        if what not in o["evidence"]:
            o["evidence"].append(what)
        if cls and not o.get("cls"):
            o["cls"] = cls
        if cls == "person":
            self.person_aware = True
        if mobile and o["state"] != "이동 물체":
            o["state"] = "이동 물체"
            return [self._ev(now if now is not None else o["t"], "이동 물체로", o, why=what)]
        return []

    # ---------------------------------------------------------------- 안쪽
    def _ev(self, t, kind, o, **kw):
        e = {"t": t, "type": kind, "id": o["id"], "xy": [round(float(v), 2) for v in o["xy"]],
             "cls": o.get("cls"), "evidence": list(o["evidence"]),
             "area": round(float(o.get("area", 0.0)), 3), "zmax": round(float(o.get("zmax", 0.0)), 2),
             "moved": round(float(o.get("moved", 0.0)), 2)}     # 사건 카드(events.py) 숫자 근거
        e.update(kw)
        return e

    def _new(self, b, now):
        o = {"id": self.next_id, "xy": b["xy"].copy(), "start": b["xy"].copy(), "t": now, "t0": now,
             "area": b["area"], "zmax": b["zmax"], "color": b["color"], "path": [(now, *b["xy"])],
             "moved": 0.0, "maxd": 0.0, "state": "머묾", "alive": True, "evidence": ["깊이 변화"],
             "cells": b["cells"], "cls": None, "moves": 0}
        self.next_id += 1
        self.objs[o["id"]] = o
        ev = [self._ev(now, "나타남", o)]
        m = self._reid(o, now)
        if m is not None:                             # 시야 밖에 나갔다 돌아온 이동 물체 — 이력을 잇는다
            o["cls"] = m.get("cls")
            o["moves"] = m.get("moves", 0)
            ev += self.add_evidence(o["id"], "다시 봄 (#%d, 높이 · 크기 · 색)" % m["id"], mobile=True, now=now)
        # 배경이던 것이 떠났나: 가까운 최근 사라진 자리
        r = self._near_removal(b, now)
        if r is not None:
            r["used"] = True
            o["start"] = np.asarray(r["xy"], float)
            o["from_bg"] = True
            o["evidence"].append("배경이던 자리에서 떠남")
            ev.append(self._ev(now, "이동 시작", o, frm=[round(float(v), 2) for v in r["xy"]]))
            hist = [h for h in self.settled if np.hypot(*(np.asarray(h["xy"]) - r["xy"])) < SETTLED_M]
            if hist:                                  # 전에 움직였다 자리 잡은 그 물체
                h = max(hist, key=lambda x: x["t"])
                self.settled.remove(h)
                o["moves"] = h["moves"]
                o["cls"] = h.get("cls")
                for e in h["evidence"]:
                    if e not in o["evidence"]:
                        o["evidence"].append(e)
                if o["moves"] + 1 >= REPEAT_MOVES:
                    ev += self.add_evidence(o["id"], "반복 이동 %d회" % (o["moves"] + 1), mobile=True, now=now)
        return ev

    def _reid(self, o, now):
        """닫힌 이동 물체 중 높이 · 크기 · 색이 비슷한 것 (가장 최근)"""
        best = None
        for c in self.objs.values():
            if c is o or c["alive"] or c["state"] != "이동 물체" or now - c["t"] > REID_S:
                continue
            if c.get("cls") == "person":               # 사람은 클래스 탐지가 다시 알아본다
                continue
            if abs(c["zmax"] - o["zmax"]) > REID_DZ:
                continue
            if not (1 / REID_AREA < max(o["area"], 1e-3) / max(c["area"], 1e-3) < REID_AREA):
                continue
            if c.get("color") and o.get("color") and np.linalg.norm(np.subtract(c["color"], o["color"])) > REID_RGB:
                continue
            if best is None or c["t"] > best["t"]:
                best = c
        return best

    def _near_removal(self, b, now, need_size=False):
        best, bd = None, LINK_M
        for r in self.removals:
            if r["used"] or now - r["t"] > LINK_S:
                continue
            d = float(np.hypot(*(np.asarray(r["xy"]) - b["xy"])))
            if need_size and not (1 / SIZE_RATIO < b["area"] / max(r["area"], 1e-3) < SIZE_RATIO):
                continue
            if d < bd:
                best, bd = r, d
        return best

    def _update(self, o, b, now):
        ev = []
        step = float(np.hypot(*(b["xy"] - o["xy"])))
        if step > 0.15:                       # 덩어리 중심 흔들림은 무시
            o["moved"] += step
            if self.person_aware and o.get("cls") != "person" and not any(
                    c is not o and c["alive"] and c.get("cls") == "person" and
                    np.hypot(*(c["xy"] - b["xy"])) < PERSON_NEAR_M for c in self.objs.values()):
                o["self_moved"] = o.get("self_moved", 0.0) + step      # 옆에 사람 없이 움직였다 (들고 간 것이 아니다)
        o["xy"] = 0.5 * o["xy"] + 0.5 * b["xy"] if step < 0.15 else b["xy"].copy()
        o["t"] = now
        o["cells"] = b["cells"]
        o["area"] = 0.7 * o["area"] + 0.3 * b["area"]
        o["zmax"] = 0.7 * o["zmax"] + 0.3 * b["zmax"]
        if b.get("color") is not None and o.get("color") is not None:
            o["color"] = [int(0.7 * a + 0.3 * c) for a, c in zip(o["color"], b["color"])]
        o["path"].append((now, *o["xy"]))
        o["path"] = o["path"][-200:]
        o["maxd"] = max(o["maxd"], float(np.hypot(*(o["xy"] - o["start"]))))
        if o["state"] != "이동 물체" and o.get("self_moved", 0.0) > SELF_MOVE_M and o["maxd"] > SELF_MOVE_M \
                and o["self_moved"] > 0.6 * o["moved"]:      # 길이만이 아니라 실제로 자리를 옮겼고, 대부분 혼자
            ev += self.add_evidence(o["id"], "혼자 이동 %.1f m (옆에 사람 없음)" % o["self_moved"], mobile=True, now=now)
        if o["state"] == "머묾" and o["maxd"] > MOVE_M and o["moved"] > MOBILE_M:
            o["state"] = "이동 중"
            why = "이동 %.1f m" % o["moved"]
            o["evidence"].append(why)
            ev.append(self._ev(now, "움직임", o, why=why))
        return ev

    def _settled(self, b, now):
        """배경으로 올라간 덩어리 — 그 자리 머묾 물체를 배경으로. 사라진 자리와 짝이면 옮겨짐"""
        ev = []
        o = None
        for c in self.objs.values():
            if c["alive"] and c["state"] in ("머묾", "이동 중") and np.hypot(*(c["xy"] - b["xy"])) < 0.8:
                o = c
                break
        if o is None:
            return ev
        moved = o["state"] == "이동 중" or o.get("from_bg")
        o["state"] = "배경"
        o["alive"] = False
        r = self._near_removal(b, now, need_size=True)
        if moved:
            self.settled.append({"t": now, "xy": b["xy"].copy(), "moves": o.get("moves", 0) + 1, "cls": o.get("cls"),
                                 "evidence": list(o["evidence"])})
        if r is not None or moved:
            frm = r["xy"] if r is not None else o["start"]
            if r is not None:
                r["used"] = True
            d = float(np.hypot(*(np.asarray(frm) - b["xy"])))
            if d > MOVE_M:
                o["evidence"].append("옮겨진 거리 %.1f m" % d)
                ev.append(self._ev(now, "옮겨짐", o, frm=[round(float(v), 2) for v in frm]))
                return ev
        ev.append(self._ev(now, "배경이 됨", o))
        return ev

    # ---------------------------------------------------------------- 내보내기 · 막기
    def mobile_cells(self, dilate=1):
        """이동 물체가 차지한 격자 칸 (배경으로 올리지 않을 자리)"""
        n = int(2 * EXTENT / self.cell)
        out = set()
        for o in self.objs.values():
            if o["alive"] and o["state"] == "이동 물체":
                for c in o["cells"]:
                    i, j = divmod(c, n)
                    for di in range(-dilate, dilate + 1):
                        for dj in range(-dilate, dilate + 1):
                            out.add((i + di) * n + (j + dj))
        return out

    def cell_of(self, P):
        n = int(2 * EXTENT / self.cell)
        ij = np.floor((np.asarray(P)[:, :2] + EXTENT) / self.cell).astype(np.int64)
        return ij[:, 0] * n + ij[:, 1]

    def summary(self):
        return [{"id": o["id"], "state": o["state"], "xy": [round(float(v), 2) for v in o["xy"]],
                 "cls": o.get("cls"), "moved_m": round(o["moved"], 2), "area_m2": round(o["area"], 2),
                 "since": o["t0"], "evidence": o["evidence"]} for o in self.objs.values() if o["alive"]]

    # ---------------------------------------------------------------- 저장 · 불러오기
    def export_state(self, now):
        """물체 · settled · next_id · removals → JSON 으로 쓸 수 있는 dict. 시간은 now 기준 상대값(초, 음수=과거)."""
        def rel(t):
            return float(t) - float(now)

        objs = []
        for o in self.objs.values():
            d = {}
            for k, v in o.items():
                if k in ("t", "t0"):
                    d[k] = rel(v)
                elif k == "path":
                    d[k] = [[rel(p[0])] + [float(x) for x in p[1:]] for p in v[-200:]]
                elif k == "cells":
                    d[k] = sorted(int(c) for c in v)
                else:
                    d[k] = _jsonable(v)
            objs.append(d)
        return {"objs": objs, "next_id": int(self.next_id), "person_aware": bool(self.person_aware),
                "settled": [dict(_jsonable(r), t=rel(r["t"])) for r in self.settled],
                "removals": [dict(_jsonable(r), t=rel(r["t"])) for r in self.removals]}

    def load_state(self, d, now):
        """export_state 결과를 now 기준으로 되살린다 (사건 목록은 비운 채)."""
        def ab(t):
            return float(now) + float(t)

        self.objs, self.events = {}, []
        for s in d.get("objs") or []:
            o = dict(s)
            o["t"], o["t0"] = ab(s.get("t", 0.0)), ab(s.get("t0", s.get("t", 0.0)))
            for k in ("xy", "start"):
                if s.get(k) is not None:
                    o[k] = np.asarray(s[k], float)
            o["path"] = [(ab(p[0]), *[float(x) for x in p[1:]]) for p in s.get("path") or []]
            o["cells"] = set(int(c) for c in s.get("cells") or [])
            o["evidence"] = list(s.get("evidence") or [])
            o["id"] = int(s["id"])
            self.objs[o["id"]] = o
        self.settled = [dict(r, t=ab(r["t"]), xy=np.asarray(r["xy"], float)) for r in d.get("settled") or []]
        self.removals = [dict(r, t=ab(r["t"]), xy=np.asarray(r["xy"], float)) for r in d.get("removals") or []]
        self.next_id = max([int(d.get("next_id", 1))] + [i + 1 for i in self.objs])
        self.person_aware = bool(d.get("person_aware", False))
        return len(self.objs)


def _jsonable(v):
    """numpy · 집합 · 튜플을 JSON 으로 쓸 수 있게."""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in (sorted(v) if isinstance(v, set) else v)]
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        return float(v)
    return v
