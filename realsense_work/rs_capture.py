#!/usr/bin/env python3
"""RealSense D455 깊이 녹화 — 디지털 트윈 지도용 RGB-D 묶음을 만든다 (pi6 에서 ~/rs_venv 로 돈다).

왜 이 모양인가
- 컬러 이미저는 `realsense-mjpeg.service`(:8090, V4L2 /dev/video4) 가 쥐고 있고 가시화가 그 스트림을 쓴다.
  그래서 SDK 로는 **깊이만** 연다(동시에 된다 — README 의 SDK 절 실측). 컬러는 같은 순간의 :8090 MJPEG
  최신 장을 받아 짝짓는다. 서비스는 멈추거나 재시작하지 않는다.
- 깊이는 spatial → temporal → hole filling 필터를 **모든 장에** 건다(temporal 은 연속 장이 있어야 효과가 있다).
  저장은 --fps 간격으로만 한다.
- 보정값(깊이·컬러 intrinsics, 깊이→컬러 extrinsics, 깊이 축척)은 SDK 가 장치에서 읽는다 — 컬러 스트림을 열지
  않아도 프로파일에서 읽힌다.

  ~/rs_venv/bin/python rs_capture.py [--seconds 60] [--fps 5] [--out ~/rs_rec] [--mjpeg http://127.0.0.1:8090/stream/1]
  ~/rs_venv/bin/python rs_capture.py --serve 8092 --seconds 0 --no-save     # 실시간 송출만 (트윈 러너 --live)

--preset NAME: 깊이 visual preset (default · high_accuracy · high_density · medium_density · hand · custom).
  주지 않으면 장치에 있는 그대로 둔다. 바꿨으면 끝날 때 원래 프리셋으로 되돌린다(다음에 여는 쪽이 놀라지 않게).
  high_accuracy: 확신이 낮은 화소를 비워 빈 곳이 늘지만 튀는 깊이가 준다 (트윈 지도 비교 — docs/디지털_트윈_지도.md).
--filters LIST: 쉼표로 (기본 spatial,temporal,hole_filling). hole_filling 은 빈 화소를 왼쪽 값으로 채워
  가로 줄무늬 이상값을 만든다 — 시간 융합만 할 거면 spatial,temporal 로 녹화해도 된다. none = 필터 없이.

--serve PORT: 같은 짝(깊이 PNG16 + 컬러 JPEG)을 HTTP 로도 낸다 — GET /calib (JSON), GET /rgbd
  ([u32 머리 길이][머리 JSON {n, sensor_ts_ms, host_ts, depth_len, color_len}][깊이 PNG][컬러 JPEG]), GET /health.
  --seconds 0 이면 끝없이 돈다.

결과: <out>/<YYYYMMDD_HHMMSS>_rgbd/{frames/<n>.jpg, depth/<n>.png (uint16, mm), rgbd.jsonl, calib.json}
  rgbd.jsonl 한 줄: {n, host_ts, sensor_ts_ms, frame_file, depth_file, color_host_ts, color_seq, color_age_ms}
"""
import argparse
import json
import os
import struct
import threading
from http import server
import time
import urllib.request

import cv2
import numpy as np
import pyrealsense2 as rs


class MjpegLatest:
    """MJPEG 스트림을 계속 읽어 가장 최근 JPEG 과 받은 시각을 쥔다."""

    def __init__(self, url):
        self.url = url
        self.lock = threading.Lock()
        self.jpeg, self.host_ts, self.meta = None, None, None
        self.stop = False
        self.errors = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.stop:
            try:
                with urllib.request.urlopen(self.url, timeout=5) as r:
                    while not self.stop:
                        line = r.readline()
                        if not line:
                            break
                        if not line.startswith(b"--"):
                            continue
                        headers = {}
                        while True:
                            h = r.readline().strip()
                            if not h:
                                break
                            k, _, v = h.decode("utf-8", "replace").partition(":")
                            headers[k.strip().lower()] = v.strip()
                        n = int(headers.get("content-length", "0"))
                        data = r.read(n) if n else b""
                        ts = time.time()
                        meta = None
                        if "frame-meta" in headers:
                            try:
                                meta = json.loads(headers["frame-meta"])
                            except ValueError:
                                meta = None
                        with self.lock:
                            self.jpeg, self.host_ts, self.meta = data, ts, meta
            except Exception:                    # 끊기면 잠깐 쉬고 다시 붙는다
                self.errors += 1
                time.sleep(0.5)

    def latest(self):
        with self.lock:
            return self.jpeg, self.host_ts, self.meta


