"""고정 카메라 화소별 배경 · 움직임 층 — 사람처럼 움직이는 것을 지우지 않고 따로 보인다.

장마다 깊이 d 를 화소별 배경 깊이 B 와 견준다 (rel = (d - B) / B):
- |rel| < tau          : 배경과 같다 → B 를 천천히 따라간다 (잡음 평균)
- rel > tau (더 멀다)  : 앞을 가리던 것이 사라졌다 (뒤가 보인다) → far_n 장 이어지면 B = d (치워짐)
- rel < -tau (더 가깝다): 배경 앞에 무엇이 있다 → 움직임 층. 같은 깊이로 promote_s 초 넘게 머물면
                         배경으로 올린다 (옮겨 놓은 의자 같은 가끔 바뀌는 것) — 단 그동안 block(사람 등
                         클래스 탐지)에 한 번이라도 걸렸으면 올리지 않는다 (오래 앉아 있는 사람이 배경이 되지 않게)
"""
import numpy as np

TAU = 0.06          # 같은 깊이로 볼 상대 차 (단안 깊이 장마다 흔들림 ~3 %)
PROMOTE_S = 60.0    # 이만큼 같은 자리에 있으면 배경으로 (가끔 바뀌는 것)
FAR_N = 2           # 뒤가 이만큼 이어져 보이면 배경을 멀리로 (치워짐)
ALPHA = 0.2         # 배경 따라가기 비율
MIN_BLOB = 30       # 움직임 층 덩어리 최소 화소 (잡음 깜빡임 버림)
BLOCK_MEM_S = 20.0  # 사람이 한 번 걸린 화소는 이만큼 계속 막는다 (탐지가 몇 장 빠져도 배경이 되지 않게)
INIT_S = 5.0        # 처음 보는 화소가 배경이 되기까지 최소 시간
INIT_N = 3          # 처음 보는 화소는 이만큼 같은 깊이로 보여야 배경 (그동안 사람에 걸리면 배경 안 됨)


