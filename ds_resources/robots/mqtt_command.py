"""범용 MQTT 명령 어댑터 (robots/1, 2026-12-01) — 로봇마다 전용 코드를 만들지 않는다.

nav_drive 가 부르는 이동 어댑터(ds_resources/robots/__init__.py 의 인터페이스)를 MQTT 로 명령을 받는
로봇 노드에 잇는다. 로봇의 차이(토픽 · 인코딩 · 명령 이름 · 필드 · 범위 · 지원 동작)는 전부
config/robots.json 의 adapter_args 에 있다. Go1(go1-001) · EP(ep-001) · 시뮬(go1-sim)이 이 코드 하나를
설정만 바꿔 쓴다 — config/robots.example.json 참조.

adapter_args (build_adapter 가 armed · limits 를 합쳐 넘긴다)
  broker            "host[:port]" | "mqtt://host:port" | "@<hosts 이름>[:port]" (주소를 깃에 올리지 않게)
  robot_id          장치 id. 토픽 틀의 {robot_id}
  zone              토픽 틀의 {zone} (기본 zoneA)
  protocol          규약 이름(robots.json 의 `_protocols` 에서 찾아 합친다 — load_robots 가 한다) 또는 그 내용
  encoding          "protobuf" | "json"
  protobuf          {envelope: {종류: 번호}, messages: {종류: {필드: [번호, 형식]}}, enums: {이름: {값: 이름}}}
                    형식: string bytes bool int32 int64 uint32 uint64 sint? 없음 · double float ·
                          enum:<이름> · map<string,double> 같은 map<K,V> · repeated <형식> · <메시지 이름>
  json              {kind_field: "type" | null}
  roles             규약의 역할 → 메시지 종류 · 필드 이름
                    command {kind, id, name, params, deadline?, target?}   cancel {kind, id}
                    acceptance {kind, id, ok, reason?}   progress {kind, id, detail?}
                    result {kind, id, status, success: [..], values?, reason?}   capability {kind, actions}
  command_topic · ack_topic · status_topic · heartbeat_topic · state_topic   (틀: {robot_id} {zone})
  commands          {move: {name, fields, lateral, backward, min_axis_m, max_axis_m},
                     turn?: {name, fields, min_deg, max_deg, rate_dps},
                     abort: {name, fields}, cancel?: {}}
                    fields 값: "dx" | "dy" | "dyaw" | "speed" | "distance" (앞에 - 를 붙이면 부호를 뒤집는다) | 숫자.
                    dx 앞 + · dy 왼쪽 + · dyaw 반시계 + (계약). 로봇 쪽 부호가 다르면 "-dyaw" 처럼 적는다.
                    turn 이 없으면 회전을 계획 단계에서 거절한다('turn 미지원'). lateral · backward 도 같다.
  speed             {min, max, default} 로봇이 받는 속도 범위 (m/s)
  deadline_s        명령에 싣는 시작 기한 (지금 + 초). 0 이면 싣지 않는다
  qos               기본 1
  status_fields     {battery: "battery_pct", offline: ["status", "offline"], fault: ["device_status", "fault"]}
  require_capability  로봇이 선언한 어휘(capability 역할)를 받아야만 보낸다 (기본: capability 역할이 있으면 true)
  heartbeat_stale_s · accept_timeout_s · result_overhead_s · connect_wait_s · client_id

안전 — 공통 안전부(base.GuardedAdapter)를 따른다
  * 바깥으로 바이트가 나가는 곳은 `_wire_send` 하나이고, 그것은 `_transmit`(armed 확인)에서만 부른다.
    armed 가 True 가 아니면 move_relative 는 PermissionError, abort 는 아무것도 보내지 않는다(보낸 명령이 없다).
    실물 id(go1-001 · ep-001)든 시뮬이든 id 로 풀어 주는 길은 없다 — 시뮬은 설정에서 armed: true.
  * limits 로 자른 뒤 로봇 범위로 한 번 더 자른다. max_duration_s 를 넘기면 abort.
  * 지원하지 않는 동작은 아무것도 보내기 전에 MotionNotSupported (check_motion 은 접속 없이 계획 단계에서 쓴다).

paho-mqtt(core 의존성)만 쓴다. protobuf 는 스키마 표로 도는 최소 인코더/디코더(varint · 64bit · length-delimited · 32bit).
"""
import json
import math
import os
import struct
import threading
import time
import uuid

from ds_resources.robots.base import GuardedAdapter


class MotionNotSupported(NotImplementedError):
    """로봇이 할 수 없는 동작 (예: EP 의 회전). 계획 단계에서 거절한다."""


