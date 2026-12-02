"""여러 고정 카메라로 지도 하나 — 첫 카메라가 지도 좌표를 정하고, 나머지는 그 지도에 놓는다.

둘째 이후 고정 카메라(ExtraCamera)
  1) 영상을 스레드로 받는다 (sources.live — 깊이 송출이나 MJPEG)
  2) 자세: config/twin_poses.json 에 손으로 적은 값이 있으면 그것(4×4, 카메라 rig → 지도). 없으면 첫 지도의 키프레임에
     특징점 매칭(localize.RobotLocalizer.solve)으로 맞춘다. 고정 카메라라 몇 번 맞춘 값의 가운데 것을 한 번 정해 쓴다.
  3) 자세가 정해지면 그 provider 의 점을 같은 지도(TwinMap)에 소스 이름으로 더한다.
자동 매칭이 틀리거나 안 되면(장면이 반복되거나 겹치는 곳이 적을 때) twin_poses.json 으로 자세를 준다:
  {"realsense": [[r11, r12, r13, tx], [r21, …], [r31, …], [0, 0, 0, 1]]}
"""
from __future__ import annotations

import json
import math
import threading
from collections import deque
from pathlib import Path

import numpy as np

from ds_resources.twin import localize as lz
from ds_resources.twin import sources
from ds_resources.twin.providers import load as load_provider

REPO = Path(__file__).resolve().parents[2]
#: 둘째 이후 고정 카메라 — 초당 몇 장 받나, 몇 장을 합치나 (2026-12-02 녹화본 비교: 6 m + 공간 필터 + 중앙값 5장이
#: 바닥 면적 +28 %, 장 사이 흔들림 9 mm → 거의 0, 바닥 평탄도 차 0.07 cm)
LIVE_FPS = 3.0
FUSE_FRAMES = 5
MIN_FRAC = 0.3


LEVEL_MIN_PAIRS = 12      # 바닥 먼저 맞추기: 3D 짝이 이만큼 넘어야
LEVEL_INLIER_M = 0.15     # 수평 위치가 이 안으로 맞는 짝을 인라이어로
LEVEL_Z_M = 0.30          # 높이도 이 안이어야 (같은 물체의 같은 곳)


def level_T(parts):
    """깊이 카메라 자기 점으로 바닥 평면 → T_level (rig → 바닥이 z=0 · z 가 위인 좌표, 수평 방향은 임의) 또는 None.
    RealSense 는 바닥을 실측하므로 높이 · 숙임 · 옆 기울기가 cm 단위로 정확하다 (360 지도 축척 오차와 무관)"""
    from ds_resources.twin import geometry
    from ds_resources.twin.runner import fit_floor
    rig = [geometry.transform(np.asarray(T), p) for p, _, T in parts if len(p)]
    if not rig:
        return None
    try:
        T, n, d, ratio = fit_floor(rig, geometry.UP_HINT_OPTICAL, 4.0)
    except Exception:  # noqa: BLE001
        return None
    return None if ratio < 0.05 else np.asarray(T, float)


def rigid2d(a, b):
    """수평 짝 a → b (N,2) 최소제곱 회전 + 이동 → (yaw 라디안, t (2,))"""
    ca, cb = a.mean(0), b.mean(0)
    H = (a - ca).T @ (b - cb)
    yaw = math.atan2(H[0, 1] - H[1, 0], H[0, 0] + H[1, 1])
    R = np.array([[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]])
    return yaw, cb - R @ ca


def level_place(pairs_lev, pairs_map, iters=300, rng=None):
    """바닥에 맞춘 깊이 점(pairs_lev) ↔ 지도 점(pairs_map) 3D 짝 → (yaw, t, 인라이어 수, 수평 오차 m) 또는 None.
    높이 · 기울기는 이미 바닥으로 정했으니 수평 위치와 방향만 RANSAC 으로 푼다"""
    a = np.asarray(pairs_lev, float)
    b = np.asarray(pairs_map, float)
    if len(a) < LEVEL_MIN_PAIRS:
        return None
    rng = rng or np.random.default_rng(0)
    zok = np.abs(a[:, 2] - b[:, 2]) < LEVEL_Z_M
    best = None
    for _ in range(iters):
        i, j = rng.choice(len(a), 2, replace=False)
        if np.linalg.norm(a[i, :2] - a[j, :2]) < 0.3:
            continue
        yaw, t = rigid2d(a[[i, j], :2], b[[i, j], :2])
        R = np.array([[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]])
        err = np.linalg.norm(a[:, :2] @ R.T + t - b[:, :2], axis=1)
        inl = (err < LEVEL_INLIER_M) & zok
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None or best.sum() < LEVEL_MIN_PAIRS // 2:
        return None
    yaw, t = rigid2d(a[best, :2], b[best, :2])
    R = np.array([[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]])
    rmse = float(np.sqrt(np.mean(np.sum((a[best, :2] @ R.T + t - b[best, :2]) ** 2, 1))))
    return yaw, t, int(best.sum()), rmse


