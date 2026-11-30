"""배치 규칙 보강 (2026-11-30) — 가벼운 단계부터 · 노드당 기기 단계 상한 · 로컬 노드 신선도 · status --json 칸 ·
자율주행 두 기능 계약(nav_suggest · nav_drive)과 외부 팩 실행체(extension).

실측 근거: Pi 3(pi12 · pi13)에 기기 단계 둘(1600 m + 1200 m) → 2.9 → 1.1~1.5 fps, 79℃, throttled 0x50000.
서버 노드가 실행 30초 뒤 stale 로 빠져 서버 대안 단계가 파이로 옮겨졌다 — 원인: k3s 노드 소스는 로컬 노드를
건너뛰는데(is_local) poll_cpu 는 그 목록만 봐서 로컬 노드를 「없음」으로 판정했다."""
import json

import pytest

from ds_resources import cli
from ds_resources import controller as ctl
from ds_resources import functions as fnc
from ds_resources import placement as pl
from ds_resources.streams import REASON_CODES
from ds_resources.test_controller import AUDIT_FUNCS, AuditNodes, FakeCpu, make


def _node(name, role="robot", mem=4000.0, **kw):
    return dict({"name": name, "role": role, "ready": True, "stale": False, "source": None,
                 "cpu_alloc_m": 4000.0, "mem_alloc_mb": mem, "cpu_now_m": 0.0, "mem_now_mb": 0.0,
                 "service": {"cpu_p95_m": 0, "mem_p95_mb": 0, "active_measured": True},
                 "caps": {"arch": "arm64"}, "thermal": {}, "net": {"bw_mbps": 100}}, **kw)


def _task(name, cpu=300, mem=100, stage="device", crit="mission", roles=("robot", "small", "sensor")):
    return {"task": name, "cpu_m": cpu, "mem_mb": mem, "roles": list(roles), "placement": "any", "frame_kb": 0,
            "fps": None, "proc_ms": None, "stage": stage, "function": name.split(".")[0], "criticality": crit}


def _place(tasks, nodes, local="wsl", manual=None):
    out = {"cpu_units": [], "refused": [], "degraded": []}
    for t in sorted(tasks, key=pl.light_key):
        pl.place_cpu(t, nodes, out, local, manual=(manual or {}).get(t["task"]))
    return out


# ---------------------------------------------------------------- 1. 같은 우선순위면 가벼운 것부터
def test_light_key_orders_by_rank_then_cpu_then_mem_then_name():
    ts = [_task("a.device", 900, 100), _task("b.device", 300, 400), _task("c.device", 300, 100),
          _task("z.device", 100, 50, crit="best_effort"), _task("s.device", 2000, 900, crit="safety")]
    assert [t["task"] for t in sorted(ts, key=pl.light_key)] == ["s.device", "c.device", "b.device", "a.device",
                                                                   "z.device"]
    same = [_task("y.device"), _task("x.device")]                      # 동률은 이름순 — 되풀이 가능
    assert [t["task"] for t in sorted(same, key=pl.light_key)] == ["x.device", "y.device"]


def test_plan_puts_the_lighter_stage_first_when_only_one_fits():
    """예전(이름순)이면 무거운 a 가 자리를 잡고 가벼운 b 가 빠졌다 — 이제 가벼운 b 가 먼저 놓인다"""
    node = _node("pi6", role="sensor", mem=900.0)                      # 쓸 수 있는 몫 720 MB — 300 + 500 은 못 든다
    req = {"request_id": "r", "cpu": [dict(_task("a", 600, 500), stage=None), dict(_task("b", 200, 300), stage=None)]}
    out = pl.plan(req, {"nodes": [node], "costs": {}}, "h", "wsl")
    assert [u["task"] for u in out["cpu_units"]] == ["b"]
    assert [x["item"] for x in out["refused"]] == ["cpu:a"]


