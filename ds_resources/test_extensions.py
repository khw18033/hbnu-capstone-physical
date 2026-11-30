"""외부 기능 팩 (ext/1) — 가짜 팩으로 라이선스 거절 · sha 불일치 · 실행기 계약 · 팩 오류 격리 · 레지스트리 연결."""
import hashlib
import json
import os
import sys
import textwrap

import pytest
import yaml

from ds_resources import extensions as ext
from ds_resources import functions as fnc
from ds_resources import slots as slt
from ds_resources import tasks

NAV_FN = {"nav_suggest"}

ADAPTER_OK = '''
class Adapter:
    def __init__(self, cfg, pack_dir):
        self.cfg = cfg
        self.n = 0
    def step(self, frame_bgr, ctx):
        self.n += 1
        h, w = frame_bgr.shape[:2]
        if self.cfg.get("fail_first") and self.n == 1:
            raise RuntimeError("첫 장은 일부러 실패")
        if self.cfg.get("die_on_step"):
            import os
            os._exit(9)
        if self.cfg.get("bad_shape"):
            return {"waypoints": "앞으로"}
        print("팩이 print 해도 약속은 깨지지 않는다")
        return {"waypoints": [[0.5, 0.0], [1.0, 0.1]], "image_path": [[w / 2, h - 1], [w / 2, h / 2]],
                "confidence": 0.7, "note": "%dx%d" % (w, h)}
    def close(self):
        pass
'''


def _manifest(pid="fakenav", **over):
    m = {"id": pid, "version": "0.1.0", "name": {"ko": "가짜 경로", "en": "Fake path"},
         "license": "MIT", "weights_license": "Apache-2.0", "warranty": "none",
         "source": {"code": None, "weights": []}, "capability": "nav_suggest", "stage": "server",
         "runs_on": ["gpu", "cpu_x86"], "resources": {"gpu_mb": 0, "mem_mb": 200, "cpu_m": 500},
         "inputs": ["camera"], "outputs": {"stream": "nav_stream", "kind": "waypoints"},
         "entry": "adapter:Adapter", "python": {"requirements": "requirements.txt", "inherit_system": True}}
    m.update(over)
    return m


def _write_pack(root, m, adapter=ADAPTER_OK):
    d = root / m["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.yaml").write_text(yaml.safe_dump(m, allow_unicode=True), encoding="utf-8")
    (d / "adapter.py").write_text(textwrap.dedent(adapter), encoding="utf-8")
    (d / "requirements.txt").write_text("# 없음 — core 를 물려받는다\n", encoding="utf-8")
    return d


@pytest.fixture
def ext_env(tmp_path, monkeypatch):
    home = tmp_path / "extensions"
    home.mkdir()
    monkeypatch.setenv("DS_EXT_DIR", str(home))
    monkeypatch.setattr(ext, "_function_names", lambda funcs=None: set(funcs) if funcs is not None else NAV_FN)
    return home


def _installed(pid, python=sys.executable):
    ext.write_state(pid, installed={"version": "0.1.0", "python": python, "weights": []})


class FakeRedis:
    """xrevrange 마다 새 장을 하나 내는 가짜 Redis — 실행기 계약만 본다"""

    def __init__(self, jpeg):
        self.jpeg, self.n, self.added, self.sets = jpeg, 0, [], {}

    def xrevrange(self, key, hi, lo, count=1):
        assert key == "camera_stream:cam1"
        self.n += 1
        return [(b"%d-0" % (1000 + self.n), {b"image": self.jpeg, b"header": json.dumps({"seq": self.n}).encode()})]

    def xadd(self, key, fields, maxlen=None, approximate=True):
        self.added.append((key, fields, maxlen))

    def set(self, key, value, ex=None):
        self.sets[key] = (json.loads(value), ex)


