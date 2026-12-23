"""merge.py — 매칭 모델 없이 계산 부분만 (4 자유도 변환 · 자세 옮기기 · 잇기 · 합치기 · 다듬기 · 저장)"""
import json
import math
import os

import numpy as np
import pytest

from ds_resources.twin import mapstore
from ds_resources.twin import merge


def _room(n=4000, seed=0, size=(6.0, 5.0)):
    """벽 네 개 + 바닥 점 (z 위, 바닥 z=0)"""
    rng = np.random.default_rng(seed)
    w, h = size
    pts = []
    for _ in range(n):
        side = rng.integers(4)
        u, z = rng.random(), rng.uniform(0.0, 2.2)
        x, y = [(u * w, 0), (u * w, h), (0, u * h), (w, u * h)][side]
        pts.append((x - w / 2, y - h / 2, z))
    fl = np.c_[rng.uniform(-w / 2, w / 2, n // 2), rng.uniform(-h / 2, h / 2, n // 2), np.zeros(n // 2)]
    return np.vstack([np.asarray(pts), fl])


def test_sim_roundtrip_and_parts():
    M = merge.sim_matrix(1.2, math.radians(30), [1.0, -2.0, 0])
    s, th, t = merge.sim_parts(M)
    assert s == pytest.approx(1.2) and math.degrees(th) == pytest.approx(30) and t[:2] == pytest.approx([1, -2])
    P = np.random.default_rng(1).random((10, 3))
    assert merge.sim_apply(np.linalg.inv(M), merge.sim_apply(M, P)) == pytest.approx(P)


def test_move_pose_keeps_points():
    """깊이 s 배 + 새 자세로 올린 점 == 옛 점을 M 으로 옮긴 점"""
    M = merge.sim_matrix(0.8, math.radians(-70), [0.5, 2.0, 0])
    T = np.eye(4)
    T[:3, :3] = [[0, 0, 1], [-1, 0, 0], [0, -1, 0]]
    T[:3, 3] = [0.2, -0.1, 1.5]
    Trc = np.eye(4)
    Trc[:3, 3] = [0.03, 0, 0]
    q = np.array([0.4, -0.2, 2.5])                      # 카메라 좌표 점 (깊이 2.5)
    old = (T @ Trc @ np.r_[q, 1])[:3]
    Tn, Trcn, s = merge.move_pose(M, T, Trc)
    new = (Tn @ Trcn @ np.r_[q * s, 1])[:3]
    assert new == pytest.approx(merge.sim_apply(M, [old])[0])
    assert np.linalg.det(Tn[:3, :3]) == pytest.approx(1.0)


def test_solve_recovers_transform_and_rejects_noise():
    rng = np.random.default_rng(2)
    A = np.c_[rng.uniform(-3, 3, (300, 2)), rng.uniform(0, 2, 300)]
    M = merge.sim_matrix(1.1, math.radians(100), [-1.5, 0.7, 0])
    B = merge.sim_apply(M, A) + rng.normal(0, 0.02, (300, 3))
    r = merge.solve(A, B)
    assert r["ok"], r["why"]
    s, th, t = merge.sim_parts(r["M"])
    assert s == pytest.approx(1.1, abs=0.02) and math.degrees(th) == pytest.approx(100, abs=1)
    bad = merge.solve(A, np.c_[rng.uniform(-3, 3, (300, 2)), rng.uniform(0, 2, 300)])
    assert not bad["ok"]


def test_chain_composes_through_middle_and_reports_loop():
    Mab = merge.sim_matrix(1.0, math.radians(20), [1, 0, 0])      # a → b
    Mbc = merge.sim_matrix(0.9, math.radians(-50), [0, 2, 0])     # b → c (c = 기준)
    edges = [{"a": "a", "b": "b", "ok": True, "inliers": 100, "M": Mab},
             {"a": "b", "b": "c", "ok": True, "inliers": 200, "M": Mbc},
             {"a": "a", "b": "c", "ok": True, "inliers": 50, "M": Mbc @ Mab},          # 고리 — 맞음
             {"a": "x", "b": "c", "ok": False, "inliers": 10, "M": np.eye(4)}]
    to_base, path, loops = merge.chain(["a", "b", "c", "x"], edges, "c")
    assert "x" not in to_base
    assert path["a"] == ["a", "b", "c"]
    assert to_base["a"] == pytest.approx(Mbc @ Mab)
    assert loops and loops[0]["ok"]


def test_chain_inverts_edge_direction():
    Mcb = merge.sim_matrix(1.2, math.radians(40), [0.5, 0.5, 0])  # 기준 c → b 로만 알 때
    to_base, _, _ = merge.chain(["b", "c"], [{"a": "c", "b": "b", "ok": True, "inliers": 99, "M": Mcb}], "c")
    assert to_base["b"] == pytest.approx(np.linalg.inv(Mcb))


def _state(xyz, src="cam360"):
    n = len(xyz)
    return {"xyz": np.asarray(xyz, np.float32), "rgb": np.full((n, 3), 100, np.uint8), "hits": np.ones(n, np.int32),
            "npts": np.ones(n, np.int64), "src": np.zeros(n, np.int16), "has_color": np.ones(n, bool), "srcs": [src]}


def test_merge_background_keeps_shared_and_newest():
    shared = np.array([[1.0, 1.0, 0.5]])
    only_old = np.array([[4.0, 4.0, 0.5]])
    only_new = np.array([[-4.0, -4.0, 0.5]])
    parts = {"old1": _state(np.vstack([shared, only_old])), "old2": _state(shared + 0.03),
             "new": _state(np.vstack([shared + 0.01, only_new]), src="realsense")}
    st, sup, stats = merge.merge_background(parts, "new")
    xy = {tuple(np.round(p[:2]).astype(int)) for p in st["xyz"]}
    assert (1, 1) in xy and (-4, -4) in xy and (4, 4) not in xy      # 한 옛 맵만 본 칸은 뺀다
    assert stats["dropped_single"] == 1
    assert st["srcs"] == ["cam360", "realsense"]
    assert sup.max() == 3


def test_refine_pulls_scaled_walls_in():
    ref = _room()
    truth = merge.sim_matrix(1.0, 0.0, [0, 0, 0])
    other = merge.sim_apply(np.linalg.inv(merge.sim_matrix(0.9, math.radians(4), [0.3, -0.2, 0])), ref)
    M0 = merge.sim_matrix(1.0, 0.0, [0, 0, 0])                      # 특징점이 덜 맞춘 상태
    M1, d = merge.refine(ref, other, M0)
    assert d["used"], d
    assert d["fit_after"] > d["fit_before"]
    assert merge.wall_fit(ref, merge.sim_apply(M1, other)) > 0.8
    assert truth is not None


def test_refine_refuses_big_jump():
    ref = _room()
    far = merge.sim_apply(merge.sim_matrix(1.0, 0.0, [3.0, 0, 0]), ref)
    M1, d = merge.refine(ref, far, np.eye(4), radii=(4.0, 1.0, 0.2))
    assert not d["used"] and M1 == pytest.approx(np.eye(4))


def test_save_merged_writes_package(tmp_path):
    """작은 가짜 맵 둘 → 새 맵 폴더 (원래 맵은 그대로) · 키프레임 · 사건 · 궤적 좌표가 기준 쪽으로"""
    from ds_resources.twin.core import TwinMap
    root, zone = str(tmp_path), "z"
    M = merge.sim_matrix(1.0, math.radians(90), [1.0, 0, 0])        # b → a
    room = _room(1500)
    pk = {}
    for mid, pts in (("z-aaaa0001", room), ("z-bbbb0002", merge.sim_apply(np.linalg.inv(M), room))):
        tm = TwinMap(voxel_m=0.05, zone=zone, map_id=mid)
        tm.integrate("cam360", pts, None, np.eye(4), 0)
        Tr = np.eye(4)
        Tr[2, 3] = 1.5
        kf = {"source": "cam360", "bgr": np.zeros((8, 8, 3), np.uint8), "depth": np.ones((8, 8), np.float32),
              "K": np.eye(3), "T_rig_cam": np.eye(4), "T_map_rig": Tr}
        mapstore.save(mapstore.work_dir(root, zone, mid), tmap=tm, keyframes=[kf],
                      sources={"cam360": {"provider": "p", "T_map_rig": Tr, "method": "floor_plane", "floor": {}}},
                      stats={"frames": 10 if mid.endswith("1") else 5})
        md = mapstore.map_dir(root, zone, mid)
        with open(os.path.join(md, "events.jsonl"), "w") as f:
            f.write(json.dumps({"eid": mid + "-e1", "t": 1.0, "xy": [1.0, 0.0], "images": None}) + "\n")
        os.makedirs(os.path.join(md, "tracks"), exist_ok=True)
        with open(os.path.join(md, "tracks", "robots_x.jsonl"), "w") as f:
            f.write(json.dumps({"tid": "robot1", "pts": [[0.0, 1.0, 0.0]]}) + "\n")
        pk[mid] = mapstore.load(mapstore.work_dir(root, zone, mid))
    to_base = {"z-aaaa0001": np.eye(4), "z-bbbb0002": M}
    rep = {"placed": {m: {"path": [m]} for m in to_base}, "left_out": [], "background": {}}
    parts = {}
    for m in to_base:
        st = dict(pk[m].background)
        st["xyz"] = merge.sim_apply(to_base[m], st["xyz"]).astype(np.float32)
        parts[m] = st
    merged, sup, _ = merge.merge_background(parts, "z-aaaa0001")
    new = merge.save_merged(root, zone, "z-cccc0003", pk, to_base, "z-aaaa0001", merged, sup, rep, log=lambda *a: None)
    out = mapstore.load(mapstore.work_dir(root, zone, new))
    assert out is not None and len(out.keyframes) == 2
    kb = [k for k in out.keyframes if not np.allclose(k["T_map_rig"][:2, 3], 0)][0]
    assert kb["T_map_rig"][:2, 3] == pytest.approx([1.0, 0.0])        # b 의 카메라가 기준 좌표로
    md = mapstore.map_dir(root, zone, new)
    ev = [json.loads(x) for x in open(os.path.join(md, "events.jsonl"))]
    assert {e["from_map"] for e in ev} == set(to_base)
    assert [e["xy"] for e in ev if e["from_map"] == "z-bbbb0002"][0] == pytest.approx([1.0, 1.0])
    tr = [json.loads(x) for x in open(os.path.join(md, "tracks", "robots_x.jsonl"))]
    assert {t["from_map"] for t in tr} == set(to_base)                 # 이름이 같은 궤적 파일은 이어 쓴다
    assert os.path.isfile(os.path.join(md, "proposal.json"))
    assert not os.path.isdir(mapstore.work_dir(root, zone, "z-aaaa0001") + ".old")   # 원래 맵 그대로


def _cluttered_room(seed, M):
    """9 × 9 m 방 벽 + 가운데 잡동사니, M 으로 옮긴 좌표"""
    rng = np.random.default_rng(seed)
    room = _room(6000, seed=seed, size=(9.0, 9.0))
    junk = np.c_[rng.normal(0, 0.8, (3000, 2)), rng.uniform(0.3, 1.5, 3000)]
    return merge.sim_apply(M, np.vstack([room, junk]))


def test_room_rect_finds_walls_not_clutter():
    M = merge.sim_matrix(1.0, math.radians(33), [0.4, -0.3, 0])
    r = merge.room_rect(_cluttered_room(3, M), origin=(0.4, -0.3))
    assert r is not None
    assert sorted(r["span"]) == pytest.approx([9.0, 9.0], abs=0.2)
    assert (r["axis_deg"] - 33) % 90 == pytest.approx(0, abs=1.0) or (r["axis_deg"] - 33) % 90 == pytest.approx(90, abs=1.0)


def test_rect_transform_uses_hint_for_square_room():
    Ma = merge.sim_matrix(1.0, 0.0, [0, 0, 0])
    true = merge.sim_matrix(1.1, math.radians(100), [1.0, 2.0, 0])     # a → b
    a = _cluttered_room(4, Ma)
    b = merge.sim_apply(true, a)
    ra, rb = merge.room_rect(a), merge.room_rect(b, origin=(1.0, 2.0))
    M, k = merge.rect_transform(ra, rb, yaw_hint_deg=95.0)              # 특징점이 대략 95° 라고 할 때
    s, th, t = merge.sim_parts(M)
    assert s == pytest.approx(1.1, abs=0.03)
    assert math.degrees(th) == pytest.approx(100, abs=1.5)
    assert t[:2] == pytest.approx([1.0, 2.0], abs=0.15)


def test_move_background_per_source_and_drop():
    st = _state(np.array([[1.0, 0, 0.5], [2.0, 0, 0.5], [3.0, 0, 0.5]]))
    st["srcs"] = ["cam360", "realsense", "other"]
    st["src"] = np.array([0, 1, 2], np.int16)
    M = merge.sim_matrix(1.0, 0.0, [10, 0, 0])
    R = merge.sim_matrix(1.0, 0.0, [0, 5, 0])
    out = merge.move_background(st, M, {"realsense": R, "other": None})
    assert len(out["xyz"]) == 2 and len(out["rgb"]) == 2
    assert out["xyz"][0] == pytest.approx([11, 0, 0.5]) and out["xyz"][1] == pytest.approx([2, 5, 0.5])
    kfs = merge.move_keyframes(type("P", (), {"keyframes": [
        {"source": "realsense", "T_map_rig": np.eye(4), "T_rig_cam": None, "depth": None},
        {"source": "other", "T_map_rig": np.eye(4), "T_rig_cam": None, "depth": None}]})(), M, "m",
        {"realsense": R, "other": None})
    assert len(kfs) == 1 and kfs[0]["T_map_rig"][:3, 3] == pytest.approx([0, 5, 0])


def test_search_2d_finds_source_placed_outside():
    """방 벽 · 책상 일부만 보는 소스를 방 밖으로 잘못 놓아도 벽 그림으로 방 안 바른 자리를 찾는다"""
    ref = _cluttered_room(5, np.eye(4))
    r = merge.room_rect(ref)
    rng = np.random.default_rng(6)
    cam_true = np.array([-3.0, 1.0, 1.4])
    near = ref[(np.linalg.norm(ref[:, :2] - cam_true[:2], axis=1) < 5.0) & (ref[:, 0] > cam_true[0])]
    vis = near + rng.normal(0, 0.01, near.shape)
    wrong = merge.sim_matrix(1.0, math.radians(25), [0.0, 8.0, 0])  # 방 밖으로
    pts, cam = merge.sim_apply(wrong, vis), merge.sim_apply(wrong, [cam_true])[0]
    cands = merge.search_2d(ref, pts, cam, r)
    assert cands
    best = cands[0]
    fixed = merge.sim_apply(best["C"], [cam])[0]
    assert fixed[:2] == pytest.approx(cam_true[:2], abs=0.3)
