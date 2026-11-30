"""이동 어댑터 (nav_drive 의 로봇 쪽 끝, robots/1, 2026-11-30).

로봇마다 명령 규약이 다르다. nav_drive 는 그 차이를 모르고 아래 네 가지만 부른다.
MQTT 로 명령을 받는 로봇은 **코드 없이** 범용 어댑터 `mqtt_command` 에 config/robots.json 한 항목만 더한다
(토픽 · 인코딩 · 명령 이름 · 필드 · 지원 동작이 전부 설정이다). 다른 전송(HTTP · 시리얼 …)만
`ds_resources/robots/<어댑터>.py` 를 새로 만든다 — base.GuardedAdapter 를 이어받아 armed 가드를 함께 쓴다.

    class Adapter:
        __init__(args: dict)
        move_relative(dx_m, dy_m, dyaw_deg, speed_mps) -> cmd_id   # 로봇 기준: x 앞, y 왼쪽, yaw 반시계 +
        abort()                                                    # 언제나 부를 수 있다. 막히지 않는다
        status() -> {connected, moving, last_heartbeat_s, battery?, error?, ...}
        close()                                                    # (선택) 접속 정리

로봇 정의(config/robots.json, 예시는 config/robots.example.json):

    {"<robot 키>": {"source": "<카메라 소스>", "capabilities": ["camera", "locomotion"],
                    "adapter": "mqtt_command", "adapter_args": {"protocol": "<규약 이름>", ...},
                    "limits": {"max_step_m", "max_turn_deg", "max_speed_mps", "max_duration_s"},
                    "armed": false}}

파일 맨 위 `_protocols` 에 규약(인코딩 · 역할 · 토픽 틀)을 한 번 적고 로봇은 adapter_args.protocol 로 그 이름을
부른다 — load_robots 가 규약을 adapter_args 밑에 합친다(로봇 칸이 이기고, 값 null 은 그 칸을 지운다).

`armed` 와 `limits` 는 로봇 항목에 있고 어댑터 인자(adapter_args)에는 없다 — build_adapter 가
둘을 args 로 합쳐 넘긴다(어댑터가 스스로 마지막 가드를 걸 수 있게). armed=false 인 실물은
어댑터가 명령을 내보내지 않는다.

표준 라이브러리만 쓴다. 어댑터 모듈은 고를 때 읽는다(paho-mqtt 같은 것은 그 어댑터만 쓴다).

코드에서 더한 어댑터(시험 · 시뮬레이터)는 register(이름, factory) 로 더하고 load(이름, args) 로 만든다 —
nav.NavController 의 기본 adapter_factory 가 load 다(build_adapter 와 같은 args: adapter_args + armed + limits).
"""
import importlib
import pkgutil
import json
import re

from ds_resources import settings

#: 어댑터 이름 — 모듈 파일 이름이라 글자를 좁힌다 (경로 · 점 금지)
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


def robots_file():
    """로봇 정의 파일 — config/robots.json (로컬, git 제외) > 저장소의 config/robots.example.json."""
    return settings.config_file("robots.json") or settings.REPO / "config" / "robots.example.json"


def _merge(base, over):
    """dict 깊은 합침 — over 가 이긴다. over 의 값이 None 이면 그 칸을 지운다."""
    out = dict(base)
    for k, v in over.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def resolve_protocol(robot_cfg, protocols):
    """adapter_args.protocol 이 이름이면 protocols[이름] 을, dict 면 그것을 adapter_args 밑에 합친 새 항목."""
    args = dict(robot_cfg.get("adapter_args") or {})
    proto = args.get("protocol")
    if isinstance(proto, str):
        if proto not in (protocols or {}):
            raise ValueError("규약 %r 이 _protocols 에 없다" % proto)
        base = protocols[proto]
    elif isinstance(proto, dict):
        base = proto
    else:
        return robot_cfg
    merged = _merge(base, {k: v for k, v in args.items() if k != "protocol"})
    merged["protocol_name"] = proto if isinstance(proto, str) else None
    return dict(robot_cfg, adapter_args=merged)


def load_robots(path=None):
    """로봇 정의 {robot 키: 항목}. `_` 로 시작하는 키(설명 · _protocols)는 빼고, 규약 참조는 풀어 둔다."""
    path = path or robots_file()
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    protocols = data.get("_protocols") or {}
    return {k: resolve_protocol(v, protocols) for k, v in data.items()
            if not k.startswith("_") and isinstance(v, dict)}


def can_drive(robot_cfg):
    """nav_drive 를 고를 수 있는 로봇인가 — capabilities 에 locomotion 이 있어야 한다."""
    return "locomotion" in (robot_cfg.get("capabilities") or [])


def _resolved(robot_cfg):
    """규약 이름을 아직 풀지 않은 항목이면 로봇 정의 파일의 _protocols 로 푼다 (load_robots 를 거친 항목은 그대로)."""
    if isinstance((robot_cfg.get("adapter_args") or {}).get("protocol"), str):
        with open(robots_file(), encoding="utf-8") as f:
            return resolve_protocol(robot_cfg, json.load(f).get("_protocols") or {})
    return robot_cfg


