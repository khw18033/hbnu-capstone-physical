"""서버 부하 단계 (pressure.py) · 오케스트레이터 다시 배치 (controller.replan_for_pressure)"""
import json

from ds_resources import pressure as pr


def test_judge_forecast_levels():
    t0 = 1000.0
    flat = [{"t": t0 + i * 5, "ram_mb": 8000, "gpu_mb": 3000, "cpu_pct": 30} for i in range(20)]
    assert pr.judge(flat)[0] == 0
    # 메모리가 분당 1.5 GB 씩 줄어든다 — 지금은 5 GB 넘게 남아도 2분 뒤 3 GB 아래 → 주의
    fall = [{"t": t0 + i * 5, "ram_mb": 7000 - 25 * i * 5, "gpu_mb": 3000, "cpu_pct": 30} for i in range(13)]
    lv, why, pred = pr.judge(fall)
    assert lv in (1, 2) and "2분 뒤" in why and pred["ram_mb"] < 3000
    assert pr.judge([{"t": t0, "ram_mb": 1000, "gpu_mb": 3000}])[0] == 3                 # 지금 위험
    step = [{"t": t0 + i * 5, "ram_mb": 13000 if i < 6 else 7000, "gpu_mb": 3000, "cpu_pct": 30} for i in range(20)]
    assert pr.judge(step)[0] == 0                                                        # 모델 올림 계단은 추세가 아니다
    hot = [{"t": t0 + i * 5, "ram_mb": 8000, "gpu_mb": 3000, "cpu_pct": 97} for i in range(15)]
    assert pr.judge(hot)[0] == 2
    steady_low = [{"t": t0 + i * 5, "ram_mb": 6000, "gpu_mb": 247, "cpu_pct": 30} for i in range(20)]
    assert pr.judge(steady_low)[0] == 0                                                  # 적지만 그대로인 GPU 여유는 평상
    busy = [{"t": t0 + i * 5, "ram_mb": 8000, "gpu_mb": 3000, "cpu_pct": 30, "gpu_pct": 98} for i in range(15)]
    assert pr.judge(busy)[0] == 2 and "GPU 사용률" in pr.judge(busy)[1]
    short_hot = [{"t": t0 + i * 5, "ram_mb": 8000, "gpu_mb": 3000, "cpu_pct": 97} for i in range(3)]
    assert pr.judge(short_hot)[0] == 0                                                   # 잠깐 튄 CPU 는 무시


def test_hysteresis_up_fast_down_slow():
    p = pr.Pressure(clock=lambda: 0)
    t = 0.0
    for _ in range(12):                                     # 평소
        assert p.add(8000, 3000, 30, t=t) is None
        t += 5
    ch = None
    for i in range(6):                                      # GPU 여유가 빠르게 준다
        ch = p.add(8000, 2500 - 400 * i, 30, t=t) or ch
        t += 5
    assert ch and p.level >= 1
    top = p.level
    for _ in range(int(pr.DOWN_S / 5) - 2):                 # 회복해도 5분은 그대로
        p.add(8000, 3000, 30, t=t)
        t += 5
    assert p.level == top
    for _ in range(4):
        p.add(8000, 3000, 30, t=t)
        t += 5
    assert p.level == top - 1                               # 한 단계씩


def test_merge_limits_tightens_only():
    base = {"wsl": {"headroom_cpu": 0.5, "gpu_budget": 0.4}, "pi6": {"temp_max": 70}}
    m = pr.merge_limits(base, 2, "wsl")
    assert m["wsl"]["headroom_cpu"] == 0.5 and m["wsl"]["gpu_budget"] == 0.4 and m["wsl"]["headroom_mem"] == 0.30
    assert m["pi6"] == {"temp_max": 70}
    assert pr.merge_limits(None, 0, "wsl") is None
    assert pr.merge_limits(None, 1, "wsl") == {"wsl": pr.LIMITS[1]}


def test_read_write_and_signature():
    class R:
        def __init__(self):
            self.kv = {}

        def set(self, k, v, ex=None):
            self.kv[k] = v

        def get(self, k):
            return self.kv.get(k)
    r = R()
    assert pr.read(r)["level"] == 0
    pr.write(r, {"level": 2, "name": "경고", "why": "x"})
    assert pr.read(r)["level"] == 2
    a = {"cpu_units": [{"task": "slice", "node": "wsl"}], "gpu_units": [{"unit": "gpu:yoloe", "node": "wsl", "fps_cap": {"c": 10}}]}
    b = {"cpu_units": [{"task": "slice", "node": "pi6"}], "gpu_units": [{"unit": "gpu:yoloe", "node": "wsl", "fps_cap": {"c": 6}}]}
    lines = pr.moved(a, b)
    assert "slice: wsl → pi6" in lines and any("fps" in x and "c 6.0" in x for x in lines)
    assert pr.moved(a, a) == []


def test_controller_moves_cpu_stage_to_pi_under_pressure(tmp_path):
    from ds_resources import test_controller as tc
    k, r, c = tc.make(tmp_path)
    k.cluster, k.cpu_ex = tc.Nodes(), tc.FakeCpu()
    snap = k.local_node_snapshot

    def fixed():
        n = snap()
        n.update(cpu_alloc_m=16000.0, cpu_now_m=1000.0, mem_alloc_mb=16000.0, mem_now_mb=4000.0)
        return n
    k.local_node_snapshot = fixed
    spec = {"probe": {"cpu_m": 200, "mem_mb": 64, "roles": ["gpu", "sensor"], "image": "busybox:1.36", "command": ["sh"]}}
    rid = k.submit([], [], cpu_tasks=["probe"], task_specs=spec)
    u0 = [u for u in k.state.units().values() if u.get("kind") == "cpu" and u["status"] in ("starting", "running", "local")]
    node0 = u0[0]["node"] if u0 else None
    new, diff = k.replan_for_pressure(rid, 1, "시험")
    assert node0 == "wsl"                                   # 정상: 여유 큰 서버(한도 없음)에 놓인다
    if True:                                                # 부하 주의 → 서버에 여유 한도 → 파이로
        assert new and any("wsl → pi6" in x for x in diff)
        ev = [x for x in r.rows if x["event"] == "replanned"][-1]
        assert "서버 부하 주의" in ev["reason"]
        assert k._resubmit[new]["base_limits"] is None
        same, d2 = k.replan_for_pressure(new, 1, "시험")    # 같은 단계 — 달라질 것이 없으면 그대로
        assert same is None and d2 == []
