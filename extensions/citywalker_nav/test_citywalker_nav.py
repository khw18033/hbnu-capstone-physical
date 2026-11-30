"""citywalker_nav 팩 시험 — 매니페스트 계약 · 투영 계산은 core 에서 돌고, 모델 시험은 가중치가 있을 때만 돈다."""
import hashlib
import importlib.util
import math
from pathlib import Path

import pytest
import yaml

PACK = Path(__file__).resolve().parent
ALLOWED = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0"}
#: ext/1 manifest 칸 (ds_resources/extensions.py MANIFEST_KEYS) — 모르는 칸이 있으면 검사기가 등록을 거절한다
EXT1_KEYS = {"id", "version", "name", "license", "warranty", "source", "capability", "stage", "runs_on",
             "resources", "inputs", "outputs", "entry", "weights_license", "python", "note", "provides", "files",
             "config", "homepage", "test_image"}


def _load(name):
    spec = importlib.util.spec_from_file_location(f"cwnav_{name}", PACK / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_manifest_contract():
    m = yaml.safe_load((PACK / "manifest.yaml").read_text(encoding="utf-8"))
    for k in ("id", "version", "name", "license", "weights_license", "warranty", "source", "capability",
              "stage", "runs_on", "resources", "inputs", "outputs", "entry", "python"):
        assert k in m, k
    assert m["id"] == PACK.name
    assert m["license"] in ALLOWED and m["weights_license"] in ALLOWED
    assert m["warranty"] == "none"
    assert m["capability"] == "nav_suggest" and m["stage"] == "server"
    assert set(m["runs_on"]) <= {"gpu", "cpu_x86", "cpu_arm64"}
    assert m["outputs"] == {"stream": "nav_stream", "kind": "waypoints"}
    assert m["entry"] == "adapter:Adapter"
    assert (PACK / m["python"]["requirements"]).exists()
    for w in m["source"]["weights"]:
        assert len(w["sha256"]) == 64 and w["file"] and (w.get("url") or w.get("hf"))
        assert len(w.get("revision", "")) == 40                  # 고정 판만 받는다 (main 이 아니라 커밋)
    assert set(m["resources"]) == {"gpu_mb", "mem_mb", "cpu_m"}
    assert set(m) <= EXT1_KEYS, sorted(set(m) - EXT1_KEYS)
    assert set(m["python"]) <= {"requirements", "inherit_system"} and m["python"]["inherit_system"] is True
    assert isinstance(m["note"], str) and "성능 보장 없음" in m["note"]
    for f in m["files"]:
        assert (PACK / f).is_file(), f
    req = (PACK / m["python"]["requirements"]).read_text(encoding="utf-8").splitlines()
    assert all(not ln.strip() or ln.strip().startswith("#") for ln in req)   # 상속 — pip 를 돌리지 않는다
    assert m["entry"].split(":")[0] + ".py" in m["files"]


def test_manifest_config_matches_adapter_defaults():
    """manifest config 가 실행기에서 cfg 로 간다 — adapter DEFAULTS 와 어긋나지 않게 (torch 없이 글로 읽는다)"""
    m = yaml.safe_load((PACK / "manifest.yaml").read_text(encoding="utf-8"))
    src = (PACK / "adapter.py").read_text(encoding="utf-8")
    for k in m["config"]:
        assert '"%s"' % k in src, k


def test_ext1_checker_accepts_manifest():
    """ext/1 검사기(ds_resources.extensions)가 있으면 그것으로도 통과해야 한다 (아직 병합 전이면 건너뜀)"""
    ext = pytest.importorskip("ds_resources.extensions")
    m = yaml.safe_load((PACK / "manifest.yaml").read_text(encoding="utf-8"))
    r = ext.check(m, funcs={m["capability"]})   # 형식만 본다 — 레지스트리에 nav_suggest 를 싣는 것은 통합의 몫
    assert r["ok"], r["errors"]
    assert r["licenses"]["code"]["ok"] and r["licenses"]["weights"]["ok"]


def test_project_ground_pinhole_center_and_sides():
    pg = _load("cw_geometry").project_ground
    cam = {"projection": "pinhole", "hfov_deg": 90.0, "height_m": 0.3, "pitch_deg": 0.0}
    (u, v), = pg([(3.0, 0.0)], 400, 300, cam)
    assert u == pytest.approx(200.0) and v > 150.0          # 앞 땅은 가운데 아래
    (ul, _), (ur, _) = pg([(3.0, 1.0), (3.0, -1.0)], 400, 300, cam)
    assert ul < 200.0 < ur                                   # 왼쪽(y+) 은 장의 왼쪽
    near, far = pg([(1.0, 0.0), (5.0, 0.0)], 400, 300, cam)
    assert near[1] > far[1]                                  # 가까울수록 아래
    assert pg([(-1.0, 0.0)], 400, 300, cam) == [None]        # 뒤는 안 보인다


def test_project_ground_equidistant_matches_angle():
    pg = _load("cw_geometry").project_ground
    cam = {"projection": "equidistant", "hfov_deg": 180.0, "height_m": 1.0, "pitch_deg": 0.0}
    (u, v), = pg([(1.0, 0.0)], 400, 400, cam)               # 45° 아래 → r = f · π/4, f = 200 / (π/2)
    assert u == pytest.approx(200.0) and v - 200.0 == pytest.approx(200.0 / (math.pi / 2) * math.pi / 4, abs=0.2)


def _weights_ok():
    p = PACK / "weights" / "model.safetensors"
    return p.exists() and p.stat().st_size > 100_000_000


@pytest.mark.skipif(not _weights_ok(), reason="가중치 없음 — 설치 뒤에 돈다")
def test_adapter_step_contract():
    pytest.importorskip("torch")
    np = pytest.importorskip("numpy")
    ad = _load("adapter").Adapter({"device": "cpu"}, str(PACK))
    try:
        frame = (np.random.default_rng(0).random((400, 464, 3)) * 255).astype("uint8")
        for i in range(3):
            r = ad.step(frame, {"ts": float(i), "frame_n": i})
        assert r["schema"] == "nav/1" and r["advisory"] is True and r["capability"] == "nav_suggest"
        assert r["pack"] == "citywalker_nav" and r["frame_n"] == 2
        assert len(r["waypoints"]) == 5 and all(len(p) == 2 for p in r["waypoints"])
        assert 0.0 <= r["confidence"] <= 1.0 and "no performance guarantee" in r["note"]
        assert "warmup" in r["note"]                                # 문맥 5 장이 아직 다 안 찼다
        assert len(ad.hist) == 3                                    # 1 s 간격으로 쌓였다
    finally:
        ad.close()


@pytest.mark.skipif(not _weights_ok(), reason="가중치 없음 — 설치 뒤에 돈다")
def test_weights_sha256():
    m = yaml.safe_load((PACK / "manifest.yaml").read_text(encoding="utf-8"))
    w = m["source"]["weights"][0]
    h = hashlib.sha256()
    with open(PACK / "weights" / w["file"], "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    assert h.hexdigest() == w["sha256"]
