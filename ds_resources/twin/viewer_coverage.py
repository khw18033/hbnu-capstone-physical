"""3D 창 사각지대 그림 — kind "coverage" 메시지를 map/coverage 에 바닥 칸으로.

칸 색: 방 안인데 아무 카메라도 못 본 칸(사각지대, 정보가 필요한 곳)과 바닥은 있지만 지금 보는 소스가 없는 칸 빨강,
하나만 보는 칸 주황, 둘 이상 초록, 물체가 있어 바닥이 안 보이는 칸 옅은 회색. 방 밖 칸은 그리지 않는다.
rerun 은 viewer.py 가 넘겨준다 (이 모듈은 rerun 없이 import 된다).
"""
from __future__ import annotations

PATH = "map/coverage"
COLORS = {0: (220, 60, 60, 110), 1: (235, 170, 40, 90), 2: (60, 190, 90, 70)}


def color_of(n):
    return COLORS[min(int(n), 2)]


OCCUPIED = (150, 150, 150, 50)


def summary(msg):
    """→ (사각지대 칸 수, 방 안 칸 수)"""
    known, counts = msg.get("known") or [], msg.get("counts") or []
    room, occ = msg.get("room") or [], msg.get("occupied") or []
    n = len(known)
    blind = 0
    total = 0
    for i in range(n):
        in_room = room[i] if i < len(room) else known[i]
        if not in_room and not known[i]:
            continue
        total += 1
        if known[i]:
            blind += 0 if (i < len(counts) and counts[i]) else 1
        elif not (i < len(occ) and occ[i]):
            blind += 1
    return blind, total


def log(rr, msg):
    rr.log(PATH, rr.Clear(recursive=True))
    nx, cell = int(msg.get("nx") or 0), float(msg.get("cell_m") or 0.25)
    x0, y0 = float(msg.get("x0") or 0.0), float(msg.get("y0") or 0.0)
    known, counts = msg.get("known") or [], msg.get("counts") or []
    room, occ = msg.get("room") or [], msg.get("occupied") or []
    if not nx:
        return
    centers, colors = [], []
    for i, v in enumerate(known):
        in_room = room[i] if i < len(room) else v
        if not v and not in_room:
            continue                                   # 방 밖
        if v:
            col = color_of(counts[i] if i < len(counts) else 0)
        elif i < len(occ) and occ[i]:
            col = OCCUPIED                             # 물체가 있어 바닥이 안 보임
        else:
            col = COLORS[0]                            # 아무도 못 본 방 안 칸 — 정보가 필요한 곳
        centers.append([x0 + (i % nx + 0.5) * cell, y0 + (i // nx + 0.5) * cell, 0.01])
        colors.append(col)
    if not centers:
        return
    h = cell / 2.0 * 0.92                              # 칸 사이 틈을 조금 둔다
    rr.log(PATH + "/cells", rr.Boxes3D(centers=centers, half_sizes=[[h, h, 0.005]] * len(centers), colors=colors,
                                        fill_mode="solid"))
    blind, total = summary(msg)
    xs = [c[0] for c in centers]
    ys = [c[1] for c in centers]
    top = [(min(xs) + max(xs)) / 2.0, max(ys) + cell, 0.3]
    text = "사각지대 %d칸 (추정)" % blind + (" / 방 안 %d칸" % total if total else "")
    rr.log(PATH + "/summary", rr.Points3D([top], colors=[COLORS[0][:3]], radii=0.02, labels=[text]))
