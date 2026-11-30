import numpy as np
import pytest

from ds_resources.twin import geometry, synth


def scene_points(T, **kw):
    depth, _ = synth.render(T, **kw)
    return depth, geometry.backproject(depth, synth.FX, synth.FY, synth.CX, synth.CY, stride=1)


def test_backproject_round_trip():
    T = synth.cam_pose(1.2, 15)
    depth, pts = scene_points(T)
    assert pts.dtype == np.float32 and pts.shape[1] == 3
    assert len(pts) == int((depth > 0).sum())
    # 바닥 점은 map 에서 z≈0, 상자 윗면은 0.5
    q = geometry.transform(T, pts)
    assert np.percentile(np.abs(q[:, 2]), 50) < 1e-3
    assert q[:, 2].max() == pytest.approx(0.5, abs=1e-3)


def test_backproject_stride_and_invalid():
    d = np.zeros((10, 10), np.float32)
    d[0, 0], d[2, 2], d[3, 3] = 1.0, np.nan, 2.0
    assert len(geometry.backproject(d, 10, 10, 5, 5, stride=1)) == 2
    assert len(geometry.backproject(d, 10, 10, 5, 5, stride=2)) == 1


@pytest.mark.parametrize("height,pitch", [(1.2, 15), (0.6, 5), (2.5, 35)])
def test_floor_fit_recovers_camera_pose(height, pitch):
    T = synth.cam_pose(height, pitch)
    _, pts = scene_points(T)
    n, d, ratio = geometry.fit_floor_plane(pts)
    assert d == pytest.approx(height, abs=0.01)
    up_cam = T[:3, :3].T @ np.array([0, 0, 1.0])
    assert n @ up_cam > np.cos(np.deg2rad(0.5))
    assert 0.3 < ratio <= 1.0
    T2 = geometry.T_map_cam_from_floor(n, d)
    assert np.allclose(T2, T, atol=0.02)                     # 같은 약속: 발밑 원점 · 정면 x · z 위
    assert np.allclose(geometry.transform(T2, np.zeros((1, 3))), [[0, 0, height]], atol=0.01)


def test_floor_fit_prefers_floor_over_big_desk():
    """카메라 앞을 넓게 덮는 책상판(0.75 m) 보다 그 아래 바닥을 고른다."""
    T = synth.cam_pose(1.4, 40)
    desk = ((1.0, -0.6, 0.73), (1.9, 0.6, 0.75))
    _, pts = scene_points(T, boxes=(desk,))
    n, d, _ = geometry.fit_floor_plane(pts)
    assert d == pytest.approx(1.4, abs=0.02)


def test_floor_fit_ignores_wall():
    T = synth.cam_pose(1.0, 2)
    wall = ((3.0, -5, 0), (3.1, 5, 3))
    _, pts = scene_points(T, boxes=(wall,))
    n, d, _ = geometry.fit_floor_plane(pts)
    assert d == pytest.approx(1.0, abs=0.02)


def test_floor_fit_raises_without_horizontal_plane():
    rng = np.random.default_rng(0)
    wall = np.c_[rng.uniform(-1, 1, 500), rng.uniform(-1, 1, 500), np.full(500, 3.0)]   # 광학 z 상수 = 정면 벽
    with pytest.raises(ValueError):
        geometry.fit_floor_plane(wall)


def test_pose_dict_round_trip():
    T = synth.cam_pose(1.1, 20)
    T2 = geometry.matrix_from_pose(geometry.pose_dict(T))
    assert np.allclose(T, T2, atol=1e-4)
