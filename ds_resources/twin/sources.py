"""장 읽기 — 녹화 폴더(replay) 또는 살아 있는 송출(live) 을 provider 가 먹는 frame dict 로 바꾼다.

frame = {"color_bgr": ndarray|None, "depth_m": ndarray|None, "ts_ms": int, "n": int, "meta": dict}

replay 폴더 모양 (먼저 맞는 것):
  1) rgbd.jsonl + calib.json        — RealSense 녹화 (realsense_work/rs_capture.py). depth/<n>.png uint16 × depth_scale_m
  2) *.jsonl 의 frame_file 줄들       — 컬러만 (360 녹화 등). depth_m = None
  3) frames/*.jpg 또는 폴더 안 그림    — 컬러만, 이름 순
live:
  http(s)://…/rgbd 를 내는 깊이 송출 (rs_capture.py --serve) — /calib 과 /rgbd 를 당긴다
  http(s)://…/stream/… MJPEG       — 컬러만
  소스 이름                         — config/hosts.json 의 주소 + 기본 포트 8092 (rs_capture --serve)
"""
from __future__ import annotations

import glob
import json
import os
import re
import struct
import time
import urllib.request

import cv2
import numpy as np

IMG_EXT = (".jpg", ".jpeg", ".png")
LIVE_RGBD_PORT = 8092


def _num_key(path):
    m = re.findall(r"\d+", os.path.basename(path))
    return (int(m[-1]) if m else 0, path)


def load_calib(folder):
    p = os.path.join(folder, "calib.json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return None


def _read_jsonl(path):
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def _resolve(folder, rel):
    """녹화 줄의 파일 경로 → 실제 경로. 데이터 서버 녹화(frames.jsonl)는 stream_data 뿌리 기준
    ('cam360/<run>/frames/x.jpg') 이라 폴더의 위쪽 폴더들과 폴더/frames/<이름> 도 찾아본다."""
    cands = [os.path.join(folder, rel)]
    up = folder
    for _ in range(3):
        up = os.path.dirname(up)
        cands.append(os.path.join(up, rel))
    cands.append(os.path.join(folder, "frames", os.path.basename(rel)))
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]


def replay(folder, *, limit=None):
    """녹화 폴더 → frame 들 (생성기)."""
    folder = os.path.abspath(folder)
    calib = load_calib(folder) or {}
    scale = float(calib.get("depth_scale_m", 0.001))
    rgbd = os.path.join(folder, "rgbd.jsonl")
    if os.path.exists(rgbd):
        recs = _read_jsonl(rgbd)
    else:
        recs = []
        for j in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
            recs = [r for r in _read_jsonl(j) if r.get("frame_file")]
            if recs:
                break
        if not recs:
            imgs = [p for p in glob.glob(os.path.join(folder, "frames", "*")) if p.lower().endswith(IMG_EXT)]
            if not imgs:
                imgs = [p for p in glob.glob(os.path.join(folder, "*")) if p.lower().endswith(IMG_EXT)]
            recs = [{"n": i, "frame_file": os.path.relpath(p, folder)} for i, p in enumerate(sorted(imgs, key=_num_key))]
    for i, r in enumerate(recs):
        if limit is not None and i >= limit:
            break
        color = depth = None
        if r.get("frame_file"):
            color = cv2.imread(_resolve(folder, r["frame_file"]), cv2.IMREAD_COLOR)
        if r.get("depth_file"):
            d = cv2.imread(os.path.join(folder, r["depth_file"]), cv2.IMREAD_UNCHANGED)
            if d is not None:
                depth = d.astype(np.float32) * scale
        if r.get("sensor_ts_ms"):
            ts = int(r["sensor_ts_ms"])
        elif r.get("host_ts"):
            ts = int(float(r["host_ts"]) * 1000)
        elif r.get("received_at"):                   # 데이터 서버 녹화 (frames.jsonl) — 받은 시각
            try:
                from datetime import datetime
                ts = int(datetime.fromisoformat(r["received_at"]).timestamp() * 1000)
            except ValueError:
                ts = int(r.get("ts_ms", i))
        else:
            ts = int(r.get("ts_ms", i))
        yield {"color_bgr": color, "depth_m": depth, "ts_ms": ts, "n": int(r.get("n", i)),
               "meta": {"record": r, "folder": folder, "calib": calib}}


def resolve_live(source, hosts_path=None):
    """소스 이름 → http://<주소>:8092 (URL 이면 그대로)."""
    if re.match(r"^https?://", source):
        return source.rstrip("/")
    for p in (hosts_path, "config/hosts.json", "hosts.local.json"):
        if p and os.path.exists(p):
            with open(p) as f:
                hosts = json.load(f)
            ip = hosts.get(source) if isinstance(hosts, dict) else None
            if isinstance(ip, dict):
                ip = ip.get("host") or ip.get("ip")
            if ip:
                return "http://%s:%d" % (ip, LIVE_RGBD_PORT)
    raise ValueError("live 소스 주소를 모른다: %r (URL 을 주거나 config/hosts.json 에 적어라)" % source)


#: 깊이 송출이 꺼져 있으면 그 파이에 SSH 로 켠다 (rs_capture.py --serve — 영상 서비스 realsense-mjpeg 는 건드리지 않는다).
#: 파이 사용자 · 명령은 환경변수로 바꾼다. 비밀번호는 쓰지 않는다 — SSH 키가 있어야 한다
RGBD_SERVE_CMD = os.environ.get(
    "DS_RGBD_SERVE_CMD",
    "~/rs_venv/bin/python ~/rs_capture.py --serve %d --seconds 0 --no-save" % LIVE_RGBD_PORT)
