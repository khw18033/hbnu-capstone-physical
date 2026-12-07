"""3D 창 — twin_stream:<zone> 을 읽어 rerun-sdk 로 지도를 점점 쌓아 보여 준다 (선택 의존).

  .venvs/twin/bin/python -m ds_resources.twin.viewer --stream twin_stream:zoneA [--redis URL]
        [--web [--web-port 9090]] [--save out.rrd] [--once] [--idle-exit S] [--clip-z 2.0] [--hide a,b]
        [--video [--spin 0.0]] [--layout] [--frame-every 1.0]
        [--label-merge-m 0.5] [--label-max 12] [--label-min-conf 0.25]

- rerun-sdk 가 없으면 설치 안내만 하고 끝난다 (종료 코드 2). 설치: pip install -r requirements/twin-viewer.txt
- 시작할 때 스트림에서 가장 최근 snapshot 을 찾아 거기서부터 쌓고, 그 뒤 delta 를 실시간으로 더한다.
- 엔티티(종류별로 묶어 3D 창 왼쪽 패널에서 실행 중에 켜고 끈다, --hide 로 처음부터 숨김):
  map/cloud/<source>/<블록> (지도 점), map/position/<source> (소스 위치: 고정 카메라 자세 · 축, 로봇 모형 · 표지 · 지나온 길), map/views/<source> (소스 시야 사각뿔,
  360 은 원), map/views/<source>/image (사각뿔 안 최신 영상), map/labels/<source> (탐지 이름),
  map/scene/<source> (상황 설명), map/labels/<클래스>/<source> (탐지 이름, 클래스별),
  map/tracks/<source>/<id> (추적 물체 궤적 선과 「이름 #id」), map/coverage (바닥 칸, viewer_coverage),
  map/zones (구역 다각형과 경보, viewer_zones), map/grid (1 m 바닥 격자), map/origin. map 은 z 위.
- 지도(map) 밖 최상위 경로 (OVERLAYS 로 숨기지 않는다 — 관제 배치의 다른 칸에 나온다):
  video/<source> (소스 최신 영상, 2D 칸), hud (TextDocument 표: 소스 fps · 지연, GPU, 복셀, 프레임, 추가 소스, 위치 특정),
  hud/<source>/fps, hud/<source>/lag_ms, hud/gpu_mb (Scalars 시계열), scene (상황 설명 글).
- 영상(frame_url): labels 메시지의 views[i]["frame_url"] 을 뒤 스레드가 소스마다 --frame-every 초에 한 번만 받아
  (urllib, 2 초 제한, 실패는 무시) 풀지 않고 rr.EncodedImage(JPEG) 로 map/views/<source>/image 와 video/<source> 에 남긴다.
- 탐지 이름 정리: 같은 소스의 같은 이름은 --label-merge-m 안이면 하나(신뢰도 높은 것)로, 소스마다 --label-max 개까지,
  신뢰도(conf)가 있으면 --label-min-conf 미만은 숨긴다.
- --video: 영상 찍기용 — 패널 접기, 방 밖 위에서 내려다보는 눈(--spin 으로 천천히 돎, 0 = 멈춤), 어두운 배경,
  옅은 격자. 카메라 축(map/cameras)은 처음에 숨긴다(왼쪽 패널에서 다시 켠다). --hide 와 함께 쓴다.
- --layout: 관제 배치 — 왼쪽 3D 지도(약 70 %), 오른쪽 위아래로 소스 영상(video/<source> 마다 2D 칸), hud 시계열, hud 표.
  --video 와 함께 쓸 수 있다. 새 소스 영상이 보이면 배치를 다시 보낸다.
- kind 별 그리기(DRAWERS): coverage → ds_resources.twin.viewer_coverage.log(rr, msg),
  zones → ds_resources.twin.viewer_zones.log(rr, msg, t) 를 늦게 import 해 부른다 (모듈이 없으면 건너뜀).
- --web: 창 대신 웹 뷰어(gRPC + http) 를 띄운다 — WSLg 창이 안 될 때. --save: .rrd 로도 남긴다(나중에 rerun 으로 연다).
"""
from __future__ import annotations

import argparse
import importlib
import inspect
import json
import math
import os
import sys
import threading
import time
import urllib.request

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
            if msg.get("map_id") != self.map_id:
                self.sources = {}                        # 다른 지도 — 이전 지도의 카메라 · 로봇 표시도 남기지 않는다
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


def find_start(r, stream, page=8, limit=500):
    """가장 최근 snapshot 의 id (포함) — 없으면 '0'.
    몇 개씩 거꾸로 읽는다 — snapshot 하나가 수 MB(점 수십만 개)라 500개를 한 번에 읽으면 Redis 읽기가 시간 초과로
    죽었다 (2026-12-02 실측: 200개에 165 MB)"""
    hi, seen = "+", 0
    while seen < limit:
        got = r.xrevrange(stream, max=hi, count=page)
        if not got:
            break
        for mid, fields in got:
            data = fields.get(b"data") or fields.get("data")
            try:
                if json.loads(data).get("kind") == "snapshot":
                    return mid
            except (TypeError, ValueError):
                continue
        seen += len(got)
        last = got[-1][0]
        last = last.decode() if isinstance(last, bytes) else str(last)
        hi = "(" + last                                    # 그 id 바로 앞부터
        if len(got) < page:
            break
    return "0"


def _floor_grid(rr, half=6):
    lines = []
    for a in range(-half, half + 1):
        lines.append([[a, -half, 0], [a, half, 0]])
        lines.append([[-half, a, 0], [half, a, 0]])
    rr.log("map/grid", rr.LineStrips3D(lines, colors=[[90, 90, 90]], radii=0.004), static=True)
    rr.log("map/origin", rr.Arrows3D(vectors=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                     colors=[[230, 60, 60], [60, 200, 60], [60, 120, 240]],
                                     labels=["x 정면", "y", "z 위"]), static=True)


def _log_sources(rr, state):
    for src, s in state.sources.items():
        T = matrix_from_pose(s["T_map_frame"])
        rr.log("map/position/%s" % src, rr.Transform3D(translation=T[:3, 3], mat3x3=T[:3, :3]))
        rr.log("map/position/%s/axes" % src, rr.Arrows3D(vectors=[[0.3, 0, 0], [0, 0.3, 0], [0, 0, 0.5]],
                                                   colors=[[230, 60, 60], [60, 200, 60], [60, 120, 240]],
                                                   labels=["", "", "%s (%s)" % (src, s.get("provider") or "")]))


