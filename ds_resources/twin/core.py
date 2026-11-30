"""TwinMap — 복셀 지도를 쌓고 twin/1 delta · snapshot 을 낸다 (numpy 만).

- 복셀(voxel_m) 마다 점 합 · 색 합 · 본 장 수(hits) 를 둔다. 위치는 그 복셀에 들어온 점들의 평균.
- hits 가 min_hits 에 닿아야 '확정' 된다 — 깊이 잡음이 한 장에만 만든 복셀은 지도에 오르지 않는다.
- delta() 는 지난 delta 이후 새로 확정된 복셀만, 1 m 블록(floor(xyz)) 으로 묶어 낸다.
  같은 블록 키가 여러 delta 에 다시 나올 수 있다 — 받는 쪽은 그 블록에 점을 **더한다**.
- snapshot() 은 지금 확정된 전부. 늦게 붙은 받는 쪽은 가장 최근 snapshot 부터 delta 를 더한다.
"""
from __future__ import annotations

import base64
import time
import uuid

import numpy as np

from .geometry import pose_dict

SCHEMA = "twin/1"
BLOCK_M = 1.0
_OFF = 1 << 20          # 축마다 21 비트 — 2.5 cm 복셀로 ±26 km
_MASK = (1 << 21) - 1


def _pack(ijk):
    ijk = ijk.astype(np.int64) + _OFF
    return (ijk[:, 0] << 42) | (ijk[:, 1] << 21) | ijk[:, 2]


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")


def unb64(s, dtype, cols=3):
    return np.frombuffer(base64.b64decode(s), dtype=dtype).reshape(-1, cols)