# ---------------------------------------------------------------- 2. 노드당 기기 단계 상한
@pytest.mark.parametrize("node", [
    _node("pi13", role="small"),                                                   # role small
    _node("pi9", caps={"arch": "arm64", "model": "Raspberry Pi 3 Model B Rev 1.2"}),  # caps.model
    _node("pi12", device_class="pi3"),                                             # 레지스트리 근거(컨트롤러가 단다)
])
def test_small_node_takes_one_device_stage_by_default(node):
    out = _place([_task("a.device"), _task("b.device")], [node])
    assert [u["task"] for u in out["cpu_units"]] == ["a.device"]
    r = out["refused"][0]
    assert r["item"] == "cpu:b.device" and r["code"] == "device_stage_cap" and r["code"] in REASON_CODES
    assert r["skipped"] == {node["name"]: "device_stage_cap"}


def test_other_nodes_and_server_stages_have_no_cap():
    out = _place([_task("a.device"), _task("b.device"), _task("c.device")], [_node("pi7")])
    assert len(out["cpu_units"]) == 3                                  # Pi 5 급 — 상한 없음
    small = _node("pi13", role="small")
    out = _place([_task("a.device"), _task("b.server", stage="server")], [small])
    assert len(out["cpu_units"]) == 2                                  # 기기 단계만 센다
    assert pl.device_stage_cap(_node("wsl", role="gpu"), "wsl") is None


def test_max_device_stages_limit_wins_and_manual_waives():
    small = _node("pi13", role="small", limits={"max_device_stages": 2})
    assert len(_place([_task("a.device"), _task("b.device"), _task("c.device")], [small])["cpu_units"]) == 2
    big = _node("pi7", limits={"max_device_stages": 1})                # 사람이 건 한도는 큰 노드에도 걸린다
    assert len(_place([_task("a.device"), _task("b.device")], [big])["cpu_units"]) == 1
    none = _node("pi13", role="small", limits={"max_device_stages": 0})
    assert _place([_task("a.device")], [none])["refused"][0]["code"] == "device_stage_cap"
    # 수동 배치는 한도 면제 — 상한도 정책이라 면제되고 배치표에 waived 로 남는다
    out = _place([_task("a.device"), _task("b.device")], [_node("pi13", role="small")],
                 manual={"b.device": "pi13"})
    by = {u["task"]: u for u in out["cpu_units"]}
    assert set(by) == {"a.device", "b.device"} and by["b.device"]["waived"] == ["device_stage_cap"]


def test_cap_spills_the_second_stage_to_the_server():
    """Pi 3 에 둘을 함께 올리던 실측 상황 — 둘째는 서버 대안으로 간다"""
    srv = _node("wsl", role="gpu", mem=16000.0, cpu_alloc_m=20000.0, cpu_now_m=12000.0)   # 바쁜 서버 — 파이가 먼저
    out = _place([_task("a.device", 1600, 200, roles=("small", "gpu")), _task("b.device", 1200, 200,
                                                                               roles=("small", "gpu"))],
                 [_node("pi13", role="small"), srv])
    assert {u["task"]: u["node"] for u in out["cpu_units"]} == {"b.device": "pi13", "a.device": "wsl"}
    out = _place([_task("a.device", 1600, 200, roles=("small", "gpu"))], [_node("pi13", role="small"), srv])
    assert out["cpu_units"][0]["node"] == "pi13"                       # 하나면 파이가 받는다


def test_thermal_guard_is_unchanged_and_comes_before_the_cap():
    hot = _node("pi13", role="small", thermal={"temp_c": 79.0})
    r = _place([_task("a.device")], [hot])["refused"][0]
    assert r["code"] == "thermal_guard" and "79.0" in r["reason"]
    thr = _node("pi13", role="small", thermal={"temp_c": 60.0, "throttled": True})
    assert _place([_task("a.device")], [thr])["refused"][0]["code"] == "thermal_guard"
    cool = _node("pi13", role="small", thermal={"temp_c": 60.0, "throttled": False})
    assert len(_place([_task("a.device")], [cool])["cpu_units"]) == 1
    assert pl.CPU_SKIP_ORDER.index("thermal_guard") < pl.CPU_SKIP_ORDER.index("device_stage_cap")


