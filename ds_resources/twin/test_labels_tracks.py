"""지도 위 추적 궤적 · 시야 영상 주소 · 마지막 메시지 (labels.Labeler)"""
import json
import time

import numpy as np

from ds_resources.twin import labels as L


class FakeRedis:
    """xrevrange 만 — {키: [(eid, 필드)]} 의 마지막 것"""

    def __init__(self):
        self.s = {}

    def put(self, key, ts, rec):
        self.s.setdefault(key, []).append((("%d-0" % int(ts * 1000)).encode(), {b"result": json.dumps(rec).encode()}))

    def xrevrange(self, key, count=1):
        return list(reversed(self.s.get(key, [])))[:count]

    def scan_iter(self, match=None, count=None):
        pre = match.rstrip("*")
        return [k.encode() for k in self.s if k.startswith(pre)]


def _track_rec(u, tid=7, label="person", dist=None):
    rec = {"width": 3840, "height": 1920, "tracks": [
        {"track_id": tid, "label": label, "confidence": 0.9, "bbox": [u - 20, 940, u + 20, 980], "trajectory": []}],
        "detections": []}
    if dist is not None:
        rec["detections"].append({"track_id": tid, "label": label, "bbox": [u - 20, 940, u + 20, 980], "dist": {"value": dist}})
    return rec


def test_tracks_get_map_xyz_and_trail_that_grows_and_trims():
    r = FakeRedis()
    pts = np.array([[3.0, 0.0, 0.0]])                 # 오른쪽(x) 3 m 에 지도 점
    lab = L.Labeler(r, {"cam360": {"kind": "pano"}}, lambda: {"cam360": np.eye(4)}, lambda: pts, lambda m: None)
    now = time.time()
    r.put("vision_stream:cam360:track", now - 2.0, _track_rec(2880))           # 오른쪽 90° → 광선이 지도 점에
    got = lab.update_tracks({"cam360": np.eye(4)}, pts, now=now - 1.9)
    assert len(got) == 1 and got[0]["track_id"] == 7 and got[0]["name"] == "person"
    assert np.allclose(got[0]["xyz"], [3.0, 0, 0], atol=0.01) and len(got[0]["trail"]) == 1
    # 같은 장은 두 번 더하지 않는다
    assert len(lab.update_tracks({"cam360": np.eye(4)}, pts, now=now - 1.8)[0]["trail"]) == 1
    r.put("vision_stream:cam360:track", now - 1.0, _track_rec(1920, dist=2.0))  # 정면, 거리 2 m
    got = lab.update_tracks({"cam360": np.eye(4)}, pts, now=now - 0.9)
    assert len(got[0]["trail"]) == 2 and np.allclose(got[0]["xyz"], [0, 0, 2.0], atol=0.05)
    # 첫 점이 20 초를 넘으면 그 점만 잘린다 (새 결과는 오래돼 더하지 않음)
    got = lab.update_tracks({"cam360": np.eye(4)}, pts, now=now - 2.0 + L.TRACK_TRAIL_S + 0.5)
    assert len(got) == 1 and len(got[0]["trail"]) == 1
    # 20 초 넘게 안 보이면 번호째 지운다
    assert lab.update_tracks({"cam360": np.eye(4)}, pts, now=now + L.TRACK_TRAIL_S + 1) == []
    assert lab.trails == {}


def test_step_publishes_tracks_frame_url_and_keeps_last():
    r = FakeRedis()
    pts = np.array([[3.0, 0.0, 0.0]])
    sent = []
    lab = L.Labeler(r, {"cam360": {"kind": "pano"}, "rs": {"kind": "pinhole", "hfov_deg": 90.0}},
                    lambda: {"cam360": np.eye(4), "rs": np.eye(4)}, lambda: pts, sent.append,
                    frame_urls={"cam360": "http://127.0.0.1:10001/frame"})
    r.put("vision_stream:cam360:track", time.time() - 0.5, _track_rec(2880))
    r.put("vision_stream:cam360:yoloe", time.time() - 0.5,
          {"width": 3840, "height": 1920, "detections": [{"label": "door", "bbox": [2860, 940, 2900, 980]}]})
    assert lab.step() == 1
    msg = sent[-1]
    assert lab.last is msg and msg["kind"] == "labels"
    assert [t["track_id"] for t in msg["tracks"]] == [7] and msg["tracks"][0]["source"] == "cam360"
    v = {x["source"]: x for x in msg["views"]}
    assert v["cam360"]["frame_url"].endswith(":10001/frame") and "frame_url" not in v["rs"]


def test_old_constructor_still_works():
    lab = L.Labeler(None, {"cam360": {"kind": "pano"}}, None, None, None)
    assert lab.last is None and "frame_url" not in lab.view_of("cam360", np.eye(4))
    assert lab.update_tracks({"cam360": np.eye(4)}, None) == []


def test_moving_object_is_placed_on_the_floor_under_its_feet():
    """움직이는 물체(추적)는 상자 아래쪽 가운데 광선이 바닥(z=0)과 만나는 곳 — 뒤 벽이 아니라"""
    import numpy as np
    from ds_resources.twin import labels as L
    lab = L.Labeler(None, {"cam360": {"kind": "pano"}}, None, None, None)
    T = np.eye(4)
    T[:3, :3] = np.array([[0, 0, 1.0], [-1.0, 0, 0], [0, -1.0, 0]])         # rig(오른 x, 아래 y, 앞 z) → 지도(앞 x, 왼 y, 위 z)
    T[2, 3] = 1.8
    W, H = 3840, 1920
    wall = np.array([[6.0, 0.0, z] for z in np.arange(0.0, 2.0, 0.02)])      # 정면 6 m 벽
    feet_v = H * (0.5 + np.degrees(np.arctan2(1.8, 3.0)) / 180.0)           # 3 m 앞 바닥을 보는 화소 행
    p = lab.locate("cam360", T, [W / 2 - 50, H * 0.45, W / 2 + 50, feet_v], W, H, None, wall, ground=True)
    assert abs(p[2]) < 1e-6 and abs(p[0] - 3.0) < 0.05 and abs(p[1]) < 0.05
    q = lab.locate("cam360", T, [W / 2 - 50, H * 0.45, W / 2 + 50, feet_v], W, H, None, wall)   # 탐지 이름은 예전 그대로
    assert q[0] > 5.5
