"""가중치 해시 기억 (tools/fetch_models.sha256_file) — 같은 파일은 다시 읽지 않고, 바뀌면 다시 센다"""
import hashlib
import os
import time


def test_hash_cache_reuses_and_invalidates(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(tmp_path.parent))
    from tools import fetch_models as fm
    monkeypatch.setattr(fm, "HASH_CACHE", tmp_path / "c.json")
    monkeypatch.setattr(fm, "_hash_mem", None)
    f = tmp_path / "w.bin"
    f.write_bytes(b"abc")
    assert fm.sha256_file(f) == hashlib.sha256(b"abc").hexdigest()
    calls = []
    real = hashlib.sha256
    monkeypatch.setattr(fm.hashlib, "sha256", lambda *a: calls.append(1) or real(*a))
    assert fm.sha256_file(f) == real(b"abc").hexdigest() and not calls      # 기억에서
    time.sleep(0.01)
    f.write_bytes(b"abcd")
    os.utime(f, None)
    assert fm.sha256_file(f) == real(b"abcd").hexdigest() and calls          # 바뀌면 다시
