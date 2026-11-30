"""고정 카메라 시간 융합 — 같은 장면의 깊이 장들을 화소별로 강건하게 모아 깨끗한 깊이 한 장을 만든다 (numpy 만).

왜: 고정 카메라는 모든 장이 같은 장면이다. 장마다 점을 복셀에 더하면 깊이 잡음(멀수록 거리² 로 큼)이
그대로 쌓여 바닥 · 벽이 두꺼워지고 가장자리에 튀는 점이 남는다. 화소마다 여러 장의 깊이를 모아 한 값으로
줄이면 잡음은 줄고, 자주 흔들리는 화소(가장자리 · 반사 · 지나가는 사람)는 아예 뺄 수 있다.

두 방식
- median (녹화본 기본): 지금까지 본 장에서 window 장을 고르게 표본으로 쥔다(저수지 표본 — 메모리 고정).
  화소별 유효 횟수 · 중앙값 → 중앙값에서 허용 폭 안의 표본(지지)의 평균이 그 화소의 깊이. 유효 비율이 min_valid
  미만이거나 지지 비율이 min_support 미만(흔들리는 화소)이면 버린다. 사분위 범위 대신 지지를 쓰는 까닭:
  녹화의 hole_filling 필터가 가끔 비는 화소를 옆(왼쪽) 값으로 채워 가로 줄무늬 이상값을 섞는다 — 소수 이상값에
  IQR 은 무너지지만 지지 비율은 버틴다.
- ema (실시간 기본): 화소별 지수 이동 평균 · 분산. 처음엔 누적 평균(1/n) 으로 빨리 자리 잡고 alpha 로 수렴한다.
  평균에서 gate 시그마 넘게 벗어난 값은 버리고(잠깐 가린 물체), reset_after 장 연속 벗어나면 장면이 바뀐 것으로 보고
  새 값으로 다시 시작한다. 장이 쌓일수록 점점 깨끗해진다.

허용 폭(깊이 흔들림): spread_abs_m + spread_quad * z²  (스테레오 오차가 거리² 로 는다).
"""
from __future__ import annotations

import numpy as np


def spread_limit(z, abs_m, quad):
    return abs_m + quad * np.square(z)


