"""이동 승인 흐름 (ds_resources/nav.py) — 만료 · 한 번만 승인 · limits 자르기 · armed=false 에 명령 없음 ·
정지 언제나 · 하트비트 끊김 abort · 토큰 없으면 승인 거절 · Host 검사. 실제 로봇은 없다 — 가짜 어댑터만."""
import http.client
import json
import threading

import pytest

from ds_resources import nav as navmod
from ds_resources import robots as robots_pkg
from ds_resources.nav import NavController, NavError, load_robots, waypoints_to_command


class FakeRedis:
    def __init__(self):
        self.streams = {}

    def xadd(self, key, fields, maxlen=None, approximate=True):
        rows = self.streams.setdefault(key, [])
        rid = "%d-0" % (len(rows) + 1)
        rows.append((rid, {k.encode(): (v.encode() if isinstance(v, str) else v) for k, v in fields.items()}))
        return rid

    def xrevrange(self, key, count=None):
        return list(reversed(self.streams.get(key, [])))[:count]


class FakeAdapter:
    def __init__(self, args=None):
        self.args = args or {}
        self.sent, self.aborts = [], 0
        self.st = {"connected": True, "moving": False, "last_heartbeat_s": 0.1}

    def move_relative(self, dx_m, dy_m, dyaw_deg, speed_mps):
        self.sent.append((dx_m, dy_m, dyaw_deg, speed_mps))
        self.st["moving"] = True
        return "cmd-%d" % len(self.sent)

    def abort(self):
        self.aborts += 1
        self.st["moving"] = False

    def status(self):
        return dict(self.st)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


ROBOTS = {
    "go1": {"source": "robot1", "capabilities": ["camera", "locomotion"], "adapter": "fake",
            "limits": {"max_step_m": 0.5, "max_turn_deg": 30, "max_speed_mps": 0.2, "max_duration_s": 5},
            "armed": True},
    "safe": {"source": "ep-001", "capabilities": ["camera", "locomotion"], "adapter": "fake", "armed": False},
    "cam": {"source": "pi11", "capabilities": ["camera"]},
}
NAV = {"schema": "nav/1", "ts": "x", "frame_n": 7, "pack": "demo", "capability": "nav_suggest", "advisory": True,
       "waypoints": [[0.2, 0.0], [0.6, 0.1], [1.2, 0.3], [2.0, 0.5]],
       "image_path": [[320, 470], [322, 400], [330, 330], [340, 280]], "confidence": 0.6}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DS_NAV_TOKEN", "s3cret")
    made = []

    def factory(name, args):
        a = FakeAdapter(args)
        made.append(a)
        return a
    clock = Clock()
    r = FakeRedis()
    r.xadd("nav_stream:robot1", {"data": json.dumps(NAV)})
    r.xadd("nav_stream:ep-001", {"data": json.dumps(NAV)})
    ctl = NavController(r, robots=ROBOTS, audit_path=tmp_path / "audit.jsonl", clock=clock,
                        adapter_factory=factory, threaded=False)
    return ctl, clock, made, r, tmp_path / "audit.jsonl"


def test_limits_clip():
    c = waypoints_to_command([[3.0, 3.0]], {"max_step_m": 0.5, "max_turn_deg": 30, "max_speed_mps": 0.2,
                                             "max_duration_s": 5})
    assert c["dyaw_deg"] == 30.0 and "turn" in c["clipped"]
    assert abs((c["dx_m"] ** 2 + c["dy_m"] ** 2) ** 0.5 - 0.5) < 1e-3 and "step" in c["clipped"]
    assert c["speed_mps"] == 0.2 and c["est_duration_s"] <= 5
    # 시간 한도가 더 좁으면 그것으로 자른다
    c2 = waypoints_to_command([[2.0, 0.0]], {"max_step_m": 2.0, "max_speed_mps": 0.1, "max_duration_s": 3})
    assert "duration" in c2["clipped"] and c2["est_duration_s"] <= 3
    # 뒤로는 가지 않는다
    c3 = waypoints_to_command([[-1.0, 0.2]])
    assert c3["dx_m"] == 0 and c3["dy_m"] == 0 and "backward" in c3["clipped"]
    with pytest.raises(ValueError):
        waypoints_to_command(None)


