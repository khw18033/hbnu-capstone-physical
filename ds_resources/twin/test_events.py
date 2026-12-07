"""사건 카드 (events.py) — 합성 시야 하나로 자르기 · 계약 필드 · 사람 · 속도 제한 · Redis(db15)"""
import json
import os
import uuid
from types import SimpleNamespace

import numpy as np
import pytest

from ds_resources.twin import events as evm
from ds_resources.twin.events import EventCards

REDIS_TEST = "redis://127.0.0.1:6380/15"
W = H = 200
# rig = 광학 (x 오른쪽 · y 아래 · z 앞), 지도 = z 위 · 카메라 높이 1 m · 앞이 지도 +y
T_MAP_RIG = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 1.0], [0, 0, 0, 1]], float)


def _prov(box_col=(0, 0, 255), person=False, all_near=False):
    K = np.array([[100.0, 0, 100], [0, 100.0, 100], [0, 0, 1]])
    img = np.full((H, W, 3), 120, np.uint8)
    # 물체 (0, 3) · 높이 0.6 → 화소 x 83~117, y 113~133
    img[113:134, 85:116] = box_col
    v = {"img": img, "K": K, "R": np.eye(3), "person_mask": np.zeros((H, W), bool)}   # 가리개가 있어야 사진을 만든다
    if person:
        m = np.zeros((H, W), bool)
        m[100:140, 80:120] = True
        v["person_mask"] = m
    B = np.full((H, W), 4.0, np.float32)
    d = B.copy()
    d[113:134, 85:116] = 3.0
    if all_near:                                             # 어디든 앞에 무엇이 있다 (속도 제한 시험용)
        d[:] = 3.0
    L = SimpleNamespace(B=B, C=np.full((H, W, 3), 120, np.uint8), last_d=d)
    return SimpleNamespace(_views=[v], _layers=[L])


def _ev(t=100.0, typ="나타남", oid=1, xy=(0.0, 3.0), cls=None, **kw):
    e = {"t": t, "type": typ, "id": oid, "xy": list(xy), "cls": cls, "evidence": ["깊이 변화"], "area": 0.09,
         "zmax": 0.6, "moved": 0.0}
    e.update(kw)
    return e


def _lines(d):
    return [json.loads(x) for x in open(os.path.join(d, "events.jsonl"), encoding="utf-8")]


def test_card_crop_has_box_and_contract(tmp_path):
    ec = EventCards(tmp_path / "m", "gym", "gym-abc", "cam360", log=lambda *_: None)
    recs = ec.handle([_ev()], _prov(), T_MAP_RIG, 100000)
    assert len(recs) == 1
    r = _lines(tmp_path / "m")[0]
    for k in ("kind", "eid", "ts_ms", "t", "type", "id", "xy", "cls", "evidence", "numbers", "source", "zone",
              "map_id", "images", "vlm"):
        assert k in r
    assert r["kind"] == "event" and r["eid"] == "gym-abc-e1" and r["vlm"] == "pending" and r["source"] == "cam360"
    assert r["numbers"]["area_m2"] == 0.09 and r["numbers"]["zmax_m"] == 0.6
    assert r["numbers"]["depth_change_m"] == pytest.approx(1.0, abs=0.05)
    import cv2
    after = cv2.imread(str(tmp_path / "m" / r["images"]["after"]))
    before = cv2.imread(str(tmp_path / "m" / r["images"]["before"]))
    pair = cv2.imread(str(tmp_path / "m" / r["images"]["pair"]))
    red = (after[..., 2] > 200) & (after[..., 0] < 60) & (after[..., 1] < 60)
    assert red.mean() > 0.05                                  # 지금: 빨간 물체가 자른 사진 안에
    red_b = (before[..., 2] > 200) & (before[..., 0] < 60) & (before[..., 1] < 60)
    assert red_b.mean() < 0.01                                # 전: 배경 층 회색
    assert pair.shape[1] > before.shape[1] + after.shape[1] - 10 and pair.shape[0] > before.shape[0]


def test_moved_two_spots_and_numbers(tmp_path):
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    recs = ec.handle([_ev(typ="옮겨짐", xy=(0.0, 3.0), frm=[0.8, 3.0])], _prov(), T_MAP_RIG, 100000)
    r = recs[0]
    assert r["frm"] == [0.8, 3.0] and r["numbers"]["moved_m"] == 0.8 and r["images"]["pair"]
    assert r["numbers"]["view"] == 0


def test_person_skip_no_images(tmp_path):
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    r1 = ec.handle([_ev(cls="person")], _prov(), T_MAP_RIG, 100000)[0]
    assert r1["vlm"] == "skip" and r1["images"] is None
    r2 = ec.handle([_ev(t=500, oid=2, xy=(0.0, 3.0))], _prov(person=True), T_MAP_RIG, 500000)[0]   # 가리개로 사람
    assert r2["vlm"] == "skip" and r2["images"] is None and r2["cls"] == "person"
    assert not os.path.exists(tmp_path / "m" / "events") or not os.listdir(tmp_path / "m" / "events")


