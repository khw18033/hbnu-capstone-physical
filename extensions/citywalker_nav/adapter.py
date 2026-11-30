"""citywalker_nav 팩 어댑터 — 카메라 한 줄기로 「앞으로 가는」 권고 경로점을 낸다 (nav_suggest, 권고 전용).

계약 (extensions/<id>/manifest.yaml · entry "adapter:Adapter"):
  Adapter(cfg: dict, pack_dir: str)
  step(frame_bgr: np.ndarray, ctx: dict) -> dict   nav/1 결과 (nav_stream:<source> 의 data 칸)
  close()

하는 일
  1. 문맥 장: context_interval_s(기본 1 s — 원본 학습 target_fps=1) 마다 한 장씩 과거 장을 쌓고, 맨 끝 자리는
     늘 지금 장으로 바꾼다. DINOv2 CLS 는 장마다 한 번만 계산해 캐시한다 (step 마다 뼈대 한 번 + 해독기).
  2. 좌표 입력: 주행 기록(오도메트리)이 없으면 「지난 4 걸음을 곧게 걸어왔다」고 가정하고,
     목표는 cfg.goal(기본 앞 5 m)이다. ctx.history_xy · ctx.goal_xy(로봇 기준 m)를 주면 그것을 쓴다.
  3. 출력: 모델 좌표(오른쪽, 앞 · 걸음 단위) × step_m → 로봇 기준(x 앞, y 왼쪽, m).
     image_path 는 카메라 높이 · 내림각 · 시야각 「가정값」으로 땅 위 점을 그 장에 투영한 것이다 (보정 아님).

성능 보장 없음 — 원본은 도시 보행 영상(YouTube 1 fps · 640×360)으로 학습했다. 실내 · 어안 · 낮은 시점에서는
맞지 않을 수 있다. 모델은 신뢰도를 내지 않는다 — confidence 는 고정 낮은 값이다 (note 에 밝힌다).
"""
import os
import sys
import time
from collections import deque

import numpy as np
import torch

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:   # 실행기가 파일 경로로 읽어도 같은 폴더 모듈을 찾게
    sys.path.insert(0, _HERE)

from cw_geometry import project_ground  # noqa: E402

PACK_ID = "citywalker_nav"
CAPABILITY = "nav_suggest"

