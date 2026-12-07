"""reloc — 저장한 맵을 다시 불러올 때 첫 고정 카메라 찾기 (같음 · 옮겨짐 · 못 찾음)"""
import math

import numpy as np
import pytest

from ds_resources.twin import localize as lz
from ds_resources.twin import reloc


class FakeMatcher:
    """그림 대신 (점 번호, 2D) 를 들고 다닌다 — 번호가 같으면 짝 (test_localize 와 같은 것)"""

    def extract(self, img):
        return img

    def keypoints(self, f):
        return f["kp"]

    def match_idx(self, f0, f1):
        pos = {int(i): j for j, i in enumerate(f1["ids"])}
        m = [[a, pos[int(i)]] for a, i in enumerate(f0["ids"]) if int(i) in pos]
        return np.array(m, int).reshape(-1, 2), np.ones(len(m))


K = lz.k_from_hfov(90.0, 640, 480)
R_MAP_CAM = np.array([[0, 0, 1.0], [-1, 0, 0], [0, -1, 0]])     # 광축 → 지도 +x, 화면 아래 → 지도 -z


def Rz(deg):
    a = math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1.0]])


def pose(x=0.0, y=0.0, yaw=0.0, h=1.0):
    T = np.eye(4)
    T[:3, :3] = Rz(yaw) @ R_MAP_CAM
    T[:3, 3] = [x, y, h]
    return T


def scene(n=400, seed=0):
    rng = np.random.default_rng(seed)
    return np.c_[rng.uniform(3, 7, n), rng.uniform(-3, 3, n), rng.uniform(0.05, 2.0, n)]


def render(P_map, T_map_cam, ids=None):
    """지도 점 → 원근 장 (가짜 특징 dict, 깊이) — 점마다 5×5 깊이 조각"""
    ids = np.arange(len(P_map)) if ids is None else np.asarray(ids)
    Tc = np.linalg.inv(T_map_cam)
    pc = P_map @ Tc[:3, :3].T + Tc[:3, 3]
    depth = np.zeros((480, 640), np.float32)
    kp, keep = [], []
    order = np.argsort(-pc[:, 2])                      # 먼 것부터 그려 가까운 것이 덮게
    for i in order:
        z = pc[i, 2]
        if z <= 0.5:
            continue
        u, v = K[0, 0] * pc[i, 0] / z + K[0, 2], K[1, 1] * pc[i, 1] / z + K[1, 2]
        iu, iv = int(round(u)), int(round(v))
        if 3 <= iu < 637 and 3 <= iv < 477:
            depth[iv - 2:iv + 3, iu - 2:iu + 3] = z
            kp.append((iu, iv))
            keep.append(i)
    return {"kp": np.array(kp, float), "ids": ids[keep]}, depth


def keyframes(P, T_old):
    img, depth = render(P, T_old)
    return [("cam360", img, depth, K, np.eye(4), T_old)]


def level_of(T_true, yaw_off=37.0, shift=(1.3, -0.4)):
    """새 실행의 바닥 정합 — 높이 · 기울기는 참값과 같고 수평 방향 · 자리는 임의"""
    G = np.eye(4)
    G[:3, :3] = Rz(yaw_off)
    G[:2, 3] = shift
    return G @ T_true


def test_keyframe_groups_bundle_same_source_and_pose():
    T1, T2 = pose(), pose(1.0)
    kf = [("a", 1, None, K, np.eye(4), T1), ("a", 2, None, K, np.eye(4), T1), ("b", 3, None, K, np.eye(4), T2),
          ("a", 4, None, K, np.eye(4), T1)]
    g = reloc.keyframe_groups(kf)
    assert [len(vs) for vs, _ in g] == [2, 1, 1]
    assert np.array_equal(g[1][1], T2)


def test_same_place_returns_old_pose_exactly():
    P = scene()
    T_old = pose(0.2, 0.1, 15.0)
    img, depth = render(P, T_old)
    r = reloc.relocate(keyframes(P, T_old), [(img, depth, K, np.eye(4))], level_of(T_old), T_old,
                       matcher=FakeMatcher())
    assert r["status"] == "same", r["why"]
    assert r["T_map_rig"] is not T_old and np.array_equal(r["T_map_rig"], T_old)
    assert r["dpos_m"] < 0.02 and abs(r["dyaw_deg"]) < 0.5 and r["inliers"] >= 25


def test_moved_camera_gets_new_pose():
    P = scene()
    T_old = pose(0.0, 0.0, 0.0)
    T_new = pose(0.5, 0.3, 30.0)
    img, depth = render(P, T_new)
    r = reloc.relocate(keyframes(P, T_old), [(img, depth, K, np.eye(4))], level_of(T_new), T_old,
                       matcher=FakeMatcher())
    assert r["status"] == "moved", r["why"]
    assert abs(r["dyaw_deg"] - 30.0) < 1.0
    assert np.allclose(r["T_map_rig"], T_new, atol=0.03)


def test_other_place_is_not_found():
    T_old = pose()
    kf = keyframes(scene(seed=0), T_old)
    # 다른 장소: 같은 번호의 짝이 나오지만(우연한 매칭) 3D 자리가 서로 맞지 않는다
    img, depth = render(scene(seed=1), T_old)
    r = reloc.relocate(kf, [(img, depth, K, np.eye(4))], level_of(T_old), T_old, matcher=FakeMatcher())
    assert r["status"] == "not_found" and r["T_map_rig"] is None, r


