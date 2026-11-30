"""install/install.sh 시험 — --check 로만 돌린다 (아무것도 바꾸지 않는다, 2026-11-30)."""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SH = ROOT / "install" / "install.sh"


def run(*args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", str(SH), *args], cwd=ROOT, capture_output=True, text=True, env=e, timeout=120)


def test_syntax():
    assert subprocess.run(["bash", "-n", str(SH)]).returncode == 0


def test_check_venv_core_changes_nothing():
    before = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    r = run("--check", "--mode", "venv", "--profile", "core")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "방식 venv · 프로필 core · 가중치 없음" in r.stdout
    assert "requirements/core.txt" in r.stdout
    assert "아무것도 바꾸지 않았다" in r.stdout
    after = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    assert before == after


def test_check_docker_profiles():
    r = run("--check", "--mode", "docker", "--profile", "cpu", "--no-models")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "--profile core --profile vision-cpu" in r.stdout
    assert "받을 가중치 없음" in r.stdout


def test_web_port_from_env():
    r = run("--check", "--mode", "venv", "--profile", "core", env={"DS_WEB_PORT": "10123"})
    assert "http://127.0.0.1:10123/" in r.stdout


@pytest.mark.parametrize("args", [["--mode", "x"], ["--profile", "x"], ["--nope"]])
def test_bad_args(args):
    assert run(*args).returncode == 64
