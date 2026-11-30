"""디지털 트윈 지도의 기하 — 깊이 → 점군, 바닥 평면 정합, 지도 좌표 (numpy 만).

좌표 약속
- 카메라(광학) 좌표: x 오른쪽, y 아래, z 앞 (OpenCV · librealsense 와 같다). 단위 m.
- map 좌표: 원점 = 카메라 바로 아래 바닥, z 위, x = 카메라 정면을 바닥에 투영한 방향, y = z × x (왼쪽).
- 평면: n·p + d = 0, |n| = 1. fit_floor_plane 은 n 이 위(카메라 쪽)를 보게 맞춘다 → d = 카메라 높이(> 0).
"""
from __future__ import annotations

import numpy as np

#: 광학 좌표에서 '위' 의 어림 (카메라가 대략 수평일 때 -y)
UP_HINT_OPTICAL = (0.0, -1.0, 0.0)


def backproject(depth_m, fx, fy, cx, cy, stride=2):
    """깊이 지도(m, 0·NaN = 없음) → 광학 좌표 점 (N,3) float32. stride 화소마다 하나씩."""
    d = np.asarray(depth_m, dtype=np.float32)[::stride, ::stride]
    h, w = d.shape
    v, u = np.mgrid[0:h, 0:w]
    u = (u * stride).astype(np.float32)
    v = (v * stride).astype(np.float32)
    ok = np.isfinite(d) & (d > 0)
    z = d[ok]
    x = (u[ok] - cx) * z / fx
    y = (v[ok] - cy) * z / fy
    return np.stack([x, y, z], axis=1).astype(np.float32)


def _plane_from_3(p):
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    ln = np.linalg.norm(n, axis=1)
    ok = ln > 1e-9
    n[ok] /= ln[ok, None]
    d = -np.einsum("ij,ij->i", n, p[:, 0])
    return n, d, ok


def _refine(points, n, d, thresh):
    """인라이어로 최소제곱(SVD) 다시 맞춘다 — 방향은 원래 n 쪽으로."""
    inl = np.abs(points @ n + d) < thresh
    if inl.sum() >= 3:
        q = points[inl].astype(np.float64)
        c = q.mean(axis=0)
        _, _, vt = np.linalg.svd(q - c, full_matrices=False)
        n2 = vt[-1]
        if n2 @ n < 0:
            n2 = -n2
        n, d = n2, -float(n2 @ c)
        inl = np.abs(points @ n + d) < thresh
    return n, d, inl


