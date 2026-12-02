"""mono360_depth 시험 — 모델 없이 (가짜 깊이). 자르기 회전 · 점군 좌표 · 상대 깊이 축척 경로.

TwinMap(에이전트 A)이 아직 없을 수 있어, 계약 2) 모양의 아주 작은 가짜(_FakeTwinMap)로 integrate 까지 돌려 본다.
"""
import math

import numpy as np
import pytest

from ds_resources.twin.providers import mono360_depth as m


# ---------------------------------------------------------------- 가짜 장면: rig 아래 h m 에 무한 바닥 + 반지름 Rw 의 원통 벽
def scene_range(dirs, h=1.2, wall_r=4.0):
    """rig 방향(단위) → 첫 교차까지 거리. 바닥 y = h (y 아래), 원통 x²+z² = wall_r²."""
    d = dirs / np.linalg.norm(dirs, axis=-1, keepdims=True)
    t_floor = np.where(d[..., 1] > 1e-6, h / np.maximum(d[..., 1], 1e-9), np.inf)
    t_wall = wall_r / np.maximum(np.hypot(d[..., 0], d[..., 2]), 1e-9)
    return np.minimum(t_floor, t_wall)


def fake_depth_fn(yaws_pitches, h=1.2, wall_r=4.0, scale=1.0, space="metric"):
    """자른 장의 순서를 알고 그 방향으로 장면 z 깊이를 내는 가짜 모델 (scale 로 상대 깊이 흉내)."""
    state = {"i": 0}

    def fn(bgr, fov_x=None):
        H, W = bgr.shape[:2]
        yaw, pitch = yaws_pitches[state["i"] % len(yaws_pitches)]
        state["i"] += 1
        K = m.k_from_fov(fov_x, W, H)
        vv, uu = np.mgrid[0:H, 0:W]
        rays = np.stack([(uu + 0.5 - K[0, 2]) / K[0, 0], (vv + 0.5 - K[1, 2]) / K[1, 1], np.ones((H, W))], -1)
        R = m.R_rig_cam(yaw, pitch)
        r = scene_range(rays @ R.T, h, wall_r)
        z = r / np.linalg.norm(rays, axis=-1)
        sc = scale[(state["i"] - 1) % len(scale)] if isinstance(scale, (list, tuple)) else scale
        return {"infer_ms": 0.0, "space": space}, (z * sc).astype(np.float32), K
    return fn


def make_provider(space="metric", scale=1.0, h=1.2, **kw):
    cfg = {"n_views": 6, "pitch_deg": -15.0, "fov_deg": 90.0, "width": 96, "stride": 2, "max_depth_m": 50.0,
           "camera_height_m": h, "space": space, "model_name": "fake", "edge_rel": 0.0, "temporal": 1}
    cfg.update(kw)
    angles = m.view_angles(cfg["n_views"], 0.0, cfg["pitch_deg"])
    cfg["depth_fn"] = fake_depth_fn(angles, h=h, scale=scale, space=space)
    return m.Provider(cfg)


def pano(H=240):
    rng = np.random.default_rng(0)
    return rng.integers(0, 255, (H, 2 * H, 3), dtype=np.uint8)


# ---------------------------------------------------------------- 회전
def test_rotation_basics():
    R = m.R_rig_cam(0, 0)
    assert np.allclose(R, np.eye(3))
    f = m.R_rig_cam(90, 0) @ [0, 0, 1]            # 오른쪽(시계)으로 90° → rig +x
    assert np.allclose(f, [1, 0, 0], atol=1e-9)
    f = m.R_rig_cam(0, 30) @ [0, 0, 1]            # 위로 30° → y 는 음수(위)
    assert np.allclose(f, [0, -0.5, math.cos(math.radians(30))], atol=1e-9)
    for y, p in m.view_angles(6, 0, -15):
        R = m.R_rig_cam(y, p)
        assert np.allclose(R @ R.T, np.eye(3)) and np.isclose(np.linalg.det(R), 1)
    assert [a for a, _ in m.view_angles(6)] == [0, 60, 120, 180, 240, 300]


