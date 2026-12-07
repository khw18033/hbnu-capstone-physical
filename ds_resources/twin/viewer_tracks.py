"""3D 창 궤적 통계 그림 — kind "track_stats" 메시지(tracks.stats_message)를 map/tracks 에.

heat   머문 시간 열지도 — 종류별 map/tracks/heat/<종류>, 바닥(z=0.02) 점, 색은 log(초) (파랑 → 노랑 → 빨강), 반지름 heat_m/2
dwell  오래 머문 칸 — map/tracks/dwell/<종류>, 위 열 개에 「머묾 12분」 이름표
gates  드나드는 칸 — map/tracks/gates/<종류>, 「들어옴 n · 나감 m」 이름표
익명 통계만 (개인 궤적 없음). 메시지는 5분에 한 번 이하라 올 때마다 통째로 다시 그린다. rerun 은 viewer.py 가 넘겨준다.
"""
from __future__ import annotations

import math

PATH = "map/tracks"
Z = 0.02
DWELL_COLOR = (255, 200, 40)
GATE_COLORS = {"in": (60, 200, 90), "out": (230, 70, 70), "both": (120, 160, 255)}
LABEL_TOP = 10


def ramp(f):
    """0..1 → (r, g, b) 파랑 → 노랑 → 빨강"""
    f = max(0.0, min(1.0, float(f)))
    if f < 0.5:
        a = f / 0.5
        return int(40 + 215 * a), int(80 + 175 * a), int(220 * (1 - a))
    a = (f - 0.5) / 0.5
    return 255, int(255 * (1 - a) + 40 * a), 0


def _min(s):
    s = float(s)
    return "%.1f시간" % (s / 3600) if s >= 3600 else ("%.0f분" % (s / 60) if s >= 60 else "%.0f초" % s)


def log(rr, msg):
    rr.log(PATH, rr.Clear(recursive=True))
    hm = float(msg.get("heat_m") or 0.25)
    for kd, k in (msg.get("kinds") or {}).items():
        occ = k.get("occupy") or []
        if occ:
            vmax = math.log1p(max(c[2] for c in occ)) or 1.0
            rr.log("%s/heat/%s" % (PATH, kd), rr.Points3D([[c[0], c[1], Z] for c in occ],
                                                          colors=[ramp(math.log1p(c[2]) / vmax) for c in occ],
                                                          radii=hm / 2.0))
        dw = k.get("dwell") or []
        if dw:
            rr.log("%s/dwell/%s" % (PATH, kd), rr.Points3D(
                [[c[0], c[1], Z + 0.01] for c in dw], colors=[DWELL_COLOR] * len(dw),
                radii=[hm / 4.0] * len(dw),
                labels=["%s 머묾 %s" % (kd, _min(c[2])) if i < LABEL_TOP else "" for i, c in enumerate(dw)]))
        gs = k.get("gates") or []
        if gs:
            rr.log("%s/gates/%s" % (PATH, kd), rr.Points3D(
                [[g[0], g[1], Z + 0.03] for g in gs],
                colors=[GATE_COLORS["both" if g[2] and g[3] else ("in" if g[2] else "out")] for g in gs],
                radii=[0.06 + 0.02 * min(5.0, math.log1p(g[2] + g[3])) for g in gs],
                labels=["들어옴 %d · 나감 %d" % (g[2], g[3]) if i < LABEL_TOP else "" for i, g in enumerate(gs)]))
