"""3D 창 영상 기능 — rerun 없이 가짜 rr 로 경로 · 정리 · 표 · 늦은 그리기 · 영상 받기를 본다"""
import io
import types

import numpy as np

from ds_resources.twin import viewer as V


class RR:
    """가짜 rr — 만든 것은 (이름, args, kwargs), log 는 (경로, 그것) 으로 남긴다"""
    ViewCoordinates = type("VC", (), {"RDF": "RDF"})
    MediaType = type("MT", (), {"MARKDOWN": "md"})

    def __init__(self):
        self.logged = []
        self.times = []

    def __getattr__(self, k):
        return lambda *a, **kw: (k, a, kw)

    def log(self, path, x, static=False):
        self.logged.append((path, x))

    def set_time(self, name, **kw):
        self.times.append((name, kw))

    def paths(self, kind=None):
        return [p for p, x in self.logged if kind is None or x[0] == kind]


def test_labels_merge_cap_and_conf():
    labels = [{"source": "a", "name": "person", "conf": 0.5, "xyz": [0, 0, 0]},
              {"source": "a", "name": "person", "conf": 0.9, "xyz": [0.3, 0, 0]},   # 0.5 m 안 — 높은 것만
              {"source": "a", "name": "person", "conf": 0.6, "xyz": [2, 0, 0]},     # 멀다 — 따로
              {"source": "a", "name": "chair", "conf": 0.7, "xyz": [0.1, 0, 0]},    # 다른 이름 — 따로
              {"source": "a", "name": "cup", "conf": 0.1, "xyz": [5, 0, 0]},        # 낮은 신뢰도 — 숨김
              {"source": "b", "name": "door", "xyz": [1, 1, 0]}]                    # conf 없음 — 둔다
    out = V.clean_labels(labels)
    a = out["a"]
    assert [x["name"] for x in a] == ["person", "chair", "person"]
    assert a[0]["conf"] == 0.9 and a[2]["xyz"] == [2, 0, 0]
    assert len(out["b"]) == 1
    many = [{"source": "a", "name": "n%d" % i, "conf": i / 100, "xyz": [i, 0, 0]} for i in range(30, 60)]
    assert len(V.clean_labels(many)["a"]) == V.LABEL_MAX
    assert len(V.clean_labels(many, max_per_source=3)["a"]) == 3
    rr = RR()
    colors = {}
    V._log_labels(rr, {"labels": labels}, colors)
    paths = [p for p, x in rr.logged if p.startswith("map/labels/") and x[0] == "Points3D"]
    assert paths == ["map/labels/chair/a", "map/labels/door/b", "map/labels/person/a"]   # 클래스별 → 소스별
    pts = [x for p, x in rr.logged if p == "map/labels/person/a"][0]
    assert len(pts[1][0]) == 2 and pts[2]["colors"][0] == colors["label:a"]


def test_tracks_drawn_per_source_and_id():
    rr = RR()
    msg = {"labels": [], "tracks": [
        {"source": "rs", "track_id": 7, "name": "person", "xyz": [1, 2, 0], "trail": [[0, 0, 0], [1, 2, 0]]},
        {"source": "cam360", "track_id": 3, "name": "dog", "xyz": [3, 3, 0], "trail": []}]}
    colors = {}
    V._log_labels(rr, msg, colors)
    assert ("map/tracks", "Clear") in [(p, x[0]) for p, x in rr.logged]
    trail = [x for p, x in rr.logged if p == "map/tracks/rs/7/trail"][0]
    assert trail[0] == "LineStrips3D" and abs(trail[1][0][0][0][2] - V.TRACK_LIFT_M) < 1e-9
    pt = [x for p, x in rr.logged if p == "map/tracks/rs/7"][0]
    assert pt[0] == "Points3D" and pt[2]["labels"] == ["person #7"] and pt[2]["colors"] == [colors["label:rs"]]
    assert "map/tracks/cam360/3" in rr.paths() and "map/tracks/cam360/3/trail" not in rr.paths()


