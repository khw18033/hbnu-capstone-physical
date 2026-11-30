#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ext_device_runner.py — 외부 기능 팩 하나를 **기기 단계**(파이 · CPU)에서 돌리는 혼자 도는 실행체 (2026-11-30).

ext_image.py 가 만드는 팩 이미지(ds-ext-<id>:<태그>) 안에 /ds/ext_runner.py 로 들어가고, 팩은 /ds/ext/<id>/ 에 있다.
ds_resources 를 import 하지 않는다 — 기기 이미지(ds-device-runner)에 있는 것만 쓴다: 표준 라이브러리 + numpy · cv2 ·
redis · PyYAML, 그리고 같은 이미지의 vision/device_stage.py (카메라 입력 FrameInput · ProcStat 을 그대로 다시 쓴다).
호스트에서도 그대로 돈다(저장소의 vision/ 을 찾는다) — 팩 venv 의 python 으로 불러도 된다.

입력  device_stage.py 와 같다: 카메라 HTTP(MJPEG, --camera-url URL | auto) → 안 되면 Redis camera_stream:<소스>.
출력  Redis nav_stream:<소스> (팩 manifest outputs.stream, maxlen 300) — 필드 data = JSON (공용 계약 2):
        {schema "nav/1", ts, frame_n, pack, capability, advisory: true, waypoints, image_path,
         drivable_mask_png_b64?, confidence, note?,
         runtime: {proc_ms, rss_mb, cpu_pct, via, node, width, height, unit_id}}   ← runtime 은 계약에 더한 칸
      어댑터가 낸 칸 중 _ 로 시작하는 것(그림용 마스크 등)은 싣지 않는다.
하트비트 cpu_telemetry:<UNIT_ID> (TTL 60초, schema dstel/1) — device_stage 와 같은 모양(컨트롤러가 running 판정).

  python ds_resources/ext_device_runner.py --pack extensions/twinlite_drivable --source pi13 \
      --redis redis://127.0.0.1:6380/15 --fps 2 --camera-url none

안전: 이것은 **권고만** 낸다(advisory: true). 로봇에 어떤 명령도 보내지 않는다.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import signal
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
TEL_SCHEMA = "dstel/1"
NAV_SCHEMA = "nav/1"
HEARTBEAT_S = 5.0
TELEMETRY_TTL_S = 60


def log(msg):
    print(time.strftime("%H:%M:%S"), "[ext]", msg, flush=True)


def find_vision_dir():
    """device_stage.py 가 있는 곳: DS_VISION_DIR → /ds/vision (이미지) → 저장소 vision/"""
    here = Path(__file__).resolve().parent
    for d in (os.environ.get("DS_VISION_DIR"), "/ds/vision", str(here.parent / "vision"), str(here / "vision")):
        if d and (Path(d) / "device_stage.py").exists():
            return d
    return None


