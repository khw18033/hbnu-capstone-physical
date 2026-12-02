"""광선 비우기 복셀 지도 — 점이 맞으면 hits, 카메라에서 점까지 광선이 지나가면 free.
free 가 쌓이면(뒤가 보였다) 그 복셀은 치워진 것으로 지운다. 움직이는 소스 · 여러 소스로 쌓는 지도에서
지나간 사람 · 옮긴 물건의 자국을 지운다 (고정 카메라 한 대는 scene_layers 가 화소로 같은 일을 한다)."""
import numpy as np

VOXEL = 0.05
FREE_MIN = 3        # 광선이 이만큼 지나가야
FREE_RATIO = 0.5    # 그리고 free > hits × 이것 이어야 지운다
RAY_STRIDE = 3      # 광선은 점 몇 개에 하나
MARGIN_REL = 0.08   # 점 앞 이만큼(거리 비)은 비우지 않는다 (단안 깊이 흔들림)
FLOOR_KEEP_Z = 0.10 # 지도 좌표 바닥(z=0) 근처 복셀은 지우지 않는다 — 바닥은 치워지지 않고, 비스듬한 광선의 깊이 오차로 잘못 지워진다
OFF = 1 << 20


def _key(ix):
    ix = ix.astype(np.int64) + (OFF // 2)
    return (ix[:, 0] << 42) | (ix[:, 1] << 21) | ix[:, 2]


class VoxelCarver:
    def __init__(self, voxel=VOXEL, carve=True, free_min=FREE_MIN, free_ratio=FREE_RATIO, stride=RAY_STRIDE,
                 margin_rel=MARGIN_REL, floor_keep_z=FLOOR_KEEP_Z):
        self.v, self.carve, self.free_min, self.free_ratio = voxel, carve, free_min, free_ratio
        self.stride, self.margin_rel, self.floor_keep_z = stride, margin_rel, floor_keep_z
        self.keys = np.zeros(0, np.int64)
        self.hits = np.zeros(0, np.int32)
        self.free = np.zeros(0, np.int32)
        self.phits = np.zeros(0, np.int32)      # 표시(사람 등)가 붙은 점으로 맞은 수 — 시험 · 보기용
        self.removed = 0

    def add(self, P, origin, tag=None):
        P = np.asarray(P, np.float32)
        if not len(P):
            return
        k = _key(np.floor(P / self.v))
        uk, inv = np.unique(k, return_inverse=True)
        cnt = np.bincount(inv)
        tcnt = np.bincount(inv, weights=np.asarray(tag, np.float64)) if tag is not None else np.zeros(len(uk))
        new = ~np.isin(uk, self.keys)
        if new.any():
            allk = np.concatenate([self.keys, uk[new]])
            o = np.argsort(allk, kind="stable")
            self.keys = allk[o]
            z = np.zeros(new.sum(), np.int32)
            self.hits, self.free, self.phits = (np.concatenate([a, z])[o] for a in (self.hits, self.free, self.phits))
        idx = np.searchsorted(self.keys, uk)
        self.hits[idx] += cnt.astype(np.int32)
        self.phits[idx] += tcnt.astype(np.int32)
        self.free[idx] = 0                          # 지금 맞았다 — 앞서 쌓인 free 는 무효
        if not self.carve:
            return
        S = P[::self.stride]
        o = np.asarray(origin, np.float32)
        d = S - o
        r = np.linalg.norm(d, axis=1)
        u = d / np.maximum(r[:, None], 1e-6)
        end = r * (1 - self.margin_rel) - self.v
        steps = np.arange(0.3, float(end.max(initial=0.3)), self.v, dtype=np.float32)
        if not len(steps):
            return
        fk = []
        for a in range(0, len(steps), 64):        # 메모리 조금씩
            t = steps[a:a + 64]
            ok = t[None, :] < end[:, None]
            Q = o + u[:, None, :] * t[None, :, None]
            fk.append(_key(np.floor(Q[ok] / self.v)))
        fk = np.unique(np.concatenate(fk))
        idx = np.searchsorted(self.keys, fk)
        ok = idx < len(self.keys)
        ok[ok] = self.keys[idx[ok]] == fk[ok]
        self.free[idx[ok]] += 1
        gone = (self.free >= self.free_min) & (self.free > self.hits * self.free_ratio)
        if self.floor_keep_z is not None and gone.any():
            gi = np.flatnonzero(gone)
            gone[gi[self.centers(gi)[:, 2] < self.floor_keep_z]] = False
        if gone.any():
            keep = ~gone
            self.removed += int(gone.sum())
            self.keys, self.hits, self.free, self.phits = (a[keep] for a in (self.keys, self.hits, self.free, self.phits))

    def centers(self, mask=None):
        k = self.keys if mask is None else self.keys[mask]
        m = (1 << 21) - 1
        ix = np.stack([(k >> 42) & m, (k >> 21) & m, k & m], 1) - (OFF // 2)
        return ((ix + 0.5) * self.v).astype(np.float32)
