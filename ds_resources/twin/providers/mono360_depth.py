"""360 카메라 한 대 → 점군 (디지털 트윈 Provider · mono360_depth, 2026-11-30)

등장방형 파노라마 한 장을 원근 장 N 개(기본 6: yaw 0, 60, …, 300 · pitch -15 · 시야 90°)로 자르고
(e2p/slice360_common.slice_pano — 서버 · 실시간 슬라이스와 같은 py360convert.e2p), 장마다 깊이 모델을 돌려
역투영한다. 돌려주는 것은 계약 3) 그대로 — 장마다 (points_cam, colors, T_rig_cam).

좌표
  cam  자른 장의 광학 좌표 (x 오른쪽, y 아래, z 앞)
  rig  360 카메라 중심. 파노라마 가운데(u=0, v=0)를 보는 광학 좌표와 같은 축 (x 오른쪽, y 아래, z 앞).
       자른 장 (u, v) 의 회전은 R_rig_cam = Ry(u) · Rx(v) — u 는 오른쪽(위에서 보면 시계 방향) +, v 는 위 +.
       파노라마 픽셀과의 관계: 경도 = atan2(x, z), 위도 = atan2(-y, √(x²+z²)),
       px = ((경도/360 + 0.5) mod 1)·W, py = (0.5 − 위도/180)·H   (slice360_common.pano_xy 와 같다)
  바닥 정합(T_map_rig)은 러너가 rig 점군 전체로 한 번 한다 — 이 파일은 하지 않는다(상대 깊이 축척만 예외).

깊이 모델 (cfg["model"])
  da3_metric_l   Depth Anything 3 Metric-Large (Apache-2.0, GPU) — vision/runners/da3_metric.Runner.
                 자른 장의 화각을 알므로 fx 는 "given"(fov_x=시야) — fx 추정 모델(da3-small)은 적재하지 않는다.
  da3_small_cpu  DA3-Small ONNX (Apache-2.0, CPU) — 상대 깊이(장마다 중앙값 1 → 장마다 축척이 다르다).
                 (1) 인접 장 겹침에서 장끼리 축척을 맞추고(ring_scales) (2) 합친 rig 점군의 가장 낮은 수평 평면
                 (책상 윗면이 아니라 바닥)까지 거리가 cfg camera_height_m 이 되게 한 번에 키운다. 겹침이 모자라면
                 장마다 바닥으로, 바닥을 못 찾은 장은 다른 장의 중앙값 (scale_source 로 알린다).
  auto           CUDA 가 되면 da3_metric_l, 아니면 da3_small_cpu (기본)
  시험 · 다른 모델: cfg["depth_fn"] = callable(bgr, fov_x) -> (info, depth(H,W) float32, K 3×3).
  depth 는 z 깊이(광학 축 거리)로 본다 — 두 runner 모두 그렇다.

모델은 처음 points() 때 한 번 적재하고 계속 쓴다(상주). 측정값은 self.last 에 남긴다
(crop_ms · infer_ms · points_ms · n_points · gpu_mb · scales · overlap).

의존: numpy · opencv. py360convert(자르기) · torch/onnxruntime(모델)은 쓰는 때에만 import 한다.
"""
from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]

