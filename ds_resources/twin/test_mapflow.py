"""저장 → 완성도 → 확정 제안 (map_proposal) → 확정 명령 (twin_map_cmd, db15) → map_confirmed"""
import json
import os
import uuid

import numpy as np
import pytest

from ds_resources.twin import completeness as cm
from ds_resources.twin import mapconfirm as mc
from ds_resources.twin import mapstore, persist
from ds_resources.twin.mapflow import MapFlow
from ds_resources.twin.test_persist import _tmap

REDIS_TEST = "redis://127.0.0.1:6380/15"


def _save(root, zone, t, flow):
    wd = mapstore.work_dir(root, zone, "t-1")
    return persist.save_now(wd, tmap=t, source="cam", prov=None, T_map_rig=np.eye(4), floor={"inlier_ratio": 0.4},
                            log=lambda *a: None, origins=[(0.0, 0.0)],
                            on_saved=lambda man, g, L: flow.on_saved("t-1", grid=g, layers=L, coverage=None,
                                                                     voxels=t.count()))


def test_save_measures_and_proposes(tmp_path):
    sent = []
    flow = MapFlow(str(tmp_path), "t", sent.append, log=lambda *a: None,
                   proposer=cm.Proposer(min_score=0.0, stable_n=1, min_interval_s=0))
    t = _tmap()
    assert _save(tmp_path, "t", t, flow) is not None
    assert flow.stats["measured"] == 1 and not sent                     # 첫 저장: 변화율 모름
    assert flow.last["free_ray_m2"] >= 0 and "score" in flow.last
    _save(tmp_path, "t", t, flow)
    assert [m["kind"] for m in sent] == ["map_proposal"]
    m = sent[0]
    assert m["map_id"] == "t-1" and m["schema"] == "twin/1" and "occ_sig" not in m["metrics"]
    assert len(json.dumps(m, ensure_ascii=False)) < 4000                 # twin_stream 에 가볍게
    md = mapstore.map_dir(str(tmp_path), "t", "t-1")
    assert json.load(open(os.path.join(md, "proposal.json")))["state"] == "open"
    # CLI 로 확정한 뒤엔 확정 판과 같은 지도라 다시 제안하지 않는다
    mc.confirm(md, "kim")
    flow.proposer.reset()
    _save(tmp_path, "t", t, flow)
    _save(tmp_path, "t", t, flow)
    assert len(sent) == 1


def test_confirm_command_db15(tmp_path):
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(REDIS_TEST)
    try:
        r.ping()
    except Exception:
        pytest.skip("db15 Redis 없음")
    zone = "test_%s" % uuid.uuid4().hex[:6]
    key = mc.cmd_key(zone)
    try:
        r.xadd(key, {"data": json.dumps({"cmd": "confirm", "map_id": "t-1", "by": "old"})})   # 켜기 전 명령은 무시
        sent = []
        flow = MapFlow(str(tmp_path), zone, sent.append, redis=r, log=lambda *a: None,
                       proposer=cm.Proposer(min_score=0.0, stable_n=1, min_interval_s=0))
        t = _tmap()
        _save(tmp_path, zone, t, flow)
        _save(tmp_path, zone, t, flow)
        assert sent[-1]["kind"] == "map_proposal"
        w = sent[-1]["work_saved_at_ms"]
        r.xadd(key, {"data": json.dumps({"cmd": "confirm", "map_id": "t-1", "by": "웹", "expect_work_saved_at_ms": w})})
        res = flow.poll()
        assert len(res) == 1 and res[0]["ok"] and res[0]["version"] == "v0001"
        assert sent[-1]["kind"] == "map_confirmed" and sent[-1]["version"] == "v0001" and sent[-1]["by"] == "웹"
        assert flow.stats["confirmed"] == 1 and flow.proposer.n_stable == 0
        r.xadd(key, {"data": json.dumps({"cmd": "confirm", "map_id": "t-1", "by": "웹", "expect_work_saved_at_ms": 1})})
        assert not flow.poll()[0]["ok"] and sent[-1]["ok"] is False and flow.stats["cmd_errors"] == 1
        assert not flow.poll()                                            # 같은 명령을 두 번 하지 않는다
    finally:
        r.delete(key)