# ─────────────────────────── protobuf 최소 코덱 (스키마 표) ───────────────────────────

_VARINT = {"bool", "int32", "int64", "uint32", "uint64"}


def _varint(n):
    n &= (1 << 64) - 1                       # 음수 int 는 10바이트 2의 보수
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(buf, i):
    shift = n = 0
    while True:
        if i >= len(buf):
            raise ValueError("varint 가 끝나지 않았다")
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n, i
        shift += 7
        if shift > 63:
            raise ValueError("varint 가 너무 길다")


def _fields(buf):
    """(번호, wire, 값) 을 차례로. varint → int · 64bit → bytes(8) · length → bytes · 32bit → bytes(4)."""
    i = 0
    while i < len(buf):
        k, i = _read_varint(buf, i)
        field, wire = k >> 3, k & 7
        if field == 0:
            raise ValueError("필드 번호 0")
        if wire == 0:
            v, i = _read_varint(buf, i)
        elif wire == 1:
            v, i = bytes(buf[i:i + 8]), i + 8
        elif wire == 2:
            n, i = _read_varint(buf, i)
            v, i = bytes(buf[i:i + n]), i + n
        elif wire == 5:
            v, i = bytes(buf[i:i + 4]), i + 4
        else:
            raise ValueError("모르는 wire type %d" % wire)
        if i > len(buf):
            raise ValueError("메시지가 잘렸다")
        yield field, wire, v


def _key(field, wire):
    return _varint((field << 3) | wire)


def _split_map(t):
    inner = t[4:-1]
    k, v = inner.split(",", 1)
    return k.strip(), v.strip()


