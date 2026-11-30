"""땅 위 경로점 → 장 픽셀 투영 (가정 카메라 · 보정 아님). 표준 라이브러리만 쓴다 — core 시험에서도 돈다."""
import math


def project_ground(points_xy, width, height, cam):
    """로봇 기준 땅 위 점 [(x 앞, y 왼쪽)] → 장 픽셀 [(u, v)] (보이지 않으면 None). 가정 카메라."""
    h = float(cam.get("height_m", 0.3))
    pitch = math.radians(float(cam.get("pitch_deg", 0.0)))
    hfov = math.radians(float(cam.get("hfov_deg", 90.0)))
    proj = cam.get("projection", "pinhole")
    cx, cy = width / 2.0, height / 2.0
    out = []
    for x, y in points_xy:
        # 카메라 좌표 (X 오른쪽, Y 아래, Z 앞) — 땅은 카메라보다 h 아래
        X, Y, Z = -y, h, x
        # 아래로 pitch 만큼 숙임: 광축 기준으로 돌린다
        Yc = Y * math.cos(pitch) - Z * math.sin(pitch)
        Zc = Y * math.sin(pitch) + Z * math.cos(pitch)
        if proj == "equidistant":
            f = (width / 2.0) / (hfov / 2.0)
            rho = math.hypot(X, Yc)
            theta = math.atan2(rho, Zc)
            if theta >= hfov / 2.0 * 1.05 or rho < 1e-9:
                out.append(None if rho >= 1e-9 else [cx, cy])
                continue
            r = f * theta
            u, v = cx + r * X / rho, cy + r * Yc / rho
        else:
            if Zc <= 1e-3:
                out.append(None)
                continue
            f = (width / 2.0) / math.tan(hfov / 2.0)
            u, v = cx + f * X / Zc, cy + f * Yc / Zc
        out.append([round(u, 1), round(v, 1)] if (-width <= u <= 2 * width and -height <= v <= 2 * height) else None)
    return out