DEFAULTS = {
    "model": "auto",
    "n_views": 6,
    "yaw0_deg": 0.0,
    "pitch_deg": -15.0,
    "fov_deg": 90.0,
    "width": 518,            # 자른 장 한 변 (1:1). DA3 입력 504 근처
    "stride": 2,
    "min_depth_m": 0.2,
    "max_depth_m": 15.0,
    "camera_height_m": 1.0,  # 상대 깊이 축척 — rig 에서 바닥까지 (m)
    "device": None,
    "process_res": 504,
    "overlap": True,         # 장 사이 겹침 깊이 일관성 계산 (품질 지표)
    # ---- 정확도 (2026-12-02 저장 데이터로 비교해 기본값을 정함 — ds_video/review 비교 그림)
    # 두 환경(연구실 · 체육관) 비교: 흩어진 점 12.1 → 8.1 % · 15.2 → 12.3 %, 외톨이 점 6.8 → 4.1 %,
    # 바닥 평탄도 11.2 → 9.9 cm · 6.4 → 5.6 cm (경계 0.02 + 5장 중앙값 + 사람 빼기)
    "edge_rel": 0.02,        # 깊이 경계의 튀는 화소 · 불연속 거르기 (0 = 끔)
    "temporal": 5,           # 장마다 최근 이만큼의 깊이를 화소별 중앙값으로 합친다 (고정 카메라, 1 = 끔)
    "mask_fn": None,         # callable(원근 장 bgr) → bool 마스크 (사람 등). layers 면 배경으로 올리지 않을 화소, 아니면 버릴 화소
    # ---- 배경 층 · 움직임 층 (2026-12-03 저장 데이터 비교 — 사람을 지우지 않고 따로 보인다, scene_layers.py)
    # 체육관: 사람 84 % 가 움직임 층에, 사람 뒤 배경 채움 23 → 51 %, 빈 화소 32 → 24 %, 흩어진 점 4.3 → 3.2 %
    "layers": True,          # 정적 점 = 화소별 배경 깊이, 움직임 · 치워짐 · 배경 바뀜은 따로 (self.dynamic …)
    "layer_edge_rel": 0.05,  # 층 갱신에 넣는 깊이의 경계 거르기 (약하게 — 사람 화소를 덜 잃는다)
}


def clean_depth(depth, hist, edge_rel=0.0, mask_fn=None, img=None):
    """한 장 깊이 다듬기 — (1) 경계의 튀는 화소 버림 (2) 움직이는 것(mask_fn) 버림 (3) 최근 장들과 화소별 중앙값.
    버린 화소는 0 (점이 되지 않는다)"""
    import cv2
    d = np.asarray(depth, np.float32).copy()
    if edge_rel and edge_rel > 0:
        # 단안 깊이는 물체 경계를 부드러운 비탈로 이어 그 사이에 떠 있는 점을 만든다 — 이웃과 깊이 차가 큰
        # 화소(불연속)와 그 옆을 버린다 (RealSense 의 drop_discontinuity 와 같은 규칙)
        from ds_resources.twin.providers.realsense_depth import drop_discontinuity
        med = cv2.medianBlur(d, 5)
        d[np.abs(d - med) > edge_rel * np.maximum(med, 1e-3)] = 0.0
        d = drop_discontinuity(d, edge_rel)
    if mask_fn is not None and img is not None:
        try:
            m = mask_fn(img)
            if m is not None and m.shape[:2] != d.shape[:2]:
                m = cv2.resize(m.astype(np.uint8), (d.shape[1], d.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
            if m is not None:
                d[m] = 0.0
        except Exception:  # noqa: BLE001 — 가리기 실패는 깊이를 그대로 둔다
            pass
    if hist is not None and hist.maxlen and hist.maxlen > 1:
        if hist and hist[-1].shape != d.shape:
            hist.clear()
        hist.append(d)
        if len(hist) > 1:
            st = np.stack(hist)
            st = np.where(st > 0, st, np.nan)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                md = np.nanmedian(st, axis=0)
            cnt = np.sum(~np.isnan(st), axis=0)
            d = np.where(cnt * 2 >= len(hist), np.nan_to_num(md), 0.0).astype(np.float32)
    return d


# ---------------------------------------------------------------- 회전 · 좌표
def rot_y(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], np.float64)


def rot_x(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], np.float64)


def R_rig_cam(yaw_deg, pitch_deg):
    """자른 장 (u=yaw, v=pitch) 의 광학 좌표 → rig 회전 (3×3)."""
    return rot_y(yaw_deg) @ rot_x(pitch_deg)


def T_rig_cam(yaw_deg, pitch_deg):
    T = np.eye(4)
    T[:3, :3] = R_rig_cam(yaw_deg, pitch_deg)
    return T


def view_angles(n_views=6, yaw0_deg=0.0, pitch_deg=-15.0):
    """[(yaw, pitch), …] — yaw 를 360/n 간격으로."""
    n = int(n_views)
    return [((float(yaw0_deg) + 360.0 * i / n) % 360.0, float(pitch_deg)) for i in range(n)]