def test_hud_text_and_scalars():
    msg = {"kind": "hud", "ts_ms": 1000, "sources": {"rs": {"fps": 14.96, "lag_ms": 120.4},
                                                     "cam360": {"fps": None, "lag_ms": None}},
           "gpu_mb": 3100, "gpu_total_mb": 8192, "voxels": 12345, "frames": 77,
           "extras": {"pi11": {"method": "pnp", "placed": True}}, "localize": {"robot1": {"tries": 5, "ok": 3}}}
    text = V.hud_text(msg)
    assert "| rs | 15.0 | 120 |" in text and "| cam360 | - | - |" in text
    assert "3100 / 8192 MB" in text and "12345" in text and "77" in text
    assert "pi11(pnp) 놓임" in text and "robot1 3/5" in text
    rr = RR()
    V._log_hud(rr, msg)
    assert rr.paths("TextDocument") == ["hud"]
    assert set(rr.paths("Scalars")) == {"hud/rs/fps", "hud/rs/lag_ms", "hud/gpu_mb"}


def test_dispatch_to_drawer_modules(monkeypatch):
    calls = []
    cov = types.SimpleNamespace(log=lambda rr, msg: calls.append(("cov", msg["kind"])))
    zon = types.SimpleNamespace(log=lambda rr, msg, t: calls.append(("zones", t)))
    mods = {V.DRAWERS["coverage"]: cov, V.DRAWERS["zones"]: zon}

    def fake_import(name):
        if name in mods:
            return mods[name]
        raise ImportError(name)
    monkeypatch.setattr(V.importlib, "import_module", fake_import)
    monkeypatch.setattr(V, "_drawer_cache", {})
    assert V._dispatch(RR(), {"kind": "coverage"})
    assert V._dispatch(RR(), {"kind": "zones"}, 12.5)
    assert calls == [("cov", "coverage"), ("zones", 12.5)]
    assert not V._dispatch(RR(), {"kind": "delta"})
    monkeypatch.setattr(V, "_drawer_cache", {})
    del mods[V.DRAWERS["zones"]]
    assert not V._dispatch(RR(), {"kind": "zones"})                 # 모듈 없음 — 조용히 건너뜀
    assert {"tracks", "coverage", "zones"} <= set(V.OVERLAYS)


def test_frame_fetcher_logs_encoded_images(monkeypatch):
    fetched = []

    def opener(url, timeout=None):
        fetched.append((url, timeout))
        if "bad" in url:
            raise OSError("down")
        return io.BytesIO(b"\xff\xd8jpeg")
    monkeypatch.setattr(V.urllib.request, "urlopen", opener)
    rr = RR()
    ff = V.FrameFetcher(rr, every=1.0)
    K = [[320, 0, 320], [0, 320, 240], [0, 0, 1]]
    ff.update([{"source": "rs", "kind": "pinhole", "K": K, "frame_url": "http://x:10005/frame"},
               {"source": "cam360", "kind": "pano", "K": None, "frame_url": "http://x:10001/frame"},
               {"source": "bad", "kind": "pinhole", "K": K, "frame_url": "http://bad/frame"},
               {"source": "nourl", "kind": "pinhole", "K": K}])
    assert ff.poll(now=100.0) == 2
    imgs = {p: x for p, x in rr.logged if x[0] == "EncodedImage"}
    assert set(imgs) == {"video/rs", "video/cam360"}   # 지도 위에는 영상 없이 시야만
    assert imgs["video/rs"][2] == {"contents": b"\xff\xd8jpeg", "media_type": "image/jpeg"}
    assert all(t == 2.0 for _u, t in fetched) and ff.seen == {"rs", "cam360"}
    n = len(fetched)
    assert ff.poll(now=100.5) == 0 and len(fetched) == n            # 1 초에 한 번만
    assert ff.poll(now=101.1) == 2


def test_views_keep_image_children_between_messages():
    rr = RR()
    shown = set()
    v = {"source": "rs", "kind": "pinhole", "T": np.eye(4).tolist(), "K": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
         "width": 2, "height": 2}
    V._log_views(rr, [v], {}, shown)
    assert ("map/views", "Clear") not in [(p, x[0]) for p, x in rr.logged]
    rr.logged.clear()
    V._log_views(rr, [], {}, shown)
    assert rr.logged == [("map/views/rs", ("Clear", (), {"recursive": True}))] and not shown


