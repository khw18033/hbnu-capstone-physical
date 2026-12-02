"""3D 창 Wi-Fi 그림 — kind "wifi" 메시지를 map/wifi 에.

AP 는 위쪽에 큰 점과 이름표, 기기마다 신호로 추정한 위치(삼변측량은 점과 오차 원, AP 하나 · 둘이면 가장 센 AP 둘레 고리)를
신호 세기 색(강 초록, 중 주황, 약 빨강)으로. 이름표 「소스 Wi-Fi -58 dBm (SSID)」. 신호 세기 시계열은 hud/wifi/<소스>/dbm.
rerun 은 viewer.py 가 넘겨준다 (이 모듈은 rerun 없이 import 된다).
"""
from __future__ import annotations

import math

PATH = "map/wifi"
LEVEL_COLORS = {"강": (60, 190, 90), "중": (235, 170, 40), "약": (220, 60, 60), None: (150, 150, 150)}
AP_COLOR = (120, 120, 255)
TAG_Z = 2.4             # 신호 막대와 이름표 높이 (벽 위)
#: 3D 창이 아는 소스 위치 {이름: [x, y, z]} — viewer.py 가 wifi 메시지를 그리기 전에 채운다(고정 카메라 자세, 최근 로봇 위치).
#: 메시지에 자리(at)가 없는 기기도 이것으로 지도에 놓는다. 스트림 내용은 그대로 두고 3D 창에서만 쓴다 (2026-12-02)
KNOWN: dict = {}
DEVICE_COLOR = (90, 200, 255)


def ap_guess(points):
    """[(xy, 거리 m)] — 같은 AP 에 붙은 기기들의 자리와 신호로 잰 거리 → AP 추정 자리 (x, y) 또는 None.
    셋 이상은 최소제곱 삼변측량, 둘은 두 원이 가장 가까운 점, 하나는 None (그 기기 둘레 고리만). 정확하지 않다"""
    pts = [(float(p[0]), float(p[1]), float(d)) for p, d in points if d is not None]
    if len(pts) >= 3:
        x0, y0, d0 = pts[0]
        A, b = [], []
        for x, y, d in pts[1:]:
            A.append([2 * (x - x0), 2 * (y - y0)])
            b.append(d0 ** 2 - d ** 2 + x ** 2 - x0 ** 2 + y ** 2 - y0 ** 2)
        try:
            import numpy as np
            sol, *_ = np.linalg.lstsq(np.asarray(A, float), np.asarray(b, float), rcond=None)
            return float(sol[0]), float(sol[1])
        except Exception:  # noqa: BLE001
            return None
    if len(pts) == 2:
        (x1, y1, d1), (x2, y2, d2) = pts
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-6:
            return None
        t = max(0.0, min(1.0, (L + d1 - d2) / (2 * L)))   # 두 원 사이 선분 위, 거리 비율로
        return x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
    return None


def _ring(c, r, z=0.04, n=48):
    return [[c[0] + r * math.cos(a), c[1] + r * math.sin(a), z] for a in (2 * math.pi * i / n for i in range(n + 1))]


def label_of(d):
    if d.get("error"):
        return "%s Wi-Fi 읽지 못함" % d["source"]
    s = "%s Wi-Fi %s dBm" % (d["source"], "?" if d.get("signal_dbm") is None else "%.0f" % d["signal_dbm"])
    return s + (" (%s)" % d["ssid"] if d.get("ssid") else "")


