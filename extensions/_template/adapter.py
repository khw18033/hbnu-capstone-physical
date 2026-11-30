"""틀 팩 — 그림 아래 가운데에서 위로 곧게 뻗는 권고선을 낸다 (모델 없음, numpy 도 필요 없음).

계약: Adapter(cfg, pack_dir) · step(frame_bgr, ctx) -> dict · close().
돌려줄 칸: waypoints([[x_m, y_m], …] 로봇 기준 x 앞 · y 왼쪽 미터, 모르면 None) · image_path([[u, v], …] 그 장 픽셀) ·
confidence(0~1) · note(선택) · drivable_mask_png_b64(선택).
"""


class Adapter:
    def __init__(self, cfg, pack_dir):
        self.reach = float(cfg.get("reach", 0.45))

    def step(self, frame_bgr, ctx):
        h, w = frame_bgr.shape[:2]
        top = h * (1.0 - self.reach)
        path = [[w / 2.0, h - 1.0 - (h - 1.0 - top) * i / 4.0] for i in range(5)]
        return {"waypoints": None, "image_path": path, "confidence": 0.0,
                "note": "틀 팩 — 보정 없이 가운데 직진선만 (거리 모름)"}

    def close(self):
        pass