def test_blueprint_video_layout_and_hide():
    rrb = RR()
    bp = V.build_blueprint(rrb)                    # 늘 보낸다 — 3D 칸에는 map/** 만 (video/<src> 2D 영상은 넣지 않는다)
    assert bp[1][0][2]["contents"] == ["map/**"] and bp[2]["collapse_panels"] is False
    bp = V.build_blueprint(rrb, hide=["grid"], video=True, spin=0.3)
    assert bp[0] == "Blueprint" and bp[2]["collapse_panels"] is True
    view = bp[1][0]
    assert view[0] == "Spatial3DView"
    assert set(view[2]["overrides"]) == {"map/grid"}      # 소스 위치(카메라 축)는 영상 모드에서도 보인다
    assert view[2]["eye_controls"][2]["spin_speed"] == 0.3
    bp = V.build_blueprint(rrb, layout=True, sources={"rs", "cam360"})
    assert bp[2]["collapse_panels"] is False
    h = bp[1][0]
    assert h[0] == "Horizontal" and h[2]["column_shares"] == [7, 3]
    side = h[1][1]
    origins = [x[2]["origin"] for x in side[1]]
    assert origins == ["video/cam360", "video/rs", "hud", "hud", "scene", "changes", "wifi_status"]
    assert [x[0] for x in side[1]][-5:] == ["TimeSeriesView", "TextDocumentView", "TextDocumentView", "TextDocumentView", "TextDocumentView"]


def test_reset_clears_only_cloud_and_defaults_keep_positions():
    """새 지도는 지도 점만 지운다 — 시야 · 로봇 · 사각지대가 지도를 새로 지을 때마다 사라지지 않게"""
    import inspect
    src = inspect.getsource(V._log_blocks)
    assert 'rr.Clear(recursive=True)' in src and '"map/cloud"' in src and 'rr.log("map", rr.Clear' not in src
    assert "robots" not in V.REVEAL_ORDER and "coverage" not in V.REVEAL_ORDER
    assert "cameras" not in V.VIDEO_HIDE


def test_views_clear_only_when_kind_changes():
    rr = RR()
    shown = set()
    V._VIEW_KIND.clear()
    v = {"source": "rs", "T": __import__("numpy").eye(4).tolist(), "K": [[500, 0, 320], [0, 500, 240], [0, 0, 1]],
         "width": 640, "height": 480}
    V._log_views(rr, [v], {}, shown)
    V._log_views(rr, [v], {}, shown)
    assert not [x for x in rr.logged if x[0] == "map/views/rs" and x[1][0] == "Clear"]
    V._log_views(rr, [dict(v, kind="pano", K=None)], {}, shown)
    assert [x for x in rr.logged if x[0] == "map/views/rs" and x[1][0] == "Clear"]


def test_blueprint_video_side_without_layout():
    rrb = RR()
    bp = V.build_blueprint(rrb, sources={"rs", "cam360"})
    h = bp[1][0]
    assert h[0] == "Horizontal" and h[1][0][0] == "Spatial3DView" and h[2]["column_shares"] == [7, 3]
    side = h[1][1]
    assert side[0] == "Vertical" and side[2]["name"] == "카메라 화면"
    assert [x[2]["origin"] for x in side[1]] == ["video/cam360", "video/rs", "changes", "wifi_status"]   # 카메라 화면 아래 변화 기록 · Wi-Fi 글


def test_class_key_and_default_hide():
    assert V.class_key("office chair") == "office_chair" and V.class_key("a/b") == "a_b" and V.class_key("") == "object"
    assert {"views", "wifi", "wifi_heat"} <= set(V.DEFAULT_HIDE) and V.OVERLAY_ALIAS["robots"] == "position"



def test_wslg_forces_x11_for_cursor(monkeypatch):
    monkeypatch.setattr(V, "_has_xkb_x11", lambda: True)
    env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "WSL_DISTRO_NAME": "Ubuntu"}
    assert V._wslg_x11(env) is True and "WAYLAND_DISPLAY" not in env
    env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "WSL_DISTRO_NAME": "Ubuntu", "DS_TWIN_WAYLAND": "1"}
    assert V._wslg_x11(env) is False and env["WAYLAND_DISPLAY"] == "wayland-0"
    assert V._wslg_x11({"WAYLAND_DISPLAY": "wayland-0", "WSL_DISTRO_NAME": "Ubuntu"}) is False   # X 가 없으면 그대로


def test_wslg_keeps_wayland_without_xkb_x11(monkeypatch):
    monkeypatch.setattr(V, "_has_xkb_x11", lambda: False)
    env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "WSL_DISTRO_NAME": "Ubuntu"}
    assert V._wslg_x11(env) is False and env["WAYLAND_DISPLAY"] == "wayland-0"


