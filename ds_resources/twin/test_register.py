import builtins
import math

import cv2
import numpy as np
import pytest

from ds_resources.twin import register as rg


def _rot(ax, deg):
    r, _ = cv2.Rodrigues(np.asarray(ax, np.float64) / np.linalg.norm(ax) * math.radians(deg))
    return r


def test_umeyama_recovers_sim3():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(50, 3))
    R = _rot((0.3, 1, 0.2), 40)
    s, t = 1.7, np.array([0.5, -1.0, 2.0])
    Y = s * X @ R.T + t
    s2, R2, t2 = rg.umeyama(X, Y)
    assert s2 == pytest.approx(s, rel=1e-9)
    assert np.allclose(R2, R, atol=1e-9) and np.allclose(t2, t, atol=1e-9)
    s3, _, _ = rg.umeyama(X, Y, with_scale=False)
    assert s3 == 1.0


def test_ransac_sim3_with_outliers():
    rng = np.random.default_rng(2)
    X = rng.uniform(-3, 3, size=(200, 3))
    R = _rot((0, 1, 0), 75)
    s, t = 0.8, np.array([1.0, 0.2, -0.5])
    Y = s * X @ R.T + t + rng.normal(scale=0.01, size=X.shape)
    bad = rng.random(200) < 0.4
    Y[bad] += rng.uniform(-3, 3, size=(bad.sum(), 3))
    r = rg.ransac_sim3(X, Y, thresh_m=0.05, iters=500)
    assert r["ok"]
    assert r["s"] == pytest.approx(s, rel=0.02)
    assert np.allclose(r["R"], R, atol=0.02)
    assert r["n_inliers"] >= int((~bad).sum() * 0.9)
    assert r["residual_median_m"] < 0.03
    assert not rg.ransac_sim3(X[:2], Y[:2])["ok"]


def test_pnp_recovers_pose():
    rng = np.random.default_rng(3)
    K = np.array([[500, 0, 320], [0, 500, 240], [0, 0, 1]], np.float64)
    P = np.c_[rng.uniform(-2, 2, 300), rng.uniform(-1, 1, 300), rng.uniform(3, 8, 300)]
    R = _rot((0.1, 1, 0), 15)
    t = np.array([0.3, 0.1, -0.4])
    pc = P @ R.T + t
    uv = pc[:, :2] / pc[:, 2:] * 500 + [320, 240]
    uv[:60] += rng.uniform(-80, 80, size=(60, 2))       # 이상치
    r = rg.pnp(P, uv, K, reproj_px=2.0, min_inliers=50)
    assert r["ok"] and r["n_inliers"] >= 230
    T_cam_map = np.linalg.inv(r["T_map_cam"])
    assert np.allclose(T_cam_map[:3, :3], R, atol=1e-4)
    assert np.allclose(T_cam_map[:3, 3], t, atol=1e-3)
    assert r["reproj_median_px"] < 0.1
    assert not rg.pnp(P[:4], uv[:4], K)["ok"]


def test_lift_backprojects_and_rejects_edges():
    K = np.array([[100, 0, 50], [0, 100, 40], [0, 0, 1]], np.float64)
    d = np.full((80, 100), 2.0, np.float32)
    d[:, 60:] = 4.0                                   # 가장자리 x=60
    d[0:5, 0:5] = 0
    k = np.array([[30, 40], [60, 40], [80, 20], [2, 2], [500, 10]], np.float64)
    P, ok = rg.lift(k, d, K)
    assert ok.tolist() == [True, False, True, False, False]
    assert np.allclose(P[0], [(30 - 50) / 100 * 2, 0, 2])
    assert np.allclose(P[2], [(80 - 50) / 100 * 4, (20 - 40) / 100 * 4, 4])


def test_aligned_depth_identity():
    calib = {"depth": {"width": 64, "height": 48, "fx": 50, "fy": 50, "ppx": 32, "ppy": 24},
             "color": {"width": 64, "height": 48, "fx": 50, "fy": 50, "ppx": 32, "ppy": 24, "coeffs": [0] * 5},
             "T_color_depth": np.eye(4).tolist()}
    d = np.full((48, 64), 3.0, np.float32)
    a = rg.aligned_depth_to_color(d, calib)
    assert a.shape == (48, 64)
    assert np.allclose(a[2:-2, 2:-2], 3.0)