class ProtoCodec:
    """스키마 표로 도는 protobuf 인코더/디코더. 봉투(oneof body) 하나 안에 종류별 메시지가 든 규약을 다룬다.
    proto3 규칙: 기본값(0 · "" · false)은 싣지 않는다 · 모르는 필드는 건너뛴다 · 필드 번호 순서로 쓴다."""

    def __init__(self, schema):
        schema = schema or {}
        self.envelope = {str(k): int(v) for k, v in (schema.get("envelope") or {}).items()}
        self.by_number = {v: k for k, v in self.envelope.items()}
        self.messages = {}
        for name, fields in (schema.get("messages") or {}).items():
            self.messages[name] = {str(f): (int(spec[0]), str(spec[1])) for f, spec in fields.items()}
        self.enums = {name: {int(k): str(v) for k, v in vals.items()}
                      for name, vals in (schema.get("enums") or {}).items()}
        for kind in self.envelope:
            if kind not in self.messages:
                raise ValueError("protobuf 봉투의 %r 에 메시지 정의가 없다" % kind)

    # ── 인코딩 ──
    def _scalar(self, field, t, v):
        """한 값(기본값 검사 없이). 반환 bytes."""
        if t == "string":
            b = str(v).encode("utf-8")
            return _key(field, 2) + _varint(len(b)) + b
        if t == "bytes":
            b = bytes(v)
            return _key(field, 2) + _varint(len(b)) + b
        if t == "double":
            return _key(field, 1) + struct.pack("<d", float(v))
        if t == "float":
            return _key(field, 5) + struct.pack("<f", float(v))
        if t in _VARINT:
            return _key(field, 0) + _varint(int(v))
        if t.startswith("enum:"):
            return _key(field, 0) + _varint(self._enum_value(t[5:], v))
        if t in self.messages:
            b = self.encode_message(t, v or {})
            return _key(field, 2) + _varint(len(b)) + b
        raise ValueError("모르는 protobuf 형식 %r" % t)

    def _enum_value(self, name, v):
        if isinstance(v, int) and not isinstance(v, bool):
            return v
        for num, label in self.enums.get(name, {}).items():
            if label == v:
                return num
        raise ValueError("enum %s 에 %r 가 없다" % (name, v))

    @staticmethod
    def _is_default(t, v):
        if v is None:
            return True
        if t in ("string", "bytes"):
            return len(v) == 0
        if t in ("double", "float"):
            return float(v) == 0.0 and not math.copysign(1.0, float(v)) < 0
        if t in _VARINT:
            return not v
        if t.startswith("enum:"):
            return v == 0
        return False                          # 하위 메시지는 칸이 있으면 싣는다 (빈 메시지도)

    def encode_message(self, name, values):
        spec = self.messages[name]
        unknown = set(values) - set(spec)
        if unknown:
            raise ValueError("%s 에 없는 필드: %s" % (name, ", ".join(sorted(unknown))))
        out = b""
        for fname, (num, t) in sorted(spec.items(), key=lambda kv: kv[1][0]):
            v = values.get(fname)
            if v is None:
                continue
            if t.startswith("map<"):
                kt, vt = _split_map(t)
                for mk in sorted(v):
                    entry = b""
                    if not self._is_default(kt, mk):
                        entry += self._scalar(1, kt, mk)
                    if not self._is_default(vt, v[mk]):
                        entry += self._scalar(2, vt, v[mk])
                    out += _key(num, 2) + _varint(len(entry)) + entry
            elif t.startswith("repeated "):
                et = t[9:].strip()
                if et in _VARINT or et in ("double", "float") or et.startswith("enum:"):   # proto3: packed
                    if v:
                        packed = b"".join(self._scalar(1, et, x)[1:] if et in ("double", "float")
                                          else self._scalar(1, et, x)[1:] for x in v)
                        out += _key(num, 2) + _varint(len(packed)) + packed
                else:
                    for x in v:
                        out += self._scalar(num, et, x)
            elif not self._is_default(t, v):
                out += self._scalar(num, t, v)
        return out

    def encode(self, kind, values):
        """봉투{kind: 메시지} 바이트."""
        if kind not in self.envelope:
            raise ValueError("봉투에 %r 종류가 없다" % kind)
        body = self.encode_message(kind, values)
        return _key(self.envelope[kind], 2) + _varint(len(body)) + body

    # ── 디코딩 ──
    def _decode_scalar(self, t, wire, x):
        if t == "string":
            return x.decode("utf-8", "replace")
        if t == "bytes":
            return x
        if t == "double":
            return struct.unpack("<d", x)[0]
        if t == "float":
            return struct.unpack("<f", x)[0]
        if t == "bool":
            return bool(x)
        if t in ("int32", "int64"):
            return x - (1 << 64) if x >= (1 << 63) else x
        if t in ("uint32", "uint64"):
            return x
        if t.startswith("enum:"):
            return self.enums.get(t[5:], {}).get(x, x)
        if t in self.messages:
            return self.decode_message(t, x)
        raise ValueError("모르는 protobuf 형식 %r" % t)

    def _default(self, t):
        if t.startswith("map<"):
            return {}
        if t.startswith("repeated "):
            return []
        if t in ("string",):
            return ""
        if t == "bytes":
            return b""
        if t == "bool":
            return False
        if t in ("double", "float"):
            return 0.0
        if t in _VARINT:
            return 0
        if t.startswith("enum:"):
            return self.enums.get(t[5:], {}).get(0, 0)
        return None                           # 하위 메시지가 없으면 None

    def decode_message(self, name, raw):
        spec = self.messages[name]
        by_num = {num: (fname, t) for fname, (num, t) in spec.items()}
        out = {fname: self._default(t) for fname, (num, t) in spec.items()}
        for f, w, x in _fields(raw):
            if f not in by_num:
                continue                      # 모르는 필드는 건너뛴다 (proto3 규칙)
            fname, t = by_num[f]
            if t.startswith("map<"):
                kt, vt = _split_map(t)
                k, v = self._default(kt), self._default(vt)
                for ef, ew, ex in _fields(x):
                    if ef == 1:
                        k = self._decode_scalar(kt, ew, ex)
                    elif ef == 2:
                        v = self._decode_scalar(vt, ew, ex)
                out[fname][k] = v
            elif t.startswith("repeated "):
                et = t[9:].strip()
                if w == 2 and et not in ("string", "bytes") and et not in self.messages:
                    sub, i = x, 0                    # packed
                    while i < len(sub):
                        if et == "double":
                            out[fname].append(struct.unpack("<d", sub[i:i + 8])[0])
                            i += 8
                        elif et == "float":
                            out[fname].append(struct.unpack("<f", sub[i:i + 4])[0])
                            i += 4
                        else:
                            n, i = _read_varint(sub, i)
                            out[fname].append(self._decode_scalar(et, 0, n))
                else:
                    out[fname].append(self._decode_scalar(et, w, x))
            else:
                out[fname] = self._decode_scalar(t, w, x)
        return out

    def decode(self, payload):
        """봉투 바이트 → {"kind": 종류, ...필드}. 못 읽으면 ValueError."""
        for f, w, x in _fields(payload):
            if f in self.by_number and w == 2:
                kind = self.by_number[f]
                d = self.decode_message(kind, x)
                d["kind"] = kind
                return d
        raise ValueError("봉투에 아는 body 가 없다")