def _log_blocks(rr, state, keys, reset, clip_z=0.0, stride=1, static=False):
    """static=True 면 기록(시간 축)을 남기지 않고 최신 지도만 둔다 — 8초마다 수십만 점이 시간 축에 쌓여 브라우저가
    느려졌다 (2026-12-02). 시간 축으로 지도를 되돌려 보려면 3D 창 --keep-history"""
    if reset:
        # 새 지도(snapshot)는 지도 점만 새로 — 예전에는 map 전체를 지워 시야 · 로봇 · 사각지대 · Wi-Fi 가 지도를 새로 지을
        # 때마다(360 융합은 몇 초마다) 사라지고, 시야 안 영상이 사각뿔 없이 남아 오류가 났다 (2026-12-02)
        rr.log("map/cloud", rr.Clear(recursive=True), static=static)
    radius = state.voxel_m * 0.45
    for src, key in keys:
        xyz, rgb = state.blocks[(src, key)]
        if clip_z and clip_z > 0:                      # 천장 자르기 — 블록 안의 점만 거른다(지도 자체는 그대로)
            keep = xyz[:, 2] < clip_z
            xyz, rgb = xyz[keep], rgb[keep]
        if stride > 1:                                 # 보여 줄 점 수 상한 — 지도 자체는 그대로, 그리는 것만 솎는다
            xyz, rgb = xyz[::stride], rgb[::stride]
        rr.log("map/cloud/%s/%d_%d_%d" % ((src,) + tuple(key)), rr.Points3D(xyz, colors=rgb, radii=radius * (1.0 + 0.3 * (stride > 1))),
               static=static)


ROBOT_COLORS = [[255, 140, 0], [0, 190, 255], [255, 60, 160], [120, 220, 60]]


#: 3D 창에서 따로 켜고 끄는 표시 종류 — 왼쪽 패널의 map/<종류> 눈 아이콘, 또는 --hide 로 처음부터 숨김
OVERLAYS = {"cloud": "지도 점", "position": "소스 위치(고정 카메라 · 로봇)", "views": "소스 시야", "labels": "탐지 이름",
            "scene": "상황 설명", "grid": "바닥 격자", "tracks": "추적 궤적",
            "coverage": "바닥 칸(커버리지)", "zones": "구역", "wifi": "Wi-Fi 신호", "wifi_heat": "Wi-Fi 신호 지도",
            "wifi_warn": "Wi-Fi 약한 구역"}
#: 영상(video/<src>) · hud 는 map 밖 최상위 경로라 OVERLAYS(map/<종류>) 로 숨기지 않는다 — --layout 의 다른 칸에 나온다
#: 예전 이름 → 지금 이름 (--hide 와 런처 설정 twinViewerArgs 호환)
OVERLAY_ALIAS = {"cameras": "position", "robots": "position"}
#: 처음부터 숨기는 표시 — 시야 사각뿔은 왼쪽 패널 map/views 눈 아이콘으로 켠다 (2026-12-02 사용자). --show views 로 처음부터 켬
DEFAULT_HIDE = ("views", "wifi", "wifi_heat")   # Wi-Fi 신호도 처음엔 끔 — 블루프린트 map/wifi · map/wifi_heat 눈 아이콘으로 켠다 (2026-12-02)
VIDEO_HIDE = ()            # --video 에서 처음에 숨기는 표시 — 소스 위치(카메라 축)도 기본으로 보인다 (2026-12-02)
VIEW_DIST_M = 2.0       # 시야 사각뿔 길이 (m)
LABEL_MERGE_M = 0.5     # 같은 소스 · 같은 이름이 이 거리 안이면 하나로
REVEAL_ORDER = ["tracks", "labels", "zones", "scene"]   # --reveal 이 켜는 차례 — 소스 위치(cameras · robots) · 사각지대(coverage)는 처음부터 켬
LABEL_MAX = 12          # 소스마다 탐지 이름 최대 개수
LABEL_MIN_CONF = 0.25   # 신뢰도(conf)가 있으면 이 값 미만은 숨김
TRACK_LIFT_M = 0.03     # 궤적 선을 바닥 점에 묻히지 않게 살짝 띄움

#: kind 별 그리기 모듈 — 늦게 import 해 log(rr, msg) 또는 log(rr, msg, t) 를 부른다. 없으면 건너뜀
DRAWERS = {"coverage": "ds_resources.twin.viewer_coverage", "zones": "ds_resources.twin.viewer_zones",
           "wifi": "ds_resources.twin.viewer_wifi", "objects": "ds_resources.twin.viewer_objects",
           "event_note": "ds_resources.twin.viewer_objects",     # VLM 설명 — 같은 변화 기록 글 칸에
           "map_proposal": "ds_resources.twin.viewer_objects",   # 맵 확정 제안 · 결과 (mapflow.py)
           "map_confirmed": "ds_resources.twin.viewer_objects",
           "track_stats": "ds_resources.twin.viewer_tracks"}     # 궤적 통계 열지도 (tracks.stats_message)
_drawer_cache: dict = {}


def _color(colors, key):
    return colors.setdefault(key, ROBOT_COLORS[len(colors) % len(ROBOT_COLORS)])


_VIEW_KIND: dict = {}   # 소스 → 마지막으로 그린 시야 꼴 (pano | pinhole)


def _log_views(rr, views, colors, shown=None):
    """소스가 보는 시야 — 원근 카메라는 사각뿔(Pinhole), 360 은 카메라 둘레 원.
    shown(set) 을 넘기면 사라진 소스만 지운다 — 사각뿔 안 영상(map/views/<src>/image)이 메시지마다 깜빡이지 않게"""
    srcs = {str(v.get("source")) for v in views}
    if shown is None:
        rr.log("map/views", rr.Clear(recursive=True))
    else:
        for gone in sorted(shown - srcs):
            rr.log("map/views/%s" % gone, rr.Clear(recursive=True))
        shown.clear()
        shown.update(srcs)
    for v in views:
        src = str(v.get("source"))
        T = np.asarray(v["T"], np.float64)
        c = _color(colors, src)
        path = "map/views/%s" % src
        kind = "pano" if (v.get("kind") == "pano" or not v.get("K")) else "pinhole"
        if shown is not None and _VIEW_KIND.get(src) not in (None, kind):
            rr.log(path, rr.Clear(recursive=False))      # 360 ↔ 원근이 바뀔 때만 이전 표시를 지운다 (영상은 둔다).
        _VIEW_KIND[src] = kind                           # 메시지마다 지우면 사각뿔이 잠깐 없는 틈에 안 영상이 오류가 난다
        if kind == "pano":
            o = T[:3, 3]
            ring = [[o[0] + 0.6 * math.cos(a), o[1] + 0.6 * math.sin(a), o[2]] for a in np.linspace(0, 2 * math.pi, 49)]
            rr.log(path, rr.LineStrips3D([ring], colors=[c], radii=0.02, labels=["%s 360°" % src]))
            continue
        rr.log(path, rr.Transform3D(translation=T[:3, 3], mat3x3=T[:3, :3]))
        rr.log(path, rr.Pinhole(image_from_camera=v["K"], width=v["width"], height=v["height"],
                                camera_xyz=rr.ViewCoordinates.RDF, image_plane_distance=VIEW_DIST_M,
                                color=c, line_width=0.035))


