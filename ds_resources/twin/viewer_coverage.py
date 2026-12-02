"""3D 창 사각지대 그림 — kind "coverage" 메시지를 map/coverage 에 바닥 칸으로 (2026-12-02 품질 기준으로 바꿈).

몇 대가 봤는지가 아니라 **가장 잘 본 관측의 예상 위치 오차**로 칠한다 — 여러 소스가 봤다고 더 정확하지 않다.
  초록  예상 오차 < GOOD_M (믿을 만함)      노랑  < FAIR_M (대략만 앎)
  빨강  그 이상이거나 아무도 안 봄 (사실상 사각지대)      회색  물체가 있어 바닥이 안 보임
소스별 예상 오차 (저장 데이터로 잰 것, 2026-12-02 · err_model):
  360 (단안 깊이 DA3)   바닥 높이 흩어짐 ≈ 5.8 cm + 0.53 cm/m × d  → 바닥 위 위치 오차는 × d / 카메라 높이
                       (낮은 카메라에서 먼 바닥은 비스듬히 보여 앞뒤로 크게 흔들린다: 1.38 m 높이에서 2 m 10 cm · 5 m 26 cm)
  RealSense (실측 깊이) 1.9 cm + 0.22 cm/m² × r²   (2 m 1.8 cm · 4 m 6.3 cm · 5 m 9.2 cm)
  로봇 카메라           5 cm + 3 cm/m × r (단안 깊이 + 위치 추정, 저장 시험 지도와 4~6 cm) — 지나간 뒤에는 MEMORY_S 동안
                       점점 나빠져(빨강 쪽으로) 사각지대로 돌아간다 (로봇은 지나가기만 한다)
가림(그 소스에서 칸이 물체 뒤인지)은 메시지에 소스별로 없어 칸을 본 소스 수(counts)가 0 이 아닌 칸만 「지금 보는」 칸으로 쓴다.
viewer.py 가 넣어 준다: VIEWS (labels 메시지의 views — 소스 · 자세 T · K · 크기 · kind), FIXED (지도를 만드는 고정 카메라 이름).
스트림(coverage 메시지)은 그대로 — 색 규칙만 3D 창에서 정한다. rerun 은 viewer.py 가 넘겨준다.
"""
from __future__ import annotations

import math
import time

PATH = "map/coverage"
GOOD_M, FAIR_M = 0.10, 0.30
COLORS = {"good": (60, 190, 90, 80), "fair": (235, 205, 40, 85), "poor": (220, 60, 60, 110)}
OCCUPIED = (150, 150, 150, 50)
MEMORY_S = 300.0             # 로봇이 본 칸을 이만큼 기억한다 (점점 나빠진다)
VIEWS: list = []             # 최근 시야들
FIXED: set = set()           # 고정 카메라 이름
SEEN: dict = {}              # 로봇 기억: 칸 → (오차 m, 본 시각, 소스)
_ROBOT_DEFAULT_H = 0.3


def err_pano(d_h, cam_h):
    """360 — 바닥 위 수평 위치 오차(m). d_h 수평 거리, cam_h 카메라 높이"""
    return (0.058 + 0.0053 * d_h) * d_h / max(cam_h, 0.5)


def err_depth_sensor(r):
    return 0.019 + 0.0022 * r * r


def err_robot(r, age_s=0.0):
    return (0.05 + 0.03 * r) + (FAIR_M * 1.5) * min(1.0, max(0.0, age_s) / MEMORY_S)


def _in_view(v, p):
    """원근 시야 안인가 (360 은 늘 참). v: views 항목, p: 지도 점 [x, y, z]"""
    if v.get("kind") == "pano" or not v.get("K"):
        return True
    T = v["T"]
    R = [[T[0][0], T[0][1], T[0][2]], [T[1][0], T[1][1], T[1][2]], [T[2][0], T[2][1], T[2][2]]]
    d = [p[0] - T[0][3], p[1] - T[1][3], p[2] - T[2][3]]
    c = [R[0][k] * d[0] + R[1][k] * d[1] + R[2][k] * d[2] for k in range(3)]     # Rᵀ d (카메라 좌표)
    if c[2] <= 0.2:
        return False
    K = v["K"]
    u = K[0][0] * c[0] / c[2] + K[0][2]
    w = K[1][1] * c[1] / c[2] + K[1][2]
    return 0 <= u < float(v.get("width") or 0) and 0 <= w < float(v.get("height") or 0)


