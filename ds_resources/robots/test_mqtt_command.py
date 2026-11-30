"""범용 MQTT 명령 어댑터 시험 — 인코딩 · 설정 셋(같은 코드) · armed 가드 · 미지원 동작 거절 · 가짜 브로커.
실제 브로커 · 로봇에 붙지 않는다."""
import json
import threading
import time
from pathlib import Path

import pytest

from ds_resources import robots
from ds_resources.robots import base, mqtt_command as m

EXAMPLE = robots.settings.REPO / "config" / "robots.example.json"
RB = robots.load_robots(EXAMPLE)
PROTO = json.loads(EXAMPLE.read_text(encoding="utf-8"))["_protocols"]["physical_mk2"]
C = m.make_codec(PROTO)

# pi ~/hw/pi/common/physical_command_pb2.py (protobuf 생성본, pi1 · pi7 같은 sha256) 로 만든 기준 바이트
GOLDEN = {
    # 2026-11-30 (앞 세션, deadline 1796030359000)
    "command": "0a3f0a0464732d311a0d6d6f76655f72656c6174697665220f0a0464785f6d11333333333333d33f22100a05765f6d707311"
               "333333333333c33f28d8cb81dea234",
    "cancel": "12060a0464732d31",
    "acceptance": "1a2d0a0464732d311a250a0d554e494d504c454d454e5445441214616374696f6e206e6f7420737570706f72746564",
    "status": "221c0a0464732d311209455845435554494e471a097b2261636b223a317d",
    "result": "2a390a0464732d3110021a100a056f646f5f6d11000000000000d03f221d0a0741424f52544544121261626f727465645f62"
              "795f636f6d6d616e64",
    "cancel_response": "32080a0464732d311001",
    "capability": "3a1e0a07676f312d73696d120561626f7274120c6d6f76655f666f7277617264",
    # 2026-12-01 (id ds-abc, deadline 1796035741357) — 설정 셋으로 만든 명령
    "go1_move_diag": "0a520a0664732d6162631a0d6d6f76655f72656c6174697665220f0a0464785f6d11333333333333d33f220f0a0464"
                     "795f6d119a9999999999c9bf22100a05765f6d707311333333333333c33f28ad8dcae0a234",
    "go1_turn_left20": "0a250a0664732d6162631a047475726e220e0a036465671100000000000034c028ad8dcae0a234",
    "ep_forward": "0a430a0664732d6162631a0c6d6f76655f666f727761726422150a0a64697374616e63655f6d11333333333333d33f220d"
                  "0a02767811333333333333c33f28ad8dcae0a234",
    "abort": "0a0f0a0664732d6162631a0561626f7274",
}
# 2026-12-01 MQTT 로 관찰한(구독만) retain Capability — terminal/<id>/uplink
OBSERVED_CAP = {
    "ep-001": "3ab5010a0665702d303031120561626f7274120d61626f72745f6d697373696f6e120e61737369676e5f6d697373696f6e1204"
              "64696167120c6d6f76655f666f7277617264120470696e67120d7363616e5f636f6e74696e7565120c7363616e5f6d697373"
              "696f6e120873646b5f6175746f120973646b5f7374617274120873646b5f73746f70120673747265616d120c73747265616d"
              "5f7374617274120b73747265616d5f73746f70120674656c656f7012047475726e",
    "go1-001": "3ac5010a07676f312d303031120561626f7274120d61626f72745f6d697373696f6e120e61737369676e5f6d697373696f6e12"
               "0464696167120c6d6f76655f666f7277617264120d6d6f76655f72656c6174697665120470696e67120d7363616e5f636f6e"
               "74696e7565120c7363616e5f6d697373696f6e120873646b5f6175746f120973646b5f7374617274120873646b5f73746f70"
               "120673747265616d120c73747265616d5f7374617274120b73747265616d5f73746f70120674656c656f7012047475726e",
}


def cmd(cid, action, params, deadline=0):
    return C.encode("command", {"command_id": cid, "action": action, "parameters": params,
                                "deadline_unix_ms": deadline})