def test_no_keyframes_or_floor_is_not_found():
    loc = reloc.make_localizer([], matcher=FakeMatcher())
    assert reloc.relocate(loc, [], np.eye(4))["status"] == "not_found"
    P = scene()
    assert reloc.relocate(keyframes(P, pose()), [], None, matcher=FakeMatcher())["status"] == "not_found"


@pytest.mark.parametrize("dx,dyaw,want", [(0.09, 0.0, "same"), (0.11, 0.0, "moved"), (0.0, 2.9, "same"),
                                          (0.0, 3.1, "moved"), (0.0, -3.1, "moved")])
def test_same_thresholds(dx, dyaw, want):
    T_old = pose(1.0, 2.0, 40.0)
    T_new = pose(1.0 + dx, 2.0, 40.0 + dyaw)
    r = reloc.classify(T_new, T_old, 50, 0.05)
    assert r["status"] == want
    assert abs(r["dyaw_deg"] - dyaw) < 1e-6


def test_height_change_alone_is_not_a_move():
    # 높이는 실행마다 바닥 정합이 정한다 — 같은 자리에서도 몇 cm 흔들려 옮김으로 치지 않는다
    r = reloc.classify(pose(0.0, 0.0, 0.0, h=1.36), pose(0.0, 0.0, 0.0, h=1.28), 50, 0.05)
    assert r["status"] == "same" and abs(r["dz_m"] - 0.08) < 1e-6


def fix(T, n=60, rmse=0.05):
    return {"status": "moved", "T_map_rig": np.asarray(T, float), "inliers": n, "rmse_m": rmse, "why": ""}


def miss(why="인라이어 3 < 25"):
    return {"status": "not_found", "T_map_rig": None, "inliers": 3, "rmse_m": None, "why": why}


def test_relocator_needs_agreeing_fixes_and_ignores_outliers():
    T_old = pose()
    rl = reloc.Relocator([], T_old, need=3, max_tries=8)
    assert rl.add_result(fix(pose(0.02, 0.0, 30.5))) is None
    assert rl.add_result(fix(pose(3.0, 2.0, -80.0))) is None          # 틀린 짝 (먼 자리)
    assert rl.add_result(miss()) is None
    assert rl.add_result(fix(pose(-0.01, 0.01, 29.5))) is None         # 맞는 답 2 + 틀린 답 1
    r = rl.add_result(fix(pose(0.0, 0.02, 30.0)))
    assert r["status"] == "moved" and r["agreed"] == 3 and r["tries"] == 5
    assert abs(r["dyaw_deg"] - 30.0) < 0.6 and r["dpos_m"] < 0.03
    assert rl.add_result(fix(pose())) is r                              # 정한 뒤로는 그대로


def test_relocator_same_keeps_old_pose_exactly():
    T_old = pose(0.3, 0.3, 10.0)
    rl = reloc.Relocator([], T_old, need=3)
    for dx, dy in [(0.03, 0.5), (-0.02, -0.4), (0.01, 0.2)]:
        r = rl.add_result(fix(pose(0.3 + dx, 0.3, 10.0 + dy)))
    assert r["status"] == "same" and np.array_equal(r["T_map_rig"], T_old)


def test_relocator_gives_up_when_fixes_disagree():
    rl = reloc.Relocator([], pose(), need=3, max_tries=5)
    seq = [fix(pose(0, 0, 0)), fix(pose(2, 0, 90)), miss(), fix(pose(0, 3, -90)), miss("짝 4 개 — 너무 적다")]
    out = [rl.add_result(s) for s in seq]
    assert out[:4] == [None] * 4
    assert out[4]["status"] == "not_found" and out[4]["T_map_rig"] is None and "너무 적다" in out[4]["why"]


def test_relocator_runs_relocate_with_fake_matcher():
    P = scene()
    T_old, T_new = pose(), pose(0.4, -0.2, -20.0)
    img, depth = render(P, T_new)
    rl = reloc.Relocator(keyframes(P, T_old), T_old, need=2, matcher=FakeMatcher())
    assert rl.add([(img, depth, K, np.eye(4))], level_of(T_new, 10.0)) is None
    r = rl.add([(img, depth, K, np.eye(4))], level_of(T_new, -50.0))
    assert r["status"] == "moved" and abs(r["dyaw_deg"] + 20.0) < 1.0


def test_real_matcher_same_image_is_same():
    pytest.importorskip("torch")
    pytest.importorskip("lightglue")
    from ds_resources.twin import register as rg
    rng = np.random.default_rng(0)
    img = (rng.random((60, 80)) * 255).astype(np.uint8)
    import cv2
    img = cv2.cvtColor(cv2.resize(img, (640, 480), interpolation=cv2.INTER_NEAREST), cv2.COLOR_GRAY2BGR)
    img = cv2.GaussianBlur(img, (3, 3), 0)
    depth = np.full((480, 640), 3.0, np.float32)                       # 3 m 앞의 벽
    T_old = pose(0.0, 0.0, 0.0)
    try:
        M = rg.Matcher("aliked", max_keypoints=512, device="cpu")
    except rg.MatchUnavailable as e:
        pytest.skip(str(e))
    kf = [("cam", img, depth, K, np.eye(4), T_old)]
    # 벽 하나뿐이라 수평 두 점이 0.3 m 넘게 떨어진 짝이 필요 — 깊이 3 m · 90° 화각이면 충분하다
    r = reloc.relocate(kf, [(img, depth, K, np.eye(4))], level_of(T_old), T_old, matcher=M)
    assert r["status"] == "same", r
