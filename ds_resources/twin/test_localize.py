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
    # 실제 설정: 바닥 로봇은 카메라 높이를 가진다 — 위치 특정이 바닥 제약 PnP 로 높이를 고정한다
    assert lz.robot_camera("ep-001")["height_m"] == 0.12 and lz.robot_camera("robot1")["height_m"] == 0.3


def test_frame_age_from_header():
    import json
    from ds_resources.twin import localize as lz
    h = json.dumps({"ts_ms": 1000_000.0})
    assert abs(lz.frame_age_s(h, now=1060.0) - 60.0) < 1e-6
    assert lz.frame_age_s(None) is None and lz.frame_age_s("x") is None
