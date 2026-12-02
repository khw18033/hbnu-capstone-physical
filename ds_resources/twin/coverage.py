"""트윈 지도 사각지대 — 바닥 칸마다 「몇 개 소스가 보고 있나」를 셈한다 (추정).

입력은 labels 메시지의 views (소스 시야: T 카메라 → 지도, K, width, height, kind pano|pinhole)와 지도 점.
  1) 바닥 칸: 지도 점 중 z < floor_z_max 인 점이 있는 칸을 known 으로 (점 전체의 xy 범위를 cell_m 칸으로 나눔)
  2) 칸 가운데(z=0.05)마다 소스별로 보임 판정 — pinhole 은 영상 안에 비치고 앞쪽 max_range 안, pano(360)는 max_range 안
  3) 가림: 카메라 → 칸 선분을 0.1 m 걸음으로 따라가며 장애물 점(z > floor_z_max)의 0.1 m 복셀에 닿으면 가림
     (칸 앞 0.3 m 와 카메라 바로 앞 0.2 m 는 보지 않는다 — 바닥 굴곡과 로봇 몸통)
→ kind "coverage" 메시지 (counts = 보고 있는 소스 수, 행 우선 iy*nx+ix). 깊이 추정 지도라 estimate: true.
"""
from __future__ import annotations

import math
import time

import numpy as np

VOXEL_M = 0.1            # 가림 판정 복셀 크기이자 선분 걸음
MAX_OCC_POINTS = 60000   # 가림 판정에 쓰는 장애물 점 수 상한 (넘으면 솎는다)
SKIP_NEAR_CELL_M = 0.3
SKIP_NEAR_CAM_M = 0.2
CELL_Z = 0.05
_B = 1 << 20             # 복셀 번호 → int64 열쇠
_OFF = 1 << 19


def _keys(ijk):
    ijk = ijk.astype(np.int64) + _OFF
    return (ijk[..., 0] * _B + ijk[..., 1]) * _B + ijk[..., 2]


def occupancy(points, floor_z_max, voxel=VOXEL_M, max_points=MAX_OCC_POINTS):
    """장애물 점(z > floor_z_max) → 정렬된 복셀 열쇠 배열"""
    obs = points[points[:, 2] > floor_z_max]
    if len(obs) > max_points:
        obs = obs[::int(math.ceil(len(obs) / float(max_points)))]
    if not len(obs):
        return np.zeros(0, np.int64)
    return np.unique(_keys(np.floor(obs / voxel)))


