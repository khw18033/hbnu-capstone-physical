"""서버 부하 단계 (pressure) — 자원 지킴이(guard)가 재고, 오케스트레이터(cli run)가 배치를 다시 계산한다 (2026-12-03).

지금 값만 보지 않고 최근 2분 추세로 2분 뒤를 내다본다(직선 맞춤). 단계:

  0 정상
  1 주의   2분 뒤 메모리 < 3 GB · GPU 여유 < 1 GB(줄어드는 중일 때만), 또는 CPU · GPU 사용률 85 % 이상이 1분 넘게
           → 서버에 CPU · 메모리 여유 한도를 걸어 다시 배치 — 서버에 놓였던 CPU 단계가 소스 파이로 간다(자리가 있으면)
  2 경고   2분 뒤 메모리 < 1.5 GB · GPU 여유 < 300 MB(줄어드는 중일 때만), 또는 CPU · GPU 사용률 95 % 이상이 1분 넘게
           → 위에 더해 GPU 처리량 예산을 걸어 소스별 fps 를 같은 비율로 낮춘다 (placement gpu_budget)
  3 위험   지금 메모리 < 1.5 GB · GPU 여유 < 200 MB (guard.danger 와 같은 선)
           → 2 와 같은 배치 + 자원 지킴이가 VLM → 트윈 차례로 끈다 (예전 그대로)

GPU 메모리는 모델이 처음에 잡아 두므로 '적지만 그대로'가 평상이다 (2026-12-02 실행 기록: 20분 내내 여유 247 MB).
그래서 GPU 여유는 줄어드는 추세(GPU_FALL_MB_MIN)일 때만 단계를 올린다. fps 를 낮춰도 GPU 메모리는 줄지 않는다 —
fps 낮춤(gpu_budget)이 듣는 것은 GPU 사용률이다.

올라갈 때는 UP_TICKS 번 이어지면 바로, 내려갈 때는 DOWN_S 초 동안 낮은 단계가 이어져야 한 단계씩 — 오락가락 막기.
배치를 다시 하면 GPU 모델을 다시 올리는 몇 초가 끊기므로, 오케스트레이터는 배치표가 실제로 달라질 때만,
그리고 REPLAN_GAP_S 초에 한 번까지만 다시 배치한다 (위험으로 오를 때는 기다리지 않는다).

Redis 키 ds_pressure (JSON, 2분 뒤 사라짐 — 지킴이가 꺼지면 오케스트레이터는 정상으로 본다).
"""
from __future__ import annotations

import json
import time
from collections import deque

KEY = "ds_pressure"
WINDOW_S = 120.0
AHEAD_S = 120.0
UP_TICKS = 2
DOWN_S = 300.0
REPLAN_GAP_S = 180.0
CPU_HOLD_S = 60.0
NAMES = {0: "정상", 1: "주의", 2: "경고", 3: "위험"}
# 단계별 선 (MB, %)
RAM_WARN, RAM_ALERT, RAM_DANGER = 3000, 1500, 1500
GPU_WARN, GPU_ALERT, GPU_DANGER = 1000, 300, 200
CPU_WARN, CPU_ALERT = 85.0, 95.0
GPU_FALL_MB_MIN = 100.0      # GPU 여유가 분당 이만큼 넘게 줄어야 줄어드는 중으로 본다
RAM_FALL_MB_MIN = 200.0      # 메모리도 — 최근 RECENT_S 초에 분당 이만큼 넘게 줄고 있어야 2분 뒤 예상을 믿는다
RECENT_S = 30.0              # (모델을 올릴 때 한 번 뚝 떨어지고 멈추는 계단을 '새는 추세'로 잇지 않게, 2026-12-02 기록)
# 단계별로 서버(data_stream 기기)에 거는 한도 — placement.limit_of 의 이름
LIMITS = {1: {"headroom_cpu": 0.35, "headroom_mem": 0.25},
          2: {"headroom_cpu": 0.45, "headroom_mem": 0.30, "gpu_budget": 0.6},
          3: {"headroom_cpu": 0.45, "headroom_mem": 0.30, "gpu_budget": 0.5}}


def cpu_times():
    """/proc/stat 첫 줄 → (바쁨, 전체) jiffies"""
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            v = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle = v[3] + (v[4] if len(v) > 4 else 0)
    return sum(v) - idle, sum(v)


