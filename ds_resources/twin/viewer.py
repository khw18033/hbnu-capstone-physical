"""3D 창 — twin_stream:<zone> 을 읽어 rerun-sdk 로 지도를 점점 쌓아 보여 준다 (선택 의존).

  .venvs/twin/bin/python -m ds_resources.twin.viewer --stream twin_stream:zoneA [--redis URL]
        [--web [--web-port 9090]] [--save out.rrd] [--once] [--idle-exit S]

- rerun-sdk 가 없으면 설치 안내만 하고 끝난다 (종료 코드 2). 설치: pip install -r requirements/twin-viewer.txt
- 시작할 때 스트림에서 가장 최근 snapshot 을 찾아 거기서부터 쌓고, 그 뒤 delta 를 실시간으로 더한다.
- 엔티티: map/<source>/blocks/<i>_<j>_<k> (블록마다 점군 — 새 점이 오면 그 블록을 다시 낸다),
  map/<source>/rig (카메라 자세 · 축), map/floor_grid (1 m 바닥 격자). map 은 z 위.
- --web: 창 대신 웹 뷰어(gRPC + http) 를 띄운다 — WSLg 창이 안 될 때. --save: .rrd 로도 남긴다(나중에 rerun 으로 연다).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

import numpy as np

from .core import decode_blocks
from .geometry import matrix_from_pose

INSTALL_HINT = ("rerun-sdk 가 없다 — 3D 창은 선택 기능이다.\n"
                "  python -m venv .venvs/twin && .venvs/twin/bin/pip install -r requirements/twin-viewer.txt\n"
                "  .venvs/twin/bin/python -m ds_resources.twin.viewer --stream twin_stream:<zone>")


class MapState:
    """받은 twin/1 메시지를 블록별 점 배열로 모은다 (rerun 없이도 시험할 수 있게 따로 둔다)."""

    def __init__(self):
        self.map_id = None
        self.blocks: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}
        self.sources: dict[str, dict] = {}
        self.voxel_m = 0.05
        self.seq = 0

    def apply(self, msg):
        """→ (바뀐 블록 키 목록, 처음부터 다시 그려야 하나)."""
        reset = False
        if msg.get("map_id") != self.map_id or msg.get("kind") == "snapshot":
            reset = bool(self.blocks) or msg.get("map_id") != self.map_id
            self.map_id = msg.get("map_id")
            self.blocks = {}
        self.voxel_m = float(msg.get("voxel_m", self.voxel_m))
        self.seq = int(msg.get("seq", self.seq))
        for s in msg.get("sources") or []:
            self.sources[s["source"]] = s
        changed = []
        for src, xyz, rgb, key in decode_blocks(msg):
            k = (src, key)
            if k in self.blocks:
                a, c = self.blocks[k]
                self.blocks[k] = (np.vstack([a, xyz]), np.vstack([c, rgb]))
            else:
                self.blocks[k] = (xyz, rgb)
            changed.append(k)
        return changed, reset

    def n_points(self):
        return sum(len(a) for a, _ in self.blocks.values())


def find_start(r, stream):
    """가장 최근 snapshot 의 id (포함) — 없으면 '0'."""
    for mid, fields in r.xrevrange(stream, count=500):
        data = fields.get(b"data") or fields.get("data")
        try:
            if json.loads(data).get("kind") == "snapshot":
                return mid
        except (TypeError, ValueError):
            continue
    return "0"


def _floor_grid(rr, half=6):
    lines = []
    for a in range(-half, half + 1):
        lines.append([[a, -half, 0], [a, half, 0]])
        lines.append([[-half, a, 0], [half, a, 0]])
    rr.log("map/floor_grid", rr.LineStrips3D(lines, colors=[[90, 90, 90]], radii=0.004), static=True)
    rr.log("map/origin", rr.Arrows3D(vectors=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                     colors=[[230, 60, 60], [60, 200, 60], [60, 120, 240]],
                                     labels=["x 정면", "y", "z 위"]), static=True)


def _log_sources(rr, state):
    for src, s in state.sources.items():
        T = matrix_from_pose(s["T_map_frame"])
        rr.log("map/%s/rig" % src, rr.Transform3D(translation=T[:3, 3], mat3x3=T[:3, :3]))
        rr.log("map/%s/rig/axes" % src, rr.Arrows3D(vectors=[[0.3, 0, 0], [0, 0.3, 0], [0, 0, 0.5]],
                                                   colors=[[230, 60, 60], [60, 200, 60], [60, 120, 240]],
                                                   labels=["", "", "%s (%s)" % (src, s.get("provider") or "")]))


def _log_blocks(rr, state, keys, reset):
    if reset:
        rr.log("map", rr.Clear(recursive=True))
    radius = state.voxel_m * 0.45
    for src, key in keys:
        xyz, rgb = state.blocks[(src, key)]
        rr.log("map/%s/blocks/%d_%d_%d" % ((src,) + tuple(key)), rr.Points3D(xyz, colors=rgb, radii=radius))


ROBOT_COLORS = [[255, 140, 0], [0, 190, 255], [255, 60, 160], [120, 220, 60]]


def _log_robot(rr, msg, colors):
    """kind "robot_pose" (실험) — 로봇 위치(점) · 시선(화살표) · 지나온 길(선)"""
    name = str(msg.get("source") or "robot")
    pose = msg.get("pose") or {}
    xyz = pose.get("xyz")
    if not xyz:
        return
    c = colors.setdefault(name, ROBOT_COLORS[len(colors) % len(ROBOT_COLORS)])
    yaw = math.radians(float(pose.get("yaw_deg") or 0.0))
    base = "map/robots/%s" % name
    rr.log(base + "/position", rr.Points3D([xyz], colors=[c], radii=0.08, labels=[name]))
    rr.log(base + "/heading", rr.Arrows3D(origins=[xyz], vectors=[[0.6 * math.cos(yaw), 0.6 * math.sin(yaw), 0.0]],
                                          colors=[c]))
    trail = msg.get("trail") or []
    if len(trail) >= 2:
        rr.log(base + "/path", rr.LineStrips3D([trail], colors=[c], radii=0.015))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin.viewer")
    ap.add_argument("--stream", default="twin_stream:zoneA")
    ap.add_argument("--redis", default=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"))
    ap.add_argument("--web", action="store_true", help="창 대신 웹 뷰어")
    ap.add_argument("--web-port", type=int, default=9090)
    ap.add_argument("--save", help=".rrd 파일로도 남긴다")
    ap.add_argument("--once", action="store_true", help="지금 스트림에 있는 것만 그리고 끝")
    ap.add_argument("--idle-exit", type=float, default=0, help="이 초 동안 새 메시지가 없으면 끝 (0 = 계속)")
    a = ap.parse_args(argv)
    # rerun 창 실행 파일은 이 파이썬 옆(venv 의 bin)에 깔린다 — venv 를 켜지 않고 부르면 PATH 에 없어 창이 안 뜬다
    bindir = os.path.dirname(sys.executable)
    if bindir not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
    try:
        import rerun as rr
    except ImportError:
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    import redis

    r = redis.Redis.from_url(a.redis)
    rr.init("ds_twin_%s" % a.stream.split(":")[-1], spawn=not (a.web or a.save))
    if a.web:
        uri = rr.serve_grpc()
        rr.serve_web_viewer(web_port=a.web_port, open_browser=False, connect_to=uri)
        print("웹 뷰어: http://localhost:%d/?url=%s" % (a.web_port, uri.replace("+", "%2B")), flush=True)
    if a.save:
        rr.save(a.save)
    rr.log("map", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    _floor_grid(rr)

    state = MapState()
    robot_colors = {}
    last = find_start(r, a.stream)
    first = True
    idle_since = time.time()
    while True:
        if first and last != "0":
            batch = r.xrange(a.stream, min=last)                    # snapshot 자신부터
            batch = [(a.stream.encode(), batch)]
        else:
            batch = r.xread({a.stream: last}, count=50, block=0 if a.once else 1000) or []
        first = False
        got = 0
        for _, entries in batch:
            for mid, fields in entries:
                last = mid
                try:
                    msg = json.loads(fields.get(b"data") or fields.get("data"))
                except (TypeError, ValueError):
                    continue
                if msg.get("kind") == "robot_pose":            # 지도 메시지가 아니다 — 따로 그린다
                    _log_robot(rr, msg, robot_colors)
                    got += 1
                    continue
                keys, reset = state.apply(msg)
                rr.set_time("seq", sequence=state.seq)
                rr.set_time("map_time", timestamp=msg.get("ts_ms", 0) / 1000.0)
                _log_sources(rr, state)
                _log_blocks(rr, state, list(state.blocks) if reset else keys, reset)
                got += 1
        if got:
            idle_since = time.time()
            print("seq %d · 점 %d · 블록 %d" % (state.seq, state.n_points(), len(state.blocks)), flush=True)
        if a.once and not got:
            break
        if a.idle_exit and time.time() - idle_since > a.idle_exit:
            break
    if a.web and not a.once:
        print("웹 뷰어는 Ctrl-C 로 끝낸다", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