class TwinMap:
    def __init__(self, voxel_m=0.025, zone="zoneA", map_id=None, *, min_hits=1, max_range_m=None):
        self.voxel_m = float(voxel_m)
        self.zone = zone
        self.map_id = map_id or "%s-%s" % (zone, uuid.uuid4().hex[:8])
        self.min_hits = int(min_hits)
        self.max_range_m = max_range_m
        self.seq = 0
        self._index: dict[int, int] = {}
        cap = 1 << 16
        self._sum = np.zeros((cap, 3), np.float64)
        self._rgb = np.zeros((cap, 3), np.float64)
        self._npts = np.zeros(cap, np.int64)
        self._hits = np.zeros(cap, np.int32)
        self._src = np.zeros(cap, np.int16)
        self._emitted = np.zeros(cap, bool)
        self._has_color = np.zeros(cap, bool)
        self._n = 0
        self._srcs: list[str] = []
        self._poses: dict[str, dict] = {}
        self._frames = 0
        self._points_in = 0

    # ---- 쌓기 -------------------------------------------------------------
    def clear(self):
        """복셀만 비운다 (map_id · seq · 소스 자세는 그대로). 시간 융합이 지도를 새 깊이로 다시 지을 때 —
        그 뒤 snapshot 을 내면 받는 쪽은 snapshot 에서 지도를 새로 시작한다."""
        self._index = {}
        for name in ("_sum", "_rgb", "_npts", "_hits", "_src", "_emitted", "_has_color"):
            getattr(self, name)[:self._n] = 0
        self._n = 0

    def _grow(self, need):
        cap = len(self._npts)
        if need <= cap:
            return
        new = max(need, cap * 2)
        for name in ("_sum", "_rgb", "_npts", "_hits", "_src", "_emitted", "_has_color"):
            a = getattr(self, name)
            b = np.zeros((new,) + a.shape[1:], a.dtype)
            b[:cap] = a
            setattr(self, name, b)

    def _src_id(self, source):
        if source not in self._srcs:
            self._srcs.append(source)
        return self._srcs.index(source)

    def set_source_pose(self, source, T_map_frame, *, frame=None, method="floor_plane", provider=None, ts_ms=None):
        """sources[] 에 실을 자세. 러너가 rig 기준 바닥 정합 결과를 여기에 적는다."""
        self._src_id(source)
        self._poses[source] = {"source": source, "frame": frame or "%s/rig" % source,
                               "T_map_frame": pose_dict(T_map_frame), "method": method,
                               "provider": provider, "ts_ms": int(ts_ms if ts_ms is not None else time.time() * 1000)}

    def integrate(self, source, points_cam, colors, T_map_cam, ts_ms):
        """카메라 좌표 점을 지도에 더한다 → 이번에 새로 확정된 복셀 수."""
        p = np.asarray(points_cam, dtype=np.float64).reshape(-1, 3)
        ok = np.isfinite(p).all(axis=1)
        if self.max_range_m:
            ok &= np.linalg.norm(p, axis=1) <= self.max_range_m
        p = p[ok]
        c = None if colors is None else np.asarray(colors, dtype=np.float64).reshape(-1, 3)[ok]
        sid = self._src_id(source)
        if source not in self._poses:
            self.set_source_pose(source, T_map_cam, frame="%s/cam" % source, ts_ms=ts_ms)
        self._frames += 1
        self._points_in += len(p)
        if not len(p):
            return 0
        T = np.asarray(T_map_cam, dtype=np.float64)
        q = p @ T[:3, :3].T + T[:3, 3]
        keys = _pack(np.floor(q / self.voxel_m))
        uk, inv = np.unique(keys, return_inverse=True)
        inv = inv.reshape(-1)
        m = len(uk)
        s = np.zeros((m, 3))
        np.add.at(s, inv, q)
        cnt = np.bincount(inv, minlength=m)
        rgb = None
        if c is not None:
            rgb = np.zeros((m, 3))
            np.add.at(rgb, inv, c)
        # 기존 · 새 복셀 나누기
        idx = np.fromiter((self._index.get(k, -1) for k in uk.tolist()), dtype=np.int64, count=m)
        new = idx < 0
        nn = int(new.sum())
        if nn:
            self._grow(self._n + nn)
            ids = np.arange(self._n, self._n + nn)
            self._index.update(zip(uk[new].tolist(), ids.tolist()))
            idx[new] = ids
            self._src[ids] = sid
            self._n += nn
        before = self._hits[idx] >= self.min_hits
        self._sum[idx] += s
        self._npts[idx] += cnt
        self._hits[idx] += 1
        if rgb is not None:
            self._rgb[idx] += rgb
            self._has_color[idx] = True
        return int(((self._hits[idx] >= self.min_hits) & ~before).sum())

    # ---- 내기 -------------------------------------------------------------
    def _confirmed(self):
        return np.flatnonzero(self._hits[:self._n] >= self.min_hits)

    def voxels(self, ids=None):
        """(xyz (N,3) float32 m, rgb (N,3) uint8, src_idx (N,)) — ids 없으면 확정된 전부."""
        ids = self._confirmed() if ids is None else ids
        n = np.maximum(self._npts[ids], 1)[:, None]
        xyz = (self._sum[ids] / n).astype(np.float32)
        rgb = np.where(self._has_color[ids, None], self._rgb[ids] / n, 160.0)
        return xyz, np.clip(rgb, 0, 255).astype(np.uint8), self._src[ids]

    def _blocks(self, ids):
        xyz, rgb, src = self.voxels(ids)
        if not len(ids):
            return []
        bk = np.floor(xyz / BLOCK_M).astype(np.int64)
        gk = _pack(bk) * 64 + src.astype(np.int64)          # 블록 × 소스
        order = np.argsort(gk, kind="stable")
        gk_s = gk[order]
        cuts = np.flatnonzero(np.diff(gk_s)) + 1
        out = []
        for grp in np.split(order, cuts):
            key = bk[grp[0]]
            rel = (xyz[grp] - key * BLOCK_M).astype(np.float16)
            out.append({"key": [int(v) for v in key], "n": int(len(grp)),
                        "points_b64": b64(rel), "colors_b64": b64(rgb[grp]),
                        "src": self._srcs[int(src[grp[0]])]})
        return out

    def _message(self, kind, ids, ts_ms=None):
        self.seq += 1
        return {"schema": SCHEMA, "zone_id": self.zone, "map_id": self.map_id, "seq": self.seq,
                "ts_ms": int(ts_ms if ts_ms is not None else time.time() * 1000),
                "map_frame": "map", "voxel_m": self.voxel_m, "kind": kind,
                "geometry": {"blocks_added": self._blocks(ids), "blocks_removed": []},
                "snapshot_url": None, "anchors": [], "sources": list(self._poses.values()),
                "objects": [], "trajectories": []}

    def delta(self, ts_ms=None):
        ids = np.flatnonzero((self._hits[:self._n] >= self.min_hits) & ~self._emitted[:self._n])
        msg = self._message("delta", ids, ts_ms)
        self._emitted[ids] = True
        return msg

    def snapshot(self, ts_ms=None):
        ids = self._confirmed()
        msg = self._message("snapshot", ids, ts_ms)
        self._emitted[ids] = True
        return msg

    def count(self):
        """확정 복셀 수 (가볍다)."""
        return int((self._hits[:self._n] >= self.min_hits).sum())

    def stats(self):
        conf = self._confirmed()
        blocks = len(np.unique(np.floor(self.voxels(conf)[0] / BLOCK_M), axis=0)) if len(conf) else 0
        return {"map_id": self.map_id, "zone": self.zone, "voxel_m": self.voxel_m, "min_hits": self.min_hits,
                "frames": self._frames, "points_in": self._points_in, "voxels_seen": self._n,
                "voxels": int(len(conf)), "blocks": int(blocks), "sources": list(self._srcs), "seq": self.seq}

    def to_ply(self, path):
        """확정 복셀을 바이너리 PLY(xyz float32 + rgb uchar) 로 쓴다 → 점 수."""
        xyz, rgb, _ = self.voxels()
        rec = np.zeros(len(xyz), dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                         ("red", "u1"), ("green", "u1"), ("blue", "u1")])
        rec["x"], rec["y"], rec["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
        rec["red"], rec["green"], rec["blue"] = rgb[:, 0], rgb[:, 1], rgb[:, 2]
        head = ("ply\nformat binary_little_endian 1.0\ncomment ds_twin map=%s frame=map z-up voxel_m=%g\n"
                "element vertex %d\nproperty float x\nproperty float y\nproperty float z\n"
                "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
                % (self.map_id, self.voxel_m, len(rec)))
        with open(path, "wb") as f:
            f.write(head.encode("ascii"))
            f.write(rec.tobytes())
        return len(rec)


def decode_blocks(msg):
    """twin/1 메시지 → [(src, xyz (N,3) float32 map 좌표, rgb (N,3) uint8, key)] (받는 쪽 도우미)."""
    out = []
    for b in msg.get("geometry", {}).get("blocks_added", []):
        rel = unb64(b["points_b64"], np.float16).astype(np.float32)
        rgb = unb64(b["colors_b64"], np.uint8)
        out.append((b.get("src"), rel + np.asarray(b["key"], np.float32) * BLOCK_M, rgb, tuple(b["key"])))
    return out


def read_ply(path):
    """to_ply 가 쓴 PLY → (xyz, rgb)."""
    with open(path, "rb") as f:
        data = f.read()
    end = data.index(b"end_header\n") + len(b"end_header\n")
    rec = np.frombuffer(data[end:], dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                           ("red", "u1"), ("green", "u1"), ("blue", "u1")])
    return (np.stack([rec["x"], rec["y"], rec["z"]], 1), np.stack([rec["red"], rec["green"], rec["blue"]], 1))