def test_find_start_pages_backwards():
    import json as _j

    class R:
        def __init__(self):
            self.items = [("%d-0" % i, {b"data": _j.dumps({"kind": "snapshot" if i == 3 else "delta"}).encode()})
                          for i in range(1, 21)]
            self.calls = []

        def xrevrange(self, stream, max="+", count=None):
            self.calls.append((max, count))
            xs = list(reversed(self.items))
            if max != "+":
                lim = int(max.strip("(").split("-")[0])
                xs = [x for x in xs if int(x[0].split("-")[0]) < lim]
            return xs[:count]
    r = R()
    assert V.find_start(r, "s", page=5) == "3-0"
    assert all(c == 5 for _m, c in r.calls) and len(r.calls) == 4


def test_wifi_heat_map_from_known_positions():
    from ds_resources.twin import viewer_wifi as W
    W.HEAT.clear()
    rr = RR()
    W.KNOWN = {"robot1": [1.1, 2.1, 0.3]}
    for dbm in (-50, -52, -80):
        W.log(rr, {"devices": [{"source": "robot1", "signal_dbm": dbm, "level": "강"}]})
    cells = W.heat_cells()
    assert len(cells) == 1 and cells[0][1] == -52 and cells[0][2] == 3      # 중앙값
    assert "map/wifi_heat" in rr.paths() and "map/wifi/devices/robot1/bars/0" in rr.paths()
    assert not [p for p in rr.paths() if "ap_guess" in p or p.endswith("/device")]
    W.KNOWN = {}
    W.HEAT.clear()


def test_robot_age_turns_grey():
    V.ROBOT_SEEN.clear()
    rr = RR()
    V._log_robot(rr, {"source": "go1", "ts_ms": 1000, "pose": {"xyz": [1, 1, 0.3], "yaw_deg": 0}}, {})
    rr2 = RR()
    V.refresh_robot_age(rr2, now=1000 / 1000.0 + 60)
    pts = [x for p, x in rr2.logged if p == "map/position/go1/position"][0]
    assert "60초 전" in pts[2]["labels"][0] and pts[2]["colors"][0] == [120, 120, 120]
    assert V.known_positions()["go1"] == [1.0, 1.0, 0.3]
    V.ROBOT_SEEN.clear()


def test_shrink_jpeg_makes_big_frames_small():
    import io
    from PIL import Image
    im = Image.effect_noise((3840, 1920), 64).convert("RGB")
    b = io.BytesIO(); im.save(b, "JPEG", quality=95); big = b.getvalue()
    assert len(big) > 200_000
    small = V.shrink_jpeg(big, 640)
    assert len(small) < len(big) / 4 and Image.open(io.BytesIO(small)).width == 640
    assert V.shrink_jpeg(b"x" * 10, 640) == b"x" * 10


def test_free_port_skips_busy():
    import socket
    s = socket.socket(); s.bind(("0.0.0.0", 0)); s.listen(1)
    busy = s.getsockname()[1]
    try:
        assert V.free_port(busy) != busy
    finally:
        s.close()


def test_top_image_and_uv():
    import numpy as np
    xyz = np.array([[0, 0, 0.0], [2, 0, 0.0], [0, -1, 0.0], [1, -0.5, 1.0], [1, -0.5, 3.0]], np.float32)
    rgb = np.array([[10, 10, 10], [20, 20, 20], [30, 30, 30], [200, 0, 0], [0, 0, 255]], np.uint8)
    img, t = V.top_image([(xyz, rgb)], clip_z=2.0, res=0.1)
    assert img is not None and t["h"] >= 10 and t["w"] >= 5
    u, v = V.top_uv([1, -0.5, 0], t)
    assert tuple(img[int(v), int(u)]) == (200, 0, 0)          # 천장 아래 가장 높은 점의 색 (3 m 점은 잘림)
    u0, v0 = V.top_uv([t["x_max"], t["y_max"], 0], t)
    assert (u0, v0) == (0.0, 0.0)                               # x 최대(정면)가 위, y 최대가 왼쪽



