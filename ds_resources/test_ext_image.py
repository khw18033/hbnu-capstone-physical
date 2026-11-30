# -*- coding: utf-8 -*-
"""ext_image — 팩 기기 이미지 스테이징 검사 · buildx 명령 · 실측 파드 모양 (도커 · k3s 없이)."""
import argparse
import hashlib
import json
from pathlib import Path

import pytest

from ds_resources import ext_image as xi

BASE_REQ = "numpy==2.5.2\nonnxruntime==1.24.1\nopencv-python-headless==5.0.0.93\nredis==8.1.0\n"


def make_pack(root, pid="demo_pack", **over):
    import yaml
    d = Path(root) / pid
    (d / "weights").mkdir(parents=True)
    (d / "adapter.py").write_text("class Adapter:\n    pass\n", encoding="utf-8")
    (d / "requirements.txt").write_text(over.pop("req", "numpy==2.5.2\n"), encoding="utf-8")
    w = b"fake-onnx"
    (d / "weights" / "m.onnx").write_bytes(w)
    (d / "weights" / "m.pth").write_bytes(b"pth")       # .pth 는 기본으로 넣지 않는다
    m = {"id": pid, "version": "0.1", "license": "MIT", "weights_license": "Apache-2.0", "capability": "nav_suggest",
         "stage": "device", "runs_on": ["cpu_arm64", "cpu_x86"], "entry": "adapter:Adapter",
         "python": {"requirements": "requirements.txt"},
         "prepare": {"produces": [{"file": "m.onnx", "sha256": hashlib.sha256(w).hexdigest()}]}}
    m.update(over)
    (d / "manifest.yaml").write_text(yaml.safe_dump(m, allow_unicode=True), encoding="utf-8")
    base = Path(root) / "base_req.txt"
    base.write_text(BASE_REQ, encoding="utf-8")
    return d, base