def rig_dir_to_pano_xy(d, W, H):
    """rig 방향 (N,3) → 파노라마 픽셀 (px, py) — slice360_common.pano_xy 와 같은 식."""
    d = np.asarray(d, np.float64)
    lon = np.degrees(np.arctan2(d[:, 0], d[:, 2]))
    lat = np.degrees(np.arctan2(-d[:, 1], np.hypot(d[:, 0], d[:, 2])))
    return ((lon / 360.0 + 0.5) % 1.0) * W, (0.5 - lat / 180.0) * H


def k_from_fov(fov_deg, w, h):
    f = 0.5 * w / math.tan(math.radians(float(fov_deg)) / 2.0)
    return np.array([[f, 0, w / 2.0], [0, f, h / 2.0], [0, 0, 1]], np.float64)


def backproject_rgb(depth, K, bgr=None, stride=2, dmin=0.0, dmax=float("inf")):
    """z 깊이 (H,W) → 광학 좌표 점 (N,3) float32 와 그 RGB (N,3) uint8 (bgr 없으면 None).

    geometry.backproject 와 같은 식이지만 색을 같은 마스크로 함께 낸다(계약 backproject 는 점만 낸다)."""
    s = max(1, int(stride))
    d = np.asarray(depth, np.float32)[::s, ::s]
    H, W = depth.shape[:2]
    vv, uu = np.mgrid[0:H:s, 0:W:s]
    # 픽셀 중심 (u+0.5) — K 의 cx = W/2 와 짝
    x = (uu + 0.5 - K[0, 2]) / K[0, 0]
    y = (vv + 0.5 - K[1, 2]) / K[1, 1]
    m = np.isfinite(d) & (d > dmin) & (d < dmax)
    z = d[m]
    pts = np.stack([x[m] * z, y[m] * z, z], axis=1).astype(np.float32)
    cols = None
    if bgr is not None:
        cols = np.ascontiguousarray(np.asarray(bgr)[::s, ::s][m][:, ::-1]).astype(np.uint8)
    return pts, cols


FLOOR_Z = 0.15   # 배경 층: 이 높이 아래(바닥 띠)는 움직임 · 막기에서 뺀다


# ---------------------------------------------------------------- 바닥 (상대 깊이 축척용)
def _fit_plane_local(P, iters=200, thresh=0.02, seed=0):
    """작은 RANSAC — (normal, d, inlier_ratio), n·p + d = 0. geometry.fit_floor_plane 이 없을 때."""
    n_pts = len(P)
    if n_pts < 3:
        return None, None, 0.0
    rng = np.random.default_rng(seed)
    best = (None, None, 0)
    for _ in range(int(iters)):
        a, b, c = P[rng.choice(n_pts, 3, replace=False)]
        nrm = np.cross(b - a, c - a)
        ln = np.linalg.norm(nrm)
        if ln < 1e-9:
            continue
        nrm = nrm / ln
        d = -float(nrm @ a)
        cnt = int((np.abs(P @ nrm + d) < thresh).sum())
        if cnt > best[2]:
            best = (nrm, d, cnt)
    if best[0] is None:
        return None, None, 0.0
    return best[0], best[1], best[2] / float(n_pts)


