"""트윈 지도 위 탐지 이름 — 런처에서 켠 탐지 기능(물체 · 처음 보는 물체 · 지정 물체 · 하천 …)의 결과를 지도에 올린다.

새 탐지를 돌리지 않는다. 비전이 이미 내는 Redis vision_stream:<소스>:<모델> 의 최근 결과를 읽어
  1) 상자 중심 → 그 카메라의 광선 (360 파노라마는 등장방형 식, RealSense 는 보정값 K, 로봇은 시야각 K)
  2) 카메라의 지도 자세(첫 고정 카메라는 바닥 정합, 다른 고정 카메라는 LightGlue 정합, 로봇은 LightGlue 위치 특정)로 지도 좌표
  3) 위치: 탐지에 거리(dist)가 있으면 그 거리, 없으면 광선에 가장 먼저 닿는 지도 점
→ twin_stream 에 kind "labels" 로 낸다 (3D 창이 이름과 점으로 그린다).
상황 분석(VLM)을 함께 켰으면 그 소스의 최근 설명 글(vlm_stream:<소스>)도 texts 로 실어 카메라 위에 띄운다.
소스마다 보는 시야(카메라 자세와 K, 360 은 pano)도 views 로 싣는다 — 3D 창이 시야 사각뿔로 그린다.
  views 에는 그 소스 최신 영상 주소(frame_url, 생성 인자 frame_urls 에서)도 — 3D 창이 사각뿔 안에 영상을 띄운다.
물체 추적(vision_stream:<소스>:track)을 켰으면 추적 번호마다 지도 위치와 최근 TRACK_TRAIL_S 초 궤적을 tracks 로 싣는다.
"""
from __future__ import annotations

import json
import math
import time
from collections import deque

import numpy as np

MAX_AGE_S = 20.0         # 이보다 오래된 결과는 지도에 올리지 않는다. 3 초였는데 GPU 를 나눠 쓰면 탐지 결과가 10~20 초마다라 늘 비었다 (2026-12-02)
RAY_TOL_M = 0.08         # 광선에서 이만큼 안의 지도 점을 「닿음」으로
MAX_RANGE_M = 12.0
VLM_MAX_AGE_S = 180.0    # 상황 분석 글은 이보다 오래되면 내린다 (VLM 은 한 장에 수십 초가 걸릴 수 있다)
TRACK_TRAIL_S = 20.0     # 추적 궤적은 최근 이만큼만, 이만큼 안 보인 추적 번호는 지운다


def pano_ray(px, py, W, H):
    """등장방형 픽셀 → rig 방향 (x 오른쪽, y 아래, z 앞) — mono360_depth.rig_dir_to_pano_xy 의 역"""
    lon = math.radians((px / float(W) - 0.5) * 360.0)
    lat = math.radians((0.5 - py / float(H)) * 180.0)
    return np.array([math.cos(lat) * math.sin(lon), -math.sin(lat), math.cos(lat) * math.cos(lon)])


def pinhole_ray(px, py, K):
    d = np.linalg.solve(np.asarray(K, np.float64), np.array([px, py, 1.0]))
    return d / np.linalg.norm(d)


def hit(points, o, d, tol=RAY_TOL_M, max_range=MAX_RANGE_M):
    """광선(o, d) 에 가장 먼저 닿는 지도 점 → (3,) 또는 None"""
    if points is None or not len(points):
        return None
    v = points - o
    t = v @ d
    ok = (t > 0.3) & (t < max_range)
    if not ok.any():
        return None
    perp = np.linalg.norm(v[ok] - np.outer(t[ok], d), axis=1)
    near = perp < tol
    if not near.any():
        return None
    i = np.argmin(np.where(near, t[ok], np.inf))
    return points[ok][i]


def _dets(rec):
    for x in rec.get("detections") or []:
        b = x.get("bbox") or x.get("xyxy")
        if not b or len(b) != 4:
            continue
        name = x.get("label") or x.get("name")
        if not name or name == "unconfirmed":
            continue
        dist = x.get("dist")
        dist = dist.get("value") if isinstance(dist, dict) else dist
        yield str(name), [float(v) for v in b], (float(dist) if isinstance(dist, (int, float)) else None), \
            float(x.get("confidence") or x.get("conf") or 0.0)