class DepthFuser:
    def __init__(self, mode="median", *, window=48, min_valid=0.6, min_support=0.6, spread_abs_m=0.008, spread_quad=0.005,
                 alpha=0.08, gate_sigma=3.0, min_count=5, reset_after=15, seed=0):
        if mode not in ("median", "ema"):
            raise ValueError("fusion mode: median | ema")
        self.mode = mode
        self.window = int(window)
        self.min_valid = float(min_valid)
        self.min_support = float(min_support)
        self.spread_abs_m = float(spread_abs_m)
        self.spread_quad = float(spread_quad)
        self.alpha = float(alpha)
        self.gate_sigma = float(gate_sigma)
        self.min_count = int(min_count)
        self.reset_after = int(reset_after)
        self.rng = np.random.default_rng(seed)
        self.n = 0                       # 받은 장 수
        self.shape = None
        self._last = {}

    # ---- 받기 -------------------------------------------------------------
    def add(self, depth_m):
        d = np.asarray(depth_m, dtype=np.float32)
        if self.shape is None:
            self.shape = d.shape
            self._init()
        elif d.shape != self.shape:
            raise ValueError("깊이 크기가 바뀌었다 %s → %s" % (self.shape, d.shape))
        d = np.where(np.isfinite(d) & (d > 0), d, 0.0).astype(np.float32)
        if self.mode == "median":
            self._add_median(d)
        else:
            self._add_ema(d)
        self.n += 1

    def _init(self):
        h, w = self.shape
        if self.mode == "median":
            self._buf = np.zeros((self.window, h, w), np.float32)
            self._k = 0                  # 버퍼에 찬 장 수
        else:
            self._mean = np.zeros((h, w), np.float32)
            self._var = np.zeros((h, w), np.float32)
            self._cnt = np.zeros((h, w), np.int32)
            self._miss = np.zeros((h, w), np.int16)
            self._valid = np.zeros((h, w), np.float32)    # 유효 비율의 EMA
            self._inl = np.ones((h, w), np.float32)       # 문 안(평균 둘레) 비율의 EMA

    def _add_median(self, d):
        if self._k < self.window:
            self._buf[self._k] = d
            self._k += 1
            return
        j = int(self.rng.integers(0, self.n + 1))         # 저수지 표본: 지금까지 본 장 전부에서 고르게
        if j < self.window:
            self._buf[j] = d

    def _add_ema(self, d):
        v = d > 0
        b = max(self.alpha, 1.0 / (self.n + 1))
        self._valid += b * (v.astype(np.float32) - self._valid)
        lim = spread_limit(self._mean, self.spread_abs_m, self.spread_quad)
        fresh = v & (self._cnt == 0)
        old = v & (self._cnt > 0)
        r = d - self._mean
        sig = np.sqrt(self._var + np.square(lim * 0.5))
        out = old & (self._cnt >= self.min_count) & (np.abs(r) > self.gate_sigma * sig)
        upd = old & ~out
        self._inl[old] += b * (upd[old].astype(np.float32) - self._inl[old])
        self._miss[out] += 1
        self._miss[upd] = 0
        reset = out & (self._miss >= self.reset_after)        # 장면이 바뀌었다 — 새 값으로
        fresh |= reset
        upd_idx = upd
        a = np.maximum(self.alpha, 1.0 / (self._cnt + 1).astype(np.float32))
        self._mean = np.where(upd_idx, self._mean + a * r, self._mean)
        self._var = np.where(upd_idx, (1 - a) * (self._var + a * np.square(r)), self._var)
        self._cnt[upd_idx] += 1
        self._mean[fresh] = d[fresh]
        self._var[fresh] = 0.0
        self._cnt[fresh] = 1
        self._miss[fresh] = 0
        self._inl[reset] = 1.0

    # ---- 내기 -------------------------------------------------------------
    def fused(self):
        """깨끗한 깊이 (m, 0 = 없음) float32. 아직 장이 없으면 None."""
        if self.shape is None:
            return None
        if self.mode == "median":
            return self._fused_median()
        return self._fused_ema()

    def _fused_median(self):
        k = self._k
        buf = self._buf[:k]
        valid = buf > 0
        cnt = valid.sum(axis=0)
        s = np.sort(np.where(valid, buf, np.inf), axis=0)        # 유효 값이 앞으로
        c1 = np.maximum(cnt - 1, 0)
        lo = np.take_along_axis(s, (c1 // 2)[None], 0)[0]
        hi = np.take_along_axis(s, (cnt // 2).clip(max=max(k - 1, 0))[None], 0)[0]
        has = cnt > 0
        med = np.where(has, 0.5 * (np.where(has, lo, 0) + np.where(has, hi, 0)), 0.0).astype(np.float32)
        # 중앙값 둘레(허용 폭 안) 표본 = 지지. 지지가 적으면 흔들리는 화소. 값은 지지 표본의 평균(중앙값보다 덜 거칠다).
        lim = spread_limit(med, self.spread_abs_m, self.spread_quad)
        inl = valid & (np.abs(buf - med) <= lim)
        n_in = inl.sum(axis=0)
        mean_in = np.where(inl, buf, 0.0).sum(axis=0) / np.maximum(n_in, 1)
        need = max(1, int(np.ceil(self.min_valid * k)))
        few = cnt < need
        shaky = has & ~few & (n_in < self.min_support * np.maximum(cnt, 1))
        out = np.where(few | shaky, 0.0, mean_in).astype(np.float32)
        self._last = {"frames_in": self.n, "frames_kept": int(k), "valid_ratio": round(float((out > 0).mean()), 4),
                      "dropped_few": round(float((few & (cnt > 0)).mean()), 4),
                      "dropped_shaky": round(float(shaky.mean()), 4)}
        return out

    def _fused_ema(self):
        lim = spread_limit(self._mean, self.spread_abs_m, self.spread_quad)
        ok = (self._cnt >= min(self.min_count, max(1, self.n))) & (self._valid >= self.min_valid)
        shaky = ok & ((self._inl < self.min_support) | (np.sqrt(self._var) > lim))
        out = np.where(ok & ~shaky, self._mean, 0.0).astype(np.float32)
        self._last = {"frames_in": self.n, "valid_ratio": round(float((out > 0).mean()), 4),
                      "dropped_shaky": round(float(shaky.mean()), 4)}
        return out

    def stats(self):
        return dict(self._last, mode=self.mode)
