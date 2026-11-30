"""nav 가 규약 참조(adapter_args.protocol)를 풀어 어댑터에 넘기는지 (2026-11-30 실기 시험 회귀)."""
import json

from ds_resources import nav


def test_adapter_args_resolves_protocol_and_safety(tmp_path, monkeypatch):
    cfg = {
        "_protocols": {"p1": {"encoding": "json", "roles": {"command": {"kind": "command", "id": "id", "name": "a"}}}},
        "r1": {"source": "r1", "capabilities": ["camera", "locomotion"], "adapter": "mqtt_command",
               "adapter_args": {"protocol": "p1", "broker": "h:1883", "robot_id": "x"},
               "limits": {"max_step_m": 0.3}, "armed": False},
    }
    p = tmp_path / "robots.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    from ds_resources import robots
    monkeypatch.setattr(robots, "robots_file", lambda: p)
    args = nav.adapter_args(cfg["r1"])
    assert args["roles"]["command"]["name"] == "a"          # 규약이 풀렸다
    assert args["broker"] == "h:1883" and "protocol" not in args
    assert args["armed"] is False and args["limits"] == {"max_step_m": 0.3}


def test_controller_passes_resolved_args_to_factory(tmp_path, monkeypatch):
    seen = {}

    def factory(name, args):
        seen.update(args)
        raise RuntimeError("stop here")

    cfg = {"_protocols": {"p1": {"roles": {"command": {"kind": "c"}}}},
           "r1": {"source": "r1", "capabilities": ["locomotion"], "adapter": "x", "adapter_args": {"protocol": "p1"}, "armed": True}}
    p = tmp_path / "robots.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    from ds_resources import robots
    monkeypatch.setattr(robots, "robots_file", lambda: p)
    c = nav.NavController(robots=None, audit_path=tmp_path / "a.jsonl", adapter_factory=factory, threaded=False)
    try:
        c._adapter("r1", cfg["r1"])
    except RuntimeError:
        pass
    assert "roles" in seen and seen["armed"] is True


def test_suggest_commands_translates_path_to_robot_protocol():
    """권고 경로 → 그 로봇의 공통 프로토콜 명령 (보여 주기만, 보내지 않음 — 2026-11-30)."""
    import json as _j
    from pathlib import Path
    from ds_resources import robots
    d = _j.loads((Path(__file__).resolve().parent.parent / "config" / "robots.example.json").read_text(encoding="utf-8"))
    ep = robots.resolve_protocol(d["ep-001"], d["_protocols"])
    go = robots.resolve_protocol(d["robot1"], d["_protocols"])
    nv = {"waypoints": [[0.5, 0.0], [1.0, 0.0], [1.5, 0.3]]}
    a = nav.suggest_commands(ep, nv)
    assert a["sent"] is False and a["protocol"] == "physical_mk2"
    acts = [s["action"] for s in a["steps"]]
    assert acts[0] == "move_forward" and "turn" in acts                   # 같은 방향 직진은 하나로 합친 뒤 돈다
    assert a["steps"][0]["params"]["distance_m"] == 1.0
    b = nav.suggest_commands(go, nv)
    assert b["steps"][0]["action"] == "move_relative"                      # 같은 경로, 로봇마다 다른 명령 이름
    c = nav.suggest_commands(ep, {"image_path": [[640, 700], [640, 600]]})  # 이미지 경로만 — 카메라 가정값으로 투영
    assert c["basis"] == "image_path+assumed_camera" and c["steps"]