#: Wi-Fi 신호 — 위치를 아는 기기(고정 카메라 · 로봇)가 잰 신호로 방의 신호 세기를 **예측**한다 (2026-12-02).
#: Wi-Fi 로 기기 · AP 위치를 그리지 않는다. 표시는 문제 있을 때만:
#:   글(wifi_status)   늘 — 「Wi-Fi 양호 · 예측 a ~ b dBm · 잰 곳 N」 또는 「약한 구역 …」
#:   map/wifi_warn     약한 곳(< WEAK) 자홍 굵은 점선 테두리 + 빗금, 보통(< MID) 가는 테두리 — 사각지대 색과 겹치지 않는 색
#:   map/wifi_heat     전체 예측 덮개 (파랑, 강할수록 진함 × 측정에서 멀수록 흐림) — 처음엔 꺼 둠
HEAT_CELL_M = 0.5
HEAT_KEEP = 30           # 칸마다 최근 표본 수
HEAT: dict = {}          # (ix, iy) → [dBm …]
TOP: dict = {}           # 위에서 본 지도 좌표 (viewer.py 가 넣어 준다 — 2D 칸에도 경고 테두리)
GRID_M = 0.25
CONF_M = 2.0             # 측정에서 이만큼 멀어지면 확신 1/e
CONF_MIN = 0.25          # 이보다 확신이 낮은 곳은 경고하지 않는다 (아직 안 잰 곳)
MID_DBM, WEAK_DBM = -60.0, -72.0
WARN = (255, 64, 217)    # 자홍 — 사각지대(빨강 · 주황 · 초록 · 회색)에 없는 색


def heat_add(xy, dbm, cell=HEAT_CELL_M, keep=HEAT_KEEP):
    k = (int(math.floor(float(xy[0]) / cell)), int(math.floor(float(xy[1]) / cell)))
    v = HEAT.setdefault(k, [])
    v.append(float(dbm))
    del v[:-keep]
    return k