def _occluded(o, cells, occ, voxel=VOXEL_M):
    """카메라 o → 칸들 선분이 장애물 복셀을 지나나 → (M,) bool"""
    if not len(occ) or not len(cells):
        return np.zeros(len(cells), bool)
    v = cells - o
    L = np.linalg.norm(v, axis=1)
    d = v / np.maximum(L, 1e-9)[:, None]
    s = np.arange(SKIP_NEAR_CAM_M, max(float(L.max()) - SKIP_NEAR_CELL_M, SKIP_NEAR_CAM_M) + 1e-9, voxel)
    out = np.zeros(len(cells), bool)
    if not len(s):
        return out
    chunk = max(1, 400000 // len(s))                  # 한 번에 (칸 × 걸음) 이만큼만 — 메모리
    for a in range(0, len(cells), chunk):
        dd, LL = d[a:a + chunk], L[a:a + chunk]
        p = o + dd[:, None, :] * s[None, :, None]      # (m, S, 3)
        k = _keys(np.floor(p / voxel))
        i = np.clip(np.searchsorted(occ, k), 0, len(occ) - 1)
        hit = (occ[i] == k) & (s[None, :] < (LL - SKIP_NEAR_CELL_M)[:, None])
        out[a:a + chunk] = hit.any(axis=1)
    return out


def visible(view, cells, occ, max_range_m):
    """한 소스 시야가 칸들을 보나 → (M,) bool"""
    T = np.asarray(view["T"], np.float64)
    o, R = T[:3, 3], T[:3, :3]
    v = cells - o
    ok = np.linalg.norm(v, axis=1) <= max_range_m
    if view.get("kind") != "pano" and view.get("K") is not None:
        K = np.asarray(view["K"], np.float64)
        pc = v @ R                                     # 카메라 좌표 (R^T v)
        z = pc[:, 2]
        front = z > 1e-3
        zs = np.where(front, z, 1.0)
        u = K[0, 0] * pc[:, 0] / zs + K[0, 2]
        w = K[1, 1] * pc[:, 1] / zs + K[1, 2]
        ok &= front & (u >= 0) & (u < float(view["width"])) & (w >= 0) & (w < float(view["height"]))
    idx = np.nonzero(ok)[0]
    if len(idx):
        ok[idx[_occluded(o, cells[idx], occ)]] = False
    return ok


def hull_mask(xy, x0, y0, nx, ny, cell_m):
    """지도 점 xy 의 볼록 껍질 안에 드는 칸 (nx*ny bool) — 방 안 칸 후보 (cv2 없이)"""
    pts = np.unique(np.round(np.asarray(xy, np.float64), 2), axis=0)
    if len(pts) < 3:
        return np.zeros(nx * ny, bool)
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def half(ps):
        h = []
        for p in ps:
            while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                                   - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) <= 0:
                h.pop()
            h.append(p)
        return h
    hull = np.array(half(pts)[:-1] + half(pts[::-1])[:-1])           # 반시계 방향
    idx = np.arange(nx * ny)
    c = np.stack([x0 + (idx % nx + 0.5) * cell_m, y0 + (idx // nx + 0.5) * cell_m], 1)
    ok = np.ones(len(c), bool)
    for a, b in zip(hull, np.roll(hull, -1, axis=0)):
        ok &= ((b[0] - a[0]) * (c[:, 1] - a[1]) - (b[1] - a[1]) * (c[:, 0] - a[0])) >= -1e-9
    return ok


def compute(views, points, cell_m=0.25, max_range_m=8.0, floor_z_max=0.15, src=None, src_names=None,
            obstacle_z_max=2.0):
    """views (labels 메시지의 views) · 지도 점 (N,3) → kind "coverage" 메시지 dict.

    칸마다 (counts, known, room, occupied):
      known     어떤 카메라든 바닥 점을 남긴 칸
      counts    그 칸 바닥을 본 소스 수. 깊이로 지도를 만든 소스(src · src_names 로 안다)는 「그 소스가 실제로 바닥 점을
                남긴 칸」을 본 칸으로 센다(관측). 지도에 점이 없는 소스(로봇 카메라 등)는 시야와 가림 검사(visible)로 센다
      room      지도 점 xy 의 볼록 껍질 안 — 방 안 칸
      occupied  바닥 점은 없고 바닥 위 물체 점만 있는 칸 (가구 밑 · 위라 바닥을 볼 수 없는 칸)
    사각지대 · 정보가 필요한 칸 = room 이고 known 도 occupied 도 아닌 칸(아무 카메라도 못 본 곳) + known 인데 counts 0 인 칸"""
    msg = {"kind": "coverage", "schema": "twin/1", "ts_ms": int(time.time() * 1000), "cell_m": float(cell_m),
           "x0": 0.0, "y0": 0.0, "nx": 0, "ny": 0, "counts": [], "known": [], "room": [], "occupied": [],
           "estimate": True}
    pts = np.asarray(points if points is not None else np.zeros((0, 3)), np.float64).reshape(-1, 3)
    if not len(pts):
        return msg
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    nx = int(math.floor((pts[:, 0].max() - x0) / cell_m)) + 1
    ny = int(math.floor((pts[:, 1].max() - y0) / cell_m)) + 1

    def cell_of(q):
        ix = np.clip(((q[:, 0] - x0) / cell_m).astype(np.int64), 0, nx - 1)
        iy = np.clip(((q[:, 1] - y0) / cell_m).astype(np.int64), 0, ny - 1)
        return iy * nx + ix
    floor_m = pts[:, 2] < floor_z_max
    known = np.zeros(nx * ny, np.int64)
    known[cell_of(pts[floor_m])] = 1
    occupied = np.zeros(nx * ny, np.int64)
    obs_m = (~floor_m) & (pts[:, 2] < obstacle_z_max)
    occupied[cell_of(pts[obs_m])] = 1
    occupied[known == 1] = 0
    room = hull_mask(pts[:, :2], x0, y0, nx, ny, cell_m).astype(np.int64)
    counts = np.zeros(nx * ny, np.int64)
    srcs = None if src is None else np.asarray(src).reshape(-1)
    names = list(src_names or [])
    kidx = np.nonzero(known)[0]
    occ = None
    for view in views or []:
        name = view.get("source")
        if srcs is not None and name in names and len(srcs) == len(pts):
            sid = names.index(name)
            mine = floor_m & (srcs == sid)
            if mine.any():                               # 관측: 그 소스가 바닥 점을 남긴 칸
                seen = np.zeros(nx * ny, np.int64)
                seen[cell_of(pts[mine])] = 1
                counts += seen
                continue
        if not len(kidx):
            continue
        try:                                            # 깊이 없는 소스(로봇 카메라) — 시야와 가림 검사
            if occ is None:
                occ = occupancy(pts, floor_z_max)
            cells = np.stack([x0 + (kidx % nx + 0.5) * cell_m, y0 + (kidx // nx + 0.5) * cell_m,
                              np.full(len(kidx), CELL_Z)], axis=1)
            counts[kidx] += visible(view, cells, occ, max_range_m)
        except (KeyError, TypeError, ValueError):
            continue                                   # 시야 정보가 모자란 소스는 건너뛴다
    unseen = room.astype(bool) & (known == 0) & (occupied == 0)
    msg.update(x0=round(x0, 4), y0=round(y0, 4), nx=nx, ny=ny, counts=counts.tolist(), known=known.tolist(),
               room=room.tolist(), occupied=occupied.tolist(),
               blind=int(unseen.sum() + ((known == 1) & (counts == 0)).sum()))
    return msg
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    nx = int(math.floor((pts[:, 0].max() - x0) / cell_m)) + 1
    ny = int(math.floor((pts[:, 1].max() - y0) / cell_m)) + 1
    known = np.zeros(nx * ny, np.int64)
    fl = pts[pts[:, 2] < floor_z_max]
    if len(fl):
        ix = np.clip(((fl[:, 0] - x0) / cell_m).astype(np.int64), 0, nx - 1)
        iy = np.clip(((fl[:, 1] - y0) / cell_m).astype(np.int64), 0, ny - 1)
        known[iy * nx + ix] = 1
    counts = np.zeros(nx * ny, np.int64)
    kidx = np.nonzero(known)[0]
    if len(kidx) and views:
        cells = np.stack([x0 + (kidx % nx + 0.5) * cell_m, y0 + (kidx // nx + 0.5) * cell_m,
                          np.full(len(kidx), CELL_Z)], axis=1)
        occ = occupancy(pts, floor_z_max)
        for view in views:
            try:
                counts[kidx] += visible(view, cells, occ, max_range_m)
            except (KeyError, TypeError, ValueError):
                continue                               # 시야 정보가 모자란 소스는 건너뛴다
    msg.update(x0=round(x0, 4), y0=round(y0, 4), nx=nx, ny=ny, counts=counts.tolist(), known=known.tolist())
    return msg
