"""Wi-Fi 신호로 링크 상태 (ds_resources/link.py) — 가짜 기록으로만"""
import json

from ds_resources import link as L


def test_state_weak_by_median_and_by_falling():
    ok = [(t, -50.0) for t in range(0, 60, 10)]
    st = L.state(ok, now=60)
    assert st["weak"] is False and st["level"] == "강" and st["age_s"] == 10
    bad = [(t, -80.0) for t in range(0, 60, 10)]
    assert L.state(bad, now=55)["weak"] is True
    fall = [(0, -55.0), (20, -60.0), (40, -64.0), (60, -70.0)]          # 15 dB/분 떨어짐, 지금 -70
    s2 = L.state(fall, now=60)
    assert s2["falling"] and s2["weak"] and s2["trend_db_min"] < -6
    assert L.state([], now=0) is None


def test_why_down_texts():
    assert "약해 끊긴" in L.why_down({"weak": True, "dbm": -82, "age_s": 30})
    assert "꺼짐" in L.why_down({"weak": False, "dbm": -48, "age_s": 30})
    assert L.why_down(None) == ""


class FakeR:
    def __init__(self, rows):
        self.rows, self.kv = rows, {}

    def xrevrange(self, key, count=None):
        return list(reversed(self.rows))[:count]

    def set(self, k, v, ex=None):
        self.kv[k] = v

    def get(self, k):
        return self.kv.get(k)


def test_history_and_controller_grace():
    rows = [(("%d-0" % (t * 1000)).encode(), {b"data": json.dumps({"signal_dbm": d}).encode()})
            for t, d in [(100, -80), (110, -81), (120, None), (130, -79)]]
    r = FakeR(rows)
    h = L.history(r, "robot1")
    assert [d for _, d in h] == [-80.0, -81.0, -79.0]
    L.write(r, "robot1", L.state(h, now=131))
    from ds_resources import controller as C
    assert C.input_down_s(r, "robot1") == C.INPUT_DOWN_WEAK_S
    assert C.input_down_s(r, "pi13") == C.INPUT_DOWN_S
