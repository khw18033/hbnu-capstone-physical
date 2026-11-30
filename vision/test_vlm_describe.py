"""상황 분석(VLM) 창 스크립트 — 모델 없이 입력 · 기록 모양만 본다"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vlm_describe as vd  # noqa: E402


class FakeRedis:
    def __init__(self, items):
        self.items = items

    def xrevrange(self, key, count=1):
        return self.items.get(key, [])[:count]


def test_latest_frame_and_record():
    import cv2
    ok, buf = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))
    r = FakeRedis({"camera_stream:pi12": [(b"5-0", {b"image": buf.tobytes()})]})
    eid, img = vd.latest(r, "pi12")
    assert eid == "5-0" and img.shape == (8, 8, 3)
    assert vd.latest(r, "nobody") is None
    rec = vd.record("pi12", "사람 없음", 1234.5, "q", eid)
    assert rec["source"] == "pi12" and rec["model"] == "qwen3_vl_2b" and rec["stream_entry_id"] == "5-0"
    assert "situation" not in vd.question("situation")          # 미리 정한 질문은 글로 바뀐다
    assert vd.question("직접 쓴 질문") == "직접 쓴 질문"