def clean_labels(labels, merge_m=LABEL_MERGE_M, max_per_source=LABEL_MAX, min_conf=LABEL_MIN_CONF):
    """탐지 이름 정리 → {source: [label]}. 신뢰도 높은 것부터 보며, 같은 소스 · 같은 이름이 merge_m 안에 이미 있으면
    버리고(가장 높은 것 남김), 소스마다 max_per_source 개까지. conf 가 있으면 min_conf 미만은 숨김(없으면 둔다)"""
    by = {}
    for x in labels or []:
        conf = x.get("conf")
        if conf is not None and min_conf and float(conf) < min_conf:
            continue
        by.setdefault(str(x.get("source")), []).append(x)
    out = {}
    for src, xs in by.items():
        xs = sorted(xs, key=lambda x: -float(x.get("conf") if x.get("conf") is not None else 0.0))
        kept = []
        for x in xs:
            p = np.asarray(x["xyz"], np.float64)
            if any(k.get("name") == x.get("name") and np.linalg.norm(np.asarray(k["xyz"], np.float64) - p) <= merge_m
                   for k in kept):
                continue
            kept.append(x)
            if max_per_source and len(kept) >= max_per_source:
                break
        out[src] = kept
    return out


#: 위에서 본 지도(2D) — 처음 완성된 지도로 한 번 그린 그림과 그 좌표 (2026-12-02 사용자: 2D, 실시간 아님, 탐지 이름만 실시간)
LAST_VIEWS: list = []    # 최근 labels 메시지의 소스 시야 (사각지대 품질 색)
TOP = {"done": False, "x_max": 0.0, "y_max": 0.0, "res": 0.05, "w": 0, "h": 0}
TOP_RES_M = 0.05


def top_image(blocks, clip_z=2.0, res=TOP_RES_M, max_side=1600):
    """지도 블록들 → 위에서 본 그림 (H, W, 3) uint8 과 좌표 {x_max, y_max, res, w, h}.
    화면 위가 x(정면), 오른쪽이 −y. 칸마다 천장 자르기 아래에서 가장 높은 점의 색 (없으면 어두운 배경)"""
    xs, cs = [], []
    for xyz, rgb in blocks:
        if len(xyz):
            xs.append(np.asarray(xyz, np.float32))
            cs.append(np.asarray(rgb, np.uint8))
    if not xs:
        return None, None
    xyz, rgb = np.concatenate(xs), np.concatenate(cs)
    if clip_z and clip_z > 0:
        keep = xyz[:, 2] < clip_z
        xyz, rgb = xyz[keep], rgb[keep]
    if not len(xyz):
        return None, None
    lo, hi = np.percentile(xyz[:, :2], 0.5, axis=0), np.percentile(xyz[:, :2], 99.5, axis=0)   # 먼 잡음 점은 뺀다
    res = max(res, float(max(hi - lo)) / max_side)
    w = int((hi[1] - lo[1]) / res) + 1
    h = int((hi[0] - lo[0]) / res) + 1
    col = ((hi[1] - xyz[:, 1]) / res).astype(np.int64)
    row = ((hi[0] - xyz[:, 0]) / res).astype(np.int64)
    ok = (col >= 0) & (col < w) & (row >= 0) & (row < h)
    col, row, z, rgb = col[ok], row[ok], xyz[ok, 2], rgb[ok]
    order = np.argsort(z)                                  # 높은 점이 나중에 칠해져 위에 남는다
    img = np.full((h, w, 3), 24, np.uint8)
    img[row[order], col[order]] = rgb[order]
    return img, {"x_max": float(hi[0]), "y_max": float(hi[1]), "res": res, "w": w, "h": h}


def top_uv(xyz, top=None):
    """지도 좌표 → 위에서 본 그림의 (u, v) 화소"""
    t = top or TOP
    return [(t["y_max"] - float(xyz[1])) / t["res"], (t["x_max"] - float(xyz[0])) / t["res"]]


def class_key(name):
    """탐지 이름 → 엔티티 경로 한 칸 (공백 · / 는 _ 로). 왼쪽 패널 map/labels/<클래스> 로 클래스마다 켜고 끈다"""
    k = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in str(name or "object").strip())
    return k or "object"


def _log_labels(rr, msg, colors, opts=None, shown=None):
    """kind "labels" — 탐지 이름(이름 · 거리 근거)을 지도 위 점으로. 소스마다 한 묶음, 오면 그 묶음을 바꾼다.
    opts: {"merge_m", "max_per_source", "min_conf"} (clean_labels). 추적 궤적(tracks) · 시야(views)도 함께"""
    by = clean_labels(msg.get("labels"), **(opts or {}))
    rr.log("map/labels", rr.Clear(recursive=True))
    rr.log("map/labels", rr.Points3D(np.zeros((0, 3))))    # 탐지가 없을 때도 블루프린트에 map/labels 가 보이게
    rr.log("map/scene", rr.Clear(recursive=True))
    _log_views(rr, msg.get("views") or [], colors, shown)
    _log_tracks(rr, msg.get("tracks") or [], colors)
    texts = msg.get("texts") or []
    for t in texts:                                       # 상황 분석(VLM) 글 — 카메라 위에 짧게, 전체는 글 패널(scene)
        short = t["text"] if len(t["text"]) <= 60 else t["text"][:58] + "…"
        rr.log("map/scene/%s" % t["source"], rr.Points3D([t["xyz"]], colors=[[40, 40, 40]], radii=0.03,
                                                         labels=["%s: %s" % (t["source"], short)]))
    if texts:
        rr.log("scene", rr.TextDocument("\n\n".join(
            ("**%s**  질문: %s\n\n%s" % (t["source"], t["prompt"], t["text"])) if t.get("prompt")
            else "**%s** %s" % (t["source"], t["text"]) for t in texts), media_type=rr.MediaType.MARKDOWN))
    groups = {}                                           # 클래스별 → 소스별 (왼쪽 패널에서 클래스마다 눈 아이콘으로 고른다)
    for src, xs in by.items():
        for x in xs:
            groups.setdefault((class_key(x.get("name")), src), []).append(x)
    if TOP["done"]:
        rr.log("top/labels", rr.Clear(recursive=True))
    for (cls, src), xs in sorted(groups.items()):
        c = _color(colors, "label:" + src)
        rr.log("map/labels/%s/%s" % (cls, src), rr.Points3D([x["xyz"] for x in xs], colors=[c] * len(xs), radii=0.06,
                                                           labels=["%s (%s)" % (x["name"], src) for x in xs]))
        if TOP["done"]:                                    # 위에서 본 지도에는 탐지 이름만 실시간으로
            rr.log("top/labels/%s/%s" % (cls, src), rr.Points2D([top_uv(x["xyz"]) for x in xs], colors=[c] * len(xs),
                                                                radii=4.0, labels=[str(x["name"]) for x in xs]))