def slope_forecast(ts, vs, ahead=AHEAD_S):
    """(시각, 값) 직선 맞춤 → ahead 초 뒤 값. 점이 3개 미만이거나 시간 폭이 30초 미만이면 마지막 값"""
    pts = [(t, v) for t, v in zip(ts, vs) if v is not None]
    if not pts:
        return None
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 30:
        return pts[-1][1]
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mv = sum(v for _, v in pts) / n
    den = sum((t - mt) ** 2 for t, _ in pts)
    k = sum((t - mt) * (v - mv) for t, v in pts) / den if den else 0.0
    return pts[-1][1] + k * ahead


def gpu_util():
    """nvidia-smi GPU 사용률 % (없으면 None)"""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3).stdout
        return float(out.split()[0])
    except Exception:  # noqa: BLE001
        return None


def judge(samples, now=None):
    """samples: [{t, ram_mb, gpu_mb, cpu_pct, gpu_pct}] (오래된 것부터) → (단계, 까닭 글, 내다본 값)"""
    if not samples:
        return 0, "", {}
    now = samples[-1]["t"] if now is None else now
    s = [x for x in samples if now - x["t"] <= WINDOW_S]
    last = s[-1]
    ts = [x["t"] for x in s]
    ram_f = slope_forecast(ts, [x.get("ram_mb") for x in s])
    gpu_f = slope_forecast(ts, [x.get("gpu_mb") for x in s])
    pred = {"ram_mb": None if ram_f is None else round(ram_f), "gpu_mb": None if gpu_f is None else round(gpu_f)}

    def held(th, key="cpu_pct"):        # 사용률이 th 이상으로 CPU_HOLD_S 넘게 이어졌나
        hot = [x for x in s if now - x["t"] <= CPU_HOLD_S and x.get(key) is not None]
        return len(hot) >= 2 and hot[-1]["t"] - hot[0]["t"] >= CPU_HOLD_S * 0.8 and \
            all(x[key] >= th for x in hot)
    def falling(key, rate):          # 최근 RECENT_S 초 동안 분당 rate 넘게 줄고 있나
        pts = [(x["t"], x[key]) for x in s if x.get(key) is not None and now - x["t"] <= RECENT_S + 1]
        if len(pts) < 3 or pts[-1][0] - pts[0][0] < RECENT_S * 0.6:
            return False
        k = (slope_forecast([t for t, _ in pts], [v for _, v in pts], 60.0) or 0) - pts[-1][1]
        return -k > rate
    if not falling("gpu_mb", GPU_FALL_MB_MIN):
        gpu_f = None                     # 그대로이거나 늘어나는 GPU 여유는 평상 (모델이 미리 잡아 둔 몫)
        pred["gpu_mb"] = None
    if not falling("ram_mb", RAM_FALL_MB_MIN):
        ram_f = None                     # 계단(모델 올림) 뒤 멈춘 메모리는 추세가 아니다 — 지금 값만 본다
        pred["ram_mb"] = None
    ram, gpu = last.get("ram_mb"), last.get("gpu_mb")
    if ram is not None and ram < RAM_DANGER:
        return 3, "서버 메모리 남은 %d MB" % ram, pred
    if gpu is not None and gpu < GPU_DANGER:
        return 3, "GPU 남은 %d MB" % gpu, pred
    if ram_f is not None and ram_f < RAM_ALERT:
        return 2, "서버 메모리 2분 뒤 %d MB 예상 (지금 %s)" % (ram_f, ram), pred
    if gpu_f is not None and gpu_f < GPU_ALERT:
        return 2, "GPU 여유 2분 뒤 %d MB 예상 (지금 %s)" % (gpu_f, gpu), pred
    if held(CPU_ALERT):
        return 2, "서버 CPU %.0f %% 이상 1분 넘게" % CPU_ALERT, pred
    if held(CPU_ALERT, "gpu_pct"):
        return 2, "GPU 사용률 %.0f %% 이상 1분 넘게" % CPU_ALERT, pred
    if ram_f is not None and ram_f < RAM_WARN:
        return 1, "서버 메모리 2분 뒤 %d MB 예상 (지금 %s)" % (ram_f, ram), pred
    if gpu_f is not None and gpu_f < GPU_WARN:
        return 1, "GPU 여유 2분 뒤 %d MB 예상 (지금 %s)" % (gpu_f, gpu), pred
    if held(CPU_WARN):
        return 1, "서버 CPU %.0f %% 이상 1분 넘게" % CPU_WARN, pred
    if held(CPU_WARN, "gpu_pct"):
        return 1, "GPU 사용률 %.0f %% 이상 1분 넘게" % CPU_WARN, pred
    return 0, "", pred


