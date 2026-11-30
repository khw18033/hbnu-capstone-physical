"""이동 어댑터 공통 안전부 (robots/1, 2026-12-01).

어댑터가 무엇으로 말하든(MQTT · HTTP …) 실물에 바이트가 나가는 길은 `GuardedAdapter._transmit` 하나다.
그 안에서 armed 를 확인한다 — armed 가 True(정확히 bool True)가 아니면 PermissionError 이고, 어댑터의
전송 함수(`_wire_send`)는 부르지 않는다. go1-001 · ep-001 같은 실물 id 도, 시뮬 id 도 예외가 없다
(시뮬은 config 에서 armed: true 로 둔다 — id 이름으로 풀어 주는 길은 없다).

여기서 함께 하는 것
  * limits 자르기 (max_step_m 는 이동 벡터를 같은 비율로 · max_turn_deg · max_speed_mps)
  * 숫자 검사 (NaN · inf · 숫자 아닌 값 거절)
  * abort 는 늘 부를 수 있다 — 예외를 던지지 않는다. 단, armed 가 아니면 보낸 명령이 없으니 아무것도 보내지 않는다.
"""
import math


class GuardedAdapter:
    """이동 어댑터 기반 클래스. 하위는 `_wire_send(channel, payload)` 만 구현한다(바깥으로 내보내는 유일한 함수)."""

    def __init__(self, args):
        self.armed = args.get("armed") is True          # "yes" · 1 같은 값은 armed 가 아니다
        self.limits = dict(args.get("limits") or {})

    # ── 마지막 가드 ──
    def _transmit(self, channel, payload):
        if self.armed is not True:
            raise PermissionError("%s 는 armed 가 아니다 — 명령을 보내지 않는다 (config/robots.json 의 armed 는 "
                                  "사람이 켠다)" % getattr(self, "robot_id", "?"))
        return self._wire_send(channel, payload)

    def _wire_send(self, channel, payload):          # pragma: no cover — 하위가 구현
        raise NotImplementedError

    def require_armed(self):
        if self.armed is not True:
            raise PermissionError("%s 는 armed 가 아니다 — 실물은 config/robots.json 의 armed 를 사람이 켜야 움직인다"
                                  % getattr(self, "robot_id", "?"))

    # ── 값 검사 · 자르기 ──
    @staticmethod
    def check_numbers(*vals):
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in vals):
            raise ValueError("이동 값이 숫자가 아니다: %r" % (vals,))

    def clip_limits(self, dx, dy, dyaw, speed):
        """limits 로 자른다. speed 가 None · 0 이하면 None 을 그대로 둔다(어댑터 기본값을 쓰게)."""
        lim = self.limits
        dist = math.hypot(dx, dy)
        ms = lim.get("max_step_m")
        if ms is not None and dist > float(ms) > 0:
            k = float(ms) / dist
            dx, dy = dx * k, dy * k
        mt = lim.get("max_turn_deg")
        if mt is not None:
            dyaw = max(-float(mt), min(float(mt), dyaw))
        v = None if speed is None or speed <= 0 else float(speed)
        if v is not None and lim.get("max_speed_mps") is not None:
            v = min(v, float(lim["max_speed_mps"]))
        return dx, dy, dyaw, v