def test_example_config_is_readonly(tmp_path, monkeypatch):
    monkeypatch.setenv("DS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "robots.example.json").write_text(json.dumps(ROBOTS), encoding="utf-8")
    book = load_robots()
    assert book["origin"] == "example" and book["readonly"]
    assert not any(r["armed"] for r in book["robots"].values())
    (tmp_path / "robots.json").write_text(json.dumps(ROBOTS), encoding="utf-8")
    book = load_robots()
    assert book["origin"] == "local" and book["robots"]["go1"]["armed"]
    # 어댑터 없는 이동 로봇은 무장할 수 없다
    assert load_robots({"x": {"source": "s", "capabilities": ["locomotion"], "armed": True}})["robots"]["x"]["armed"] is False
    bad = load_robots({"x": {"source": "s", "limits": {"max_speed": 1}}})
    assert "x" not in bad["robots"] and "max_speed" in bad["error"]


def test_shipped_example_parses():
    from ds_resources.settings import REPO
    raw = json.loads((REPO / "config" / "robots.example.json").read_text(encoding="utf-8"))
    book = load_robots(raw)
    assert book["error"] is None and "locomotion" in book["robots"]["robot1"]["capabilities"]
    assert book["robots"]["robot1"]["armed"] is False


def test_approve_flow_and_once(env):
    ctl, clock, made, r, audit = env
    p = ctl.propose("robot1")
    assert p["status"] == "proposed" and p["command"]["kind"] == "move_relative"
    out = ctl.approve(p["plan_id"], "s3cret")
    assert out["status"] == "executing" and len(made) == 1 and len(made[0].sent) == 1
    with pytest.raises(NavError) as e:                     # 두 번째 승인은 안 된다
        ctl.approve(p["plan_id"], "s3cret")
    assert e.value.code == "not_proposed"
    assert len(made[0].sent) == 1
    clock.t += 0.3
    assert ctl.tick("go1")["status"] == "executing"         # 움직이는 중
    clock.t += 0.3
    made[0].st["moving"] = False
    assert ctl.tick("go1")["status"] == "done"
    kinds = [json.loads(x)["event"] for x in audit.read_text(encoding="utf-8").splitlines()]
    assert kinds[:4] == ["proposed", "approved", "executing", "done"]
    assert len(r.streams["nav_events:go1"]) == 4


def test_expired(env):
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    clock.t += 61
    with pytest.raises(NavError) as e:
        ctl.approve(p["plan_id"], "s3cret")
    assert e.value.code == "expired" and not any(a.sent for a in made)   # 미리 연결은 해도 명령은 없다
    assert ctl.view("robot1")["plan"]["status"] == "expired"


def test_disarmed_sends_nothing(env):
    ctl, clock, made, _, audit = env
    p = ctl.propose("ep-001")
    out = ctl.approve(p["plan_id"], "s3cret")
    assert out["status"] == "done" and out["dry_run"] is True
    assert made == []                                      # 어댑터조차 만들지 않는다
    ctl.abort(source="ep-001")                             # 정지도 명령을 보내지 않는다
    assert made == []
    assert "disarmed_no_command" in audit.read_text(encoding="utf-8")


def test_token_required(env, monkeypatch):
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    with pytest.raises(NavError) as e:
        ctl.approve(p["plan_id"], "wrong")
    assert e.value.code == "bad_token"
    monkeypatch.delenv("DS_NAV_TOKEN")
    with pytest.raises(NavError) as e:
        ctl.approve(p["plan_id"], "s3cret")
    assert e.value.code == "no_token_configured" and not any(a.sent for a in made)
    assert ctl.view("robot1")["token_set"] is False


def test_stop_always(env):
    ctl, clock, made, _, _ = env
    # 계획이 없어도 무장한 로봇이면 abort 를 보낸다
    out = ctl.abort(source="robot1")
    assert out["stopped"][0]["abort_sent"] and made[0].aborts == 1
    p = ctl.propose("robot1")
    ctl.approve(p["plan_id"], "s3cret")
    ctl.abort(source="robot1")
    assert ctl.view("robot1")["plan"]["status"] == "aborted" and made[0].aborts == 2
    p2 = ctl.propose("robot1")                             # 승인 대기 중에도 정지는 계획을 끝낸다
    ctl.abort(robot="go1")
    assert ctl.find(p2["plan_id"])["status"] == "aborted"


def test_heartbeat_lost_aborts(env):
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    ctl.approve(p["plan_id"], "s3cret")
    made[0].st["last_heartbeat_s"] = 2.5
    out = ctl.tick("go1")
    assert out["status"] == "aborted" and out["reason"] == "heartbeat_lost" and made[0].aborts == 1


def test_timeout_aborts(env):
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    ctl.approve(p["plan_id"], "s3cret")
    clock.t += 5.5
    out = ctl.tick("go1")
    assert out["status"] == "aborted" and out["reason"] == "timeout"


def test_not_ready_sends_nothing(env):
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    orig = FakeAdapter.status
    try:
        FakeAdapter.status = lambda self: {"connected": False, "moving": False, "last_heartbeat_s": None}
        out = ctl.approve(p["plan_id"], "s3cret")
    finally:
        FakeAdapter.status = orig
    assert out["status"] == "aborted" and made[0].sent == []


def test_no_locomotion_and_reject(env):
    ctl, clock, made, _, _ = env
    with pytest.raises(NavError) as e:
        ctl.propose("pi11")
    assert e.value.code == "no_locomotion"
    v = ctl.view("pi11")
    assert v["locomotion"] is False and v["plan"] is None
    p = ctl.propose("robot1")
    assert ctl.reject(p["plan_id"])["status"] == "rejected"
    with pytest.raises(NavError):
        ctl.approve(p["plan_id"], "s3cret")
    assert not any(a.sent for a in made)


def test_threaded_monitor(tmp_path, monkeypatch):
    monkeypatch.setenv("DS_NAV_TOKEN", "t")
    a = FakeAdapter()
    r = FakeRedis()
    r.xadd("nav_stream:robot1", {"data": json.dumps(NAV)})
    ctl = NavController(r, robots=ROBOTS, audit_path=tmp_path / "a.jsonl", adapter_factory=lambda n, g: a,
                        poll_s=0.01)
    p = ctl.propose("robot1")
    ctl.approve(p["plan_id"], "t")
    a.st["connected"] = False
    ctl.monitors["go1"].join(2)
    assert ctl.find(p["plan_id"])["status"] == "aborted" and a.aborts == 1


def test_adapter_loader():
    robots_pkg.register("fake_t", lambda args: FakeAdapter(args))
    try:
        assert isinstance(robots_pkg.load("fake_t", {"x": 1}), FakeAdapter)
        assert "fake_t" in robots_pkg.available()
    finally:
        robots_pkg.unregister("fake_t")
    with pytest.raises(robots_pkg.AdapterError):
        robots_pkg.load("no_such_adapter_xyz")
    with pytest.raises(robots_pkg.AdapterError):
        robots_pkg.load("../evil")


# ---------------------------------------------------------------- HTTP (데이터 서버의 /nav/*)
class FakeSource:
    name, port = "robot1", 0
    latest = (0, None)
    latest_sender = None

    def wait_latest(self, last, timeout):
        return self.latest


@pytest.fixture
def server(env):
    import server_stream_multi_source as sms
    ctl = env[0]
    srv = sms.Server(("127.0.0.1", 0), sms.make_handler(FakeSource(), None, None, ctl))
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield srv.server_address[1], env
    srv.shutdown()
    srv.server_close()


def _req(port, method, path, body=None, host="127.0.0.1", ctype="application/json"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = ctype
    c.request(method, path, body=data, headers=headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw), r
    except ValueError:
        return r.status, raw.decode("utf-8"), r


def test_http_flow(server, monkeypatch):
    monkeypatch.setenv("DS_NAV_LOCAL_NO_TOKEN", "0")   # 이 시험은 토큰 길을 본다 (요청이 127.0.0.1 에서 온다)
    port, (ctl, clock, made, _, _) = server
    st, page, resp = _req(port, "GET", "/nav/view")
    assert st == 200 and "이동 승인" in page and '"robot1"' in page
    assert resp.getheader("Access-Control-Allow-Origin") is None
    st, v, _ = _req(port, "GET", "/nav/plan")
    assert st == 200 and v["locomotion"] and v["nav"]["image_path"]
    st, out, _ = _req(port, "POST", "/nav/propose", {})
    assert st == 200
    pid = out["plan"]["plan_id"]
    st, out, _ = _req(port, "POST", "/nav/approve", {"plan_id": pid, "token": "nope"})
    assert st == 403 and out["error"] == "bad_token"
    st, out, _ = _req(port, "POST", "/nav/approve", {"plan_id": pid, "token": "s3cret"})
    assert st == 200 and out["plan"]["status"] == "executing"
    st, out, _ = _req(port, "POST", "/nav/approve", {"plan_id": pid, "token": "s3cret"})
    assert st == 409
    # 정지는 본문 · Content-Length 없이도
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest("POST", "/nav/abort")
    c.endheaders()
    r = c.getresponse()
    assert r.status == 200 and json.loads(r.read())["stopped"][0]["abort_sent"]
    c.close()
    assert ctl.find(pid)["status"] == "aborted"


def test_http_host_check(server, monkeypatch):
    port, (ctl, clock, made, _, _) = server
    monkeypatch.delenv("DS_WEB_ALLOWED_HOSTS", raising=False)
    st, out, _ = _req(port, "GET", "/nav/plan", host="evil.example:10003")
    assert st == 403 and out["error"] == "bad_host"
    st, out, _ = _req(port, "POST", "/nav/propose", {}, host="evil.example")
    assert st == 403
    monkeypatch.setenv("DS_WEB_ALLOWED_HOSTS", "evil.example")
    st, _, _ = _req(port, "GET", "/nav/plan", host="evil.example:10003")
    assert st == 200
    monkeypatch.delenv("DS_WEB_ALLOWED_HOSTS")
    # 정지는 Host 와 상관없이 받는다
    st, out, _ = _req(port, "POST", "/nav/abort", {}, host="evil.example")
    assert st == 200
    # form 으로 보내면(다른 웹페이지의 CSRF) 받지 않는다 · CORS 사전 요청도 거절
    st, out, _ = _req(port, "POST", "/nav/propose", {}, ctype="text/plain")
    assert st == 415
    st, _, _ = _req(port, "OPTIONS", "/nav/approve")
    assert st == 403
    # 기존 경로는 그대로
    st, _, resp = _req(port, "OPTIONS", "/control/roi")
    assert st == 204 and resp.getheader("Access-Control-Allow-Origin") == "*"


def test_http_nav_off():
    code, out = navmod.handle_http(None, "GET", "/nav/plan", "robot1", "", b"", {"Host": "localhost"})
    assert code == 503


def test_redis_db15_events(tmp_path, monkeypatch):
    """실제 Redis(시험 db 15)에 nav_events · nav_stream 을 읽고 쓴다 — 없으면 건너뜀"""
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url("redis://127.0.0.1:6380/15", socket_connect_timeout=1)
    try:
        r.ping()
    except Exception:
        pytest.skip("시험 Redis(6380/15) 없음")
    keys = ["nav_stream:robot1", "nav_events:safe", "nav_events:go1", "nav_stream:ep-001"]
    r.delete(*keys)
    try:
        monkeypatch.setenv("DS_NAV_TOKEN", "t")
        r.xadd("nav_stream:ep-001", {"data": json.dumps(NAV)}, maxlen=300)
        ctl = NavController(r, robots=ROBOTS, audit_path=tmp_path / "a.jsonl", adapter_factory=lambda n, g: None,
                            threaded=False)
        assert ctl.view("ep-001")["nav"]["frame_n"] == 7
        p = ctl.propose("ep-001")
        ctl.approve(p["plan_id"], "t")
        rows = r.xrange("nav_events:safe")
        assert [json.loads(f[b"data"])["event"] for _, f in rows] == ["proposed", "approved",
                                                                      "disarmed_no_command", "done"]
    finally:
        r.delete(*keys)


def test_local_approval_needs_no_token(env, monkeypatch):
    """이 PC(루프백)에서 연 승인 화면은 토큰 없이 승인된다 — 다른 기기는 여전히 토큰 필요 (사용자 결정 2026-11-30)."""
    ctl, clock, made, _, _ = env
    p = ctl.propose("robot1")
    with pytest.raises(NavError) as e:
        ctl.approve(p["plan_id"], "", who="100.64.0.9")       # 다른 기기 — 토큰 없으면 거절
    assert e.value.code == "bad_token"
    out = ctl.approve(p["plan_id"], "", who="127.0.0.1")      # 이 PC — 확인 대화만
    assert out["status"] in ("executing", "done")
    assert ctl.view("robot1", who="127.0.0.1")["token_required"] is False
    assert ctl.view("robot1", who="100.64.0.9")["token_required"] is True
    monkeypatch.setenv("DS_NAV_LOCAL_NO_TOKEN", "0")
    assert ctl.view("robot1", who="127.0.0.1")["token_required"] is True