DEFAULTS = {
    "device": "auto",              # auto | cuda | cpu
    "fp16": True,                  # cuda 일 때만
    "context_interval_s": 1.0,     # 문맥 장 간격 (원본 target_fps=1)
    "step_m": 0.5,                 # 한 걸음(모델 단위 1)이 몇 m 인가 — 가정값. 로봇 걸음 속도 × 간격
    "goal": {"x_m": 5.0, "y_m": 0.0},   # 목표 (로봇 기준). 없는 탐색 대신 「앞으로」
    "frame_size": [640, 360],      # 원본 학습 장 크기 — 높이를 맞춘 뒤 가운데 채움/자름
    "camera": {                    # 투영 가정값 (보정 아님)
        "projection": "pinhole",   # pinhole | equidistant(어안)
        "hfov_deg": 90.0,
        "height_m": 0.30,
        "pitch_deg": 0.0,          # 아래로 숙인 각 (+ 아래)
    },
    "confidence": 0.3,             # 모델이 신뢰도를 내지 않아 고정값
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class Adapter:
    def __init__(self, cfg, pack_dir):
        from citywalker_model import CityWalker

        self.cfg = _merge(DEFAULTS, cfg or {})
        dev = self.cfg["device"]
        if dev == "auto":
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = torch.device(dev)
        self.half = bool(self.cfg["fp16"]) and self.device.type == "cuda"
        weights = os.path.join(pack_dir, "weights", "model.safetensors")
        if not os.path.exists(weights):
            raise FileNotFoundError(f"가중치 없음: {weights} — `python -m ds_resources.extensions install {PACK_ID}`")
        model = CityWalker()
        model.load_weights(weights)
        model.eval().to(self.device)
        if self.half:
            model.obs_encoder.half()     # 뼈대만 fp16 — 해독기는 fp32 로 둔다
        self.model = model
        self.T = model.c["context_size"]
        self.hist = deque(maxlen=self.T - 1)   # (ts, cls) 지난 문맥 장
        self.last_push = None

    # ---- 전처리 -------------------------------------------------------------
    def _to_tensor(self, frame_bgr):
        import cv2
        W, H = self.cfg["frame_size"]
        h, w = frame_bgr.shape[:2]
        s = H / float(h)
        img = cv2.resize(frame_bgr, (max(1, round(w * s)), H), interpolation=cv2.INTER_AREA)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        canvas = np.zeros((H, W, 3), np.uint8)
        iw = img.shape[1]
        if iw >= W:
            x0 = (iw - W) // 2
            canvas[:] = img[:, x0:x0 + W]
        else:
            x0 = (W - iw) // 2
            canvas[:, x0:x0 + iw] = img
        t = torch.from_numpy(canvas).permute(2, 0, 1).float().div_(255.0).unsqueeze(0)
        return t.to(self.device)

    def _encode(self, frame_bgr):
        x = self._to_tensor(frame_bgr)
        if self.half:
            x = x.half()
        return self.model.encode(x).float()[0]

    # ---- 좌표 ---------------------------------------------------------------
    def _coords(self, ctx):
        """(T+1, 2) 모델 좌표(오른쪽, 앞 · 걸음 단위): 과거 T 자리 + 목표."""
        step = float(self.cfg["step_m"])
        hist = ctx.get("history_xy")
        if hist and len(hist) >= self.T:
            pts = [(-float(y) / step, float(x) / step) for x, y in hist[-self.T:]]
        else:   # 곧게 걸어왔다는 가정
            pts = [(0.0, -float(self.T - 1 - i)) for i in range(self.T)]
        g = ctx.get("goal_xy")
        gx, gy = (g if g else (self.cfg["goal"]["x_m"], self.cfg["goal"]["y_m"]))
        pts.append((-float(gy) / step, float(gx) / step))
        return torch.tensor(pts, dtype=torch.float32, device=self.device).unsqueeze(0)

    # ---- 계약 ---------------------------------------------------------------
    def step(self, frame_bgr, ctx):
        ctx = ctx or {}
        t0 = time.perf_counter()
        ts = float(ctx.get("ts", time.time()))
        cur = self._encode(frame_bgr)
        past = [c for _, c in self.hist]
        warm = len(past) < self.T - 1
        while len(past) < self.T - 1:     # 모자라면 가장 오래된(없으면 지금) 장으로 채운다
            past.insert(0, past[0] if past else cur)
        obs = torch.stack(past + [cur]).unsqueeze(0)
        wp, arrive = self.model.decode(obs, self._coords(ctx))
        if self.last_push is None or ts - self.last_push >= float(self.cfg["context_interval_s"]):
            self.hist.append((ts, cur))
            self.last_push = ts
        step = float(self.cfg["step_m"])
        wp = wp[0].float().cpu().numpy()
        waypoints = [[round(float(f) * step, 3), round(-float(r) * step, 3)] for r, f in wp]
        H, W = frame_bgr.shape[:2]
        cam = self.cfg["camera"]
        image_path = [p for p in project_ground(waypoints, W, H, cam) if p is not None]
        ms = (time.perf_counter() - t0) * 1000.0
        conf = float(self.cfg["confidence"]) * (0.3 if warm else 1.0)
        note = (f"advisory only · no performance guarantee · confidence is a fixed value (model has none) · "
                f"step_m={step} assumed · image_path uses assumed camera "
                f"({cam.get('projection')}, hfov {cam.get('hfov_deg')}°, h {cam.get('height_m')} m, "
                f"pitch {cam.get('pitch_deg')}°), not calibrated"
                + (" · warmup: context frames padded" if warm else "")
                + ("" if ctx.get("history_xy") else " · no odometry: straight history assumed"))
        return {
            "schema": "nav/1",
            "ts": ts,
            "frame_n": ctx.get("frame_n"),
            "pack": PACK_ID,
            "capability": CAPABILITY,
            "advisory": True,
            "waypoints": waypoints,
            "image_path": image_path,
            "confidence": round(conf, 3),
            "arrive_prob": round(float(torch.sigmoid(arrive[0, 0]).item()), 3),
            "proc_ms": round(ms, 1),
            "note": note,
        }

    def close(self):
        self.model = None
        self.hist.clear()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
