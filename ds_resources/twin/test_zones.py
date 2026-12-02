import json
import os

from ds_resources.twin import viewer_zones, zones

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_example_config_loads():
    zs = zones.load(os.path.join(ROOT, "config", "twin_zones.example.json"))
    assert len(zs) == 1 and zs[0]["targets"] == ["person"] and len(zs[0]["polygon"]) == 4


def test_point_in_concave_polygon():
    L = [[0, 0], [3, 0], [3, 1], [1, 1], [1, 3], [0, 3]]          # ㄴ 자
    assert zones.inside(0.5, 2.5, L) and zones.inside(2.5, 0.5, L)
    assert not zones.inside(2, 2, L) and not zones.inside(-0.1, 0.5, L) and not zones.inside(4, 0.5, L)


def test_check_filters_targets_and_reads_tracks(tmp_path):
    p = tmp_path / "z.json"
    p.write_text(json.dumps({"zones": [
        {"name": "A", "polygon": [[0, 0], [2, 0], [2, 2], [0, 2]], "targets": ["person"]},
        {"name": "B", "polygon": [[5, 5], [6, 5], [6, 6]], "targets": []},
        {"name": "bad", "polygon": [[0, 0], [1, 1]]}]}), encoding="utf-8")
    zs = zones.load(str(p))
    assert [z["name"] for z in zs] == ["A", "B"] and zs[0]["color"] == zones.DEFAULT_COLOR
    msg = {"labels": [{"source": "cam360", "name": "chair", "xyz": [1, 1, 0]},
                      {"source": "cam360", "name": "person", "xyz": [9, 9, 0]}],
           "tracks": [{"source": "cam360", "track_id": 3, "name": "person", "xyz": [1.5, 0.5, 0.8]}]}
    out = zones.check(zs, msg)
    assert out["kind"] == "zones" and out["schema"] == "twin/1"
    a, b = out["zones"]
    assert a["alert"] and [h["name"] for h in a["hits"]] == ["person"] and a["hits"][0]["xyz"] == [1.5, 0.5, 0.8]
    assert not b["alert"] and b["hits"] == []
    assert not zones.check(zs, {})["zones"][0]["alert"]
    msg["labels"].append({"source": "x", "name": "cup", "xyz": [5.8, 5.2, 0]})       # B 는 아무 이름이나
    assert zones.check(zs, msg)["zones"][1]["alert"]


class FakeRR:
    def __init__(self):
        self.logged = {}

    def LineStrips3D(self, strips, **kw):
        return dict(kw, strips=strips)

    def log(self, path, x):
        self.logged[path] = x


def test_viewer_draws_alert_blinking():
    msg = {"zones": [{"name": "A", "polygon": [[0, 0], [2, 0], [2, 2], [0, 2]], "color": [0, 200, 0], "alert": True,
                      "hits": [{"name": "person"}, {"name": "person"}]},
                     {"name": "B", "polygon": [[3, 0], [4, 0], [4, 1]], "color": [0, 200, 0], "alert": False,
                      "hits": []}]}
    rr1, rr2 = FakeRR(), FakeRR()
    viewer_zones.log(rr1, msg, t=0.1)
    viewer_zones.log(rr2, msg, t=0.6)
    a1, a2 = rr1.logged["map/zones/A/outline"], rr2.logged["map/zones/A/outline"]
    assert a1["labels"] == ["경보: A (person)"] and a1["colors"] != a2["colors"]           # 깜빡임
    assert a1["colors"][0] == viewer_zones.ALERT
    b = rr1.logged["map/zones/B/outline"]
    assert b["labels"] == ["B"] and b["colors"] == rr2.logged["map/zones/B/outline"]["colors"]
    assert len(b["strips"][0]) == 4 and all(p[2] == viewer_zones.Z for p in b["strips"][0])
    assert len(rr1.logged["map/zones/A/fill"]["strips"]) == 10                              # 2 m / 0.2 m