def level_solve(loc, views, T_level):
    """깊이 카메라 장들 + 지도 키프레임 → T_map_rig (바닥 먼저, 수평만 특징점) 와 인라이어 · 오차, 또는 None"""
    from ds_resources.twin import register as rg
    with loc.lock:
        kfs = list(loc.kfs)
    if not kfs:
        return None
    A, B = [], []
    with loc.mlock:
        M = loc._matcher()
        for bgr, depth, K, T_rig_cam in views:
            f = M.extract(bgr)
            P, ok = rg.lift(M.keypoints(f), depth, K, None, max_rel_spread=0.05, dmin=0.3, dmax=6.0)
            Tl = T_level @ np.asarray(T_rig_cam)
            Pl = P @ Tl[:3, :3].T + Tl[:3, 3]
            for kf in kfs:
                m, _sc = M.match_idx(f, kf["f"])
                if len(m) == 0:
                    continue
                good = ok[m[:, 0]] & kf["ok"][m[:, 1]]
                A.append(Pl[m[good, 0]])
                B.append(kf["P"][m[good, 1]])
    if not A:
        return None
    res = level_place(np.concatenate(A), np.concatenate(B))
    if res is None:
        return None
    yaw, t, n, rmse = res
    T2 = np.eye(4)
    T2[:2, :2] = [[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]
    T2[:2, 3] = t
    return T2 @ T_level, n, rmse


def icp_refine(parts, T, tmap, iters=15, match_m=0.4, max_move_m=1.0):
    """바닥은 그대로 두고 수평 위치 · 방향만 점끼리 맞춘다 (지도 점에 가까운 짝으로 rigid2d 반복).
    저장 데이터(연구실): RealSense ↔ 360 거리 중앙값 22.0 → 13.9 cm, 10 cm 안 15 → 33 % (2026-12-02).
    나아지지 않거나 너무 많이 움직이면 그대로 → (T, 결과 dict 또는 None)"""
    try:
        from scipy.spatial import cKDTree
    except ImportError:
        return T, None
    from ds_resources.twin import geometry
    xyz = tmap.voxels()[0]
    if len(xyz) < 1000:
        return T, None
    tree = cKDTree(np.asarray(xyz[:: max(1, len(xyz) // 300000)], np.float64))
    A = np.concatenate([geometry.transform(T @ np.asarray(Tc), p) for p, _, Tc in parts if len(p)])
    A = A[(A[:, 2] > 0.1) & (A[:, 2] < 2.0)][::3]                  # 바닥 빼고 (바닥은 이미 맞음)
    if len(A) < 200:
        return T, None
    d0, _ = tree.query(A)
    med0 = float(np.median(d0[d0 < 0.5])) if (d0 < 0.5).any() else None
    Tacc = np.eye(4)
    B = A.copy()
    for _ in range(iters):
        d, j = tree.query(B)
        m = d < match_m
        if m.sum() < 50:
            break
        yaw, t = rigid2d(B[m, :2], tree.data[j[m], :2])
        R2 = np.eye(4)
        R2[:2, :2] = [[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]
        R2[:2, 3] = t
        B = B @ R2[:3, :3].T + R2[:3, 3]
        Tacc = R2 @ Tacc
    d1, _ = tree.query(B)
    med1 = float(np.median(d1[d1 < 0.5])) if (d1 < 0.5).any() else None
    move = float(np.hypot(*Tacc[:2, 3]))
    if med0 is None or med1 is None or med1 >= med0 or move > max_move_m:
        return T, None
    return Tacc @ T, {"before_cm": round(med0 * 100, 1), "after_cm": round(med1 * 100, 1), "move_m": round(move, 2)}


def median_depth(frames, min_frac=MIN_FRAC):
    """깊이 장들 → 화소별 중앙값 (0 은 없음으로 보고 뺀다). 값 있는 장이 min_frac 미만인 화소는 0"""
    if len(frames) == 1:
        return np.asarray(frames[0], np.float32)
    st = np.stack([np.asarray(f, np.float32) for f in frames])
    st = np.where(st > 0, st, np.nan)
    cnt = np.sum(~np.isnan(st), axis=0)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # 모두 없는 화소
        md = np.nanmedian(st, axis=0)
    md = np.where(cnt >= max(1, int(np.ceil(min_frac * len(frames)))), md, 0.0)
    return np.nan_to_num(md).astype(np.float32)
POSES = REPO / "config" / "twin_poses.json"
NEED_FIXES = 3          # 서로 AGREE_M 안에서 맞은 자세가 이만큼 모이면 정한다
AGREE_M = 0.5
MAX_FIXES = 15


def manual_pose(name, path=POSES):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        T = np.asarray(doc[name], np.float64)
        return T if T.shape == (4, 4) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class ExtraCamera:
    def __init__(self, spec, log=print, poses=POSES, live=True):
        prov_name, src = spec.split("=", 1)
        self.name = src if not src.startswith("http") else prov_name
        self.log = log
        self.url = sources.resolve_live(src) if live else src
        calib = None
        if live:
            try:
                if sources.ensure_live(self.url, log=log):
                    import atexit
                    atexit.register(sources.stop_started)
                calib = sources.live_calib(self.url)
            except Exception as e:  # noqa: BLE001 — 송출이 아직 없으면 나중에 다시
                log("%s: 보정값을 못 받음 (%s) — 송출을 확인하세요" % (self.name, e))
        self.prov = load_provider(prov_name, {"calib": calib} if calib else {})
        self.T = manual_pose(self.name, poses)
        self.method = "manual" if self.T is not None else None
        self.fixes = []
        self.latest = None
        self.recent = deque(maxlen=FUSE_FRAMES)          # 최근 깊이 장들 — 중앙값으로 합쳐 잡음을 줄인다
        self.parts = None
        self.stop = threading.Event()
        self.thread = None
        if self.T is not None:
            log("%s: 자세를 twin_poses.json 에서 읽음" % self.name)

    def start(self):
        def run():
            try:
                for fr in sources.live(self.url, fps=LIVE_FPS, stop=self.stop.is_set):
                    self.latest = fr
                    if fr.get("depth_m") is not None:
                        self.recent.append(np.asarray(fr["depth_m"], np.float32))
            except Exception as e:  # noqa: BLE001
                self.log("%s: 영상 받기 멈춤 (%s)" % (self.name, e))
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def views(self):
        return lz.views_of(self.prov, self.latest) if self.latest is not None else []

    def fused(self):
        """최근 장들의 화소별 중앙값 깊이 (값 있는 장이 MIN_FRAC 넘는 화소만). 장이 하나면 그것"""
        q = list(getattr(self, "recent", None) or [])
        if not q:
            return None
        return median_depth(q)

    def step(self, tmap, loc):
        """최근 장으로 자세를 찾거나(아직이면) 점을 더한다 → 더한 복셀 수"""
        fr = self.latest
        if fr is None:
            return 0
        fd = self.fused()
        if fd is not None and fd.shape == np.asarray(fr.get("depth_m")).shape:
            fr = dict(fr, depth_m=fd)                    # 점은 합친 깊이로 (매칭 · 자세는 색 영상이라 같다)
        parts = self.prov.points(fr)
        if self.T is None:
            best = None
            # 1) 바닥 먼저 — 자기 깊이로 높이 · 기울기, 특징점은 수평 위치 · 방향만 (2026-12-02: 360 지도에 바로 PnP 로
            #    맞추면 높이 · 기울기가 틀어져 RealSense 바닥이 지도 바닥보다 30~50 cm 위에 놓였다)
            T_level = level_T(parts)
            if T_level is not None:
                got = level_solve(loc, lz.views_of(self.prov, fr), T_level)
                if got is not None:
                    T, n_in, rmse = got
                    best = (n_in, T)
                    self.level = {"inliers": n_in, "rmse_m": round(rmse, 3)}
            for bgr, depth, K, T_rig_cam in ([] if best is not None else lz.views_of(self.prov, fr)):
                res = loc.solve(bgr, K)
                if isinstance(res, str):
                    continue
                if best is None or res["n_inliers"] > best[0]:
                    best = (res["n_inliers"], res["T_map_cam"] @ np.linalg.inv(np.asarray(T_rig_cam)))
            if best is None:
                return 0
            self.fixes = (self.fixes + [best])[-MAX_FIXES:]
            if len(self.fixes) < NEED_FIXES:
                return 0
            pos = np.array([T[:3, 3] for _, T in self.fixes])
            mid = np.median(pos, axis=0)
            near = [f for f, p in zip(self.fixes, pos) if np.linalg.norm(p - mid) <= AGREE_M]
            if len(near) < NEED_FIXES:                 # 서로 맞지 않는다 — 틀린 짝일 수 있어 더 모은다
                return 0
            pick = max(near, key=lambda f: f[0])
            T_new = pick[1]
            if getattr(self, "level", None):                 # 바닥 먼저로 놓았으면 점끼리 수평으로 다듬는다 (ICP)
                T_new, icp = icp_refine(parts, T_new, tmap)
                if icp:
                    self.level["icp"] = icp
            self.T, self.method = T_new, ("floor+feature_match" if getattr(self, "level", None) else "feature_match")
            spread = float(max(np.linalg.norm(f[1][:3, 3] - mid) for f in near))
            tmap.set_source_pose(self.name, self.T, frame="%s/rig" % self.name, method=self.method,
                                 provider=self.prov.name, ts_ms=fr.get("ts_ms"))
            self.log("%s: 지도에 놓음 (%s, 인라이어 %d, 흩어짐 %.2f m%s) — 틀리면 config/twin_poses.json 으로 준다"
                     % (self.name, self.method, pick[0], spread,
                        (", 점 맞춤 %s → %s cm" % (self.level["icp"]["before_cm"], self.level["icp"]["after_cm"]))
                        if getattr(self, "level", None) and self.level.get("icp") else ""))
        self.parts = (parts, fr.get("ts_ms") or 0)
        return self.reintegrate(tmap)

    def reintegrate(self, tmap):
        if self.T is None or self.parts is None:
            return 0
        parts, ts = self.parts
        return sum(tmap.integrate(self.name, pts, cols, self.T @ np.asarray(T_rc), ts) for pts, cols, T_rc in parts)

    def close(self):
        self.stop.set()