class JsonCodec:
    """JSON 규약. kind_field 가 있으면 {kind_field: 종류, ...} 로 싸고, 없으면 메시지를 그대로 쓴다
    (그때 받은 메시지의 종류는 roles 의 id 필드가 있는지로만 알 수 없으니 kind_field 를 두는 편이 좋다)."""

    def __init__(self, cfg):
        cfg = cfg or {}
        self.kind_field = cfg.get("kind_field", "type")

    def encode(self, kind, values):
        d = dict(values)
        if self.kind_field:
            d = {self.kind_field: kind, **d}
        return json.dumps(d, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")

    def decode(self, payload):
        try:
            d = json.loads(payload.decode("utf-8") if isinstance(payload, (bytes, bytearray)) else payload)
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError("JSON 이 아니다: %s" % e)
        if not isinstance(d, dict):
            raise ValueError("JSON 객체가 아니다")
        d = dict(d)
        d["kind"] = d.pop(self.kind_field, None) if self.kind_field else None
        return d


def make_codec(args):
    enc = (args.get("encoding") or "json").lower()
    if enc == "protobuf":
        return ProtoCodec(args.get("protobuf"))
    if enc == "json":
        return JsonCodec(args.get("json"))
    raise ValueError("encoding 은 protobuf | json 이다: %r" % enc)


# ─────────────────────────── 설정 → 동작 (접속 없이) ───────────────────────────

_VARS = ("dx", "dy", "dyaw", "speed", "distance")


def _expr(spec, env):
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return float(spec)
    s = str(spec).strip()
    neg = s.startswith("-")
    name = s[1:] if neg else s
    if name not in _VARS:
        raise ValueError("fields 값은 %s (앞에 - 가능) 또는 숫자다: %r" % (" | ".join(_VARS), spec))
    v = float(env[name])
    return -v if neg else v


def motion_support(args):
    """이 설정으로 할 수 있는 동작 {forward, backward, lateral, turn} — 계획 · 화면이 고를 때 쓴다."""
    cmds = args.get("commands") or {}
    move, turn = cmds.get("move"), cmds.get("turn")
    return {
        "forward": bool(move),
        "backward": bool(move) and bool(move.get("backward", True)),
        "lateral": bool(move) and bool(move.get("lateral", True)),
        "turn": bool(turn),
    }


def _speed(args, speed):
    sp = args.get("speed") or {}
    v = float(sp.get("default", 0.15)) if speed is None or speed <= 0 else float(speed)
    lo, hi = sp.get("min"), sp.get("max")
    if hi is not None:
        v = min(v, float(hi))
    if lo is not None:
        v = max(v, float(lo))
    return round(v, 3)


def plan_motion(args, dx, dy, dyaw, speed=None):
    """(이미 limits 로 자른) 이동 → 로봇에 보낼 단계 [(명령 키, 이름, parameters, 결과 대기 초)].
    이동 먼저(지금 몸 기준), 그다음 회전. 로봇이 못 하는 동작은 MotionNotSupported, 할 일이 없으면 ValueError.
    접속하지 않는다 — 계획 단계에서 그대로 부른다."""
    cmds = args.get("commands") or {}
    move, turn = cmds.get("move"), cmds.get("turn")
    sup = motion_support(args)
    v = _speed(args, speed)
    overhead = float(args.get("result_overhead_s", 20.0))
    if move:
        lo_m = float(move.get("min_axis_m", 0.0))
        hi_m = float(move.get("max_axis_m", 1e9))
        dx = 0.0 if abs(dx) < lo_m else round(max(-hi_m, min(hi_m, dx)), 3)
        dy = 0.0 if abs(dy) < lo_m else round(max(-hi_m, min(hi_m, dy)), 3)
    if turn:
        lo_d = float(turn.get("min_deg", 0.0))
        hi_d = float(turn.get("max_deg", 360.0))
        dyaw = 0.0 if abs(dyaw) < lo_d else round(max(-hi_d, min(hi_d, dyaw)), 1)
    rid = args.get("robot_id", "?")
    if (dx or dy) and not move:
        raise MotionNotSupported("%s: 이동 미지원 (commands.move 없음)" % rid)
    if dy and not sup["lateral"]:
        raise MotionNotSupported("%s: 옆 이동 미지원 (dy=%s) — 앞으로만 간다" % (rid, dy))
    if dx < 0 and not sup["backward"]:
        raise MotionNotSupported("%s: 뒤로 이동 미지원 (dx=%s)" % (rid, dx))
    if dyaw and not turn:
        raise MotionNotSupported("%s: turn 미지원 (dyaw=%s°) — 이 로봇 설정에 회전 명령이 없다" % (rid, dyaw))
    if not (dx or dy or dyaw):
        raise ValueError("할 일이 없다 — 로봇이 받는 최소 크기보다 작다")
    steps = []
    env = {"dx": dx, "dy": dy, "dyaw": dyaw, "speed": v, "distance": math.hypot(dx, dy)}
    if dx or dy:
        steps.append(("move", move["name"], _params(move, env), env["distance"] / v * 2.0 + overhead))
    if dyaw:
        rate = float(turn.get("rate_dps", 10.0))
        steps.append(("turn", turn["name"], _params(turn, env), abs(dyaw) / rate * 2.0 + overhead))
    return steps


def _params(cmd, env):
    out = {}
    for name, spec in (cmd.get("fields") or {}).items():
        val = _expr(spec, env)
        if val == 0.0 and cmd.get("omit_zero", True):
            continue                          # 0 인 축은 싣지 않는다 (로봇이 최소 크기로 거부하지 않게)
        out[name] = round(val, 4)
    return out


def check_motion(args, dx, dy, dyaw, speed=None, limits=None):
    """계획 단계 검사: limits 로 자른 뒤 plan_motion. 거절 사유 문자열 또는 None."""
    try:
        if limits is not None:
            g = GuardedAdapter({"limits": limits})
            dx, dy, dyaw, speed = g.clip_limits(float(dx), float(dy), float(dyaw), speed)
        plan_motion(args, dx, dy, dyaw, speed)
    except (MotionNotSupported, ValueError) as e:
        return str(e)
    return None


def _topic(args, key, default=None):
    t = args.get(key, default)
    if not t:
        return None
    return str(t).format(robot_id=args.get("robot_id", ""), zone=args.get("zone") or "zoneA")


def _broker(args):
    """broker 칸: "host" | "host:port" | "mqtt://host:port" | "@<이름>[:port]" → (host, port).
    "@robot1" 은 서버와 같은 규칙으로 주소를 찾는다: PD_HOST_ROBOT1 > config/hosts.json 의 robot1."""
    b = str(args.get("broker") or "127.0.0.1").strip()
    if "://" in b:
        b = b.split("://", 1)[1]
    b = b.rstrip("/")
    port = int(args.get("port") or 1883)
    if b.count(":") == 1:
        b, p = b.split(":")
        port = int(p)
    if b.startswith("@"):
        name = b[1:]
        env = "PD_HOST_" + name.upper().replace("-", "_")
        host = os.environ.get(env)
        if not host:
            from ds_resources import settings
            host = settings.load_hosts().get(name)
        if not host:
            raise ValueError("브로커 주소를 모른다: %s — config/hosts.json 에 %r 를 넣거나 %s 를 준다" % (b, name, env))
        b = str(host)
    return b, port


def _get_path(d, path):
    cur = d
    for part in str(path).split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


# ─────────────────────────── 어댑터 ───────────────────────────

class Adapter(GuardedAdapter):
    """범용 MQTT 명령 어댑터. 인자는 모듈 머리말. 시험용: _client_factory(client_id) → paho Client 처럼 생긴 것."""

    def __init__(self, args):
        args = dict(args or {})
        super().__init__(args)
        self.args = args
        self.robot_id = str(args.get("robot_id") or "").strip()
        if not self.robot_id or any(c in self.robot_id for c in "/#+"):
            raise ValueError("robot_id 가 비었거나 토픽 글자(/ # +)가 있다: %r" % self.robot_id)
        self.codec = make_codec(args)
        self.roles = dict(args.get("roles") or {})
        if "command" not in self.roles:
            raise ValueError("roles.command 가 없다 — 명령 메시지의 틀을 모른다")
        cmds = args.get("commands") or {}
        if not cmds.get("abort"):
            raise ValueError("commands.abort 가 없다 — 멈출 수 없는 로봇은 이동시키지 않는다")
        self.command_topic = _topic(args, "command_topic")
        if not self.command_topic:
            raise ValueError("command_topic 이 없다")
        self.ack_topic = _topic(args, "ack_topic")
        self.watch_topics = [t for t in (_topic(args, "status_topic"), _topic(args, "heartbeat_topic"),
                                         _topic(args, "state_topic")) if t]
        self.status_topic = _topic(args, "status_topic")
        self.qos = int(args.get("qos", 1))
        self.deadline_s = float(args.get("deadline_s", 0) or 0)
        self.require_capability = bool(args.get("require_capability", "capability" in self.roles))
        self.status_fields = dict(args.get("status_fields") or {})
        self.heartbeat_stale_s = float(args.get("heartbeat_stale_s", 12.0))
        self.accept_timeout_s = float(args.get("accept_timeout_s", 4.0))
        self.connect_wait_s = float(args.get("connect_wait_s", 3.0))
        self.host, self.port = _broker(args)
        self.client_id = args.get("client_id") or "ds-nav-%s-%s" % (self.robot_id, uuid.uuid4().hex[:6])

        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._replies = {}
        self._capability = None
        self._broker_up = False
        self._last_seen = None
        self._robot_status = {}
        self._error = None
        self._worker = None
        self._abort = threading.Event()
        self._current = None
        self._job = None

        factory = args.get("_client_factory") or _paho_client
        self._client = factory(self.client_id)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.connect_async(self.host, self.port, 30)
        self._client.loop_start()
        if self.require_capability:
            self._wait(lambda: self._capability is not None, self.connect_wait_s)
        else:
            self._wait(lambda: self._broker_up, self.connect_wait_s)

    # ── 지원 동작 (계획 · 화면) ──
    def motions(self):
        sup = motion_support(self.args)
        caps = self._capability
        if caps is not None:                       # 로봇이 선언한 어휘로 한 번 더 좁힌다
            cmds = self.args.get("commands") or {}
            if cmds.get("move") and cmds["move"]["name"] not in caps:
                sup.update(forward=False, backward=False, lateral=False)
            if cmds.get("turn") and cmds["turn"]["name"] not in caps:
                sup["turn"] = False
        return sup

    # ── MQTT ──
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False) or (isinstance(reason_code, int) and reason_code):
            with self._lock:
                self._error = "broker_connect_failed: %s" % reason_code
            return
        with self._cv:
            self._broker_up = True
            self._error = None
            self._cv.notify_all()
        # 읽기(구독)만 한다. 내보내는 것은 _wire_send 하나뿐이다.
        for t in ([self.ack_topic] if self.ack_topic else []) + self.watch_topics:
            client.subscribe(t, self.qos)

    def _on_disconnect(self, client, userdata, *a, **k):
        with self._lock:
            self._broker_up = False

    def _on_message(self, client, userdata, msg):
        if self.ack_topic and msg.topic == self.ack_topic:
            try:
                d = self.codec.decode(msg.payload)
            except ValueError:
                return
            self._on_reply(d)
            return
        with self._cv:
            self._last_seen = time.monotonic()
            if self.status_topic and msg.topic == self.status_topic:
                try:
                    st = json.loads(msg.payload.decode("utf-8", "replace") or "{}")
                except ValueError:
                    st = {}
                if isinstance(st, dict):
                    self._robot_status = st
                    off = self.status_fields.get("offline")
                    if off and _get_path(st, off[0]) == off[1]:
                        self._last_seen = None     # LWT · 정상 종료 — 살아 있지 않다
            self._cv.notify_all()

    def _role_of(self, kind):
        for role, spec in self.roles.items():
            if spec.get("kind") == kind:
                return role, spec
        return None, None

    def _on_reply(self, d):
        role, spec = self._role_of(d.get("kind"))
        if role is None:
            return
        with self._cv:
            if role == "capability":
                self._capability = set(d.get(spec.get("actions", "actions")) or [])
            else:
                rec = self._replies.get(d.get(spec.get("id", "command_id")))
                if rec is not None:               # 우리가 보낸 명령의 응답만 (다른 관제의 응답은 무시)
                    if role == "progress":
                        rec["progress"].append(d)
                    elif role in ("acceptance", "result"):
                        rec[role] = d
                    elif role == "cancel_response":
                        rec["cancel"] = d
            self._cv.notify_all()

    def _wait(self, pred, timeout):
        end = time.monotonic() + timeout
        with self._cv:
            while not pred():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(min(left, 0.2))
            return True

    def _wire_send(self, channel, payload):
        """바깥으로 내보내는 유일한 곳 — base._transmit(armed 확인)에서만 불린다."""
        info = self._client.publish(channel, payload, qos=self.qos)
        rc = getattr(info, "rc", 0)
        if rc:
            raise ConnectionError("publish 실패 rc=%s" % rc)

    def encode_command(self, cid, name, params, now=None):
        """명령 메시지 바이트 (시험 · 형식 대조용으로도 쓴다)."""
        r = self.roles["command"]
        vals = {r.get("id", "command_id"): cid, r.get("name", "action"): name}
        if r.get("params"):
            vals[r["params"]] = dict(params)
        else:
            vals.update(params)
        if r.get("deadline") and self.deadline_s > 0:
            vals[r["deadline"]] = int(((time.time() if now is None else now) + self.deadline_s) * 1000)
        return self.codec.encode(r.get("kind", "command"), vals)

    def _send(self, name, params):
        cid = "ds-%s" % uuid.uuid4().hex[:12]
        with self._lock:
            self._replies[cid] = {"action": name, "params": dict(params), "acceptance": None,
                                  "progress": [], "result": None, "cancel": None, "sent": time.time()}
            while len(self._replies) > 64:
                self._replies.pop(next(iter(self._replies)))
        self._transmit(self.command_topic, self.encode_command(cid, name, params))
        return cid

    # ── 계약 ──
    def move_relative(self, dx_m, dy_m, dyaw_deg=0.0, speed_mps=None):
        """로봇 기준 상대 이동 (x 앞 · y 왼쪽 · yaw 반시계 +). 기다리지 않고 cmd_id 를 돌려준다."""
        self.require_armed()
        self.check_numbers(dx_m, dy_m, dyaw_deg, *([] if speed_mps is None else [speed_mps]))
        dx, dy, dyaw, v = self.clip_limits(float(dx_m), float(dy_m), float(dyaw_deg), speed_mps)
        steps = plan_motion(self.args, dx, dy, dyaw, v)          # 못 하는 동작은 여기서 (보내기 전)
        if self.require_capability:
            if self._capability is None and not self._wait(lambda: self._capability is not None,
                                                            self.connect_wait_s):
                raise ConnectionError("%s 의 Capability 를 못 받았다 — 로봇 노드(또는 시뮬)가 브로커에 없다"
                                      % self.robot_id)
            missing = [name for _, name, _, _ in steps if name not in self._capability]
            if missing:
                raise MotionNotSupported("%s 가 %s 를 선언하지 않았다 (선언: %s)"
                                         % (self.robot_id, ", ".join(missing), ", ".join(sorted(self._capability))))
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                raise RuntimeError("이미 움직이는 중이다 — abort 하거나 끝나기를 기다린다")
            job_id = "nav-%s" % uuid.uuid4().hex[:10]
            self._abort.clear()
            self._job = {"cmd_id": job_id,
                         "command": {"dx_m": dx, "dy_m": dy, "dyaw_deg": dyaw, "speed_mps": _speed(self.args, v)},
                         "steps": [{"kind": k, "action": a, "params": p} for k, a, p, _ in steps],
                         "state": "executing", "started": time.time(), "events": [], "error": None}
            self._worker = threading.Thread(target=self._run, args=(self._job, steps),
                                            name="mqtt-move-" + job_id, daemon=True)
            self._worker.start()
        return job_id

    def _event(self, job, **kw):
        kw.setdefault("t", round(time.time() - job["started"], 3))
        with self._lock:
            job["events"].append(kw)

    def _run(self, job, steps):
        max_dur = self.limits.get("max_duration_s")
        t0 = time.monotonic()
        acc_role = self.roles.get("acceptance")
        res_role = self.roles.get("result")
        try:
            for i, (_, action, params, budget) in enumerate(steps):
                if self._abort.is_set():
                    raise _Stop("aborted")
                cid = self._send(action, params)
                with self._lock:
                    self._current = cid
                    job["steps"][i]["command_id"] = cid
                self._event(job, step=i, action=action, sent=params, command_id=cid)
                if acc_role:
                    if not self._wait(lambda: self._replies[cid]["acceptance"] is not None or self._abort.is_set(),
                                      self.accept_timeout_s):
                        raise _Stop("no_acceptance")
                    acc = self._replies[cid]["acceptance"]
                    if acc is None:
                        raise _Stop("aborted")
                    ok = bool(acc.get(acc_role.get("ok", "accepted")))
                    reason = acc.get(acc_role.get("reason", "")) if acc_role.get("reason") else None
                    self._event(job, step=i, acceptance=ok, rejection=reason)
                    if not ok:
                        raise _Stop("rejected: %s" % (reason or {}))
                limit, by_duration = budget, False
                if max_dur is not None:
                    left = max(0.0, float(max_dur) - (time.monotonic() - t0))
                    if left < budget:
                        limit, by_duration = left, True
                if not res_role:                    # 결과를 알리지 않는 로봇 — 시간으로만 본다
                    if self._wait(lambda: self._abort.is_set(), min(limit, budget)):
                        raise _Stop("aborted")
                    if by_duration:
                        raise _Stop("max_duration")
                    self._event(job, step=i, result="assumed_done")
                    continue
                self._wait(lambda: self._replies[cid]["result"] is not None or self._abort.is_set(), limit)
                res = self._replies[cid]["result"]
                det = (self.roles.get("progress") or {}).get("detail")
                for st in self._replies[cid]["progress"]:
                    if det and st.get(det) and st.get(det) != "EXECUTING":
                        self._event(job, step=i, detail=st.get(det))
                self._replies[cid]["progress"] = []
                if res is None:
                    if self._abort.is_set():
                        raise _Stop("aborted")
                    raise _Stop("max_duration" if by_duration else "result_timeout")
                status = res.get(res_role.get("status", "status"))
                failure = res.get(res_role["reason"]) if res_role.get("reason") else None
                self._event(job, step=i, result=status,
                            values=res.get(res_role["values"]) if res_role.get("values") else None, failure=failure)
                if status not in (res_role.get("success") or []):
                    raise _Stop("robot_%s: %s" % (str(status).lower(), (failure or {}).get("message", "")))
            with self._lock:
                job["state"] = "done"
        except _Stop as e:
            reason = str(e)
            if reason != "aborted" and not reason.startswith(("rejected", "robot_")):
                self._send_abort(reason)          # 시간 초과 · 응답 없음 — 로봇이 아직 가고 있을 수 있다
            with self._lock:
                job["state"] = "aborted" if reason in ("aborted", "max_duration") else "failed"
                job["error"] = reason
                self._error = reason if job["state"] == "failed" else None
            self._event(job, stop=reason)
        except Exception as e:                    # 보내기 실패(브로커 끊김 등)
            with self._lock:
                job["state"] = "failed"
                job["error"] = "%s: %s" % (type(e).__name__, e)
                self._error = job["error"]
            self._event(job, stop=job["error"])
        finally:
            with self._lock:
                self._current = None
                job["ended"] = time.time()

    def _send_abort(self, reason):
        """그 명령 취소(규약에 cancel 이 있으면) + abort 명령. 막히지 않는다 — 응답을 기다리지 않는다.
        armed 가 아니면 우리가 보낸 명령이 없으니 아무것도 보내지 않는다."""
        if self.armed is not True:
            return []
        sent = []
        with self._lock:
            cur = self._current
        cmds = self.args.get("commands") or {}
        try:
            cancel = self.roles.get("cancel")
            if cur and cancel and cmds.get("cancel") is not None:
                self._transmit(self.command_topic,
                               self.codec.encode(cancel.get("kind", "cancel"), {cancel.get("id", "command_id"): cur}))
                sent.append("cancel:" + cur)
            ab = cmds["abort"]
            caps = self._capability
            if not caps or ab["name"] in caps:
                sent.append("abort:" + self._send(ab["name"], _params(ab, {v: 0.0 for v in _VARS})))
        except Exception as e:                    # abort 는 예외를 밖으로 던지지 않는다
            with self._lock:
                self._error = "abort_send_failed: %s" % e
        if self._job is not None:
            self._event(self._job, abort=reason, sent=sent)
        return sent

    def abort(self):
        """지금 이동을 멈춘다. 언제 불러도 된다 — 예외를 던지지 않는다."""
        self._abort.set()
        with self._cv:
            self._cv.notify_all()
        return self._send_abort("user_abort")

    def status(self):
        with self._lock:
            age = None if self._last_seen is None else round(time.monotonic() - self._last_seen, 2)
            st = self._robot_status
            moving = self._worker is not None and self._worker.is_alive()
            batt = _get_path(st, self.status_fields["battery"]) if self.status_fields.get("battery") else None
            alive = age is not None and age <= self.heartbeat_stale_s
            out = {
                "connected": bool(self._broker_up and alive),
                "moving": moving,
                "last_heartbeat_s": age,
                "robot_id": self.robot_id,
                "armed": self.armed,
                "broker": "%s:%d" % (self.host, self.port),
                "broker_connected": self._broker_up,
                "capabilities": sorted(self._capability) if self._capability is not None else None,
                "motions": self.motions(),
            }
            if batt is not None:
                out["battery"] = batt
            err = self._error
            fault = self.status_fields.get("fault")
            if err is None and fault and _get_path(st, fault[0]) == fault[1]:
                err = "robot_fault (로봇 노드가 fault 를 보고 — 로봇 본체와 링크가 끊겼을 수 있다)"
            if err:
                out["error"] = err
            if self._job is not None:
                job = dict(self._job)
                job["events"] = list(job["events"])
                out["job"] = job
            return out

    def wait(self, timeout=None):
        """(시험 · 도구용) 지금 이동이 끝나기를 기다린다. 끝났으면 True."""
        w = self._worker
        if w is None:
            return True
        w.join(timeout)
        return not w.is_alive()

    def close(self):
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception:
            pass


class _Stop(Exception):
    pass


def _paho_client(client_id):
    import paho.mqtt.client as mqtt               # core 의존성 — 이 어댑터를 고를 때만 읽는다
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv5)
