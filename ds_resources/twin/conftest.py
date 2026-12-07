import pytest


@pytest.fixture(autouse=True)
def _maps_tmp(tmp_path, monkeypatch):
    """트윈 시험이 저장소의 maps/ 에 맵 묶음을 쓰지 않게 — 임시 폴더로"""
    monkeypatch.setenv("DS_TWIN_MAPS", str(tmp_path / "maps"))