class Labeler:
    """cams: {소스: {"kind": "pano"|"pinhole", "K": 3x3 | None, "hfov_deg": 시야각(K 가 없을 때)}}
    poses(): {소스: T_map_cam(4x4)} — 지금 알고 있는 카메라 자세 (부를 때마다 새로)"""

    def __init__(self, r, cams, poses, points, publish, log=print, max_age_s=MAX_AGE_S, frame_urls=None):
        self.r, self.cams, self.poses, self.points, self.publish, self.log = r, cams, poses, points, publish, log
        self.max_age_s = max_age_s
        self.frame_urls = dict(frame_urls or {})       # {소스: 최신 JPEG 주소}
        self.sent = 0
        self.last = None                               # 마지막으로 낸 labels 메시지 (구역 경보가 읽는다)
        self.trails = {}                               # (소스, track_id) → {"name", "pts": deque[(ts, xyz)], "seen"}

    def latest(self, src):
        """그 소스의 모델마다 최근 결과 → [(모델, 결과 dict)]"""
        out = []
        now = time.time() * 1000
        for k in self.r.scan_iter(match="vision_stream:%s:*" % src, count=200):
            key = k.decode() if isinstance(k, bytes) else k
            model = key.split(":")[-1]
            if model in ("track",):
                continue
            got = self.r.xrevrange(key, count=1)
            if not got:
                continue
            eid, f = got[0]
            eid = eid.decode() if isinstance(eid, bytes) else eid
            if now - int(eid.split("-")[0]) > self.max_age_s * 1000:
                continue
            raw = f.get(b"result") or f.get("result")
            try:
                out.append((model, json.loads(raw)))
            except (TypeError, ValueError):
                continue
        return out

    def K_for(self, src, W, H):
        """그 소스의 카메라 행렬 (W×H 영상 기준) — 360 은 None"""
        cam = self.cams.get(src) or {}
        if cam.get("kind") == "pano":
            return None
        K = cam.get("K")
        c = cam.get("intr")
        if K is None and c and c.get("width"):
            sx, sy = W / float(c["width"]), H / float(c.get("height") or c["width"])
            K = np.array([[c["fx"] * sx, 0, c["ppx"] * sx], [0, c["fy"] * sy, c["ppy"] * sy], [0, 0, 1.0]])
        if K is None:
            hf = math.radians(float(cam.get("hfov_deg") or 70.0))
            f = 0.5 * W / math.tan(hf / 2.0)
            K = np.array([[f, 0, W / 2.0], [0, f, H / 2.0], [0, 0, 1]])
        return np.asarray(K, np.float64)

    def view_of(self, src, T, size=None):
        """소스가 보는 시야 → {source, kind: pano|pinhole, T(4×4 카메라 → 지도), K, width, height}"""
        W, H = size or (1280, 720)
        K = self.K_for(src, W, H)
        out = {"source": src, "kind": "pano" if K is None else "pinhole",
               "T": np.round(np.asarray(T, np.float64), 5).tolist(),
               "K": None if K is None else np.round(K, 3).tolist(), "width": int(W), "height": int(H)}
        if self.frame_urls.get(src):
            out["frame_url"] = self.frame_urls[src]
        return out

    def locate(self, src, T, bbox, W, H, dist, pts, ground=False):
        """영상 상자(x1,y1,x2,y2) → 지도 좌표 (3,) 또는 None.
        ground=False (탐지 이름): 상자 중심 광선 — 거리(dist)가 있으면 그 거리, 없으면 광선에 닿는 지도 점.
        ground=True (움직이는 물체 · 궤적): 상자 아래쪽 가운데(발) 광선이 바닥면(z=0)과 만나는 점. 움직이는 물체는
        지도 점에 없어서 중심 광선이 그 뒤 벽에 닿기 때문이다. 바닥과 안 만나면(위를 봄 · 너무 멂) 예전 방식"""
        cam = self.cams.get(src) or {}
        x1, y1, x2, y2 = bbox
        u, v = (x1 + x2) / 2.0, ((y2 if ground else (y1 + y2) / 2.0))
        T = np.asarray(T, np.float64)
        d_cam = pano_ray(u, v, W, H) if cam.get("kind") == "pano" else pinhole_ray(u, v, self.K_for(src, W, H))
        d = T[:3, :3] @ d_cam
        o = T[:3, 3]
        if ground and d[2] < -1e-3 and o[2] > 0:
            t = -o[2] / d[2]
            if t < MAX_RANGE_M:
                return o + d * t
            u, v = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        if ground:                                     # 바닥과 안 만난다 — 중심 광선으로 되돌린다
            d_cam = pano_ray(u, (y1 + y2) / 2.0, W, H) if cam.get("kind") == "pano" else \
                pinhole_ray(u, (y1 + y2) / 2.0, self.K_for(src, W, H))
            d = T[:3, :3] @ d_cam
        return o + d * dist if dist else hit(pts, o, d)

    def labels_for(self, src, T, model, rec, pts):
        W, H = rec.get("width"), rec.get("height")
        if not W or not H:
            return []
        out = []
        for name, bbox, dist, conf in _dets(rec):
            p = self.locate(src, T, bbox, W, H, dist, pts)
            if p is None:
                continue
            out.append({"source": src, "model": model, "name": name, "conf": round(conf, 3),
                        "xyz": [round(float(c), 3) for c in p], "how": "dist" if dist else "ray"})
        return out

    def scene_text(self, src, T):
        """상황 분석(VLM, vision/vlm_describe.py)이 낸 그 소스의 최근 설명 글 → {source, text, xyz(카메라 위)} 또는 None.
        VLM 은 한 장에 수 초라 탐지보다 오래(VLM_MAX_AGE_S) 둔다"""
        got = self.r.xrevrange("vlm_stream:%s" % src, count=1)
        if not got:
            return None
        eid, f = got[0]
        eid = eid.decode() if isinstance(eid, bytes) else eid
        if time.time() * 1000 - int(eid.split("-")[0]) > VLM_MAX_AGE_S * 1000:
            return None
        text = f.get(b"text") or f.get("text") or b""
        text = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text)
        if not text.strip():
            return None
        o = np.asarray(T, np.float64)[:3, 3]
        pq = f.get(b"prompt") or f.get("prompt") or b""
        pq = pq.decode("utf-8", "replace") if isinstance(pq, bytes) else str(pq)
        return {"source": src, "text": text.strip(), "prompt": pq.strip(),
                "xyz": [round(float(o[0]), 3), round(float(o[1]), 3),
                                                              round(float(o[2]) + 0.4, 3)]}

    def latest_track(self, src, now=None):
        """물체 추적(vision/object_track.py)의 그 소스 최근 결과 → (ts 초, 결과 dict) 또는 None"""
        got = self.r.xrevrange("vision_stream:%s:track" % src, count=1)
        if not got:
            return None
        eid, f = got[0]
        eid = eid.decode() if isinstance(eid, bytes) else eid
        ts = int(eid.split("-")[0]) / 1000.0
        if (time.time() if now is None else now) - ts > self.max_age_s:
            return None
        raw = f.get(b"result") or f.get("result")
        try:
            return ts, json.loads(raw)
        except (TypeError, ValueError):
            return None

    def track_points(self, src, T, rec, pts):
        """추적 결과 한 장 → [(track_id, 이름, xyz)] — 위치는 탐지 이름과 같은 식(거리 → 없으면 광선)"""
        W, H = rec.get("width"), rec.get("height")
        if not W or not H:
            return []
        dist_of = {}                                   # 같은 장의 검출 사본에 거리(dist)가 있으면 그 거리
        for d in rec.get("detections") or []:
            v = d.get("dist")
            v = v.get("value") if isinstance(v, dict) else v
            if d.get("track_id") is not None and isinstance(v, (int, float)):
                dist_of[d["track_id"]] = float(v)
        out = []
        for t in rec.get("tracks") or []:
            b, tid = t.get("bbox"), t.get("track_id")
            if tid is None or not b or len(b) != 4:
                continue
            p = self.locate(src, T, [float(v) for v in b], W, H, dist_of.get(tid), pts, ground=True)
            if p is not None:
                out.append((tid, str(t.get("label") or t.get("name") or "?"), p))
        return out

    def update_tracks(self, poses, pts, now=None):
        """소스마다 최근 추적 결과를 궤적에 더하고, TRACK_TRAIL_S 보다 오래된 궤적 점과 안 보인 번호를 지운다 → tracks 목록"""
        now = time.time() if now is None else now
        for src, T in poses.items():
            got = self.latest_track(src, now) if self.r is not None else None
            if got is None:
                continue
            ts, rec = got
            for tid, name, p in self.track_points(src, T, rec, pts):
                t = self.trails.setdefault((src, tid), {"name": name, "pts": deque(), "seen": ts})
                xyz = [round(float(c), 3) for c in p]
                if not t["pts"] or t["pts"][-1][0] < ts:          # 같은 장을 두 번 더하지 않는다
                    t["pts"].append((ts, xyz))
                t["name"], t["seen"] = name, max(t["seen"], ts)
        out = []
        for k in list(self.trails):
            t = self.trails[k]
            while t["pts"] and now - t["pts"][0][0] > TRACK_TRAIL_S:
                t["pts"].popleft()
            if not t["pts"] or now - t["seen"] > TRACK_TRAIL_S:
                del self.trails[k]
                continue
            out.append({"source": k[0], "track_id": k[1], "name": t["name"], "xyz": t["pts"][-1][1],
                        "trail": [p for _, p in t["pts"]]})
        return out

    def step(self):
        poses = self.poses()
        if not poses:
            return 0
        pts = self.points()
        labels, texts, views = [], [], []
        tracks = self.update_tracks(poses, pts)
        for src, T in poses.items():
            size = None
            for model, rec in self.latest(src):
                labels += self.labels_for(src, T, model, rec, pts)
                if rec.get("width") and rec.get("height"):
                    size = (rec["width"], rec["height"])
            views.append(self.view_of(src, T, size))
            t = self.scene_text(src, T)
            if t:
                texts.append(t)
        self.last = {"kind": "labels", "schema": "twin/1", "ts_ms": int(time.time() * 1000), "labels": labels,
                     "texts": texts, "views": views, "tracks": tracks}
        self.publish(self.last)
        self.sent += 1
        return len(labels)
