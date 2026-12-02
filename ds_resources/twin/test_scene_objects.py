"""배경 층 · 장면 물체 · 광선 비우기 — 합성 자료로"""
import numpy as np
from ds_resources.twin.scene_layers import PixelLayers
from ds_resources.twin.scene_objects import SceneObjects
from ds_resources.twin.carve import VoxelCarver

RGB = np.zeros((40, 40, 3), np.uint8)


def wall(v=5.0):
    return np.full((40, 40), v, np.float32)


def test_layers_person_blocked_object_promoted_and_cleared():
    L = PixelLayers((40, 40), min_blob=1, scale_align=False)
    t = 0.0
    for _ in range(4):
        L.update(wall(), RGB, t); t += 2
    assert (L.B > 0).all()
    d = wall(); d[10:20, 10:20] = 2.0           # 앞에 무엇이 섰다
    blk = np.zeros((40, 40), bool); blk[10:20, 10:20] = True
    for i in range(40):                          # 80 초 — 사람으로 막혀 있으면 배경이 되지 않는다
        dyn = L.update(d, RGB, t, blk if i % 3 == 0 else None); t += 2
        assert dyn[15, 15]
    assert abs(L.B[15, 15] - 5.0) < 0.3
    L2 = PixelLayers((40, 40), min_blob=1, scale_align=False)
    t = 0.0
    for _ in range(4):
        L2.update(wall(), RGB, t); t += 2
    promoted = False
    for _ in range(40):                           # 막히지 않은 물건은 60 초 뒤 배경
        L2.update(d, RGB, t); t += 2
        promoted |= bool(L2.changed[15, 15])
    assert promoted and abs(L2.B[15, 15] - 2.0) < 0.2
    for _ in range(3):                            # 치우면 뒤가 보여 배경이 멀리로
        L2.update(wall(), RGB, t); t += 2
        if L2.removed_depth[15, 15] > 0:
            assert abs(L2.removed_depth[15, 15] - 2.0) < 0.2
    assert abs(L2.B[15, 15] - 5.0) < 0.3


def box(x, y, n=400, s=0.4, z=0.5, seed=0):
    r = np.random.default_rng(seed)
    return np.c_[x + r.uniform(-s / 2, s / 2, n), y + r.uniform(-s / 2, s / 2, n), r.uniform(0.1, z, n)].astype(np.float32)


def test_background_object_starts_moving_then_mobile():
    so = SceneObjects()
    ev = so.step(0.0, box(2, 0), removed_P=box(1.5, 0))          # 배경 자리가 비고 옆에 덩어리
    assert any(e["type"] == "이동 시작" for e in ev)
    for i in range(1, 6):
        ev = so.step(float(i), box(2 + 0.4 * i, 0))
    o = next(iter(so.objs.values()))
    assert o["state"] == "이동 중" and "배경이던 자리에서 떠남" in o["evidence"]
    assert not so.mobile_cells()                    # 움직임만으로는 막지 않는다 (사람이 옮긴 의자일 수 있다)
    for i in range(6, 70):                          # 멈춰 머묾 → 배경이 됨 (옮겨짐)
        so.step(float(i), box(4, 0))
    so.step(70.0, box(4, 0), promoted_P=box(4, 0))
    assert any(e["type"] == "옮겨짐" for e in so.events)
    so.step(100.0, box(5, 0), removed_P=box(4, 0))  # 같은 것이 또 떠남 → 반복 이동 → 이동 물체
    o = max(so.objs.values(), key=lambda x: x["id"])
    assert o["state"] == "이동 물체" and any("반복 이동" in e for e in o["evidence"])
    assert so.mobile_cells()


def test_furniture_relocated():
    so = SceneObjects()
    so.step(0.0, box(3, 1), removed_P=box(1, 1))                  # 의자가 1 m → 3 m 로
    for i in range(1, 70):
        so.step(float(i), box(3, 1))
    so.step(70.0, np.zeros((0, 3), np.float32), promoted_P=box(3, 1))
    kinds = [e["type"] for e in so.events]
    assert "옮겨짐" in kinds and "이동 물체로" not in kinds
    e = next(e for e in so.events if e["type"] == "옮겨짐")
    assert abs(e["frm"][0] - 1) < 0.3 and abs(e["xy"][0] - 3) < 0.3


def test_robot_position_evidence():
    so = SceneObjects()
    so.step(0.0, box(1, 1))
    ev = so.step(1.0, box(1, 1), robots=[("go1-001", (1.1, 1.0))])
    assert any(e["type"] == "이동 물체로" for e in ev)
    assert next(iter(so.objs.values()))["cls"] == "go1-001"


def test_far_blobs_ignored():
    so = SceneObjects(max_range=8.0)
    so.step(0.0, box(12, 0))
    assert not so.objs


def test_carver_removes_passed_through_keeps_wall():
    vc = VoxelCarver(stride=1, margin_rel=0.0, floor_keep_z=None)
    wallP = np.c_[np.full(200, 3.0), np.linspace(-0.5, 0.5, 200), np.full(200, 1.0)].astype(np.float32)
    vc.add(np.vstack([wallP, [[1.5, 0.0, 1.0]]]), (0, 0, 1.0))          # 사람 점 하나 (1.5 m)
    for _ in range(4):
        vc.add(wallP, (0, 0, 1.0))                                        # 그 뒤 벽만 보임 → 광선이 지나감
    c = vc.centers()
    assert not (np.abs(c[:, 0] - 1.5) < 0.06).any()
    assert (np.abs(c[:, 0] - 3.0) < 0.06).sum() > 10


def test_mobile_object_reidentified_after_leaving_view():
    so = SceneObjects()
    so.step(0.0, box(1, 1, z=0.4))
    so.step(1.0, box(1, 1, z=0.4), robots=[("go1-001", (1, 1))])
    so.step(30.0, np.zeros((0, 3), np.float32))                    # 시야 밖으로
    so.step(90.0, box(3, -2, z=0.4, seed=1))                        # 같은 모양이 다른 곳에 — 이동 물체로 잇는다
    o = max(so.objs.values(), key=lambda x: x["id"])
    assert o["state"] == "이동 물체" and o["cls"] == "go1-001" and any("다시 봄" in e for e in o["evidence"])
    so.step(95.0, box(-2, 2, z=1.6, s=0.5, seed=2))                 # 모양이 다른 것은 잇지 않는다
    o2 = max(so.objs.values(), key=lambda x: x["id"])
    assert o2["state"] == "머묾"


def test_self_moving_vs_carried():
    """사람 탐지가 있을 때: 옆에 사람 없이 움직인 것은 이동 물체, 사람과 같이 움직인 것은 이동 중(옮겨짐 후보)"""
    so = SceneObjects()
    so.step(0.0, np.vstack([box(0, 0, z=1.7), box(3, 0, z=0.4, seed=1)]))
    person = min(so.objs.values(), key=lambda o: abs(o["xy"][0]))
    so.add_evidence(person["id"], "사람 탐지", mobile=True, cls="person", now=0.0)
    for i in range(1, 8):                                            # 사람이 의자(0.5 m 옆)를 끌고 감, 로봇은 혼자 감
        so.step(float(i), np.vstack([box(0.3 * i, 0, z=1.7), box(0.3 * i + 0.5, 0.0, z=0.8, seed=3),
                                     box(3, 0.4 * i, z=0.4, seed=1)]))
    robot = [o for o in so.objs.values() if abs(o["zmax"] - 0.4) < 0.1]
    assert robot and robot[0]["state"] == "이동 물체" and any("혼자 이동" in e for e in robot[0]["evidence"])
