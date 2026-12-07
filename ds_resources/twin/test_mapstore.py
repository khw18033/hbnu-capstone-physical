"""맵 묶음 저장 · 불러오기 — 합성 자료로 (GPU · 네트워크 · Redis 없음)"""
import json
import os

import numpy as np
import pytest

from ds_resources.twin import mapstore
from ds_resources.twin.core import TwinMap, read_ply
from ds_resources.twin.scene_layers import PixelLayers
from ds_resources.twin.scene_objects import SceneObjects
from ds_resources.twin.test_scene_objects import box


def filled_map(seed=0, n=3000, voxel=0.05, min_hits=2):
    r = np.random.default_rng(seed)
    m = TwinMap(voxel_m=voxel, zone="zoneA", map_id="zoneA-test", min_hits=min_hits)
    P = r.uniform([-2, -2, 0], [2, 2, 1.5], (n, 3))
    C = r.uniform(0, 255, (n, 3))
    for t in range(3):
        m.integrate("camA", P, C, np.eye(4), t)
    m.integrate("camB", P[:200] + [5, 0, 0], None, np.eye(4), 9)       # camB 는 1 장 — 확정 안 됨
    return m


def test_twinmap_state_round_trip():
    m = filled_map()
    st = m.export_state()
    m2 = TwinMap(voxel_m=0.05, min_hits=2)
    assert m2.load_state(st) == m.count()
    assert m2.count() == m.count()
    a, ca, sa = m.voxels()
    b, cb, sb = m2.voxels()
    oa, ob = np.lexsort(a.T), np.lexsort(b.T)
    assert np.allclose(a[oa], b[ob], atol=1e-4)
    assert np.abs(ca[oa].astype(int) - cb[ob]).max() <= 1
    assert [m.export_state()["srcs"][i] for i in sa[oa]] == [m2.export_state()["srcs"][i] for i in sb[ob]]
    assert "camA" in m2._poses
    assert m2.snapshot()["geometry"]["blocks_added"]
    # 더 쌓기도 된다
    n0 = m2.count()
    m2.integrate("camC", np.array([[9.0, 9.0, 1.0]] * 5), None, np.eye(4), 1)
    m2.integrate("camC", np.array([[9.0, 9.0, 1.0]] * 5), None, np.eye(4), 2)
    assert m2.count() == n0 + 1


def test_base_survives_clear_and_counts_confirmed():
    m = filled_map()
    st = m.export_state()
    m2 = TwinMap(voxel_m=0.05, min_hits=3)          # 바탕 hits 가 낮아도 확정으로 센다
    st["hits"] = np.ones_like(st["hits"])
    m2.load_state(st, base=True)
    assert m2.count() == len(st["xyz"]) and m2.base_count() == len(st["xyz"])
    for t in range(3):
        m2.integrate("live", np.array([[7.0, 7.0, 0.5]] * 4), None, np.eye(4), t)
    assert m2.count() == len(st["xyz"]) + 1
    m2.clear()
    assert m2.count() == len(st["xyz"])
    assert m2.snapshot()["geometry"]["blocks_added"]
    m2.set_base(None)
    assert m2.count() == 0


def test_set_base_with_per_point_names():
    m = TwinMap(voxel_m=0.1)
    xyz = np.array([[0.05, 0.05, 0.05], [1.05, 0.05, 0.05]], np.float32)
    m.set_base(xyz, np.array([[255, 0, 0], [0, 255, 0]]), None, ["a", "b"])
    x, c, s = m.voxels()
    assert len(x) == 2 and np.allclose(np.sort(x[:, 0]), [0.05, 1.05], atol=1e-5)
    assert sorted(m._srcs[i] for i in s) == ["a", "b"]