@pytest.mark.parametrize("yaw,pitch", [(0, -15), (60, -15), (120, -15), (300, -15), (240, 20)])
def test_rotation_matches_py360convert(yaw, pitch):
    """좌표를 칠한 파노라마를 e2p 로 잘라, 자른 장 픽셀 → R_rig_cam → 파노라마 좌표가 e2p 가 실제로 가져온 곳과 맞는가."""
    py360convert = pytest.importorskip("py360convert")
    H, W = 400, 800
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float64)
    coord = np.stack([xx, yy], -1)
    w = 64
    out = py360convert.e2p(coord, fov_deg=(90.0, 90.0), u_deg=float(yaw), v_deg=float(pitch),
                           out_hw=(w, w), mode="bilinear")
    K = m.k_from_fov(90.0, w, w)
    vv, uu = np.mgrid[4:w - 4:5, 4:w - 4:5]
    rays = np.stack([(uu + 0.5 - K[0, 2]) / K[0, 0], (vv + 0.5 - K[1, 2]) / K[1, 1], np.ones(uu.shape)], -1)
    d = rays.reshape(-1, 3) @ m.R_rig_cam(yaw, pitch).T
    px, py = m.rig_dir_to_pano_xy(d, W, H)
    got = out[vv, uu].reshape(-1, 2)
    # e2p 는 x+0.5 픽셀 중심 규약 — 1 픽셀 안이면 같은 방향 (W 800 → 1픽셀 0.45°)
    dx = (px - 0.5 - got[:, 0] + W / 2) % W - W / 2
    assert np.median(np.abs(dx)) < 1.0 and np.max(np.abs(dx)) < 2.0
    assert np.median(np.abs(py - 0.5 - got[:, 1])) < 1.0


def test_crops_shape_and_uint8():
    pytest.importorskip("py360convert")
    p = make_provider()
    imgs = p.crops(pano())
    assert len(imgs) == 6 and all(i.shape == (96, 96, 3) and i.dtype == np.uint8 for i in imgs)


# ---------------------------------------------------------------- 점군 좌표
def test_backproject_rgb_matches_formula():
    K = m.k_from_fov(90, 8, 6)
    depth = np.full((6, 8), 2.0, np.float32)
    depth[0, 0] = 0                           # 무효
    bgr = np.zeros((6, 8, 3), np.uint8)
    bgr[..., 0] = 10                          # B
    bgr[..., 2] = 200                         # R
    pts, cols = m.backproject_rgb(depth, K, bgr, stride=1, dmin=0.1)
    assert pts.shape == (47, 3) and cols.shape == (47, 3)
    assert np.allclose(pts[:, 2], 2.0)
    assert (cols[:, 0] == 200).all() and (cols[:, 2] == 10).all()      # RGB 로
    # 오른쪽 끝 픽셀 (u=7) 은 x>0
    assert pts[:, 0].max() > 0 > pts[:, 0].min()


def test_points_metric_geometry():
    pytest.importorskip("py360convert")
    h = 1.2
    p = make_provider(space="metric", h=h)
    out = p.points({"color_bgr": pano(), "depth_m": None, "ts_ms": 1, "n": 1, "meta": {}})
    assert len(out) == 6
    allp = []
    for pts, cols, T in out:
        assert pts.dtype == np.float32 and pts.shape[1] == 3 and cols.shape == pts.shape and cols.dtype == np.uint8
        assert T.shape == (4, 4) and np.allclose(T[3], [0, 0, 0, 1]) and np.allclose(T[:3, 3], 0)
        allp.append(pts @ T[:3, :3].T + T[:3, 3])
    P = np.concatenate(allp)
    # rig 좌표: 바닥점은 y = h, 벽점은 반지름 4
    floor = np.abs(P[:, 1] - h) < 1e-3
    wall = np.abs(np.hypot(P[:, 0], P[:, 2]) - 4.0) < 1e-3
    assert floor.mean() > 0.3 and wall.mean() > 0.1 and (floor | wall).mean() > 0.99
    # 360° 전부 덮는다
    lon = np.degrees(np.arctan2(P[:, 0], P[:, 2]))
    assert np.histogram(lon, bins=12, range=(-180, 180))[0].min() > 0
    # 같은 장면이니 겹침 깊이는 거의 같다
    ov = p.last["overlap"]
    assert ov["med_rel"] is not None and ov["med_rel"] < 0.02
    assert p.last["n_points"] == len(P) and p.last["scale_source"] == ["metric"] * 6


def test_points_relative_scaled_by_ring_and_floor():
    """상대 깊이(장마다 다른 축척) → 겹침으로 장끼리 맞추고, 바닥으로 camera_height_m 이 되게."""
    pytest.importorskip("py360convert")
    h = 1.2
    per_view = [0.37, 0.5, 0.8, 0.3, 1.7, 0.9]
    p = make_provider(space="relative", scale=per_view, h=h)
    out = p.points({"color_bgr": pano(), "depth_m": None, "ts_ms": 1, "n": 1, "meta": {}})
    assert p.last["space"] == "relative"
    assert p.last["scale_source"] == ["ring_floor"] * 6
    assert np.allclose(p.last["scales"], [1 / s for s in per_view], rtol=0.03)
    assert abs(p.last["scale_info"]["ring_closure_log"]) < 0.02
    assert p.last["overlap"]["med_rel"] < 0.03
    P = np.concatenate([pts @ T[:3, :3].T for pts, _, T in out])
    assert (np.abs(P[:, 1] - h) < 0.05).mean() > 0.3