_STARTED = []


def _ssh(host, cmd, timeout=20):
    import subprocess
    user = os.environ.get("DS_PI_USER", "physical")
    # accept-new: 처음 보는 기기는 키를 등록하고 접속, 키가 바뀐 기기는 거부한다
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "StrictHostKeyChecking=accept-new",
                           "%s@%s" % (user, host), cmd],
                          capture_output=True, text=True, timeout=timeout)


def ensure_live(url, wait_s=30.0, log=print, ssh=None):
    """깊이 송출(:8092)이 응답하지 않으면 그 파이에 켠다 → 켰으면 True. 이미 돌고 있으면 False.
    켠 것은 프로그램이 끝날 때 stop_started() 가 끈다(이미 돌던 것은 그대로 둔다)"""
    from urllib.parse import urlparse
    try:
        _get(url + "/health", timeout=3.0)
        return False
    except Exception:  # noqa: BLE001 — 꺼져 있다
        pass
    u = urlparse(url)
    if u.port != LIVE_RGBD_PORT:
        return False
    ssh = ssh or _ssh
    log("깊이 송출 %s 이 꺼져 있어 그 파이에 켭니다 (%s)" % (url, RGBD_SERVE_CMD))
    # 돌고 있나는 포트로 본다 — pgrep -f 는 이 명령줄 자체(실행 명령이 들어 있다)와 맞아 버린다
    r = ssh(u.hostname, "ss -ltn | grep -q ':%d ' || (setsid nohup %s > /tmp/ds_rgbd_serve.log 2>&1 < /dev/null &)"
            % (LIVE_RGBD_PORT, RGBD_SERVE_CMD))
    if r.returncode != 0:
        raise RuntimeError("깊이 송출을 켜지 못함 (ssh %s): %s — 파이에서 직접: %s"
                           % (u.hostname, (r.stderr or r.stdout).strip()[:200], RGBD_SERVE_CMD))
    t0 = time.time()
    while time.time() - t0 < wait_s:
        try:
            _get(url + "/health", timeout=3.0)
            _STARTED.append(u.hostname)
            log("깊이 송출 켜짐 (%.0f 초)" % (time.time() - t0))
            return True
        except Exception:  # noqa: BLE001
            time.sleep(1.0)
    tail = ssh(u.hostname, "tail -5 /tmp/ds_rgbd_serve.log").stdout.strip()
    raise RuntimeError("깊이 송출이 %d 초 안에 응답하지 않음 — 파이 로그 /tmp/ds_rgbd_serve.log: %s" % (wait_s, tail[-300:]))


def stop_started(ssh=None):
    """ensure_live 가 켠 깊이 송출만 끈다"""
    ssh = ssh or _ssh
    while _STARTED:
        host = _STARTED.pop()
        try:
            ssh(host, "pkill -TERM -f '[r]s_capture.py --serve' || true", timeout=10)
        except Exception:  # noqa: BLE001 — 끝내는 길이라 막지 않는다
            pass


def _get(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def parse_rgbd_packet(data):
    """rs_capture --serve 의 /rgbd 응답: [u32 머리 길이][머리 JSON][깊이 PNG][컬러 JPEG]."""
    (hl,) = struct.unpack("<I", data[:4])
    head = json.loads(data[4:4 + hl])
    off = 4 + hl
    dpng = data[off:off + head["depth_len"]]
    off += head["depth_len"]
    jpg = data[off:off + head.get("color_len", 0)]
    return head, dpng, jpg


def live(url, *, fps=5.0, stop=None):
    """깊이 송출(/calib · /rgbd) 이나 MJPEG(/stream) 에서 장을 당긴다 (생성기, 끊기면 다시 붙는다)."""
    if "/stream" in url:
        yield from _live_mjpeg(url, fps=fps, stop=stop)
        return
    calib = json.loads(_get(url + "/calib"))
    scale = float(calib.get("depth_scale_m", 0.001))
    last_n = None
    gap = 1.0 / fps if fps else 0.0
    while not (stop and stop()):
        t = time.time()
        try:
            head, dpng, jpg = parse_rgbd_packet(_get(url + "/rgbd"))
        except Exception:
            time.sleep(1.0)
            continue
        if head.get("n") != last_n:
            last_n = head.get("n")
            d = cv2.imdecode(np.frombuffer(dpng, np.uint8), cv2.IMREAD_UNCHANGED)
            c = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR) if jpg else None
            yield {"color_bgr": c, "depth_m": None if d is None else d.astype(np.float32) * scale,
                   "ts_ms": int(head.get("sensor_ts_ms") or time.time() * 1000), "n": int(head.get("n", 0)),
                   "meta": {"record": head, "calib": calib, "url": url}}
        time.sleep(max(0.0, gap - (time.time() - t)))


def live_calib(url):
    if "/stream" in url:
        return None
    return json.loads(_get(url + "/calib"))


def _live_mjpeg(url, *, fps, stop):
    gap = 1.0 / fps if fps else 0.0
    n = 0
    last = 0.0
    while not (stop and stop()):
        cap = cv2.VideoCapture(url)
        while cap.isOpened() and not (stop and stop()):
            ok, img = cap.read()
            if not ok:
                break
            now = time.time()
            if now - last < gap:
                continue
            last = now
            yield {"color_bgr": img, "depth_m": None, "ts_ms": int(now * 1000), "n": n, "meta": {"url": url}}
            n += 1
        cap.release()
        time.sleep(1.0)
