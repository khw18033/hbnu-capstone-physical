"""로봇 영상 → 지도 점 (2026-12-02) — 위치를 특징점 매칭으로 잘 맞춘 장만 깊이 모델로 점을 만들어 지도에 더한다.

저장 데이터 시험 (360 지도 + 같은 시간대 로봇 영상, 깊이 DA3 metric):
  EP   위치 찾기 91 %, 지도와 거리 중앙값 4.3 cm, 10 cm 안 75 %, 새 바닥 2.6 m², 깊이 약 80 ms/장
  Go1  어안 화각 가정 110° 로 위치 찾기 88 %, 지도와 맞는지 거른 뒤 중앙값 5.8 cm (거른 장 50/105)
흐름
  1) 위치 특정(localize.RobotLocalizer)이 인라이어 GOOD_INLIERS 넘게 맞춘 장을 captures 에 넣는다 (로봇당 EVERY_S 마다 하나)
  2) 러너 본 스레드가 꺼내 깊이 모델을 돌린다 — 360 과 같은 모델을 쓰고, 같은 모델을 두 스레드가 동시에 쓰지 않는다
     (2026-12-02 CUDA error: unknown error 로 러너가 죽은 일)
  3) 지도와 맞는지 본다(accept): 지도에서 MATCH_M 안인 점이 OVERLAP_MIN 넘고 그 거리 중앙값이 GATE_M 이하인 장만
  4) 벽 뒤로 나간 점 거르기(keep): 지도에서 FAR_M 넘게 떨어지고 카메라에서 NEAR_M 넘게 먼 점은 버린다
     (가까운 새 바닥 · 사각지대는 남는다)
  5) 로봇마다 최근 KEEP 장만 쥐고, 지도를 새로 지을 때 다시 더한다. 소스 이름은 로봇 이름 — 3D 창 map/cloud/<로봇>
주행 기록으로만 계산한 위치에서는 점을 만들지 않는다(위치가 덜 정확하다).
"""
from __future__ import annotations

import time
from collections import deque

import numpy as np

EVERY_S = 5.0        # 로봇당 이 간격에 한 장까지
KEEP = 20            # 로봇마다 쥐는 장 수
RANGE_M = (0.3, 4.0)
STRIDE = 4
MATCH_M = 0.5
OVERLAP_MIN = 0.3
GATE_M = 0.10
FAR_M = 0.5
NEAR_M = 2.5


def backproject(depth, K, stride=STRIDE):
    h, w = depth.shape[:2]
    v, u = np.mgrid[0:h:stride, 0:w:stride]
    z = depth[::stride, ::stride]
    x = (u - K[0, 2]) / K[0, 0] * z
    y = (v - K[1, 2]) / K[1, 1] * z
    return np.stack([x, y, z], -1).reshape(-1, 3), (v.reshape(-1), u.reshape(-1))


def gate(nn_dist, dist_cam, overlap_min=OVERLAP_MIN, gate_m=GATE_M, match_m=MATCH_M, far_m=FAR_M, near_m=NEAR_M):
    """지도와의 거리(nn_dist) · 카메라 거리 → (이 장을 받나, 남길 점 마스크, 겹친 점 거리 중앙값)"""
    nn_dist = np.asarray(nn_dist)
    ov = nn_dist < match_m
    med = float(np.median(nn_dist[ov])) if ov.any() else None
    ok = bool(len(nn_dist)) and ov.mean() >= overlap_min and med is not None and med <= gate_m
    keep = ~((nn_dist > far_m) & (np.asarray(dist_cam) > near_m))
    return ok, keep, med


class RobotPoints:
    """captures → 지도 점. depth_fn() 은 (bgr, fov_x) → (info, depth, K) 를 돌려주는 함수를 준다(늦게 적재)"""

    def __init__(self, depth_fn, log=print):
        self.depth_fn = depth_fn
        self.log = log
        self.store = {}
        self.stats = {}

    def _map_tree(self, tmap):
        from scipy.spatial import cKDTree
        xyz = tmap.voxels()[0]
        if len(xyz) > 400000:
            xyz = xyz[:: len(xyz) // 400000 + 1]
        return cKDTree(np.asarray(xyz, np.float64)) if len(xyz) else None

    def step(self, captures, tmap, now=None):
        """쌓인 captures 를 처리한다 → 더한 장 수"""
        if not captures:
            return 0
        latest = {}
        while captures:                                   # 로봇마다 가장 최근 것 하나만
            c = captures.popleft()
            latest[c[0]] = c
        fn = self.depth_fn()
        if fn is None:
            return 0
        tree = self._map_tree(tmap)
        if tree is None:
            return 0
        added = 0
        for name, (_, img, K, T, ts) in latest.items():
            st = self.stats.setdefault(name, {"tries": 0, "added": 0, "rejected": 0, "ms": None})
            st["tries"] += 1
            t0 = time.perf_counter()
            fov = 2.0 * np.degrees(np.arctan(img.shape[1] / 2.0 / K[0, 0]))
            _info, depth, _K = fn(img, fov_x=fov)
            depth = np.asarray(depth, np.float32)
            if depth.shape[:2] != img.shape[:2]:
                import cv2
                depth = cv2.resize(depth, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST)
            pts, (vv, uu) = backproject(depth, np.asarray(K, float))
            r = pts[:, 2]
            ok = (r > RANGE_M[0]) & (r < RANGE_M[1])
            pts, vv, uu = pts[ok], vv[ok], uu[ok]
            T = np.asarray(T, float)
            pm = pts @ T[:3, :3].T + T[:3, 3]
            nn, _ = tree.query(pm, k=1)
            accept, keep, med = gate(nn, np.linalg.norm(pts, axis=1))
            st["ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if not accept:
                st["rejected"] += 1
                continue
            cols = img[vv[keep], uu[keep]][:, ::-1].astype(np.uint8)     # 로봇 영상의 실제 색 (RGB)
            self.store.setdefault(name, deque(maxlen=KEEP)).append((pts[keep], cols, T, int(ts * 1000)))
            tmap.integrate(name, pts[keep], cols, T, int(ts * 1000))
            st["added"] += 1
            st["median_cm"] = round(med * 100, 1)
            added += 1
        return added

    def reintegrate(self, tmap):
        """지도를 새로 지었다 — 쥐고 있던 로봇 점을 다시 더한다"""
        for name, q in self.store.items():
            for pts, cols, T, ts in q:
                tmap.integrate(name, pts, cols, T, ts)