class Pressure:
    """샘플을 쌓고 단계를 정한다 (오르기는 빠르게, 내리기는 천천히)"""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.samples = deque()
        self.level, self.why, self.pred = 0, "", {}
        self._up = 0
        self._low_since = None
        self._cpu_prev = None

    def add(self, ram_mb, gpu_mb, cpu_pct=None, t=None, gpu_pct=None):
        t = self.clock() if t is None else t
        self.samples.append({"t": t, "ram_mb": ram_mb, "gpu_mb": gpu_mb, "cpu_pct": cpu_pct, "gpu_pct": gpu_pct})
        while self.samples and t - self.samples[0]["t"] > WINDOW_S:
            self.samples.popleft()
        raw, why, pred = judge(list(self.samples), t)
        self.pred = pred
        changed = None
        if raw > self.level:
            self._up += 1
            self._low_since = None
            if self._up >= UP_TICKS or raw == 3:
                changed, self.level, self.why, self._up = (self.level, raw), raw, why, 0
        else:
            self._up = 0
            if raw < self.level:
                if self._low_since is None:
                    self._low_since = t
                elif t - self._low_since >= DOWN_S:
                    changed, self.level = (self.level, self.level - 1), self.level - 1
                    self.why = why or "여유가 %d분 이어짐" % int(DOWN_S // 60)
                    self._low_since = t
            else:
                self._low_since = None
                if raw == self.level and why:
                    self.why = why
        return changed

    def sample_cpu(self):
        """지난 호출 뒤 CPU 사용률 % (처음은 None)"""
        now = cpu_times()
        prev, self._cpu_prev = self._cpu_prev, now
        if not now or not prev or now[1] == prev[1]:
            return None
        return round(100.0 * (now[0] - prev[0]) / (now[1] - prev[1]), 1)

    def state(self):
        return {"level": self.level, "name": NAMES[self.level], "why": self.why, "pred": self.pred,
                "ts": round(self.clock(), 1)}


def write(r, st, ttl=120):
    try:
        r.set(KEY, json.dumps(st, ensure_ascii=False), ex=ttl)
    except Exception:  # noqa: BLE001
        pass


def read(r):
    """→ {level, name, why, …} — 없거나 못 읽으면 정상"""
    try:
        raw = r.get(KEY)
        return json.loads(raw) if raw else {"level": 0, "name": NAMES[0], "why": ""}
    except Exception:  # noqa: BLE001
        return {"level": 0, "name": NAMES[0], "why": ""}


def merge_limits(base, level, node):
    """사람이 건 한도(base) 위에 그 단계의 서버 한도를 더한다 — 더 조이는 쪽이 이긴다(여유는 큰 쪽, 예산은 작은 쪽)"""
    out = {k: dict(v) for k, v in (base or {}).items()}
    add = LIMITS.get(level)
    if not add:
        return out or None
    cur = out.setdefault(node, {})
    for k, v in add.items():
        if k == "gpu_budget":
            cur[k] = min(v, cur[k]) if cur.get(k) is not None else v
        else:
            cur[k] = max(v, cur[k]) if cur.get(k) is not None else v
    return out


def signature(plan):
    """배치표에서 다시 배치할 가치가 있는 것만 — CPU 단계 자리 · GPU 묶음 자리 · fps 상한"""
    plan = plan or {}
    cpu = sorted((u.get("task") or u.get("unit") or "", u.get("node") or "") for u in plan.get("cpu_units") or [])
    gpu = sorted((u.get("unit") or "", u.get("node") or "",
                  tuple(sorted((s, round(float(f), 1)) for s, f in (u.get("fps_cap") or {}).items())))
                 for u in plan.get("gpu_units") or [])
    return {"cpu": cpu, "gpu": gpu}


def moved(old, new):
    """두 배치표 차이 → 사람이 읽을 줄들"""
    a, b = signature(old), signature(new)
    lines = []
    oc, nc = dict(a["cpu"]), dict(b["cpu"])
    for t in sorted(set(oc) | set(nc)):
        if oc.get(t) != nc.get(t):
            lines.append("%s: %s → %s" % (t, oc.get(t) or "없음", nc.get(t) or "빠짐"))
    og = {u: f for u, _, f in a["gpu"]}
    for u, _, f in b["gpu"]:
        if og.get(u) != f:
            lines.append("%s fps: %s → %s" % (u, ", ".join("%s %.1f" % x for x in og.get(u, ())) or "-",
                                              ", ".join("%s %.1f" % x for x in f)))
    return lines
