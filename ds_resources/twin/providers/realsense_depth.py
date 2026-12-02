"""realsense_depth — RealSense 실측 깊이 → 점군, 색은 공장 외부 파라미터로 컬러 화소에 투영해 입힌다.

cfg:
  calib       녹화의 calib.json 내용(dict) 또는 그 경로 — depth/color intrinsics, depth_scale_m, T_color_depth
  stride      깊이 화소 간격 (기본 2 → 848x480 에서 장당 약 10만 점)
  min_depth_m / max_depth_m   믿는 거리 (기본 0.3 / 4.0 — D455 는 멀수록 오차가 거리² 로 는다. 4 m 넘는 바닥은
              실측에서 휘고 두꺼워져 지도를 흐린다)
  edge_rel    물체 가장자리의 '날아다니는 화소'(앞뒤 깊이가 섞인 화소) 거르기: 5x5 중앙값과 상대 차가
              이보다 크면 버린다 (기본 0.03, 0 이면 끈다).
  disc_rel    깊이 불연속(앞 물체와 뒤 배경의 경계) 거르기: 4 이웃과의 깊이 차가 disc_rel × z 를 넘는 화소와
              그 바로 옆 화소를 버린다 (기본 0.04, 0 이면 끈다). edge_rel 이 못 잡는 넓은 경계 띠를 잡는다.
  grazing_deg 면의 법선과 시선이 이 각보다 벌어진(시선에 거의 나란한) 화소를 버린다 (기본 0 = 끔, 켜면 80~84).
              실측(pi6, 2026-11-30)에서 장마다 쌓을 때는 차이가 작고 장당 약 20 ms 를 더 써서 기본은 끈다.
              시간 융합(러너 기본)에서는 융합된 한 장에만 부르므로 러너가 켠다(--grazing-deg 84, grazing_step 4).
  grazing_step 법선을 잴 이웃 간격(화소, 기본 2). 4 면 굽은 면에 등고선 같은 구멍을 덜 낸다.
              위에서 본 지도의 '카메라에서 뻗는 쐐기' 는 잡음이 아니라 고정 카메라 한 대의 가림 그림자다
              (앞의 의자 · 책상 다리 사이로 보이는 바닥 · 책상만 남는다).
T_rig_cam = I (rig = 깊이 이미저).
"""
import json

import cv2
import numpy as np

from ..geometry import backproject


def _scaled(intr, w, h):
    """보정 해상도와 받은 영상 해상도가 다르면 intrinsics 를 비례로 줄인다."""
    sx, sy = w / float(intr["width"]), h / float(intr["height"])
    return intr["fx"] * sx, intr["fy"] * sy, intr["ppx"] * sx, intr["ppy"] * sy