# ───────────── 인코딩 ─────────────

def test_encode_matches_protobuf_golden():
    assert cmd("ds-1", "move_relative", {"v_mps": 0.15, "dx_m": 0.3}, 1796030359000).hex() == GOLDEN["command"]
    assert C.encode("cancel_request", {"command_id": "ds-1"}).hex() == GOLDEN["cancel"]
    assert C.encode("acceptance", {"command_id": "ds-1", "accepted": False,
                                   "rejection": {"code": "UNIMPLEMENTED", "message": "action not supported"}}
                    ).hex() == GOLDEN["acceptance"]
    assert C.encode("status", {"command_id": "ds-1", "state": "EXECUTING", "detail": '{"ack":1}'}).hex() == GOLDEN["status"]
    assert C.encode("result", {"command_id": "ds-1", "status": "ABORTED", "result": {"odo_m": 0.25},
                               "failure": {"code": "ABORTED", "message": "aborted_by_command"}}).hex() == GOLDEN["result"]
    assert C.encode("cancel_response", {"command_id": "ds-1", "accepted": True}).hex() == GOLDEN["cancel_response"]
    assert C.encode("capability", {"device_id": "go1-sim", "actions": ["abort", "move_forward"]}
                    ).hex() == GOLDEN["capability"]
    assert cmd("ds-abc", "abort", {}).hex() == GOLDEN["abort"]


def test_decode_golden_roundtrip():
    d = C.decode(bytes.fromhex(GOLDEN["command"]))
    assert d == {"kind": "command", "command_id": "ds-1", "target": "", "action": "move_relative",
                 "parameters": {"dx_m": 0.3, "v_mps": 0.15}, "deadline_unix_ms": 1796030359000, "traceparent": ""}
    d = C.decode(bytes.fromhex(GOLDEN["acceptance"]))
    assert d["accepted"] is False and d["rejection"]["code"] == "UNIMPLEMENTED"
    d = C.decode(bytes.fromhex(GOLDEN["result"]))
    assert d["status"] == "ABORTED" and d["result"] == {"odo_m": 0.25}
    assert d["failure"]["message"] == "aborted_by_command"
    assert C.decode(bytes.fromhex(GOLDEN["cancel_response"]))["accepted"] is True
    for k, h in GOLDEN.items():                        # 해석 → 다시 인코딩 하면 같은 바이트
        d = C.decode(bytes.fromhex(h))
        kind = d.pop("kind")
        assert C.encode(kind, d).hex() == h, k
    # 기본값(accepted=false)은 바이트에 실리지 않는다 — 그래도 칸은 있다
    assert C.decode(C.encode("acceptance", {"command_id": "x", "accepted": True}))["accepted"] is True
    assert C.decode(C.encode("cancel_response", {"command_id": "x"}))["accepted"] is False


def test_observed_capability_bytes_match():
    """관찰한 실물(go1-001 · ep-001)의 Capability 를 해석하고, 다시 인코딩하면 바이트가 같다."""
    for dev, h in OBSERVED_CAP.items():
        d = C.decode(bytes.fromhex(h))
        assert d["kind"] == "capability" and d["device_id"] == dev
        assert C.encode("capability", {"device_id": dev, "actions": d["actions"]}).hex() == h
    ep = C.decode(bytes.fromhex(OBSERVED_CAP["ep-001"]))["actions"]
    go1 = C.decode(bytes.fromhex(OBSERVED_CAP["go1-001"]))["actions"]
    assert "move_relative" not in ep and "move_forward" in ep and "move_relative" in go1 and "turn" in go1


def test_decode_negative_unknown_and_broken():
    raw = cmd("x", "turn", {"deg": -30.0}, -5)
    d = C.decode(raw)
    assert d["parameters"] == {"deg": -30.0} and d["deadline_unix_ms"] == -5
    assert C.decode(b"\x48\x05" + C.encode("cancel_request", {"command_id": "c"}))["command_id"] == "c"
    for bad in (b"\x0a\x10\x00", b"", b"\x07"):
        with pytest.raises(ValueError):
            C.decode(bad)
    with pytest.raises(ValueError):
        C.encode("command", {"nope": 1})
    with pytest.raises(ValueError):
        C.encode("nope", {})


