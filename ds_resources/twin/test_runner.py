import json
import uuid

import numpy as np
import pytest

from ds_resources.twin import runner, synth
from ds_resources.twin.core import decode_blocks, read_ply
from ds_resources.twin.providers import load as load_provider
from ds_resources.twin.sources import parse_rgbd_packet, replay

REDIS_TEST = "redis://127.0.0.1:6380/15"


def args_for(rec, out, *extra):
    return runner.build_parser().parse_args(
        ["run", "--provider", "realsense_depth", "--replay", str(rec), "--out", str(out), "--fps", "0",
         "--floor-frames", "3"] + list(extra))


def test_replay_reader_and_provider_colors(tmp_path):
    synth.write_recording(tmp_path / "rec", n=2)
    frames = list(replay(tmp_path / "rec"))
    assert len(frames) == 2 and frames[0]["depth_m"].dtype == np.float32 and frames[0]["ts_ms"] == 1000000
    prov = load_provider("realsense_depth", {"calib": frames[0]["meta"]["calib"], "stride": 1, "edge_rel": 0})
    (pts, cols, T), = prov.points(frames[0])
    assert np.allclose(T, np.eye(4)) and len(pts) == len(cols) > 1000
    # 상자(빨강, BGR 220/40/40 → RGB 220 쪽) 점이 붉게 칠해진다
    q = pts @ synth.cam_pose()[:3, :3].T + synth.cam_pose()[:3, 3]
    top = q[:, 2] > 0.45
    assert top.any() and cols[top][:, 0].mean() > 150 and cols[top][:, 2].mean() < 90


def test_run_replay_writes_map_and_summary(tmp_path):
    T = synth.write_recording(tmp_path / "rec", n=6, noise_m=0.003)
    tmap, summary = runner.run(args_for(tmp_path / "rec", tmp_path / "out", "--voxel", "0.05", "--fusion", "none"),
                               log=lambda *_: None)
    s = json.loads((tmp_path / "out" / "summary.json").read_text())
    assert s["frames"] == 6 and s["voxels"] == tmap.count() > 100
    assert s["floor"]["camera_height_m"] == pytest.approx(1.2, abs=0.03)
    assert s["floor"]["inlier_ratio"] > 0.5
    assert np.allclose(np.array(s["floor"]["T_map_rig"]), T, atol=0.03)
    xyz, _ = read_ply(tmp_path / "out" / "map.ply")
    assert len(xyz) == s["voxels"]
    assert np.percentile(xyz[:, 2], 1) > -0.08 and xyz[:, 2].max() < 0.6
    assert s["redis"] is None and s["proc_ms_mean"] > 0
    # 복셀 수는 줄지 않는다
    g = [v for _, v in s["voxel_growth"]]
    assert all(b >= a for a, b in zip(g, g[1:]))


def test_run_publishes_twin_stream(tmp_path):
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(REDIS_TEST)
    try:
        r.ping()
    except Exception:
        pytest.skip("db15 Redis 없음")
    zone = "test_%s" % uuid.uuid4().hex[:6]
    synth.write_recording(tmp_path / "rec", n=5)
    try:
        tmap, summary = runner.run(args_for(tmp_path / "rec", tmp_path / "out", "--redis", REDIS_TEST,
                                            "--zone", zone, "--publish-every", "0", "--fusion", "none"),
                                   log=lambda *_: None)
        msgs = r.xrange(runner.stream_key(zone))
        assert msgs and summary["redis"]["messages"] == len(msgs)
        datas = [json.loads(f[b"data"]) for _, f in msgs]
        assert {d["schema"] for d in datas} == {"twin/1"} and datas[-1]["kind"] == "snapshot"
        assert all(d["zone_id"] == zone for d in datas)
        deltas = [d for d in datas if d["kind"] == "delta"]
        assert sum(len(x) for d in deltas for _, x, _, _ in decode_blocks(d)) == tmap.count()
        assert sum(len(x) for _, x, _, _ in decode_blocks(datas[-1])) == tmap.count()
        hb = json.loads(r.get(runner.telemetry_key(zone, "realsense")))
        assert hb["frames"] == 5 and hb["state"] == "running"
        assert 0 < r.ttl(runner.telemetry_key(zone, "realsense")) <= 10
    finally:
        r.delete(runner.stream_key(zone), runner.telemetry_key(zone, "realsense"))


def test_rgbd_packet_parse():
    import struct
    head = json.dumps({"n": 3, "depth_len": 4, "color_len": 2}).encode()
    pkt = struct.pack("<I", len(head)) + head + b"DDDD" + b"CC"
    h, d, c = parse_rgbd_packet(pkt)
    assert h["n"] == 3 and d == b"DDDD" and c == b"CC"