def _views(scale_each, h=1.0, K=None, kill=None):
    K = m.k_from_fov(90, 64, 64) if K is None else K
    views = []
    for i, (y, pch) in enumerate(m.view_angles(6, 0, -15)):
        _, d, _ = fake_depth_fn([(y, pch)], h=h, scale=scale_each[i])(np.zeros((64, 64, 3), np.uint8), fov_x=90)
        if kill is not None and i == kill:
            d = np.full_like(d, 3.0)               # 정면 벽만 (바닥 없음)
            d[32:] = 0
        views.append({"depth": d, "K": K, "R": m.R_rig_cam(y, pch)})
    return views


def test_ring_scales_recovers_relative():
    sc = [1.0, 2.0, 0.5, 1.3, 0.7, 1.1]
    rel, closure = m.ring_scales(_views(sc))
    ratio = np.array(rel) * np.array(sc)             # 고르게 맞으면 상수
    assert np.allclose(ratio / ratio[0], 1, rtol=0.02) and abs(closure) < 0.02


def test_relative_floor_missing_falls_back(monkeypatch):
    """겹침 축척을 못 쓰면 장마다 바닥, 바닥을 못 찾는 장은 다른 장 축척의 중앙값."""
    monkeypatch.setattr(m, "ring_scales", lambda views: (None, None))
    views = _views([2.0] * 6, kill=2)
    p = m.Provider({"camera_height_m": 1.0})
    p.space = "relative"
    scales, src, _ = p._scales(views)
    assert src[2] == "floor_median" and src.count("floor") == 5
    assert np.isclose(scales[2], np.median([s for k, s in enumerate(scales) if k != 2]))
    assert np.allclose(scales, 0.5, rtol=0.05)


def test_floor_prefers_lowest_plane_over_desk():
    """책상 윗면(rig 아래 0.4 m, 넓음)과 바닥(1.5 m) — prefer_lowest 는 바닥."""
    rng = np.random.default_rng(1)
    desk = np.c_[rng.uniform(-1, 1, 3000), np.full(3000, 0.4), rng.uniform(0.2, 1.5, 3000)]
    floor = np.c_[rng.uniform(-4, 4, 1500), np.full(1500, 1.5), rng.uniform(-4, 4, 1500)]
    P = np.vstack([desk, floor])
    d_big, _ = m.floor_distance(P, min_inlier=0.1)
    d_low, r = m.floor_distance(P, min_inlier=0.1, prefer_lowest=True)
    assert abs(d_big - 0.4) < 0.02 and abs(d_low - 1.5) < 0.05 and r > 0.2


def test_empty_frame_and_bad_model():
    p = make_provider()
    assert p.points({"color_bgr": None, "depth_m": None, "ts_ms": 0, "n": 0, "meta": {}}) == []
    with pytest.raises(ValueError):
        m.load_depth_fn({"model": "unidepth_l"})


# ---------------------------------------------------------------- 계약 2) 모양 가짜 TwinMap 으로 통합
class _FakeTwinMap:
    def __init__(self, voxel_m=0.05, zone="zoneA", map_id=None):
        self.voxel_m, self.vox = voxel_m, set()

    def integrate(self, source, points_cam, colors, T_map_cam, ts_ms):
        P = points_cam.astype(np.float64) @ T_map_cam[:3, :3].T + T_map_cam[:3, 3]
        keys = set(map(tuple, np.floor(P / self.voxel_m).astype(np.int64)))
        new = keys - self.vox
        self.vox |= new
        return len(new)


def test_integrate_into_twinmap_contract():
    pytest.importorskip("py360convert")
    try:
        from ds_resources.twin.core import TwinMap       # 에이전트 A 것이 있으면 그것으로
    except ImportError:
        TwinMap = _FakeTwinMap
    p = make_provider()
    tm = TwinMap(voxel_m=0.1, zone="zoneA")
    T_map_rig = np.eye(4)
    added = 0
    for pts, cols, T_rig_cam in p.points({"color_bgr": pano(), "depth_m": None, "ts_ms": 5, "n": 1, "meta": {}}):
        added += tm.integrate("cam360-001", pts, cols, T_map_rig @ T_rig_cam, 5)
    assert added > 100


def test_clean_depth_edge_mask_temporal():
    from collections import deque
    d = np.full((40, 40), 3.0, np.float32)
    d[:, 20:] = 8.0                                  # 깊이 절벽
    out = m.clean_depth(d, None, edge_rel=0.02)
    assert (out[:, 18:22] == 0).any() and out[5, 5] == 3.0 and out[5, 35] == 8.0
    mask = np.zeros((40, 40), bool)
    mask[:5, :5] = True
    out = m.clean_depth(d, None, mask_fn=lambda img: mask, img=np.zeros((40, 40, 3), np.uint8))
    assert (out[:5, :5] == 0).all() and out[10, 10] == 3.0
    hist = deque(maxlen=3)
    for v in (3.0, 9.0, 3.2):
        out = m.clean_depth(np.full((8, 8), v, np.float32), hist)
    assert abs(out[0, 0] - 3.2) < 1e-6              # 튄 9.0 은 중앙값에서 빠짐
