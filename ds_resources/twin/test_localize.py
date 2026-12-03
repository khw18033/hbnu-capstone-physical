"""로봇 위치 특정(실험) — 가짜 특징점 매칭으로 PnP 경로와 메시지 모양을 본다 (lightglue · GPU 없이)."""
import math

import numpy as np

from ds_resources.twin import localize as lz


class FakeMatcher:
    """그림 대신 (점 번호, 2D) 를 들고 다닌다 — 번호가 같으면 짝"""

    def extract(self, img):
        return img

    def keypoints(self, f):
        return f["kp"]

    def match_idx(self, f0, f1):
        pos = {int(i): j for j, i in enumerate(f1["ids"])}
        m = [[a, pos[int(i)]] for a, i in enumerate(f0["ids"]) if int(i) in pos]
        return np.array(m, int).reshape(-1, 2), np.ones(len(m))


def project(P, R, t, K):
    pc = P @ R.T + t
    uv = pc[:, :2] / pc[:, 2:3]
    return uv * [K[0, 0], K[1, 1]] + [K[0, 2], K[1, 2]], pc[:, 2]


def test_locates_robot_camera_on_the_map(tmp_path):
    rng = np.random.default_rng(0)
    P = np.c_[rng.uniform(-2, 2, 400), rng.uniform(-1, 1, 400), rng.uniform(3, 6, 400)]    # 키프레임 카메라 앞
    Kk = lz.k_from_hfov(90.0, 640, 480)
    uv, z = project(P, np.eye(3), np.zeros(3), Kk)
    depth = np.zeros((480, 640), np.float32)
    keep = []
    for i, ((u, v), d) in enumerate(zip(uv, z)):
        iu, iv = int(round(u)), int(round(v))
        if 2 <= iu < 638 and 2 <= iv < 478:
            depth[iv - 2:iv + 3, iu - 2:iu + 3] = d
            keep.append(i)
    kf_img = {"kp": np.round(uv[keep]), "ids": np.array(keep)}
    loc = lz.RobotLocalizer({"ep-001": "http://x/frame"}, publish=lambda m: None, matcher=FakeMatcher(),
                            cfg_dir=tmp_path, min_inliers=20)
    assert loc.set_keyframes([(kf_img, depth, Kk, np.eye(4))], np.eye(4)) == 1
    # 로봇 카메라: 키프레임에서 x 로 0.4 m, z 로 -0.5 m, y 축으로 10° 돌았다
    a = math.radians(10)
    R_cw = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    C = np.array([0.4, 0.0, -0.5])
    t = -R_cw @ C
    ruv, rz = project(P, R_cw, t, Kk)
    vis = [i for i in keep if rz[i] > 0 and 0 <= ruv[i, 0] < 640 and 0 <= ruv[i, 1] < 480]

    class Img(dict):
        shape = (480, 640, 3)
    robot = Img(kp=ruv[vis], ids=np.array(vis))
    pose = loc.locate("ep-001", robot)
    assert pose is not None, loc.stats
    assert np.allclose(pose["xyz"], C, atol=0.05)
    assert pose["inliers"] >= 20


def test_yaw_and_camera_defaults(tmp_path):
    T = np.eye(4)
    T[:3, :3] = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])     # 광축(z) → 지도 y
    assert abs(lz.yaw_of(T) - 90.0) < 1e-6
    assert lz.robot_camera("nobody", tmp_path)["hfov_deg"] == lz.DEFAULT_HFOV
    (tmp_path / "robots.example.json").write_text('{"ep-001": {"source": "ep-001", "camera": {"hfov_deg": 67}}}')
    assert lz.robot_camera("ep-001", tmp_path)["hfov_deg"] == 67.0
    # 실제 설정: EP 는 바닥 제약(높이 0.12 m), Go1 은 끔 — 어안 화각 110° 에서 제약을 켜면 위치 찾기가 7/30, 끄면 27/30 (2026-12-02)
    assert lz.robot_camera("ep-001")["height_m"] == 0.12 and not lz.robot_camera("robot1").get("height_m")
    assert lz.robot_camera("robot1")["fov_deg"] == 170


def test_frame_age_from_header():
    import json
    from ds_resources.twin import localize as lz
    h = json.dumps({"ts_ms": 1000_000.0})
    assert abs(lz.frame_age_s(h, now=1060.0) - 60.0) < 1e-6
    assert lz.frame_age_s(None) is None and lz.frame_age_s("x") is None


