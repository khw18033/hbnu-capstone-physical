"""이동 승인 흐름 (nav_drive, navplan/1, 2026-11-30) — 계획 → 보고 → 오버레이 → 승인 → 실행 → 감시.

자율주행은 두 기능이다 (사용자 결정 2026-11-30).
  nav_suggest  경로 권고 — 카메라만 있으면 된다. 외부 팩이 nav_stream:<소스> 에 권고 경로를 쓰고 그리기만 한다
  nav_drive    이동 실행 — capabilities 에 locomotion 이 있는 로봇에만. 이 모듈이 맡는다:
               권고(nav_stream 최근 한 건) → 짧은 move_relative 계획 → /nav/view 에 경로 오버레이 →
               사람이 토큰(DS_NAV_TOKEN)으로 승인 → 어댑터로 한 번 보냄 → 하트비트 · 정지 · 시간 초과 감시

계획 (plan)
  {plan_id, robot, source, created, expires(created+60s), pack, capability, frame_n, waypoints, image_path, confidence,
   command: {kind: move_relative, dx_m, dy_m, dyaw_deg, speed_mps, est_duration_s, clipped: [까닭…], raw: {...}},
   status: proposed | approved | executing | done | aborted | expired | rejected,
   armed, dry_run, reason, cmd_id, started, ended}
  승인은 계획마다 한 번. 만료되면 무효. armed=false(또는 예시 설정만 있을 때)면 승인돼도 명령을 보내지 않고
  「무장 해제 상태 — 명령 보내지 않음」 사건만 남긴다(dry_run).
  정지(abort)는 언제나 받는다 — 토큰 없이 · 계획 없이도. 무장한 로봇이면 어댑터 abort 를 늘 부른다.

로봇 정의 (config/robots.json, 로컬 · git 제외 / config/robots.example.json 은 읽기 전용 예시 — 명령 불가)
  {"<로봇>": {"source": "<카메라 소스>", "capabilities": ["camera", "locomotion"], "adapter": "mqtt_command",
             "adapter_args": {...}, "limits": {max_step_m, max_turn_deg, max_speed_mps, max_duration_s,
             heartbeat_timeout_s?}, "armed": false, "port"?: 10003, "name"?: {ko, en}}}

기록: 모든 사건을 state/nav_audit.jsonl (DS_HOME 기준) 과 Redis nav_events:<로봇> (XADD, data=JSON) 에 남긴다.

HTTP (데이터 서버의 소스 포트에 붙는다 — handle_http): GET /nav/view · GET /nav/plan · POST /nav/propose ·
  POST /nav/approve {plan_id, token} · POST /nav/reject {plan_id} · POST /nav/abort. Host 헤더 검사는 웹 런처와 같은
  규칙(localhost · 127.0.0.1 · ::1 · 이 기기 이름 · DS_WEB_ALLOWED_HOSTS). 정지만은 Host 와 상관없이 받는다.

표준 라이브러리만 쓴다 (redis 는 넘겨받은 연결만 쓴다).
"""
import hmac
import json
import math
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ds_resources import settings

SCHEMA = "navplan/1"
NAV_SCHEMA = "nav/1"
NAV_STREAM = "nav_stream:%s"
EVENTS_STREAM = "nav_events:%s"
EVENTS_MAXLEN = 1000
PLAN_TTL_S = 60.0
#: 권고 경로점 중 몇째까지 보고 한 걸음을 정하나 (가까운 점만 — 짧은 이동)
LOOKAHEAD = 3
#: 로봇 정의에 limits 가 없을 때 — 가장 조심스러운 값
DEFAULT_LIMITS = {"max_step_m": 0.5, "max_turn_deg": 30.0, "max_speed_mps": 0.2, "max_duration_s": 5.0,
                  "heartbeat_timeout_s": 1.0}
LIMIT_KEYS = tuple(DEFAULT_LIMITS)
#: 알려진 능력 — 모르는 이름도 받는다(확장). 이 목록은 문서 · 화면 안내용
CAPABILITIES = ("camera", "locomotion", "depth", "gps", "imu", "lidar", "arm", "audio")
STATUSES = ("proposed", "approved", "executing", "done", "aborted", "expired", "rejected")
FINAL = ("done", "aborted", "expired", "rejected")
#: 명령을 보낸 뒤 moving 이 한 번도 안 켜져도 이만큼 지나면 끝난 것으로 본다
SETTLE_S = 1.0
KST = timezone(timedelta(hours=9))
TOKEN_ENV = "DS_NAV_TOKEN"


def iso(t):
    return datetime.fromtimestamp(t, KST).isoformat(timespec="milliseconds")


class NavError(Exception):
    """HTTP 코드 · 이유 코드를 가진 거절"""

    def __init__(self, status, code, detail):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail

    def as_dict(self):
        return {"status": "error", "error": self.code, "detail": self.detail}


# ---------------------------------------------------------------- 로봇 정의
def robots_files():
    d = settings.config_dir()
    return d / "robots.json", d / "robots.example.json"


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        raise ValueError("%s 는 0 보다 큰 수여야 함 (%r)" % (what, v))
    return float(v)


def check_robot(key, body):
    """로봇 정의 한 건을 고르게 편다. 틀리면 ValueError (어느 칸인지 적는다)"""
    if not isinstance(body, dict):
        raise ValueError("%s: 사전이어야 함" % key)
    src = body.get("source")
    if not isinstance(src, str) or not src:
        raise ValueError("%s.source: 카메라 소스 이름이 필요함" % key)
    caps = body.get("capabilities", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) and c for c in caps):
        raise ValueError("%s.capabilities: 글자 목록이어야 함 (예 %s)" % (key, list(CAPABILITIES[:2])))
    armed = body.get("armed", False)
    if not isinstance(armed, bool):
        raise ValueError("%s.armed: true | false" % key)
    lim = dict(DEFAULT_LIMITS)
    raw = body.get("limits") or {}
    if not isinstance(raw, dict):
        raise ValueError("%s.limits: 사전이어야 함" % key)
    for k, v in raw.items():
        if k not in LIMIT_KEYS:
            raise ValueError("%s.limits.%s: 모르는 칸 (있는 것: %s)" % (key, k, ", ".join(LIMIT_KEYS)))
        lim[k] = _num(v, "%s.limits.%s" % (key, k))
    adapter = body.get("adapter")
    if adapter is not None and not isinstance(adapter, str):
        raise ValueError("%s.adapter: 어댑터 이름(글자) 또는 null" % key)
    args = body.get("adapter_args") or {}
    if not isinstance(args, dict):
        raise ValueError("%s.adapter_args: 사전이어야 함" % key)
    out = dict(body, source=src, capabilities=list(caps), armed=armed, limits=lim, adapter=adapter, adapter_args=args)
    if "locomotion" in caps and not adapter:
        out["armed"] = False                       # 어댑터 없는 이동 로봇 — 보낼 길이 없다
    return out


