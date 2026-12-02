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


def log(rr, msg):
    rr.log(PATH, rr.Clear(recursive=True))
    for a in msg.get("aps") or []:
        x, y, z = a["xyz"]
        rr.log("%s/aps/%s" % (PATH, a["name"]), rr.Points3D([[x, y, z]], colors=[AP_COLOR], radii=0.12,
                                                            labels=["AP %s" % a["name"]]))
        rr.log("%s/aps/%s/pole" % (PATH, a["name"]), rr.LineStrips3D([[[x, y, 0.0], [x, y, z]]], colors=[AP_COLOR],
                                                                     radii=0.01))
    by_ap = {}                                           # 같은 AP(가린 BSSID · SSID)에 붙은, 자리를 아는 기기들
    for d in msg.get("devices") or []:
        src = d["source"]
        if not d.get("at") and src in KNOWN:             # 메시지에 자리가 없으면 3D 창이 아는 소스 위치로
            d = dict(d, at=[round(float(v), 3) for v in KNOWN[src]])
        if d.get("at") and d.get("ap_dist_m") is not None and (d.get("bssid") or d.get("ssid")):
            by_ap.setdefault(d.get("bssid") or d.get("ssid"), []).append((d["at"][:2], d["ap_dist_m"]))
        col = LEVEL_COLORS.get(d.get("level"), LEVEL_COLORS[None])
        est = d.get("est") or {}
        base = "%s/devices/%s" % (PATH, src)
        if est.get("method") == "trilateration" and est.get("xyz"):
            p = est["xyz"]
            rr.log(base + "/position", rr.Points3D([p], colors=[col], radii=0.12, labels=[label_of(d) + " (추정)"]))
            rr.log(base + "/error", rr.LineStrips3D([_ring(p, float(est.get("radius_m") or 1.0))], colors=[col],
                                                     radii=0.015))
        elif est.get("method") == "ring" and est.get("center"):
            c = est["center"]
            rr.log(base + "/ring", rr.LineStrips3D([_ring(c, float(est["radius_m"]))], colors=[col], radii=0.02,
                                                    labels=[label_of(d) + " (이 원 어딘가)"]))
        if d.get("at"):                                  # 지도에 놓인 기기 — 그 자리 위에 신호 막대와 연결 정보
            x, y, z = d["at"]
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
            if d.get("ap_dist_m") is not None:
                extra.append("AP까지 약 %.1f m" % d["ap_dist_m"])
            rr.log(base + "/info", rr.Points3D([[x, y, top + 0.40]], colors=[col], radii=0.03,
                                               labels=[label_of(d) + (" " + ", ".join(extra) if extra else "")]))
            rr.log(base + "/device", rr.Points3D([[x, y, max(0.05, z)]], colors=[DEVICE_COLOR], radii=0.09,
                                                 labels=["Wi-Fi 기기 %s" % src]))     # 바닥 쪽 기기 자리
            if d.get("ap_dist_m") and not est.get("xyz"):    # AP 위치를 모르면 「연결된 AP 는 이 원 어딘가」
                rr.log(base + "/ap_ring", rr.LineStrips3D([_ring([x, y], float(d["ap_dist_m"]), z=max(0.05, z))],
                                                          colors=[col], radii=0.012,
                                                          labels=["연결된 AP (약 %.1f m 안)" % d["ap_dist_m"]]))
        if d.get("signal_dbm") is not None:
            rr.log("hud/wifi/%s/dbm" % src, rr.Scalars(float(d["signal_dbm"])))
    if not (msg.get("aps") or []):                       # AP 자리를 모르면 기기들의 신호 거리로 어림 (2 대 이상)
        for k, (key, pts) in enumerate(sorted(by_ap.items())):
            g = ap_guess(pts)
            if g is None:
                continue
            rr.log("%s/ap_guess/%d" % (PATH, k), rr.Points3D([[g[0], g[1], TAG_Z]], colors=[AP_COLOR], radii=0.12,
                                                             labels=["AP 추정 (기기 %d대 신호, 부정확)" % len(pts)]))
            rr.log("%s/ap_guess/%d/pole" % (PATH, k), rr.LineStrips3D([[[g[0], g[1], 0.0], [g[0], g[1], TAG_Z]]],
                                                                    colors=[AP_COLOR], radii=0.01))
