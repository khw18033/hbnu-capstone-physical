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
        self._base = None       # 고정 바탕 (불러온 배경) — clear() 뒤에도 다시 싣는다

    # ---- 쌓기 -------------------------------------------------------------
    def clear(self):
        """복셀만 비운다 (map_id · seq · 소스 자세는 그대로). 시간 융합이 지도를 새 깊이로 다시 지을 때 —
        그 뒤 snapshot 을 내면 받는 쪽은 snapshot 에서 지도를 새로 시작한다."""
        self._index = {}
        for name in ("_sum", "_rgb", "_npts", "_hits", "_src", "_emitted", "_has_color"):
            getattr(self, name)[:self._n] = 0
        self._n = 0
        if self._base is not None:              # 고정 바탕은 비우지 않는다 (불러온 배경 지도)
            self._insert(**self._base)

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

    # ---- 저장 · 불러오기 ------------------------------------------------------
    def _insert(self, xyz, rgb=None, hits=None, npts=None, src=None, srcs=None, has_color=None):
        """복셀 평균 위치 · 색 · 본 장 수를 그대로 싣는다 (이미 있는 복셀이면 더한다). → 실은 복셀 수"""
        xyz = np.asarray(xyz, np.float64).reshape(-1, 3)
        n = len(xyz)
        if not n:
            return 0
        npts = np.ones(n, np.int64) if npts is None else np.maximum(np.asarray(npts, np.int64).reshape(-1), 1)
        hits = np.full(n, self.min_hits, np.int32) if hits is None else np.asarray(hits, np.int32).reshape(-1)
        srcs = list(srcs) if srcs else ["base"]
        src = np.zeros(n, np.int64) if src is None else np.asarray(src, np.int64).reshape(-1)
        sid = np.array([self._src_id(str(srcs[i])) if 0 <= i < len(srcs) else self._src_id("base")
                        for i in range(max(len(srcs), int(src.max()) + 1 if n else 0))], np.int16)
        keys = _pack(np.floor(xyz / self.voxel_m))
        idx = np.fromiter((self._index.get(k, -1) for k in keys.tolist()), dtype=np.int64, count=n)
        new = idx < 0
        # 같은 칸이 두 번 나오면 (드묾) 앞의 것에 더한다
        uk, first = np.unique(keys[new], return_index=True)
        nn = len(uk)
        if nn:
            self._grow(self._n + nn)
            ids = np.arange(self._n, self._n + nn)
            self._index.update(zip(uk.tolist(), ids.tolist()))
            self._src[ids] = sid[src[np.flatnonzero(new)[first]]]
            self._n += nn
            idx[new] = np.fromiter((self._index[k] for k in keys[new].tolist()), dtype=np.int64, count=int(new.sum()))
        w = npts[:, None].astype(np.float64)
        np.add.at(self._sum, idx, xyz * w)
        np.add.at(self._npts, idx, npts)
        np.add.at(self._hits, idx, hits)
        if rgb is not None:
            col = np.ones(n, bool) if has_color is None else np.asarray(has_color, bool).reshape(-1)
            c = np.asarray(rgb, np.float64).reshape(-1, 3)
            np.add.at(self._rgb, idx[col], c[col] * w[col])
            self._has_color[idx[col]] = True
        return nn

    def export_state(self):
        """확정 복셀 상태 (평균 위치 · 색 · 본 장 수 · 점 수 · 소스) → dict (numpy 배열)."""
        ids = self._confirmed()
        xyz, rgb, src = self.voxels(ids)
        return {"voxel_m": self.voxel_m, "zone": self.zone, "map_id": self.map_id, "min_hits": self.min_hits,
                "seq": self.seq, "xyz": xyz, "rgb": rgb, "hits": self._hits[ids].astype(np.int32),
                "npts": self._npts[ids].astype(np.int64), "src": src.astype(np.int16),
                "has_color": self._has_color[ids].copy(), "srcs": list(self._srcs),
                "poses": {k: dict(v) for k, v in self._poses.items()}}

    def load_state(self, d, *, base=False):
        """export_state 결과를 싣는다 (지금 복셀은 비운다). base=True 면 고정 바탕으로 — clear() 뒤에도 남는다.
        본 장 수는 min_hits 이상으로 올려 실은 복셀이 모두 확정으로 센다. → 실은 복셀 수"""
        h = d.get("hits")
        hits = np.maximum(np.zeros(len(d["xyz"]), np.int32) if h is None else np.asarray(h, np.int32), self.min_hits)
        for k, v in (d.get("poses") or {}).items():
            self._src_id(k)
            self._poses[k] = dict(v)
        if base:
            return self.set_base(d["xyz"], d.get("rgb"), hits, d.get("srcs"), src=d.get("src"),
                                 npts=d.get("npts"), has_color=d.get("has_color"))
        self.clear()
        return self._insert(d["xyz"], d.get("rgb"), hits, d.get("npts"), d.get("src"), d.get("srcs"), d.get("has_color"))

    def set_base(self, xyz, rgb=None, hits=None, src_names=None, *, src=None, npts=None, has_color=None):
        """고정 바탕 층 (불러온 배경 지도). clear() 가 지우지 않고 다시 싣는다 — 바탕 복셀은 늘 확정.
        src_names: 소스 이름 목록 (src 가 그 번호), 또는 점마다 이름 (src 없을 때). xyz=None 이면 바탕을 뗀다."""
        if xyz is None:
            self._base = None
            self.clear()
            return 0
        xyz = np.asarray(xyz, np.float32).reshape(-1, 3)
        n = len(xyz)
        if src is None and src_names is not None and len(src_names) == n and n > 1:
            srcs, src = np.unique(np.asarray(src_names, str), return_inverse=True)
            srcs = srcs.tolist()
        else:
            srcs = list(src_names) if src_names is not None else ["base"]
        hits = np.full(n, self.min_hits, np.int32) if hits is None else \
            np.maximum(np.asarray(hits, np.int32).reshape(-1), self.min_hits)
        self._base = {"xyz": xyz, "rgb": None if rgb is None else np.asarray(rgb, np.uint8).reshape(-1, 3),
                      "hits": hits, "npts": None if npts is None else np.asarray(npts, np.int64).reshape(-1),
                      "src": None if src is None else np.asarray(src, np.int64).reshape(-1), "srcs": srcs,
                      "has_color": None if has_color is None else np.asarray(has_color, bool).reshape(-1)}
        self.clear()
        return self.count()

    def base_count(self):
        """고정 바탕 복셀 수 (없으면 0)."""
        return 0 if self._base is None else len(self._base["xyz"])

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