def intr_dict(i):
    return {"width": i.width, "height": i.height, "fx": i.fx, "fy": i.fy, "ppx": i.ppx, "ppy": i.ppy,
            "model": str(i.model).split(".")[-1], "coeffs": list(i.coeffs)}


def read_calib(profile, depth_sensor, color_w, color_h):
    dprof = profile.get_stream(rs.stream.depth).as_video_stream_profile()
    calib = {"device": {}, "depth_scale_m": depth_sensor.get_depth_scale(),
             "depth": intr_dict(dprof.get_intrinsics())}
    dev = profile.get_device()
    for k, info in (("name", rs.camera_info.name), ("serial", rs.camera_info.serial_number),
                    ("firmware", rs.camera_info.firmware_version)):
        try:
            calib["device"][k] = dev.get_info(info)
        except RuntimeError:
            pass
    # 컬러 프로파일은 스트림을 열지 않고 목록에서 찾는다 (:8090 서비스가 같은 해상도를 쓴다)
    for s in dev.query_sensors():
        for p in s.get_stream_profiles():
            if p.stream_type() != rs.stream.color:
                continue
            vp = p.as_video_stream_profile()
            if vp.width() == color_w and vp.height() == color_h:
                calib["color"] = intr_dict(vp.get_intrinsics())
                e = dprof.get_extrinsics_to(vp)
                R = np.array(e.rotation, dtype=float).reshape(3, 3, order="F")   # librealsense 는 열 우선
                T = np.eye(4)
                T[:3, :3] = R
                T[:3, 3] = e.translation
                calib["T_color_depth"] = T.tolist()
                calib["_T_color_depth_doc"] = "p_color = T_color_depth @ p_depth (m, 광학 좌표)"
                break
        if "color" in calib:
            break
    return calib


class Latest:
    packet, calib, n = None, b"{}", -1


