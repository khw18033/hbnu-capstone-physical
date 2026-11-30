# -*- coding: utf-8 -*-
"""ext_device_runner — nav/1 기록 · 팩 어댑터 적재 · 한 장 처리 (Redis 없이 가짜로)."""
import argparse
import json

import numpy as np
import pytest

from ds_resources import ext_device_runner as er

cv2 = pytest.importorskip("cv2")


def test_nav_record_fills_contract_and_forces_advisory():
    m = {"id": "p", "capability": "nav_suggest"}
    rec = er.nav_record({"image_path": [[1, 2]], "confidence": 3, "advisory": False, "_mask": object(),
                         "schema": "x", "note": "n"}, m, 7, now=1000.0)
    assert rec["schema"] == "nav/1" and rec["pack"] == "p" and rec["capability"] == "nav_suggest"
    assert rec["advisory"] is True and rec["frame_n"] == 7 and rec["confidence"] == 1.0
    assert rec["waypoints"] is None and rec["image_path"] == [[1, 2]] and "_mask" not in rec
    assert rec["ts"].endswith("+09:00")


def make_pack(tmp_path):
    (tmp_path / "manifest.yaml").write_text(
        "id: fake\ncapability: nav_suggest\nentry: 'adapter:Adapter'\noutputs: {stream: nav_stream}\n"
        "config: {k: 1}\n", encoding="utf-8")
    (tmp_path / "adapter.py").write_text(
        "class Adapter:\n"
        "    def __init__(self, cfg, pack_dir):\n        self.cfg, self.dir = cfg, pack_dir\n"
        "    def step(self, img, ctx):\n"
        "        h, w = img.shape[:2]\n"
        "        return {'image_path': [[w / 2, h - 1]], 'confidence': 0.4, '_big': 1}\n", encoding="utf-8")
    return tmp_path


class FakeRedis:
    def __init__(self):
        self.added, self.kv = [], {}

    def xadd(self, key, fields, maxlen=None, approximate=None):
        self.added.append((key, fields, maxlen))

    def set(self, k, v, ex=None):
        self.kv[k] = v

    def xread(self, *a, **k):
        return None


def test_runner_processes_one_frame(tmp_path):
    pack = make_pack(tmp_path)
    m = er.load_manifest(pack)
    ad = er.load_adapter(pack, m, {"k": 2})
    assert ad.cfg == {"k": 2} and ad.dir == str(pack)
    ds = er.load_device_stage()
    a = argparse.Namespace(source="srcx", fps=2, max_age=5, maxlen=300, unit_id=None, max_frames=0, seconds=0)
    r = FakeRedis()
    run = er.ExtRunner(r, ds, ad, m, a, None)
    ok, jpg = cv2.imencode(".jpg", np.zeros((48, 64, 3), np.uint8))
    rec = run.process({"jpeg": jpg.tobytes(), "seq": 5, "via": "redis", "entry_id": "1-0"})
    key, fields, maxlen = r.added[0]
    assert key == "nav_stream:srcx" and maxlen == 300
    d = json.loads(fields["data"])
    assert d == json.loads(json.dumps(rec))
    assert d["image_path"] == [[32.0, 47]] and "_big" not in d and d["advisory"] is True
    assert d["runtime"]["width"] == 64 and d["runtime"]["unit_id"] == "nav_suggest.ext.fake@srcx"
    run.heartbeat(force=True)
    tel = json.loads(r.kv["cpu_telemetry:nav_suggest.ext.fake@srcx"])
    assert tel["schema"] == "dstel/1" and tel["frames"] == 1 and tel["function"] == "nav_suggest"


def test_bad_jpeg_does_not_write(tmp_path):
    pack = make_pack(tmp_path)
    m = er.load_manifest(pack)
    a = argparse.Namespace(source="s", fps=2, max_age=5, maxlen=300, unit_id="u", max_frames=0, seconds=0)
    r = FakeRedis()
    run = er.ExtRunner(r, er.load_device_stage(), er.load_adapter(pack, m, {}), m, a, None)
    assert run.process({"jpeg": b"not a jpeg"}) is None and r.added == [] and run.error