def _module(robot_cfg):
    name = robot_cfg.get("adapter") or ""
    if not _NAME.match(name):
        raise ValueError("어댑터 이름이 이상하다: %r" % name)
    return importlib.import_module("ds_resources.robots." + name)


def motion_support(robot_cfg):
    """이 로봇이 할 수 있는 동작 {forward, backward, lateral, turn} — 접속하지 않는다.
    locomotion 이 없으면 전부 False. 어댑터 모듈에 motion_support 가 없으면 전부 True 로 본다."""
    if not can_drive(robot_cfg):
        return {"forward": False, "backward": False, "lateral": False, "turn": False}
    robot_cfg = _resolved(robot_cfg)
    fn = getattr(_module(robot_cfg), "motion_support", None)
    if fn is None:
        return {"forward": True, "backward": True, "lateral": True, "turn": True}
    return fn(robot_cfg.get("adapter_args") or {})


def check_motion(robot_cfg, dx_m, dy_m, dyaw_deg, speed_mps=None):
    """계획 단계 검사 — 이 로봇이 이 이동을 할 수 없으면 사유 문자열(예: 'turn 미지원'), 되면 None.
    limits 로 자른 뒤에 본다. 접속하지 않는다."""
    if not can_drive(robot_cfg):
        return "locomotion capability 가 없다 — 이동 실행을 고를 수 없는 로봇"
    robot_cfg = _resolved(robot_cfg)
    fn = getattr(_module(robot_cfg), "check_motion", None)
    if fn is None:
        return None
    return fn(robot_cfg.get("adapter_args") or {}, dx_m, dy_m, dyaw_deg, speed_mps, robot_cfg.get("limits"))


def build_adapter(robot_cfg, **extra):
    """로봇 항목 하나로 어댑터를 만든다. armed · limits 를 args 에 합쳐 넘긴다."""
    if not can_drive(robot_cfg):
        raise ValueError("이 로봇에는 locomotion capability 가 없다 — 이동 어댑터를 만들지 않는다")
    robot_cfg = _resolved(robot_cfg)
    mod = _module(robot_cfg)
    args = dict(robot_cfg.get("adapter_args") or {})
    args["armed"] = bool(robot_cfg.get("armed", False))
    if robot_cfg.get("limits"):
        args["limits"] = dict(robot_cfg["limits"])
    args.update(extra)
    return mod.Adapter(args)


# ---------------------------------------------------------------- 이름으로 만들기 (등록 · 모듈)
NAME_RE = re.compile(r"[a-z][a-z0-9_]*\Z")
#: 코드에서 더한 어댑터 (시험 · 시뮬레이터) — 이름 → 만드는 함수(args) . 모듈보다 먼저 본다
_REGISTRY = {}
#: 어댑터가 꼭 가져야 하는 메서드
REQUIRED = ("move_relative", "abort", "status")


class AdapterError(Exception):
    pass


def register(name, factory):
    """이름으로 어댑터를 더한다 (factory(args) → Adapter 같은 것). 시험 · 시뮬레이터용"""
    if not NAME_RE.match(str(name)):
        raise AdapterError("어댑터 이름은 소문자 · 숫자 · _ (%r)" % (name,))
    _REGISTRY[name] = factory


def unregister(name):
    _REGISTRY.pop(name, None)


def available():
    """쓸 수 있는 어댑터 이름들 — 더한 것 + 이 폴더의 모듈(밑줄로 시작하는 것 · test_ · base 빼고)"""
    names = set(_REGISTRY)
    for m in pkgutil.iter_modules(__path__):
        if not m.name.startswith(("_", "test")) and m.name != "base":
            names.add(m.name)
    return sorted(names)


def load(name, args=None):
    """어댑터 이름 → 만든 어댑터. 모르는 이름 · 메서드가 모자란 어댑터는 AdapterError"""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise AdapterError("어댑터 이름이 틀림 (%r) — 소문자 · 숫자 · _" % (name,))
    args = dict(args or {})
    if name in _REGISTRY:
        obj = _REGISTRY[name](args)
    else:
        try:
            mod = importlib.import_module("%s.%s" % (__name__, name))
        except ModuleNotFoundError as e:
            if e.name == "%s.%s" % (__name__, name):
                raise AdapterError("없는 어댑터: %s (있는 것: %s)" % (name, ", ".join(available()) or "없음")) from None
            raise AdapterError("어댑터 %s 가 필요한 패키지가 없음 (%s)" % (name, e)) from None
        cls = getattr(mod, "Adapter", None)
        if cls is None:
            raise AdapterError("%s 에 Adapter 클래스가 없음" % name)
        obj = cls(args)
    missing = [m for m in REQUIRED if not callable(getattr(obj, m, None))]
    if missing:
        raise AdapterError("어댑터 %s 에 %s 가 없음" % (name, ", ".join(missing)))
    return obj