def test_codec_scalars_and_packed():
    pc = m.ProtoCodec({"envelope": {"m": 1}, "messages": {"m": {
        "f": [1, "float"], "u": [2, "uint32"], "r": [3, "repeated int32"], "d": [4, "repeated double"],
        "e": [5, "enum:E"], "b": [6, "bytes"], "mi": [7, "map<string,int64>"]}}, "enums": {"E": {"0": "Z", "2": "TWO"}}})
    vals = {"f": 1.5, "u": 300, "r": [1, -2, 300], "d": [0.5, -1.0], "e": "TWO", "b": b"\x00\x01", "mi": {"a": -7}}
    d = pc.decode(pc.encode("m", vals))
    assert d.pop("kind") == "m" and d == vals
    assert pc.decode(pc.encode("m", {}))["e"] == "Z"


def test_json_encoding():
    jc = m.JsonCodec({"kind_field": "type"})
    raw = jc.encode("command", {"id": "c1", "cmd": "go", "args": {"d": 0.3}})
    assert json.loads(raw) == {"type": "command", "id": "c1", "cmd": "go", "args": {"d": 0.3}}
    assert jc.decode(raw)["kind"] == "command"
    with pytest.raises(ValueError):
        jc.decode(b"[1]")
    with pytest.raises(ValueError):
        m.make_codec({"encoding": "xml"})


def test_broker_parsing(monkeypatch):
    assert m._broker({"broker": "mqtt://10.0.0.5:1884"}) == ("10.0.0.5", 1884)
    assert m._broker({"broker": "pi7"}) == ("pi7", 1883)
    monkeypatch.setenv("PD_HOST_EP_001", "10.9.9.8")
    assert m._broker({"broker": "@ep-001:1883"}) == ("10.9.9.8", 1883)
    monkeypatch.setattr("ds_resources.settings.load_hosts", lambda: {})
    with pytest.raises(ValueError):
        m._broker({"broker": "@robot1"})


# ───────────── 설정 셋 = 같은 코드 ─────────────

def test_three_robots_same_adapter_only_config_differs():
    assert {"robot1", "ep-001", "go1-sim"} <= set(RB)
    assert {RB[k]["adapter"] for k in ("robot1", "ep-001", "go1-sim")} == {"mqtt_command"}
    assert RB["robot1"]["armed"] is False and RB["ep-001"]["armed"] is False and RB["go1-sim"]["armed"] is True
    ids = {k: RB[k]["adapter_args"]["robot_id"] for k in ("robot1", "ep-001", "go1-sim")}
    assert ids == {"robot1": "go1-001", "ep-001": "ep-001", "go1-sim": "go1-sim"}
    for k in ids:                                        # 규약은 풀려서 들어 있다
        a = RB[k]["adapter_args"]
        assert a["encoding"] == "protobuf" and a["protocol_name"] == "physical_mk2" and "protocol" not in a
        assert a["commands"]["abort"]["name"] == "abort"
    assert robots.motion_support(RB["robot1"]) == {"forward": True, "backward": True, "lateral": True, "turn": True}
    # EP 는 관찰한 Capability 에 turn 이 있어 회전을 허용한다 (사용자 결정 2026-11-30)
    assert robots.motion_support(RB["ep-001"]) == {"forward": True, "backward": False, "lateral": False, "turn": True}
    assert robots.motion_support(RB["go1-sim"]) == {"forward": True, "backward": False, "lateral": False, "turn": False}
    assert robots.motion_support({"capabilities": ["camera"]})["forward"] is False
    # 모듈 파일은 범용 어댑터 하나 — 로봇 전용 파일이 없다
    files = {p.name for p in Path(m.__file__).parent.glob("*.py") if not p.name.startswith(("test_", "__"))}
    assert files == {"base.py", "mqtt_command.py"}


