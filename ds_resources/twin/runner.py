"""러너 — 장마다 provider.points → TwinMap.integrate, 1 초마다 delta 를 Redis 로 낸다.

  python -m ds_resources.twin run --provider realsense_depth --replay <녹화 폴더> [--redis URL] [--out DIR]
  python -m ds_resources.twin run --provider realsense_depth --live --source <URL|소스 이름>

- 시간 융합(--fusion, 기본 auto): 깊이가 있는 고정 카메라는 장마다 점을 더하지 않고 화소별로 깊이를 모아
  (fusion.DepthFuser — 녹화본은 median, 실시간은 ema) 깨끗한 깊이 한 장 → 점군 → 지도를 --fuse-every 초마다
  새로 짓고 snapshot 으로 낸다. 장이 쌓일수록 지도가 깨끗해진다. 깊이가 없는 provider(360 등)나 --fusion none 은
  예전처럼 장마다 점을 쌓고(min_hits) 1 초마다 delta 를 낸다.
- 바닥 평면은 처음 --floor-frames 장(기본 5)으로 한 번 정하고 고정한다(카메라가 고정이다). 융합이면 그 장들을
  융합한 깊이로, 아니면 그 장들의 rig 좌표 점으로. 그 장들은 정합 뒤에 그대로 지도에 넣는다.
- Redis: XADD twin_stream:<zone> (필드 data=JSON, MAXLEN ~ 200), 하트비트 SET twin_telemetry:<zone>:<source> (EX 10).
  --snapshot-every 초마다(기본 30) kind=snapshot 도 낸다 — 늦게 붙은 창이 거기서부터 쌓는다. 끝날 때도 snapshot 1 번.
  Redis 가 없거나 끊겨도 지도는 계속 만든다(경고만).
- 끝나면 <out>/map.ply · summary.json.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time

import numpy as np

from . import geometry, sources
from .core import TwinMap
from .fusion import DepthFuser
from .providers import load as load_provider

STREAM_MAXLEN = 200


def stream_key(zone):
    return "twin_stream:%s" % zone


def telemetry_key(zone, source):
    return "twin_telemetry:%s:%s" % (zone, source)


class Publisher:
    """Redis 로 내기 — 없으면 조용히 건너뛴다."""

    def __init__(self, url, zone, source, log=print):
        self.r = None
        self.zone, self.source, self.log = zone, source, log
        self.sent = 0
        self.bytes = 0
        if not url:
            return
        try:
            import redis
            self.r = redis.Redis.from_url(url, socket_timeout=3)
            self.r.ping()
        except Exception as e:                          # redis 모듈이 없거나 서버가 없다
            log("Redis 없음 (%s) — 지도만 만든다" % e)
            self.r = None

    def send(self, msg):
        if self.r is None:
            return None
        data = json.dumps(msg, separators=(",", ":"))
        try:
            mid = self.r.xadd(stream_key(self.zone), {"data": data}, maxlen=STREAM_MAXLEN, approximate=True)
            self.sent += 1
            self.bytes += len(data)
            return mid
        except Exception as e:
            self.log("XADD 실패: %s" % e)
            return None

    def heartbeat(self, info):
        if self.r is None:
            return
        try:
            self.r.set(telemetry_key(self.zone, self.source), json.dumps(info), ex=10)
        except Exception:
            pass


def fit_floor(rig_points, up_hint, max_range=None):
    """rig 좌표 점들로 바닥 → (T_map_rig, normal, d, inlier_ratio). max_range: 이보다 먼 점은 빼고 맞춘다
    (깊이 오차가 거리² 로 커져 먼 바닥이 휘어 보인다)."""
    pts = np.concatenate(rig_points, axis=0) if rig_points else np.zeros((0, 3))
    if max_range:
        near = pts[np.linalg.norm(pts, axis=1) <= max_range]
        if len(near) >= 1000:
            pts = near
    n, d, ratio = geometry.fit_floor_plane(pts, up_hint=up_hint)
    return geometry.T_map_cam_from_floor(n, d), n, d, ratio


def run(args, log=print):
    stop = {"v": False}

    def _sig(*_):
        stop["v"] = True
    try:
        signal.signal(signal.SIGTERM, _sig)
        signal.signal(signal.SIGINT, _sig)               # Ctrl+C · 런처 끄기 — 지금 장까지 지도를 마무리하고 끝낸다
    except ValueError:                                   # 시험에서 다른 스레드로 부를 때
        pass

    if args.replay:
        calib = sources.load_calib(args.replay)
        frames = sources.replay(args.replay, limit=args.limit)
    elif args.live:
        url = sources.resolve_live(args.source)
        if sources.ensure_live(url, log=log):           # 꺼져 있던 깊이 송출을 켰다 — 끝날 때 끈다
            import atexit
            atexit.register(sources.stop_started)
        calib = sources.live_calib(url)
        frames = sources.live(url, fps=args.fps or 5.0, stop=lambda: stop["v"])
    else:
        raise SystemExit("--replay <폴더> 또는 --live --source <소스> 가 필요하다")

    fusion = getattr(args, "fusion", "none") or "none"
    if fusion == "auto":
        fusion = "median" if args.replay else "ema"
    cfg = dict(json.loads(args.provider_cfg) if args.provider_cfg else {})
    if calib is not None:
        cfg.setdefault("calib", calib)
    if fusion != "none":
        cfg.setdefault("grazing_deg", getattr(args, "grazing_deg", 84.0))
        cfg.setdefault("grazing_step", 4)
        cfg.setdefault("stride", 1)          # 융합한 한 장만 점으로 바꾸므로 화소를 다 쓴다
    prov = load_provider(args.provider, cfg)
    source = (args.source_name or (args.source if args.replay else None)
              or getattr(prov, "default_source", None) or args.provider)
    up_hint = getattr(prov, "floor_up_hint", geometry.UP_HINT_OPTICAL)

    tmap = TwinMap(voxel_m=args.voxel, zone=args.zone, map_id=args.map_id,
                   min_hits=1 if fusion != "none" else args.min_hits, max_range_m=args.max_range)
    pub = Publisher(args.redis, args.zone, source, log=log)
    loc = None                       # 위치 특정 (실험) — 로봇(--localize 이름=주소 …)과 둘째 이후 고정 카메라(--also)
    extras = []
    if getattr(args, "also", None):
        from ds_resources.twin import multi
        for spec in args.also:
            ex = multi.ExtraCamera(spec, log=log)
            ex.start()
            extras.append(ex)
    if getattr(args, "localize", None) or extras:
        from ds_resources.twin import localize as lz
        robots = dict(x.split("=", 1) for x in (args.localize or []) if "=" in x)
        loc = lz.RobotLocalizer(robots, publish=lambda m: pub.send(dict(m, zone=args.zone, map_id=tmap.map_id)),
                                log=log, every_s=getattr(args, "localize_every", 1.0))
    extra_at = [0.0]
    kf_at = [0.0]
    out = args.out
    if out:
        os.makedirs(out, exist_ok=True)

    T_map_rig = None
    floor = {}
    pending = []                     # 바닥이 정해지기 전의 장 (rig 점과 함께)
    proc_ms, growth, fuse_ms = [], [], []
    fuser = None
    last_frame = None
    last_fuse = time.time()
    n_frames = 0
    t_start = time.time()
    last_pub = time.time()
    last_snap = time.time()
    gap = 1.0 / args.fps if (args.fps and args.replay) else 0.0

    def integrate(parts, ts):
        new = 0
        for pts, cols, T_rig_cam in parts:
            new += tmap.integrate(source, pts, cols, T_map_rig @ np.asarray(T_rig_cam), ts)
        return new

    def publish(kind="delta"):
        msg = tmap.snapshot() if kind == "snapshot" else tmap.delta()
        if kind == "snapshot" or msg["geometry"]["blocks_added"]:
            pub.send(msg)
        pub.heartbeat({"source": source, "provider": prov.name, "zone": args.zone, "map_id": tmap.map_id,
                       "ts_ms": int(time.time() * 1000), "frames": n_frames, "voxels": tmap.count(),
                       "state": "running" if T_map_rig is not None else "fitting_floor",
                       "proc_ms_mean": round(float(np.mean(proc_ms[-20:])), 1) if proc_ms else None})

    def set_floor(rig, n_used, ts):
        nonlocal T_map_rig, floor
        T_map_rig, nrm, d, ratio = fit_floor(rig, up_hint, args.floor_range)
        floor = {"normal_rig": [round(float(v), 5) for v in nrm], "d_m": round(d, 4),
                 "camera_height_m": round(d, 4), "inlier_ratio": round(ratio, 4),
                 "frames_used": n_used, "T_map_rig": np.round(T_map_rig, 6).tolist()}
        tmap.set_source_pose(source, T_map_rig, frame="%s/rig" % source, method="floor_plane",
                             provider=prov.name, ts_ms=ts)
        log("바닥 정합: 카메라 높이 %.3f m · 인라이어 %.1f%% · 장 %d" % (d, ratio * 100, n_used))

    def refresh_keyframes(frame):
        """로봇 위치 특정용 지도 키프레임을 가끔 새로 만든다 (지도 쪽 장이 바뀌므로)"""
        nonlocal loc
        if loc is None or T_map_rig is None or time.time() - kf_at[0] < getattr(args, "keyframe_every", 30.0):
            return
        kf_at[0] = time.time()
        from ds_resources.twin import localize as lz
        from ds_resources.twin import register as rg
        groups = [(lz.views_of(prov, frame), T_map_rig)] + [(ex.views(), ex.T) for ex in extras if ex.T is not None]
        try:
            n = loc.set_keyframes(groups)
        except rg.MatchUnavailable as e:
            log("위치 특정을 끈다 (로봇 위치 · 둘째 카메라 자동 정합) — %s" % e)
            loc = None
            return
        if n and loc.thread is None and loc.robots:
            loc.start()
            log("로봇 위치 특정 시작 (실험): %s · 지도 키프레임 %d" % (", ".join(loc.robots), n))

    def step_extras():
        """둘째 이후 고정 카메라 — 자세를 찾거나 점을 더한다 (가끔)"""
        if not extras or T_map_rig is None or loc is None or time.time() - extra_at[0] < getattr(args, "also_every", 3.0):
            return
        extra_at[0] = time.time()
        for ex in extras:
            try:
                was = ex.T is None
                ex.step(tmap, loc)
                if was and ex.T is not None:
                    kf_at[0] = 0.0                     # 놓였으면 그 카메라 장도 키프레임에 넣는다
            except Exception as e:  # noqa: BLE001 — 한 카메라 문제로 지도가 멈추지 않게
                log("%s: %s" % (ex.name, e))

    def rebuild():
        """융합한 깊이 한 장으로 지도를 새로 짓고 snapshot 을 낸다."""
        t1 = time.time()
        fused_frame = dict(last_frame, depth_m=fuser.fused())
        parts = prov.points(fused_frame)
        if T_map_rig is None:
            set_floor([geometry.transform(np.asarray(T), p) for p, _, T in parts], fuser.n, last_frame["ts_ms"])
        tmap.clear()
        integrate(parts, last_frame["ts_ms"])
        fuse_ms.append((time.time() - t1) * 1000)
        growth.append([n_frames, tmap.count()])
        for ex in extras:
            ex.reintegrate(tmap)                       # 지도를 새로 지었으니 다른 고정 카메라의 점도 다시
        publish("snapshot")
        refresh_keyframes(fused_frame)
        step_extras()

    for frame in frames:
        if stop["v"]:
            break
        t0 = time.time()
        if fuser is None and fusion != "none":
            if frame.get("depth_m") is None:                # 깊이 없는 provider — 예전 방식
                log("깊이가 없다 — 시간 융합 없이 장마다 쌓는다")
                fusion = "none"
                tmap.min_hits = args.min_hits
            else:
                fuser = DepthFuser(fusion, window=args.fuse_window)
        if fuser is not None:
            fuser.add(frame["depth_m"])
            last_frame = frame
            n_frames += 1
            now = time.time()
            if (T_map_rig is None and fuser.n >= args.floor_frames) or \
                    (T_map_rig is not None and now - last_fuse >= args.fuse_every):
                rebuild()
                last_fuse = time.time()
            proc_ms.append((time.time() - t0) * 1000)
            if args.verbose and n_frames % 25 == 0:
                log("장 %d · 복셀 %d · %.0f ms/장 · 융합 %s" % (n_frames, tmap.count(), np.mean(proc_ms[-25:]),
                                                        fuser.stats()))
            if gap:
                time.sleep(max(0.0, gap - (time.time() - t0)))
            continue
        parts = prov.points(frame)
        if T_map_rig is None:
            pending.append((frame["ts_ms"], parts))
            if len(pending) >= args.floor_frames:
                rig = [geometry.transform(np.asarray(T), p) for _, ps in pending for p, _, T in ps]
                set_floor(rig, len(pending), frame["ts_ms"])
                for ts, ps in pending:
                    integrate(ps, ts)
                pending = []
        else:
            integrate(parts, frame["ts_ms"])
            refresh_keyframes(frame)
            step_extras()
        n_frames += 1
        dt = (time.time() - t0) * 1000
        proc_ms.append(dt)
        growth.append([n_frames, tmap.count()])
        now = time.time()
        if T_map_rig is not None and now - last_pub >= args.publish_every:
            publish("snapshot" if now - last_snap >= args.snapshot_every else "delta")
            if now - last_snap >= args.snapshot_every:
                last_snap = now
            last_pub = now
        if args.verbose and n_frames % 25 == 0:
            st = tmap.stats()
            log("장 %d · 복셀 %d · %.0f ms/장" % (n_frames, st["voxels"], np.mean(proc_ms[-25:])))
        if gap:
            time.sleep(max(0.0, gap - (time.time() - t0)))

    if fuser is not None and fuser.n:
        rebuild()                                           # 끝: 모든 장을 모은 최종 지도 (snapshot 포함)
    else:
        if T_map_rig is None and pending:                  # 장이 floor_frames 보다 적었다
            rig = [geometry.transform(np.asarray(T), p) for _, ps in pending for p, _, T in ps]
            set_floor(rig, len(pending), pending[-1][0])
            for ts, ps in pending:
                integrate(ps, ts)
        if T_map_rig is not None:
            publish("snapshot")

    if loc is not None:
        loc.close()
    for ex in extras:
        ex.close()
    st = tmap.stats()
    wall = time.time() - t_start
    summary = {"provider": prov.name, "source": source, "zone": args.zone, "map_id": tmap.map_id,
               "input": args.replay or args.source, "frames": n_frames, "voxels": st["voxels"],
               "voxels_seen": st["voxels_seen"], "blocks": st["blocks"], "voxel_m": args.voxel,
               "min_hits": tmap.min_hits, "points_in": st["points_in"], "fusion": fusion,
               "fusion_stats": fuser.stats() if fuser is not None else None,
               "fuse_ms_mean": round(float(np.mean(fuse_ms)), 1) if fuse_ms else None, "rebuilds": len(fuse_ms),
               "max_range_m": args.max_range,
               "proc_ms_mean": round(float(np.mean(proc_ms)), 1) if proc_ms else None,
               "proc_ms_p95": round(float(np.percentile(proc_ms, 95)), 1) if proc_ms else None,
               "wall_s": round(wall, 2), "floor": floor, "voxel_growth": growth[::max(1, len(growth) // 30)] + growth[-1:],
               "redis": {"stream": stream_key(args.zone), "messages": pub.sent, "bytes": pub.bytes} if pub.r else None,
               "localize": loc.stats if loc is not None else None,
               "extra_cameras": {ex.name: {"placed": ex.T is not None, "method": ex.method,
                                           "T_map_rig": np.round(ex.T, 5).tolist() if ex.T is not None else None}
                                 for ex in extras}}
    if out:
        summary["ply_points"] = tmap.to_ply(os.path.join(out, "map.ply"))
        with open(os.path.join(out, "summary.json"), "w") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
    log("끝: 장 %d · 복셀 %d · %.1f ms/장 · 바닥 인라이어 %s" % (
        n_frames, st["voxels"], summary["proc_ms_mean"] or 0, floor.get("inlier_ratio")))
    return tmap, summary


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin", description="디지털 트윈 지도 (고정 카메라 1개)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="지도를 만들고 twin_stream 으로 낸다")
    r.add_argument("--provider", required=True, help="realsense_depth | mono360_depth | …")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--replay", help="녹화 폴더")
    g.add_argument("--live", action="store_true", help="--source 에서 실시간으로")
    r.add_argument("--source", help="live: URL 또는 소스 이름 / replay: 지도에 적을 소스 이름")
    r.add_argument("--source-name", help="지도에 적을 소스 이름 (기본: provider 의 default_source)")
    r.add_argument("--redis", default=os.environ.get("REDIS_URL"), help="redis://… (없으면 내지 않는다)")
    r.add_argument("--zone", default="zoneA")
    r.add_argument("--map-id")
    r.add_argument("--fps", type=float, default=5.0, help="replay 속도 · live 당김 속도 (0 = 최대)")
    r.add_argument("--viewer", choices=["rerun", "none"], default="none", help="rerun: 3D 창을 따로 띄운다")
    r.add_argument("--out", help="map.ply · summary.json 을 쓸 폴더")
    r.add_argument("--voxel", type=float, default=0.025)
    r.add_argument("--fusion", choices=["auto", "median", "ema", "none"], default="auto",
                   help="고정 카메라 시간 융합: auto = 녹화본 median · 실시간 ema, none = 장마다 점을 쌓는 예전 방식")
    r.add_argument("--fuse-every", type=float, default=2.0, help="융합: 지도를 새로 지어 snapshot 을 내는 간격(초)")
    r.add_argument("--localize", nargs="*", metavar="이름=주소",
                   help="(실험) 지도 위에 위치를 낼 로봇과 그 최근 장 주소, 예) ep-001=http://127.0.0.1:10004/frame")
    r.add_argument("--also", nargs="*", metavar="provider=소스",
                   help="같은 지도에 더할 고정 카메라, 예) realsense_depth=realsense mono360_depth=http://127.0.0.1:10001/stream")
    r.add_argument("--also-every", type=float, default=3.0, help="더한 고정 카메라를 처리하는 간격(초)")
    r.add_argument("--localize-every", type=float, default=1.0, help="로봇 위치 특정 간격(초)")
    r.add_argument("--keyframe-every", type=float, default=30.0, help="위치 특정용 지도 키프레임을 새로 만드는 간격(초)")
    r.add_argument("--fuse-window", type=int, default=48, help="median 융합이 쥐는 장 수 (저수지 표본)")
    r.add_argument("--grazing-deg", type=float, default=84.0,
                   help="융합: 시선과 이 각보다 벌어진 면의 화소를 버린다 (0 = 끔)")
    r.add_argument("--min-hits", type=int, default=2, help="--fusion none: 몇 장에서 보여야 지도에 올리나 (잡음 거르기)")
    r.add_argument("--max-range", type=float, default=None,
                   help="카메라에서 이 거리(m) 넘는 점은 버린다 (realsense_depth 는 provider 가 기본 4 m 로 자른다)")
    r.add_argument("--floor-frames", type=int, default=5, help="바닥 정합에 쓸 처음 장 수")
    r.add_argument("--floor-range", type=float, default=4.0, help="바닥 정합에 쓸 점의 최대 거리(m)")
    r.add_argument("--publish-every", type=float, default=1.0)
    r.add_argument("--snapshot-every", type=float, default=30.0)
    r.add_argument("--limit", type=int, help="replay 앞 N 장만")
    r.add_argument("--provider-cfg", help="provider cfg JSON (예: '{\"stride\": 3}')")
    r.add_argument("-v", "--verbose", action="store_true")
    return ap


def spawn_viewer(args, log=print):
    """--viewer rerun: 3D 창을 다른 프로세스로 띄운다 (.venvs/twin 의 파이썬이 있으면 그것으로)."""
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    py = os.environ.get("DS_TWIN_PYTHON")
    for cand in ([py] if py else []) + [os.path.join(root, ".venvs", "twin", "bin", "python"), sys.executable]:
        if cand and os.path.exists(cand):
            py = cand
            break
    cmd = [py, "-m", "ds_resources.twin.viewer", "--stream", stream_key(args.zone)]
    if args.redis:
        cmd += ["--redis", args.redis]
    log("3D 창: %s" % " ".join(cmd))
    return subprocess.Popen(cmd, cwd=root)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "run":
        viewer = spawn_viewer(args) if args.viewer == "rerun" else None
        try:
            run(args)
        finally:
            if viewer is not None:
                print("3D 창은 그대로 둔다 (pid %d) — 창을 닫으면 끝난다" % viewer.pid)
    return 0