def _log_tracks(rr, tracks, colors):
    """labels 메시지의 tracks — 물체마다 지나온 길(선, 바닥에서 조금 띄움)과 지금 자리(점, 「이름 #id」). 소스 색"""
    rr.log("map/tracks", rr.Clear(recursive=True))
    for tk in tracks:
        xyz = tk.get("xyz")
        if not xyz:
            continue
        src = str(tk.get("source"))
        c = _color(colors, "label:" + src)
        path = "map/tracks/%s/%s" % (src, tk.get("track_id"))
        trail = tk.get("trail") or []
        if len(trail) >= 2:
            rr.log(path + "/trail", rr.LineStrips3D([[[p[0], p[1], p[2] + TRACK_LIFT_M] for p in trail]],
                                                    colors=[c], radii=0.015))
        rr.log(path, rr.Points3D([xyz], colors=[c], radii=0.07,
                                 labels=["%s #%s" % (tk.get("name") or "?", tk.get("track_id"))]))


def _fmt(v, f="%.1f"):
    return "-" if v is None else f % v


def hud_text(msg):
    """kind "hud" → 마크다운 표 (소스 fps · 지연, GPU, 복셀, 프레임, 추가 소스, 위치 특정)"""
    rows = ["| 소스 | fps | 지연 ms |", "|---|---|---|"]
    for src, s in sorted((msg.get("sources") or {}).items()):
        rows.append("| %s | %s | %s |" % (src, _fmt(s.get("fps")), _fmt(s.get("lag_ms"), "%.0f")))
    gpu, tot = msg.get("gpu_mb"), msg.get("gpu_total_mb")
    rows += ["", "| 항목 | 값 |", "|---|---|",
             "| GPU | %s |" % ("-" if gpu is None else ("%d / %d MB" % (gpu, tot) if tot else "%d MB" % gpu)),
             "| 복셀 | %s |" % msg.get("voxels", "-"), "| 프레임 | %s |" % msg.get("frames", "-")]
    extras = msg.get("extras") or {}
    if extras:
        rows.append("| 추가 소스 | %s |" % ", ".join("%s(%s) %s" % (n, e.get("method") or "", "놓임" if e.get("placed") else "대기")
                                                     for n, e in sorted(extras.items())))
    loc = msg.get("localize") or {}
    if loc:
        rows.append("| 위치 특정 | %s |" % ", ".join("%s %s/%s" % (n, l.get("ok", 0), l.get("tries", 0))
                                                     for n, l in sorted(loc.items())))
    return "\n".join(rows)


def _log_hud(rr, msg):
    """kind "hud" — 표(hud) 와 시계열(hud/<src>/fps, hud/<src>/lag_ms, hud/gpu_mb)"""
    rr.log("hud", rr.TextDocument(hud_text(msg), media_type=rr.MediaType.MARKDOWN))
    for src, s in (msg.get("sources") or {}).items():
        for k in ("fps", "lag_ms"):
            if s.get(k) is not None:
                rr.log("hud/%s/%s" % (src, k), rr.Scalars(float(s[k])))
    if msg.get("gpu_mb") is not None:
        rr.log("hud/gpu_mb", rr.Scalars(float(msg["gpu_mb"])))


def _drawer(kind):
    """DRAWERS[kind] 모듈의 log — 한 번만 import 해 둔다. 없으면 None"""
    if kind not in _drawer_cache:
        fn = None
        try:
            fn = getattr(importlib.import_module(DRAWERS[kind]), "log", None)
        except Exception:                                   # 모듈 없음 · 깨짐 — 그 표시만 건너뛴다
            fn = None
        _drawer_cache[kind] = fn
    return _drawer_cache[kind]


def _dispatch(rr, msg, t=None):
    """kind 가 DRAWERS 에 있으면 그 모듈의 log(rr, msg) 또는 log(rr, msg, t) 를 부른다 → 그렸나"""
    kind = msg.get("kind")
    if kind not in DRAWERS:
        return False
    fn = _drawer(kind)
    if fn is None:
        return False
    try:
        n = len([p for p in inspect.signature(fn).parameters.values()
                 if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)])
    except (TypeError, ValueError):
        n = 2
    try:
        fn(rr, msg, time.time() if t is None else t) if n >= 3 else fn(rr, msg)
    except Exception as e:                                  # 그리기 하나가 창 전체를 멈추지 않게
        print("%s 그리기 실패: %s" % (kind, e), file=sys.stderr, flush=True)
        return False
    return True


def shrink_jpeg(jpeg, max_width=640, quality=70):
    """큰 JPEG 를 가로 max_width 로 줄여 다시 담는다 — 360 한 장이 1.1 MB 라 0.3 초마다 그대로 보내면 3D 창(브라우저)의
    메모리가 차서 죽었다 (2026-12-02). PIL 의 draft 로 JPEG 를 작게 풀어 빠르다. 못 줄이면 그대로"""
    if not max_width or len(jpeg) < 200_000:
        return jpeg
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg))
        if im.width <= max_width:
            return jpeg
        im.draft("RGB", (max_width, int(im.height * max_width / im.width)))
        im = im.convert("RGB")
        if im.width > max_width:
            im = im.resize((max_width, max(1, int(im.height * max_width / im.width))))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=quality)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return jpeg