def load_robots(path=None):
    """로봇 정의 → {robots, origin: local | example | none | given, path, readonly, error}.
    예시 파일만 있으면 읽기 전용이다 — 모든 armed 를 false 로 바꾼다(실제 명령 불가)."""
    if isinstance(path, dict):
        raw, origin, where = path, "given", None
    else:
        local, example = robots_files()
        where = Path(path) if path else (local if local.is_file() else example if example.is_file() else None)
        origin = "given" if path else ("local" if where == local else "example" if where is not None else "none")
        raw = {}
        if where is not None:
            try:
                raw = json.loads(where.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                return {"robots": {}, "origin": origin, "path": str(where), "readonly": True,
                        "error": "로봇 정의를 못 읽음 (%s)" % e}
    robots, errors = {}, []
    for k, v in (raw or {}).items():
        if str(k).startswith("_"):                 # "_note" 같은 설명 칸
            continue
        try:
            robots[k] = check_robot(k, v)
        except ValueError as e:
            errors.append(str(e))
    readonly = origin in ("example", "none")
    if readonly:
        for r in robots.values():
            r["armed"] = False
    return {"robots": robots, "origin": origin, "path": str(where) if where else None, "readonly": readonly,
            "error": "; ".join(errors) or None}


# ---------------------------------------------------------------- 권고 → 한 걸음
def waypoints_to_command(waypoints, limits=None, lookahead=LOOKAHEAD):
    """권고 경로점(로봇 기준 x 앞 · y 왼쪽, 미터) → move_relative 한 번. limits 로 자르고 까닭을 clipped 에 적는다.
    앞의 몇 점(lookahead) 중 마지막 점을 향해 돌고 그만큼 간다. 점이 없으면 ValueError."""
    lim = dict(DEFAULT_LIMITS, **(limits or {}))
    pts = []
    for p in waypoints or []:
        if (isinstance(p, (list, tuple)) and len(p) >= 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p[:2])):
            pts.append((float(p[0]), float(p[1])))
    pts = [p for p in pts if math.hypot(*p) > 1e-6]
    if not pts:
        raise ValueError("미터 경로점이 없음 — 이 권고로는 이동 계획을 못 만든다(그리기만)")
    tx, ty = pts[min(max(1, int(lookahead)), len(pts)) - 1]
    raw = {"dx_m": tx, "dy_m": ty, "dyaw_deg": math.degrees(math.atan2(ty, tx))}
    clipped = []
    dx, dy, yaw = tx, ty, raw["dyaw_deg"]
    if abs(yaw) > lim["max_turn_deg"]:
        yaw = math.copysign(lim["max_turn_deg"], yaw)
        clipped.append("turn")
    dist = math.hypot(dx, dy)
    if dx < 0:                                     # 뒤로 가지 않는다 — 돌기만
        dx, dy, dist = 0.0, 0.0, 0.0
        clipped.append("backward")
    speed = lim["max_speed_mps"]
    cap = min(lim["max_step_m"], speed * lim["max_duration_s"] * 0.8)   # 시간 한도에 여유 20%
    if dist > cap:
        k = cap / dist
        dx, dy, dist = dx * k, dy * k, cap
        clipped.append("step" if cap == lim["max_step_m"] else "duration")
    est = dist / speed if speed > 0 else 0.0
    return {"kind": "move_relative", "dx_m": round(dx, 3), "dy_m": round(dy, 3), "dyaw_deg": round(yaw, 1),
            "speed_mps": round(speed, 3), "est_duration_s": round(est, 2), "clipped": clipped,
            "raw": {k: round(v, 3) for k, v in raw.items()}}


def _decode(v):
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else v


# ---------------------------------------------------------------- 제어기
LOCAL_CLIENTS = ("127.0.0.1", "::1", "localhost")


def is_local(who):
    """이 PC(루프백)에서 온 요청인가 — 이 PC 에서 연 승인 화면은 토큰 없이 확인 대화만으로 승인한다(사용자 결정 2026-11-30).
    다른 기기에서 온 승인은 여전히 DS_NAV_TOKEN 이 필요하다. DS_NAV_LOCAL_NO_TOKEN=0 이면 이 PC 도 토큰을 요구한다."""
    if os.environ.get("DS_NAV_LOCAL_NO_TOKEN", "1") == "0":
        return False
    w = str(who or "")
    return w in LOCAL_CLIENTS or w.startswith("127.") or w.startswith("::ffff:127.")


#: 경로를 명령으로 옮길 때 — 이미지 경로만 있는 권고(미터 경로점 없음)를 바닥에 투영하는 가정값 · 상한
ASSUMED_CAMERA = {"hfov_deg": 90.0, "height_m": 0.3, "pitch_deg": 0.0}
SUGGEST_MAX_M = 2.5
SUGGEST_MAX_STEPS = 6


def waypoints_from_image(image_path, image_size, cam=None):
    """이미지 경로(픽셀) → 로봇 기준 바닥 경로점 [x 앞, y 왼쪽] (평평한 바닥 · 핀홀 가정). 수평선 위 점은 버린다."""
    cam = dict(ASSUMED_CAMERA, **{k: v for k, v in (cam or {}).items() if not k.startswith("_")})
    image_size = image_size or cam.get("image_size")
    if not image_path or not image_size:
        return None
    w, h = float(image_size[0]), float(image_size[1])
    f = (w / 2.0) / math.tan(math.radians(cam["hfov_deg"]) / 2.0)
    cx, cy, pitch = w / 2.0, h / 2.0, math.radians(cam["pitch_deg"])
    out = []
    for u, v in image_path:
        ang = math.atan2(v - cy, f) + pitch          # 광축 아래로 내려간 각
        if ang <= math.radians(1.0):
            continue
        x = cam["height_m"] / math.tan(ang)
        y = -(u - cx) / f * math.hypot(x, cam["height_m"])
        out.append([round(x, 3), round(y, 3)])
    out.sort(key=lambda p: p[0])
    return out or None


def suggest_commands(r, nav, speed=None):
    """권고 경로를 그 로봇의 공통 프로토콜 명령으로 옮긴다 — **보내지 않는다, 보여 주기만**(자율주행 안 함, 2026-11-30).
    경로점을 차례로 「그쪽으로 돌기(turn) → 그만큼 앞으로(move)」 로 나눠, 로봇 정의의 commands 로
    (robots/mqtt_command.plan_motion) 실제 명령 이름 · 필드로 바꾼다. 로봇이 못 하는 동작이면 그 까닭을 적는다."""
    if not r or not nav:
        return None
    from ds_resources.robots import mqtt_command as mc
    try:
        args = adapter_args(r)
    except Exception as e:  # noqa: BLE001
        return {"steps": [], "error": "로봇 정의를 못 읽음 (%s)" % e}
    wps = nav.get("waypoints")
    basis = "waypoints"
    if not wps:
        wps = waypoints_from_image(nav.get("image_path"), nav.get("image_size"), (r.get("camera") or {}))
        basis = "image_path+assumed_camera"
    if not wps:
        return {"steps": [], "error": "경로점이 없다"}
    v = speed or (r.get("limits") or {}).get("max_speed_mps") or 0.15
    min_turn = float(((args.get("commands") or {}).get("turn") or {}).get("min_deg", 5.0))
    steps = []

    def emit(kind, dx, dyaw):
        try:
            for _k, name, params, _wait in mc.plan_motion(args, dx, 0.0, dyaw, v):
                steps.append({"kind": kind, "action": name, "params": params})
        except ValueError:
            pass                                  # 로봇 최소 크기보다 작은 회전 · 이동은 건너뛴다
        except mc.MotionNotSupported as e:
            steps.append({"kind": kind, "action": None, "params": {}, "error": str(e)})

    x0 = y0 = head = total = pending = 0.0
    for x, y in wps:
        if total >= SUGGEST_MAX_M or len(steps) >= SUGGEST_MAX_STEPS:
            break
        dx, dy = x - x0, y - y0
        d = math.hypot(dx, dy)
        if d < 0.05:
            continue
        d = min(d, SUGGEST_MAX_M - total)
        want = math.degrees(math.atan2(dy, dx))
        turn = (want - head + 180.0) % 360.0 - 180.0
        if abs(turn) >= min_turn:                 # 돌아야 하면 지금까지 모은 직진을 내고 돈다
            if pending:
                emit("move", pending, 0.0)
                pending = 0.0
            emit("turn", 0.0, turn)
            head = want
        pending += d                              # 같은 방향 직진은 하나로 합친다
        x0, y0, total = x, y, total + d
    if pending:
        emit("move", pending, 0.0)
    return {"robot_id": args.get("robot_id"), "protocol": args.get("protocol_name"), "basis": basis,
            "speed_mps": v, "steps": steps, "sent": False}