def cell_error(p, views, fixed):
    """칸 중심 p 에서 지금 시야들 중 가장 작은 예상 오차 → (오차, 소스) 또는 (None, None)"""
    best = (None, None)
    for v in views or []:
        if not _in_view(v, p):
            continue
        T = v["T"]
        cx, cy, cz = T[0][3], T[1][3], T[2][3]
        dh = math.hypot(p[0] - cx, p[1] - cy)
        r = math.sqrt(dh * dh + (p[2] - cz) ** 2)
        src = str(v.get("source"))
        if src in fixed and (v.get("kind") == "pano" or not v.get("K")):
            e = err_pano(dh, cz - p[2])
        elif src in fixed:
            e = err_depth_sensor(r)
        else:
            e = err_robot(r)
        if best[0] is None or e < best[0]:
            best = (e, src)
    return best


def grade(e):
    if e is None or e >= FAIR_M:
        return "poor"
    return "good" if e < GOOD_M else "fair"


def summary(msg):
    """→ (사각지대 칸 수, 방 안 칸 수) — 예전 꼴 그대로 (아무도 안 본 칸 기준)"""
    known, counts = msg.get("known") or [], msg.get("counts") or []
    room, occ = msg.get("room") or [], msg.get("occupied") or []
    blind = total = 0
    for i in range(len(known)):
        in_room = room[i] if i < len(room) else known[i]
        if not in_room and not known[i]:
            continue
        total += 1
        if known[i]:
            blind += 0 if (i < len(counts) and counts[i]) else 1
        elif not (i < len(occ) and occ[i]):
            blind += 1
    return blind, total


def classify(msg, views=None, fixed=None, now=None):
    """coverage 메시지 → [(중심 [x, y], 등급 good|fair|poor|occupied, 오차, 소스)] (방 안 칸만)"""
    views = VIEWS if views is None else views
    fixed = FIXED if fixed is None else fixed
    now = time.time() if now is None else now
    nx, cell = int(msg.get("nx") or 0), float(msg.get("cell_m") or 0.25)
    x0, y0 = float(msg.get("x0") or 0.0), float(msg.get("y0") or 0.0)
    known, counts = msg.get("known") or [], msg.get("counts") or []
    room, occ = msg.get("room") or [], msg.get("occupied") or []
    out = []
    if not nx:
        return out
    for k in list(SEEN):                                   # 오래된 로봇 기억 지우기
        if now - SEEN[k][1] > MEMORY_S:
            del SEEN[k]
    for i, v in enumerate(known):
        in_room = room[i] if i < len(room) else v
        if not v and not in_room:
            continue
        c = [x0 + (i % nx + 0.5) * cell, y0 + (i // nx + 0.5) * cell]
        if not v and i < len(occ) and occ[i]:
            out.append((c, "occupied", None, None))
            continue
        e, src = (None, None)
        if v and i < len(counts) and counts[i]:
            e, src = cell_error([c[0], c[1], 0.0], views, fixed)
            if e is not None and src not in fixed:          # 로봇이 지금 보는 칸 — 기억해 둔다
                SEEN[i] = (e, now, src)
        if i in SEEN and (e is None or SEEN[i][0] < e):     # 로봇이 최근 본 칸 — 시간이 지날수록 나빠진다
            re_, t, s = SEEN[i]
            e2 = re_ + (FAIR_M * 1.5) * min(1.0, (now - t) / MEMORY_S)
            if e is None or e2 < e:
                e, src = e2, s
        out.append((c, grade(e), e, src))
    return out


def log(rr, msg):
    rr.log(PATH, rr.Clear(recursive=True))
    cells = classify(msg)
    if not cells:
        return
    cell = float(msg.get("cell_m") or 0.25)
    h = cell / 2.0 * 0.92                                  # 칸 사이 틈을 조금 둔다
    rr.log(PATH + "/cells", rr.Boxes3D(centers=[[c[0], c[1], 0.01] for c, _, _, _ in cells],
                                        half_sizes=[[h, h, 0.005]] * len(cells),
                                        colors=[OCCUPIED if g == "occupied" else COLORS[g] for _, g, _, _ in cells],
                                        fill_mode="solid"))
    n = {g: sum(1 for _, gg, _, _ in cells if gg == g) for g in ("good", "fair", "poor", "occupied")}
    a = cell * cell
    xs = [c[0] for c, _, _, _ in cells]
    ys = [c[1] for c, _, _, _ in cells]
    top = [(min(xs) + max(xs)) / 2.0, max(ys) + cell, 0.3]
    text = "믿을 만함 %.1f m² · 대략 %.1f m² · 사각지대 %.1f m² (예상 위치 오차 %d · %d cm 기준)" % (
        n["good"] * a, n["fair"] * a, n["poor"] * a, GOOD_M * 100, FAIR_M * 100)
    rr.log(PATH + "/summary", rr.Points3D([top], colors=[COLORS["poor"][:3]], radii=0.02, labels=[text]))
