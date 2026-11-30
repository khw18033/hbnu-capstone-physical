"""tools/setup_select.py 시험 — 추천하지 않음 · 라이선스 표시 · 동의 없으면 받지 않음 (2026-11-30)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_select as ss  # noqa: E402

REG = {
    "models": {
        "a_mit": {"license": "MIT", "runs_on": ["cpu_x86"], "source": [{"url": "https://github.com/org/repo/releases/download/v1/a.onnx"}]},
        "b_nc": {"license": "CC-BY-NC-4.0", "runs_on": ["gpu"], "source": [{"hf": "someone/b"}]},
        "c_none": {"runs_on": ["gpu"], "source": []},
    },
    "options": {"opt": {"license": "AGPL-3.0 (ultralytics)", "cue_models": {"class": ["a_mit"]}},
                "combo": {"cue_models": "targeted"}},
}


def test_license_kinds():
    assert ss.license_kind("MIT") == "permissive"
    assert ss.license_kind("Apache-2.0 (가중치 · 코드 모두)") == "permissive"
    assert ss.license_kind("CC-BY-NC-4.0") == "noncommercial"
    assert ss.license_kind("AGPL-3.0 (ultralytics)") == "copyleft"
    assert ss.license_kind("") == "unknown"


def test_source_is_original_distributor():
    assert ss.source_of(REG["models"]["a_mit"]) == ["https://github.com/org/repo"]
    assert ss.source_of(REG["models"]["b_nc"]) == ["https://huggingface.co/someone/b"]


def test_option_follows_its_models():
    lic, src = ss.model_info(REG, "opt")
    assert lic.startswith("AGPL") and src == ["https://github.com/org/repo"]
    lic, src = ss.model_info(REG, "combo")
    assert "다름" in lic and src == []


def test_no_download_without_consent():
    rows, keys = ss.consent(["a_mit", "b_nc"], REG, interactive_mode=False, accept_flag=False)
    assert keys == [] and all(v["accepted"] is False for v in rows.values())
    rows, keys = ss.consent(["a_mit", "b_nc"], REG, interactive_mode=False, accept_flag=True)
    assert keys == ["a_mit", "b_nc"] and all(v["accepted"] and v["accepted_at"] for v in rows.values())


def test_no_recommendation_marks():
    src = Path(ss.__file__).read_text(encoding="utf-8")
    assert "★" not in src                     # 추천 표시를 쓰지 않는다
    assert "(우리가 시험함)" in src            # 시험한 사실만 표시


def test_profile_from_picked_models():
    assert ss.profile_of([], REG) == "core"
    assert ss.profile_of(["a_mit"], REG) == "cpu"
    assert ss.profile_of(["b_nc"], REG) == "gpu"


def test_picked_keys_flattens_multi_slots():
    picks = {"f": {"server": {"x": "a_mit", "y": ["b_nc", "c_none"], "z": None}}}
    assert ss.picked_keys(picks) == ["a_mit", "b_nc", "c_none"]