def floor_distance(P_rig, up_tol_deg=30.0, rel_thresh=0.03, min_inlier=0.15, max_pts=4000, seed=0,
                   prefer_lowest=False, tries=5):
    """rig 점군에서 rig 아래쪽(+y) 수평에 가까운 평면을 찾아 rig 원점에서의 거리를 낸다.

    rig 가 대략 똑바로 서 있다고 본다(y 가 아래). 평면 법선이 y 축에서 up_tol_deg 안이어야 한다.
    문턱은 점들의 크기에 비례(rel_thresh × 중앙 거리) — 상대 깊이에도 맞게.
    찾은 평면의 inlier 를 빼고 tries 번까지 더 찾는다. 기본은 inlier 가 가장 많은 수평 평면,
    prefer_lowest 면 inlier 가 min_inlier 이상인 수평 평면 중 가장 먼(낮은) 것 — 책상 윗면을 바닥으로 잡지 않게.
    → (거리, inlier 비율) 또는 (None, 최고 비율)."""
    P = np.asarray(P_rig, np.float64)
    P = P[P[:, 1] > 0.05 * np.median(np.linalg.norm(P, axis=1))] if len(P) else P   # 수평보다 아래 점만
    if len(P) < 50:
        return None, 0.0
    rng = np.random.default_rng(seed)
    if len(P) > max_pts:
        P = P[rng.choice(len(P), max_pts, replace=False)]
    scale = float(np.median(np.linalg.norm(P, axis=1)))
    th = rel_thresh * scale
    cos_tol = math.cos(math.radians(up_tol_deg))
    cands = []                                         # (거리, 비율)
    remaining = P
    for _ in range(int(tries)):
        if len(remaining) < 50:
            break
        nrm, d, _ratio = _fit_plane_local(remaining, iters=200, thresh=th, seed=seed)
        if nrm is None:
            break
        inl = np.abs(remaining @ nrm + d) < th
        if abs(nrm[1]) >= cos_tol:
            Q = remaining[inl]
            for _r in range(2):                       # inlier 최소제곱으로 다듬기 (세 점 평면은 기울 수 있다)
                if len(Q) < 3:
                    break
                c0 = Q.mean(axis=0)
                nrm = np.linalg.svd(Q - c0, full_matrices=False)[2][-1]
                d = -float(nrm @ c0)
                inl = np.abs(remaining @ nrm + d) < th
                Q = remaining[inl]
            if abs(nrm[1]) >= cos_tol:
                cands.append((abs(d), inl.sum() / float(len(P))))
                if not prefer_lowest:
                    break
        remaining = remaining[~inl]
    if not cands:
        return None, 0.0
    good = [c for c in cands if c[1] >= min_inlier]
    if not good:
        return None, max(c[1] for c in cands)
    return max(good, key=(lambda c: c[0]) if prefer_lowest else (lambda c: c[1]))


# ---------------------------------------------------------------- 겹침 일관성 (품질 지표) · 겹침 축척
def pair_ranges(a, b, max_pts=20000):
    """장 a 의 점을 장 b 로 옮겨(같은 중심) b 의 깊이 지도로 다시 잰다 → (r_a, r_b) 광선 길이 배열 (겹침 픽셀만)."""
    pa, _ = backproject_rgb(a["depth"], a["K"], None, stride=4, dmin=1e-6)
    if len(pa) > max_pts:
        pa = pa[:: int(math.ceil(len(pa) / max_pts))]
    R_ba = b["R"].T @ a["R"]                           # a 광학 → b 광학
    pb = pa.astype(np.float64) @ R_ba.T
    ok = pb[:, 2] > 1e-6
    zz = np.where(ok, pb[:, 2], 1)
    Kb = b["K"]
    u = Kb[0, 0] * pb[:, 0] / zz + Kb[0, 2] - 0.5
    v = Kb[1, 1] * pb[:, 1] / zz + Kb[1, 2] - 0.5
    Hb, Wb = b["depth"].shape[:2]
    ok &= (u >= 0) & (u <= Wb - 1) & (v >= 0) & (v <= Hb - 1)
    ui, vi = np.round(u[ok]).astype(int), np.round(v[ok]).astype(int)
    zb = b["depth"][vi, ui].astype(np.float64)
    good = np.isfinite(zb) & (zb > 1e-6)
    pbk = pb[ok][good]
    r_b = zb[good] * np.linalg.norm(pbk / pbk[:, 2:3], axis=1)
    r_a = np.linalg.norm(pa[ok][good].astype(np.float64), axis=1)
    return r_a, r_b


def _ring_pairs(n):
    return [] if n < 2 else ([(0, 1)] if n == 2 else [(i, (i + 1) % n) for i in range(n)])


