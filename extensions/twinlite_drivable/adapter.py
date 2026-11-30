# -*- coding: utf-8 -*-
"""TwinLiteNet+ 주행 가능 영역 → 권고 경로 (nav_suggest 의 둘째 Provider, 2026-11-30).

외부 기능 팩 계약(extensions/<id>/manifest.yaml · Adapter)에 맞춘 어댑터다. numpy · onnxruntime(CPU) · opencv 만 쓴다
— torch 가 없다. 파이(arm64, GPU 없음)에서도 같은 파일이 돈다(기기 단계).

모델: TwinLiteNet+ (github.com/chequanghuy/TwinLiteNetPlus, MIT) 를 ONNX 로 내보낸 것(export_onnx.py).
  입력 images  1x3x384x640 RGB 0~1 (원본 demo 의 letterbox, 채움 114)
  출력 drivable 1x2x384x640 (0 = 배경, 1 = 주행 가능 — 두 칸 점수, argmax) · lane 1x2x384x640 (차선 — 여기서는 안 쓴다)

권고 경로 (가정 — 성능 보장 없음)
  마스크 아래쪽 가운데에서 시작해 위로 올라가며, 줄마다 「바로 아래 줄의 중심을 품는(없으면 가장 가까운) 주행 가능
  구간」의 가운데를 잇는다. 구간이 좁아지거나(min_run_frac) 끊기면 멈춘다. 그 픽셀 점을 image_path 로 낸다.
  waypoints(미터)는 카메라 기하(cfg.camera: height_m · pitch_deg · hfov_deg)를 줄 때만 평평한 바닥 가정으로 투영한다.
  주지 않으면 null — 픽셀 경로만 낸다. BDD100K(도로 주행 영상)로 학습한 모델이라 실내·보도에서는 잘 안 맞는다.
"""
from __future__ import annotations

import base64
import math
import os

import cv2
import numpy as np

NOTE = ("TwinLiteNet+ 주행 가능 영역(BDD100K 도로 학습)의 아래쪽 중앙선을 따라 뽑은 권고 경로 — 가정이며 성능을 "
        "보장하지 않는다. 실내·보도에서는 틀리기 쉽다. 이동 명령이 아니다(advisory).")


def letterbox(img, new_hw=(384, 640), color=(114, 114, 114)):
    """원본 demo 와 같은 비율 유지 + 가운데 채움. → (채운 그림, 비율 r, (왼쪽 채움, 위 채움), (새 w, 새 h))"""
    h, w = img.shape[:2]
    r = min(new_hw[0] / h, new_hw[1] / w)
    nw, nh = int(round(w * r)), int(round(h * r))
    dw, dh = (new_hw[1] - nw) / 2.0, (new_hw[0] - nh) / 2.0
    if (nw, nh) != (w, h):
        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return img, r, (left, top), (nw, nh)


