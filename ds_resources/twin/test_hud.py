import json
import types

from ds_resources.twin import hud


class FakeRedis:
    def __init__(self, streams):
        self.streams = streams                       # 키 → [(id, 필드)]

    def scan_iter(self, match=None, count=None):
        pre = match.rstrip("*")
        return [k.encode() for k in self.streams if k.startswith(pre)]

    def xrange(self, key, min="-", max="+", count=None):
        lo = int(min.split("-")[0]) if min != "-" else 0
        got = [(i.encode(), f) for i, f in self.streams[key] if int(i.split("-")[0]) >= lo]
        return got[:count] if count else got


def _entries(now_ms, n, step_ms, result=None):
    return [("%d-0" % (now_ms - (n - 1 - i) * step_ms), {b"result": json.dumps(result or {}).encode()})
            for i in range(n)]


def test_source_rate_counts_last_10s_and_uses_lag_field():
    now = 2_000_000_000_000
    r = FakeRedis({"vision_stream:cam360:object": _entries(now, 50, 100, {"lag_ms": 123.4}),    # 5 s 동안 50 개
                   "vision_stream:cam360:track": _entries(now - 20000, 5, 100),                # 10 초 밖
                   "vision_stream:drone:object": _entries(now - 400, 3, 3000)})
    a = hud.source_rate(r, "cam360", now)
    assert a == {"fps": 5.0, "lag_ms": 123.4}
    b = hud.source_rate(r, "drone", now)                # lag_ms 칸 없음 → 지금 − 최근 항목 시각
    assert b["fps"] == 0.3 and b["lag_ms"] == 400.0
    assert hud.source_rate(r, "robot1", now) == {"fps": None, "lag_ms": None}
    assert hud.source_rate(None, "cam360", now) == {"fps": None, "lag_ms": None}


def test_collect_message_and_gpu_cache(monkeypatch):
    hud._gpu.update(at=0.0, val=None)
    calls = []

    def probe():
        calls.append(1)
        return (2048, 8192)
    tmap = types.SimpleNamespace(count=lambda: 1234)
    ex = [types.SimpleNamespace(name="realsense", method="lightglue", T=None)]
    loc = types.SimpleNamespace(stats={"ep-001": {"tries": 4, "ok": 1, "last_why": "x"}})
    m = hud.collect(FakeRedis({}), ["cam360"], tmap, 17, ex, loc, gpu_probe=probe)
    assert m["kind"] == "hud" and m["schema"] == "twin/1" and isinstance(m["ts_ms"], int)
    assert m["sources"] == {"cam360": {"fps": None, "lag_ms": None}}
    assert (m["gpu_mb"], m["gpu_total_mb"], m["voxels"], m["frames"]) == (2048, 8192, 1234, 17)
    assert m["extras"] == {"realsense": {"method": "lightglue", "placed": False}}
    assert m["localize"] == {"ep-001": {"tries": 4, "ok": 1}}
    hud.collect(None, [], tmap, 18, [], None, gpu_probe=probe)
    assert len(calls) == 1                              # 2 초 안은 다시 묻지 않는다
    json.dumps(m)


def test_gpu_absent_is_none():
    hud._gpu.update(at=0.0, val=None)
    m = hud.collect(None, ["a"], None, 0, None, None, gpu_probe=lambda: None)
    assert m["gpu_mb"] is None and m["gpu_total_mb"] is None and m["voxels"] == 0
    hud._gpu.update(at=0.0, val=None)