def load_device_stage():
    d = find_vision_dir()
    if not d:
        raise ImportError("vision/device_stage.py 를 찾지 못했다 (DS_VISION_DIR 로 알려 주세요)")
    spec = importlib.util.spec_from_file_location("ds_device_stage", str(Path(d) / "device_stage.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_manifest(pack_dir):
    import yaml
    with open(Path(pack_dir) / "manifest.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_adapter(pack_dir, manifest, cfg):
    """manifest entry 「모듈:클래스」 를 팩 폴더에서 읽어 Adapter(cfg, pack_dir) 를 만든다"""
    mod_name, _, cls_name = (manifest.get("entry") or "adapter:Adapter").partition(":")
    path = Path(pack_dir) / (mod_name.replace(".", "/") + ".py")
    spec = importlib.util.spec_from_file_location("ds_ext_%s_%s" % (manifest.get("id", "pack"), mod_name), str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(pack_dir)))
    spec.loader.exec_module(mod)
    return getattr(mod, cls_name or "Adapter")(cfg, str(pack_dir))


def nav_record(out, manifest, frame_n, now=None):
    """어댑터 결과 → 공용 계약 nav/1 (빠진 칸은 기본값, _ 칸은 버림)"""
    now = time.time() if now is None else now
    rec = {"schema": NAV_SCHEMA, "ts": datetime.fromtimestamp(now, KST).isoformat(timespec="milliseconds"),
           "ts_unix": round(now, 3), "frame_n": frame_n, "pack": manifest.get("id"),
           "capability": manifest.get("capability"), "advisory": True,
           "waypoints": None, "image_path": [], "confidence": 0.0}
    for k, v in (out or {}).items():
        if not str(k).startswith("_") and k not in ("schema", "advisory", "pack", "capability"):
            rec[k] = v
    rec["advisory"] = True                         # 어댑터가 무엇을 내든 권고다
    try:
        rec["confidence"] = max(0.0, min(1.0, float(rec.get("confidence") or 0.0)))
    except (TypeError, ValueError):
        rec["confidence"] = 0.0
    return rec


class ExtRunner:
    def __init__(self, r, ds, adapter, manifest, a, camera_url):
        self.r, self.ds, self.adapter, self.m, self.a = r, ds, adapter, manifest, a
        self.fps = max(0.2, min(10.0, float(a.fps)))
        stream = ((manifest.get("outputs") or {}).get("stream") or "nav_stream")
        self.out_key = "%s:%s" % (stream, a.source)
        self.unit_id = a.unit_id or os.environ.get("UNIT_ID") or "%s.ext.%s@%s" % (
            manifest.get("capability"), manifest.get("id"), a.source)
        self.tel_key = "cpu_telemetry:" + self.unit_id
        self.node = os.environ.get("NODE_NAME") or socket.gethostname()
        self.inp = ds.FrameInput(r, a.source, camera_url, a.max_age)
        self.stat = ds.ProcStat()
        self.frames, self.win_ms, self.win_n, self.win_t = 0, [], 0, time.time()
        self.last_cpu, self.error, self.stopping = 0.0, None, False

    def heartbeat(self, force=False):
        now = time.time()
        if not force and now - self.win_t < HEARTBEAT_S:
            return
        dt = now - self.win_t
        self.last_cpu = self.stat.cpu_pct()
        doc = {"ts": now, "schema": TEL_SCHEMA, "unit_id": self.unit_id, "source": self.a.source,
               "function": self.m.get("capability"), "stage": "device", "model": "ext:%s" % self.m.get("id"),
               "node": self.node, "via": self.inp.via, "frames": self.frames, "window_s": round(dt, 2),
               "fps": round(self.win_n / dt, 2) if dt > 0 else None, "fps_target": self.fps,
               "proc_ms_p50": self.ds.pctl(self.win_ms, 0.5), "proc_ms_p90": self.ds.pctl(self.win_ms, 0.9),
               "cpu_pct": self.last_cpu, "rss_mb": self.ds.ProcStat.rss_mb(), "error": self.error}
        try:
            self.r.set(self.tel_key, json.dumps(doc, ensure_ascii=False), ex=TELEMETRY_TTL_S)
        except Exception as e:  # noqa: BLE001
            log("하트비트를 못 씀 (%s)" % e)
        self.win_ms, self.win_n, self.win_t = [], 0, now

    def process(self, fr):
        import cv2
        import numpy as np
        t0 = time.perf_counter()
        img = cv2.imdecode(np.frombuffer(fr["jpeg"], np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            self.error = "JPEG 을 못 풀었다"
            return None
        out = self.adapter.step(img, {"source": self.a.source, "frame_seq": fr.get("seq"), "via": fr.get("via")})
        proc_ms = (time.perf_counter() - t0) * 1000.0
        self.frames += 1
        rec = nav_record(out, self.m, self.frames)
        h, w = img.shape[:2]
        rec["runtime"] = {"proc_ms": round(proc_ms, 1), "rss_mb": self.ds.ProcStat.rss_mb(), "cpu_pct": self.last_cpu,
                          "via": fr.get("via"), "node": self.node, "width": w, "height": h, "unit_id": self.unit_id,
                          "frame_seq": fr.get("seq"), "stream_entry_id": fr.get("entry_id")}
        self.r.xadd(self.out_key, {"data": json.dumps(rec, ensure_ascii=False)}, maxlen=self.a.maxlen, approximate=True)
        self.win_n += 1
        self.win_ms.append(proc_ms)
        self.error = None
        return rec

    def run(self):
        period = 1.0 / self.fps
        t_end = time.time() + self.a.seconds if self.a.seconds else None
        log("팩 %s (%s) · 소스 %s · %.1f fps · 입력 %s → %s" % (self.m.get("id"), self.m.get("capability"),
            self.a.source, self.fps, self.inp.url or "redis", self.out_key))
        self.heartbeat(force=True)
        while not self.stopping:
            t0 = time.time()
            fr = None
            try:
                fr = self.inp.next()
                if fr is not None:
                    self.process(fr)
                    if self.a.max_frames and self.frames >= self.a.max_frames:
                        break
            except Exception as e:  # noqa: BLE001 — 어댑터 · Redis 오류로 죽지 않는다(하트비트에 남긴다)
                if self.error is None:
                    log("처리 실패: %s" % e)
                self.error = str(e)[:200]
                time.sleep(1.0)
            try:
                self.heartbeat()
            except Exception:  # noqa: BLE001
                pass
            if t_end and time.time() >= t_end:
                break
            wait = period - (time.time() - t0) if fr is not None else min(0.05, period)
            if wait > 0:
                time.sleep(wait)
        self.heartbeat(force=True)
        self.inp.close()


def parse_args(argv=None):
    env = os.environ.get
    ap = argparse.ArgumentParser(description="외부 기능 팩 기기 단계 실행체 (권고만 낸다)")
    ap.add_argument("--pack", default=env("DS_EXT_PACK"), help="팩 폴더 (manifest.yaml 이 있는 곳)")
    ap.add_argument("--source", default=env("DS_SOURCE"), required=env("DS_SOURCE") is None)
    ap.add_argument("--redis", default=env("REDIS_URL") or "redis://127.0.0.1:6380/0")
    ap.add_argument("--fps", type=float, default=float(env("DS_FPS") or 2))
    ap.add_argument("--camera-url", default=env("DS_CAMERA") or "auto", help="auto | none(Redis 만) | URL")
    ap.add_argument("--cfg", default=env("DS_EXT_CFG"), help="Adapter cfg JSON (manifest config 위에 덮어씀)")
    ap.add_argument("--max-age", type=float, default=5.0)
    ap.add_argument("--maxlen", type=int, default=300)
    ap.add_argument("--unit-id", default=None)
    ap.add_argument("--max-frames", type=int, default=0)
    ap.add_argument("--seconds", type=float, default=0.0, help="이만큼 돌고 끝낸다 (0=끝없이)")
    a = ap.parse_args(argv)
    if not a.pack:
        ap.error("--pack (또는 DS_EXT_PACK) 이 필요하다")
    return a


def main(argv=None):
    a = parse_args(argv)
    try:
        import cv2
        cv2.setNumThreads(1)
    except ImportError:
        pass
    ds = load_device_stage()
    m = load_manifest(a.pack)
    cfg = dict(m.get("config") or {})
    if a.cfg:
        cfg.update(json.loads(a.cfg))
    import redis
    r = redis.Redis.from_url(a.redis, socket_connect_timeout=3, socket_timeout=10)
    t0 = time.perf_counter()
    adapter = load_adapter(a.pack, m, cfg)
    log("어댑터 준비 %.0f ms" % ((time.perf_counter() - t0) * 1000))
    run = ExtRunner(r, ds, adapter, m, a, ds.pick_camera_url(a.camera_url, a.source))

    def _stop(*_):
        run.stopping = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        run.run()
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