def test_package_round_trip(tmp_path):
    m = filled_map()
    L = PixelLayers((20, 30), min_blob=1, scale_align=False)
    for t in range(4):
        L.update(np.full((20, 30), 4.0, np.float32), np.full((20, 30, 3), 77, np.uint8), t * 2.0)
    assert (L.B > 0).all()
    so = SceneObjects()
    so.step(0.0, box(2, 0), removed_P=box(1.5, 0))
    for i in range(1, 6):
        so.step(float(i), box(2 + 0.4 * i, 0))
    r = np.random.default_rng(1)
    yy, xx = np.mgrid[0:48, 0:64]
    bgr = np.dstack([xx * 4, yy * 5, (xx + yy) * 2]).astype(np.uint8)     # 매끈한 영상 (jpg 손실 작게)
    depth = r.uniform(0.5, 6.0, (48, 64)).astype(np.float32)
    K = np.array([[50.0, 0, 32], [0, 50, 24], [0, 0, 1]])
    T_rc = np.eye(4); T_rc[:3, 3] = [0.1, 0, 0]
    T_mr = np.eye(4); T_mr[:3, 3] = [1, 2, 3]
    occ = {"grid": np.zeros((5, 5), np.uint8)}
    pkg = mapstore.work_dir(tmp_path, "zoneA", m.map_id)
    man = mapstore.save(pkg, tmap=m, sources={"camA": {"provider": "rs", "T_map_rig": T_mr, "method": "floor_plane",
                                                       "floor": {"h": 1.2}}},
                        layers={"camA/rig": {"views": [L, None], "angles": [0.0, 90.0]}}, scene=so, scene_now=5.0,
                        keyframes=[("camA/rig", bgr, depth, K, T_rc, T_mr), ("camA/rig", bgr, None, K, T_rc, T_mr)],
                        files={"occupancy_pgm": ("occupancy.pgm", b"P5\n5 5\n255\n" + bytes(25)),
                               "occupancy_yaml": ("occupancy.yaml", "resolution: 0.05\n"),
                               "occupancy": ("occupancy.npz", occ)},
                        stats={"frames": 3}, note="시험")
    assert man["schema"] == "twin_map/1" and man["stats"]["voxels"] == m.count()
    assert not os.path.exists(pkg + ".old") and not any(".tmp-" in f for f in os.listdir(os.path.dirname(pkg)))
    # PLY 는 core.read_ply 로 읽힌다
    xyz, rgb = read_ply(os.path.join(pkg, "background.ply"))
    assert len(xyz) == m.count()

    p = mapstore.load(pkg)
    assert p.manifest["note"] == "시험" and p.manifest["zone"] == "zoneA"
    assert np.allclose(p.source_T("camA"), T_mr)
    m2 = TwinMap(voxel_m=0.05, min_hits=2)
    assert p.restore(m2) == m.count()
    # 배경 층
    lv = p.layers["camA/rig"]
    assert len(lv["views"]) == 2 and lv["views"][1] is None and np.allclose(lv["angles"], [0, 90])
    L2 = PixelLayers((20, 30))
    assert L2.load_state(lv["views"][0])
    assert np.array_equal(L2.B, L.B) and np.array_equal(L2.C, L.C)
    assert not PixelLayers((10, 10)).load_state(lv["views"][0])     # 크기가 다르면 싣지 않는다
    # 장면 물체 — 시간은 새 now 기준으로
    so2 = SceneObjects()
    so2.load_state(p.objects, now=1000.0)
    o1, o2 = next(iter(so.objs.values())), next(iter(so2.objs.values()))
    assert so2.next_id == so.next_id and o2["state"] == o1["state"]
    assert abs(o2["t"] - 1000.0) < 1e-9 and np.allclose(o2["xy"], o1["xy"]) and o2["cells"] == o1["cells"]
    assert abs(o2["path"][0][0] - (1000.0 - 5.0)) < 1e-9
    so2.step(1001.0, box(4.4, 0))                                   # 이어서 돈다
    assert len(so2.objs) == 1 and next(iter(so2.objs.values()))["t"] == 1001.0
    # 키프레임
    assert len(p.keyframes) == 2
    k0, k1 = p.keyframes
    assert k0["source"] == "camA/rig" and k0["i"] == 0 and k1["i"] == 1
    assert k0["bgr"].shape == bgr.shape and np.abs(k0["bgr"].astype(int) - bgr).mean() < 4
    assert k0["depth"].dtype == np.float32 and np.allclose(k0["depth"], depth, rtol=2e-3)
    assert k1["depth"] is None
    assert np.allclose(k0["K"], K) and np.allclose(k0["T_rig_cam"], T_rc) and np.allclose(k0["T_map_rig"], T_mr)
    # 호출자 파일
    assert open(p.file("occupancy_yaml")).read().startswith("resolution")
    assert np.load(p.file("occupancy"))["grid"].shape == (5, 5)


