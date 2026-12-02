"""여러 고정 카메라 → 지도 하나: 둘째 카메라를 특징점 매칭 자세(또는 손으로 준 자세)로 같은 지도에 놓는다."""
import json

import numpy as np

from ds_resources.twin import multi
from ds_resources.twin.core import TwinMap


class FakeProv:
    name = "fake"

    def __init__(self):
        self._views = [{"img": np.zeros((4, 4, 3), np.uint8), "depth": np.ones((4, 4), np.float32),
                        "K": np.eye(3), "R": np.eye(3)}]

    def points(self, frame):
        pts = np.array([[0.0, 0.0, 1.0], [0.1, 0.0, 1.0], [0.0, 0.1, 1.0]])
        return [(pts, np.full((3, 3), 200, np.uint8), np.eye(4))]


class FakeLoc:
    def __init__(self, T):
        self.T = T

    def solve(self, bgr, K):
        return {"ok": True, "n_inliers": 50, "T_map_cam": self.T}


def make(tmp_path, poses=None):
    p = tmp_path / "twin_poses.json"
    if poses is not None:
        p.write_text(json.dumps(poses))
    ex = multi.ExtraCamera.__new__(multi.ExtraCamera)
    ex.name, ex.log, ex.prov = "realsense", (lambda *_: None), FakeProv()
    ex.T = multi.manual_pose("realsense", p)
    ex.method = "manual" if ex.T is not None else None
    ex.fixes, ex.parts, ex.latest = [], None, {"ts_ms": 1}
    return ex


def test_second_camera_is_placed_by_matching_then_adds_points(tmp_path):
    T = np.eye(4)
    T[:3, 3] = [2.0, 1.0, 0.5]
    ex, tmap = make(tmp_path), TwinMap(voxel_m=0.05)
    loc = FakeLoc(T)
    assert ex.step(tmap, loc) == 0 and ex.T is None              # 세 번 맞춘 뒤에 정한다
    ex.step(tmap, loc)
    assert ex.step(tmap, loc) > 0
    assert ex.method == "feature_match" and np.allclose(ex.T, T)
    assert tmap.count() > 0


def test_manual_pose_file_wins(tmp_path):
    T = np.eye(4)
    T[:3, 3] = [5.0, 0.0, 0.0]
    ex = make(tmp_path, {"realsense": T.tolist()})
    assert ex.method == "manual" and np.allclose(ex.T, T)
    tmap = TwinMap(voxel_m=0.05)
    assert ex.step(tmap, FakeLoc(np.eye(4))) > 0                   # 매칭 없이 바로 더한다


def test_depth_server_is_started_only_when_down_and_stopped_after(monkeypatch):
    """깊이 송출(:8092)이 꺼져 있으면 SSH 로 켜고, 켠 것만 끝날 때 끈다. 다른 포트(MJPEG)는 건드리지 않는다"""
    from ds_resources.twin import sources as S
    calls, up = [], {"v": False}

    class R:
        returncode, stdout, stderr = 0, "", ""

    def ssh(host, cmd, timeout=20):
        calls.append((host, cmd))
        if "nohup" in cmd:
            up["v"] = True
        return R()

    def get(url, timeout=5.0):
        if not up["v"]:
            raise OSError("refused")
        return b"{}"
    monkeypatch.setattr(S, "_get", get)
    assert S.ensure_live("http://h:10001/stream", ssh=ssh, log=lambda *_: None) is False and not calls
    assert S.ensure_live("http://h:8092", ssh=ssh, log=lambda *_: None, wait_s=3) is True
    assert "ss -ltn" in calls[0][1] and "rs_capture.py --serve" in calls[0][1]
    assert S.ensure_live("http://h:8092", ssh=ssh, log=lambda *_: None) is False      # 이미 돈다
    S.stop_started(ssh=ssh)
    assert calls[-1][0] == "h" and "pkill" in calls[-1][1] and S._STARTED == []