def test_wifi_prediction_status_and_warning_outline():
    """측정이 퍼져 있으면 예측 · 경고 테두리, 강하기만 하면 글만 (지도에 칠하지 않음)"""
    from ds_resources.twin import viewer_wifi as W
    import math
    W.HEAT.clear()
    ap = (0.0, 0.0)
    for x in range(0, 9):                                       # AP 에서 멀어질수록 약해지는 측정 (n=3)
        for y in (0, 2):
            d = max(0.3, math.hypot(x - ap[0], y - ap[1]))
            W.heat_add((x, y), -50 - 30 * math.log10(d))          # 8 m 에서 약 -77 dBm
    cells = W.heat_cells()
    f = W.predict(cells)
    assert f is not None and f["fit_db"] < 3.0
    text, weak, mid = W.status(f, cells)
    assert weak > 0 and text.startswith("Wi-Fi 약한 구역")
    rr = RR()
    W.draw_prediction(rr)
    paths = rr.paths()
    assert "wifi_status" in paths and "map/wifi_warn/weak" in paths and "map/wifi_warn/weak/hatch" in paths
    W.HEAT.clear()
    for x in range(0, 3):                                       # 모두 강함 → 경고 없음, 글은 양호
        W.heat_add((x, 0), -45)
        W.heat_add((x, 1.5), -47)
    f2 = W.predict(W.heat_cells())
    t2, w2, m2 = W.status(f2, W.heat_cells())
    assert t2.startswith("Wi-Fi 양호") and w2 == 0 and m2 == 0
    rr2 = RR()
    W.draw_prediction(rr2)
    assert not [p for p in rr2.paths() if p.startswith("map/wifi_warn/")]
    W.HEAT.clear()


def test_wifi_status_and_warning_visible_by_default():
    """Wi-Fi 글(wifi_status)과 약한 구역 경고(map/wifi_warn)는 처음부터 보인다 — 막대 · 전체 덮개만 처음엔 끔"""
    assert "wifi_warn" not in V.DEFAULT_HIDE and "wifi_warn" not in V.REVEAL_ORDER
    bp = V.build_blueprint(RR(), hide=list(V.DEFAULT_HIDE), sources={"cam360"})
    view3d = bp[1][0][1][0]
    hidden = set((view3d[2].get("overrides") or {}).keys())
    assert "map/wifi_warn" not in hidden and {"map/wifi", "map/wifi_heat"} <= hidden
    side = bp[1][0][1][1]
    assert "wifi_status" in [x[2]["origin"] for x in side[1]]


def test_objects_drawer_logs_dynamic_states_and_changes():
    """kind objects — 움직임 층 점, 상태별 물체 표지, 옮겨짐 화살표, 변화 기록 글"""
    import numpy as np
    from ds_resources.twin import viewer_objects as vo
    from ds_resources.twin.core import b64
    calls = []

    class RR:
        def __getattr__(self, name):
            return lambda *a, **k: (name, a, k)

        def log(self, path, x):
            calls.append(path)
    P = np.array([[1, 1, 0.5], [1.1, 1, 0.6]], np.float16)
    msg = {"kind": "objects", "source": "cam360", "dynamic": {"n": 2, "points_b64": b64(P), "colors_b64": b64(np.zeros((2, 3), np.uint8))},
           "objects": [{"id": 3, "state": "이동 물체", "xy": [1, 1], "cls": "person", "area_m2": 0.2, "evidence": []}],
           "changes": [{"type": "옮겨짐", "id": 4, "xy": [3, 1], "frm": [1, 1], "evidence": ["깊이 변화"]}]}
    vo.log(RR(), msg)
    assert {"map/dynamic/cam360", "map/objects/이동 물체/ring", "map/objects/이동 물체/label", "map/changes", "changes"} <= set(calls)
    assert "옮겨짐 #4" in vo.LOG[0]