def test_atomic_save_keeps_old_on_failure(tmp_path, monkeypatch):
    m = filled_map()
    pkg = mapstore.work_dir(tmp_path, "zoneA", m.map_id)
    mapstore.save(pkg, tmap=m, note="옛 판")
    created = mapstore.load(pkg).manifest["created_at_ms"]

    def boom(*a, **k):
        raise RuntimeError("쓰다 죽음")
    monkeypatch.setattr(mapstore, "_write_keyframes", boom)
    with pytest.raises(RuntimeError):
        mapstore.save(pkg, tmap=m, note="새 판", keyframes=[("x", None, None, None, None, None)])
    p = mapstore.load(pkg)
    assert p.manifest["note"] == "옛 판" and p.background is not None
    assert not any(".tmp-" in f for f in os.listdir(os.path.dirname(pkg)))
    monkeypatch.undo()
    mapstore.save(pkg, tmap=m, note="다시")
    man = mapstore.load(pkg).manifest
    assert man["note"] == "다시" and man["created_at_ms"] == created     # 처음 만든 시각은 잇는다


def test_swap_crash_reads_old(tmp_path):
    m = filled_map()
    pkg = mapstore.work_dir(tmp_path, "zoneA", m.map_id)
    mapstore.save(pkg, tmap=m, note="옛 판")
    os.rename(pkg, pkg + ".old")                    # 바꿔 끼우는 사이에 죽음
    assert mapstore.load(pkg).manifest["note"] == "옛 판"
    assert mapstore.latest(tmp_path, "zoneA").endswith("work.old")
    mapstore.save(pkg, tmap=m, note="새 판")
    assert mapstore.load(pkg).manifest["note"] == "새 판" and not os.path.exists(pkg + ".old")


def test_missing_files_tolerated(tmp_path):
    assert mapstore.load(tmp_path / "없음") is None
    m = filled_map()
    pkg = mapstore.work_dir(tmp_path, "zoneA", m.map_id)
    mapstore.save(pkg, tmap=m, scene={"objs": []}, keyframes=[("cam", np.zeros((8, 8, 3), np.uint8), None, None,
                                                                None, None)])
    for f in ("background.npz", "objects.json", "keyframes/cam_0.jpg"):
        os.remove(os.path.join(pkg, f))
    p = mapstore.load(pkg)
    assert p.objects is None and p.file("objects") is None
    assert p.background is not None and len(p.background["xyz"]) == m.count()    # PLY 로 대신
    assert p.keyframes[0]["bgr"] is None
    m2 = TwinMap(voxel_m=0.05, min_hits=2)
    assert p.restore(m2) == m.count()
    os.remove(os.path.join(pkg, "background.ply"))
    with open(os.path.join(pkg, "manifest.json"), "w") as f:
        f.write("{망가짐")
    p = mapstore.load(pkg)
    assert p.manifest is None and p.background is None and p.restore(m2) == 0
    so = SceneObjects()
    so.load_state({}, now=0.0)
    assert so.objs == {} and so.next_id == 1


def test_latest_and_list_maps(tmp_path):
    assert mapstore.latest(tmp_path, "zoneA") is None and mapstore.list_maps(tmp_path / "x") == []
    for mid, t in (("m1", 1000), ("m2", 3000), ("m3", 2000)):
        m = TwinMap(voxel_m=0.1, zone="zoneA", map_id=mid)
        mapstore.save(mapstore.work_dir(tmp_path, "zoneA", mid), tmap=m, saved_at_ms=t)
    m = TwinMap(voxel_m=0.1, zone="zoneB", map_id="b1")
    mapstore.save(mapstore.work_dir(tmp_path, "zoneB", "b1"), tmap=m, saved_at_ms=9000)
    assert mapstore.latest(tmp_path, "zoneA") == mapstore.work_dir(tmp_path, "zoneA", "m2")
    assert [r["map_id"] for r in mapstore.list_maps(tmp_path)] == ["b1", "m2", "m3", "m1"]
    # 확정 판만 있는 맵이 더 최근이면 그 판
    m = TwinMap(voxel_m=0.1, zone="zoneA", map_id="m4")
    mapstore.save(mapstore.version_dir(tmp_path, "zoneA", "m4", 1), tmap=m, saved_at_ms=5000, confirmed=True)
    assert mapstore.latest(tmp_path, "zoneA") == mapstore.version_dir(tmp_path, "zoneA", "m4", 1)
    assert json.load(open(os.path.join(mapstore.latest(tmp_path, "zoneA"), "manifest.json")))["confirmed"]


def test_checkpointer():
    c = mapstore.Checkpointer(10)
    assert not c.due(0.0) and not c.due(5.0) and c.due(10.0) and not c.due(15.0) and c.due(21.0)
    assert not mapstore.Checkpointer(0).due(100.0)
