# -*- coding: utf-8 -*-
"""twinlite_drivable 어댑터 — 경로 뽑기 · 투영 · (가중치가 있으면) 실제 추론. 가중치가 없으면 그 시험만 건너뛴다."""
import importlib.util
import os
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("twinlite_adapter", str(HERE / "adapter.py"))
ad = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ad)


def test_letterbox_keeps_ratio_and_pads():
    img = np.zeros((480, 640, 3), np.uint8)
    lb, r, (left, top), (nw, nh) = ad.letterbox(img, (384, 640))
    assert lb.shape == (384, 640, 3)
    assert (nw, nh) == (512, 384) and r == pytest.approx(0.8)
    assert left == 64 and top == 0


def test_path_follows_corridor_up_the_middle():
    m = np.zeros((200, 300), np.uint8)
    m[60:, 100:200] = 1                      # 가운데 띠 (위 30% 는 막힘)
    pts = ad.path_from_mask(m, rows=10)
    assert len(pts) >= 5
    assert all(100 <= u < 200 for u, _ in pts)
    assert pts[0][1] > pts[-1][1]            # 아래 → 위
    assert pts[-1][1] >= 60


def test_path_picks_nearest_region_and_stops_when_gone():
    m = np.zeros((100, 300), np.uint8)
    m[70:, 200:260] = 1                      # 가운데가 아닌 오른쪽 영역만, 아래쪽만
    pts = ad.path_from_mask(m, rows=8)
    assert pts and all(200 <= u < 260 for u, _ in pts)
    assert min(v for _, v in pts) >= 70
    assert ad.path_from_mask(np.zeros((100, 300), np.uint8)) == []


def test_narrow_runs_are_ignored():
    m = np.zeros((100, 300), np.uint8)
    m[:, 148:152] = 1                        # 폭 4 px (< 6%)
    assert ad.path_from_mask(m) == []


def test_ground_projection_flat_floor():
    cam = {"height_m": 0.5, "pitch_deg": 30, "hfov_deg": 90}
    w, h = 640, 480
    p = ad.pixel_to_ground(w / 2, h / 2, w, h, cam)   # 광축이 30° 아래 → 앞 0.5/tan30 ≈ 0.866 m
    assert p[0] == pytest.approx(0.866, abs=0.01) and p[1] == pytest.approx(0.0, abs=1e-6)
    left = ad.pixel_to_ground(w / 4, h * 0.9, w, h, cam)
    assert left[1] > 0                        # 그림 왼쪽 = 로봇 왼쪽(+y)
    assert ad.pixel_to_ground(w / 2, 0, w, h, {"height_m": 0.5, "pitch_deg": 0, "hfov_deg": 90}) is None   # 지평선 위


def test_mask_png_roundtrip():
    import base64
    m = np.zeros((90, 320), np.uint8)
    m[45:, :] = 1
    b = ad.mask_png_b64(m, max_w=160)
    back = cv2.imdecode(np.frombuffer(base64.b64decode(b), np.uint8), cv2.IMREAD_GRAYSCALE)
    assert back.shape == (45, 160) and back[-1].max() == 255 and back[0].max() == 0


WEIGHT = HERE / "weights" / "twinlitenetplus_nano_384x640.onnx"


@pytest.mark.skipif(not WEIGHT.exists(), reason="가중치 없음 — export_onnx.py 로 준비")
def test_adapter_runs_on_a_frame():
    pytest.importorskip("onnxruntime")
    a = ad.Adapter({"model": WEIGHT.name, "threads": 1, "camera": {"height_m": 0.3, "pitch_deg": 15}}, str(HERE))
    img = np.full((360, 480, 3), 90, np.uint8)
    img[200:, :] = (80, 80, 80)
    out = a.step(img, {"want_mask": True})
    assert set(out) >= {"waypoints", "image_path", "confidence", "drivable_mask_png_b64", "note", "_mask"}
    assert out["_mask"].shape == (360, 480)
    assert 0.0 <= out["confidence"] <= 1.0
    for u, v in out["image_path"]:
        assert 0 <= u < 480 and 0 <= v < 360
    a.close()


def test_missing_weight_is_a_clear_error(tmp_path):
    pytest.importorskip("onnxruntime")
    with pytest.raises(FileNotFoundError):
        ad.Adapter({"model": "nope.onnx"}, str(tmp_path))