def test_replay_finds_stream_root_relative_frames(tmp_path):
    """데이터 서버 녹화(frames.jsonl 의 frame_file 은 stream_data 뿌리 기준)도 읽는다."""
    import cv2
    run = tmp_path / "stream_data" / "cam360" / "20261125_000000"
    (run / "frames").mkdir(parents=True)
    cv2.imwrite(str(run / "frames" / "000000001.jpg"), np.full((8, 16, 3), 100, np.uint8))
    (run / "frames.jsonl").write_text(json.dumps({"n": 1, "frame_file": "cam360/20261125_000000/frames/000000001.jpg"})
                                      + "\n")
    fr, = list(replay(run))
    assert fr["color_bgr"] is not None and fr["color_bgr"].shape == (8, 16, 3) and fr["depth_m"] is None


def test_fused_run_publishes_snapshots(tmp_path):
    """시간 융합은 지도를 새로 지을 때마다 snapshot 을 낸다 — 마지막 snapshot 이 지도 전부."""
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(REDIS_TEST)
    try:
        r.ping()
    except Exception:
        pytest.skip("db15 Redis 없음")
    zone = "test_%s" % uuid.uuid4().hex[:6]
    synth.write_recording(tmp_path / "rec", n=6, noise_m=0.005)
    try:
        tmap, summary = runner.run(args_for(tmp_path / "rec", tmp_path / "out", "--redis", REDIS_TEST, "--zone", zone,
                                            "--fuse-every", "0"), log=lambda *_: None)
        datas = [json.loads(f[b"data"]) for _, f in r.xrange(runner.stream_key(zone))]
        assert summary["fusion"] == "median" and len(datas) == summary["rebuilds"] >= 3
        assert {d["kind"] for d in datas} == {"snapshot"} and len({d["map_id"] for d in datas}) == 1
        assert sum(len(x) for _, x, _, _ in decode_blocks(datas[-1])) == tmap.count()
    finally:
        r.delete(runner.stream_key(zone), runner.telemetry_key(zone, "realsense"))


def test_new_map_clears_the_zone_stream(monkeypatch):
    """새 지도를 시작하면 구역 스트림을 비운다(3D 창이 이전 지도를 먼저 그리지 않게). --keep-stream 이면 두고"""
    import types
    from ds_resources.twin import runner as R
    gone = []

    class FakeRedis:
        @classmethod
        def from_url(cls, url, **kw):
            return cls()

        def delete(self, key):
            gone.append(key)
            return 1
    monkeypatch.setitem(__import__("sys").modules, "redis", types.SimpleNamespace(Redis=FakeRedis))
    a = types.SimpleNamespace(redis="redis://x/15", zone="twin", keep_stream=False)
    assert R.clear_stream(a, log=lambda *_: None) and gone == [R.stream_key("twin")]
    assert R.clear_stream(types.SimpleNamespace(redis="redis://x/15", zone="twin", keep_stream=True)) is False
    assert R.clear_stream(types.SimpleNamespace(redis=None, zone="twin", keep_stream=False)) is False


def test_window_rebuilds_from_recent_frames_only(tmp_path):
    """--window N (--fusion none): 최근 N 장으로 지도를 새로 지어 장마다 다른 깊이가 오래 쌓이지 않는다"""
    synth.write_recording(tmp_path / "rec", n=12, noise_m=0.03)
    _t_all, s_all = runner.run(args_for(tmp_path / "rec", tmp_path / "a", "--voxel", "0.02", "--fusion", "none",
                                        "--min-hits", "1"), log=lambda *_: None)
    _t_win, s_win = runner.run(args_for(tmp_path / "rec", tmp_path / "b", "--voxel", "0.02", "--fusion", "none",
                                        "--min-hits", "1", "--window", "3"), log=lambda *_: None)
    assert s_all["frames"] == s_win["frames"] == 12
    assert 0 < s_win["voxels"] < s_all["voxels"]


def test_lowest_band_floor_ignores_a_big_desk():
    """수평 카메라(360): 바로 아래 큰 책상(0.9 m 아래)이 바닥(1.8 m 아래)보다 점이 많아도 바닥을 고른다"""
    rng = np.random.default_rng(0)
    desk = np.c_[rng.uniform(-1, 1, 30000), np.full(30000, 0.9), rng.uniform(-1, 1, 30000)]
    floor = np.c_[rng.uniform(-5, 5, 12000), np.full(12000, 1.8), rng.uniform(-5, 5, 12000)]
    walls = np.c_[np.full(8000, 4.0), rng.uniform(-1, 1.8, 8000), rng.uniform(-4, 4, 8000)]
    pts = np.vstack([desk, floor, walls]) + rng.normal(0, 0.01, (50000, 3))
    _T, _n, d, _r = runner.fit_floor([pts], (0.0, -1.0, 0.0), 4.0, max_tilt_deg=15, lowest_band=True)
    assert abs(d - 1.8) < 0.05