def drop_discontinuity(depth, rel):
    """4 이웃과 깊이 차가 rel × z 를 넘는 화소(경계 양쪽)와 그 바로 옆을 0 으로 — 앞뒤가 섞인 '날아다니는 점' 띠."""
    z = depth
    bad = np.zeros(z.shape, bool)
    jv = (z[1:] > 0) & (z[:-1] > 0) & (np.abs(z[1:] - z[:-1]) > rel * np.minimum(z[1:], z[:-1]))
    bad[1:] |= jv
    bad[:-1] |= jv
    jh = (z[:, 1:] > 0) & (z[:, :-1] > 0) & (np.abs(z[:, 1:] - z[:, :-1]) > rel * np.minimum(z[:, 1:], z[:, :-1]))
    bad[:, 1:] |= jh
    bad[:, :-1] |= jh
    bad = cv2.dilate(bad.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    return np.where(bad, 0.0, depth).astype(np.float32)


def drop_grazing(depth, fx, fy, cx, cy, max_deg, step=2):
    """시선과 거의 나란한 면(법선-시선 각 > max_deg) 의 화소를 0 으로."""
    h, w = depth.shape
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    z = depth
    P = np.stack([(u - cx) * z / fx, (v - cy) * z / fy, z], -1)
    du = np.zeros_like(P)
    dv = np.zeros_like(P)
    du[:, step:-step] = P[:, 2 * step:] - P[:, :-2 * step]
    dv[step:-step] = P[2 * step:] - P[:-2 * step]
    n = np.cross(du, dv)
    nn = np.linalg.norm(n, axis=-1)
    rn = np.linalg.norm(P, axis=-1)
    cosang = np.abs((n * P).sum(-1)) / np.maximum(nn * rn, 1e-9)
    valid = (z > 0)
    for k in (-step, step):                       # 이웃이 비면 법선을 못 믿는다 — 그 화소는 둔다
        valid &= np.roll(z, k, axis=0) > 0
        valid &= np.roll(z, k, axis=1) > 0
    bad = valid & (nn > 0) & (cosang < np.cos(np.deg2rad(max_deg)))
    return np.where(bad, 0.0, depth).astype(np.float32)


def spatial_filter(depth, fill_k=5, fill_min=0.6, rel=0.03):
    """RealSense 공간 필터를 흉내 낸 것 (2026-12-02) — 센서 SDK 없이 저장된 깊이에도 쓴다.
    1) 작은 구멍 메우기: 0 인 화소의 fill_k×fill_k 이웃 중 fill_min 넘게 값이 있으면 그 평균으로
    2) 경계 지키는 다듬기: 3×3 이웃 중 자기와 상대 차가 rel 안인 값만 평균 (물체 경계를 넘어 섞지 않는다)"""
    d = np.asarray(depth, np.float32)
    valid = (d > 0).astype(np.float32)
    ksz = (fill_k, fill_k)
    s = cv2.boxFilter(d, -1, ksz, normalize=False)
    c = cv2.boxFilter(valid, -1, ksz, normalize=False)
    hole = (d <= 0) & (c >= fill_min * fill_k * fill_k)
    out = d.copy()
    out[hole] = (s[hole] / np.maximum(c[hole], 1))
    acc = np.zeros_like(out)
    cnt = np.zeros_like(out)
    h, w = out.shape
    pad = np.pad(out, 1, mode="edge")
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            nb = pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
            ok = (nb > 0) & (np.abs(nb - out) <= rel * np.maximum(out, 1e-3))
            acc += np.where(ok, nb, 0)
            cnt += ok
    sm = np.where(cnt > 0, acc / np.maximum(cnt, 1), 0).astype(np.float32)
    return np.where(out > 0, sm, 0).astype(np.float32)


class Provider:
    name = "realsense_depth"
    default_source = "realsense"

    def __init__(self, cfg):
        calib = cfg.get("calib")
        if isinstance(calib, str):
            with open(calib) as f:
                calib = json.load(f)
        if not calib or "depth" not in calib:
            raise ValueError("realsense_depth: calib(depth intrinsics) 가 필요하다")
        self.calib = calib
        self.stride = int(cfg.get("stride", 2))
        self.min_d = float(cfg.get("min_depth_m", 0.3))
        self.max_d = float(cfg.get("max_depth_m", 6.0))      # 4 → 6 m (2026-12-02 녹화본 비교: 바닥 면적 +28~43 %)
        self.disc_rel = float(cfg.get("disc_rel", 0.04))
        self.edge_rel = float(cfg.get("edge_rel", 0.03))
        self.grazing_deg = float(cfg.get("grazing_deg", 0.0))
        self.grazing_step = int(cfg.get("grazing_step", 2))
        self.spatial = bool(cfg.get("spatial", True))       # 작은 구멍 메우기 + 경계 지키는 다듬기 (spatial_filter)
        self.T_color_depth = np.asarray(calib.get("T_color_depth", np.eye(4)), dtype=np.float64)
        self.color = calib.get("color")
        self.dist = np.asarray((self.color or {}).get("coeffs", [0] * 5), dtype=np.float64)

    def colorize(self, pts, color_bgr):
        """깊이 좌표 점 → 컬러 영상 화소 색 (RGB uint8) 과 영상 안 여부. 영상 밖 점은 회색."""
        h, w = color_bgr.shape[:2]
        fx, fy, cx, cy = _scaled(self.color, w, h)
        K = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float64)
        T = self.T_color_depth
        pc = pts.astype(np.float64) @ T[:3, :3].T + T[:3, 3]
        front = pc[:, 2] > 0.05
        uv = np.full((len(pts), 2), -1.0)
        if front.any():
            proj, _ = cv2.projectPoints(pc[front].reshape(-1, 1, 3), np.zeros(3), np.zeros(3), K, self.dist)
            uv[front] = proj.reshape(-1, 2)
        u = np.round(uv[:, 0]).astype(np.int64)
        v = np.round(uv[:, 1]).astype(np.int64)
        inside = front & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        rgb = np.full((len(pts), 3), 128, np.uint8)
        rgb[inside] = color_bgr[v[inside], u[inside]][:, ::-1]
        return rgb, inside

    def points(self, frame):
        depth = frame.get("depth_m")
        if depth is None:
            return []
        depth = np.asarray(depth, dtype=np.float32)
        if self.spatial:
            depth = spatial_filter(depth)
        if self.edge_rel > 0:
            med = cv2.medianBlur(depth, 5)
            flying = np.abs(depth - med) > self.edge_rel * np.maximum(med, 1e-3)
            depth = np.where(flying, 0.0, depth).astype(np.float32)
        if self.disc_rel > 0:
            depth = drop_discontinuity(depth, self.disc_rel)
        h, w = depth.shape[:2]
        fx, fy, cx, cy = _scaled(self.calib["depth"], w, h)
        if self.grazing_deg:
            depth = drop_grazing(depth, fx, fy, cx, cy, self.grazing_deg, step=self.grazing_step)
        pts = backproject(depth, fx, fy, cx, cy, stride=self.stride)
        pts = pts[(pts[:, 2] >= self.min_d) & (pts[:, 2] <= self.max_d)]
        colors = None
        if frame.get("color_bgr") is not None and self.color:
            colors, _ = self.colorize(pts, frame["color_bgr"])
        return [(pts, colors, np.eye(4))]
