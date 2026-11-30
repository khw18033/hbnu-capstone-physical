"""시간 융합 · 가장자리 거르기 · 지표 · 같은 조건 렌더 시험 (numpy · opencv 만, 합성 장면)."""
import json

import numpy as np
import pytest

from ds_resources.twin import metrics, render, runner, synth
from ds_resources.twin.core import TwinMap, read_ply
from ds_resources.twin.fusion import DepthFuser
from ds_resources.twin.providers.realsense_depth import drop_discontinuity


def _frames(n=40, shape=(30, 40), z=2.0, sigma=0.01, seed=0):
    rng = np.random.default_rng(seed)
    return [np.full(shape, z, np.float32) + rng.normal(0, sigma, shape).astype(np.float32) for _ in range(n)]


@pytest.mark.parametrize("mode", ["median", "ema"])
def test_fused_depth_is_less_noisy_than_one_frame(mode):
    fr = _frames()
    f = DepthFuser(mode, window=32)
    for d in fr:
        f.add(d)
    out = f.fused()
    assert out.shape == fr[0].shape and (out > 0).mean() > 0.95
    one = np.abs(fr[-1] - 2.0).mean()
    assert np.abs(out[out > 0] - 2.0).mean() < one / 3
    assert f.stats()["mode"] == mode and f.stats()["frames_in"] == len(fr)


@pytest.mark.parametrize("mode", ["median", "ema"])
def test_sparse_outliers_survive_but_bimodal_and_rare_pixels_drop(mode):
    """hole_filling 같은 가끔 이상값(20%)은 버티고, 반반 흔들리는 화소와 거의 늘 빈 화소는 버린다."""
    rng = np.random.default_rng(1)
    f = DepthFuser(mode, window=40)
    for i in range(60):
        d = np.full((10, 10), 1.5, np.float32) + rng.normal(0, 0.003, (10, 10)).astype(np.float32)
        if rng.random() < 0.2:
            d[0, 0] = 4.0                       # 가끔 튀는 값
        d[1, 1] = 1.0 if i % 2 else 3.0         # 가장자리처럼 앞뒤가 섞인다
        if i % 10:
            d[2, 2] = 0.0                       # 열에 한 번만 보인다
        f.add(d)
    out = f.fused()
    assert out[0, 0] == pytest.approx(1.5, abs=0.02)
    assert out[1, 1] == 0.0 and out[2, 2] == 0.0
    assert out[5, 5] == pytest.approx(1.5, abs=0.005)


def test_median_window_is_fixed_memory_reservoir():
    f = DepthFuser("median", window=8)
    for i in range(100):
        f.add(np.full((4, 4), 1.0 + (i % 2) * 0.001, np.float32))
    assert f._buf.shape[0] == 8 and f._k == 8 and f.n == 100
    assert f.fused()[0, 0] == pytest.approx(1.0005, abs=0.001)


def test_ema_follows_scene_change():
    f = DepthFuser("ema", reset_after=5)
    for _ in range(20):
        f.add(np.full((4, 4), 2.0, np.float32))
    for _ in range(3):                           # 잠깐 가린 물체 — 무시
        f.add(np.full((4, 4), 1.0, np.float32))
    assert f.fused()[0, 0] == pytest.approx(2.0, abs=0.01)
    for _ in range(12):                          # 계속 그 자리에 있다 — 새 장면
        f.add(np.full((4, 4), 1.0, np.float32))
    assert f.fused()[0, 0] == pytest.approx(1.0, abs=0.01)


def test_discontinuity_filter_drops_boundary_band_only():
    d = np.full((20, 20), 3.0, np.float32)
    d[:, :10] = 1.0                              # 앞 물체 | 뒤 배경
    out = drop_discontinuity(d, 0.04)
    assert (out[:, 8:12] == 0).all()             # 경계 양쪽 + 이웃 한 칸
    assert (out[:, :8] == 1.0).all() and (out[:, 12:] == 3.0).all()
    ramp = np.tile(np.linspace(2.0, 2.2, 20, dtype=np.float32), (20, 1))   # 완만한 면은 그대로
    assert (drop_discontinuity(ramp, 0.04) > 0).all()


