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
            for bgr, depth, K, T_rig_cam in lz.views_of(self.prov, fr):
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
            self.T, self.method = pick[1], "feature_match"
            spread = float(max(np.linalg.norm(f[1][:3, 3] - mid) for f in near))
            tmap.set_source_pose(self.name, self.T, frame="%s/rig" % self.name, method="feature_match",
                                 provider=self.prov.name, ts_ms=fr.get("ts_ms"))
            self.log("%s: 지도에 놓음 (특징점 매칭, 인라이어 %d, 흩어짐 %.2f m) — 틀리면 config/twin_poses.json 으로 준다"
                     % (self.name, pick[0], spread))
        self.parts = (parts, fr.get("ts_ms") or 0)
        return self.reintegrate(tmap)

    def reintegrate(self, tmap):
        if self.T is None or self.parts is None:
            return 0
        parts, ts = self.parts
        return sum(tmap.integrate(self.name, pts, cols, self.T @ np.asarray(T_rc), ts) for pts, cols, T_rc in parts)

    def close(self):
        self.stop.set()