def test_fisheye_center_ray_and_angle():
    f_fish = 120.0
    mx, my, K = rg.fisheye_maps((400, 400), f_fish, (200, 200), out_wh=(201, 201), fov_out_deg=90)
    # 가운데 화소 → 어안 가운데
    assert abs(mx[100, 100] - 200) < 1 and abs(my[100, 100] - 200) < 1
    # 원근 오른쪽 끝(45°) → 어안 r = f·π/4
    assert mx[100, 200] - 200 == pytest.approx(f_fish * math.atan((200.5 - 100.5) / K[0, 0]), abs=0.5)


def test_matcher_unavailable_message(monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **kw):
        if name == "lightglue":
            raise ImportError("no lightglue")
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(rg.MatchUnavailable) as e:
        rg.Matcher()
    assert "lightglue" in str(e.value).lower()


def test_matcher_refuses_superpoint():
    with pytest.raises(ValueError):
        rg.Matcher(features="superpoint")


def test_pnp_planar_fixes_height_and_level():
    rng = np.random.default_rng(4)
    K = np.array([[600, 0, 320], [0, 600, 240], [0, 0, 1]], np.float64)
    R = rg.R_map_cam_planar(math.radians(30), math.radians(5))
    C = np.array([1.0, -0.5, 0.15])
    # 정면 4~6 m 벽 위 점
    fwd = np.array([math.cos(math.radians(30)), math.sin(math.radians(30)), 0])
    left = np.array([-fwd[1], fwd[0], 0])
    P = C + np.outer(rng.uniform(4, 6, 200), fwd) + np.outer(rng.uniform(-2, 2, 200), left) + \
        np.outer(rng.uniform(-0.1, 2.0, 200), [0, 0, 1])
    pc = (P - C) @ R
    uv = pc[:, :2] / pc[:, 2:] * 600 + [320, 240] + rng.normal(scale=0.5, size=(200, 2))
    # 광학 축 확인: 정면 점은 영상 가운데 근처
    T0 = np.eye(4)
    T0[:3, :3] = rg.R_map_cam_planar(math.radians(25), 0.0)
    T0[:3, 3] = [1.4, -0.2, 0.6]                         # 틀린 초기값 (높이 · 위치)
    r = rg.pnp_planar(P, uv, K, T0, cam_height_m=0.15, reproj_px=3.0)
    assert r["ok"] and r["n_inliers"] > 180
    assert np.allclose(r["T_map_cam"][:3, 3], C, atol=0.05)
    assert r["params"]["yaw_deg"] == pytest.approx(30, abs=0.5)
    assert r["params"]["pitch_deg"] == pytest.approx(5, abs=0.5)
    # 광학 z 는 map 에서 yaw 방향 수평
    z = rg.R_map_cam_planar(0.0, 0.0) @ np.array([0, 0, 1.0])
    assert np.allclose(z, [1, 0, 0])


def test_ransac_4dof_recovers_and_lists_hypotheses():
    rng = np.random.default_rng(5)
    X = np.c_[rng.uniform(-4, 4, 300), rng.uniform(-4, 4, 300), rng.uniform(0, 2, 300)]
    s, th, t = 1.2, math.radians(-100), np.array([1.5, -0.7, 0.0])
    Y = rg.apply_4dof(s, th, t, X) + rng.normal(scale=0.02, size=X.shape)
    bad = rng.random(300) < 0.5
    Y[bad] = np.c_[rng.uniform(-5, 5, bad.sum()), rng.uniform(-5, 5, bad.sum()), rng.uniform(0, 2, bad.sum())]
    best, hyps = rg.ransac_4dof(X, Y, thresh_m=0.08, rel_thresh=0.0, iters=800)
    assert best["ok"] and best["s"] == pytest.approx(s, rel=0.02)
    assert best["theta_deg"] == pytest.approx(-100, abs=1.0)
    assert np.allclose(best["t"], t, atol=0.05)
    assert len(hyps) >= 1 and hyps[0] is best


def test_degeneracy_flags_single_plane_single_view():
    rng = np.random.default_rng(6)
    wall = np.c_[np.full(100, 5.0), rng.uniform(-0.3, 0.3, 100), rng.uniform(1, 2, 100)]
    d = rg.degeneracy(wall, groups=[0] * 100)
    assert not d["ok"] and d["planarity"] < 0.01
    room = np.c_[rng.uniform(-3, 3, 200), rng.uniform(-3, 3, 200), rng.uniform(0, 2, 200)]
    assert rg.degeneracy(room, groups=[0] * 100 + [1] * 100)["ok"]