class FrameFetcher:
    """views 의 frame_url(소스 최신 JPEG) 을 소스마다 every 초에 한 번만 받아, 풀지 않고 EncodedImage 로 남긴다:
    video/<src> (「소스 영상」 탭 · --layout 옆 칸) 에만 남긴다 — 지도 위에는 시야 범위만. 받기 실패는 무시"""

    def __init__(self, rr, every=1.0, timeout=2.0, opener=None, max_width=640, history=False):
        self.rr, self.every, self.timeout = rr, float(every), float(timeout)
        self.history = bool(history)
        self.max_width = int(max_width or 0)
        self.opener = opener or urllib.request.urlopen
        self.urls: dict[str, tuple[str, bool]] = {}         # src → (url, 원근 사각뿔 있나)
        self.last: dict[str, float] = {}
        self.seen: set[str] = set()                         # 영상을 한 번이라도 남긴 소스 (--layout 칸)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None

    def update(self, views):
        urls = {}
        for v in views or []:
            if v.get("frame_url"):
                urls[str(v.get("source"))] = (v["frame_url"], not (v.get("kind") == "pano" or not v.get("K")))
        with self.lock:
            self.urls = urls

    def fetch(self, url):
        with self.opener(url, timeout=self.timeout) as resp:
            return resp.read()

    def poll(self, now=None):
        """한 바퀴 — 때가 된 소스만 받는다 → 남긴 소스 수"""
        now = time.time() if now is None else now
        with self.lock:
            urls = dict(self.urls)
        n = 0
        for src, (url, pinhole) in urls.items():
            if now - self.last.get(src, -1e18) < self.every:
                continue
            self.last[src] = now
            try:
                jpeg = self.fetch(url)
            except Exception:
                continue
            if not jpeg:
                continue
            rr = self.rr
            try:
                rr.set_time("map_time", timestamp=now)
            except Exception:
                pass
            img = rr.EncodedImage(contents=shrink_jpeg(jpeg, self.max_width), media_type="image/jpeg")
            rr.log("video/%s" % src, img, static=not self.history)   # 실시간 화면은 최신 장만 (시간 축에 쌓지 않음)                 # 실시간 영상은 「소스 영상」 탭(또는 --layout 옆 칸)에만 —
            # 지도 위에는 시야 범위(사각뿔, 360 은 원)만 그린다 (2026-12-02 사용자: 영상은 다른 탭으로)
            self.seen.add(src)
            n += 1
        return n

    def _run(self):
        while not self.stop.is_set():
            self.poll()
            self.stop.wait(min(0.2, self.every))

    def start(self):
        self.thread = threading.Thread(target=self._run, name="twin-frames", daemon=True)
        self.thread.start()
        return self


TOP_EYE = dict(position=(0.0, 0.0, 14.0), look_target=(0.0, 0.0, 0.0), eye_up=(1.0, 0.0, 0.0))   # 위에서, x(정면)가 화면 위


def build_blueprint(rrb, hide=(), video=False, layout=False, spin=0.0, sources=(), top=False):
    """보낼 배치(Blueprint) — 숨김(--hide) · 영상 찍기(--video) · 관제 배치(--layout) 를 한 3D 칸에 모은다. 없으면 None"""
    hide = list(dict.fromkeys(list(hide) + (list(VIDEO_HIDE) if video else [])))
    # 늘 보낸다 — 배치가 없으면 Rerun 이 루트(/)에 3D 칸 하나를 만들어 video/<소스> 2D 영상까지 넣어 오류가 났다 (2026-12-02)
    kw = {}
    if hide:                                               # 숨김은 「안 보임」 설정이라 패널의 눈 아이콘으로 다시 켠다
        kw["overrides"] = {"map/%s" % h: rrb.EntityBehavior(visible=False) for h in hide}
    if video:
        kw["eye_controls"] = rrb.EyeControls3D(position=(-6.0, 0.0, 5.0), look_target=(2.0, 0.0, 0.8),
                                               eye_up=(0.0, 0.0, 1.0), spin_speed=float(spin or 0.0))
        kw["background"] = rrb.Background(kind="SolidColor", color=[18, 20, 24])
        kw["line_grid"] = rrb.LineGrid3D(visible=True, spacing=1.0, stroke_width=0.5, color=[70, 70, 70, 90])
    view3d = rrb.Spatial3DView(origin="/", contents=["map/**"], name="map", **kw)
    main = view3d
    if top:                                                # 위에서 본 지도 — 지도 · 소스 위치 · 시야를 2D 처럼
        tkw = {k: v for k, v in kw.items() if k != "eye_controls"}
        topv = rrb.Spatial2DView(origin="top", name="위에서 본 지도")   # 처음 완성된 지도 그림 + 실시간 탐지 이름
        main = rrb.Horizontal(view3d, topv, column_shares=[1, 1]) if not layout else rrb.Vertical(view3d, topv, row_shares=[6, 4])
    view3d = main
    if layout:
        srcs = sorted(sources)
        vids = [rrb.Spatial2DView(origin="video/%s" % s, name=s) for s in srcs] or \
               [rrb.Spatial2DView(origin="video", name="video")]
        side = rrb.Vertical(*vids, rrb.TimeSeriesView(origin="hud", name="hud"),
                            rrb.TextDocumentView(origin="hud", name="hud 표"),
                            rrb.TextDocumentView(origin="scene", name="상황 분석(VLM)"),
                            rrb.TextDocumentView(origin="changes", name="변화 기록"),
                            rrb.TextDocumentView(origin="wifi_status", name="Wi-Fi"))
        body = rrb.Horizontal(view3d, side, column_shares=[7, 3])
    else:
        body = view3d
        srcs = sorted(sources)
        if srcs:                                           # 실시간 카메라 화면은 지도 옆 칸으로 (지도 위에는 시야 범위만)
            body = rrb.Horizontal(body, rrb.Vertical(*[rrb.Spatial2DView(origin="video/%s" % s, name=s) for s in srcs],
                                                     rrb.TextDocumentView(origin="changes", name="변화 기록"),
                                                     rrb.TextDocumentView(origin="wifi_status", name="Wi-Fi"),
                                                     name="카메라 화면", row_shares=[4] * len(srcs) + [1, 1]),
                                  column_shares=[7, 3])
    extra = [] if video else [rrb.TimePanel(state="expanded")]   # 아래 시간 칸 — ⏸ 로 지금 상태에서 멈춤, ▶ 로 실시간
    return rrb.Blueprint(body, *extra, collapse_panels=bool(video))


ROBOT_SCALE = 1.6       # 실제보다 크게 — 지도 점(복셀 2.5 cm)에 묻히지 않게
BEACON_M = 2.6          # 표지 기둥 높이 — 3D 창이 그리는 천장 자르기(2 m)보다 높아 벽 위로 이름표가 보인다


def robot_model(xyz, yaw, legged=False, scale=ROBOT_SCALE):
    """지도 위 로봇 모형 (지도 좌표, 바닥 z=0) → [(이름, centers, half_sizes, 색 배율)].
    라이선스가 걸린 외부 모형 대신 상자로 그린다: 몸통 · 카메라 머리 · 바퀴(또는 다리)"""
    x, y = float(xyz[0]), float(xyz[1])
    c, s = math.cos(yaw), math.sin(yaw)

    k = float(scale)

    def at(fx, fy, z):                                   # 로봇 앞(fx) · 왼(fy) 오프셋 → 지도
        fx, fy, z = fx * k, fy * k, z * k
        return [x + fx * c - fy * s, y + fx * s + fy * c, z]

    def hs(a, b, d):
        return [a * k, b * k, d * k]
    lift = 0.30 if legged else 0.06                      # 몸통 아래 높이 (다리 · 바퀴)
    parts = [("body", [at(0, 0, lift + 0.09)], [hs(0.24, 0.15, 0.09)], 1.0),
             ("head", [at(0.20, 0, lift + 0.22)], [hs(0.06, 0.09, 0.05)], 0.7)]
    feet = [(0.17, 0.17), (0.17, -0.17), (-0.17, 0.17), (-0.17, -0.17)]
    if legged:
        parts.append(("legs", [at(fx, fy, lift / 2) for fx, fy in feet], [hs(0.03, 0.03, lift / 2)] * 4, 0.45))
    else:
        parts.append(("wheels", [at(fx, fy, 0.06) for fx, fy in feet], [hs(0.06, 0.03, 0.06)] * 4, 0.35))
    return parts


