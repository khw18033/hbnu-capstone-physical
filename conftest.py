"""층 표시 — 폴더로 vision · k3s 표시를 붙인다. 표시 이름은 pytest.ini.

vision/ 안이라도 core 가 쓰는 모듈(cue_catalog · model_registry)만 시험하는 파일은 core 로 둔다.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
#: vision/ 안의 core 시험 (core venv 에서도 돈다 — 웹 런처가 ds-core 안에서 카탈로그를 만든다)
CORE_IN_VISION = {"test_model_registry.py"}
LAYERS = {"vision": "vision", "orchestrator": "k3s"}
#: 받은 가중치가 있는가 — 새로 받은 저장소에는 models/ 가 비어 있다. weights 표시 시험은 그때 건너뛴다
WEIGHTS_OK = all((ROOT / "models" / f).exists()       # 지정 물체 탐지 기본 근거(이름 · 글 설명)가 쓰는 것
                 for f in ("yoloe-11l-seg.pt", "yoloe-11l-seg-pf.pt", "clip-vit-base-patch32"))


def pytest_collection_modifyitems(config, items):
    for item in items:
        try:
            rel = Path(str(item.fspath)).resolve().relative_to(ROOT)
        except ValueError:
            continue
        mark = LAYERS.get(rel.parts[0]) if len(rel.parts) > 1 else None
        if mark and rel.name not in CORE_IN_VISION:
            item.add_marker(getattr(pytest.mark, mark))
        if not WEIGHTS_OK and item.get_closest_marker("weights"):
            item.add_marker(pytest.mark.skip(reason="모델 가중치 없음 — python tools/fetch_models.py 로 받은 뒤 돈다"))