def test_stage_copies_pack_and_runner(tmp_path):
    d, base = make_pack(tmp_path / "ext")
    st = xi.stage("demo_pack", tmp_path / "ctx", tmp_path / "ext", base)
    assert st["files"] == ["manifest.yaml", "adapter.py", "requirements.txt", "weights/m.onnx"]
    assert st["platforms"] == ["linux/arm64", "linux/amd64"] and st["extra"] == []
    assert (tmp_path / "ctx" / "ext_runner.py").exists()
    assert (tmp_path / "ctx" / "pack" / "weights" / "m.onnx").exists()
    df = (tmp_path / "ctx" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM ${BASE}" in df and "/ds/ext/demo_pack/" in df and "pip install" not in df
    assert "USER 1000:1000" in df
    # 같은 내용이면 같은 태그
    st2 = xi.stage("demo_pack", tmp_path / "ctx2", tmp_path / "ext", base)
    assert st2["tag"] == st["tag"] and len(st["tag"]) == 12


@pytest.mark.parametrize("over,msg", [
    ({"license": "CC-BY-NC-4.0"}, "라이선스"),
    ({"weights_license": None}, "라이선스"),
    ({"weights_license": "GPL-3.0"}, "라이선스"),
    ({"stage": "server"}, "device"),
    ({"runs_on": ["gpu"]}, "runs_on"),
    ({"req": "numpy==1.26.0\n"}, "판이 다르다"),
])
def test_stage_refuses(tmp_path, over, msg):
    _d, base = make_pack(tmp_path / "ext", **over)
    with pytest.raises(xi.PackError, match=msg):
        xi.stage("demo_pack", tmp_path / "ctx", tmp_path / "ext", base)


def test_license_is_the_users_choice_with_consent(tmp_path):
    """허용형이 아닌 라이선스는 막는 것이 아니라 동의를 받는다"""
    _d, base = make_pack(tmp_path / "ext", license="CC-BY-NC-4.0")
    st = xi.stage("demo_pack", tmp_path / "ctx", tmp_path / "ext", base, accept_license=True)
    assert st["manifest"]["license"] == "CC-BY-NC-4.0"


def test_stage_refuses_sha_mismatch(tmp_path):
    d, base = make_pack(tmp_path / "ext")
    (d / "weights" / "m.onnx").write_bytes(b"tampered")
    with pytest.raises(xi.PackError, match="sha256"):
        xi.stage("demo_pack", tmp_path / "ctx", tmp_path / "ext", base)


def test_extra_requirement_is_installed_in_pack_image_only(tmp_path):
    _d, base = make_pack(tmp_path / "ext", req="numpy==2.5.2\nshapely==2.1.0  # 팩 전용\n")
    st = xi.stage("demo_pack", tmp_path / "ctx", tmp_path / "ext", base)
    assert st["extra"] == ["shapely==2.1.0"]
    df = (tmp_path / "ctx" / "Dockerfile").read_text(encoding="utf-8")
    assert "pip install --no-cache-dir --no-deps" in df and df.index("USER root") < df.index("USER 1000:1000")


def test_build_dry_run_and_push_command(tmp_path, monkeypatch):
    _d, base = make_pack(tmp_path / "ext")
    monkeypatch.setattr(xi, "BASE_REQ", base)
    r = xi.build("demo_pack", "--dry-run", registry="reg:5000", ext_dir=tmp_path / "ext")
    assert r["image"].startswith("ds-ext-demo_pack:") and r["base"] == "reg:5000/ds-device-runner:0165c53"
    calls = []

    class P:
        returncode = 0

    r = xi.build("demo_pack", "--push", registry="reg:5000", ext_dir=tmp_path / "ext",
                 run=lambda cmd: calls.append(cmd) or P())
    cmd = calls[0]
    assert cmd[:3] == ["docker", "buildx", "build"]
    assert cmd[cmd.index("--platform") + 1] == "linux/arm64,linux/amd64"
    assert "--push" in cmd and r["image"] == "reg:5000/ds-ext-demo_pack:%s" % r["tag"]


def test_real_pack_manifest_passes_checks():
    """커밋된 twinlite_drivable manifest 가 허용 라이선스 · 기기 단계 · 기기 이미지 판을 지킨다 (가중치 없이)"""
    pack = xi.EXT_DIR / "twinlite_drivable"
    m = xi.load_manifest(pack)
    xi.check_license(m)
    assert m["capability"] == "nav_suggest" and m["stage"] == "device" and m.get("warranty") == "none"
    assert xi.platforms(m) == ["linux/arm64", "linux/amd64"]
    assert xi.extra_requirements(pack, m) == []
    assert set(xi.known_sha(m)) >= {"nano.pth", "small.pth", "twinlitenetplus_nano_384x640.onnx"}


def test_bench_pod_spec_shape():
    s = xi.bench_pod_spec("ds-bench-ext-pi13-x", "pi13", "reg/ds-ext-x:1", "x_pack", "bench-ext-pi13",
                          "redis://h:6380/15", "http://cam/stream/1", 5, 1500, 256, "bench.pi13.ext.x", {"model": "a"})
    c = s["spec"]["containers"][0]
    assert s["metadata"]["labels"]["app"] == "ds-bench" and s["spec"]["restartPolicy"] == "Never"
    assert s["spec"]["nodeSelector"] == {"kubernetes.io/hostname": "pi13"}
    assert c["resources"]["limits"] == {"cpu": "1500m", "memory": "256Mi"}
    assert c["command"][:4] == ["python", "/ds/ext_runner.py", "--pack", "/ds/ext/x_pack"]
    assert json.loads(c["command"][c["command"].index("--cfg") + 1]) == {"model": "a"}


def test_bench_refuses_db0():
    a = argparse.Namespace(redis="redis://h:6380/0", pack_id="twinlite_drivable")
    with pytest.raises(xi.PackError, match="db"):
        xi.bench(a)


def test_summarize_window():
    rows = [{"ts_unix": 100 + i, "confidence": 0.5, "runtime": {"proc_ms": 500 + i, "rss_mb": 120 + i, "cpu_pct": 140,
                                                                "via": "http", "width": 640, "height": 480}}
            for i in range(11)]
    s = xi.summarize(rows, 100, 110)
    assert s["frames"] == 11 and s["fps"] == 1.0 and s["rss_mb_max"] == 130 and s["proc_ms_p50"] == 505
    assert xi.summarize(rows, 200, 300) == {"frames": 0}
