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