def _quat_z(yaw):
    return [0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)]          # xyzw


#: 로봇마다 마지막으로 위치를 찾은 때 — 특징점 매칭은 가끔만 맞아, 오래된 위치를 지금 것처럼 보이지 않게 (2026-12-02)
ROBOT_SEEN: dict = {}       # 이름 → {"xyz", "ts", "color", "stale"}
ROBOT_STALE_S = 30.0        # 이보다 오래되면 회색 「마지막 위치 N초 전」


def known_positions(state=None):
    """지금 3D 창이 아는 소스 위치 {이름: [x, y, z]} — 고정 카메라 자세(지도 메시지)와 최근 로봇 위치"""
    out = {}
    for src, sv in ((state.sources if state is not None else {}) or {}).items():
        try:
            T = matrix_from_pose(sv["T_map_frame"])
            out[src] = [float(v) for v in T[:3, 3]]
        except Exception:  # noqa: BLE001
            continue
    for name, r in ROBOT_SEEN.items():
        out[name] = list(r["xyz"])
    return out


def refresh_robot_age(rr, now=None):
    """로봇 이름표에 마지막 위치의 나이를 붙이고, 오래되면 회색으로 (스트림은 그대로 — 3D 창에서만)"""
    now = time.time() if now is None else now
    for name, r in ROBOT_SEEN.items():
        age = now - r["ts"]
        stale = age > ROBOT_STALE_S
        if not stale and not r.get("stale") and age < 5:
            continue
        x, y = float(r["xyz"][0]), float(r["xyz"][1])
        col = [120, 120, 120] if stale else r["color"]
        label = "로봇 %s (마지막 위치 %d초 전)" % (name, int(age)) if age >= 5 else "로봇 %s" % name
        rr.log("map/position/%s/position" % name, rr.Points3D([[x, y, BEACON_M + 0.08]], colors=[col], radii=0.14,
                                                              labels=[label]))
        r["stale"] = stale


def _log_robot(rr, msg, colors):
    """kind "robot_pose" (실험) — 로봇 모형(몸통 · 카메라 · 바퀴 또는 다리) · 표지 기둥과 이름표 · 바닥 고리 ·
    시선(화살표) · 지나온 길(선). 지도 점에 묻히지 않게 크게, 로봇 색으로"""
    name = str(msg.get("source") or "robot")
    pose = msg.get("pose") or {}
    xyz = pose.get("xyz")
    if not xyz:
        return
    c = colors.setdefault(name, ROBOT_COLORS[len(colors) % len(ROBOT_COLORS)])
    yaw = math.radians(float(pose.get("yaw_deg") or 0.0))
    base = "map/position/%s" % name                   # 소스 위치 묶음 — 고정 카메라와 같은 자리 (시야는 map/views 따로)
    ROBOT_SEEN[name] = {"xyz": [float(v) for v in xyz], "ts": float(msg.get("ts_ms") or time.time() * 1000) / 1000.0,
                        "color": list(c), "stale": False}
    legged = any(k in name.lower() for k in ("robot1", "go1", "a2", "dog"))
    q = _quat_z(yaw)
    for part, centers, halves, k in robot_model(xyz, yaw, legged):
        col = [int(v * k) for v in c]
        rr.log("%s/model/%s" % (base, part), rr.Boxes3D(centers=centers, half_sizes=halves,
                                                        quaternions=[rr.Quaternion(xyzw=q)] * len(centers),
                                                        colors=[col] * len(centers), fill_mode="solid"))
    x, y = float(xyz[0]), float(xyz[1])
    rr.log(base + "/beacon", rr.LineStrips3D([[[x, y, 0.0], [x, y, BEACON_M]]], colors=[c], radii=0.025))
    rr.log(base + "/position", rr.Points3D([[x, y, BEACON_M + 0.08]], colors=[c], radii=0.14,
                                           labels=["로봇 %s%s" % (name, " (주행 기록)" if pose.get("via") == "odom" else "")]))
    ring = [[x + 0.45 * math.cos(a), y + 0.45 * math.sin(a), 0.01] for a in np.linspace(0, 2 * math.pi, 33)]
    rr.log(base + "/ring", rr.LineStrips3D([ring], colors=[c], radii=0.012))
    rr.log(base + "/heading", rr.Arrows3D(origins=[[x, y, 0.25]], vectors=[[0.7 * math.cos(yaw), 0.7 * math.sin(yaw), 0.0]],
                                          colors=[c], radii=0.025))
    trail = msg.get("trail") or []
    if len(trail) >= 2:
        rr.log(base + "/path", rr.LineStrips3D([[[p[0], p[1], 0.02] for p in trail]], colors=[c], radii=0.02))


