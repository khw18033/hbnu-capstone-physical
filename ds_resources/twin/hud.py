"""트윈 상태판(HUD) — 러너가 1 초마다 kind "hud" 로 낸다. 3D 창이 글과 시계열로 그린다.

  sources: 소스마다 비전 결과 fps (최근 10 초 vision_stream:<소스>:* 항목 수 / 10, 모델 중 가장 많은 것)와
           지연 lag_ms (가장 최근 결과의 lag_ms 칸, 없으면 지금 − 그 항목 시각)
  gpu_mb · gpu_total_mb: nvidia-smi (2 초에 한 번만 묻고, 없으면 None)
  voxels · frames: 지도 복셀 수와 처리한 장 수
  extras: 둘째 이후 고정 카메라가 지도에 놓였는지, localize: 로봇 위치 특정 시도 · 성공 수
새 의존 없음 (redis 객체는 러너가 넘긴다, 없으면 sources 값은 None).
"""
from __future__ import annotations

import json
import subprocess
import time

WINDOW_S = 10.0
MAX_ENTRIES = 600          # 한 모델에서 10 초에 읽을 최대 항목 수 (60 fps)
GPU_EVERY_S = 2.0

_gpu = {"at": 0.0, "val": None}


def nvidia_smi():
    """→ (used_mb, total_mb) 또는 None. 첫 GPU 만."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=2).stdout
        used, total = [int(float(v)) for v in out.strip().splitlines()[0].split(",")[:2]]
        return used, total
    except Exception:  # noqa: BLE001 — GPU 가 없거나 명령이 없다
        return None


def gpu_memory(probe=None, now=None):
    """2 초 안에 다시 부르면 저장해 둔 값. probe: 시험용 () → (used, total) | None"""
    now = time.time() if now is None else now
    if _gpu["at"] and now - _gpu["at"] < GPU_EVERY_S:
        return _gpu["val"]
    _gpu["at"] = now
    _gpu["val"] = (probe or nvidia_smi)()
    return _gpu["val"]


def _s(x):
    return x.decode("utf-8", "replace") if isinstance(x, bytes) else x


def source_rate(r, src, now_ms=None):
    """→ {"fps": float|None, "lag_ms": float|None} — 그 소스의 결과가 없으면 둘 다 None"""
    if r is None:
        return {"fps": None, "lag_ms": None}
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    lo = "%d-0" % int(now_ms - WINDOW_S * 1000)
    best, latest = None, None                           # latest: (시각 ms, 항목 필드)
    for k in r.scan_iter(match="vision_stream:%s:*" % src, count=200):
        try:
            got = r.xrange(_s(k), min=lo, max="+", count=MAX_ENTRIES)
        except Exception:  # noqa: BLE001 — 스트림이 아닌 키
            continue
        if not got:
            continue
        n = len(got)
        best = n if best is None else max(best, n)
        eid, f = got[-1]
        t = int(_s(eid).split("-")[0])
        if latest is None or t > latest[0]:
            latest = (t, f)
    if best is None:
        return {"fps": None, "lag_ms": None}
    lag = None
    raw = latest[1].get(b"result") if b"result" in latest[1] else latest[1].get("result")
    try:
        v = json.loads(raw).get("lag_ms") if raw is not None else None
        lag = float(v) if isinstance(v, (int, float)) else None
    except (TypeError, ValueError, AttributeError):
        lag = None
    if lag is None:
        lag = max(0.0, now_ms - latest[0])
    return {"fps": round(best / WINDOW_S, 2), "lag_ms": round(lag, 1)}


def collect(r, sources, tmap, n_frames, extras, loc, gpu_probe=None):
    """→ hud 메시지 dict (계약 twin/1 kind "hud")"""
    now = time.time()
    srcs = {}
    for s in sources or []:
        try:
            srcs[s] = source_rate(r, s, now * 1000)
        except Exception:  # noqa: BLE001 — Redis 가 잠깐 끊겨도 상태판은 낸다
            srcs[s] = {"fps": None, "lag_ms": None}
    g = gpu_memory(gpu_probe, now)
    try:
        voxels = int(tmap.count()) if tmap is not None else 0
    except Exception:  # noqa: BLE001
        voxels = 0
    ex = {getattr(e, "name", str(i)): {"method": getattr(e, "method", None), "placed": getattr(e, "T", None) is not None}
          for i, e in enumerate(extras or [])}
    lz = {}
    if loc is not None:
        for name, st in (getattr(loc, "stats", None) or {}).items():
            lz[name] = {"tries": int(st.get("tries", 0)), "ok": int(st.get("ok", 0))}
    return {"kind": "hud", "schema": "twin/1", "ts_ms": int(now * 1000), "sources": srcs,
            "gpu_mb": g[0] if g else None, "gpu_total_mb": g[1] if g else None,
            "voxels": voxels, "frames": int(n_frames), "extras": ex, "localize": lz}