def test_labels_put_detections_on_the_map():
    """탐지 상자 중심 → 카메라 광선 → 거리(dist)로, 거리가 없으면 광선에 닿는 지도 점으로 지도 위 이름"""
    from ds_resources.twin import labels as L
    rec = {"width": 3840, "height": 1920, "detections": [
        {"label": "chair", "confidence": 0.8, "bbox": [1900, 940, 1940, 980], "dist": {"value": 2.0}},   # 정면
        {"label": "door", "confidence": 0.7, "bbox": [2860, 940, 2900, 980]},                           # 오른쪽 90°
        {"label": "unconfirmed", "bbox": [0, 0, 10, 10]}]}
    pts = np.array([[3.0, 0.0, 0.0]])            # rig 오른쪽(x) 3 m 에 지도 점
    lab = L.Labeler(None, {"cam360": {"kind": "pano"}}, lambda: {"cam360": np.eye(4)}, lambda: pts, None)
    got = {x["name"]: x for x in lab.labels_for("cam360", np.eye(4), "yoloe", rec, pts)}
    assert set(got) == {"chair", "door"}
    assert np.allclose(got["chair"]["xyz"], [0, 0, 2.0], atol=0.05) and got["chair"]["how"] == "dist"
    assert np.allclose(got["door"]["xyz"], [3.0, 0, 0], atol=0.01) and got["door"]["how"] == "ray"
    K = np.array([[600.0, 0, 640], [0, 600.0, 360], [0, 0, 1]])
    assert np.allclose(L.pinhole_ray(640, 360, K), [0, 0, 1])


def test_scene_text_from_vlm_rides_on_the_camera():
    """상황 분석(VLM) 글은 그 카메라 위(0.4 m)에 — 오래된 글은 내린다"""
    import time as _t
    from ds_resources.twin import labels as L

    class R:
        def __init__(self, age_s):
            self.eid = ("%d-0" % int((_t.time() - age_s) * 1000)).encode()

        def xrevrange(self, key, count=1):
            return [(self.eid, {b"text": "사람 두 명, 바닥에 상자".encode()})] if key == "vlm_stream:cam360" else []
    T = np.eye(4)
    T[:3, 3] = [1.0, 2.0, 1.5]
    got = L.Labeler(R(5), {}, None, None, None).scene_text("cam360", T)
    assert got["text"].startswith("사람") and got["xyz"] == [1.0, 2.0, 1.9]
    assert L.Labeler(R(L.VLM_MAX_AGE_S + 5), {}, None, None, None).scene_text("cam360", T) is None
    assert L.Labeler(R(5), {}, None, None, None).scene_text("ep-001", T) is None


def test_median_depth_ignores_holes():
    import numpy as np
    from ds_resources.twin import multi
    a = np.array([[1.0, 0.0], [2.0, 3.0]], np.float32)
    b = np.array([[1.2, 0.0], [0.0, 3.2]], np.float32)
    c = np.array([[1.1, 5.0], [2.2, 0.0]], np.float32)
    m = multi.median_depth([a, b, c], min_frac=0.5)
    assert abs(m[0, 0] - 1.1) < 1e-6 and m[0, 1] == 0.0 and abs(m[1, 0] - 2.1) < 1e-6


def test_level_place_recovers_yaw_and_shift():
    """바닥에 맞춘 깊이 점 ↔ 지도 점 짝에서 수평 위치 · 방향만 푼다 (틀린 짝이 섞여도)"""
    import math
    import numpy as np
    from ds_resources.twin import multi
    rng = np.random.default_rng(1)
    a = np.c_[rng.uniform(-3, 3, (40, 2)), rng.uniform(0, 1.5, 40)]
    yaw, t = math.radians(30), np.array([1.0, -2.0])
    R = np.array([[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]])
    b = np.c_[a[:, :2] @ R.T + t, a[:, 2]]
    b[:8, :2] += rng.uniform(1, 3, (8, 2))                      # 틀린 짝 8개
    y, tt, n, rmse = multi.level_place(a, b)
    assert abs(math.degrees(y) - 30) < 0.5 and np.allclose(tt, t, atol=0.02) and n >= 30 and rmse < 0.02
    assert multi.level_place(a[:5], b[:5]) is None              # 짝이 모자라면 풀지 않는다
