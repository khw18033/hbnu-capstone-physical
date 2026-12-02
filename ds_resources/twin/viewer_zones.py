"""3D 창: 구역 경보(kind "zones") 그리기 — viewer.py 가 DRAWERS 로 늦게 불러 log(rr, msg, t) 를 부른다.

map/zones/<이름>/outline : 바닥(z 0.02) 위 다각형 테두리
map/zones/<이름>/fill    : 안쪽 빗금(0.2 m 간격 가로줄) — 채운 듯 보이게 (오목 다각형도 된다)
경보면 빨강으로 0.5 초마다 밝게 · 어둡게 깜빡이고 이름표 「경보: <이름> (<든 것>)」, 평소엔 구역 색을 어둡게.
rerun 은 부르는 쪽이 넘긴다 (여기서 import 하지 않는다).
"""
from __future__ import annotations

import time

Z = 0.02
HATCH_M = 0.2
ALERT = [255, 40, 40]


def _dim(c, k):
    return [int(max(0, min(255, v * k))) for v in c[:3]]


def hatch(poly, step=HATCH_M, z=Z):
    """다각형 안을 y 방향으로 step 마다 가로지르는 선분들 (짝홀 규칙)"""
    ys = [p[1] for p in poly]
    lo, hi = min(ys), max(ys)
    out = []
    n = len(poly)
    y = lo + step / 2.0
    while y < hi:
        xs = []
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if (y1 > y) != (y2 > y):
                xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for a, b in zip(xs[0::2], xs[1::2]):
            out.append([[a, y, z], [b, y, z]])
        y += step
    return out


def label_of(z):
    if not z.get("alert"):
        return z.get("name", "")
    names = sorted({h.get("name", "") for h in z.get("hits") or []})
    return "경보: %s (%s)" % (z.get("name", ""), ", ".join(names))


def log(rr, msg, t=None):
    t = time.time() if t is None else t
    bright = int(t / 0.5) % 2 == 0
    for z in msg.get("zones") or []:
        poly = z.get("polygon") or []
        if len(poly) < 3:
            continue
        base = "map/zones/%s" % z.get("name", "zone")
        if z.get("alert"):
            line = ALERT if bright else _dim(ALERT, 0.45)
            fill = line + [150 if bright else 70]
            radius = 0.05
        else:
            col = z.get("color") or [255, 160, 0]
            line = _dim(col, 0.7)
            fill = _dim(col, 0.5) + [60]
            radius = 0.03
        ring = [[float(p[0]), float(p[1]), Z] for p in poly] + [[float(poly[0][0]), float(poly[0][1]), Z]]
        rr.log(base + "/outline", rr.LineStrips3D([ring], colors=[line], radii=radius, labels=[label_of(z)],
                                                  show_labels=True))
        rr.log(base + "/fill", rr.LineStrips3D(hatch(poly), colors=[fill], radii=0.012))