def test_rate_limit_and_dedupe(tmp_path):
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    p = _prov(all_near=True)
    assert len(ec.handle([_ev(typ="이동 물체로")], p, T_MAP_RIG, 100000)) == 1
    assert not ec.handle([_ev(t=110, typ="이동 물체로")], p, T_MAP_RIG, 110000)          # 같은 물체 · 사건
    assert ec.stats["dedupe"] == 1
    # 나타남: 1 분에 MAX_APPEAR_PER_MIN 까지
    evs = [_ev(t=200, oid=10 + i, xy=(-2.0 + 0.9 * i, 3.0)) for i in range(5)]
    out = ec.handle(evs, p, T_MAP_RIG, 200000)
    assert len(out) == evm.MAX_APPEAR_PER_MIN and ec.stats["rate"] == 5 - evm.MAX_APPEAR_PER_MIN
    # 전체: 1 분에 MAX_PER_MIN
    evs = [_ev(t=400, typ="옮겨짐", oid=30 + i, xy=(-3.0 + 0.8 * i, 3.0), frm=[-3.0 + 0.8 * i, 4.0])
           for i in range(10)]
    out = ec.handle(evs, p, T_MAP_RIG, 400000)
    assert len(out) == evm.MAX_PER_MIN
    # 사람 줄(사진 없음)은 사진 카드 몫을 쓰지 않는다
    assert ec.handle([_ev(t=420, oid=60, cls="person", xy=(5.0, 5.0))], p, T_MAP_RIG, 420000)[0]["vlm"] == "skip"
    # 작은 덩어리 · 다른 종류는 버림
    assert not ec.handle([_ev(t=900, oid=99, area=0.01)], p, T_MAP_RIG, 900000)
    assert not ec.handle([_ev(t=900, oid=98, typ="움직임")], p, T_MAP_RIG, 900000)


def test_no_visible_change_dropped(tmp_path):
    """나타남인데 지금 사진 그 자리에 앞에 선 것이 없으면 (깊이 차 없음) 카드를 만들지 않고 몫도 쓰지 않는다"""
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    p = _prov()
    assert not ec.handle([_ev(xy=(1.5, 3.0))], p, T_MAP_RIG, 100000)
    assert ec.stats["no_change"] == 1 and not ec.recent and ec.n == 0
    assert ec.handle([_ev(t=101, oid=2)], p, T_MAP_RIG, 101000)[0]["eid"] == "g-e1"


def test_appear_hold_and_numbering(tmp_path):
    so = SimpleNamespace(objs={1: {"alive": True, "xy": np.array([0.0, 3.0]), "cls": None, "evidence": ["깊이 변화"]},
                               2: {"alive": False, "xy": np.array([1.0, 3.0]), "cls": None, "evidence": []}})
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    p = _prov()
    assert not ec.handle([_ev(t=100), _ev(t=100, oid=2, xy=(1.0, 3.0))], p, T_MAP_RIG, 100000, scene=so)
    out = ec.handle([], p, T_MAP_RIG, (100 + evm.APPEAR_HOLD_S + 1) * 1000, scene=so)
    assert [r["id"] for r in out] == [1] and ec.stats["gone"] == 1
    ec2 = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)   # 다시 열면 번호를 잇는다
    assert ec2.handle([_ev(t=300, oid=5, typ="이동 물체로")], p, T_MAP_RIG, 300000)[0]["eid"] == "g-e2"


def test_before_from_snapshot(tmp_path):
    """옮겨짐: 새 자리는 이미 배경으로 올라갔다 — 전 사진은 그 전 배경 층 사본에서"""
    ec = EventCards(tmp_path / "m", "gym", "g", "cam360", log=lambda *_: None)
    p = _prov()
    ec.handle([], p, T_MAP_RIG, 0)                              # 사본: 회색 · 깊이 4
    p._layers[0].C = p._views[0]["img"].copy()                  # 물체가 배경 층으로 올라감
    p._layers[0].B = p._layers[0].last_d.copy()
    r = ec.handle([_ev(t=400, typ="옮겨짐", frm=[0.8, 3.0])], p, T_MAP_RIG, 400000)[0]
    import cv2
    before = cv2.imread(str(tmp_path / "m" / r["images"]["before"]))
    red = (before[..., 2] > 200) & (before[..., 0] < 60) & (before[..., 1] < 60)
    assert red.mean() < 0.01 and r["numbers"]["before_age_s"] == pytest.approx(400, abs=1)
    assert r["numbers"]["depth_change_m"] == pytest.approx(1.0, abs=0.05)


def test_redis_db15(tmp_path):
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(REDIS_TEST)
    try:
        r.ping()
    except Exception:
        pytest.skip("db15 Redis 없음")
    zone = "test_%s" % uuid.uuid4().hex[:6]
    try:
        ec = EventCards(tmp_path / "m", zone, "g", "cam360", redis=r, log=lambda *_: None)
        ec.handle([_ev(), _ev(t=500, oid=3, cls="person")], _prov(), T_MAP_RIG, 500000)
        msgs = r.xrange(evm.stream_key(zone))
        assert len(msgs) == 1                                  # pending 만
        f = msgs[0][1]
        d = json.loads(f[b"data"])
        assert d["eid"] == "g-e1" and d["vlm"] == "pending"
        assert f[b"dir"].decode() == os.path.abspath(tmp_path / "m")
    finally:
        r.delete(evm.stream_key(zone))


def test_no_person_mask_no_photo(tmp_path):
    """사람 가리개가 없으면 (seg 모델 없음) 사진을 만들지 않고 근거만 남긴다"""
    from ds_resources.twin.events import EventCards
    p = _prov()
    del p._views[0]["person_mask"]
    ec = EventCards(str(tmp_path), "z", "m", "cam360", log=lambda *a: None)
    out = ec.handle([{"t": 100.0, "type": "이동 물체로", "id": 1, "xy": [0.0, 3.0], "cls": None, "evidence": [],
                      "area": 0.1, "zmax": 0.6}], p, T_MAP_RIG, 100000)
    assert all(not r.get("images") for r in out)
    assert not (tmp_path / "events").exists() or not list((tmp_path / "events").glob("*.jpg"))
