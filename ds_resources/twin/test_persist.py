import types

import numpy as np

from ds_resources.twin import core, mapstore, persist
from ds_resources.twin.core import TwinMap


def _room(n=4000, seed=0):
    rng = np.random.default_rng(seed)
    floor = np.c_[rng.uniform(-2, 2, n), rng.uniform(-2, 2, n), rng.normal(0, 0.01, n)]
    wall = np.c_[np.full(n // 2, 2.0), rng.uniform(-2, 2, n // 2), rng.uniform(0, 2.5, n // 2)]
    return np.r_[floor, wall]


def _tmap():
    t = TwinMap(voxel_m=0.025, zone="t", map_id="t-1")
    P = _room()
    t.integrate("cam", P, np.full((len(P), 3), 100, np.uint8), np.eye(4), 0)
    return t


def test_downsample_merges_and_keeps_weights():
    t = _tmap()
    st = t.export_state()
    ds = persist.downsample_state(st, 0.10)
    assert len(ds["xyz"]) < len(st["xyz"])
    assert int(ds["npts"].sum()) == int(np.asarray(st["npts"]).sum())       # 점 수는 그대로
    assert ds["voxel_m"] == 0.10 and len(ds["src"]) == len(ds["xyz"])
    assert persist.downsample_state(st, 0.01) is st                          # 더 가는 복셀로는 안 바꾼다


def test_floor_check():
    ok, _ = persist.floor_check({"inlier_ratio": 0.3}, _room())
    assert ok
    bad = _room() + [0, 0, 1.0]                                             # 바닥이 z=1 에 — 봉우리 없음
    ok, why = persist.floor_check({"inlier_ratio": 0.03}, bad)
    assert not ok and "inlier" in why and "봉우리" in why


def test_save_now_background_and_load(tmp_path):
    t = _tmap()
    prov = types.SimpleNamespace(name="fake")
    d = tmp_path / "maps" / "t" / "t-1" / "work"
    r = persist.save_now(str(d), tmap=t, source="cam", prov=prov, T_map_rig=np.eye(4), floor={"inlier_ratio": 0.4},
                         log=lambda *a: None, background=True)
    assert r == "started"
    persist._writer["thread"].join()
    pkg = mapstore.load(str(d))
    assert pkg is not None and pkg.manifest["voxel_m"] == persist.STORE_VOXEL_M
    assert pkg.manifest["stats"]["floor_ok"] is True
    assert pkg.file("occupancy_pgm") and pkg.file("occupancy_yaml")
    xyz, _ = core.read_ply(pkg.file("background_ply"))
    assert len(xyz) == len(pkg.background["xyz"])
    t2 = TwinMap(voxel_m=0.025, zone="t", map_id="t-1")
    assert pkg.restore(t2, base=True) == len(xyz)
    t2.clear()
    assert t2.count() == len(xyz)                                            # 바탕은 clear 뒤에도


def test_save_now_without_floor_pose_does_nothing(tmp_path):
    assert persist.save_now(str(tmp_path / "x"), tmap=_tmap(), source="cam", prov=None, T_map_rig=None,
                            floor={}, log=lambda *a: None) is None