def test_twinmap_clear_keeps_identity():
    m = TwinMap(voxel_m=0.05, map_id="m1")
    m.integrate("s", np.random.default_rng(0).uniform(0, 1, (500, 3)), None, np.eye(4), 0)
    seq = m.snapshot()["seq"]
    assert m.count() > 0
    m.clear()
    assert m.count() == 0 and m.map_id == "m1" and m.seq == seq
    m.integrate("s", np.zeros((3, 3)), None, np.eye(4), 0)
    assert m.count() == 1


def _run(rec, out, *extra):
    a = runner.build_parser().parse_args(["run", "--provider", "realsense_depth", "--replay", str(rec), "--out",
                                          str(out), "--fps", "0", "--floor-frames", "3", "--voxel", "0.05"]
                                         + list(extra))
    return runner.run(a, log=lambda *_: None)


def test_runner_fuses_by_default_and_floor_is_thinner(tmp_path):
    synth.write_recording(tmp_path / "rec", n=12, noise_m=0.015)
    _, s_new = _run(tmp_path / "rec", tmp_path / "new")
    _, s_old = _run(tmp_path / "rec", tmp_path / "old", "--fusion", "none", "--min-hits", "1")
    assert s_new["fusion"] == "median" and s_new["min_hits"] == 1 and s_new["rebuilds"] >= 2
    assert s_new["fusion_stats"]["frames_in"] == 12 and s_old["fusion"] == "none"
    assert s_new["floor"]["camera_height_m"] == pytest.approx(1.2, abs=0.03)
    m_new = metrics.measure(read_ply(tmp_path / "new" / "map.ply")[0])
    m_old = metrics.measure(read_ply(tmp_path / "old" / "map.ply")[0])
    assert m_new["floor_rms_m"] < m_old["floor_rms_m"] * 0.6


def test_runner_ema_and_snapshot_replaces_map(tmp_path):
    synth.write_recording(tmp_path / "rec", n=6, noise_m=0.005)
    tmap, s = _run(tmp_path / "rec", tmp_path / "o", "--fusion", "ema", "--fuse-every", "0")
    assert s["fusion"] == "ema" and s["rebuilds"] >= 3
    assert s["voxels"] == tmap.count() == s["ply_points"]
    assert all(v > 0 for _, v in s["voxel_growth"])


def test_metrics_on_known_scene():
    rng = np.random.default_rng(0)
    xy = rng.uniform(0, 3, (20000, 2))
    floor = np.c_[xy, rng.normal(0, 0.01, len(xy))]
    wall = np.c_[np.full(4000, 3.0) + rng.normal(0, 0.02, 4000), rng.uniform(0, 3, 4000), rng.uniform(0.2, 2, 4000)]
    box = np.c_[rng.uniform(1, 1.3, 300), rng.uniform(1, 1.3, 300), rng.uniform(0.0, 0.1, 300)]   # 띠 안 낮은 물체
    m = metrics.measure(np.r_[floor, wall, box])
    assert m["floor_rms_m"] == pytest.approx(0.01, abs=0.003)
    assert m["floor_band_rms_m"] > m["floor_rms_m"]
    assert m["vertical_patches"] > 5 and m["vertical_thickness_m"] == pytest.approx(3.29 * 0.02, rel=0.3)
    assert m["empty_ratio"] < 0.05
    hole = floor[np.linalg.norm(floor[:, :2] - 1.5, axis=1) > 0.8]
    assert metrics.empty_ratio(hole) > 0.15


def test_render_compare_same_view(tmp_path):
    rng = np.random.default_rng(0)
    a = rng.uniform(0, 3, (3000, 3)).astype(np.float32)
    rgb = np.full((3000, 3), 200, np.uint8)
    paths = render.render_compare([("a", a, rgb), ("b", a + 0.1, rgb)], str(tmp_path))
    assert set(paths) == {"top", "oblique", "front", "side"}
    import cv2
    img = cv2.imread(paths["top"])
    assert img.shape[1] == 960 * 2 + 6 and img.shape[0] == 640
    for name, pts in (("x", a), ("y", a + 0.1)):
        m = TwinMap(voxel_m=0.05)
        m.integrate("s", pts, None, np.eye(4), 0)
        m.to_ply(str(tmp_path / ("%s.ply" % name)))
    render.main(["--compare", str(tmp_path / "x.ply"), str(tmp_path / "y.ply"), str(tmp_path / "o"), "--labels", "X,Y"])
    assert (tmp_path / "o" / "compare_side.png").exists()
    out = render.render_views(a, rgb, str(tmp_path / "v"), clip=False)
    assert json.dumps(out) and all(p.endswith(".png") for p in out.values())