def overlap_consistency(views, max_pairs_pts=20000):
    """인접 장(i, i+1)의 겹침에서 장 i 로 잰 거리와 장 i+1 로 잰 거리의 차이 (광선 길이 기준).

    views: [{"depth": (H,W) z 깊이(축척 적용 후), "K": 3×3, "R": R_rig_cam}, …] (원형 순서)
    → {"pairs": [{i, j, n, med_abs_m, med_rel}], "med_abs_m", "med_rel"}"""
    out = []
    for i, j in _ring_pairs(len(views)):
        r_a, r_b = pair_ranges(views[i], views[j], max_pairs_pts)
        if len(r_a) < 20:
            out.append({"i": i, "j": j, "n": int(len(r_a)), "med_abs_m": None, "med_rel": None})
            continue
        diff = np.abs(r_a - r_b)
        rel = diff / np.maximum(0.5 * (r_a + r_b), 1e-6)
        out.append({"i": i, "j": j, "n": int(len(r_a)),
                    "med_abs_m": round(float(np.median(diff)), 4), "med_rel": round(float(np.median(rel)), 4)})
    abs_v = [p["med_abs_m"] for p in out if p["med_abs_m"] is not None]
    rel_v = [p["med_rel"] for p in out if p["med_rel"] is not None]
    return {"pairs": out,
            "med_abs_m": round(float(np.median(abs_v)), 4) if abs_v else None,
            "med_rel": round(float(np.median(rel_v)), 4) if rel_v else None}


def ring_scales(views, min_pts=50):
    """상대 깊이 장들의 서로 간 축척을 겹침으로 맞춘다 — s_j / s_i = median(r_a / r_b).

    고리(0→1→…→n-1→0)를 따라 log 축척을 쌓고, 한 바퀴 닫힘 오차는 고르게 나눈다(s_0 = 1 기준 후 기하평균 1).
    겹침이 모자란 쌍이 있으면 None (부르는 쪽이 장마다 바닥으로)."""
    n = len(views)
    if n < 3:
        return None, None
    logs = []
    for i, j in _ring_pairs(n):
        r_a, r_b = pair_ranges(views[i], views[j])
        if len(r_a) < min_pts:
            return None, None
        logs.append(float(np.median(np.log(r_a) - np.log(r_b))))
    closure = sum(logs)
    ls = [0.0]
    for k in range(n - 1):
        ls.append(ls[-1] + logs[k] - closure / n)
    ls = np.array(ls) - np.mean(ls)
    return [float(np.exp(x)) for x in ls], round(float(closure), 4)


# ---------------------------------------------------------------- 모델
def _cuda_ok():
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _runners_path():
    p = str(REPO / "vision" / "runners")
    if p not in sys.path:
        sys.path.insert(0, p)


def load_depth_fn(cfg):
    """cfg → (depth_fn, model_name, space). space: "metric" | "relative"."""
    if cfg.get("depth_fn") is not None:
        return cfg["depth_fn"], str(cfg.get("model_name") or "custom"), str(cfg.get("space") or "metric")
    model = str(cfg.get("model") or "auto")
    if model == "auto":
        model = "da3_metric_l" if _cuda_ok() else "da3_small_cpu"
    _runners_path()
    if model == "da3_metric_l":
        import da3_metric
        r = da3_metric.Runner({"model_path": cfg.get("model_path") or "models/da3-metric-large",
                               "focal_model": False, "process_res": int(cfg.get("process_res") or 504)},
                              device=cfg.get("device") or "cuda:0")
        return r, model, "metric"
    if model == "da3_small_cpu":
        import depth_anything_cpu
        r = depth_anything_cpu.DepthAnything3SmallCpuRunner(
            {"input": int(cfg.get("process_res") or 504), "threads": int(cfg.get("threads") or 4)})
        return r, model, "relative"
    raise ValueError("mono360_depth: 모르는 model %r (da3_metric_l · da3_small_cpu · auto)" % model)


def _gpu_mb():
    try:
        import torch
        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / 2 ** 20, 1)
    except Exception:
        pass
    return None