def test_plan_stage_rejects_unsupported():
    assert robots.check_motion(RB["robot1"], 0.3, 0.0, 20.0) is None
    assert robots.check_motion(RB["ep-001"], 0.3, 0.0, 20.0) is None          # EP: 앞으로 간 뒤 회전
    assert "turn 미지원" in robots.check_motion(RB["go1-sim"], 0.3, 0.0, 20.0)
    assert "turn 미지원" in robots.check_motion(RB["go1-sim"], 0.0, 0.0, -20.0)
    assert "옆 이동 미지원" in robots.check_motion(RB["ep-001"], 0.3, 0.2, 0.0)
    assert "뒤로 이동 미지원" in robots.check_motion(RB["ep-001"], -0.3, 0.0, 0.0)
    assert robots.check_motion(RB["ep-001"], 2.0, 0.0, 0.0) is None          # limits 로 0.5 m 로 잘린다
    assert "할 일이 없다" in robots.check_motion(RB["robot1"], 0.01, 0.0, 2.0)
    assert "locomotion" in robots.check_motion({"capabilities": ["camera"]}, 0.3, 0, 0)
    # 미해석 항목(규약 이름 그대로)도 파일의 _protocols 로 푼다
    raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))["go1-sim"]
    assert "turn 미지원" in robots.check_motion(raw, 0.3, 0.0, 20.0)


def test_plan_signs_and_ranges():
    a = RB["robot1"]["adapter_args"]
    steps = m.plan_motion(a, 0.3, -0.4, 10.0, 0.5)
    assert [(k, n) for k, n, _, _ in steps] == [("move", "move_relative"), ("turn", "turn")]
    assert steps[0][2] == {"dx_m": 0.3, "dy_m": -0.4, "v_mps": 0.3}          # 속도는 로봇 범위 0.30 로
    assert steps[1][2] == {"deg": -10.0}                                       # 로봇 turn 은 시계 + — 부호가 뒤집힌다
    assert m.plan_motion(a, 0.3, 0.02, 3.0)[0][2] == {"dx_m": 0.3, "v_mps": 0.15}   # 최소 크기 밑은 0 으로 · 싣지 않는다
    e = m.plan_motion(RB["ep-001"]["adapter_args"], 0.4, 0, 0, None)
    assert e == [("move", "move_forward", {"distance_m": 0.4, "vx": 0.15}, pytest.approx(0.4 / 0.15 * 2 + 20))]
    with pytest.raises(ValueError):
        m.plan_motion({"commands": {"move": {"name": "x", "fields": {"a": "dz"}}}}, 0.3, 0, 0)


# ───────────── 가짜 브로커 · 가짜 로봇 ─────────────

class _Msg:
    def __init__(self, topic, payload, retain=False):
        self.topic, self.payload, self.retain = topic, payload, retain


class _Info:
    rc = 0


class FakeBroker:
    def __init__(self):
        self.subs = {}                 # topic → [client]
        self.retained = {}
        self.log = []                  # (topic, payload) — 모든 publish
        self.lock = threading.Lock()

    def publish(self, topic, payload, retain=False):
        if isinstance(payload, str):
            payload = payload.encode()
        with self.lock:
            self.log.append((topic, payload))
            if retain:
                self.retained[topic] = payload
            targets = list(self.subs.get(topic, []))
        for c in targets:
            c._deliver(_Msg(topic, payload))

    def subscribe(self, client, topic):
        with self.lock:
            self.subs.setdefault(topic, []).append(client)
            ret = self.retained.get(topic)
        if ret is not None:
            client._deliver(_Msg(topic, ret, True))

    def sent_to(self, topic):
        return [C.decode(p) for t, p in self.log if t == topic]