def test_controller_marks_registry_pi3_nodes(tmp_path):
    """레지스트리 bench.pi3.nodes(pi13 · pi12)가 작은 노드의 근거다 — role 이 small 이 아니어도"""
    k, _r, _c = make(tmp_path)
    assert {"pi12", "pi13"} <= k.small_nodes()
    nodes = k.with_class([{"name": "pi12", "role": "sensor"}, {"name": "pi7", "role": "robot"}])
    assert nodes[0]["device_class"] == "pi3" and "device_class" not in nodes[1]
    assert pl.small_node(nodes[0]) and not pl.small_node(nodes[1])


# ---------------------------------------------------------------- 3. 서버 노드 stale (재현)
def test_server_pod_is_not_moved_after_30s_because_local_node_is_measured_locally(tmp_path):
    """재현: 서버에 파드로 띄운 기기 단계(det.device@pi12 → wsl). k3s 노드 목록에는 로컬 노드가 없다(is_local 로
    건너뜀). 예전에는 poll_cpu 가 그것을 「노드 없음」으로 보고 NODE_BAD_GRACE_S 뒤 파이로 옮겼다"""
    k, r, c = make(tmp_path)
    k.cluster, k.cpu_ex = AuditNodes(), FakeCpu()
    k._funcs = fnc.load(AUDIT_FUNCS)
    k.submit(["pi12", "robot1"], [], functions=["det"])
    srv = [u for u in k.state.units().values() if u.get("task") == "det.device@pi12"][0]
    assert srv["node"] == "wsl" and srv["executor"] == "pod" and "wsl" not in {n["name"] for n in k.cluster.nodes()}
    for _ in range(4):
        for u in k.state.units().values():
            r.kv["cpu_telemetry:" + u["unit_id"]] = json.dumps({"ts": c(), "fps": 2.0})
        ev = k.poll()
        assert not [e for e in ev if e["event"] == "replanned"], ev
        c.t += ctl.NODE_BAD_GRACE_S
    u = k.state.units()[srv["unit_id"]]
    assert u["status"] == "running" and u["node"] == "wsl" and not u.get("node_bad_since")
    live = k.local_node_live()
    assert live["ready"] and not live["stale"] and live["freshness"] == "local"


def test_local_node_is_stale_only_when_nothing_local_was_measured(tmp_path, monkeypatch):
    k, _r, _c = make(tmp_path)
    monkeypatch.setattr(k, "local_node_snapshot", lambda: {"name": "wsl", "ready": False, "stale": True,
                                                            "mem_alloc_mb": 0.0, "gpus": []})
    assert k.local_node_live()["stale"] is True
    monkeypatch.setattr(k, "local_node_snapshot", lambda: {"name": "wsl", "ready": False, "stale": True,
                                                            "mem_alloc_mb": 15000.0, "gpus": []})
    live = k.local_node_live()                                          # GPU 가 없어도 /proc 을 읽었으면 신선하다
    assert live["stale"] is False and live["ready"] is True