def test_event_note_goes_under_its_event_and_on_the_map():
    """kind event_note — VLM 설명이 변화 기록의 그 사건 줄 아래 · 지도 위 이름표(map/changes/notes)로"""
    from ds_resources.twin import viewer_objects as vo
    assert V.DRAWERS["event_note"] == "ds_resources.twin.viewer_objects"
    vo.LOG.clear(); vo.NOTES.clear(); vo.EID_LINE.clear()
    rr = RR()
    vo.log(rr, {"kind": "objects", "source": "cam360", "objects": [],
                "changes": [{"type": "옮겨짐", "id": 4, "eid": "m1-e1", "xy": [3, 1], "frm": [1, 1], "evidence": []},
                            {"type": "배경이 됨", "id": 5, "eid": "m1-e2", "xy": [0, 2], "evidence": []}]})
    assert "배경이 됨 #5" in vo.LOG[0] and "옮겨짐 #4" in vo.LOG[1]
    vo.log(rr, {"kind": "event_note", "eid": "m1-e1", "type": "옮겨짐", "xy": [3, 1], "text": "의자가 오른쪽으로 옮겨졌습니다."})
    assert "옮겨짐 #4" in vo.LOG[1] and vo.LOG[2] == "    설명: 의자가 오른쪽으로 옮겨졌습니다."
    assert "map/changes/notes" in rr.paths("Points3D")
    # eid 를 모르는 설명 — 종류 · 자리와 함께 맨 위에
    vo.log(rr, {"kind": "event_note", "eid": "other", "type": "나타남", "xy": [0.5, 0.5], "text": "알 수 없음"})
    assert "설명: 나타남 (0.5, 0.5) — 알 수 없음" in vo.LOG[0]
    assert rr.logged[-1][0] == "changes" and rr.logged[-1][1][0] == "TextDocument"
    # objects 사건엔 eid 가 없다 — 설명의 종류 · 물체 번호로 그 줄을 찾는다
    vo.log(rr, {"kind": "objects", "source": "cam360", "objects": [],
                "changes": [{"type": "옮겨짐", "id": 9, "xy": [2, 2], "frm": [1, 2], "evidence": []}]})
    vo.log(rr, {"kind": "event_note", "eid": "m1-e7", "type": "옮겨짐", "id": 9, "xy": [2, 2], "text": "상자가 옮겨졌습니다."})
    assert "옮겨짐 #9" in vo.LOG[0] and vo.LOG[1] == "    설명: 상자가 옮겨졌습니다."
    # 창의 _dispatch 로도 같은 모듈에 간다
    assert V._dispatch(rr, {"kind": "event_note", "eid": "x", "type": "옮겨짐", "xy": [1, 1], "text": "상자가 없어졌습니다."})
    vo.LOG.clear(); vo.NOTES.clear(); vo.EID_LINE.clear()


def test_map_proposal_and_confirm_lines():
    """kind map_proposal · map_confirmed — 변화 기록 맨 위에 ★ 줄"""
    from ds_resources.twin import viewer_objects as vo
    vo.LOG.clear()
    rr = RR()
    assert V._dispatch(rr, {"kind": "map_proposal", "map_id": "g-1", "reason": ["완성도 82%"],
                            "diff": {"unknown_to_known_m2": 3.2, "free_to_occ_m2": 0.4}})
    assert "맵 확정 제안 (g-1): 완성도 82%" in vo.LOG[0] and "새로 앎 3.2" in vo.LOG[0]
    V._dispatch(rr, {"kind": "map_confirmed", "ok": True, "cmd": "confirm", "map_id": "g-1", "version": "v0001", "by": "kim"})
    assert "맵 확정: g-1 v0001 (kim)" in vo.LOG[0]
    V._dispatch(rr, {"kind": "map_confirmed", "ok": False, "error": "제안 뒤 지도가 바뀜"})
    assert "거절: 제안 뒤 지도가 바뀜" in vo.LOG[0]
    vo.LOG.clear()


def test_track_stats_drawer():
    from ds_resources.twin import tracks as tk
    st = {"heat_m": 0.25, "gate_m": 0.5, "kinds": {
        "person": {"tracks": 3, "seconds": 90.0, "len_m": 12.0, "occupy": {"0,0": 30.0, "4,2": 600.0, "1,0": 2.0},
                   "dwell": {"4,2": 500.0}, "enter": {"0,0": 3}, "exit": {"2,1": 2}, "speed_hist": [0] * 31,
                   "hour": [0] * 24},
        "robot": {"tracks": 1, "occupy": {"8,8": 10.0}}}}
    msg = tk.stats_message(st, "lab", "m1")
    rr = RR()
    assert V._dispatch(rr, msg) is True
    assert rr.logged[0][0] == "map/tracks" and rr.logged[0][1][0] == "Clear"
    paths = rr.paths("Points3D")
    assert paths == ["map/tracks/heat/person", "map/tracks/dwell/person", "map/tracks/gates/person",
                     "map/tracks/heat/robot"]
    heat = [x for p, x in rr.logged if p == "map/tracks/heat/person"][0]
    pts, kw = heat[1][0], heat[2]
    assert pts[0] == [1.125, 0.625, 0.02] and kw["radii"] == 0.125
    assert kw["colors"][0] != kw["colors"][-1]                             # log 초 색
    dw = [x for p, x in rr.logged if p == "map/tracks/dwell/person"][0]
    assert "머묾 8분" in dw[2]["labels"][0]
    g = [x for p, x in rr.logged if p == "map/tracks/gates/person"][0]
    assert sorted(g[2]["labels"]) == ["들어옴 0 · 나감 2", "들어옴 3 · 나감 0"]