def path_from_mask(mask, rows=12, bottom_frac=0.95, top_frac=0.35, min_run_frac=0.06):
    """주행 가능 마스크(HxW, 0/1) 아래쪽 중앙에서 위로 경로 점 [(u, v), ...] 을 뽑는다 (픽셀, 아래 → 위).

    시작: 맨 아래 줄 근처에서 그림 가운데를 품는(없으면 가장 가까운) 구간. 줄마다 직전 중심에 가장 가까운 구간을
    고르고, 구간 폭이 그림 폭 × min_run_frac 보다 좁거나 없으면 멈춘다."""
    h, w = mask.shape[:2]
    if h < 2 or w < 2:
        return []
    m = (mask > 0).astype(np.uint8)
    y0, y1 = int(h * bottom_frac), int(h * top_frac)
    ys = np.linspace(y0, y1, max(2, int(rows))).round().astype(int)
    cx = (w - 1) / 2.0
    min_run = max(2, int(w * min_run_frac))
    pts = []
    for y in ys:
        row = m[min(max(y, 0), h - 1)]
        d = np.diff(np.concatenate(([0], row, [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)   # 구간 [s, e)
        runs = [(s, e) for s, e in zip(starts, ends) if e - s >= min_run]
        if not runs:
            break
        inside = [(s, e) for s, e in runs if s <= cx < e]
        s, e = inside[0] if inside else min(runs, key=lambda se: min(abs(se[0] - cx), abs(se[1] - 1 - cx)))
        if pts and not inside and min(abs(s - cx), abs(e - 1 - cx)) > w * 0.15:
            break                                    # 옆으로 크게 튀면 다른 영역 — 멈춘다
        cx = (s + e - 1) / 2.0
        pts.append((float(cx), float(y)))
    if len(pts) >= 3:                                # 줄마다 흔들리는 중심을 이웃 셋 평균으로 고른다 (끝점은 그대로)
        us = [p[0] for p in pts]
        pts = [pts[0]] + [((us[i - 1] + us[i] + us[i + 1]) / 3.0, pts[i][1]) for i in range(1, len(pts) - 1)] + [pts[-1]]
    return pts


def pixel_to_ground(u, v, w, h, cam):
    """평평한 바닥 가정의 핀홀 투영: 픽셀 (u, v) → 로봇 기준 (x 앞, y 왼쪽) 미터. 지평선 위면 None.
    cam = {height_m, pitch_deg(아래로 +), hfov_deg}. 왜곡 · 바닥 기울기 무시."""
    hfov = math.radians(float(cam.get("hfov_deg", 62.2)))
    f = (w / 2.0) / math.tan(hfov / 2.0)
    pitch = math.radians(float(cam.get("pitch_deg", 0.0)))
    hgt = float(cam.get("height_m", 0.3))
    xc, yc = (u - w / 2.0) / f, (v - h / 2.0) / f          # 카메라 좌표 광선 (오른쪽, 아래, 앞=1)
    down = yc * math.cos(pitch) + math.sin(pitch)            # 로봇 좌표로 돌린 아래 성분
    fwd = math.cos(pitch) - yc * math.sin(pitch)
    if down <= 1e-6:
        return None
    t = hgt / down
    x, y = fwd * t, -xc * t
    if x <= 0 or x > float(cam.get("max_range_m", 8.0)):
        return None
    return [round(x, 3), round(y, 3)]


def mask_png_b64(mask, max_w=160):
    """작게 줄인 0/255 PNG (오버레이용) — base64 문자열"""
    h, w = mask.shape[:2]
    if w > max_w:
        mask = cv2.resize(mask, (max_w, max(1, int(round(h * max_w / w)))), interpolation=cv2.INTER_NEAREST)
    ok, buf = cv2.imencode(".png", (mask > 0).astype(np.uint8) * 255)
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else None


class Adapter:
    """cfg (manifest 의 config 기본값 위에 덮어씀)
      model      weights/ 안의 ONNX 파일 이름 (기본 twinlitenetplus_nano_384x640.onnx)
      threads    onnxruntime intra-op 스레드 (기본 DS_CPU_M 을 1000 으로 나눠 올림, 1~4)
      rows · min_run_frac · top_frac   경로 뽑기 (path_from_mask)
      camera     {height_m, pitch_deg, hfov_deg, max_range_m} — 있으면 waypoints(미터)를 낸다
      mask_png   true 면 drivable_mask_png_b64 를 낸다 (기본 true, max_w 160)
    """

    def __init__(self, cfg: dict, pack_dir: str):
        import onnxruntime as ort
        self.cfg = dict(cfg or {})
        name = self.cfg.get("model") or "twinlitenetplus_nano_384x640.onnx"
        path = name if os.path.isabs(name) else os.path.join(pack_dir, "weights", name)
        if not os.path.exists(path):
            raise FileNotFoundError("가중치가 없다: %s (팩 준비: export_onnx.py — README)" % path)
        so = ort.SessionOptions()
        thr = self.cfg.get("threads")
        if not thr:
            cpu_m = int(os.environ.get("DS_CPU_M") or 0)
            thr = max(1, min(4, -(-cpu_m // 1000))) if cpu_m else 2
        so.intra_op_num_threads = int(thr)
        so.inter_op_num_threads = 1
        for k in ("session.intra_op.allow_spinning", "session.inter_op.allow_spinning"):
            try:
                so.add_session_config_entry(k, "0")      # 쉬는 동안 코어를 돌리지 않게 (device_stage 와 같다)
            except Exception:  # noqa: BLE001
                pass
        self.sess = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        self.in_name = inp.name
        shp = inp.shape
        self.in_hw = (int(shp[2]) if isinstance(shp[2], int) else 384, int(shp[3]) if isinstance(shp[3], int) else 640)
        self.model_name = os.path.basename(path)

    def infer_mask(self, frame_bgr):
        """→ (마스크 HxW uint8 0/1 원본 크기, 주행 가능 확률 HxW float32 원본 크기)"""
        h, w = frame_bgr.shape[:2]
        lb, r, (left, top), (nw, nh) = letterbox(frame_bgr, self.in_hw)
        x = lb[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        da = self.sess.run(None, {self.in_name: np.ascontiguousarray(x)})[0][0]       # 2xHxW
        da = da[:, top:top + nh, left:left + nw]
        e = np.exp(da - da.max(axis=0, keepdims=True))
        prob = (e[1] / e.sum(axis=0)).astype(np.float32)
        prob = cv2.resize(prob, (w, h), interpolation=cv2.INTER_LINEAR)
        return (prob > 0.5).astype(np.uint8), prob

    def step(self, frame_bgr: np.ndarray, ctx: dict) -> dict:
        h, w = frame_bgr.shape[:2]
        mask, prob = self.infer_mask(frame_bgr)
        c = self.cfg
        pts = path_from_mask(mask, rows=int(c.get("rows", 12)), top_frac=float(c.get("top_frac", 0.35)),
                             min_run_frac=float(c.get("min_run_frac", 0.06)))
        image_path = [[round(u, 1), round(v, 1)] for u, v in pts]
        cam = c.get("camera")
        waypoints = None
        if cam and pts:
            wp = [pixel_to_ground(u, v, w, h, cam) for u, v in pts]
            waypoints = [p for p in wp if p is not None] or None
        # 확신도: 경로 위 주행 가능 확률 평균 × 경로 길이 비율(그림 아래 65% 중 얼마나 올라갔나) — 어림이다
        if pts:
            pp = [float(prob[int(v), int(u)]) for u, v in pts]
            span = (pts[0][1] - pts[-1][1]) / max(1.0, h * 0.6)
            conf = float(np.mean(pp)) * min(1.0, max(0.0, span))
        else:
            conf = 0.0
        out = {"waypoints": waypoints, "image_path": image_path, "confidence": round(conf, 3),
               "drivable_ratio": round(float(mask.mean()), 4), "model": self.model_name,
               "kind": ["drivable_mask", "waypoints"], "note": NOTE}
        if c.get("mask_png", True):
            out["drivable_mask_png_b64"] = mask_png_b64(mask, int(c.get("mask_png_max_w", 160)))
        if ctx is not None and ctx.get("want_mask"):
            out["_mask"] = mask                          # 그림 그리기용 (스트림에는 안 실음 — 실행기가 _ 칸을 뺀다)
        return out

    def close(self):
        self.sess = None