def heat_cells(cell=HEAT_CELL_M):
    """→ [(중심 xy, 중앙값 dBm, 표본 수)]"""
    out = []
    for (ix, iy), v in sorted(HEAT.items()):
        if v:
            med = sorted(v)[len(v) // 2]
            out.append(([(ix + 0.5) * cell, (iy + 0.5) * cell], med, len(v)))
    return out


def predict(cells, grid=GRID_M, margin=4.0):
    """측정 칸들 → 예측 격자 {x0, y0, nx, ny, pred[ny][nx], conf[ny][nx], ap, fit_db} 또는 None.
    전파 감쇠(로그 거리) 모형 pred = A − 10 n log10(d) — AP 자리를 격자로 찾고 A · n 은 최소제곱. 측정 칸이 3 개 미만이거나
    한자리에 몰려 있으면 None (모형을 믿을 수 없다)"""
    import numpy as np
    if len(cells) < 3:
        return None
    P = np.array([c[0] for c in cells], float)
    D = np.array([c[1] for c in cells], float)
    if float(np.max(np.ptp(P, axis=0))) < 1.0:
        return None
    lo, hi = P.min(0) - margin, P.max(0) + margin
    best = None
    for ax in np.arange(lo[0], hi[0] + 1e-6, 0.5):
        for ay in np.arange(lo[1], hi[1] + 1e-6, 0.5):
            d = np.maximum(np.hypot(P[:, 0] - ax, P[:, 1] - ay), 0.3)
            X = np.stack([np.ones_like(d), -10.0 * np.log10(d)], 1)
            sol, *_ = np.linalg.lstsq(X, D, rcond=None)
            A, n = float(sol[0]), float(np.clip(sol[1], 1.5, 4.0))
            err = float(np.sqrt(np.mean((A - 10 * n * np.log10(d) - D) ** 2)))
            if best is None or err < best[0]:
                best = (err, ax, ay, A, n)
    err, ax, ay, A, n = best
    xs = np.arange(lo[0], hi[0], grid)
    ys = np.arange(lo[1], hi[1], grid)
    GX, GY = np.meshgrid(xs + grid / 2, ys + grid / 2)
    pred = A - 10 * n * np.log10(np.maximum(np.hypot(GX - ax, GY - ay), 0.3))
    dist = np.min(np.hypot(GX[..., None] - P[:, 0], GY[..., None] - P[:, 1]), axis=-1)
    conf = np.exp(-dist / CONF_M)
    return {"x0": float(xs[0]), "y0": float(ys[0]), "nx": len(xs), "ny": len(ys), "grid": grid, "pred": pred,
            "conf": conf, "ap": (ax, ay), "fit_db": err, "n_meas": len(cells)}


def outline(mask, x0, y0, g):
    """칸 집합(불리언 격자)의 바깥 테두리 선분들 [[(x,y),(x,y)] …]"""
    segs = []
    ny, nx = mask.shape
    for j in range(ny):
        for i in range(nx):
            if not mask[j, i]:
                continue
            x, y = x0 + i * g, y0 + j * g
            if j == 0 or not mask[j - 1, i]:
                segs.append([(x, y), (x + g, y)])
            if j == ny - 1 or not mask[j + 1, i]:
                segs.append([(x, y + g), (x + g, y + g)])
            if i == 0 or not mask[j, i - 1]:
                segs.append([(x, y), (x, y + g)])
            if i == nx - 1 or not mask[j, i + 1]:
                segs.append([(x + g, y), (x + g, y + g)])
    return segs


def status(field, cells):
    """글 한 줄 + 경고 칸 수 → (글, 약한 칸 수, 보통 칸 수)"""
    if not cells:
        return "Wi-Fi: 위치를 아는 기기의 신호가 아직 없음", 0, 0
    if field is None:
        ds = [m for _, m, _ in cells]
        lv = "양호" if min(ds) >= MID_DBM else ("보통" if min(ds) >= WEAK_DBM else "약함")
        return "Wi-Fi %s · 잰 곳 %d칸 %d ~ %d dBm (측정이 한자리에 몰려 예측은 아직)" % (lv, len(cells), min(ds), max(ds)), 0, 0
    import numpy as np
    known = field["conf"] >= CONF_MIN
    pr = field["pred"][known]
    weak = int(np.sum(known & (field["pred"] < WEAK_DBM)))
    mid = int(np.sum(known & (field["pred"] < MID_DBM) & (field["pred"] >= WEAK_DBM)))
    area = known.sum() * field["grid"] ** 2
    head = "Wi-Fi 약한 구역 %.1f m²" % (weak * field["grid"] ** 2) if weak else (
        "Wi-Fi 보통 구역 %.1f m²" % (mid * field["grid"] ** 2) if mid else "Wi-Fi 양호")
    return ("%s · 예측 %d ~ %d dBm (잰 곳 근처 %.0f m², 측정 %d칸, 모형 오차 %.1f dB) · 그 밖은 아직 안 잰 곳"
            % (head, pr.min(), pr.max(), area, field["n_meas"], field["fit_db"])), weak, mid


def heat_color(dbm):
    lv = "강" if dbm >= -60 else ("중" if dbm >= -72 else "약")
    r, g, b = LEVEL_COLORS[lv]
    return (r, g, b, 120)


def log(rr, msg):
    """kind "wifi" — 기기 자리(고정 카메라 · 로봇 위치) 위에 신호 막대와 연결 정보, 신호 시계열, 예측 신호와 경고.
    Wi-Fi 로 기기 · AP 위치를 추정해 그리지 않는다 (2026-12-02)"""
    rr.log(PATH, rr.Clear(recursive=True))
    for d in msg.get("devices") or []:
        src = d["source"]
        if not d.get("at") and src in KNOWN:             # 메시지에 자리가 없으면 3D 창이 아는 소스 위치로
            d = dict(d, at=[round(float(v), 3) for v in KNOWN[src]])
        col = LEVEL_COLORS.get(d.get("level"), LEVEL_COLORS[None])
        base = "%s/devices/%s" % (PATH, src)
        if d.get("at"):                                  # 위치를 아는 기기 — 그 자리 위에 신호 막대와 연결 정보
            x, y, z = d["at"]
            if d.get("signal_dbm") is not None:
                heat_add((x, y), d["signal_dbm"])
            bars = {"강": 3, "중": 2, "약": 1}.get(d.get("level"), 0)
            top = max(z + 0.75, TAG_Z)                   # 벽(3D 창은 2 m 까지 그림) 위로 — 로봇 표시와 같은 높이
            rr.log(base + "/pole", rr.LineStrips3D([[[x, y, z], [x, y, top]]], colors=[col], radii=0.015))
            for k in range(3):
                h = 0.08 * (k + 1)
                c = col if k < bars else (90, 90, 90)
                rr.log("%s/bars/%d" % (base, k), rr.Boxes3D(centers=[[x + 0.10 * (k - 1), y, top + 0.05 + h / 2]],
                                                             half_sizes=[[0.035, 0.02, h / 2]], colors=[c],
                                                             fill_mode="solid"))
            extra = []
            if d.get("freq_mhz"):
                extra.append("%.1f GHz" % (d["freq_mhz"] / 1000.0))
            if d.get("tx_mbps"):
                extra.append("%.0f Mbps" % d["tx_mbps"])
            rr.log(base + "/info", rr.Points3D([[x, y, top + 0.40]], colors=[col], radii=0.03,
                                               labels=[label_of(d) + (" " + ", ".join(extra) if extra else "")]))
        if d.get("signal_dbm") is not None:
            rr.log("hud/wifi/%s/dbm" % src, rr.Scalars(float(d["signal_dbm"])))
    draw_prediction(rr)


def draw_prediction(rr):
    import numpy as np
    cells = heat_cells()
    field = predict(cells)
    text, weak_n, mid_n = status(field, cells)
    rr.log("wifi_status", rr.TextDocument(text))
    rr.log("map/wifi_warn", rr.Clear(recursive=True))
    rr.log("map/wifi_heat", rr.Clear(recursive=True))
    if TOP.get("done"):
        rr.log("top/wifi_warn", rr.Clear(recursive=True))
    if field is None:
        return
    g, x0, y0 = field["grid"], field["x0"], field["y0"]
    known = field["conf"] >= CONF_MIN
    for name, mask, rad in (("weak", known & (field["pred"] < WEAK_DBM), 0.03),
                            ("mid", known & (field["pred"] < MID_DBM) & (field["pred"] >= WEAK_DBM), 0.012)):
        if not mask.any():
            continue
        segs = outline(mask, x0, y0, g)
        rr.log("map/wifi_warn/%s" % name, rr.LineStrips3D([[[a[0], a[1], 0.06], [b[0], b[1], 0.06]] for a, b in segs],
                                                          colors=[WARN], radii=rad))
        if name == "weak":                               # 빗금 — 칸마다 대각선 하나 (바탕은 칠하지 않는다)
            ys, xs = np.nonzero(mask)
            hatch = [[[x0 + i * g, y0 + j * g, 0.06], [x0 + (i + 1) * g, y0 + (j + 1) * g, 0.06]] for j, i in zip(ys, xs)]
            rr.log("map/wifi_warn/weak/hatch", rr.LineStrips3D(hatch, colors=[WARN], radii=0.008))
            c = [x0 + (xs.mean() + 0.5) * g, y0 + (ys.mean() + 0.5) * g, 0.4]
            rr.log("map/wifi_warn/weak/label", rr.Points3D([c], colors=[WARN], radii=0.02,
                                                           labels=["Wi-Fi 약함 (예측 < %d dBm)" % WEAK_DBM]))
        if TOP.get("done"):                              # 위에서 본 2D 지도에도 같은 테두리
            t = TOP
            uv = lambda p: [(t["y_max"] - p[1]) / t["res"], (t["x_max"] - p[0]) / t["res"]]
            rr.log("top/wifi_warn/%s" % name, rr.LineStrips2D([[uv(a), uv(b)] for a, b in segs], colors=[WARN],
                                                               radii=1.5 if name == "weak" else 0.7))
    a = np.clip((field["pred"] + 75.0) / 35.0, 0, 1) * field["conf"]          # 전체 덮개 — 처음엔 꺼 둔 map/wifi_heat
    ys, xs = np.nonzero(a > 0.08)
    if len(xs):
        h = g / 2.0
        rr.log("map/wifi_heat", rr.Boxes3D(centers=[[x0 + (i + 0.5) * g, y0 + (j + 0.5) * g, 0.04] for j, i in zip(ys, xs)],
                                           half_sizes=[[h, h, 0.005]] * len(xs),
                                           colors=[(40, 115, 255, int(200 * a[j, i])) for j, i in zip(ys, xs)],
                                           fill_mode="solid"))
