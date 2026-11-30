import json

import numpy as np

from ds_resources.twin import geometry, synth
from ds_resources.twin.core import BLOCK_M, SCHEMA, TwinMap, decode_blocks, read_ply

TOP_KEYS = {"schema", "zone_id", "map_id", "seq", "ts_ms", "map_frame", "voxel_m", "kind", "geometry",
            "snapshot_url", "anchors", "sources", "objects", "trajectories"}


def box_scene():
    T = synth.cam_pose(1.2, 15)
    depth, color = synth.render(T)
    pts = geometry.backproject(depth, synth.FX, synth.FY, synth.CX, synth.CY, stride=1)
    return T, pts


def test_integrate_counts_new_voxels_once():
    T, pts = box_scene()
    m = TwinMap(voxel_m=0.05)
    n1 = m.integrate("cam", pts, None, T, 1)
    assert n1 > 100
    assert m.integrate("cam", pts, None, T, 2) == 0           # 같은 장면 — 새 복셀 없다
    assert m.count() == n1


def test_min_hits_filters_one_frame_noise():
    T, pts = box_scene()
    m = TwinMap(voxel_m=0.05, min_hits=2)
    assert m.integrate("cam", pts, None, T, 1) == 0
    stray = np.array([[0.3, 0.2, 3.0]], np.float32)            # 한 장에만 나온 잡음
    n2 = m.integrate("cam", np.vstack([pts, stray]), None, T, 2)
    assert n2 > 100 and m.count() == n2
    xyz, _, _ = m.voxels()
    assert not np.any(np.all(np.abs(xyz - geometry.transform(T, stray)) < 0.03, axis=1))


def test_delta_contract_and_only_new_blocks():
    T, pts = box_scene()
    m = TwinMap(voxel_m=0.05, zone="zT", map_id="m1")
    m.integrate("cam", pts, np.full((len(pts), 3), 200, np.uint8), T, 1)
    m.set_source_pose("cam", T, frame="cam/rig", provider="test", ts_ms=5)
    d1 = m.delta(ts_ms=7)
    assert set(d1) == TOP_KEYS
    assert d1["schema"] == SCHEMA and d1["kind"] == "delta" and d1["map_frame"] == "map"
    assert d1["zone_id"] == "zT" and d1["map_id"] == "m1" and d1["seq"] == 1 and d1["ts_ms"] == 7
    assert d1["geometry"]["blocks_removed"] == [] and d1["snapshot_url"] is None
    src = d1["sources"][0]
    assert src["source"] == "cam" and src["frame"] == "cam/rig" and src["method"] == "floor_plane"
    assert np.allclose(geometry.matrix_from_pose(src["T_map_frame"]), T, atol=1e-4)
    json.dumps(d1)                                             # JSON 으로 나간다
    blocks = d1["geometry"]["blocks_added"]
    assert blocks and all(set(b) >= {"key", "points_b64", "colors_b64", "src", "n"} for b in blocks)
    dec = decode_blocks(d1)
    assert sum(len(x) for _, x, _, _ in dec) == m.count()
    for _, xyz, rgb, key in dec:                               # 블록 안 상대좌표 → 블록 안에 있다
        assert np.all(np.floor(xyz / BLOCK_M + 1e-3).astype(int) >= np.array(key) - 0)
        assert (rgb == 200).all()
    # 다음 delta 는 비고, 새 점이 오면 그것만
    assert m.delta()["geometry"]["blocks_added"] == []
    extra = geometry.transform(np.linalg.inv(T), np.array([[5.0, 5.0, 0.5]]))
    m.integrate("cam", extra.astype(np.float32), None, T, 3)
    d3 = m.delta()
    dec3 = decode_blocks(d3)
    assert len(dec3) == 1 and dec3[0][3] == (5, 5, 0)
    assert np.allclose(dec3[0][1], [[5.0, 5.0, 0.5]], atol=0.01)
    assert d3["seq"] == 3


def test_snapshot_has_everything_and_ply(tmp_path):
    T, pts = box_scene()
    m = TwinMap(voxel_m=0.1)
    m.integrate("a", pts, None, T, 1)
    m.delta()
    s = m.snapshot()
    assert s["kind"] == "snapshot"
    assert sum(b["n"] for b in s["geometry"]["blocks_added"]) == m.count()
    n = m.to_ply(tmp_path / "m.ply")
    xyz, rgb = read_ply(tmp_path / "m.ply")
    assert n == len(xyz) == m.count() and rgb.shape == (n, 3)
    assert xyz[:, 2].min() > -0.05 and xyz[:, 2].max() < 0.55   # 바닥 0 ~ 상자 0.5
    st = m.stats()
    assert st["voxels"] == n and st["frames"] == 1 and st["blocks"] >= 1


def test_two_sources_get_separate_blocks():
    T, pts = box_scene()
    m = TwinMap(voxel_m=0.1)
    m.integrate("a", pts[: len(pts) // 2], None, T, 1)
    m.integrate("b", pts[len(pts) // 2:], None, T, 1)
    srcs = {b["src"] for b in m.delta()["geometry"]["blocks_added"]}
    assert srcs == {"a", "b"}