# ---------------------------------------------------------------- 4. status --json 칸
def test_status_json_has_unit_function_stage_source_node_state_fps_executor(tmp_path):
    k, r, c = make(tmp_path)
    k.cluster, k.cpu_ex = AuditNodes(), FakeCpu()
    k._funcs = fnc.load(AUDIT_FUNCS)
    k.submit(["pi12", "robot1"], [], functions=["det"])
    units = k.state.units()
    for uid, u in units.items():
        r.kv["cpu_telemetry:" + uid] = json.dumps({"ts": c(), "fps": 1.8})
    out = cli.status_json(units, r, local="wsl")
    rows = {v["unit"]: v for v in out.values()}
    for v in out.values():
        assert set(cli.STATUS_KEYS) <= set(v)
    a = rows["det.device@robot1"]
    assert (a["function"], a["stage"], a["source"], a["node"], a["state"], a["executor"], a["fps"]) == \
        ("det", "device", "robot1", "pi7", "starting", "pod", 1.8)
    srv = rows["det.server"]
    assert srv["node"] == "wsl" and srv["executor"] == "local" and srv["fps"] is None and srv["source"] is None
    # GPU 묶음 — 비전 보고에서 fps, 소스 하나면 source
    gpu = {"kind": "gpu", "status": "loaded", "devices": ["pi12"], "models": ["yoloe"], "pid": 4242}
    r.kv["vision_telemetry:host:4242"] = json.dumps({"streams": {"pi12": {"fps": 3.5}}})
    g = cli.status_json({"gpu-1": gpu}, r, local="wsl")["gpu-1"]
    assert (g["unit"], g["stage"], g["source"], g["node"], g["state"], g["fps"], g["executor"]) == \
        ("gpu:yoloe", "server", "pi12", "wsl", "loaded", 3.5, "gpu")
    assert g["devices"] == ["pi12"]                                     # 기존 칸은 그대로
    assert cli.status_json({"gpu-1": gpu}, None, local="wsl")["gpu-1"]["fps"] is None   # Redis 없음 → null


# ---------------------------------------------------------------- 5. 자율주행 두 기능 계약 · 외부 팩 실행체
def test_nav_contracts_are_in_the_registry():
    f = fnc.load()
    s, d = f["nav_suggest"], f["nav_drive"]
    assert (s["criticality"], set(s["stages"])) == ("best_effort", {"device", "server"})
    assert all(st["optional"] and st["extension"] for st in s["stages"].values())   # 어느 한쪽만 놓여도 산다
    assert s["stages"]["device"]["roles"] == ["gpu", "robot", "sensor", "small"]
    assert "외부 팩이 제공(Provider)" in s["note"] and "외부 팩이 제공(Provider)" in d["note"]
    ds = d["stages"]["server"]
    assert (d["criticality"], list(d["stages"]), ds["pin"]) == ("mission", ["server"], "server")
    assert ds["needs"]["robot"] == ["locomotion"] and ds["approval"] == "human" and ds["extension"]
    assert ds["image"] is None and ds["command"] is None
    assert s["produces"] == ["nav_path"] and d["consumes"] == ["nav_path"]


def test_robot_table_gives_locomotion_only_to_robots_that_move():
    table = fnc.robots(fnc._registry())
    moving = sorted(s for s, r in table.items() if "locomotion" in r["caps"])
    assert moving == ["a2", "ep-001", "robot1"]
    assert table["robot1"]["node"] == "pi7"
    st = fnc.load()["nav_drive"]["stages"]["server"]
    assert fnc.robot_targets(st, ["pi12", "robot1", "drone"], table) == ["robot1"]   # 대상은 고른 소스에서
    assert fnc.robot_targets(st, ["ep-001"], table) == ["ep-001"]                    # 바꿀 수 있다
    assert fnc.robot_targets(st, ["pi12"], table) == []
    assert fnc.robot_targets(fnc.load()["vlm"]["stages"]["server"], ["pi12"], table) is None
    with pytest.raises(ValueError, match="robots.x.caps"):
        fnc.robots({"robots": {"x": {"caps": ["teleport"]}}})


def test_extension_executor_and_command_contract():
    st = dict(fnc.load()["nav_suggest"]["stages"]["device"], source="robot1")
    assert fnc.executor(st)[0] == "extension" and "extension" in fnc.EXECUTORS
    assert fnc.extension_command(st, unit_id="cpu-x", node="wsl") == [
        "python", "-m", "ds_resources.extensions", "run", "--function", "nav_suggest", "--stage", "device",
        "--source", "robot1", "--unit-id", "cpu-x", "--node", "wsl"]
    srv = fnc.load()["nav_drive"]["stages"]["server"]
    assert "--source" not in fnc.extension_command(srv)                 # 소스 없는 단계는 뺀다
    assert fnc.extension_command(fnc.load()["vlm"]["stages"]["server"]) is None
    bad = {"functions": {"x": {"pattern": "server_only", "criticality": "mission", "trigger": "on_request", "note": "n",
                               "stages": {"server": {"cpu_m": 1, "mem_mb": 1, "extension": True, "image": "i",
                                                     "command": ["c"]}}}}}
    with pytest.raises(ValueError, match="extension: true"):
        fnc.load(bad)