def adapter_args(r):
    """로봇 항목 → 어댑터에 넘길 args. 규약 참조(adapter_args.protocol: 이름)를 _protocols 로 풀고,
    armed · limits 를 합친다 — robots.build_adapter 와 같은 규칙 (2026-11-30 실기 시험에서 규약을 안 풀어
    'roles.command 가 없다' 로 멈춘 것을 고침)."""
    from ds_resources import robots as _robots
    rr = _robots._resolved(r)
    args = dict(rr.get("adapter_args") or {})
    args["armed"] = bool(r.get("armed", False))
    if r.get("limits"):
        args["limits"] = dict(r["limits"])
    return args


class NavController:
    """로봇마다 계획 하나. 서버 프로세스 안에서 한 개를 모든 소스 포트가 함께 쓴다."""

    def __init__(self, redis=None, robots=None, audit_path=None, clock=time.time, adapter_factory=None,
                 threaded=True, poll_s=0.1, log=None, ttl_s=PLAN_TTL_S):
        self.redis = redis
        self._robots_arg = robots
        self.audit_path = Path(audit_path) if audit_path else settings.ds_home() / "state" / "nav_audit.jsonl"
        self.clock = clock
        if adapter_factory is None:
            from ds_resources import robots as _robots
            adapter_factory = _robots.load
        self.adapter_factory = adapter_factory
        self.threaded = threaded
        self.poll_s = poll_s
        self.log = log or (lambda msg: None)
        self.ttl_s = float(ttl_s)
        self.lock = threading.RLock()
        self.plans = {}                            # 로봇 → 마지막 계획
        self.adapters = {}                         # 로봇 → 만든 어댑터
        self.recent = {}                           # 로봇 → 최근 사건 (화면용)
        self.monitors = {}

    # ---- 로봇
    def book(self):
        return load_robots(self._robots_arg)

    def robots_for_source(self, source, book=None):
        book = book or self.book()
        return [k for k, r in book["robots"].items() if r["source"] == source]

    def pick(self, source, robot=None, book=None):
        """(로봇 키, 정의). robot 을 주면 그 소스의 로봇이어야 한다. 그 소스에 로봇이 없으면 (None, None)"""
        book = book or self.book()
        if robot:
            r = book["robots"].get(robot)
            if r is None or (source is not None and r["source"] != source):
                raise NavError(404, "no_robot", "이 소스(%s)의 로봇이 아님: %s" % (source, robot))
            return robot, r
        keys = self.robots_for_source(source, book)
        if not keys:
            return None, None
        return keys[0], book["robots"][keys[0]]

    # ---- 기록
    def _event(self, robot, kind, plan=None, **fields):
        now = self.clock()
        rec = {"ts": iso(now), "t": round(now, 3), "robot": robot, "event": kind}
        if plan is not None:
            rec.update(plan_id=plan["plan_id"], source=plan["source"], status=plan["status"])
        rec.update({k: v for k, v in fields.items() if v is not None})
        line = json.dumps(rec, ensure_ascii=False)
        with self.lock:
            self.recent.setdefault(robot, []).append(rec)
            del self.recent[robot][:-20]
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.audit_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as e:
                self.log("nav 감사 기록을 못 씀 (%s)" % e)
        if self.redis is not None and robot:
            try:
                self.redis.xadd(EVENTS_STREAM % robot, {"data": line}, maxlen=EVENTS_MAXLEN, approximate=True)
            except Exception as e:  # noqa: BLE001 — Redis 가 없어도 파일 기록은 남았다
                self.log("nav_events 에 못 씀 (%s)" % e)
        self.log("nav %s %s %s" % (robot, kind, fields.get("detail") or ""))
        return rec

    def _set(self, plan, status, **fields):
        plan["status"] = status
        if status in FINAL:
            plan["ended"] = round(self.clock(), 3)
        plan.update({k: v for k, v in fields.items() if v is not None})
        return self._event(plan["robot"], status, plan, **fields)

    # ---- 권고
    def latest_nav(self, source):
        """nav_stream:<소스> 의 마지막 권고 (없으면 None)"""
        if self.redis is None:
            return None
        try:
            rows = self.redis.xrevrange(NAV_STREAM % source, count=1)
        except Exception:  # noqa: BLE001
            return None
        if not rows:
            return None
        _id, fields = rows[0]
        data = {_decode(k): _decode(v) for k, v in fields.items()}.get("data")
        try:
            out = json.loads(data)
        except (TypeError, ValueError):
            return None
        if isinstance(out, dict):
            out.setdefault("id", _decode(_id))
            return out
        return None

    # ---- 계획
    def _expire(self, plan):
        if plan and plan["status"] == "proposed" and self.clock() > plan["expires"]:
            self._set(plan, "expired", detail="승인 없이 %d초가 지남" % int(self.ttl_s))
        return plan

    def find(self, plan_id):
        with self.lock:
            for p in self.plans.values():
                if p["plan_id"] == plan_id:
                    return self._expire(p)
        return None

    def propose(self, source, robot=None, nav=None, who=None):
        """그 소스의 최근 권고로 계획을 만든다(nav 를 주면 그것으로). 이동 불가 로봇 · 실행 중이면 거절"""
        book = self.book()
        key, r = self.pick(source, robot, book)
        if key is None or "locomotion" not in r["capabilities"]:
            raise NavError(409, "no_locomotion", "이 소스는 이동 불가 — 경로 권고만 (locomotion 로봇이 없음)")
        nav = nav if nav is not None else self.latest_nav(source)
        if not nav:
            raise NavError(409, "no_advice", "권고 경로가 아직 없음 — nav_suggest 가 이 소스에 돌아야 함")
        try:
            cmd = waypoints_to_command(nav.get("waypoints"), r["limits"])
        except ValueError as e:
            raise NavError(409, "no_waypoints", str(e)) from None
        with self.lock:
            old = self._expire(self.plans.get(key))
            if old and old["status"] in ("approved", "executing"):
                raise NavError(409, "busy", "이전 계획이 아직 실행 중 — 끝나거나 정지한 뒤에")
            if old and old["status"] == "proposed":
                self._set(old, "rejected", detail="새 계획으로 바뀜", reason="superseded")
            now = self.clock()
            plan = {"schema": SCHEMA, "plan_id": uuid.uuid4().hex[:12], "robot": key, "source": source,
                    "created": round(now, 3), "expires": round(now + self.ttl_s, 3),
                    "pack": nav.get("pack"), "capability": nav.get("capability"), "frame_n": nav.get("frame_n"),
                    "nav_ts": nav.get("ts"), "confidence": nav.get("confidence"),
                    "waypoints": nav.get("waypoints"), "image_path": nav.get("image_path"),
                    "command": cmd, "status": "proposed", "armed": bool(r["armed"]) and not book["readonly"],
                    "dry_run": None, "cmd_id": None, "started": None, "ended": None, "reason": None}
            self.plans[key] = plan
            self._event(key, "proposed", plan, who=who, command=cmd)
            if plan["armed"]:
                try:
                    self._adapter(key, r)      # 미리 연결 — 승인 때 첫 하트비트를 이미 받아 두게 (2026-11-30 실기 시험)
                except Exception as e:  # noqa: BLE001 — 실행 때 다시 시도하고 그때 까닭을 남긴다
                    self.log("nav %s 어댑터 미리 연결 실패: %s" % (key, e))
            return dict(plan)

    def approve(self, plan_id, token, who=None):
        want = os.environ.get(TOKEN_ENV) or ""
        local = is_local(who)
        if not want and not local:
            raise NavError(403, "no_token_configured", "승인 불가 — 서버에 %s 가 없음 (이 PC 밖에서 승인하려면 필요)" % TOKEN_ENV)
        with self.lock:
            plan = self.find(plan_id)
            if plan is None:
                raise NavError(404, "no_plan", "없는 계획: %s" % plan_id)
            # 앞뒤 공백은 무시한다 — 복사 · 붙여넣기에 공백이 섞여 실기 시험에서 세 번 거절됐다 (2026-11-30)
            if not local and not hmac.compare_digest(str(token or "").strip().encode("utf-8"), want.strip().encode("utf-8")):
                self._event(plan["robot"], "approve_denied", plan, who=who, detail="토큰이 틀림")
                raise NavError(403, "bad_token", "토큰이 틀림")
            if plan["status"] == "expired":
                raise NavError(410, "expired", "만료된 계획 — 새로 만드세요")
            if plan["status"] != "proposed":
                raise NavError(409, "not_proposed", "이미 %s 인 계획 — 승인은 한 번만" % plan["status"])
            book = self.book()
            r = book["robots"].get(plan["robot"])
            if r is None or "locomotion" not in r["capabilities"]:
                self._set(plan, "aborted", reason="robot_gone", detail="로봇 정의가 바뀜")
                raise NavError(409, "robot_gone", "로봇 정의가 바뀌어 이 계획을 버림")
            self._set(plan, "approved", who=who)
            armed = bool(r["armed"]) and not book["readonly"]
            if not armed:
                plan["dry_run"] = True
                self._event(plan["robot"], "disarmed_no_command", plan,
                            detail="무장 해제 상태 — 명령 보내지 않음", command=plan["command"])
                self._set(plan, "done", reason="disarmed")
                return dict(plan)
            plan["dry_run"] = False
            return dict(self._execute(plan, r))

    def _adapter(self, robot, r):
        a = self.adapters.get(robot)
        if a is None:
            a = self.adapter_factory(r["adapter"], adapter_args(r))
            self.adapters[robot] = a
        return a

    def _execute(self, plan, r):
        robot = plan["robot"]
        try:
            a = self._adapter(robot, r)
            st = a.status() or {}
        except Exception as e:  # noqa: BLE001
            self._set(plan, "aborted", reason="adapter_error", detail="어댑터를 못 씀 (%s)" % e)
            return plan
        hb = st.get("last_heartbeat_s")
        # 여기서 기다리지 않는다 — 승인은 lock 안에서 돌아, 기다리는 동안 「정지」가 막히면 정지 뒤에 움직일 수 있다.
        # 대신 계획을 만들 때 어댑터를 미리 연결해 하트비트를 모아 둔다(propose). 아직 없으면 다시 승인하게 안내.
        if not st.get("connected") or hb is None or hb > r["limits"]["heartbeat_timeout_s"]:
            first = hb is None and st.get("broker_connected")
            self._set(plan, "aborted", reason="not_ready",
                      detail=("로봇 첫 하트비트를 아직 못 받음 — 몇 초 뒤 계획을 다시 만들어 승인하세요 (명령 보내지 않음)"
                              if first else
                              "로봇 연결 · 하트비트가 없음 — 명령 보내지 않음 (%s)" % json.dumps(st, ensure_ascii=False)))
            return plan
        c = plan["command"]
        try:
            cmd_id = a.move_relative(c["dx_m"], c["dy_m"], c["dyaw_deg"], c["speed_mps"])
        except Exception as e:  # noqa: BLE001
            self._safe_abort(a)
            self._set(plan, "aborted", reason="adapter_error", detail="명령을 못 보냄 (%s)" % e)
            return plan
        plan["started"] = round(self.clock(), 3)
        plan["_seen_moving"] = False
        self._set(plan, "executing", cmd_id=str(cmd_id) if cmd_id is not None else None, command=c)
        if self.threaded:
            t = threading.Thread(target=self._watch, args=(robot, plan["plan_id"]), daemon=True,
                                 name="nav-watch-%s" % robot)
            self.monitors[robot] = t
            t.start()
        return plan

    def _safe_abort(self, a):
        try:
            a.abort()
            return None
        except Exception as e:  # noqa: BLE001
            return str(e)

    def _watch(self, robot, plan_id):
        while True:
            time.sleep(self.poll_s)
            with self.lock:
                p = self.plans.get(robot)
                if p is None or p["plan_id"] != plan_id or p["status"] != "executing":
                    return
            self.tick(robot)

    def tick(self, robot):
        """감시 한 번 — 하트비트 끊김 · 연결 끊김 · 시간 초과 · 어댑터 오류면 abort, 움직임이 끝나면 done"""
        with self.lock:
            p = self.plans.get(robot)
            if p is None or p["status"] != "executing":
                return p
            r = self.book()["robots"].get(robot) or {"limits": dict(DEFAULT_LIMITS)}
            lim = r["limits"]
            a = self.adapters.get(robot)
            elapsed = self.clock() - p["started"]
            why = None
            try:
                st = a.status() or {}
            except Exception as e:  # noqa: BLE001
                st, why = {}, ("adapter_error", "상태를 못 읽음 (%s)" % e)
            hb = st.get("last_heartbeat_s")
            if why is None and not st.get("connected"):
                why = ("disconnected", "로봇 연결이 끊김")
            if why is None and (hb is None or hb > lim["heartbeat_timeout_s"]):
                why = ("heartbeat_lost", "하트비트가 %s초 끊김" % (None if hb is None else round(hb, 2)))
            if why is None and st.get("error"):
                why = ("robot_error", "로봇 오류: %s" % st["error"])
            if why is None and elapsed > lim["max_duration_s"]:
                why = ("timeout", "최대 시간 %.1f초를 넘김" % lim["max_duration_s"])
            if why is not None:
                err = self._safe_abort(a) if a is not None else None
                self._set(p, "aborted", reason=why[0], detail=why[1], abort_error=err)
                return p
            if st.get("moving"):
                p["_seen_moving"] = True
            elif p.get("_seen_moving") or elapsed > SETTLE_S:
                self._set(p, "done", reason="arrived", detail="%.1f초 동안 움직이고 멈춤" % elapsed)
            return p

    def reject(self, plan_id, who=None):
        with self.lock:
            p = self.find(plan_id)
            if p is None:
                raise NavError(404, "no_plan", "없는 계획: %s" % plan_id)
            if p["status"] != "proposed":
                raise NavError(409, "not_proposed", "이미 %s 인 계획" % p["status"])
            self._set(p, "rejected", reason="rejected", who=who)
            return dict(p)

    def abort(self, source=None, robot=None, who=None, reason="stop_button"):
        """정지 — 언제나 받는다. 지금 계획을 끝내고, 무장한 로봇이면 어댑터 abort 를 늘 부른다(계획이 없어도)."""
        book = self.book()
        if robot:
            keys = [robot] if robot in book["robots"] or robot in self.plans else []
        else:
            keys = self.robots_for_source(source, book) if source else list(book["robots"])
        out = []
        with self.lock:
            for key in keys:
                r = book["robots"].get(key) or {}
                p = self.plans.get(key)
                sent, err = False, None
                armed = bool(r.get("armed")) and not book["readonly"]
                if armed or key in self.adapters:
                    try:
                        a = self._adapter(key, r) if r else self.adapters.get(key)
                        err = self._safe_abort(a)
                        sent = err is None
                    except Exception as e:  # noqa: BLE001
                        err = str(e)
                if p is not None and p["status"] not in FINAL:
                    self._set(p, "aborted", reason=reason, who=who, abort_sent=sent, abort_error=err)
                else:
                    self._event(key, "stop", None, who=who, abort_sent=sent, abort_error=err,
                                detail="정지 (계획 없음)")
                out.append({"robot": key, "abort_sent": sent, "abort_error": err,
                            "plan": p["plan_id"] if p else None})
        return {"status": "ok", "stopped": out}

    def shutdown(self):
        """서버를 끌 때 — 끝나지 않은 계획을 멈추고 어댑터를 닫는다"""
        with self.lock:
            live = [k for k, p in self.plans.items() if p["status"] not in FINAL]
        for k in live:
            self.abort(robot=k, reason="server_stop", who="server")
        for a in list(self.adapters.values()):
            close = getattr(a, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    # ---- 화면
    def public(self, plan):
        if not plan:
            return None
        out = {k: v for k, v in plan.items() if not k.startswith("_")}
        if plan["status"] == "proposed":
            out["expires_in_s"] = max(0.0, round(plan["expires"] - self.clock(), 1))
        return out

    def view(self, source, robot=None, who=None):
        """GET /nav/plan — 화면이 1초마다 읽는 한 장"""
        book = self.book()
        try:
            key, r = self.pick(source, robot, book)
        except NavError:
            key, r = None, None
        with self.lock:
            plan = self._expire(self.plans.get(key)) if key else None
            events = list(self.recent.get(key, []))[-8:] if key else []
        nav = self.latest_nav(source)
        if nav is not None:
            nav = {k: nav.get(k) for k in ("ts", "frame_n", "pack", "capability", "advisory", "waypoints",
                                           "image_path", "confidence", "note", "image_size", "drivable_mask_png_b64")}
        loco = bool(r) and "locomotion" in r["capabilities"]
        cmds = suggest_commands(r, nav) if (r and loco and nav) else None
        rd = None
        if r:
            rd = {"name": r.get("name"), "capabilities": r["capabilities"], "adapter": r["adapter"],
                  "armed": bool(r["armed"]) and not book["readonly"], "limits": r["limits"]}
        return {"schema": SCHEMA, "source": source, "robot": key, "robots": self.robots_for_source(source, book),
                "robot_def": rd, "locomotion": loco, "token_set": bool(os.environ.get(TOKEN_ENV)) or is_local(who),
                "token_required": not is_local(who),
                "config": {"origin": book["origin"], "readonly": book["readonly"], "error": book["error"]},
                "plan": self.public(plan), "nav": nav, "events": events, "commands": cmds, "now": round(self.clock(), 3),
                "ttl_s": self.ttl_s}


# ---------------------------------------------------------------- HTTP (데이터 서버가 부른다)
def host_ok(host_header):
    """웹 런처와 같은 Host 규칙"""
    from ds_resources.weblauncher.server import allowed_hosts, host_of
    return host_of(host_header) in allowed_hosts()


def _body(body):
    if not body:
        return {}
    try:
        obj = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise NavError(400, "bad_json", "JSON 이 아님") from None
    if not isinstance(obj, dict):
        raise NavError(400, "bad_json", "JSON 객체여야 함")
    return obj


def handle_http(ctl, method, path, source, query, body, headers, client=None):
    """/nav/* 한 요청 → (HTTP 코드, 사전 | (바이트, Content-Type)). ctl 이 None 이면 503"""
    from urllib.parse import parse_qs
    q = parse_qs(query or "")
    robot = (q.get("robot") or [None])[0] or None
    if path == "/nav/abort" and method == "POST":           # 정지는 Host · 토큰 · 본문과 상관없이 받는다
        if ctl is None:
            return 503, {"status": "error", "error": "nav_off", "detail": "이동 승인 흐름이 꺼져 있음"}
        try:
            obj = json.loads(body.decode("utf-8")) if body else {}
            robot = robot or (obj.get("robot") if isinstance(obj, dict) else None)
        except (UnicodeDecodeError, ValueError):
            pass
        return 200, ctl.abort(source=source, robot=robot, who=client)
    if not host_ok(headers.get("Host")):
        return 403, {"status": "error", "error": "bad_host",
                     "detail": "이 이름(%s)으로는 받지 않습니다 — localhost · 127.0.0.1 · 이 기기 이름으로 열거나 "
                               "DS_WEB_ALLOWED_HOSTS 에 넣으세요." % (headers.get("Host") or "Host 없음")}
    if ctl is None:
        return 503, {"status": "error", "error": "nav_off", "detail": "이동 승인 흐름이 꺼져 있음"}
    try:
        if method == "GET" and path == "/nav/view":
            return 200, (VIEW_HTML.replace("__SRC__", json.dumps(source)).encode("utf-8"), "text/html; charset=utf-8")
        if method == "GET" and path == "/nav/plan":
            return 200, ctl.view(source, robot, who=client)
        if method != "POST":
            return 404, {"status": "error", "error": "no_path", "detail": "없는 주소"}
        ctype = (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":                     # 다른 웹페이지가 form 으로 보내는 것을 막는다
            return 415, {"status": "error", "error": "json_only", "detail": "Content-Type: application/json 으로 보내야 함"}
        obj = _body(body)
        robot = robot or obj.get("robot")
        if path == "/nav/propose":
            nav = obj.get("nav")
            if nav is not None and not isinstance(nav, dict):
                raise NavError(400, "bad_nav", "nav 는 nav/1 객체")
            return 200, {"status": "ok", "plan": ctl.public(ctl.propose(source, robot, nav, who=client))}
        if path == "/nav/approve":
            return 200, {"status": "ok", "plan": ctl.public(ctl.approve(str(obj.get("plan_id") or ""),
                                                                        obj.get("token"), who=client))}
        if path == "/nav/reject":
            return 200, {"status": "ok", "plan": ctl.public(ctl.reject(str(obj.get("plan_id") or ""), who=client))}
        return 404, {"status": "error", "error": "no_path", "detail": "없는 주소"}
    except NavError as e:
        return e.status, e.as_dict()


# ---------------------------------------------------------------- 웹 화면 (/nav/view)
VIEW_HTML = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>이동 승인</title>
<style>
:root{--ok:#1E7B34;--okbg:#E8F5E9;--warn:#9A5B00;--warnbg:#FFF4E0;--err:#B3261E;--errbg:#FDECEA;
--info:#1F5FBF;--infobg:#E8F0FE;--dim:#6B6B6B;--line:#D0D0D0;--text:#1F1F1F;--paper:#FFFFFF;--card:#F7F8FA}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--text);font:14px/1.5 "Malgun Gothic","Segoe UI",system-ui,sans-serif}
header{display:flex;align-items:center;gap:16px;padding:8px 16px;border-bottom:1px solid var(--line)}
h1{font-size:16px;margin:0;font-weight:700}
.sub{color:var(--dim)}
.sp{flex:1}
.lang button{height:28px;padding:0 8px;border:1px solid var(--line);background:var(--paper);border-radius:4px;cursor:pointer}
.lang button.on{background:var(--infobg);border-color:var(--info);color:var(--info);font-weight:700}
main{display:grid;grid-template-columns:minmax(0,1fr) 384px;gap:16px;padding:16px}
@media (max-width:900px){main{grid-template-columns:1fr}body{padding-bottom:80px}
.btn.stop{position:fixed;left:16px;right:16px;bottom:8px;z-index:5;box-shadow:0 2px 8px rgba(0,0,0,.3)}}
.view{align-self:start;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px;min-height:240px}
canvas{width:100%;height:auto;display:block;border-radius:4px;background:#ECEEF1}
.cap{color:var(--dim);font-size:12px;margin-top:8px}
.panel{display:flex;flex-direction:column;gap:8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 16px}
.card h2{font-size:13px;margin:0 0 8px;font-weight:700}
.chip{display:inline-flex;align-items:center;gap:4px;padding:0 8px;height:24px;border-radius:12px;font-weight:700;font-size:13px}
.ok{color:var(--ok);background:var(--okbg)} .warn{color:var(--warn);background:var(--warnbg)}
.err{color:var(--err);background:var(--errbg)} .info{color:var(--info);background:var(--infobg)} .dimc{color:var(--dim);background:#ECEEF1}
.banner{padding:8px 16px;border-radius:8px;font-weight:700}
.cmds{margin:4px 0 0;padding-left:22px;font:13px/1.7 Consolas,monospace}.cmds .er{color:#B3261E}
dl{display:grid;grid-template-columns:auto 1fr;gap:0 16px;margin:0}
dt{color:var(--dim)} dd{margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.big{font-size:18px;font-weight:700}
.btns{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.btn{height:48px;border-radius:8px;border:1px solid var(--line);background:var(--paper);font:inherit;font-size:16px;font-weight:700;cursor:pointer}
.btn:disabled{opacity:.45;cursor:not-allowed}
.btn.go{background:var(--ok);border-color:var(--ok);color:#fff}
.btn.plan{background:var(--info);border-color:var(--info);color:#fff;grid-column:1/3}
.btn.stop{background:var(--err);border-color:var(--err);color:#fff;grid-column:1/3;height:56px;font-size:18px}
.ev{font-size:12px;color:var(--dim);max-height:160px;overflow:auto;margin:0;padding-left:16px}
.ev li{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.empty{color:var(--dim)}
.msg{min-height:20px;font-size:13px}
.msg:empty{display:none}
dialog{border:1px solid var(--line);border-radius:8px;padding:16px;max-width:420px;width:92vw}
dialog::backdrop{background:rgba(0,0,0,.35)}
dialog h3{margin:0 0 8px;font-size:16px}
dialog input{width:100%;height:36px;font:inherit;padding:0 8px;border:1px solid var(--line);border-radius:4px;margin:8px 0}
dialog .row{display:flex;gap:8px;justify-content:flex-end;margin-top:8px}
dialog .btn{height:40px;padding:0 16px;font-size:14px}
</style></head><body>
<header><div><h1 id="title">이동 승인</h1><div class="sub" id="subtitle"></div></div><span class="sp"></span>
<span id="robotSel"></span>
<span class="lang"><button id="lk">한국어</button> <button id="le">English</button></span></header>
<main>
<section class="view"><canvas id="cv" width="640" height="360"></canvas><div class="cap" id="cap"></div></section>
<section class="panel">
<div class="card" id="cmdCard" style="display:none"><h2 id="hCmd"></h2><ol class="cmds" id="cmds"></ol></div>
<div id="banner"></div>
<div class="card" id="planCard"><h2 id="hPlan"></h2><div id="plan"></div></div>
<div class="btns">
<button class="btn plan" id="bPropose"></button>
<button class="btn go" id="bApprove"></button>
<button class="btn" id="bReject"></button>
<button class="btn stop" id="bStop"></button>
</div>
<div class="msg" id="msg" role="status"></div>
<div class="card"><h2 id="hRobot"></h2><dl id="robot"></dl></div>
<div class="card"><h2 id="hEv"></h2><ul class="ev" id="ev"></ul></div>
</section></main>
<dialog id="dlg"><h3 id="dTitle"></h3><div id="dBody"></div>
<input id="tok" type="password" autocomplete="off" spellcheck="false">
<div class="row"><button class="btn" id="dNo"></button><button class="btn go" id="dYes"></button></div></dialog>
<script>
"use strict";
var SRC=__SRC__;
var P=new URLSearchParams(location.search);
var LANG=(P.get("lang")||(navigator.language||"ko")).slice(0,2)==="en"?"en":"ko";
var ROBOT=P.get("robot")||"";
var T={ko:{cmdh:"명령 · %r (%p)",cmdnone:"경로점 없음",titleS:"경로 권고",subS:"소스 %s · 주행 가능 영역과 권고 경로를 영상 위에 그리기만 합니다 (로봇을 움직이지 않음)",title:"이동 승인",sub:"소스 %s · 권고 경로를 보고 사람이 승인해야 짧게 움직입니다",plan:"이동 계획",robot:"로봇",ev:"최근 사건",
propose:"이 경로로 계획 만들기",approve:"✓ 승인",reject:"✕ 거절",stop:"■ 정지",
noloco:"! 이 소스는 이동 불가 — 경로 권고만",noadv:"아직 권고 경로 없음 — nav_suggest 가 이 소스에 돌아야 합니다",
noplan:"계획 없음 — 권고 경로가 맞으면 「이 경로로 계획 만들기」",nowp:"! 이 권고에는 미터 경로점이 없어 그리기만 합니다 (이동 계획 불가)",notoken:"! 승인 불가 — 서버에 DS_NAV_TOKEN 이 설정되지 않음",
example:"! 예시 설정(robots.example.json)만 있음 — 실제 명령 불가",cfgerr:"✕ 로봇 정의 오류: ",
armed:"● 무장 — 승인하면 실제로 움직입니다",disarmed:"! 무장 해제 — 승인해도 명령을 보내지 않습니다",
fwd:"앞",left:"왼쪽",right:"오른쪽",turn:"회전",speed:"속도",est:"예상 시간",exp:"만료까지",conf:"신뢰도",pack:"팩",
sec:"초",clip:"한도로 자름",clipk:{turn:"회전",step:"한 걸음",duration:"시간",backward:"뒤로 안 감"},
st:{proposed:"● 승인 대기",approved:"● 승인됨",executing:"● 이동 중",done:"✓ 끝",aborted:"✕ 정지됨",expired:"! 만료",rejected:"✕ 거절됨"},
dry:"(무장 해제 — 명령 안 보냄)",caps:"능력",adapter:"어댑터",limits:"한도",state:"상태",
dT:"정말 승인할까요?",dB:"로봇 %r 이(가) 아래처럼 한 번 움직입니다. 주변에 사람이 없는지 확인하세요.",tok:"승인 토큰 (저장하지 않음)",
yes:"승인하고 이동",no:"취소",sent:"✓ 승인함 — 명령 보냄",sentdry:"✓ 승인함 — 무장 해제라 명령 보내지 않음",
elapsed:"경과",subno:"소스 %s · 권고 경로를 그리기만 합니다 (이동 로봇 아님)",org:{local:"config/robots.json",example:"예시 (읽기 전용)",given:"코드에서 줌",none:"없음"},fail:"실패: ",stopped:"정지 보냄",noimg:"영상 없음",
cap:"초록 반투명 영역 = 주행 가능 영역 · 권고 경로 (그리기만 · 성능 보장 안 함)",none:"없음"},
en:{cmdh:"Commands · %r (%p)",cmdnone:"no waypoints",titleS:"Suggested path",subS:"Source %s · drivable area and suggested path drawn over the video only (the robot is not moved)",title:"Move approval",sub:"Source %s · a person must approve the suggested path before a short move",plan:"Move plan",robot:"Robot",ev:"Recent events",
propose:"Make a plan from this path",approve:"✓ Approve",reject:"✕ Reject",stop:"■ STOP",
noloco:"! This source cannot move — path suggestion only",noadv:"No suggested path yet — nav_suggest must run on this source",
noplan:"No plan — if the path looks right, press “Make a plan from this path”",nowp:"! This suggestion has no metric waypoints — drawing only (no move plan)",notoken:"! Cannot approve — DS_NAV_TOKEN is not set on the server",
example:"! Only the example config (robots.example.json) — no real commands",cfgerr:"✕ Robot config error: ",
armed:"● Armed — approving really moves the robot",disarmed:"! Disarmed — approving sends no command",
fwd:"Forward",left:"left",right:"right",turn:"Turn",speed:"Speed",est:"Est. time",exp:"Expires in",conf:"Confidence",pack:"Pack",
sec:"s",clip:"Clipped by limits",clipk:{turn:"turn",step:"step",duration:"time",backward:"no reversing"},
st:{proposed:"● Waiting for approval",approved:"● Approved",executing:"● Moving",done:"✓ Done",aborted:"✕ Stopped",expired:"! Expired",rejected:"✕ Rejected"},
dry:"(disarmed — no command sent)",caps:"Capabilities",adapter:"Adapter",limits:"Limits",state:"Config",
dT:"Approve this move?",dB:"Robot %r will move once as below. Make sure no one is nearby.",tok:"Approval token (not saved)",
yes:"Approve and move",no:"Cancel",sent:"✓ Approved — command sent",sentdry:"✓ Approved — disarmed, no command sent",
elapsed:"Elapsed",subno:"Source %s · suggested path drawing only (not a moving robot)",org:{local:"config/robots.json",example:"example (read-only)",given:"given in code",none:"none"},fail:"Failed: ",stopped:"Stop sent",noimg:"No video",
cap:"Translucent green = drivable area · suggested path (drawing only · no performance guarantee)",none:"none"}};
var L=T[LANG];
var cls={proposed:"info",approved:"info",executing:"warn",done:"ok",aborted:"err",expired:"warn",rejected:"dimc"};
var $=function(id){return document.getElementById(id)};
var cur=null,img=null,busy=false;var mask={src:null,ok:false,cv:null};
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}
function q(){return ROBOT?"?robot="+encodeURIComponent(ROBOT):""}
function texts(){document.title=L.title+" — "+SRC;$("title").textContent=L.title;$("subtitle").textContent=L.sub.replace("%s",SRC);
$("hPlan").textContent=L.plan;$("hRobot").textContent=L.robot;$("hEv").textContent=L.ev;$("bPropose").textContent=L.propose;
$("bApprove").textContent=L.approve;$("bReject").textContent=L.reject;$("bStop").textContent=L.stop;$("cap").textContent=L.cap;
$("lk").className=LANG==="ko"?"on":"";$("le").className=LANG==="en"?"on":"";$("dTitle").textContent=L.dT;$("tok").placeholder=L.tok;
$("dYes").textContent=L.yes;$("dNo").textContent=L.no}
function setLang(l){LANG=l;L=T[l];P.set("lang",l);history.replaceState(null,"","?"+P.toString());texts();render()}
$("lk").onclick=function(){setLang("ko")};$("le").onclick=function(){setLang("en")};
function moveText(c){if(!c)return "";var s=L.fwd+" "+c.dx_m.toFixed(2)+" m · "+(c.dy_m>=0?L.left:L.right)+" "+Math.abs(c.dy_m).toFixed(2)+" m · "+
L.turn+" "+c.dyaw_deg.toFixed(0)+"°";return s}
function render(){var v=cur;if(!v)return;var b=[];
// 경로 권고 전용 (2026-11-30 사용자 결정: 자율주행 안 함) — 실제 로봇 정의(config/robots.json)가 없으면 이동 화면 요소를 모두 숨긴다
var so=!!(v.config&&v.config.readonly)||!v.locomotion;
document.title=(so?L.titleS:L.title)+" — "+SRC;$("title").textContent=so?L.titleS:L.title;
["planCard","bStop","msg"].forEach(function(k){if($(k))$(k).style.display=so?"none":""});
["robot","ev"].forEach(function(k){if($(k)&&$(k).parentNode)$(k).parentNode.style.display=so?"none":""});
$("cap").style.display=so?"none":"";$("subtitle").style.display=so?"none":"";
$("cmdCard").style.display=so&&v.commands?"":"none";
if(so){$("banner").innerHTML="";["bPropose","bApprove","bReject"].forEach(function(k){$(k).style.display="none"});
var c=v.commands;if(c){$("hCmd").textContent=L.cmdh.replace("%r",c.robot_id||"").replace("%p",c.protocol||"");
$("cmds").innerHTML=(c.steps||[]).map(function(st){if(st.error)return '<li class="er">'+esc(st.error)+'</li>';
var ps=Object.keys(st.params||{}).map(function(k){return k+"="+st.params[k]}).join(" ");return "<li>"+esc(st.action+"  "+ps)+"</li>"}).join("")||
'<li class="er">'+esc(c.error||L.cmdnone)+'</li>'}return}
$("subtitle").textContent=(v.locomotion?L.sub:L.subno).replace("%s",SRC);
["bPropose","bApprove","bReject"].forEach(function(k){$(k).style.display=(v.locomotion&&!(v.config&&v.config.readonly))?"":"none"});
$("planCard").style.display=v.locomotion||!v.nav?"":"none";
if(v.config&&v.config.error)b.push(["err",L.cfgerr+v.config.error]);
if(!v.locomotion)b.push(["warn",L.noloco]);
else{if(v.config&&v.config.readonly)b.push(["warn",L.example]);
if(!v.token_set)b.push(["warn",L.notoken]);
b.push(v.robot_def&&v.robot_def.armed?["err",L.armed]:["info",L.disarmed])}
$("banner").innerHTML=b.map(function(x){return '<div class="banner '+x[0]+'">'+esc(x[1])+'</div>'}).join("<div style='height:8px'></div>");
var p=v.plan,h="";
if(!v.nav)h+='<div class="empty">'+esc(L.noadv)+'</div>';
if(p){var c=p.command||{};
h+='<div><span class="chip '+cls[p.status]+'">'+esc(L.st[p.status]||p.status)+'</span> '+(p.dry_run?'<span class="sub">'+esc(L.dry)+'</span>':'')+'</div>';
h+='<div class="big" style="margin:8px 0" title="'+esc(moveText(c))+'">'+esc(moveText(c))+'</div><dl>';
h+='<dt>'+L.speed+'</dt><dd>'+c.speed_mps+' m/s</dd><dt>'+L.est+'</dt><dd>'+c.est_duration_s+' '+L.sec+'</dd>';
if(p.status==="proposed")h+='<dt>'+L.exp+'</dt><dd><b>'+Math.ceil(p.expires_in_s)+' '+L.sec+'</b></dd>';
if(p.status==="executing"&&p.started)h+='<dt>'+L.elapsed+'</dt><dd><b>'+Math.max(0,v.now-p.started).toFixed(1)+' / '+(v.robot_def?v.robot_def.limits.max_duration_s:"?")+' '+L.sec+'</b></dd>';
if(c.clipped&&c.clipped.length)h+='<dt>'+L.clip+'</dt><dd>'+esc(c.clipped.map(function(k){return L.clipk[k]||k}).join(", "))+'</dd>';
if(p.confidence!=null)h+='<dt>'+L.conf+'</dt><dd>'+Number(p.confidence).toFixed(2)+'</dd>';
if(p.pack)h+='<dt>'+L.pack+'</dt><dd title="'+esc(p.pack)+'">'+esc(p.pack)+'</dd>';
if(p.detail)h+='<dt>·</dt><dd title="'+esc(p.detail)+'">'+esc(p.detail)+'</dd>';
h+='</dl>'}else if(v.locomotion&&v.nav&&v.nav.waypoints)h+='<div class="empty">'+esc(L.noplan)+'</div>';
if(v.nav&&!v.nav.waypoints&&v.locomotion&&!(p&&p.status==="executing"))h+='<div class="empty" style="margin-top:8px">'+esc(L.nowp)+'</div>';
$("plan").innerHTML=h;
var r=v.robot_def,rh="";
if(r){rh+='<dt>'+L.robot+'</dt><dd>'+esc(v.robot)+'</dd><dt>'+L.caps+'</dt><dd>'+esc(r.capabilities.join(", "))+'</dd>';
rh+='<dt>'+L.adapter+'</dt><dd>'+esc(r.adapter||L.none)+'</dd>';
var lm=r.limits;if(v.locomotion)rh+='<dt>'+L.limits+'</dt><dd title="'+esc(JSON.stringify(lm))+'">'+lm.max_step_m+' m · '+lm.max_turn_deg+'° · '+lm.max_speed_mps+' m/s · '+lm.max_duration_s+' '+L.sec+'</dd>';
rh+='<dt>'+L.state+'</dt><dd>'+esc(L.org[v.config.origin]||v.config.origin)+'</dd>'}else rh='<dd class="empty">'+esc(L.noloco)+'</dd>';
$("robot").innerHTML=rh;
if(v.robots&&v.robots.length>1){$("robotSel").innerHTML='<select id="rs" style="height:28px">'+v.robots.map(function(k){return '<option'+(k===v.robot?' selected':'')+'>'+esc(k)+'</option>'}).join("")+'</select>';
$("rs").onchange=function(){ROBOT=this.value;P.set("robot",ROBOT);history.replaceState(null,"","?"+P.toString());poll()}}
$("ev").innerHTML=(v.events||[]).slice().reverse().map(function(e){var t=(e.ts||"").slice(11,19);var s=t+" "+e.event+(e.detail?" — "+e.detail:"");return '<li title="'+esc(s)+'">'+esc(s)+'</li>'}).join("")||'<li>'+esc(L.none)+'</li>';
var can=v.locomotion&&!busy;
$("bPropose").disabled=!(can&&v.nav&&v.nav.waypoints&&!(p&&(p.status==="approved"||p.status==="executing")));
$("bApprove").disabled=!(can&&p&&p.status==="proposed"&&v.token_set);
$("bReject").disabled=!(can&&p&&p.status==="proposed");
$("bStop").disabled=false;
draw()}
function draw(){var cv=$("cv"),g=cv.getContext("2d");
if(img){if(cv.width!==img.naturalWidth||cv.height!==img.naturalHeight){cv.width=img.naturalWidth;cv.height=img.naturalHeight}g.drawImage(img,0,0)}
else{g.fillStyle="#ECEEF1";g.fillRect(0,0,cv.width,cv.height);g.fillStyle="#6B6B6B";g.font="16px sans-serif";g.fillText(L.noimg,16,32)}
var v=cur;if(!v)return;
// 주행 가능 영역을 분할(segmentation) 모양의 반투명 영역으로 그린다 (사용자 결정 2026-11-30 — 선 대신 길 위 영역)
var mb=v.nav&&v.nav.drivable_mask_png_b64;
if(mb){if(mask.src!==mb){mask.src=mb;mask.ok=false;var mi=new Image();mi.onload=function(){var oc=document.createElement("canvas");
oc.width=mi.naturalWidth;oc.height=mi.naturalHeight;var og=oc.getContext("2d");og.drawImage(mi,0,0);var d=og.getImageData(0,0,oc.width,oc.height),a=d.data;
for(var i=0;i<a.length;i+=4){var on=a[i]>127;a[i]=30;a[i+1]=160;a[i+2]=70;a[i+3]=on?110:0}og.putImageData(d,0,0);mask.cv=oc;mask.ok=true;draw()};
mi.src="data:image/png;base64,"+mb}
if(mask.ok){g.save();g.imageSmoothingEnabled=true;g.drawImage(mask.cv,0,0,cv.width,cv.height);g.restore()}}
var path=(v.plan&&v.plan.image_path)||(v.nav&&v.nav.image_path);if(!path||!path.length)return;
var sz=v.nav&&v.nav.image_size,sx=1,sy=1;if(sz&&sz[0]&&img){sx=cv.width/sz[0];sy=cv.height/sz[1]}
var lw=Math.max(3,cv.width/160);g.lineJoin="round";g.lineCap="round";
if(!mb&&path.length>1){// 마스크가 없는 팩(CityWalker 등): 경로점을 따라 로봇 폭만큼의 반투명 띠 — 멀수록 좁게
var ys=path.map(function(p){return p[1]*sy}),top=Math.min.apply(null,ys),bot=cv.height,L1=[],R1=[];
path.forEach(function(p){var x=p[0]*sx,y=p[1]*sy,t=Math.max(0.08,(y-top+cv.height*0.04)/(bot-top+cv.height*0.04)),hw=cv.width*0.16*t;L1.push([x-hw,y]);R1.push([x+hw,y])});
g.beginPath();L1.forEach(function(q,i){i?g.lineTo(q[0],q[1]):g.moveTo(q[0],q[1])});R1.reverse().forEach(function(q){g.lineTo(q[0],q[1])});g.closePath();
g.fillStyle="rgba(30,160,70,.38)";g.fill();g.lineWidth=2;g.strokeStyle="rgba(255,255,255,.75)";g.stroke()}
if(v.plan){var k=Math.min(3,path.length)-1,pt=path[k];g.beginPath();g.arc(pt[0]*sx,pt[1]*sy,lw*2.4,0,7);
g.fillStyle=v.plan.status==="aborted"?"#B3261E":"#1E7B34";g.fill();g.lineWidth=3;g.strokeStyle="#fff";g.stroke()}}
function frame(){fetch("/frame?wait=0",{cache:"no-store"}).then(function(r){return r.status===200?r.blob():null}).then(function(b){
if(!b)return;var u=URL.createObjectURL(b),im=new Image();im.onload=function(){if(img&&img._u)URL.revokeObjectURL(img._u);im._u=u;img=im;draw()};im.src=u}).catch(function(){})}
function poll(){fetch("/nav/plan"+q(),{cache:"no-store"}).then(function(r){return r.json()}).then(function(j){cur=j;render()}).catch(function(e){$("msg").textContent=L.fail+e})}
function post(path,obj){return fetch(path+q(),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(obj||{})}).then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.detail||r.status);return j})})}
function act(path,obj,ok){busy=true;render();return post(path,obj).then(function(j){var pl=j.plan||{};
$("msg").textContent=ok!==null?ok:(pl.dry_run?L.sentdry:pl.status==="aborted"?(L.st.aborted+" — "+(pl.detail||"")):L.sent);return j}).catch(function(e){$("msg").textContent=L.fail+e.message}).then(function(){busy=false;poll()})}
$("bPropose").onclick=function(){act("/nav/propose",{},"")};
$("bReject").onclick=function(){if(cur&&cur.plan)act("/nav/reject",{plan_id:cur.plan.plan_id},"")};
$("bStop").onclick=function(){fetch("/nav/abort"+q(),{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}).then(function(){$("msg").textContent=L.stopped;poll()}).catch(function(e){$("msg").textContent=L.fail+e})};
$("bApprove").onclick=function(){if(!cur||!cur.plan)return;var c=cur.plan.command;
$("dBody").innerHTML='<p>'+esc(L.dB.replace("%r",cur.robot))+'</p><p class="big">'+esc(moveText(c))+'</p><p>'+L.speed+' '+c.speed_mps+' m/s · '+L.est+' '+c.est_duration_s+' '+L.sec+'</p>'+
(cur.robot_def&&cur.robot_def.armed?'<p class="banner err">'+esc(L.armed)+'</p>':'<p class="banner info">'+esc(L.disarmed)+'</p>');
$("tok").value="";$("tok").style.display=(cur&&cur.token_required===false)?"none":"";$("dlg").showModal();if($("tok").style.display!=="none")$("tok").focus()};
$("dNo").onclick=function(){$("tok").value="";$("dlg").close()};
$("dYes").onclick=function(){var t=$("tok").value;$("tok").value="";$("dlg").close();if(cur&&cur.plan)act("/nav/approve",{plan_id:cur.plan.plan_id,token:t},null)};
texts();poll();frame();setInterval(poll,1000);setInterval(frame,1000);
</script></body></html>
"""


# ---------------------------------------------------------------- 명령행
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ds_resources.nav", description="이동 승인 흐름 — 로봇 정의 보기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("robots", help="로봇 정의를 JSON 으로 (런처가 읽는다)")
    a = ap.parse_args(argv)
    if a.cmd == "robots":
        book = load_robots()
        print(json.dumps({"schema": "robots/1", "origin": book["origin"], "readonly": book["readonly"],
                          "error": book["error"],
                          "robots": [{"robot": k, "source": r["source"], "capabilities": r["capabilities"],
                                      "locomotion": "locomotion" in r["capabilities"], "armed": r["armed"],
                                      "adapter": r["adapter"], "port": r.get("port")}
                                     for k, r in book["robots"].items()]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