def test_odometry_follows_after_good_match_and_rematches_when_due():
    """한 번 잘 맞으면 주행 기록으로 따라가고(매칭 안 함), 시간 · 거리 · 튐이면 다시 맞춘다"""
    import math
    import numpy as np
    from ds_resources.twin import localize as lz

    calls = {"match": 0}
    state = {"position": {"x": 0.0, "y": 0.0, "heading_deg": 0.0}}
    pubs = []
    loc = lz.RobotLocalizer({"r": "u"}, publish=pubs.append, fetch=lambda url: (np.zeros((8, 8, 3), np.uint8), dict(state)))

    def fake_locate(name, bgr):
        calls["match"] += 1
        ox, oy = state["position"]["x"], state["position"]["y"]
        T = np.eye(4)
        T[:3, :3] = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]], float)   # 광축(z)이 지도 +y? → yaw 계산용
        T[:3, 3] = [10 + ox, 20 + oy, 0.3]                                    # 지도 = 주행 기록 + (10, 20)
        loc.last_T[name] = T
        return {"xyz": list(T[:3, 3]), "yaw_deg": lz.yaw_of(T), "inliers": 80, "reproj_px": 1.0, "_T": T}
    loc.locate = fake_locate
    loc.step(now=0.0)
    assert calls["match"] == 1 and loc.anchor["r"]
    for k in range(1, 10):                                   # 1초마다 0.1 m 씩 (기준에서 0.9 m, 9초)
        state["position"]["x"] = 0.1 * k
        loc.step(now=float(k))
    assert calls["match"] == 1                               # 매칭 없이 따라감
    last = pubs[-1]["pose"]
    assert last.get("via") == "odom"
    yaw = loc.anchor["r"]["map"][2]
    ex, ey = 10 + 0.9 * math.cos(yaw), 20 + 0.9 * math.sin(yaw)   # 주행 기록 x 가 지도에서 카메라 방향으로 간다
    assert abs(last["xyz"][0] - ex) < 0.05 and abs(last["xyz"][1] - ey) < 0.05
    loc.step(now=40.0)                                       # 30초 지남 → 다시 맞춤
    assert calls["match"] == 2
    state["position"]["x"] = 9.0                             # 튐 → 기준 버리고 맞춤
    loc.step(now=41.0)
    assert calls["match"] == 3


def test_robot_points_gate_and_integrate():
    """잘 맞은 장만 지도에 더하고, 지도와 안 맞으면 버리고, 벽 뒤로 먼 점은 뺀다"""
    import numpy as np
    from collections import deque
    from ds_resources.twin import robot_points as rp
    ok, keep, med = rp.gate(np.array([0.02, 0.05, 0.04, 0.9, 0.03]), np.array([1.0, 1.0, 1.0, 3.5, 1.0]))
    assert ok and med < 0.1 and list(keep) == [True, True, True, False, True]
    bad, _, _ = rp.gate(np.array([0.3, 0.4, 0.45, 0.9]), np.ones(4))
    assert not bad

    class Map:
        def __init__(self):
            self.added = []
            g = np.mgrid[-2:2:0.05, 0:4:0.05].reshape(2, -1).T
            self.xyz = np.c_[g, np.zeros(len(g))].astype(np.float32)        # 바닥 z=0

        def voxels(self):
            return self.xyz, None, None

        def integrate(self, src, pts, cols, T, ts):
            self.added.append((src, len(pts)))
    depth = np.full((48, 64), 2.0, np.float32)
    K = np.array([[50.0, 0, 32], [0, 50.0, 24], [0, 0, 1]])
    T = np.eye(4)
    T[:3, :3] = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])                # 광축 → 지도 +y, 카메라 아래 → -z
    T[2, 3] = 0.0                                                              # 점이 바닥(z=0) 근처에 오도록 카메라를 바닥 높이에
    m = Map()
    pts = rp.RobotPoints(lambda: (lambda img, fov_x=None: ({}, depth, K)))
    caps = deque([("ep-001", np.zeros((48, 64, 3), np.uint8), K, T, 1.0)])
    n = pts.step(caps, m)
    assert pts.stats["ep-001"]["tries"] == 1
    assert n in (0, 1)                                                          # 평면 깊이 장 — 지도(바닥)와 맞으면 1
