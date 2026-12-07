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
- 관제 부가 메시지(Redis 가 있을 때): --hud-every 초마다 kind "hud"(소스 fps · 지연 · GPU · 복셀, hud.py),
  --coverage-every 초마다 kind "coverage"(바닥 칸별 보인 횟수, coverage.py — --labels 의 시야로),
  --zones 파일이 있으면 탐지 이름이 날 때마다 kind "zones"(구역 경보, zones.py).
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


FLOOR_ITERS = 5000      # RANSAC 시도 — 1000 이면 360 지도에서 책상 · 기운 면을 바닥으로 잡는 일이 잦았다(시드마다 0.78~1.85 m)


def _label_cam(prov, calib):
    """탐지 이름용 카메라 모델 — 360 은 등장방형, RealSense 는 컬러 보정값(탐지 해상도에 맞춰 비례)"""
    if getattr(prov, "name", "") == "mono360_depth":
        return {"kind": "pano"}
    c = (calib or {}).get("color") if isinstance(calib, dict) else None
    return {"kind": "pinhole", "intr": c if isinstance(c, dict) and "fx" in c else None, "hfov_deg": 87.0}


LOW_BAND_PCT, LOW_BAND_M, LOW_BAND_RANGE_M = 97.0, 0.25, 8.0


def fit_floor(rig_points, up_hint, max_range=None, max_tilt_deg=40.0, iters=FLOOR_ITERS, lowest_band=False):
    """rig 좌표 점들로 바닥 → (T_map_rig, normal, d, inlier_ratio). max_range: 이보다 먼 점은 빼고 맞춘다
    (깊이 오차가 거리² 로 커져 먼 바닥이 휘어 보인다)."""
    pts = np.concatenate(rig_points, axis=0) if rig_points else np.zeros((0, 3))
    if lowest_band and len(pts):
        # 수평인 카메라(360): 바닥은 가장 낮은 면이다 — 카메라 아래 깊이의 97 백분위 ±0.25 m 띠의 점으로만 맞춘다.
        # 전체로 맞추면 책상 · 기운 면을 바닥으로 잡아 시드마다 0.6~1.9 m 로 흔들렸다(같은 자리 녹화본 셋)
        up = np.asarray(up_hint, np.float64)
        up = up / np.linalg.norm(up)
        P = pts[np.linalg.norm(pts, axis=1) <= LOW_BAND_RANGE_M]
        below = -(P @ up)
        h = np.percentile(below, LOW_BAND_PCT)
        band = P[np.abs(below - h) < LOW_BAND_M]
        if len(band) >= 1000:
            n, d, ratio = geometry.fit_floor_plane(band, up_hint=up_hint, max_tilt_deg=max_tilt_deg, iters=iters)
            near = pts[np.linalg.norm(pts, axis=1) <= (max_range or LOW_BAND_RANGE_M)]
            ratio = float((np.abs(near @ n + d) < 0.03).mean()) if len(near) else ratio
            return geometry.T_map_cam_from_floor(n, d), n, d, ratio
    if max_range:
        near = pts[np.linalg.norm(pts, axis=1) <= max_range]
        if len(near) >= 1000:
            pts = near
    n, d, ratio = geometry.fit_floor_plane(pts, up_hint=up_hint, max_tilt_deg=max_tilt_deg, iters=iters)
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
    if args.provider == "mono360_depth" and getattr(args, "mask_people", True):
        mf = person_mask_fn(log)                        # 사람: 배경 층이면 배경으로 올리지 않게 막고, 아니면 지도 점에서 뺀다
        if mf is not None:
            cfg.setdefault("mask_fn", mf)
    prov = load_provider(args.provider, cfg)
    source = (args.source_name or (args.source if args.replay else None)
              or getattr(prov, "default_source", None) or args.provider)
    up_hint = getattr(prov, "floor_up_hint", geometry.UP_HINT_OPTICAL)

    # ---- 맵 묶음 (twin_map/1): 이어 쓰기 · 중간 저장 (persist.py, mapstore.py)
    from ds_resources.twin import mapstore, persist
    maps_root = getattr(args, "maps_dir", None) or os.environ.get("DS_TWIN_MAPS") or persist.DEFAULT_ROOT
    pkg = persist.open_resume(getattr(args, "resume", None), maps_root, args.zone, log=log)
    if pkg is not None and not pkg.keyframes:
        log("불러온 맵에 키프레임이 없어 카메라 자리를 확인할 수 없다 — 새 맵으로 시작")
        pkg = None
    map_id = args.map_id or ((pkg.manifest or {}).get("map_id") if pkg is not None else None)
    tmap = TwinMap(voxel_m=args.voxel, zone=args.zone, map_id=map_id,
                   min_hits=1 if fusion != "none" else args.min_hits, max_range_m=args.max_range)
    reloc_st = {"r": None, "T_level": None, "at": 0.0, "done": pkg is None, "status": None}
    ckpt = mapstore.Checkpointer(getattr(args, "checkpoint_every", 120.0) if getattr(args, "save_map", True) else 0)
    cur_frame = [None]
    pub = Publisher(args.redis, args.zone, source, log=log)
    from collections import deque as _deque
    trk = {"rec": None, "feeds": None, "map_id": None, "robot_q": _deque(maxlen=2000), "stats_at": time.time()}
    flow = None                      # 완성도 → 확정 제안 → 사람 확정 (mapflow.py) — 자동 확정은 없다
    if getattr(args, "save_map", True) and getattr(args, "map_proposals", True):
        from ds_resources.twin.mapflow import MapFlow
        flow = MapFlow(maps_root, args.zone, pub.send, redis=pub.r, log=log)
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
        def loc_publish(m):
            pub.send(dict(m, zone=args.zone, map_id=tmap.map_id))
            if m.get("kind") == "robot_pose":
                trk["robot_q"].append(m)                     # 궤적 기록은 본 스레드가 (step_tracks)
        loc = lz.RobotLocalizer(robots, publish=loc_publish,
                                log=log, every_s=getattr(args, "localize_every", 1.0))
    extra_at = [0.0]
    kf_at = [0.0]
    out = args.out
    if out:
        os.makedirs(out, exist_ok=True)

    T_map_rig = None
    floor = {}
    pending = []                     # 바닥이 정해지기 전의 장 (rig 점과 함께)
    win = args.window if getattr(args, "window", -1) >= 0 else (5 if args.live else 0)
    from collections import deque
    recent = deque(maxlen=win or None)   # --fusion none: 최근 장 (창이 있으면 이것으로 지도를 다시 짓는다)
    since_build = 0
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
        if scene is not None and T_map_rig is not None:
            try:
                pub.send(scene_message())
            except Exception as e:  # noqa: BLE001
                log("장면 물체 내보내기 실패: %s" % e)
        pub.heartbeat({"source": source, "provider": prov.name, "zone": args.zone, "map_id": tmap.map_id,
                       "ts_ms": int(time.time() * 1000), "frames": n_frames, "voxels": tmap.count(),
                       "state": "running" if T_map_rig is not None else "fitting_floor",
                       "proc_ms_mean": round(float(np.mean(proc_ms[-20:])), 1) if proc_ms else None})

    def set_floor(rig, n_used, ts):
        nonlocal T_map_rig, floor
        T_map_rig, nrm, d, ratio = fit_floor(rig, up_hint, args.floor_range,
                                             max_tilt_deg=getattr(prov, "floor_max_tilt_deg", 40.0),
                                             lowest_band=getattr(prov, "floor_lowest_band", False))
        floor = {"normal_rig": [round(float(v), 5) for v in nrm], "d_m": round(d, 4),
                 "camera_height_m": round(d, 4), "inlier_ratio": round(ratio, 4),
                 "frames_used": n_used, "T_map_rig": np.round(T_map_rig, 6).tolist()}
        tmap.set_source_pose(source, T_map_rig, frame="%s/rig" % source, method="floor_plane",
                             provider=prov.name, ts_ms=ts)
        log("바닥 정합: 카메라 높이 %.3f m · 인라이어 %.1f%% · 장 %d" % (d, ratio * 100, n_used))
        if not reloc_st["done"] and reloc_st["r"] is None:
            reloc_st["T_level"] = T_map_rig.copy()          # 옛 지도에서 자리를 찾을 때까지는 새 바닥 좌표로 쌓는다
            try:
                from ds_resources.twin import reloc as rl
                kfs = [(k["source"], k["bgr"], k["depth"], k["K"], k["T_rig_cam"], k["T_map_rig"]) for k in pkg.keyframes]
                reloc_st["r"] = rl.Relocator(kfs, pkg.source_T(source), same_pos_m=0.15)   # 회전만 해도 수평 잡음 ~0.10 m (실험)
                log("옛 맵에서 카메라 자리 찾는 중 (키프레임 %d)" % len(kfs))
            except Exception as e:  # noqa: BLE001 — 매칭 모델이 없으면 이어 쓸 수 없다
                log("카메라 자리를 찾을 수 없다 (%s) — 새 맵으로 시작" % e)
                reloc_finish({"status": "not_found", "T_map_rig": None, "why": str(e)})

    def reloc_finish(res):
        """옛 맵 안 자리가 정해졌다 — same: 옛 자세 · 배경 층 · 물체까지, moved: 새 자세 + 배경 지도만, not_found: 새 맵"""
        nonlocal T_map_rig
        reloc_st["done"], reloc_st["status"] = True, res["status"]
        if res["status"] in ("same", "moved"):
            T_map_rig = np.asarray(res["T_map_rig"], np.float64)
            floor["T_map_rig"] = np.round(T_map_rig, 6).tolist()
            floor["resumed"] = {k: res.get(k) for k in ("status", "inliers", "rmse_m", "dpos_m", "dyaw_deg")}
            tmap.set_source_pose(source, T_map_rig, frame="%s/rig" % source, method="resume_" + res["status"],
                                 provider=prov.name)
            n = pkg.restore(tmap, base=True)                 # 옛 배경은 고정 바탕 (clear 뒤에도 남는다)
            extra = ""
            if res["status"] == "same":
                nl = persist.restore_layers(prov, pkg, source)
                if scene is not None and pkg.objects:
                    try:
                        scene.load_state(pkg.objects, time.time())
                    except Exception as e:  # noqa: BLE001
                        log("장면 물체 되살리기 실패: %s" % e)
                extra = " · 배경 층 %d 시야" % nl
            prov.T_map_rig = None                            # 장면 물체 좌표도 새 자세로 (step_scene 이 다시 잡는다)
            kf_at[0] = 0.0
            log("이어 쓰기: 카메라 %s (위치 차 %s m · 방향 차 %s° · 인라이어 %s) — 옛 배경 복셀 %d%s" % (
                "그대로" if res["status"] == "same" else "옮겨짐", res.get("dpos_m"), res.get("dyaw_deg"),
                res.get("inliers"), n, extra))
        else:
            tmap.map_id = "%s-%s" % (args.zone, __import__("uuid").uuid4().hex[:8])
            log("이어 쓰기 실패: 옛 맵에서 자리를 못 찾음 (%s) — 새 맵 %s 로 시작" % (res.get("why"), tmap.map_id))

    def step_reloc(frame):
        r = reloc_st["r"]
        if reloc_st["done"] or r is None or time.time() - reloc_st["at"] < 1.0:
            return
        reloc_st["at"] = time.time()
        try:
            from ds_resources.twin import localize as lz
            res = r.add(lz.views_of(prov, frame), reloc_st["T_level"])
        except Exception as e:  # noqa: BLE001
            res = {"status": "not_found", "T_map_rig": None, "why": str(e)}
        if res is not None:
            reloc_finish(res)

    def save_map(final=False):
        if not getattr(args, "save_map", True) or not reloc_st["done"] or T_map_rig is None:
            return None                                      # 자리를 찾기 전에는 옛 맵을 덮어쓰지 않는다
        ckpt.mark(time.time())
        if flow is not None:
            flow.poll()                                      # 그 사이 들어온 확정 · 거절 명령
        origins = [T_map_rig[:2, 3]] + [ex.T[:2, 3] for ex in extras if getattr(ex, "T", None) is not None]
        if loc is not None:                                  # 로봇이 지나간 자리도 시점 (광선 빈곳)
            for tr in list(getattr(loc, "trails", {}).values()):
                origins += [p[:2] for p in list(tr)[::5]]
        mid, cov, nvox = tmap.map_id, last_cov[0], int(tmap.count())

        def on_saved(man, grid, layers):
            if flow is not None:
                flow.on_saved(mid, grid=grid, layers=layers, coverage=cov, voxels=nvox)
        return persist.save_now(mapstore.work_dir(maps_root, args.zone, tmap.map_id), tmap=tmap, source=source,
                                prov=prov, T_map_rig=T_map_rig, floor=floor, extras=extras, frame=cur_frame[0],
                                scene=scene, coverage=last_cov[0], log=log, background=not final,
                                origins=origins, on_saved=on_saved,
                                stats={"frames": n_frames, "final": final, "resumed_from": getattr(pkg, "path", None),
                                       "resume_status": reloc_st["status"]})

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
        except Exception as e:  # noqa: BLE001 — GPU 오류 하나로 지도까지 죽지 않게 (2026-12-02: CUDA unknown error 로 러너가 끝남)
            log("지도 키프레임을 만들지 못함 (%s) — 다음에 다시" % e)
            return
        if n and loc.thread is None and loc.robots:
            loc.start()
            log("로봇 위치 특정 시작 (실험): %s · 지도 키프레임 %d" % (", ".join(loc.robots), n))

    # ---- 장면 물체 (배경 층의 변화 → 물체 · 이동 이력 · 사건, scene_objects.py) — 360 배경 층을 쓸 때
    scene = None
    scene_state = {"changes": [], "dyn": None}
    if getattr(prov, "cfg", {}).get("layers") and getattr(args, "scene_objects", True):
        from ds_resources.twin.scene_objects import SceneObjects
        scene = SceneObjects()
    cards = None                     # 사건 카드 (events.py) — 맵 폴더 events.jsonl · events/ , Redis twin_events:<zone>
    if scene is not None and getattr(args, "save_map", True) and getattr(args, "event_cards", True):
        from ds_resources.twin.events import EventCards
        cards = EventCards(mapstore.map_dir(maps_root, args.zone, tmap.map_id), args.zone, tmap.map_id, source,
                           redis=pub.r, log=log)

    # ---- 사람 · 로봇 궤적 (tracks.py) — 익명, 사람 궤적 파일은 30일 뒤 삭제, 통계는 남김
    def track_err(src, xy):
        """주 소스의 예상 수평 위치 오차 (사각지대 오차 모델과 같은 식)"""
        if src != source or T_map_rig is None:
            return None
        from ds_resources.twin import viewer_coverage as vc
        d = float(np.hypot(xy[0] - T_map_rig[0, 3], xy[1] - T_map_rig[1, 3]))
        return round(vc.err_pano(d, float(T_map_rig[2, 3])) if "360" in str(prov.name) else vc.err_depth_sensor(d), 3)

    def tracks_feeds():
        if not getattr(args, "save_map", True) or not getattr(args, "tracks", True) or not reloc_st["done"] \
                or T_map_rig is None:
            return None                                      # 자리를 정하기 전에는 어느 맵 폴더인지 모른다
        if trk["rec"] is None or trk["map_id"] != tmap.map_id:
            from ds_resources.twin import tracks as tk
            if trk["rec"] is not None:
                trk["rec"].close()
            trk["rec"] = tk.TrackRecorder(mapstore.map_dir(maps_root, args.zone, tmap.map_id), log=log)
            trk["feeds"], trk["map_id"] = tk.Feeds(trk["rec"], err_of=track_err), tmap.map_id
        return trk["feeds"]

    def step_tracks():
        f = tracks_feeds()
        if f is None:
            return
        try:
            while trk["robot_q"]:
                f.robot_pose(trk["robot_q"].popleft())
            if time.time() - trk["stats_at"] >= getattr(args, "track_stats_every", 300.0):
                trk["stats_at"] = time.time()
                from ds_resources.twin import tracks as tk
                if hasattr(tk, "stats_message"):           # twin_stream kind "track_stats" — 5 분에 한 번 (구독자 보호)
                    trk["rec"]._save_stats()
                    pub.send(tk.stats_message(trk["rec"].stats, args.zone, tmap.map_id, max_cells=800))   # 약 30 KB
        except Exception as e:  # noqa: BLE001 — 궤적 문제로 지도가 멈추지 않게
            log("궤적 기록 실패: %s" % e)

    def step_scene(frame):
        if scene is None or T_map_rig is None:
            return
        if prov.T_map_rig is None:
            prov.T_map_rig, prov.cell_of = T_map_rig, scene.cell_of
            scene.origin = np.asarray(T_map_rig[:2, 3], float)

        def to_map(parts, with_cols=False):
            ps = [geometry.transform(T_map_rig @ np.asarray(T), p) for p, _, T in parts if len(p)]
            P = np.concatenate(ps).astype(np.float32) if ps else np.zeros((0, 3), np.float32)
            if not with_cols:
                return P
            cs = [c for p, c, _ in parts if len(p)]
            return P, (np.concatenate(cs) if cs else np.zeros((0, 3), np.uint8))
        try:
            dP, dC = to_map(getattr(prov, "dynamic", []), True)
            robots = None
            if loc is not None:
                tnow = time.time()
                robots = [(n, loc.trails[n][-1][:2]) for n, t in getattr(loc, "pose_t", {}).items()
                          if tnow - t < 5.0 and loc.trails.get(n)]
            ev = scene.step(frame["ts_ms"] / 1000.0 if frame.get("ts_ms") else time.time(), dP, dC,
                            to_map(getattr(prov, "removed", [])), to_map(getattr(prov, "promoted", [])), robots)
            prov.block_cells = np.array(sorted(scene.mobile_cells()), np.int64)
            scene_state["changes"] += ev
            scene_state["dyn"] = (dP, dC)
            f = tracks_feeds()
            if f is not None:
                try:
                    f.scene(scene, source)
                except Exception as ex:  # noqa: BLE001
                    log("궤적 기록 실패 (장면): %s" % ex)
            if cards is not None and reloc_st["done"]:
                try:
                    if cards.map_id != tmap.map_id:      # 이어 쓰기 실패로 새 맵이 됐다 — 그 폴더로
                        cards.map_id = tmap.map_id
                        cards.map_dir = mapstore.map_dir(maps_root, args.zone, tmap.map_id)
                        cards.n = cards._last_number()
                    cards.handle(ev, prov, T_map_rig, frame.get("ts_ms") or time.time() * 1000, scene=scene)
                except Exception as ex:  # noqa: BLE001 — 사건 카드 문제로 지도가 멈추지 않게
                    log("사건 카드 실패: %s" % ex)
            for e in ev:
                if e["type"] in ("이동 시작", "옮겨짐", "이동 물체로"):
                    log("장면: %s #%d %s%s" % (e["type"], e["id"], e["xy"], (" ← %s" % e["frm"]) if e.get("frm") else ""))
        except Exception as e:  # noqa: BLE001 — 물체 추적 문제로 지도가 멈추지 않게
            log("장면 물체 실패: %s" % e)

    def scene_message():
        """kind "objects": 물체 상태 · 이번 사이 사건 · 움직임 층 점 (5 cm 로 솎음, float16)"""
        from ds_resources.twin.core import b64
        dP, dC = scene_state["dyn"] if scene_state["dyn"] is not None else (np.zeros((0, 3), np.float32),
                                                                            np.zeros((0, 3), np.uint8))
        if len(dP):
            _, ui = np.unique(np.floor(dP / 0.05).astype(np.int64), axis=0, return_index=True)
            ui = ui[:SCENE_MAX_PTS]
            dP, dC = dP[ui], dC[ui]
        msg = {"schema": "twin/1", "kind": "objects", "source": source, "zone": args.zone, "map_id": tmap.map_id,
               "ts_ms": int(time.time() * 1000), "objects": scene.summary(), "changes": scene_state["changes"],
               "dynamic": {"n": int(len(dP)), "points_b64": b64(dP.astype(np.float16)),
                           "colors_b64": b64(np.asarray(dC, np.uint8))}}
        scene_state["changes"] = []
        return msg

    robot_pts = None
    if loc is not None and getattr(args, "robot_points", True):
        from ds_resources.twin import robot_points as rp

        def _depth_fn():
            fn = getattr(prov, "_fn", None)            # 360 지도와 같은 깊이 모델 (이미 올라 있다)
            if fn is None and not hasattr(_depth_fn, "loaded"):
                try:
                    from ds_resources.twin.providers.mono360_depth import load_depth_fn
                    _depth_fn.loaded = load_depth_fn({})[0]
                except Exception as e:  # noqa: BLE001
                    _depth_fn.loaded = None
                    log("로봇 점: 깊이 모델을 못 올림 (%s) — 로봇 영상은 위치에만 쓴다" % e)
            return fn if fn is not None else getattr(_depth_fn, "loaded", None)
        robot_pts = rp.RobotPoints(_depth_fn, log=log)

    def step_robot_points():
        if robot_pts is None or loc is None or T_map_rig is None:
            return
        try:
            n = robot_pts.step(loc.captures, tmap)
            if n:
                log("로봇 점: %s" % ", ".join("%s +%d장(거름 %d, 지도와 %.1f cm)" % (k, v["added"], v["rejected"],
                                                                              v.get("median_cm") or 0)
                                               for k, v in robot_pts.stats.items()))
        except Exception as e:  # noqa: BLE001 — 로봇 점 문제로 지도가 멈추지 않게
            log("로봇 점 실패: %s" % e)

    def step_extras():
        """둘째 이후 고정 카메라 — 자세를 찾거나 점을 더한다 (가끔). 로봇 영상으로 만든 점도 여기서"""
        step_robot_points()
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
        if robot_pts is not None:
            robot_pts.reintegrate(tmap)                # 로봇 영상으로 만든 점도 다시
        publish("snapshot")
        refresh_keyframes(fused_frame)
        step_extras()

    labeler, lab_at = None, [0.0]
    if getattr(args, "labels", False) and pub.r is not None:
        from ds_resources.twin import labels as lb
        cams = {source: _label_cam(prov, calib)}
        for ex in extras:
            cams[ex.name] = _label_cam(ex.prov, getattr(ex.prov, "calib", None))
        if loc is not None:
            for name in loc.robots:
                cams[name] = {"kind": "pinhole", "hfov_deg": loc.cams[name]["hfov_deg"]}

        def _poses():
            out = {}
            if T_map_rig is not None:
                out[source] = T_map_rig
            for ex in extras:
                if ex.T is not None:
                    out[ex.name] = ex.T
            if loc is not None:
                out.update(loc.last_T)
            return out

        def _points():
            xyz = tmap.voxels()[0]
            return xyz[::max(1, len(xyz) // 300000)].astype(np.float64)
        frame_urls = dict(x.split("=", 1) for x in (getattr(args, "frames", None) or []) if "=" in x)
        try:
            labeler = lb.Labeler(pub.r, cams, _poses, _points, pub.send, log=log, frame_urls=frame_urls)
        except TypeError:                                   # frame_urls 를 모르는 예전 Labeler
            labeler = lb.Labeler(pub.r, cams, _poses, _points, pub.send, log=log)
        log("지도 위 탐지 이름: %s" % ", ".join(sorted(cams)))

    zones_cfg = load_zones(getattr(args, "zones", None), log=log)
    hud_at, cov_at = [time.time()], [time.time()]
    last_cov = [None]          # 첫 상태판도 한 간격 뒤 (지도 메시지가 먼저)

    def hud_sources():
        out = [source] + [ex.name for ex in extras]
        if loc is not None:
            out += list(loc.robots)
        return out

    wifi_col, wifi_at = None, [0.0]
    if getattr(args, "wifi", None) is not None and pub.r is not None:
        try:
            from ds_resources import settings as _st
            from ds_resources.twin import wifi as wf
            known = _st.load_hosts()
            want = args.wifi or hud_sources()
            hosts = {}
            for w in want:
                name, _, host = w.partition("=")
                host = host or known.get(name)
                if host:
                    hosts[name] = host
            if hosts:
                wifi_aps, wifi_model = wf.load_aps(args.wifi_aps)
                wifi_col = wf.Collector(hosts, every=args.wifi_every, r=pub.r, log=log).start()
                log("Wi-Fi 신호: %s%s" % (", ".join(sorted(hosts)),
                                          " (AP %d개로 위치 추정)" % len(wifi_aps) if wifi_aps else " (AP 위치 없음 — 신호와 AP 거리만)"))
        except Exception as e:  # noqa: BLE001
            log("Wi-Fi 신호 시작 실패: %s" % e)

    def step_side():
        """상태판 · 바닥 칸 · 구역 경보 · Wi-Fi (Redis 가 있을 때만, 실패해도 지도는 계속)"""
        if pub.r is None:
            return
        now = time.time()
        if wifi_col is not None and wifi_col.latest and now - wifi_at[0] >= max(1.0, args.wifi_every):
            wifi_at[0] = now
            try:
                from ds_resources.twin import wifi as wf
                wmsg = wf.message(dict(wifi_col.latest), wifi_aps, wifi_model, args.wifi_show_ssid)
                poses = {}                                  # 지도에 놓인 기기는 그 자리에 신호 표시를 단다
                if T_map_rig is not None:
                    poses[source] = T_map_rig
                for ex in extras:
                    if ex.T is not None:
                        poses[ex.name] = ex.T
                if loc is not None:
                    poses.update(getattr(loc, "last_T", {}) or {})
                fixed = wf.load_devices(args.wifi_aps)          # 설정 파일에 적은 기준점(특징점 매칭으로 찾은 고정 기기 자리)
                for d in wmsg["devices"]:
                    if d["source"] in poses:
                        d["at"] = [round(float(v), 3) for v in np.asarray(poses[d["source"]])[:3, 3]]
                    elif d["source"] in fixed:
                        d["at"] = fixed[d["source"]]
                pub.send(dict(wmsg, zone=args.zone))
            except Exception as e:  # noqa: BLE001
                log("Wi-Fi 신호 실패: %s" % e)
        every = getattr(args, "hud_every", 0.0) or 0.0
        if every > 0 and now - hud_at[0] >= every:
            hud_at[0] = now
            try:
                from ds_resources.twin import hud
                pub.send(dict(hud.collect(pub.r, hud_sources(), tmap, n_frames, extras, loc), zone=args.zone))
            except Exception as e:  # noqa: BLE001 — 상태판은 지도를 막지 않는다
                log("상태판 실패: %s" % e)
        every = getattr(args, "coverage_every", 0.0) or 0.0
        last = getattr(labeler, "last", None) if labeler is not None else None
        if every > 0 and last and now - cov_at[0] >= every:
            cov_at[0] = now
            try:
                from ds_resources.twin import coverage
                vx, _vc, vs = tmap.voxels()
                msg = coverage.compute(last.get("views") or [], vx.astype(np.float64), src=vs,
                                       src_names=list(getattr(tmap, "_srcs", [])))
                if msg:
                    pub.send(msg)
                    last_cov[0] = msg
            except Exception as e:  # noqa: BLE001
                log("바닥 칸 실패: %s" % e)

    for frame in frames:
        if stop["v"]:
            break
        if T_map_rig is not None and ckpt.due(time.time()):
            save_map()
        if labeler is not None and time.time() - lab_at[0] >= args.labels_every:
            lab_at[0] = time.time()
            try:
                labeler.step()
                f = tracks_feeds()
                if f is not None:
                    f.labeler(labeler)
            except Exception as e:  # noqa: BLE001 — 이름 표시는 지도를 막지 않는다
                log("탐지 이름 실패: %s" % e)
            if zones_cfg and getattr(labeler, "last", None):     # 첫 step 전(last None)은 건너뛴다
                try:
                    from ds_resources.twin import zones as zn
                    pub.send(zn.check(zones_cfg, labeler.last))
                except Exception as e:  # noqa: BLE001
                    log("구역 경보 실패: %s" % e)
        step_side()
        step_tracks()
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
            cur_frame[0] = frame
            if T_map_rig is not None:
                step_reloc(frame)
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
        cur_frame[0] = frame
        if T_map_rig is not None:
            step_reloc(frame)
        step_scene(frame)
        rebuilt = False
        if win:
            recent.append((frame["ts_ms"], parts))
        if T_map_rig is None:
            pending.append((frame["ts_ms"], parts))
            if len(pending) >= args.floor_frames:
                rig = [geometry.transform(np.asarray(T), p) for _, ps in pending for p, _, T in ps]
                set_floor(rig, len(pending), frame["ts_ms"])
                for ts, ps in pending:
                    integrate(ps, ts)
                pending = []
        elif win and since_build + 1 >= win:
            # 창: 최근 win 장으로 지도를 새로 짓는다 — 깊이 모델의 장마다 다른 깊이가 오래 쌓이지 않게
            tmap.clear()
            for ts, ps in recent:
                integrate(ps, ts)
            for ex in extras:
                ex.reintegrate(tmap)
            since_build = 0
            rebuilt = True
            refresh_keyframes(frame)
            step_extras()
        else:
            integrate(parts, frame["ts_ms"])
            since_build += 1
            refresh_keyframes(frame)
            step_extras()
        n_frames += 1
        dt = (time.time() - t0) * 1000
        proc_ms.append(dt)
        growth.append([n_frames, tmap.count()])
        now = time.time()
        if rebuilt:                                         # 새로 지었다 — 받는 쪽도 snapshot 에서 새로 시작한다
            publish("snapshot")
            last_snap = last_pub = now
        elif T_map_rig is not None and now - last_pub >= args.publish_every:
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

    if T_map_rig is not None and not reloc_st["done"]:
        log("이어 쓰기: 끝날 때까지 옛 맵에서 자리를 정하지 못함 — 옛 맵은 그대로 두고 새 맵으로 저장")
        reloc_finish({"status": "not_found", "T_map_rig": None, "why": "장이 모자람"})
    saved = save_map(final=True)
    if trk["rec"] is not None:
        step_tracks()
        trk["rec"].close()
    if loc is not None:
        loc.close()
    for ex in extras:
        ex.close()
    st = tmap.stats()
    wall = time.time() - t_start
    summary = {"provider": prov.name, "source": source, "zone": args.zone, "map_id": tmap.map_id,
               "map_package": mapstore.work_dir(maps_root, args.zone, tmap.map_id) if saved else None,
               "completeness": dict(flow.brief(flow.last), stats=flow.stats) if flow is not None and flow.last else None,
               "resume": reloc_st["status"],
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
               "event_cards": dict(cards.stats) if cards is not None else None,
               "tracks": dict(trk["rec"].counts, run=trk["rec"].run) if trk["rec"] is not None else None,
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


DEFAULT_ZONES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                             "config", "twin_zones.json")


def load_zones(path, log=print):
    """--zones 파일(없으면 config/twin_zones.json 이 있을 때만) → 구역 목록. 없거나 틀리면 [] (경고만)"""
    if not path:
        if not os.path.exists(DEFAULT_ZONES):
            return []
        path = DEFAULT_ZONES
    try:
        from ds_resources.twin import zones as zn
        got = zn.load(path)
    except Exception as e:  # noqa: BLE001
        log("구역 파일을 읽지 못함 (%s): %s" % (path, e))
        return []
    if got:
        log("구역 경보: %s (%s)" % (", ".join(z["name"] for z in got), path))
    return got


SCENE_MAX_PTS = 15000      # 움직임 층 점 상한 (kind objects 한 통)


def person_mask_fn(log=print):
    """360 자른 장 → 사람 화소 마스크 (YOLO26n-seg CPU ONNX, 가중치가 없으면 None).
    배경 층(layers, 기본)에서는 지우지 않고 '배경으로 올리지 않을 화소'로 쓴다 — 사람은 움직임 층에 보이고, 오래 앉아
    있어도 배경이 되지 않는다 (2026-12-03 저장 데이터: 사람 배경화 47 → 10 %, 연구실). layers 끔이면 지도 점에서 뺀다"""
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if not os.path.exists(os.path.join(root, "models", "yolo26n-seg", "yolo26n-seg_640.onnx")):
        return None
    try:
        sys.path.insert(0, os.path.join(root, "vision", "runners"))
        import yolo_seg_cpu
        seg = yolo_seg_cpu.Yolo26nSegCpuRunner({"model": "models/yolo26n-seg/yolo26n-seg_{imgsz}.onnx", "imgsz": 640,
                                                "conf": 0.3, "threads": 4})
    except Exception as e:  # noqa: BLE001
        log("사람 빼기를 끈다 (분할 모델을 못 올림: %s)" % e)
        return None
    import cv2

    def fn(img):
        m = np.zeros(img.shape[:2], np.uint8)
        for d in (seg(img)[1] or []):
            if d.get("name") == "person" and d.get("_poly") is not None:
                cv2.fillPoly(m, [np.round(np.asarray(d["_poly"])).astype(np.int32)], 1)
        return cv2.dilate(m, np.ones((9, 9), np.uint8)) > 0
    log("사람 분할: 360 사람 화소를 배경으로 올리지 않게 막는다 (YOLO26n-seg CPU)")
    return fn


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
    r.add_argument("--labels", action="store_true",
                   help="켠 탐지 기능의 결과(vision_stream:<소스>:*)를 지도에 이름으로 올린다 (지도 · 정합 · 위치 특정의 카메라 모두)")
    r.add_argument("--labels-every", type=float, default=1.0, help="--labels: 몇 초마다")
    r.add_argument("--frames", nargs="*", metavar="이름=주소",
                   help="소스마다 최신 JPEG 주소 (3D 창이 시야 안에 영상을 띄운다), 예) cam360=http://127.0.0.1:10001/frame")
    r.add_argument("--hud-every", type=float, default=1.0, help="상태판(소스 fps · 지연 · GPU) 간격(초, 0 = 끔)")
    r.add_argument("--coverage-every", type=float, default=10.0,
                   help="바닥 칸별 보인 횟수(어림) 간격(초, 0 = 끔, --labels 필요)")
    r.add_argument("--zones", help="구역 경보 파일 (기본: config/twin_zones.json 이 있으면 그것)")
    r.add_argument("--wifi", nargs="*", metavar="이름[=주소]",
                   help="Wi-Fi 신호(RSSI)를 읽을 기기 — 이름이면 config/hosts.json 주소. 연결 정보 · 신호 · 추정 위치를 지도에")
    r.add_argument("--wifi-every", type=float, default=5.0, help="--wifi: 몇 초마다 읽나")
    r.add_argument("--wifi-aps", help="AP 위치 파일 (기본 config/twin_wifi.json — 있으면 신호로 위치 추정)")
    r.add_argument("--wifi-show-ssid", action="store_true", help="SSID · BSSID 를 가리지 않는다 (기본은 가림)")
    r.add_argument("--viewer-args", default="", help="3D 창에 더 넘길 인자 한 줄, 예) \"--video --layout\"")
    r.add_argument("--keep-stream", action="store_true",
                   help="구역 스트림에 남은 이전 지도를 지우지 않는다 (기본: 새 지도를 시작할 때 비운다)")
    r.add_argument("--zone", default="zoneA")
    r.add_argument("--map-id")
    r.add_argument("--fps", type=float, default=5.0, help="replay 속도 · live 당김 속도 (0 = 최대)")
    r.add_argument("--viewer", choices=["rerun", "none"], default="none", help="rerun: 3D 창을 따로 띄운다")
    r.add_argument("--out", help="map.ply · summary.json 을 쓸 폴더")
    r.add_argument("--maps-dir", default=None, help="맵 묶음(twin_map/1) 폴더 (기본 <저장소>/maps)")
    r.add_argument("--checkpoint-every", type=float, default=120.0,
                   help="맵 묶음 중간 저장 간격(초, 0 = 중간 저장 끔). 끝날 때도 저장한다")
    r.add_argument("--no-save-map", dest="save_map", action="store_false", help="맵 묶음을 저장하지 않는다")
    r.add_argument("--resume", nargs="?", const="latest", default=None, metavar="latest|confirmed|판 폴더",
                   help="저장된 맵을 이어 쓴다 (값 없이 = 이 구역의 가장 최근 맵, confirmed = 사람이 확정한 마지막 판). "
                        "카메라가 옮겨졌으면 다시 찾아 놓는다")
    r.add_argument("--no-tracks", dest="tracks", action="store_false",
                   help="사람 · 로봇 궤적 기록(맵 폴더 tracks/, 익명 · 사람 궤적 30일 보관)을 끈다")
    r.add_argument("--track-stats-every", type=float, default=300.0,
                   help="궤적 통계(twin_stream kind track_stats)를 내는 간격 초 (기본 300)")
    r.add_argument("--no-map-proposals", dest="map_proposals", action="store_false",
                   help="저장 때 완성도 · 확정 제안 (map_proposal) · 확정 명령 (twin_map_cmd) 을 끈다")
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
    r.add_argument("--no-scene-objects", dest="scene_objects", action="store_false",
                   help="장면 물체(움직임 층 · 이동 이력 · 사건 kind objects)를 끈다")
    r.add_argument("--no-event-cards", dest="event_cards", action="store_false",
                   help="변화 사건 카드(전/지금 사진 · events.jsonl · Redis twin_events)를 만들지 않는다")
    r.add_argument("--no-mask-people", dest="mask_people", action="store_false",
                   help="360 사람 분할(CPU)을 쓰지 않는다 — 기본은 사람 화소를 배경으로 올리지 않게 막는다 (layers 끔이면 뺀다)")
    r.add_argument("--no-robot-points", dest="robot_points", action="store_false",
                   help="로봇 영상으로 지도 점을 만들지 않는다 (위치만)")
    r.add_argument("--keyframe-every", type=float, default=30.0, help="위치 특정용 지도 키프레임을 새로 만드는 간격(초)")
    r.add_argument("--fuse-window", type=int, default=48, help="median 융합이 쥐는 장 수 (저수지 표본)")
    r.add_argument("--grazing-deg", type=float, default=84.0,
                   help="융합: 시선과 이 각보다 벌어진 면의 화소를 버린다 (0 = 끔)")
    r.add_argument("--min-hits", type=int, default=2, help="--fusion none: 몇 장에서 보여야 지도에 올리나 (잡음 거르기)")
    r.add_argument("--window", type=int, default=-1,
                   help="--fusion none: 최근 이 장 수로만 지도를 다시 짓는다 (깊이 모델 provider 는 장마다 깊이가 달라 "
                        "오래 쌓으면 벽이 여러 겹으로 번진다). -1 = 실시간 5 · 녹화본 전부, 0 = 전부 쌓기")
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
    extra = getattr(args, "viewer_args", "") or ""
    if extra.strip():
        import shlex
        cmd += shlex.split(extra)
    log("3D 창: %s" % " ".join(cmd))
    return subprocess.Popen(cmd, cwd=root)


def clear_stream(args, log=print):
    """새 지도를 시작하기 전에 구역 스트림을 비운다 — 남아 있으면 3D 창이 이전 실행의 지도(다른 카메라)를 먼저 그린다"""
    if not args.redis or getattr(args, "keep_stream", False):
        return False
    try:
        import redis
        n = redis.Redis.from_url(args.redis, socket_timeout=3).delete(stream_key(args.zone))
    except Exception as e:  # noqa: BLE001 — Redis 가 없으면 지도만 만든다
        log("구역 스트림을 비우지 못함 (%s)" % e)
        return False
    if n:
        log("이전 지도 지움: %s" % stream_key(args.zone))
    return bool(n)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "run":
        clear_stream(args)                                  # 3D 창보다 먼저 — 창이 옛 스냅숏을 집지 않게
        viewer = spawn_viewer(args) if args.viewer == "rerun" else None
        try:
            run(args)
        finally:
            if viewer is not None:
                print("3D 창은 그대로 둔다 (pid %d) — 창을 닫으면 끝난다" % viewer.pid)
    return 0