def _jpeg():
    import cv2
    import numpy as np
    img = np.full((120, 160, 3), 90, dtype=np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


# ---------------------------------------------------------------- 라이선스
@pytest.mark.parametrize("spdx,ok", [("MIT", True), ("Apache-2.0", True), ("BSD-3-Clause", True), ("ISC", True),
                                     ("MPL-2.0", True), ("CC-BY-NC-4.0", False), ("CC-BY-NC-SA-4.0", False),
                                     ("GPL-3.0-only", False), ("AGPL-3.0", False), ("", False), ("unknown", False),
                                     ("WTFPL", False), ("MIT OR GPL-3.0", True), ("MIT AND CC-BY-NC-4.0", False)])
def test_license_verdict(spdx, ok):
    assert ext.license_verdict(spdx)[0] is ok


def test_check_warns_nc_weights_but_does_not_block():
    """라이선스는 사용자의 선택 — 검사는 종류를 알려 주고(경고) 막지 않는다. 설치 때 동의를 받는다"""
    r = ext.check(_manifest(weights_license="CC-BY-NC-4.0"), funcs=NAV_FN)
    assert r["ok"] and r["license_consent"]
    assert r["licenses"]["code"]["ok"] and not r["licenses"]["weights"]["ok"]
    assert any("가중치" in w and "비상업" in w for w in r["warnings"])
    assert not ext.check(_manifest(), funcs=NAV_FN)["license_consent"]


def test_check_fields():
    assert ext.check(_manifest(), funcs=NAV_FN)["ok"]
    bad = _manifest(warranty="yes", capability="flying", stage="cloud", entry="adapter",
                    source={"code": {"git": "https://x/y.git", "commit": "main"}, "weights": [{"url": "http://a/b", "file": "../x", "sha256": "12"}]})
    errs = " | ".join(ext.check(bad, funcs=NAV_FN)["errors"])
    for word in ("warranty", "flying", "stage", "entry", "40자리", "https://", "상대 경로", "sha256"):
        assert word in errs, word
    m = _manifest()
    del m["license"]
    assert "license 칸이 없다" in ext.check(m, funcs=NAV_FN)["errors"]
    assert "모르는 칸" in " ".join(ext.check(_manifest(extra=1), funcs=NAV_FN)["errors"])


def test_install_asks_license_consent_instead_of_refusing(ext_env, tmp_path, monkeypatch):
    src = _write_pack(tmp_path / "incoming", _manifest(license="GPL-3.0-only"))
    assert ext.add(str(src)) == "fakenav"                                # 들이는 것은 막지 않는다
    with pytest.raises(ext.ExtError, match="동의"):
        ext.install(str(src), log=lambda *_: None)                       # 동의 없이는 받지 않는다
    for f in ("fetch_code", "fetch_weights", "make_venv"):
        monkeypatch.setattr(ext, f, lambda *a, **k: None)
    assert ext.install(str(src), log=lambda *_: None, accept_license=True)["ok"]


# ---------------------------------------------------------------- 받기 · sha
def test_sha_mismatch_deletes_file(ext_env, tmp_path):
    blob = tmp_path / "w.bin"
    blob.write_bytes(b"weights-v1")
    good = hashlib.sha256(b"weights-v1").hexdigest()
    m = _manifest(source={"code": None, "weights": [{"url": blob.as_uri(), "file": "w.bin", "sha256": "0" * 64}]})
    _write_pack(ext_env, m)
    with pytest.raises(ext.ExtError, match="sha256 불일치"):
        ext.fetch_weights("fakenav", m)
    assert not (ext_env / "fakenav" / "weights" / "w.bin").exists()
    assert not (ext_env / "fakenav" / "weights" / "w.bin.part").exists()
    m["source"]["weights"][0]["sha256"] = good
    assert ext.fetch_weights("fakenav", m) == [{"file": "w.bin", "sha256": good}]
    assert (ext_env / "fakenav" / "weights" / "w.bin").read_bytes() == b"weights-v1"


def test_install_test_register_flow(ext_env, tmp_path):
    """add(폴더) → 팩 venv(core 상속, pip 없이) → 회색 시험 장으로 step → 등록 → 레지스트리 공급자"""
    src = _write_pack(tmp_path / "incoming", _manifest())
    r = ext.install(str(src), log=None)
    assert r["ok"] and (ext_env / "fakenav" / "adapter.py").is_file()
    vpy = ext.venv_python("fakenav")
    assert vpy.exists() and r["installed"]["python"] == str(vpy)
    with pytest.raises(ext.ExtError, match="시험"):
        ext.register("fakenav")
    t = ext.test("fakenav")
    assert t["ok"], t
    assert t["image"] == "synthetic" and t["shape"] == [480, 640, 3] and t["n_waypoints"] == 2
    assert ext.register("fakenav")["ok"]
    assert ext.providers("nav_suggest") == ["fakenav"]
    rows = ext.list_packs()
    assert rows[0]["installed"] and rows[0]["tested"] and rows[0]["registered"]
    ext.uninstall("fakenav")
    assert not vpy.exists() and ext.providers("nav_suggest") == []


# ---------------------------------------------------------------- 실행기 계약
def test_run_contract_writes_nav_stream(ext_env):
    _write_pack(ext_env, _manifest())
    _installed("fakenav")
    r = FakeRedis(_jpeg())
    assert ext.run("fakenav", "cam1", r=r, fps=0, frames=3, log=lambda *_: None) == 0
    assert len(r.added) == 3
    key, fields, maxlen = r.added[0]
    assert key == "nav_stream:cam1" and maxlen == 300 and set(fields) == {"data"}
    rec = json.loads(fields["data"])
    assert rec["schema"] == "nav/1" and rec["advisory"] is True and rec["pack"] == "fakenav"
    assert rec["capability"] == "nav_suggest" and rec["frame_n"] == 0
    assert rec["waypoints"] == [[0.5, 0.0], [1.0, 0.1]] and rec["image_path"][0] == [80.0, 119.0]
    assert rec["confidence"] == 0.7 and rec["note"] == "160x120" and rec["stream_entry_id"] == "1001-0"
    tel, ex = r.sets["ext_telemetry:fakenav:cam1"]
    assert ex == ext.TELEMETRY_TTL_S and tel["status"] == "stopped" and tel["frames"] == 3


def test_nav_record_rejects_bad_shape():
    with pytest.raises(ext.ExtError):
        ext.nav_record({"waypoints": [[1, "a"]]}, "p", "nav_suggest", 0)
    with pytest.raises(ext.ExtError):
        ext.nav_record({"confidence": float("nan")}, "p", "nav_suggest", 0)
    rec = ext.nav_record({"waypoints": None, "confidence": 3}, "p", "nav_suggest", 4)
    assert rec["waypoints"] is None and rec["confidence"] == 1.0 and rec["image_path"] == []


# ---------------------------------------------------------------- 팩 오류 격리
def test_step_error_is_counted_and_run_continues(ext_env):
    _write_pack(ext_env, _manifest(config={"fail_first": True}))
    _installed("fakenav")
    r = FakeRedis(_jpeg())
    assert ext.run("fakenav", "cam1", r=r, fps=0, frames=2, log=lambda *_: None) == 0
    tel = r.sets["ext_telemetry:fakenav:cam1"][0]
    assert tel["errors"] == 1 and "일부러" in tel["last_error"] and len(r.added) == 2


def test_dying_pack_only_kills_itself(ext_env):
    _write_pack(ext_env, _manifest(config={"die_on_step": True}))
    _installed("fakenav")
    r = FakeRedis(_jpeg())
    logs = []
    rc = ext.run("fakenav", "cam1", r=r, fps=0, frames=5, max_restarts=2, log=logs.append)
    assert rc == 3 and r.added == []
    tel = r.sets["ext_telemetry:fakenav:cam1"][0]
    assert tel["status"] == "stopped" and tel["restarts"] == 2 and "끝남" in tel["last_error"]


def test_broken_import_and_bad_output(ext_env):
    _write_pack(ext_env, _manifest(), adapter="raise ImportError('torch 없음')\n")
    _installed("fakenav")
    t = ext.test("fakenav")
    assert not t["ok"] and "torch 없음" in t["error"]
    assert ext.run("fakenav", "cam1", r=FakeRedis(b""), fps=0, frames=1, max_restarts=1, log=lambda *_: None) == 3
    _write_pack(ext_env, _manifest(config={"bad_shape": True}))
    t = ext.test("fakenav")
    assert not t["ok"] and "계약" in t["error"]


# ---------------------------------------------------------------- 레지스트리 · 작업 센터
def _nav_registry():
    return {"options": {}, "models": {}, "functions": {"nav_suggest": {
        "note": "경로 권고 (시험용)", "pattern": "server_only", "criticality": "best_effort", "trigger": "on_request",
        "stages": {"server": {"cpu_m": 500, "mem_mb": 512, "roles": ["gpu"],
                              "slots": {"planner": {"label": "경로 모델", "label_en": "planner",
                                                    "needs": ["nav_suggest"], "auto": True, "optional": True}}}}}}}


def test_overlay_makes_pack_a_slot_choice(ext_env):
    _write_pack(ext_env, _manifest())
    reg = _nav_registry()
    assert ext.overlay(reg) is reg                       # 등록 전에는 그대로
    _installed("fakenav")
    ext.write_state("fakenav", registered=True)
    reg2 = ext.overlay(reg)
    assert "fakenav" not in reg["models"]                # 원본은 건드리지 않는다
    entry = reg2["models"]["fakenav"]
    assert entry["runner"] == "extension:fakenav" and ext.TAG_KO in entry["shown"]
    fs = slt.function_slots(reg2, fnc.load(reg2), have=lambda k: True)
    choices = [c["key"] for c in fs["nav_suggest"]["server"][0]["choices"]]
    assert choices == ["fakenav"]
    # 고장 난 팩이 있어도 레지스트리 읽기는 그대로
    (ext_env / "fakenav" / "manifest.yaml").write_text(": : :", encoding="utf-8")
    assert ext.overlay(reg) is reg


def test_tasks_kind_registered():
    assert "ext_install" in tasks.KINDS and "ext_test" in tasks.KINDS
    argv = tasks.KINDS["ext_install"].build({"src": "/tmp/pack"})
    assert argv[1:] == ["-m", "ds_resources.extensions", "install", "/tmp/pack", "--json"]
    with pytest.raises(ValueError):
        tasks.KINDS["ext_test"].build({})


def test_cli_check_json(ext_env, tmp_path, capsys):
    src = _write_pack(tmp_path / "incoming", _manifest(weights_license="CC-BY-NC-4.0"))
    assert ext.main(["check", str(src), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["license_consent"] and not out["licenses"]["weights"]["ok"]


@pytest.mark.skipif(not os.environ.get("DS_TEST_REDIS"), reason="DS_TEST_REDIS (예: redis://127.0.0.1:6380/15) 가 있을 때만")
def test_run_real_redis(ext_env):
    import redis
    r = redis.Redis.from_url(os.environ["DS_TEST_REDIS"])
    keys = ["camera_stream:cam1", "nav_stream:cam1", "ext_telemetry:fakenav:cam1"]
    r.delete(*keys)
    try:
        _write_pack(ext_env, _manifest())
        _installed("fakenav")
        r.xadd("camera_stream:cam1", {"image": _jpeg(), "header": "{}"})
        assert ext.run("fakenav", "cam1", r=r, fps=0, frames=1, log=lambda *_: None) == 0
        rec = json.loads(r.xrevrange("nav_stream:cam1", count=1)[0][1][b"data"])
        assert rec["schema"] == "nav/1" and rec["source"] == "cam1"
        assert json.loads(r.get("ext_telemetry:fakenav:cam1"))["status"] == "stopped"
    finally:
        r.delete(*keys)


def test_cli_run_accepts_orchestrator_contract(ext_env, monkeypatch):
    """functions.EXTENSION_COMMAND 형식(--function · --stage · --unit-id · --node)으로 불러도 돈다 —
    팩 id 가 없으면 그 기능의 등록된 공급자 팩, 소스 없는 단계는 할 일 없이 0 으로 끝난다."""
    got = []
    monkeypatch.setattr(ext, "providers", lambda cap: ["fakenav"] if cap == "nav_suggest" else [])
    monkeypatch.setattr(ext, "run", lambda pid, source, redis_url, **kw: got.append((pid, source)) or 0)
    base = ["run", "--function", "nav_suggest", "--stage", "device", "--unit-id", "cpu-x", "--node", "wsl"]
    assert ext.main(base + ["--source", "robot1"]) == 0 and got == [("fakenav", "robot1")]
    assert ext.main(["run", "--function", "nav_suggest", "--stage", "server", "--unit-id", "u", "--node", "wsl"]) == 0
    assert got == [("fakenav", "robot1")]                               # 서버 단계는 돌리지 않는다
    assert ext.main(["run", "--function", "nav_drive", "--source", "robot1"]) == 1   # 공급자 없음