def fit_floor_plane(points_m, *, up_hint=UP_HINT_OPTICAL, max_tilt_deg=40.0, thresh_m=0.03,
                    iters=1000, max_points=60000, rng=None):
    """RANSAC 으로 바닥 평면을 찾는다 → (normal(3,), d, inlier_ratio).

    벽을 바닥으로 잡지 않도록 법선이 up_hint 에서 max_tilt_deg 안인 평면만 본다(카메라는 고정이고 대략 수평).
    책상 윗면 같은 높은 수평면보다 바닥을 고르도록,
    인라이어 최다 평면을 고르되, 그와 평행하고 20 cm 넘게 낮은 큰 평면이 있으면 그것을 고른다. 없으면 ValueError.
    normal 은 위(카메라 쪽)를 보고 d = 카메라 높이(m).
    """
    pts = np.asarray(points_m, dtype=np.float64)
    pts = pts[np.isfinite(pts).all(axis=1)]
    if len(pts) < 3:
        raise ValueError("점이 3개보다 적다")
    rng = np.random.default_rng(0) if rng is None else rng
    sample = pts if len(pts) <= max_points else pts[rng.choice(len(pts), max_points, replace=False)]
    up = np.asarray(up_hint, dtype=np.float64)
    up /= np.linalg.norm(up)
    cos_max = np.cos(np.deg2rad(max_tilt_deg))

    idx = rng.integers(0, len(sample), size=(iters, 3))
    n, d, ok = _plane_from_3(sample[idx])
    flip = (n @ up) < 0                        # 법선을 위로
    n[flip] *= -1
    d[flip] *= -1
    ok &= (n @ up) >= cos_max
    if not ok.any():
        raise ValueError("수평에 가까운 평면 후보가 없다 (up_hint · max_tilt_deg 확인)")
    n, d = n[ok], d[ok]
    # 후보마다 인라이어 수 (덩어리로 계산해 메모리를 누른다)
    counts = np.empty(len(n), dtype=np.int64)
    for s in range(0, len(n), 64):
        r = np.abs(sample @ n[s:s + 64].T + d[s:s + 64])
        counts[s:s + 64] = (r < thresh_m).sum(axis=0)
    best = counts.max()
    if best < 3:
        raise ValueError("평면 인라이어가 없다")
    k = int(np.argmax(counts))
    # 책상 윗면을 피한다: 최고 평면과 거의 평행(5° 안)하고 20 cm 넘게 낮으면서 인라이어가 최고의 60% 넘는
    # 평면이 있으면 그것(그중 인라이어 최다)이 바닥이다. 기울기만 다른 같은 평면은 평행 조건에서 빠진다.
    par = (n @ n[k]) >= np.cos(np.deg2rad(5.0))
    low = np.flatnonzero(par & (d > d[k] + 0.2) & (counts >= 0.6 * best))
    if len(low):
        k = int(low[np.argmax(counts[low])])
    nk, dk, _ = _refine(sample, n[k], float(d[k]), thresh_m)
    nk, dk, _ = _refine(sample, nk, dk, thresh_m)
    if dk < 0:                                  # 카메라가 평면 아래에 있다 — 법선을 뒤집는다
        nk, dk = -nk, -dk
    inl = np.abs(pts @ nk + dk) < thresh_m
    return nk.astype(np.float64), float(dk), float(inl.mean())


def T_map_cam_from_floor(normal, d, forward=(0.0, 0.0, 1.0)):
    """바닥 평면(카메라 좌표) → T_map_cam (4,4). p_map = T_map_cam @ p_cam."""
    n = np.asarray(normal, dtype=np.float64)
    n = n / np.linalg.norm(n)
    d = float(d) / 1.0
    f = np.asarray(forward, dtype=np.float64)
    x = f - (f @ n) * n
    if np.linalg.norm(x) < 1e-6:               # 바로 아래를 보는 카메라 — 영상 위쪽(-y)을 정면으로
        f = np.array([0.0, -1.0, 0.0])
        x = f - (f @ n) * n
    x /= np.linalg.norm(x)
    y = np.cross(n, x)
    R_map_cam = np.stack([x, y, n], axis=0)    # 행 = map 축을 카메라 좌표로
    p0 = -d * n                                # 카메라 발밑 (map 원점)
    T = np.eye(4)
    T[:3, :3] = R_map_cam
    T[:3, 3] = -R_map_cam @ p0
    return T


def transform(T, points):
    """(4,4) 로 (N,3) 점을 옮긴다."""
    p = np.asarray(points)
    return (p @ np.asarray(T)[:3, :3].T + np.asarray(T)[:3, 3]).astype(p.dtype, copy=False)


def quat_xyzw(R):
    """회전 행렬 → 사원수 [x, y, z, w]."""
    R = np.asarray(R, dtype=np.float64)[:3, :3]
    tr = np.trace(R)
    if tr > 0:
        s = np.sqrt(tr + 1.0) * 2
        w, x, y, z = 0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = np.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        w, x, y, z = (R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = np.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        w, x, y, z = (R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s
    else:
        s = np.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        w, x, y, z = (R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s
    q = np.array([x, y, z, w])
    return (q / np.linalg.norm(q)).tolist()


def pose_dict(T):
    """(4,4) → {xyz, quat_xyzw} (twin/1 의 T_map_frame)."""
    T = np.asarray(T, dtype=np.float64)
    return {"xyz": [round(float(v), 5) for v in T[:3, 3]], "quat_xyzw": [round(v, 6) for v in quat_xyzw(T)]}


def matrix_from_pose(pose):
    """{xyz, quat_xyzw} → (4,4)."""
    x, y, z, w = pose["quat_xyzw"]
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = pose["xyz"]
    return T