class FakeClient:
    """paho Client 흉내 — connect_async/loop_start 에서 바로 on_connect 를 부른다."""

    def __init__(self, broker, client_id):
        self.broker, self.client_id = broker, client_id
        self.on_connect = self.on_disconnect = self.on_message = None

    def connect_async(self, host, port, keepalive):
        self.addr = (host, port)

    def loop_start(self):
        self.on_connect(self, None, None, 0, None)

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def subscribe(self, topic, qos=0):
        self.broker.subscribe(self, topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.broker.publish(topic, payload, retain)
        return _Info()

    def _deliver(self, msg):
        if self.on_message:
            self.on_message(self, None, msg)


def rej(cid, code, msg):
    return C.encode("acceptance", {"command_id": cid, "accepted": False, "rejection": {"code": code, "message": msg}})


class FakeRobot:
    """규약 서버 흉내 — 선언한 어휘만 받고, delay 뒤 SUCCEEDED (hang=True 면 결과를 안 낸다)."""

    def __init__(self, broker, device, actions, delay=0.05, reject=None, hang=False):
        self.broker, self.device = broker, device
        self.up, self.down = "terminal/%s/uplink" % device, "terminal/%s/downlink" % device
        self.actions, self.delay, self.reject, self.hang = set(actions), delay, reject, hang
        self.got = []
        self.canceled = threading.Event()
        self.client = FakeClient(broker, device + "-fake")
        self.client.on_message = self._on
        broker.publish(self.up, C.encode("capability", {"device_id": device, "actions": sorted(actions)}), retain=True)
        broker.subscribe(self.client, self.down)

    def _on(self, client, userdata, msg):
        d = C.decode(msg.payload)
        self.got.append(d)
        if d["kind"] == "cancel_request":
            self.canceled.set()
            self.broker.publish(self.up, C.encode("cancel_response", {"command_id": d["command_id"], "accepted": True}))
            return
        cid, action = d["command_id"], d["action"]
        if action not in self.actions:
            self.broker.publish(self.up, rej(cid, "UNIMPLEMENTED", "action not supported"))
            return
        if self.reject:
            self.broker.publish(self.up, rej(cid, self.reject, "injected"))
            return
        self.broker.publish(self.up, C.encode("acceptance", {"command_id": cid, "accepted": True}))
        self.broker.publish(self.up, C.encode("status", {"command_id": cid, "state": "EXECUTING"}))
        if action == "abort" or not self.hang:
            def done():
                if self.canceled.is_set() and action != "abort":
                    self.broker.publish(self.up, C.encode("result", {"command_id": cid, "status": "CANCELED"}))
                    return
                self.broker.publish(self.up, C.encode("status", {"command_id": cid, "state": "EXECUTING", "detail": json.dumps({"ack": 1, "of": 1})}))
                self.broker.publish(self.up, C.encode("result", {"command_id": cid, "status": "SUCCEEDED", "result": {"ok": 1.0}}))
            threading.Timer(0 if action == "abort" else self.delay, done).start()

    def commands(self):
        return [d for d in self.got if d["kind"] == "command"]


SIM_ACTIONS = ["abort", "abort_mission", "assign_mission", "diag", "move_forward", "ping", "scan_mission", "stream"]
REAL_ACTIONS = SIM_ACTIONS + ["move_relative", "turn", "teleop"]
EP_ACTIONS = SIM_ACTIONS + ["turn", "teleop"]


def _adapter(broker, robot="go1-sim", **extra):
    """예시 설정 그대로 + 가짜 브로커. armed · limits 는 로봇 항목의 것 (extra 로 바꿀 수 있다)."""
    extra.setdefault("connect_wait_s", 0.3)
    return robots.build_adapter(RB[robot], broker="fake:1883",
                                _client_factory=lambda cid: FakeClient(broker, cid), **extra)


# ───────────── 가드 ─────────────

def test_real_robots_unarmed_never_publish():
    br = FakeBroker()
    FakeRobot(br, "go1-001", REAL_ACTIONS)
    FakeRobot(br, "ep-001", EP_ACTIONS)
    for robot in ("robot1", "ep-001"):
        a = _adapter(br, robot)                          # 예시 설정: armed false
        assert a.armed is False
        with pytest.raises(PermissionError):
            a.move_relative(0.3, 0, 0, 0.1)
        assert a.abort() == []                           # abort 는 늘 부를 수 있다 — 예외 없이, 보낸 것 없음
        with pytest.raises(PermissionError):
            a._transmit(a.command_topic, b"x")           # 마지막 가드
    a2 = _adapter(br, "robot1", armed="yes")             # True 가 아니면 armed 가 아니다
    with pytest.raises(PermissionError):
        a2.move_relative(0.3, 0, 0, 0.1)
    assert br.sent_to("terminal/go1-001/downlink") == [] and br.sent_to("terminal/ep-001/downlink") == []
    assert all(not t.endswith("/downlink") for t, _ in br.log)


def test_publish_has_single_guarded_path():
    """바깥으로 나가는 publish 는 _wire_send 한 곳, 그것은 _transmit(armed 확인)에서만 불린다."""
    import inspect
    src = inspect.getsource(m)
    assert src.count(".publish(") == 1
    assert inspect.getsource(m.Adapter._wire_send).count(".publish(") == 1
    assert src.count("_wire_send(") == 1                 # 정의 한 번 — 이 모듈 안에서 직접 부르는 곳이 없다
    assert inspect.getsource(base.GuardedAdapter._transmit).count("_wire_send(") == 1
    assert "endswith(\"-sim\")" not in src and "is_sim" not in src   # id 이름으로 풀어 주는 길이 없다


def test_build_adapter_needs_locomotion_and_sane_name():
    with pytest.raises(ValueError):
        robots.build_adapter({"capabilities": ["camera"], "adapter": "mqtt_command"})
    with pytest.raises(ValueError):
        robots.build_adapter({"capabilities": ["locomotion"], "adapter": "../evil"})
    with pytest.raises(ValueError):                      # 멈출 수 없는 설정은 만들지 않는다
        robots.build_adapter(dict(RB["go1-sim"], adapter_args=dict(RB["go1-sim"]["adapter_args"], commands={})),
                             broker="fake", _client_factory=lambda cid: FakeClient(FakeBroker(), cid))


def test_no_capability_means_no_send():
    br = FakeBroker()                                    # 시뮬이 브로커에 없다
    a = _adapter(br)
    with pytest.raises(ConnectionError):
        a.move_relative(0.3, 0, 0)
    assert br.log == []


def test_unsupported_refused_before_send():
    br = FakeBroker()
    bot = FakeRobot(br, "go1-sim", SIM_ACTIONS)
    a = _adapter(br)
    for args in ((0.3, 0.2, 0), (0, 0, 20), (0, 0, -20), (-0.3, 0, 0)):
        with pytest.raises(m.MotionNotSupported):
            a.move_relative(*args)
    with pytest.raises(ValueError):
        a.move_relative(0.01, 0.0, 0.0)                  # 로봇이 받는 최소 크기 밑
    with pytest.raises(ValueError):
        a.move_relative(float("nan"), 0, 0)
    assert bot.commands() == []
    # 설정은 move_relative 인데 로봇이 선언하지 않았다 → 보내기 전에 거절
    br2 = FakeBroker()
    FakeRobot(br2, "go1-001", SIM_ACTIONS)
    a = _adapter(br2, "robot1", armed=True)
    with pytest.raises(m.MotionNotSupported):
        a.move_relative(0.3, 0, 0)
    assert a.motions()["forward"] is False and a.motions()["turn"] is False
    assert br2.sent_to("terminal/go1-001/downlink") == []


# ───────────── 동작 (가짜 브로커) ─────────────

def test_sim_forward():
    br = FakeBroker()
    bot = FakeRobot(br, "go1-sim", SIM_ACTIONS)
    a = _adapter(br)
    cid = a.move_relative(0.3, 0.0, 0.0, 0.2)
    assert cid.startswith("nav-") and a.wait(3)
    st = a.status()
    assert st["moving"] is False and st["job"]["state"] == "done", st
    cmds = bot.commands()
    assert [c["action"] for c in cmds] == ["move_forward"]
    assert cmds[0]["parameters"] == {"distance_m": 0.3, "vx": 0.2}
    assert cmds[0]["deadline_unix_ms"] > time.time() * 1000
    assert [e["result"] for e in st["job"]["events"] if "result" in e] == ["SUCCEEDED"]


def test_ep_forward_when_armed():
    br = FakeBroker()
    bot = FakeRobot(br, "ep-001", EP_ACTIONS)
    a = _adapter(br, "ep-001", armed=True)              # 시험에서만 armed — 가짜 로봇
    a.move_relative(2.0, 0.0, 0.0)                      # limits 0.5 m · 0.15 m/s 로 잘린다
    assert a.wait(3)
    assert bot.commands()[0]["parameters"] == {"distance_m": 0.5, "vx": 0.15}
    with pytest.raises(m.MotionNotSupported):           # 옆 이동은 설정에 없으니 거절
        a.move_relative(0.3, 0.2, 0.0)
    a.move_relative(0.0, 0.0, 20.0)                     # 회전은 허용 — 로봇 turn 은 시계 + 라 deg 부호가 뒤집힌다
    assert a.wait(3)
    assert bot.commands()[-1]["action"] == "turn" and bot.commands()[-1]["parameters"] == {"deg": -20.0}


def test_go1_vocab_signs_and_limits():
    br = FakeBroker()
    bot = FakeRobot(br, "go1-001", REAL_ACTIONS)
    a = _adapter(br, "robot1", armed=True, limits={"max_step_m": 0.5, "max_turn_deg": 30, "max_speed_mps": 0.2})
    a.move_relative(1.0, 0.0, 45.0, 0.5)                # 왼쪽 45° → 30° 로 잘리고 turn deg 는 -30
    assert a.wait(3)
    c = bot.commands()
    assert c[0]["action"] == "move_relative" and c[0]["parameters"] == {"dx_m": 0.5, "v_mps": 0.2}
    assert c[1]["action"] == "turn" and c[1]["parameters"] == {"deg": -30.0}
    assert a.status()["job"]["command"] == {"dx_m": 0.5, "dy_m": 0.0, "dyaw_deg": 30.0, "speed_mps": 0.2}
    a.move_relative(0.3, -0.4, -10.0)
    assert a.wait(3)
    c = bot.commands()
    assert c[2]["parameters"] == {"dx_m": 0.3, "dy_m": -0.4, "v_mps": 0.15}
    assert c[3]["parameters"] == {"deg": 10.0}


def test_abort_mid_move_sends_cancel_and_abort():
    br = FakeBroker()
    bot = FakeRobot(br, "go1-sim", SIM_ACTIONS, hang=True)
    a = _adapter(br)
    a.move_relative(0.3, 0, 0)
    deadline = time.time() + 2
    while not a.status()["job"]["events"][1:] and time.time() < deadline:
        time.sleep(0.01)
    sent = a.abort()
    assert len(sent) == 2 and sent[0].startswith("cancel:") and sent[1].startswith("abort:")
    assert a.wait(2)
    st = a.status()
    assert st["job"]["state"] == "aborted" and st["job"]["error"] == "aborted"
    kinds = [(d["kind"], d.get("action")) for d in bot.got]
    assert kinds == [("command", "move_forward"), ("cancel_request", None), ("command", "abort")]
    assert "error" not in st


def test_rejection_fails_job():
    br = FakeBroker()
    FakeRobot(br, "go1-sim", SIM_ACTIONS, reject="FAILED_PRECONDITION")
    a = _adapter(br)
    a.move_relative(0.3, 0, 0)
    assert a.wait(3)
    st = a.status()
    assert st["job"]["state"] == "failed" and "FAILED_PRECONDITION" in st["job"]["error"]
    assert st["error"] == st["job"]["error"]


def test_max_duration_aborts():
    br = FakeBroker()
    bot = FakeRobot(br, "go1-sim", SIM_ACTIONS, hang=True)
    a = _adapter(br, limits={"max_duration_s": 0.3})
    t0 = time.time()
    a.move_relative(0.3, 0, 0)
    assert a.wait(3)
    assert time.time() - t0 < 2
    st = a.status()
    assert st["job"]["state"] == "aborted" and st["job"]["error"] == "max_duration"
    assert [d.get("action") for d in bot.got] == ["move_forward", None, "abort"]


def test_busy_refused():
    br = FakeBroker()
    FakeRobot(br, "go1-sim", SIM_ACTIONS, hang=True)
    a = _adapter(br)
    a.move_relative(0.3, 0, 0)
    with pytest.raises(RuntimeError):
        a.move_relative(0.3, 0, 0)
    a.abort()
    assert a.wait(2)


def test_status_heartbeat_battery_and_offline():
    br = FakeBroker()
    FakeRobot(br, "go1-sim", SIM_ACTIONS)
    a = _adapter(br)
    st = a.status()
    assert st["connected"] is False and st["last_heartbeat_s"] is None
    assert st["capabilities"] == sorted(SIM_ACTIONS)
    assert st["motions"] == {"forward": True, "backward": False, "lateral": False, "turn": False}
    br.publish("zoneA/robot/go1-sim/status", json.dumps({"status": "online", "device_status": "ok",
                                                          "battery_pct": 81}))
    br.publish("zoneA/robot/go1-sim/heartbeat", json.dumps({"channel": "heartbeat"}))
    st = a.status()
    assert st["connected"] is True and st["battery"] == 81 and st["last_heartbeat_s"] < 1
    assert st["moving"] is False and "error" not in st
    br.publish("zoneA/robot/go1-sim/status", json.dumps({"status": "offline", "device_status": "fault"}))
    st = a.status()
    assert st["connected"] is False and "robot_fault" in st["error"]


def test_other_clients_replies_ignored():
    br = FakeBroker()
    FakeRobot(br, "go1-sim", SIM_ACTIONS)
    a = _adapter(br)
    br.publish("terminal/go1-sim/uplink", C.encode("result", {"command_id": "someone-else", "status": "SUCCEEDED"}))
    br.publish("terminal/go1-sim/uplink", b"\xff\xff")
    assert a._replies == {}


def test_json_robot_without_acks_same_adapter():
    """다른 규약(JSON · 응답 없음)의 로봇도 같은 코드 — 설정만으로."""
    br = FakeBroker()
    got = []
    sink = FakeClient(br, "toy-node")
    sink.on_message = lambda c, u, msg: got.append(json.loads(msg.payload))
    br.subscribe(sink, "toy/cmd")
    cfg = {"capabilities": ["locomotion"], "adapter": "mqtt_command", "armed": True,
           "limits": {"max_step_m": 0.4, "max_duration_s": 2},
           "adapter_args": {"robot_id": "toy", "encoding": "json", "json": {"kind_field": None},
                            "roles": {"command": {"kind": "command", "id": "id", "name": "op"}},
                            "command_topic": "toy/cmd", "result_overhead_s": 0.0,
                            "speed": {"default": 4.0},
                            "commands": {"move": {"name": "go", "fields": {"fwd": "dx", "left": "dy"}},
                                         "turn": {"name": "spin", "fields": {"ccw": "dyaw"}, "rate_dps": 1000},
                                         "abort": {"name": "stop", "fields": {}}}}}
    a = robots.build_adapter(cfg, connect_wait_s=0.2, _client_factory=lambda cid: FakeClient(br, cid))
    a.move_relative(1.0, 0.0, 30.0)
    assert a.wait(3) and a.status()["job"]["state"] == "done"
    assert [(g["op"], {k: v for k, v in g.items() if k not in ("id", "op")}) for g in got] == \
        [("go", {"fwd": 0.4}), ("spin", {"ccw": 30.0})]
    a.abort()
    assert got[-1]["op"] == "stop"
