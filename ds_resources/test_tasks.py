"""작업 센터 (ds_resources/tasks.py) — 가짜 명령으로 시작 · 로그 · 진행률 · 취소 · 실패 · 다시 · 정리 · 다시 읽기."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ds_resources import tasks

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def tdir(tmp_path, monkeypatch):
    d = tmp_path / "tasks"
    monkeypatch.setenv("DS_TASKS_DIR", str(d))
    saved = dict(tasks.KINDS)
    py = sys.executable
    tasks.register("fake_ok", "가짜 성공", "Fake ok",
                   lambda a: [py, "-c", "import time\nfor i in range(3):\n print('line', i, flush=True)\n"
                                        " print('@@progress %d/3' % (i + 1), flush=True)\n"],
                   lambda a: str(a.get("tag") or ""))
    tasks.register("fake_fail", "가짜 실패", "Fake fail",
                   lambda a: [py, "-c", "import sys; print('boom', flush=True); sys.exit(3)"])
    # 자식을 하나 더 두고 오래 잔다 — 취소가 묶음 전체를 끄는지 본다
    tasks.register("fake_slow", "가짜 오래", "Fake slow",
                   lambda a: [py, "-c", "import subprocess, sys, time\n"
                                        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                                        "print('child', c.pid, flush=True)\n"
                                        "time.sleep(60)\n"])
    yield d
    # 남은 것 끄기
    for r in tasks.list_tasks(0):
        if r["status"] in ("queued", "running"):
            tasks.cancel(r["id"])
    tasks.KINDS.clear()
    tasks.KINDS.update(saved)


def _wait(tid, want=tasks.FINISHED, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        r = tasks.get(tid)
        if r and r["status"] in want:
            return r
        time.sleep(0.1)
    raise AssertionError("기다림 끝: %s" % tasks.get(tid))


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[-1].split()[0] != "Z"
    except OSError:
        return False


def test_start_runs_and_logs(tdir):
    rec = tasks.start("fake_ok", {"tag": "a"})
    assert rec["status"] == "queued"
    assert rec["title"] == "가짜 성공 · a" and rec["title_en"] == "Fake ok · a"
    assert (tdir / rec["id"] / "task.json").is_file()
    r = _wait(rec["id"])
    assert r["status"] == "done" and r["rc"] == 0, (r, tasks.tail(rec["id"]))
    assert r["started"] and r["ended"]
    assert r["progress"] == 1.0                       # 로그의 @@progress 3/3
    assert "line 2" in r["log_tail"]
    assert not [ln for ln in tasks.tail(rec["id"]).splitlines() if ln.startswith("@@progress")]  # 진행률 줄은 꼬리에 안 보인다
    assert tasks.tail(rec["id"], 2).count("\n") == 1


def test_progress_null_when_unknown(tdir):
    rec = tasks.start("fake_fail")
    r = _wait(rec["id"])
    assert r["progress"] is None                      # 모르면 null — 가짜 % 없음
    assert r["status"] == "failed" and r["rc"] == 3
    assert "boom" in r["log_tail"]


def test_cancel_kills_group(tdir):
    rec = tasks.start("fake_slow")
    _wait(rec["id"], ("running",))
    end = time.time() + 10
    child = None
    while time.time() < end and child is None:
        for ln in tasks.tail(rec["id"]).splitlines():
            if ln.startswith("child "):
                child = int(ln.split()[1])
        time.sleep(0.1)
    assert child and _alive(child)
    r = tasks.cancel(rec["id"])
    assert r["status"] == "cancelled"
    time.sleep(0.3)
    assert not _alive(child)                          # 손주까지 꺼졌다
    assert tasks.cancel(rec["id"])["status"] == "cancelled"   # 두 번 불러도 된다


def test_retry_and_clear(tdir):
    a = tasks.start("fake_fail")
    _wait(a["id"])
    b = tasks.retry(a["id"])
    assert b["id"] != a["id"] and b["kind"] == "fake_fail"
    _wait(b["id"])
    s = tasks.start("fake_slow")
    _wait(s["id"], ("running",))
    ids = [r["id"] for r in tasks.list_tasks()]
    assert ids[0] == s["id"]                          # 새 것부터
    gone = tasks.clear()
    assert set(gone) == {a["id"], b["id"]}
    assert [r["id"] for r in tasks.list_tasks()] == [s["id"]]   # 도는 것은 남는다
    tasks.cancel(s["id"])


def test_lost_runner_becomes_failed(tdir):
    # 달리는 이가 사라진 기록(기기를 껐다 켬) — 목록이 failed(lost) 로 고친다
    d = tdir / "t000000-000000-dead"
    d.mkdir(parents=True)
    (d / "task.json").write_text(json.dumps({"id": d.name, "kind": "fake_ok", "title": "x", "status": "running",
                                             "created": "2026-11-30T00:00:00+09:00", "started": "2026-11-30T00:00:00+09:00",
                                             "runner_pid": 999999, "pgid": 999999}), encoding="utf-8")
    (d / "log.txt").write_text("half\n", encoding="utf-8")
    r = [x for x in tasks.list_tasks() if x["id"] == d.name][0]
    assert r["status"] == "failed" and r["note"] == "lost" and r["ended"]
    assert json.loads((d / "task.json").read_text(encoding="utf-8"))["status"] == "failed"


def test_bad_kind_and_args(tdir):
    with pytest.raises(ValueError):
        tasks.start("nope")
    with pytest.raises(ValueError):
        tasks.start("source_test", {})                # host 없음
    with pytest.raises(ValueError):
        tasks.start("docker_build", {"profile": "x"})
    with pytest.raises(ValueError):
        tasks.get("../etc")
    assert not tdir.exists() or not any(tdir.iterdir())   # 틀리면 아무것도 남기지 않는다


def test_kind_table_builds_commands():
    b = lambda k, a: tasks.KINDS[k].build(a)          # noqa: E731
    assert b("fetch_models", {"models": "yoloe river"})[1:] == ["tools/fetch_models.py", "--models", "yoloe", "river"]
    assert b("fetch_models", {})[1:] == ["tools/fetch_models.py", "--all"]
    assert b("cluster_join", {"nodes": ["pi7", "pi10"]}) == ["bash", "orchestrator/cluster/cluster_up.sh", "all", "pi7", "pi10"]
    assert b("source_test", {"host": "10.0.0.5", "cam_port": 8091})[1:] == [
        "tools/source_add.py", "--test", "--host", "10.0.0.5", "--cam-port", "8091"]
    p = b("preview_test", {"image": "stream_data/pi12/x", "models": ["yoloe"]})
    assert p[1:5] == ["tools/preview_apply.py", "--image", "stream_data/pi12/x", "--models"]
    assert b("docker_build", {"profile": "device-runner"}) == ["bash", "docker/device-runner/build.sh"]
    assert b("docker_build", {})[:3] == ["docker", "build", "-t"]
    # 런처 확장 탭(부품 90_extensions)이 보내는 두 종류 — 확장 탭이 직접 돌리던 명령과 같다
    assert b("place_model", {"files": ["/mnt/c/a b.pt"]})[1:] == ["tools/fetch_models.py", "--place", "/mnt/c/a b.pt", "--json"]
    assert b("model_check", {"models": ["yoloe_pf_l"]})[1:] == ["tools/model_check.py", "--json", "--models", "yoloe_pf_l"]
    for k, a in (("place_model", {}), ("model_check", {"models": []})):
        with pytest.raises(ValueError):
            b(k, a)
    for k in ("fetch_models", "cluster_join", "preview_test", "source_test", "docker_build", "place_model", "model_check"):
        assert tasks.KINDS[k].ko and tasks.KINDS[k].en
    # 명령에 쓰는 파일이 저장소에 있다
    for rel in ("tools/fetch_models.py", "orchestrator/cluster/cluster_up.sh", "tools/preview_apply.py",
                "tools/source_add.py", "docker/device-runner/build.sh", "docker/core/Dockerfile", "tools/model_check.py"):
        assert (REPO / rel).exists(), rel


def test_rejects_option_like_values(tdir):
    """사람이 준 값이 '-' 로 시작하면 거절 — 받는 명령이 옵션으로 읽는다(옵션 주입). 아무것도 남기지 않는다."""
    b = lambda k, a: tasks.KINDS[k].build(a)          # noqa: E731
    bad = [("source_test", {"host": "--help"}),
           ("source_test", {"host": "10.0.0.5", "path": "-x"}),
           ("fetch_models", {"models": "yoloe --all"}),
           ("fetch_models", {"models": ["yoloe", "-rf"]}),
           ("cluster_join", {"nodes": "pi7 --force"}),
           ("preview_test", {"image": "--image=/etc/passwd"}),
           ("preview_test", {"image": "a.jpg", "out": "-o"}),
           ("place_model", {"files": ["--force"]}),
           ("place_model", {"files": " -x.pt"}),
           ("model_check", {"models": "--all"})]
    for k, a in bad:
        with pytest.raises(ValueError, match="'-'"):
            b(k, a)
        with pytest.raises(ValueError):
            tasks.start(k, a)
    # 종류가 따로 거르지 않아도(확장이 register 로 더한 것) start 의 공통 거름이 막는다
    tasks.register("fake_echo", "가짜 메아리", "Fake echo", lambda a: [sys.executable, "-c", "pass", str(a.get("v", ""))])
    with pytest.raises(ValueError):
        tasks.start("fake_echo", {"v": "--evil"})
    with pytest.raises(ValueError):
        tasks.start("fake_echo", {"v": ["ok", "-e"]})
    assert not tdir.exists() or not any(tdir.iterdir())
    # 가운데의 '-' 나 숫자 값은 그대로 통과
    assert b("source_test", {"host": "my-host", "port": 10004})[-2:] == ["--port", "10004"]
    assert b("place_model", {"files": ["/mnt/c/a-b.pt"]})[3] == "/mnt/c/a-b.pt"


def _cli(*argv, env):
    out = subprocess.run([sys.executable, "-m", "ds_resources.tasks"] + list(argv), cwd=str(REPO), env=env,
                         capture_output=True, text=True, timeout=60)
    return out


def test_cli_survives_and_reads_back(tdir):
    # 별개 프로세스로 시작 → 그 프로세스가 끝나도(런처 꺼짐) 작업은 돌고, 새 프로세스가 목록 · 로그를 읽는다
    env = dict(os.environ, DS_TASKS_DIR=str(tdir))
    bad = _cli("start", "source_test", "--args", "{}", env=env)
    assert bad.returncode == 1 and json.loads(bad.stdout)["ok"] is False
    r = _cli("start", "fetch_models", "--args", "not json", env=env)
    assert r.returncode == 1
    # 실제 종류 중 가장 가벼운 것: 쓸 수 없는 주소로 소스 시험 (바로 실패하거나 시간 끝 — 어느 쪽이든 끝난다)
    r = _cli("start", "source_test", "--args", json.dumps({"host": "127.0.0.1", "cam_port": 1, "timeout": 1}), env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    tid = json.loads(r.stdout)["id"]
    end = time.time() + 40
    row = None
    while time.time() < end:
        rows = json.loads(_cli("list", "--json", env=env).stdout)
        row = [x for x in rows if x["id"] == tid][0]
        if row["status"] in tasks.FINISHED:
            break
        time.sleep(0.3)
    assert row["status"] in ("done", "failed"), row
    for k in ("id", "kind", "title", "status", "progress", "started", "ended", "rc", "log_tail"):
        assert k in row
    lg = _cli("log", tid, "--tail", "5", env=env)
    assert lg.returncode == 0 and lg.stdout.strip()
    assert _cli("log", "t-none", env=env).returncode == 1
    re_ = json.loads(_cli("retry", tid, env=env).stdout)
    c = json.loads(_cli("cancel", re_["id"], env=env).stdout)
    assert c["status"] in tasks.FINISHED
    cl = json.loads(_cli("clear", env=env).stdout)
    assert tid in cl["cleared"]
    import base64
    b64 = base64.b64encode(json.dumps({"host": "127.0.0.1", "cam_port": 1, "timeout": 1}).encode()).decode()
    r2 = json.loads(_cli("start", "source_test", "--args-b64", b64, env=env).stdout)
    out = tdir.parent / "snap.json"
    assert _cli("list", "--json", "--log", r2["id"], "--log-tail", "5", "--out", str(out), env=env).returncode == 0
    snap = json.loads(out.read_text(encoding="utf-8"))
    mine = [x for x in snap if x["id"] == r2["id"]][0]
    assert "log" in mine and all("log" not in x for x in snap if x["id"] != r2["id"])
    tasks.cancel(r2["id"])
    kinds = json.loads(_cli("kinds", "--json", env=env).stdout)
    assert {k["kind"] for k in kinds} >= {"fetch_models", "cluster_join", "preview_test", "source_test", "docker_build"}


def test_run_windows_listed_with_log(tmp_path, monkeypatch):
    import os
    from ds_resources import tasks as T
    monkeypatch.setattr(T, "RUN_DIR", tmp_path)
    (tmp_path / "ds_twin.pid").write_text("%d\tpython -m ds_resources.twin run" % os.getpid())
    (tmp_path / "ds_twin.log").write_text("바닥 정합\n\x1b[31mERROR\x1b[0m 무엇\n")
    (tmp_path / "ds_gone.pid").write_text("999999\tx")
    rows = T.run_windows(10)
    assert [r["id"] for r in rows] == ["run:ds_twin"]
    assert rows[0]["title"].endswith("디지털 트윈 지도") and rows[0]["status"] == "running"
    assert rows[0]["log_tail"].splitlines()[-1] == "ERROR 무엇"
    assert T.tail("run:ds_twin", 1) == "ERROR 무엇"


def test_scan_errors_current_and_resolved():
    from ds_resources import tasks as T
    lines = ["시작", "Traceback (most recent call last):", '  File "a.py", line 1', "RuntimeError: 포트 사용 중",
             ] + ["정상 %d" % i for i in range(20)] + ["로봇 위치 특정 오류: CUDA error"]   # 앞 오류 뒤 정상 20줄 → 해결
    errs = T.scan_errors(lines)
    assert [e["text"] for e in errs] == ["RuntimeError: 포트 사용 중", "로봇 위치 특정 오류: CUDA error"]
    assert [e["state"] for e in errs] == ["resolved", "current"]
    assert T.scan_errors(["끝남 (코드 1)"], ended_rc=1)[-1]["state"] == "current"
    assert T.scan_errors(["WARN 무엇이 실패", "끝남 (코드 0)"]) == []


def test_ended_window_listed(tmp_path, monkeypatch):
    from ds_resources import tasks as T
    monkeypatch.setattr(T, "RUN_DIR", tmp_path)
    (tmp_path / "ds_twin.log").write_text("바닥 정합\nRuntimeError: 무엇\n끝남 (코드 1)\n")
    rows = T.run_windows(10)
    assert rows and rows[0]["status"] == "failed" and rows[0]["error_state"] == "current"
    assert rows[0]["log_marks"][-1]["state"] == "current"


def test_device_errors_resolve_only_when_device_returns():
    from ds_resources import tasks as T
    lines = ["[21:00] robot1 영상 안 됨 http://x/stream/1 (TimeoutError: timed out) — 다시 붙는 중"] + \
            ["  robot1 영상   0.0장/초 (누적 2)"] * 30 + \
            ["20:59:13 failed    180초 안에 하트비트 없음 — 옮길 노드 없음",
             "20:56:12 replanned 노드 pi6 빠짐 (Ready 아님 · stale 31초)"]
    errs = T.scan_errors(lines)
    by = {e["text"][:20]: e["state"] for e in errs}
    assert errs[0]["state"] == "current"                        # 0.0장/초 — 아직 안 돌아옴
    lines2 = lines + ["  robot1 영상   3.0장/초 (누적 40)"]
    assert T.scan_errors(lines2)[0]["state"] == "resolved"     # 영상이 다시 들어옴
    assert any("하트비트" in e["text"] and e["state"] == "current" for e in errs)