def _nav_submit(tmp_path, sources):
    k, r, c = make(tmp_path)
    k.cluster, k.cpu_ex = AuditNodes(), FakeCpu()
    rid = k.submit(list(sources), [], functions=["nav_suggest", "nav_drive"])
    return k, k.state.data["requests"][rid]["plan"]


def test_nav_functions_are_placed_not_refused_as_no_executor(tmp_path):
    k, plan = _nav_submit(tmp_path, ["robot1"])
    assert "no_executor" not in {x["code"] for x in plan["refused"]}
    by = {u["task"]: u for u in plan["cpu_units"]}
    assert {"nav_suggest.device@robot1", "nav_suggest.server", "nav_drive.server"} <= set(by)
    assert all(u["node"] == "wsl" and u["executor"] == "extension" for u in by.values())   # 팩은 서버에만
    assert by["nav_drive.server"]["robot_targets"] == ["robot1"] and by["nav_drive.server"]["approval"] == "human"
    assert plan["functions"]["nav_drive"]["verdict"] == "ok"
    assert k.cpu_ex.launched == []                                      # 파드로 띄우지 않는다
    units = {u["task"]: u for u in k.state.units().values()}
    drive = units["nav_drive.server"]
    assert drive["status"] == "local" and drive["executor"] == "extension" and drive["approved"] is False
    assert drive["command"][:4] == ["python", "-m", "ds_resources.extensions", "run"]
    assert units["nav_suggest.device@robot1"]["command"][8:10] == ["--source", "robot1"]


def test_nav_drive_is_refused_without_a_locomotion_robot(tmp_path):
    _k, plan = _nav_submit(tmp_path, ["pi12"])
    codes = {x["item"]: x["code"] for x in plan["refused"]}
    assert codes["cpu:nav_drive.server"] == "no_robot_capability" and "no_robot_capability" in REASON_CODES
    assert plan["functions"]["nav_drive"]["verdict"] == "rejected"
    assert plan["functions"]["nav_suggest"]["verdict"] == "ok"           # 권고는 카메라만 있으면 된다


def test_run_launches_extension_units_and_stops_them(tmp_path, monkeypatch):
    """cli run 만 외부 팩 단위를 띄운다(ext_popen). 사람 승인 단계(nav_drive)는 띄우지 않고, stop 하면 멈춘다."""
    k, r, c = make(tmp_path)
    k.cluster, k.cpu_ex = AuditNodes(), FakeCpu()
    calls = []

    class P:
        def __init__(self, argv, **kw):
            calls.append(argv)
            self.pid = 40000 + len(calls)

    k.ext_popen = P
    killed = []
    monkeypatch.setattr("ds_resources.controller.os.kill", lambda pid, sig: killed.append(pid))
    rid = k.submit(["robot1"], [], functions=["nav_suggest", "nav_drive"])
    units = {u["task"]: u for u in k.state.units().values()}
    assert len(calls) == 2                                              # 권고 기기 · 서버 단계만
    assert all(a[1:5] == ["-m", "ds_resources.extensions", "run", "--function"] for a in calls)
    assert units["nav_suggest.device@robot1"]["pid"] and "pid" not in units["nav_drive.server"]
    k.stop(rid)
    assert sorted(killed) == [40001, 40002]
    assert {u["status"] for u in k.state.units().values() if u.get("pid")} == {"stopped"}


def test_plan_only_controller_does_not_launch_extension_units(tmp_path):
    k, plan = _nav_submit(tmp_path, ["robot1"])
    assert not any(u.get("pid") for u in k.state.units().values())
