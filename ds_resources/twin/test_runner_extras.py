import json
import types

from ds_resources.twin import runner, synth


def test_new_args_parse_and_defaults(tmp_path):
    a = runner.build_parser().parse_args(["run", "--provider", "realsense_depth", "--replay", "x"])
    assert a.frames is None and a.hud_every == 1.0 and a.coverage_every == 10.0 and a.zones is None
    assert a.viewer_args == ""
    a = runner.build_parser().parse_args(["run", "--provider", "realsense_depth", "--live", "--frames",
                                          "cam360=http://h:10001/frame", "ep-001=http://h:10004/frame",
                                          "--hud-every", "0", "--viewer-args", "--video --layout"])
    assert a.frames == ["cam360=http://h:10001/frame", "ep-001=http://h:10004/frame"] and a.hud_every == 0
    assert a.viewer_args == "--video --layout"


def test_spawn_viewer_passes_viewer_args(monkeypatch):
    import subprocess
    got = {}

    class P:
        pid = 1

        def __init__(self, cmd, cwd=None):
            got["cmd"] = cmd
    monkeypatch.setattr(subprocess, "Popen", P)
    a = types.SimpleNamespace(zone="twin", redis="redis://x/15", viewer_args="--video --layout --hide grid")
    runner.spawn_viewer(a, log=lambda *_: None)
    assert got["cmd"][-4:] == ["--video", "--layout", "--hide", "grid"]
    runner.spawn_viewer(types.SimpleNamespace(zone="twin", redis=None), log=lambda *_: None)
    assert got["cmd"][-1] == runner.stream_key("twin")


def test_load_zones_default_and_bad(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "DEFAULT_ZONES", str(tmp_path / "none.json"))
    assert runner.load_zones(None, log=lambda *_: None) == []
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert runner.load_zones(str(tmp_path / "bad.json"), log=lambda *_: None) == []
    good = tmp_path / "z.json"
    good.write_text(json.dumps({"zones": [{"name": "A", "polygon": [[0, 0], [1, 0], [1, 1]]}]}), encoding="utf-8")
    monkeypatch.setattr(runner, "DEFAULT_ZONES", str(good))
    assert [z["name"] for z in runner.load_zones(None, log=lambda *_: None)] == ["A"]


class FakeRedis:
    def __init__(self):
        self.sent = []

    def ping(self):
        return True

    def xadd(self, key, fields, **kw):
        self.sent.append(json.loads(fields["data"]))
        return "1-0"

    def set(self, *a, **kw):
        pass

    def scan_iter(self, match=None, count=None):
        return []

    def xrange(self, *a, **kw):
        return []

    def xrevrange(self, *a, **kw):
        return []


def test_replay_publishes_hud_zones_and_coverage(tmp_path, monkeypatch):
    """짧은 녹화로 러너를 돌려 hud · zones · coverage 가 나오는지 (Redis 는 가짜, Labeler · coverage 도 가짜)"""
    fake = FakeRedis()
    monkeypatch.setitem(__import__("sys").modules, "redis",
                        types.SimpleNamespace(Redis=types.SimpleNamespace(from_url=lambda *a, **k: fake)))
    from ds_resources.twin import coverage as cov_mod, labels as lb
    seen = {}

    class FakeLabeler:
        def __init__(self, r, cams, poses, points, publish, log=print, frame_urls=None):
            seen["frame_urls"] = frame_urls
            self.poses, self.publish, self.last = poses, publish, None

        def step(self):
            p = self.poses()
            self.last = {"kind": "labels", "labels": [{"source": "realsense", "name": "person", "xyz": [0.5, 0, 0]}],
                         "tracks": [], "views": [{"source": s} for s in p]}
            self.publish(self.last)
    monkeypatch.setattr(lb, "Labeler", FakeLabeler)
    monkeypatch.setattr(cov_mod, "compute", lambda views, points, **kw: {"kind": "coverage", "n": len(views),
                                                                         "pts": int(len(points))}, raising=False)
    zf = tmp_path / "z.json"
    zf.write_text(json.dumps({"zones": [{"name": "A", "polygon": [[0, -1], [1, -1], [1, 1], [0, 1]],
                                         "targets": ["person"]}]}), encoding="utf-8")
    synth.write_recording(tmp_path / "rec", n=6)
    a = runner.build_parser().parse_args(
        ["run", "--provider", "realsense_depth", "--replay", str(tmp_path / "rec"), "--fps", "0", "--floor-frames", "2",
         "--fusion", "none", "--redis", "redis://fake/15", "--labels", "--labels-every", "0", "--hud-every", "0.0001",
         "--coverage-every", "0.0001", "--zones", str(zf), "--frames", "realsense=http://h:10005/frame"])
    runner.run(a, log=lambda *_: None)
    kinds = [m["kind"] for m in fake.sent]
    assert seen["frame_urls"] == {"realsense": "http://h:10005/frame"}
    assert "hud" in kinds and "labels" in kinds
    z = [m for m in fake.sent if m["kind"] == "zones"]
    assert z and z[-1]["zones"][0]["alert"]
    c = [m for m in fake.sent if m["kind"] == "coverage"]
    assert c and c[-1]["n"] == 1 and c[-1]["pts"] > 0
    h = [m for m in fake.sent if m["kind"] == "hud"][-1]
    assert h["schema"] == "twin/1" and "realsense" in h["sources"]
