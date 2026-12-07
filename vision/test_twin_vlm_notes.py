"""twin_vlm_notes — 질문 만들기, 저장된 events.jsonl 다시 처리, 부하 단계 미룸, Redis(db15) 경로 (가짜 VLM, GPU 없이)"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import twin_vlm_notes as N  # noqa: E402

TEST_REDIS = "redis://127.0.0.1:6380/15"     # 시험은 db15 만 — db0 은 쓰지 않는다


class FakeVLM:
    def __init__(self, answer="의자가 오른쪽으로 옮겨졌습니다."):
        self.answer, self.calls = answer, []

    def describe(self, bgr, q):
        self.calls.append((bgr.shape, q))
        return self.answer


class FakeRedis:
    """부하 단계만 읽는 가짜"""
    def __init__(self, level=0):
        self.level, self.added = level, []

    def get(self, k):
        return json.dumps({"level": self.level}) if k == "ds_pressure" else None

    def xadd(self, key, fields, **kw):
        self.added.append((key, json.loads(fields["data"])))


def make_map(tmp_path, n=3, person=False):
    import cv2
    d = tmp_path / "maps" / "twin" / "m1"
    (d / "events").mkdir(parents=True)
    lines = []
    for i in range(1, n + 1):
        eid = "m1-e%d" % i
        cv2.imwrite(str(d / "events" / ("%s_pair.jpg" % eid)), np.full((40, 80, 3), 30 * i, np.uint8))
        lines.append({"kind": "event", "eid": eid, "ts_ms": i, "t": float(i), "type": "옮겨짐", "id": i, "xy": [i, 0.5],
                      "numbers": {"moved_m": 1.25, "area_m2": 0.3}, "zone": "twin", "map_id": "m1",
                      "images": {"pair": "events/%s_pair.jpg" % eid}, "vlm": "pending"})
    if person:
        lines.append({"kind": "event", "eid": "m1-p", "type": "나타남", "cls": "person", "xy": [0, 0], "vlm": "skip"})
    lines.append({"kind": "note", "eid": "m1-e1", "text": "이미 설명됨"})
    (d / "events.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
    return d


def test_prompt_has_type_numbers_and_no_judgement():
    p = N.build_prompt({"type": "옮겨짐", "cls": "chair", "numbers": {"moved_m": 1.25, "zmax_m": 0.8, "other": 3}})
    assert "왼쪽(BEFORE)은 전" in p and "오른쪽(NOW)은 지금" in p
    assert "옮겨짐" in p and "이동 약 1.2 m" in p and "높이 약 0.8 m" in p
    assert "알 수 없음" in p and "달라진 것 없음" in p and "한두 문장" in p
    assert p.index("왼쪽 상자 안") < p.index("참고: 감지 규칙")           # 보이는 것 먼저, 규칙 판단은 참고로 뒤에
    assert "이상" not in p and "위험" not in p and "chair" not in p     # 판정 · 물체 이름은 묻지 않는다
    q = N.build_prompt({"type": "새 종류"})
    assert "「새 종류」" in q


def test_clean_empty_and_long():
    assert N.clean("  ") == N.UNKNOWN
    assert N.clean("가" * 500).endswith("…") and len(N.clean("가" * 500)) == 301
    # 설명 뒤에 붙은 탈출구 문구(모순 꼬리)는 뗀다 — 홀로 온 것은 둔다 (2026-12-04 실측 답)
    assert N.clean("왼쪽에는 로봇, 오른쪽에는 사람이 걷고 있습니다. 달라진 점은 없음.") == "왼쪽에는 로봇, 오른쪽에는 사람이 걷고 있습니다."
    assert N.clean("조명 상태가 변경된 것입니다. - **달라진 것 없음**") == "조명 상태가 변경된 것입니다."
    assert N.clean("달라진 것 없음") == "달라진 것 없음" and N.clean("알 수 없음.") == "알 수 없음."


def test_offline_events_file_notes_pending_only(tmp_path):
    d = make_map(tmp_path, person=True)
    evs = N.pending_in_file(d / "events.jsonl")
    assert [e["eid"] for e in evs] == ["m1-e2", "m1-e3"]          # e1 은 설명 있음 · 사람 사건은 skip
    vlm = FakeVLM()
    w = N.Worker(vlm, None, per_min=1e6, sleep=lambda s: None)
    for e in evs:
        w.add(e, d)
    w.drain()
    assert [n["eid"] for n in w.done] == ["m1-e3", "m1-e2"]       # 최근 것부터
    notes = [json.loads(x) for x in (d / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    new = [x for x in notes if x["kind"] == "note" and x["eid"] != "m1-e1"]
    assert len(new) == 2 and all(x["model"] == "qwen3_vl_2b" and x["text"] == vlm.answer and "ms" in x and x["prompt"] for x in new)
    assert N.pending_in_file(d / "events.jsonl") == []           # 두 번 돌려도 다시 하지 않는다
    assert vlm.calls[0][0] == (40, 80, 3)


def test_main_events_mode_with_fake_vlm(tmp_path, monkeypatch):
    d = make_map(tmp_path)
    monkeypatch.setattr(N, "load_vlm", lambda a: type("V", (FakeVLM,), {"close": lambda self: None})())
    assert N.main(["--events", str(d / "events.jsonl"), "--redis", TEST_REDIS, "--per-min", "100000"]) == 0
    assert N.pending_in_file(d / "events.jsonl") == []


def test_missing_image_is_skipped(tmp_path):
    d = make_map(tmp_path, n=2)
    (d / "events" / "m1-e2_pair.jpg").unlink()
    w = N.Worker(FakeVLM(), None, per_min=1e6)
    w.add({"eid": "m1-e2", "type": "옮겨짐", "images": {"pair": "events/m1-e2_pair.jpg"}, "vlm": "pending"}, d)
    assert w.step() is None and not w.done


def test_pressure_defers_without_dropping(tmp_path):
    d = make_map(tmp_path, n=2)
    r = FakeRedis(level=2)
    w = N.Worker(FakeVLM(), r, per_min=1e6, defer_s=7)
    assert abs(w.gap - 60.0 / N.STREAM_MAX_PER_MIN) < 1e-9           # twin_stream 에 내면 1분 6 건까지로 묶인다
    for e in N.pending_in_file(d / "events.jsonl"):
        w.add(e, d)
    assert w.step() == ("wait", 7.0) and len(w.q) == 1 and not w.done   # 미룬다 — 줄에 그대로
    r.level = 1
    note = w.step()
    assert note["eid"] == "m1-e2" and not w.deferred
    key, msg = r.added[0]
    assert key == "twin_stream:twin" and msg["kind"] == "event_note" and msg["schema"] == "twin/1"
    assert msg["eid"] == "m1-e2" and msg["xy"] == [2, 0.5] and msg["map_id"] == "m1" and msg["text"]


def test_rate_limit_and_queue_cap(tmp_path):
    d = make_map(tmp_path, n=3)
    t = [100.0]
    w = N.Worker(FakeVLM(), None, per_min=6, max_queue=2, clock=lambda: t[0])
    for e in N.pending_in_file(d / "events.jsonl") + [{"eid": "m1-e4", "type": "나타남", "vlm": "pending"}]:
        w.add(e, d)
    assert [e["eid"] for e, _ in w.q] == ["m1-e3", "m1-e4"]        # 오래된 e2 는 줄에서 빠짐 (파일엔 pending 그대로)
    w.q.pop()                                                       # 사진 없는 e4 는 치우고
    assert w.step()["eid"] == "m1-e3"
    w.add({"eid": "m1-e2", "type": "옮겨짐", "images": {"pair": "events/m1-e2_pair.jpg"}, "vlm": "pending"}, d)
    got = w.step()
    assert got[0] == "wait" and abs(got[1] - 10.0) < 1e-6          # 1분에 6 건 → 10 초 간격
    t[0] += 10.0
    assert w.step()["eid"] == "m1-e2"
    w.add({"eid": "x", "vlm": "skip"}, d)                           # skip 은 받지 않는다
    assert not w.q


def test_redis_db15_stream_path(tmp_path, monkeypatch):
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(TEST_REDIS)
    try:
        r.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("Redis(6380) 없음")
    zone = "vlmtest"
    for k in ("twin_events:" + zone, "twin_stream:" + zone, "ds_pressure"):
        r.delete(k)
    d = make_map(tmp_path, n=3)
    for e in N.pending_in_file(d / "events.jsonl"):
        r.xadd("twin_events:" + zone, {"data": json.dumps(e, ensure_ascii=False), "dir": str(d)})
    last = N.start_id(r, "twin_events:" + zone, from_start=False)
    got, _ = N.read_events(r, "twin_events:" + zone, last, block_ms=None)
    assert got == []                                                # 기본: 새 사건만
    monkeypatch.setattr(N, "load_vlm", lambda a: type("V", (FakeVLM,), {"close": lambda self: None})())
    monkeypatch.setattr(N, "STREAM_MAX_PER_MIN", 1e6)               # 시험은 기다리지 않게
    assert N.main(["--zone", zone, "--redis", TEST_REDIS, "--from-start", "--once", "--per-min", "100000"]) == 0
    out = [json.loads(f[b"data"]) for _, f in r.xrange("twin_stream:" + zone)]
    assert [m["eid"] for m in out] == ["m1-e3", "m1-e2"] and all(m["kind"] == "event_note" for m in out)
    assert N.pending_in_file(d / "events.jsonl") == []
    for k in ("twin_events:" + zone, "twin_stream:" + zone):
        r.delete(k)
