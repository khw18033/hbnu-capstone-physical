"""가짜 장면 (시험 · 시연용) — 바닥 + 상자(+ 책상판) 를 고정 카메라로 본 깊이 · 컬러 지도를 광선 투사로 만든다."""
from __future__ import annotations

import json
import os

import cv2
import numpy as np

W, H, FX, FY, CX, CY = 160, 120, 110.0, 110.0, 80.0, 60.0


def cam_pose(height=1.2, pitch_deg=15.0):
    """T_map_cam: 카메라가 (0,0,height) 에서 +x 를 보며 pitch 만큼 아래를 본다."""
    p = np.deg2rad(pitch_deg)
    f = np.array([np.cos(p), 0.0, -np.sin(p)])
    r = np.array([0.0, -1.0, 0.0])
    dn = np.cross(f, r)
    T = np.eye(4)
    T[:3, :3] = np.stack([r, dn, f], axis=1)
    T[:3, 3] = [0, 0, height]
    return T


def render(T_map_cam, boxes=(((2.0, -0.4, 0.0), (2.6, 0.4, 0.5)),), w=W, h=H, fx=FX, fy=FY, cx=CX, cy=CY,
           floor=True):
    """깊이(m, 광학 z) 와 컬러(BGR). 바닥은 회색 격자, 상자는 빨강."""
    v, u = np.mgrid[0:h, 0:w].astype(np.float64)
    dirs = np.stack([(u - cx) / fx, (v - cy) / fy, np.ones_like(u)], -1).reshape(-1, 3)   # z=1 이면 t=깊이
    R, o = T_map_cam[:3, :3], T_map_cam[:3, 3]
    dm = dirs @ R.T
    t = np.full(len(dm), np.inf)
    col = np.zeros((len(dm), 3), np.uint8)
    if floor:
        with np.errstate(divide="ignore", invalid="ignore"):
            tf = -o[2] / dm[:, 2]
        ok = (dm[:, 2] < -1e-6) & (tf > 0)
        t[ok] = tf[ok]
        hit = o + dm * np.where(ok, tf, 0)[:, None]
        chk = ((np.floor(hit[:, 0] * 2) + np.floor(hit[:, 1] * 2)) % 2).astype(bool)
        col[ok] = np.where(chk[ok, None], [90, 90, 90], [170, 170, 170])
    for lo, hi in boxes:
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        with np.errstate(divide="ignore", invalid="ignore"):
            t1, t2 = (lo - o) / dm, (hi - o) / dm
        tmin = np.nanmax(np.minimum(t1, t2), axis=1)
        tmax = np.nanmin(np.maximum(t1, t2), axis=1)
        ok = (tmax >= tmin) & (tmin > 0) & (tmin < t)
        t[ok] = tmin[ok]
        col[ok] = [40, 40, 220]
    depth = np.where(np.isfinite(t), t, 0).reshape(h, w).astype(np.float32)
    return depth, col.reshape(h, w, 3)


def calib(w=W, h=H, fx=FX, fy=FY, cx=CX, cy=CY):
    intr = {"width": w, "height": h, "fx": fx, "fy": fy, "ppx": cx, "ppy": cy, "model": "none", "coeffs": [0] * 5}
    return {"depth_scale_m": 0.001, "depth": dict(intr), "color": dict(intr), "T_color_depth": np.eye(4).tolist()}


def write_recording(folder, n=8, T_map_cam=None, noise_m=0.0, seed=0, **kw):
    """realsense 녹화 형식으로 쓴다 (rgbd.jsonl · depth/*.png · frames/*.jpg · calib.json)."""
    T = cam_pose() if T_map_cam is None else T_map_cam
    rng = np.random.default_rng(seed)
    os.makedirs(os.path.join(folder, "depth"), exist_ok=True)
    os.makedirs(os.path.join(folder, "frames"), exist_ok=True)
    depth, color = render(T, **kw)
    with open(os.path.join(folder, "calib.json"), "w") as f:
        json.dump(calib(), f)
    with open(os.path.join(folder, "rgbd.jsonl"), "w") as f:
        for i in range(n):
            d = depth + (rng.normal(0, noise_m, depth.shape).astype(np.float32) if noise_m else 0)
            d = np.where(depth > 0, d, 0)
            cv2.imwrite(os.path.join(folder, "depth/%d.png" % i), np.round(d * 1000).astype(np.uint16))
            cv2.imwrite(os.path.join(folder, "frames/%d.jpg" % i), color, [cv2.IMWRITE_JPEG_QUALITY, 95])
            f.write(json.dumps({"n": i, "host_ts": 1000.0 + i * 0.2, "sensor_ts_ms": 1000000.0 + i * 200,
                                "frame_file": "frames/%d.jpg" % i, "depth_file": "depth/%d.png" % i}) + "\n")
    return T