def serve(port):
    class H(server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/rgbd"):
                body, ctype = Latest.packet, "application/octet-stream"
            elif self.path.startswith("/calib"):
                body, ctype = Latest.calib, "application/json"
            elif self.path.startswith("/health"):
                body, ctype = json.dumps({"n": Latest.n}).encode(), "application/json"
            else:
                body, ctype = None, None
            if body is None:
                self.send_response(404 if ctype is None else 503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = server.ThreadingHTTPServer(("0.0.0.0", port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("깊이 송출 http://0.0.0.0:%d/rgbd · /calib" % port, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--fps", type=float, default=5.0)
    ap.add_argument("--out", default=os.path.expanduser("~/rs_rec"))
    ap.add_argument("--mjpeg", default="http://127.0.0.1:8090/stream/1")
    ap.add_argument("--color-size", default="1280x720")
    ap.add_argument("--warmup", type=float, default=2.0, help="자동 노출·temporal 필터가 자리 잡을 시간(저장 안 함)")
    ap.add_argument("--serve", type=int, default=0, help="이 포트로 최신 짝을 HTTP 로 낸다 (트윈 --live)")
    ap.add_argument("--no-save", action="store_true", help="파일로 남기지 않는다 (--serve 와 함께)")
    ap.add_argument("--preset", help="깊이 visual preset (예: high_accuracy) — 끝나면 원래대로 되돌린다")
    ap.add_argument("--filters", default="spatial,temporal,hole_filling", help="깊이 후처리 (쉼표, none = 없음)")
    a = ap.parse_args()
    cw, ch = (int(x) for x in a.color_size.split("x"))

    name = time.strftime("%Y%m%d_%H%M%S") + "_rgbd"
    root = os.path.join(a.out, name)
    os.makedirs(os.path.join(root, "frames"), exist_ok=True)
    os.makedirs(os.path.join(root, "depth"), exist_ok=True)

    color = MjpegLatest(a.mjpeg)

    pipe = rs.pipeline()
    cfg = rs.config()
    cfg.enable_stream(rs.stream.depth, 848, 480, rs.format.z16, 15)   # 깊이만 — 컬러는 :8090 이 쥐고 있다
    profile = pipe.start(cfg)
    dsensor = profile.get_device().first_depth_sensor()
    preset_before = None
    if a.preset:
        preset_before = dsensor.get_option(rs.option.visual_preset)
        dsensor.set_option(rs.option.visual_preset, float(int(getattr(rs.rs400_visual_preset, a.preset))))
    preset_now = dsensor.get_option_value_description(rs.option.visual_preset,
                                                      dsensor.get_option(rs.option.visual_preset))
    names = [] if a.filters in ("", "none") else [f.strip() for f in a.filters.split(",") if f.strip()]
    known = {"spatial": rs.spatial_filter, "temporal": rs.temporal_filter, "hole_filling": rs.hole_filling_filter}
    bad = [f for f in names if f not in known]
    if bad:
        pipe.stop()
        raise SystemExit("모르는 필터: %s (spatial · temporal · hole_filling)" % bad)
    calib = read_calib(profile, dsensor, cw, ch)
    calib["filters"] = names
    calib["capture"] = {"depth_size": [848, 480], "depth_fps_req": 15, "save_fps": a.fps, "mjpeg": a.mjpeg,
                        "preset": preset_now}
    with open(os.path.join(root, "calib.json"), "w") as f:
        json.dump(calib, f, ensure_ascii=False, indent=1)
    Latest.calib = json.dumps(calib).encode()
    if a.serve:
        serve(a.serve)

    chain = [known[f]() for f in names]
    gap = 1.0 / a.fps
    t0 = time.time()
    last_save = 0.0
    n = 0
    stats = {"depth_frames": 0, "saved": 0, "no_color": 0, "filter_ms": []}
    jl = open(os.path.join(root, "rgbd.jsonl"), "w")
    try:
        while a.seconds <= 0 or time.time() - t0 < a.seconds + a.warmup:
            fs = pipe.wait_for_frames(5000)
            d = fs.get_depth_frame()
            if not d:
                continue
            host_ts = time.time()
            stats["depth_frames"] += 1
            tf = time.time()
            f = d
            for flt in chain:
                f = flt.process(f)
            stats["filter_ms"].append((time.time() - tf) * 1000)
            if host_ts - t0 < a.warmup or host_ts - last_save < gap:
                continue
            jpeg, cts, meta = color.latest()
            if jpeg is None:
                stats["no_color"] += 1
                continue
            last_save = host_ts
            depth = np.asanyarray(f.get_data()).copy()
            dfile, cfile = "depth/%d.png" % n, "frames/%d.jpg" % n
            ok, dpng = cv2.imencode(".png", depth)
            dpng = dpng.tobytes()
            if not a.no_save:
                with open(os.path.join(root, dfile), "wb") as fo:
                    fo.write(dpng)
                with open(os.path.join(root, cfile), "wb") as fo:
                    fo.write(jpeg)
            if a.serve:
                head = json.dumps({"n": n, "sensor_ts_ms": d.get_timestamp(), "host_ts": host_ts,
                                   "depth_len": len(dpng), "color_len": len(jpeg)}).encode()
                Latest.packet = struct.pack("<I", len(head)) + head + dpng + jpeg
                Latest.n = n
            rec = {"n": n, "host_ts": round(host_ts, 4), "sensor_ts_ms": round(d.get_timestamp(), 3),
                   "ts_domain": str(d.get_frame_timestamp_domain()).split(".")[-1],
                   "frame_file": cfile, "depth_file": dfile,
                   "color_host_ts": round(cts, 4), "color_age_ms": round((host_ts - cts) * 1000, 1),
                   "color_seq": (meta or {}).get("sequence_id"), "color_ts": (meta or {}).get("timestamp"),
                   "depth_valid_ratio": round(float((depth > 0).mean()), 4)}
            if not a.no_save:
                jl.write(json.dumps(rec) + "\n")
                jl.flush()
            n += 1
    finally:
        if preset_before is not None:
            try:
                dsensor.set_option(rs.option.visual_preset, preset_before)
            except Exception as e:                      # 장치가 빠졌다 등 — 알리기만
                print("프리셋 되돌리기 실패: %s" % e)
        pipe.stop()
        color.stop = True
        jl.close()
    fm = stats.pop("filter_ms")
    stats["saved"] = n
    stats["filter_ms_mean"] = round(float(np.mean(fm)), 1) if fm else None
    stats["depth_fps"] = round(stats["depth_frames"] / (time.time() - t0), 2)
    stats["mjpeg_errors"] = color.errors
    with open(os.path.join(root, "capture_stats.json"), "w") as f:
        json.dump(stats, f, indent=1)
    print(root)
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
