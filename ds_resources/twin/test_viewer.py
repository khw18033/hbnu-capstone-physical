import numpy as np

from ds_resources.twin import geometry, synth
from ds_resources.twin.core import TwinMap
from ds_resources.twin.viewer import MapState, main


def test_map_state_accumulates_deltas_and_resets_on_snapshot():
    T = synth.cam_pose()
    depth, _ = synth.render(T)
    pts = geometry.backproject(depth, synth.FX, synth.FY, synth.CX, synth.CY, stride=1)
    m = TwinMap(voxel_m=0.05)
    half = len(pts) // 2
    st = MapState()
    m.integrate("c", pts[:half], None, T, 1)
    st.apply(m.delta())
    m.integrate("c", pts[half:], None, T, 2)
    keys, reset = st.apply(m.delta())
    assert not reset and st.n_points() == m.count()
    keys, reset = st.apply(m.snapshot())
    assert st.n_points() == m.count() and reset              # snapshot 은 갈아 끼운다 (두 번 세지 않는다)
    assert "c" in st.sources
    other = TwinMap(voxel_m=0.05)
    other.integrate("c", pts[:10], None, T, 1)
    keys, reset = st.apply(other.delta())                    # 새 map_id — 처음부터
    assert reset and st.n_points() == other.count()


def test_viewer_without_rerun_prints_hint(monkeypatch, capsys):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "rerun":
            raise ImportError("no rerun")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    assert main(["--stream", "twin_stream:x", "--once"]) == 2
    assert "twin-viewer.txt" in capsys.readouterr().err
    assert np  # numpy 는 core 의존


def test_new_map_drops_previous_map_sources():
    """다른 지도(map_id)가 오면 이전 지도의 블록과 카메라(소스)를 모두 버린다 — 지난 실행의 RealSense 가 남지 않게"""
    from ds_resources.twin.viewer import MapState
    st = MapState()
    st.apply({"map_id": "old", "kind": "snapshot", "sources": [{"source": "realsense", "T_map_frame": {}}]})
    assert "realsense" in st.sources
    _keys, reset = st.apply({"map_id": "new", "kind": "delta", "sources": [{"source": "cam360", "T_map_frame": {}}]})
    assert reset and set(st.sources) == {"cam360"}


def test_ceiling_is_clipped_in_the_window_only():
    """3D 창은 기본으로 2 m 위(천장)를 그리지 않는다 — 지도 상태(MapState)는 그대로"""
    import numpy as np
    from ds_resources.twin import viewer as V
    st = V.MapState()
    st.blocks[("cam360", (0, 0, 0))] = (np.array([[0, 0, 0.5], [0, 0, 2.6]], float), np.zeros((2, 3), np.uint8))
    got = []

    class RR:
        def log(self, path, x, static=False):
            got.append(x)

        def Points3D(self, xyz, colors=None, radii=None):
            return xyz

        def Clear(self, recursive=True):
            return "clear"
    V._log_blocks(RR(), st, [("cam360", (0, 0, 0))], False, 2.0)
    assert len(got[0]) == 1 and len(st.blocks[("cam360", (0, 0, 0))][0]) == 2
    got.clear()
    V._log_blocks(RR(), st, [("cam360", (0, 0, 0))], False, 0)
    assert len(got[0]) == 2


def test_robot_model_sits_on_the_floor_and_faces_its_yaw():
    """로봇 모형은 바닥(z>=0) 위, 머리(카메라)는 방향(yaw) 쪽. 다리 로봇은 몸통이 더 높다"""
    import math
    from ds_resources.twin import viewer as V
    parts = {n: (c, h) for n, c, h, _k in V.robot_model([1.0, 2.0, 0.12], math.radians(90), scale=1.0)}
    head = parts["head"][0][0]
    assert head[1] > 2.0 and abs(head[0] - 1.0) < 1e-6            # yaw 90° → +y 쪽
    for c, h in parts.values():
        for cc, hh in zip(c, h):
            assert cc[2] - hh[2] >= -1e-9                          # 바닥 아래로 내려가지 않는다
    legged = {n: c for n, c, _h, _k in V.robot_model([0, 0, 0.3], 0.0, legged=True, scale=1.0)}
    assert "legs" in legged and legged["body"][0][2] > parts["body"][0][0][2]


def test_views_and_overlay_paths():
    """소스 시야: 원근 카메라는 Pinhole(K · 크기), 360 은 원. 표시 종류는 map/<종류> 로 묶여 켜고 끈다"""
    import numpy as np
    from ds_resources.twin import labels as L, viewer as V
    lab = L.Labeler(None, {"cam360": {"kind": "pano"}, "rs": {"kind": "pinhole", "hfov_deg": 90.0}}, None, None, None)
    v360, vrs = lab.view_of("cam360", np.eye(4)), lab.view_of("rs", np.eye(4), (640, 480))
    assert v360["kind"] == "pano" and v360["K"] is None
    assert vrs["kind"] == "pinhole" and vrs["width"] == 640 and abs(vrs["K"][0][0] - 320.0) < 1e-6
    logged = []

    class RR:
        ViewCoordinates = type("VC", (), {"RDF": "RDF"})

        def __getattr__(self, k):
            return lambda *a, **kw: (k, a, kw)

        def log(self, path, x):
            logged.append((path, x[0]))
    V._log_views(RR(), [v360, vrs], {})
    assert ("map/views/cam360", "LineStrips3D") in logged and ("map/views/rs", "Pinhole") in logged
    assert {"cloud", "views", "labels", "position", "scene"} <= set(V.OVERLAYS)