class PixelLayers:
    def __init__(self, shape, tau=TAU, promote_s=PROMOTE_S, far_n=FAR_N, alpha=ALPHA, min_blob=MIN_BLOB, init_n=INIT_N,
                 init_s=INIT_S, block_mem_s=BLOCK_MEM_S, scale_align=True):
        h, w = shape[:2]
        self.tau, self.promote_s, self.far_n, self.alpha, self.min_blob = tau, promote_s, far_n, alpha, min_blob
        self.init_n, self.init_s, self.block_mem_s = init_n, init_s, block_mem_s
        self.scale_align = scale_align
        self.last_d = None
        self.scale = 1.0
        self.blk_t = np.full((h, w), -1e18)             # 마지막으로 막힌 때
        self.cnt = np.zeros((h, w), np.int16)          # 후보를 본 장 수
        self.B = np.zeros((h, w), np.float32)          # 배경 깊이 (0 = 아직 모름)
        self.C = np.zeros((h, w, 3), np.uint8)         # 배경 색
        self.cand = np.zeros((h, w), np.float32)       # 앞에 머무는 것의 깊이 후보
        self.since = np.zeros((h, w), np.float64)      # 후보가 처음 보인 때
        self.cand_blk = np.zeros((h, w), bool)         # 후보 기간에 클래스 탐지(사람)에 걸린 적
        self.far = np.zeros((h, w), np.int16)
        self.far_d = np.zeros((h, w), np.float32)      # 치워짐 후보 깊이 (먼 쪽)
        self.changed = np.zeros((h, w), bool)          # 마지막 장에서 배경이 바뀐 화소 (가끔 바뀌는 것)
        self.cleared = np.zeros((h, w), bool)          # 마지막 장에서 치워진 화소
        self.removed_depth = np.zeros((h, w), np.float32)

    def update(self, d, rgb, now, block=None):
        """d: 깊이 (h,w) 0 = 없음, rgb: (h,w,3), block: 배경으로 올리면 안 되는 화소 (사람 등). → 움직임 마스크"""
        d = np.asarray(d, np.float32)
        valid = np.isfinite(d) & (d > 0)
        # 단안 깊이는 장마다 전체 축척이 몇 % 흔들린다 — 배경과 겹치는 화소로 장 축척을 배경에 맞춘다
        # (안 맞추면 화소마다 다른 때의 축척이 섞여 바닥이 울퉁불퉁해진다)
        kb = valid & (self.B > 0)
        self.scale = 1.0
        if self.scale_align and kb.sum() > 500:
            r = self.B[kb] / d[kb]
            r = r[np.abs(r - 1) < 0.15]
            if len(r) > 500:
                self.scale = float(np.median(r))
                d = d * np.float32(self.scale)
        if block is not None:
            self.blk_t[np.asarray(block, bool)] = now
        blk = (now - self.blk_t) < self.block_mem_s
        B = self.B
        known = B > 0
        # 처음 보는 화소: init_n 장 같은 깊이 + 그동안 사람에 안 걸림 → 배경 (첫 장에 앉아 있던 사람이 배경이 되지 않게)
        unk = valid & ~known
        cand = self.cand
        su = unk & (cand > 0) & (np.abs(d - cand) < self.tau * np.maximum(cand, 1e-3))
        nu = unk & ~su
        cand[nu] = d[nu]
        self.since[nu] = now
        self.cnt[nu] = 1
        self.cand_blk[nu] = blk[nu]
        cand[su] += 0.2 * (d[su] - cand[su])
        self.cnt[su] += 1
        self.cand_blk[su] |= blk[su]
        init = su & (self.cnt >= self.init_n) & ((now - self.since) >= self.init_s) & ~self.cand_blk
        B[init] = cand[init]
        self.C[init] = rgb[init]
        cand[init] = 0
        dyn_unk = unk & ~init & (blk | self.cand_blk)
        rel = np.zeros_like(d)
        kv = valid & known & ~init
        rel[kv] = (d[kv] - B[kv]) / B[kv]
        match = kv & (np.abs(rel) < self.tau)
        B[match] += self.alpha * (d[match] - B[match])
        self.C[match] = (0.7 * self.C[match] + 0.3 * rgb[match]).astype(np.uint8)
        self.cand[match] = 0
        self.far[match] = 0
        # 더 멀다 → 치워짐 후보. 먼 깊이끼리 서로 맞아야(같은 뒤 벽이 보임) 센다 — 비스듬한 바닥처럼 깊이가
        # 이리저리 튀는 화소가 '가장 먼 값'으로 끌려가 바닥이 내려앉던 것을 막는다
        farther = kv & (rel >= self.tau) & ~blk
        fd = self.far_d
        agree = farther & (fd > 0) & (np.abs(d - fd) < self.tau * np.maximum(fd, 1e-3))
        start = farther & ~agree
        self.far[agree] += 1
        fd[agree] += 0.5 * (d[agree] - fd[agree])
        self.far[start] = 1
        fd[start] = d[start]
        self.far[~farther] = 0
        fd[~farther] = 0
        clr = farther & (self.far >= self.far_n)
        self.removed_depth = np.where(clr, B, 0).astype(np.float32)   # 치워진 것이 있던 깊이 (사라짐 사건용)
        B[clr] = fd[clr]
        fd[clr] = 0
        self.C[clr] = rgb[clr]
        self.far[clr] = 0
        self.cand[clr] = 0
        closer = kv & (rel <= -self.tau)
        same = closer & (cand > 0) & (np.abs(d - cand) < self.tau * np.maximum(cand, 1e-3))
        new = closer & ~same
        cand[new] = d[new]
        self.since[new] = now
        self.cand_blk[new] = blk[new]
        cand[same] += 0.2 * (d[same] - cand[same])
        self.cand_blk[same] |= blk[same]
        prom = same & ((now - self.since) >= self.promote_s) & ~self.cand_blk
        B[prom] = cand[prom]
        self.C[prom] = rgb[prom]
        cand[prom] = 0
        self.changed, self.cleared = prom, clr
        dyn = (closer & ~prom) | dyn_unk
        self.last_d = d                                # 축척 맞춘 이번 장 깊이 (움직임 층 점에 쓴다)
        return self._clean(dyn)

    def _clean(self, m):
        if not m.any() or self.min_blob <= 1:
            return m
        import cv2
        m8 = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, lab, st, _ = cv2.connectedComponentsWithStats(m8, connectivity=8)
        keep = np.zeros(n, bool)
        keep[1:] = st[1:, cv2.CC_STAT_AREA] >= self.min_blob
        return keep[lab]

    # ---- 저장 · 불러오기 ------------------------------------------------------
    def export_state(self):
        """배경 깊이 B · 배경 색 C 만 (후보 · 막기 같은 잠깐 상태는 저장하지 않는다)."""
        return {"shape": tuple(int(v) for v in self.B.shape), "B": self.B.copy(), "C": self.C.copy()}

    def load_state(self, d):
        """export_state 결과로 B · C 를 되살리고 잠깐 상태는 처음으로. 크기가 다르면 싣지 않는다 → 실었나"""
        B = np.asarray(d.get("B"), np.float32) if d.get("B") is not None else None
        C = np.asarray(d.get("C"), np.uint8) if d.get("C") is not None else None
        if B is None or B.shape != self.B.shape or (C is not None and C.shape != self.C.shape):
            return False
        h, w = self.B.shape
        self.B = B.copy()
        self.C = C.copy() if C is not None else np.zeros((h, w, 3), np.uint8)
        self.last_d, self.scale = None, 1.0
        self.blk_t = np.full((h, w), -1e18)
        for name, dt in (("cnt", np.int16), ("cand", np.float32), ("since", np.float64), ("cand_blk", bool),
                         ("far", np.int16), ("far_d", np.float32), ("changed", bool), ("cleared", bool),
                         ("removed_depth", np.float32)):
            setattr(self, name, np.zeros((h, w), dt))
        return True