def _wslg_x11(env=None):
    """WSLg 에서는 3D 창(Rerun, winit)을 X11(XWayland)로 띄운다 — Wayland 로 뜨면 창 위에서 마우스 커서가 사라진다
    (2026-12-02 실측). DISPLAY 가 있을 때만, DS_TWIN_WAYLAND=1 이면 그대로 둔다. 바꿨으면 True"""
    env = os.environ if env is None else env
    if env.get("DS_TWIN_WAYLAND") == "1" or not env.get("DISPLAY") or not env.get("WAYLAND_DISPLAY"):
        return False
    if not (env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP") or _is_wsl()):
        return False
    if not _has_xkb_x11():                          # X11 로 뜨려면 libxkbcommon-x11 이 있어야 한다 — 없으면 창이 안 뜬다
        print("3D 창: WSLg 에서 마우스 커서가 사라지면 sudo apt install libxkbcommon-x11-0 후 다시 띄우세요 "
              "(X11 로 띄워 커서가 보이게 한다)", file=sys.stderr, flush=True)
        return False
    env.pop("WAYLAND_DISPLAY", None)
    return True


def _has_xkb_x11():
    import ctypes.util
    return bool(ctypes.util.find_library("xkbcommon-x11"))


def _is_wsl():
    try:
        with open("/proc/version", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


WEB_URL_FILE = "/tmp/ds_launcher/twin_web_url"


def free_port(port, tries=10):
    """port 부터 빈 포트 (못 찾으면 port 그대로)"""
    import socket
    for p in range(int(port), int(port) + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # 방금 닫은 포트(TIME_WAIT)는 빈 것으로
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    return int(port)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin.viewer")
    ap.add_argument("--stream", default="twin_stream:zoneA")
    ap.add_argument("--redis", default=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"))
    ap.add_argument("--web", action="store_true", help="창 대신 웹 뷰어")
    ap.add_argument("--web-port", type=int, default=9090)
    ap.add_argument("--grpc-port", type=int, default=9877, help="--web: 데이터를 내주는 gRPC 포트 (창 rerun 앱의 9876 과 다르게)")
    ap.add_argument("--server-memory", default="512MiB", help="--web: gRPC 서버가 쥐는 최대 메모리 (넘으면 오래된 것부터 버림)")
    ap.add_argument("--save", help=".rrd 파일로도 남긴다")
    ap.add_argument("--once", action="store_true", help="지금 스트림에 있는 것만 그리고 끝")
    ap.add_argument("--idle-exit", type=float, default=0, help="이 초 동안 새 메시지가 없으면 끝 (0 = 계속)")
    ap.add_argument("--hide", default="",
                    help="처음에 숨길 표시 (쉼표로): %s. 3D 창 왼쪽 패널에서 실행 중에 다시 켤 수 있다"
                         % ", ".join("%s=%s" % kv for kv in OVERLAYS.items()))
    ap.add_argument("--show", default="", help="처음부터 켤 기본 숨김 표시 (쉼표로), 예) views")
    ap.add_argument("--clip-z", type=float, default=2.0,
                    help="이 높이(m, 바닥 0) 위의 점은 그리지 않는다 — 천장 · 조명이 방 안을 덮지 않게 (README 그림과 같다). 0 = 자르지 않음")
    ap.add_argument("--video", action="store_true",
                    help="영상 찍기 — 패널 접기 · 방 밖 위에서 보는 눈 · 어두운 배경 · 옅은 격자, 카메라 축은 처음에 숨김")
    ap.add_argument("--spin", type=float, default=0.0, help="--video 눈이 도는 빠르기 (0 = 멈춤)")
    ap.add_argument("--layout", action="store_true",
                    help="관제 배치 — 3D 지도(약 70%%) 옆에 소스 영상(video/<src>) · hud 시계열 · hud 표")
    ap.add_argument("--reveal", type=float, default=0.0,
                    help="영상용 — 지도가 들어온 뒤 이 초마다 표시를 하나씩 켠다(시야 → 로봇 → Wi-Fi → 사각지대 → 궤적 → "
                         "탐지 이름 → 구역 → 상황 설명). 0 = 처음부터 모두")
    ap.add_argument("--no-top", action="store_true", help="위에서 본 지도 칸을 빼다 (기본은 넣는다)")
    ap.add_argument("--top", action="store_true",
                    help="위에서 본 지도 칸을 더한다 — 지도 · 소스 위치(카메라 · 로봇) · 시야 · 사각지대를 2D 처럼 (x 정면이 위)")
    ap.add_argument("--top-after", type=float, default=20.0,
                    help="위에서 본 지도(2D)를 지도가 들어오고 이 초 뒤 한 번 그린다 (그 뒤로는 탐지 이름만 실시간)")
    ap.add_argument("--keep-history", action="store_true",
                    help="지도 점 · 카메라 화면도 시간 축에 남긴다 (되돌려 보기 가능, 대신 오래 켜 두면 느려진다)")
    ap.add_argument("--map-every", type=float, default=8.0,
                    help="지도 점을 다시 그리는 간격(초) — 지도는 느려도 되고, 카메라 화면 · 로봇 · 탐지는 바로 그린다")
    ap.add_argument("--max-points", type=int, default=300000, help="그릴 지도 점 수 상한 (0 = 전부). 넘으면 고르게 솎는다")
    ap.add_argument("--frame-max-width", type=int, default=640, help="카메라 화면을 이 가로로 줄여 보낸다 (0 = 그대로)")
    ap.add_argument("--frame-every", type=float, default=0.3,
                    help="views 의 frame_url 영상을 소스마다 이 초에 한 번 받는다 (0 = 받지 않음)")
    ap.add_argument("--label-merge-m", type=float, default=LABEL_MERGE_M, help="같은 소스 · 같은 이름을 하나로 묶는 거리(m)")
    ap.add_argument("--label-max", type=int, default=LABEL_MAX, help="소스마다 탐지 이름 최대 개수 (0 = 제한 없음)")
    ap.add_argument("--label-min-conf", type=float, default=LABEL_MIN_CONF, help="이 신뢰도 미만 탐지 이름은 숨김")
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
    _wslg_x11()
    rr.init("ds_twin_%s" % a.stream.split(":")[-1], spawn=not (a.web or a.save))
    if a.web:
        # Windows 브라우저로 본다 — 브라우저가 GPU 로 그려 WSLg 소프트웨어 렌더러보다 훨씬 빠르고 커서도 사라지지 않는다.
        # gRPC 포트는 창(rerun 앱, 9876)과 겹치지 않게 따로. 실시간이 먼저 오게 newest_first (2026-12-02)
        # 포트가 이미 쓰이면(남은 창 등) 다음 빈 포트로 — 9090 이 막혀 3D 화면이 안 뜨던 일 (2026-12-02)
        gport, wport = free_port(a.grpc_port), free_port(a.web_port)
        uri = rr.serve_grpc(grpc_port=gport, newest_first=True, server_memory_limit=a.server_memory)
        rr.serve_web_viewer(web_port=wport, open_browser=False, connect_to=uri)
        url = "http://localhost:%d/?url=%s" % (wport, uri.replace("+", "%2B"))
        print("웹 뷰어: %s" % url, flush=True)
        try:                                               # 런처가 이 주소를 읽어 브라우저를 연다 (부품 75_twin)
            os.makedirs(WEB_URL_FILE.rsplit("/", 1)[0], exist_ok=True)
            with open(WEB_URL_FILE, "w", encoding="utf-8") as fh:
                fh.write(url)
        except OSError:
            pass
    if a.save:
        rr.save(a.save)
    show = {OVERLAY_ALIAS.get(h.strip(), h.strip()) for h in a.show.split(",") if h.strip()}
    hide = [OVERLAY_ALIAS.get(h.strip(), h.strip()) for h in a.hide.split(",")
            if OVERLAY_ALIAS.get(h.strip(), h.strip()) in OVERLAYS]
    hide = list(dict.fromkeys([h for h in DEFAULT_HIDE if h not in show] + hide))
    import rerun.blueprint as rrb

    reveal = {"t0": None, "stage": -1}

    def reveal_hidden():
        """--reveal: 지도가 들어온 뒤 REVEAL_ORDER 를 a.reveal 초마다 하나씩 켠다 → 아직 숨길 종류"""
        if not a.reveal or reveal["t0"] is None:
            return list(REVEAL_ORDER) if a.reveal else []
        k = int((time.time() - reveal["t0"]) // a.reveal)
        return [o for i, o in enumerate(REVEAL_ORDER) if i > k]

    def send_layout(sources=()):
        bp = build_blueprint(rrb, list(dict.fromkeys(hide + reveal_hidden())), a.video, a.layout, a.spin, sources,
                             (a.top or not a.no_top))
        if bp is not None:
            rr.send_blueprint(bp)
    send_layout()
    label_opts = {"merge_m": a.label_merge_m, "max_per_source": a.label_max, "min_conf": a.label_min_conf}
    view_shown = set()
    frames = FrameFetcher(rr, a.frame_every, max_width=a.frame_max_width,
                          history=a.keep_history).start() if a.frame_every > 0 else None
    layout_srcs = set()
    rr.log("map", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    _floor_grid(rr)

    state = MapState()
    mapq = {"reset": False, "keys": set(), "at": 0.0, "ts": 0.0, "stride": 1}
    robot_colors = {}
    last = find_start(r, a.stream)
    first = True
    idle_since = time.time()
    while True:
        if first and last != "0":
            batch = r.xrange(a.stream, min=last)                    # snapshot 자신부터
            batch = [(a.stream.encode(), batch)]
        else:
            batch = r.xread({a.stream: last}, count=50, block=None if a.once else 1000)   # --once: 기다리지 않는다 (block=0 은 끝없이 기다림) or []
        first = False
        got = 0
        for _, entries in batch:
            for mid, fields in entries:
                last = mid
                try:
                    msg = json.loads(fields.get(b"data") or fields.get("data"))
                except (TypeError, ValueError):
                    continue
                kind = msg.get("kind")
                if kind in ("labels", "hud") or kind in DRAWERS:
                    rr.set_time("map_time", timestamp=msg.get("ts_ms", time.time() * 1000) / 1000.0)
                if kind == "labels":                           # 지도 위 탐지 이름 — 받을 때마다 새로 (지금 보이는 것만)
                    _log_labels(rr, msg, robot_colors, label_opts, view_shown)
                    LAST_VIEWS[:] = list(msg.get("views") or [])     # 사각지대 품질 색이 쓴다 (viewer_coverage)
                    if frames is not None:
                        frames.update(msg.get("views"))
                    got += 1
                    continue
                if kind == "hud":                              # 상태 표 · 시계열 (map 밖 최상위 hud)
                    _log_hud(rr, msg)
                    got += 1
                    continue
                if kind in DRAWERS:                            # coverage · zones — 다른 파일의 log 로
                    if kind == "wifi":                         # Wi-Fi 기기 자리 — 지금 아는 소스 위치로 채운다 (3D 창에서만)
                        try:
                            _w = importlib.import_module(DRAWERS["wifi"])
                            _w.KNOWN = known_positions(state)
                            _w.TOP = TOP                             # 위에서 본 2D 지도 좌표 (경고 테두리)
                        except Exception:  # noqa: BLE001
                            pass
                    if kind == "coverage":                     # 품질 색 — 지금 시야 · 고정 카메라 이름
                        try:
                            _c = importlib.import_module(DRAWERS["coverage"])
                            _c.VIEWS = list(LAST_VIEWS)
                            _c.FIXED = set(state.sources)
                        except Exception:  # noqa: BLE001
                            pass
                    _dispatch(rr, msg)
                    got += 1
                    continue
                if msg.get("kind") == "robot_pose":            # 지도 메시지가 아니다 — 따로 그린다
                    if state.map_id is not None and msg.get("map_id") not in (None, state.map_id):
                        continue                                # 다른(이전) 지도의 로봇 위치
                    _log_robot(rr, msg, robot_colors)
                    got += 1
                    continue
                keys, reset = state.apply(msg)
                mapq["reset"] = mapq["reset"] or reset          # 지도는 모았다가 --map-every 초마다 한 번만 그린다
                mapq["keys"].update(keys)
                mapq["ts"] = msg.get("ts_ms", 0) / 1000.0
                got += 1
        if (mapq["reset"] or mapq["keys"]) and time.time() - mapq["at"] >= a.map_every:
            mapq["at"] = time.time()
            rr.set_time("seq", sequence=state.seq)
            rr.set_time("map_time", timestamp=mapq["ts"])
            _log_sources(rr, state)
            n = state.n_points()
            stride = max(1, int(math.ceil(n / float(a.max_points)))) if a.max_points else 1
            if stride != mapq["stride"]:                          # 솎는 비율이 바뀌면 전부 다시
                mapq["reset"], mapq["stride"] = True, stride
            _log_blocks(rr, state, list(state.blocks) if mapq["reset"] else [k for k in mapq["keys"] if k in state.blocks],
                        mapq["reset"], a.clip_z, stride, static=not a.keep_history)
            mapq["reset"], mapq["keys"] = False, set()
            if not TOP["done"]:                                   # 위에서 본 지도 — 지도가 들어오고 --top-after 초 뒤 한 번
                mapq.setdefault("first", time.time())
                if time.time() - mapq["first"] >= a.top_after and n >= 20000:
                    img, t = top_image(state.blocks.values(), a.clip_z)
                    if img is not None:
                        TOP.update(t, done=True)
                        rr.log("top/map", rr.Image(img), static=True)
                        print("위에서 본 지도: %dx%d 화소 (%.0f cm/화소) — 이후 탐지 이름만 실시간" % (t["w"], t["h"], t["res"] * 100),
                              flush=True)
        if a.reveal and reveal["t0"] is None and state.n_points():         # 지도가 처음 들어왔다 — 차례로 켜기 시작
            reveal["t0"] = time.time()
        if a.reveal and reveal["t0"] is not None:
            k = min(len(REVEAL_ORDER), int((time.time() - reveal["t0"]) // a.reveal))
            if k != reveal["stage"]:
                reveal["stage"] = k
                send_layout(layout_srcs)
                if k < len(REVEAL_ORDER):
                    print("표시 켬: %s" % OVERLAYS.get(REVEAL_ORDER[k], REVEAL_ORDER[k]), flush=True)
        if frames is not None and frames.seen - layout_srcs:     # 새 소스 영상 — 2D 칸(옆 칸 또는 「소스 영상」 탭)을 늘린다
            layout_srcs |= frames.seen
            send_layout(layout_srcs)
        refresh_robot_age(rr)
        if got:
            idle_since = time.time()
            print("seq %d · 점 %d · 블록 %d" % (state.seq, state.n_points(), len(state.blocks)), flush=True)
        if a.once and not got:
            break
        if a.idle_exit and time.time() - idle_since > a.idle_exit:
            break
    if frames is not None:
        frames.stop.set()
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