def _slice(equ_bgr, yaw, pitch, fov, width):
    try:
        e2p = str(REPO / "e2p")
        if e2p not in sys.path:
            sys.path.insert(0, e2p)
        from slice360_common import slice_pano
    except ImportError:          # e2p 폴더 없이 복사된 경우 — 같은 식
        import py360convert

        def slice_pano(equ, u, v, fov=90.0, width=960, aspect="1:1"):
            p = py360convert.e2p(equ, fov_deg=(float(fov), float(fov)), u_deg=float(u), v_deg=float(v),
                                 out_hw=(int(width), int(width)), mode="bilinear")
            return np.clip(p, 0, 255).astype(np.uint8), float(fov)
    img, _ = slice_pano(equ_bgr, yaw, pitch, fov=fov, width=width, aspect="1:1")
    return img


class Provider:
    name = "mono360_depth"
    # 360 영상은 수평이 맞춰져 나온다 — 바닥 후보를 15° 안으로 좁힌다(40° 면 책상 아래 · 벽의 기운 면을 바닥으로 잡았다)
    floor_max_tilt_deg = 15.0
    floor_lowest_band = True      # 바닥 = 가장 낮은 면 (runner.fit_floor — 97 백분위 띠)

    def __init__(self, cfg: dict):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.cfg = c
        self.angles = view_angles(c["n_views"], c["yaw0_deg"], c["pitch_deg"])
        self._fn = None
        self.model = None
        self.space = None
        self.last = {}

    def load(self):
        if self._fn is None:
            self._fn, self.model, self.space = load_depth_fn(self.cfg)
        return self

    # 자르기만 (시험 · 그림용)
    def crops(self, equ_bgr):
        c = self.cfg
        return [_slice(equ_bgr, y, p, c["fov_deg"], int(c["width"])) for y, p in self.angles]

    def points(self, frame: dict):
        equ = frame.get("color_bgr")
        if equ is None:
            return []
        self.load()
        c = self.cfg
        fov = float(c["fov_deg"])
        t0 = time.perf_counter()
        imgs = self.crops(equ)
        t1 = time.perf_counter()
        views = []
        infos = []
        hist = getattr(self, "_hist", None)
        if hist is None or len(hist) != len(self.angles):
            from collections import deque
            hist = self._hist = [deque(maxlen=max(1, int(c.get("temporal") or 1))) for _ in self.angles]
        layers = bool(c.get("layers"))
        for vi, (img, (yaw, pitch)) in enumerate(zip(imgs, self.angles)):
            info, depth, K = self._fn(img, fov_x=fov)
            if layers:
                depth = np.asarray(depth, np.float32)          # 거르기 · 합치기는 층에서 (_layer_step)
            else:
                depth = clean_depth(np.asarray(depth, np.float32), hist[vi], float(c.get("edge_rel") or 0.0),
                                    c.get("mask_fn"), img)
            h, w = depth.shape[:2]
            if K is None or not np.isfinite(K).all() or float(np.asarray(K)[0, 0]) <= 0 or (
                    self.space == "relative"):
                K = k_from_fov(fov, w, h)          # 자른 장의 화각은 정확히 안다
            views.append({"img": img, "depth": np.asarray(depth, np.float32), "K": np.asarray(K, np.float64),
                          "R": R_rig_cam(yaw, pitch), "yaw": yaw, "pitch": pitch})
            infos.append(info)
        t2 = time.perf_counter()

        scales, sources, floor_inl = self._scales(views)
        out = []
        n_pts = 0
        self.dynamic, self.removed, self.promoted = [], [], []
        now = (frame.get("ts_ms") or time.time() * 1000) / 1000.0
        for vi, (v, s) in enumerate(zip(views, scales)):
            v["depth"] = v["depth"] * np.float32(s)
            if layers:
                self._layer_step(vi, v, now)
            pts, cols = backproject_rgb(v["depth"], v["K"], v.get("bg_img", v["img"]), stride=c["stride"],
                                        dmin=float(c["min_depth_m"]), dmax=float(c["max_depth_m"]))
            T = np.eye(4)
            T[:3, :3] = v["R"]
            out.append((pts, cols, T))
            n_pts += len(pts)
        t3 = time.perf_counter()
        ov = overlap_consistency(views) if c.get("overlap", True) else None
        t4 = time.perf_counter()
        self.last = {
            "n": frame.get("n"), "ts_ms": frame.get("ts_ms"), "model": self.model, "space": self.space,
            "n_views": len(views), "crop_ms": round((t1 - t0) * 1000, 1), "infer_ms": round((t2 - t1) * 1000, 1),
            "points_ms": round((t3 - t2) * 1000, 1), "overlap_ms": round((t4 - t3) * 1000, 1),
            "total_ms": round((t4 - t0) * 1000, 1), "n_points": int(n_pts), "gpu_mb": _gpu_mb(),
            "scales": [round(float(s), 4) for s in scales], "scale_source": sources, "floor_inlier": floor_inl,
            "model_infer_ms": [i.get("infer_ms") for i in infos if isinstance(i, dict)],
            "overlap": ov, "scale_info": getattr(self, "last_scale_info", None),
        }
        self._views = views
        return out

    # ---- 배경 층 (layers) — 러너가 block_cells · T_map_rig · cell_of 를 넣으면 이동 물체 자리도 막는다
    block_cells = None
    T_map_rig = None
    cell_of = None

    def _layer_step(self, vi, v, now):
        """한 시점: 깊이로 배경 층을 갱신 → v["depth"] 를 배경 깊이로 바꾸고, 움직임 · 치워짐 · 바뀜 점을 모은다"""
        import cv2
        from ds_resources.twin.scene_layers import PixelLayers
        c = self.cfg
        d = clean_depth(v["depth"], None, float(c.get("layer_edge_rel") or 0.0))
        h, w = d.shape
        img = v["img"] if v["img"].shape[:2] == (h, w) else cv2.resize(v["img"], (w, h))
        Ls = getattr(self, "_layers", None)
        if Ls is None or len(Ls) != len(self.angles):
            Ls = self._layers = [None] * len(self.angles)
        if Ls[vi] is None or Ls[vi].B.shape != (h, w):
            Ls[vi] = PixelLayers((h, w))
        L = Ls[vi]
        blk = None
        if c.get("mask_fn") is not None:
            try:
                m = c["mask_fn"](img)
                if m is not None:
                    v["person_mask"] = m                   # 사건 카드(events.py)가 사람 물체 사진을 남기지 않게
                    blk = m if m.shape[:2] == (h, w) else cv2.resize(m.astype(np.uint8), (w, h),
                                                                     interpolation=cv2.INTER_NEAREST) > 0
            except Exception:  # noqa: BLE001 — 가리기 실패는 막지 않을 뿐
                blk = None
        cells = self.block_cells
        if cells is not None and len(cells) and self.T_map_rig is not None and self.cell_of is not None:
            K = v["K"]
            rc = getattr(self, "_rays", {})
            key = (vi, h, w, round(float(K[0, 0]), 3))
            if key not in rc:                              # 시점마다 한 번 (화소 광선)
                vv, uu = np.mgrid[0:h, 0:w]
                rc[key] = np.stack([(uu + 0.5 - K[0, 2]) / K[0, 0], (vv + 0.5 - K[1, 2]) / K[1, 1],
                                    np.ones((h, w))], -1).astype(np.float32)
                self._rays = rc
            ray = rc[key]
            T = np.asarray(self.T_map_rig) @ np.block([[v["R"], np.zeros((3, 1))], [np.zeros((1, 3)), np.ones((1, 1))]])
            P = (ray * d[..., None]).reshape(-1, 3) @ T[:3, :3].T + T[:3, 3]
            mb = np.isin(self.cell_of(P), cells).reshape(h, w) & (d > 0) & (P[:, 2].reshape(h, w) > FLOOR_Z)
            blk = mb if blk is None else (blk | mb)
        dyn = L.update(d, img, now, blk)
        if self.T_map_rig is not None and dyn.any():
            # 바닥 띠는 움직임이 아니다 — 비스듬한 바닥은 깊이가 몇 % 흔들려 '앞에 있음'으로 잡힌다
            z = self._height(vi, v, L.last_d, h, w)
            dyn &= z > FLOOR_Z
        T4 = np.eye(4)
        T4[:3, :3] = v["R"]
        kw = dict(stride=c["stride"], dmin=float(c["min_depth_m"]), dmax=float(c["max_depth_m"]))
        if dyn.any():
            p, col = backproject_rgb(np.where(dyn, L.last_d, 0).astype(np.float32), v["K"], img, **kw)
            self.dynamic.append((p, col, T4))
        if L.removed_depth.any():
            self.removed.append((backproject_rgb(L.removed_depth, v["K"], None, **kw)[0], None, T4))
        if L.changed.any():
            self.promoted.append((backproject_rgb(np.where(L.changed, L.B, 0).astype(np.float32), v["K"], None,
                                                  **kw)[0], None, T4))
        # 정적 = 배경 깊이 (배경 축척 그대로 — 장마다 흔들리지 않게). 아직 배경을 모르는 화소는 이번 장 깊이로 채운다
        # (처음 몇 초 · 처음 보는 곳도 지도와 바닥 맞추기가 비지 않게) — 움직임 화소는 빼고
        known = L.B > 0
        st = np.where(known, L.B, np.where(dyn, 0.0, L.last_d)).astype(np.float32)
        v["depth"] = clean_depth(st, None, float(c.get("edge_rel") or 0.0))
        bg = np.where(known[..., None], L.C, img)
        v["bg_img"] = bg if bg.shape[:2] == v["img"].shape[:2] else cv2.resize(bg, v["img"].shape[1::-1])
        v["n_dyn"] = int(dyn.sum())

    def _height(self, vi, v, d, h, w):
        """깊이 → 지도 높이 z (h, w) — 광선은 시점마다 한 번 만든다"""
        K = v["K"]
        rc = getattr(self, "_rays", {})
        key = (vi, h, w, round(float(K[0, 0]), 3))
        if key not in rc:
            vv, uu = np.mgrid[0:h, 0:w]
            rc[key] = np.stack([(uu + 0.5 - K[0, 2]) / K[0, 0], (vv + 0.5 - K[1, 2]) / K[1, 1],
                                np.ones((h, w))], -1).astype(np.float32)
            self._rays = rc
        T = np.asarray(self.T_map_rig)
        rz = (T[2, :3] @ v["R"]).astype(np.float32)          # 지도 z 행 · 시점 회전
        return rc[key] @ rz * d + np.float32(T[2, 3])

    def _scales(self, views):
        """미터 모델은 1. 상대 깊이는 (1) 겹침으로 장끼리 축척을 맞추고 (2) 합친 rig 점군의 가장 낮은 수평
        평면까지 거리가 camera_height_m 이 되게 한 번에 키운다. 겹침이 모자라면 장마다 바닥으로(못 찾은 장은
        다른 장의 중앙값). 출처는 scale_source: ring_floor · floor · floor_median · ring_none · none."""
        n = len(views)
        if self.space != "relative":
            self.last_scale_info = None
            return [1.0] * n, ["metric"] * n, None
        h = float(self.cfg["camera_height_m"])
        rig_pts = []
        for v in views:
            pts, _ = backproject_rgb(v["depth"], v["K"], None, stride=4, dmin=1e-6)
            rig_pts.append(pts.astype(np.float64) @ v["R"].T)
        rel, closure = ring_scales(views)
        self.last_scale_info = {"ring_closure_log": closure}
        if rel is not None:
            P = np.concatenate([p * s for p, s in zip(rig_pts, rel)])
            dist, r = floor_distance(P, min_inlier=0.08, max_pts=8000, prefer_lowest=True)
            if dist and dist > 1e-6:
                g = h / dist
                return [g * s for s in rel], ["ring_floor"] * n, [round(float(r), 3)]
            return list(rel), ["ring_none"] * n, [round(float(r), 3)]
        raw, inl = [], []
        for P in rig_pts:
            dist, r = floor_distance(P, prefer_lowest=True)
            raw.append(h / dist if dist and dist > 1e-6 else None)
            inl.append(round(float(r), 3))
        ok = [s for s in raw if s is not None]
        fallback = float(np.median(ok)) if ok else 1.0
        scales = [s if s is not None else fallback for s in raw]
        sources = ["floor" if s is not None else ("floor_median" if ok else "none") for s in raw]
        return scales, sources, inl

    def close(self):
        fn, self._fn = self._fn, None
        if fn is not None and hasattr(fn, "close"):
            fn.close()
