"""배경 완성도 지표와 「확정 제안」 판정 — 자동 갱신된 맵(work/)을 사람이 확정해도 될 만한지 숫자로.

measure(...)  지금 맵의 완성도 요약 (JSON 으로 쓸 수 있는 작은 dict — 큰 배열은 넣지 않는다)
  occ_grid   occupancy.grid 결과 → known_m2 (빈곳+막힘), free_m2, occ_m2,
             unknown_in_hull_ratio (빈곳 ∪ 막힘 칸의 볼록 껍질 안에서 아직 모름인 몫 = 못 채운 사각지대),
             occ_sig (0.5 m 덩어리 상태 글자열 — 다음 measure 와 칸 변화 비교용)
  coverage   kind "coverage" 메시지 (coverage.compute) → seen_ratio (바닥 점이 있는 칸 중 소스가 본 칸 몫),
             blind_ratio (방 안에서 아무도 못 본 칸 몫). views(labels 의 views) · fixed(고정 카메라 이름) 를 주면
             viewer_coverage 의 예상 오차 등급 분포 grades {"good","fair","poor","blind"} 도 (rerun 없이)
  layers     [PixelLayers 또는 export_state dict {shape, B, C}] (또는 mapstore 꼴 {소스: {"views": [...]}}) → layer_known_ratio (배경 깊이 B 가 유한 · >0 인 화소 몫 평균)
  voxels     지금 복셀 수, prev 직전 measure 결과 → change_ratio (복셀 수 변화 몫), occ_change_ratio (덩어리 상태 변화 몫)
  score      0~1 가중합 (W_* 상수). 없는 항목은 빼고 남은 가중치로 다시 나눈다.
  missing    사람이 읽을 이유 목록 ["사각지대 32%", "배경 층 60%만", …]

Proposer   자동 갱신마다 measure 결과를 넣으면 제안을 낼지 정한다 (자동 확정은 하지 않는다 — 확정은 사람).
numpy 만 쓴다.
"""
from __future__ import annotations

import numpy as np

# 점수 가중치 (합 1). 항목이 없으면 남은 것끼리 비율대로.
W_HULL = 0.40        # 1 - unknown_in_hull_ratio  (바닥 지도의 사각지대가 적을수록)
W_SEEN = 0.25        # 소스가 본 칸 몫 (grades 가 있으면 good+fair 몫)
W_LAYER = 0.20       # 배경 층(화소 배경 깊이)을 아는 화소 몫
W_STABLE = 0.15      # 1 - min(1, 변화 / STABLE_SCALE)  (지도가 더 바뀌지 않을수록)
STABLE_SCALE = 0.10  # 변화 10% 이상이면 안정 점수 0

# missing 에 이유를 적는 문턱
WARN_HULL = 0.15     # 껍질 안 모름 몫이 이보다 크면 "사각지대 N%"
WARN_SEEN = 0.80
WARN_LAYER = 0.90
WARN_CHANGE = 0.02

SIG_BLOCK_M = 0.5    # occ_sig 덩어리 한 변 (m)
SIG_MAX_BLOCKS = 40000   # 덩어리가 이보다 많으면 덩어리를 키운다


def _hull_unknown(occ):
    """빈곳 ∪ 막힘 칸의 볼록 껍질 안 칸 중 모름 몫, 껍질 안 칸 수"""
    from ds_resources.twin.occupancy import UNKNOWN
    known = occ != UNKNOWN
    if not known.any():
        return None, 0
    ys, xs = np.nonzero(known)
    H, W = occ.shape
    rows = np.unique(ys)                                 # 행마다 가장 왼쪽 · 오른쪽 칸만 (껍질은 같다)
    lo = np.full(H, W, np.int64)
    hi = np.full(H, -1, np.int64)
    np.minimum.at(lo, ys, xs)
    np.maximum.at(hi, ys, xs)
    pts = np.concatenate([np.stack([lo[rows], rows], 1), np.stack([hi[rows], rows], 1)]).astype(np.float64)
    pts = np.unique(pts, axis=0)
    inside = _hull_fill(pts, H, W)
    if inside is None:                                   # 점이 한 줄 — 껍질 대신 상자
        inside = np.zeros((H, W), bool)
        inside[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
    inside |= known
    n = int(inside.sum())
    return float((inside & ~known).sum()) / max(n, 1), n


def _hull_fill(pts, H, W):
    """칸 번호 점 (x=열, y=행) 의 볼록 껍질 안 칸 (H,W) bool — 칸 가운데 기준, 껍질 꼭짓점 칸은 포함"""
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def half(ps):
        h = []
        for p in ps:
            while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                                   - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) <= 0:
                h.pop()
            h.append(p)
        return h
    hull = np.array(half(pts)[:-1] + half(pts[::-1])[:-1])
    if len(hull) < 3:
        return None
    ya, yb = int(hull[:, 1].min()), int(hull[:, 1].max()) + 1
    xa, xb = int(hull[:, 0].min()), int(hull[:, 0].max()) + 1
    cy, cx = np.mgrid[ya:yb, xa:xb].astype(np.float64)
    ok = np.ones(cy.shape, bool)
    for a, b in zip(hull, np.roll(hull, -1, axis=0)):
        ok &= ((b[0] - a[0]) * (cy - a[1]) - (b[1] - a[1]) * (cx - a[0])) >= -1e-9
    out = np.zeros((H, W), bool)
    out[ya:yb, xa:xb] = ok
    return out


def occ_signature(g, block_m=SIG_BLOCK_M):
    """격자 → 작은 요약 {"block_m", "bx0", "by0", "nbx", "nby", "s"} — s 는 덩어리마다 한 글자
    (o: 막힘 칸이 있음, f: 빈곳만, u: 모름만). 덩어리는 지도 좌표 block_m 배수에 맞춰 판끼리 겹쳐 비교할 수 있다."""
    from ds_resources.twin.occupancy import FREE, OCC
    occ = np.asarray(g["occ"])
    r = float(g["res"])
    x0, y0 = g["origin"]
    H, W = occ.shape
    while True:
        bx0 = int(np.floor(x0 / block_m + 1e-9))
        by0 = int(np.floor(y0 / block_m + 1e-9))
        nbx = int(np.floor((x0 + W * r) / block_m - 1e-9)) - bx0 + 1
        nby = int(np.floor((y0 + H * r) / block_m - 1e-9)) - by0 + 1
        if nbx * nby <= SIG_MAX_BLOCKS:
            break
        block_m *= 2.0
    ix = (np.floor((x0 + (np.arange(W) + 0.5) * r) / block_m).astype(np.int64) - bx0)
    iy = (np.floor((y0 + (np.arange(H) + 0.5) * r) / block_m).astype(np.int64) - by0)
    bi = (iy[:, None] * nbx + ix[None, :]).ravel()
    has_o = np.bincount(bi, (occ == OCC).ravel(), minlength=nbx * nby) > 0
    has_f = np.bincount(bi, (occ == FREE).ravel(), minlength=nbx * nby) > 0
    s = np.full(nbx * nby, ord("u"), np.uint8)
    s[has_f] = ord("f")
    s[has_o] = ord("o")
    return {"block_m": float(block_m), "bx0": bx0, "by0": by0, "nbx": nbx, "nby": nby, "s": s.tobytes().decode("ascii")}


def sig_change(a, b):
    """두 occ_signature 사이 바뀐 덩어리 몫 (어느 한쪽이라도 아는 덩어리 기준). 비교할 수 없으면 None."""
    if not a or not b or a.get("block_m") != b.get("block_m"):
        return None
    bx0, by0 = min(a["bx0"], b["bx0"]), min(a["by0"], b["by0"])
    bx1 = max(a["bx0"] + a["nbx"], b["bx0"] + b["nbx"])
    by1 = max(a["by0"] + a["nby"], b["by0"] + b["nby"])

    def place(sg):
        out = np.full((by1 - by0, bx1 - bx0), ord("u"), np.uint8)
        arr = np.frombuffer(sg["s"].encode("ascii"), np.uint8).reshape(sg["nby"], sg["nbx"])
        out[sg["by0"] - by0:sg["by0"] - by0 + sg["nby"], sg["bx0"] - bx0:sg["bx0"] - bx0 + sg["nbx"]] = arr
        return out
    A, B = place(a), place(b)
    any_known = (A != ord("u")) | (B != ord("u"))
    n = int(any_known.sum())
    return 0.0 if n == 0 else float(((A != B) & any_known).sum()) / n


def _coverage(msg, views=None, fixed=None):
    known = np.asarray(msg.get("known") or [], np.int64)
    if not len(known):
        return {}
    n = len(known)

    def arr(k):
        a = np.asarray(msg.get(k) or [], np.int64)
        return a if len(a) == n else np.zeros(n, np.int64)
    counts, room, occ = arr("counts"), arr("room"), arr("occupied")
    if not room.any():
        room = known.copy()
    k = known > 0
    out = {"seen_ratio": float((k & (counts > 0)).sum()) / max(int(k.sum()), 1)}
    cells = (room > 0) | k
    blind = (k & (counts == 0)) | (cells & ~k & (occ == 0))
    tot = int((cells & ~(~k & (occ > 0))).sum())         # 물체 밑 칸은 빼고
    out["blind_ratio"] = float(blind.sum()) / max(tot, 1)
    if views:
        from ds_resources.twin import viewer_coverage as vc    # rerun 을 들이지 않는다 (math · time 만)
        nx, cm = int(msg.get("nx") or 0), float(msg.get("cell_m") or 0.25)
        x0, y0 = float(msg.get("x0") or 0.0), float(msg.get("y0") or 0.0)
        fx = set(fixed or ())
        g = {"good": 0, "fair": 0, "poor": 0, "blind": 0}
        if nx:
            for i in np.nonzero(cells & ~(~k & (occ > 0)))[0]:
                if blind[i]:
                    g["blind"] += 1
                    continue
                e, _ = vc.cell_error([x0 + (i % nx + 0.5) * cm, y0 + (i // nx + 0.5) * cm, 0.0], views, fx)
                g[vc.grade(e)] += 1
        s = sum(g.values())
        out["grades"] = {kk: (v / s if s else 0.0) for kk, v in g.items()}
    return out


def _flat_layers(layers):
    """layers 를 낱장 목록으로 — [L, …] · {소스: [L, …]} · {소스: {"views": [L|None, …]}} (mapstore 꼴) 모두"""
    if isinstance(layers, dict):
        out = []
        for v in layers.values():
            out += _flat_layers(v.get("views") if isinstance(v, dict) and "views" in v else v)
        return out
    if layers is None:
        return []
    if isinstance(layers, (list, tuple)):
        return [L for L in layers if L is not None]
    return [layers]


def _layer_ratio(layers):
    rs = []
    for L in _flat_layers(layers):
        B = L.get("B") if isinstance(L, dict) else getattr(L, "B", None)
        if B is None:
            continue
        B = np.asarray(B, np.float64)
        if B.size:
            rs.append(float((np.isfinite(B) & (B > 0)).sum()) / B.size)
    return None if not rs else float(np.mean(rs))


def measure(*, occ_grid=None, coverage=None, layers=None, voxels=None, prev=None, views=None, fixed=None) -> dict:
    """지금 맵의 완성도 요약 dict (JSON 가능). 모듈 설명 참고."""
    m = {"schema": "twin_completeness/1"}
    reasons = []
    parts = {}
    if occ_grid is not None:
        from ds_resources.twin.occupancy import FREE, OCC
        occ = np.asarray(occ_grid["occ"])
        a = float(occ_grid["res"]) ** 2
        nf, no = int((occ == FREE).sum()), int((occ == OCC).sum())
        m.update(free_m2=round(nf * a, 3), occ_m2=round(no * a, 3), known_m2=round((nf + no) * a, 3))
        if occ_grid.get("free_ray") is not None:
            m["free_ray_m2"] = round(float(np.asarray(occ_grid["free_ray"]).sum()) * a, 3)
        r, n = _hull_unknown(occ)
        if r is None:
            reasons.append("바닥 지도 없음")
            parts["hull"] = 0.0
        else:
            m["unknown_in_hull_ratio"] = round(r, 4)
            m["hull_m2"] = round(n * a, 3)
            parts["hull"] = 1.0 - r
            if r > WARN_HULL:
                reasons.append(f"사각지대 {r * 100:.0f}%")
        m["occ_sig"] = occ_signature(occ_grid)
    if coverage:
        c = _coverage(coverage, views, fixed)
        m.update({k: (round(v, 4) if isinstance(v, float) else {kk: round(vv, 4) for kk, vv in v.items()})
                  for k, v in c.items()})
        if "grades" in c:
            parts["seen"] = c["grades"]["good"] + c["grades"]["fair"]
            if parts["seen"] < WARN_SEEN:
                reasons.append(f"믿을 만한 칸 {parts['seen'] * 100:.0f}%만")
        elif "seen_ratio" in c:
            parts["seen"] = c["seen_ratio"]
            if parts["seen"] < WARN_SEEN:
                reasons.append(f"소스가 본 칸 {parts['seen'] * 100:.0f}%만")
    lr = _layer_ratio(layers)
    if lr is not None:
        m["layer_known_ratio"] = round(lr, 4)
        parts["layer"] = lr
        if lr < WARN_LAYER:
            reasons.append(f"배경 층 {lr * 100:.0f}%만")
    if voxels is not None:
        m["voxels"] = int(voxels)
    if prev:
        ch = []
        if voxels is not None and prev.get("voxels") is not None:
            m["change_ratio"] = round(abs(int(voxels) - int(prev["voxels"])) / max(int(prev["voxels"]), 1), 5)
            ch.append(m["change_ratio"])
        oc = sig_change(m.get("occ_sig"), prev.get("occ_sig"))
        if oc is not None:
            m["occ_change_ratio"] = round(oc, 5)
            ch.append(oc)
        if ch:
            # 안정성은 배치(0.5 m 덩어리) 변화로 본다 — 깊이 추정 잡음으로 복셀 수는 장이 쌓일수록 계속 는다
            # (체육관 녹화: 60 장 뒤에도 저장마다 +7%). 덩어리 요약이 없을 때만 복셀 수 변화를 쓴다.
            m["change"] = round(oc if oc is not None else max(ch), 5)
            parts["stable"] = 1.0 - min(1.0, m["change"] / STABLE_SCALE)
            if m["change"] >= WARN_CHANGE:
                reasons.append(f"지도가 아직 바뀌는 중 ({m['change'] * 100:.1f}%)")
    w = {"hull": W_HULL, "seen": W_SEEN, "layer": W_LAYER, "stable": W_STABLE}
    tw = sum(w[k] for k in parts)
    m["score"] = round(sum(w[k] * parts[k] for k in parts) / tw, 4) if tw else 0.0
    m["parts"] = {k: round(v, 4) for k, v in parts.items()}
    m["missing"] = reasons
    return m


class Proposer:
    """자동 갱신마다 measure 결과를 넣으면 「확정 제안」을 낼지 정한다.

    연속 stable_n 번 변화(change: 덩어리 변화, 없으면 복셀 수 변화) < max_change 이고 score ≥ min_score 면 제안.
    제안 뒤 min_interval_s 안에는 다시 내지 않는다. confirmed(마지막 확정 판의 measure 결과)와 거의 같으면 내지 않는다.
    멈춤 제안: score 가 min_score 아래여도 연속 plateau_n 번 안정이고 그동안 점수가 plateau_gain 넘게 오르지 않으면
    「더 채워지지 않음」 경고와 함께 낸다 (고정 카메라 하나로는 사각지대를 다 못 채운다 — 판단은 사람이).
    plateau_n=0 이면 끈다."""

    def __init__(self, min_score=0.7, stable_n=3, max_change=0.02, min_interval_s=600, plateau_n=6,
                 plateau_gain=0.02):
        self.min_score, self.stable_n = float(min_score), int(stable_n)
        self.max_change, self.min_interval_s = float(max_change), float(min_interval_s)
        self.plateau_n, self.plateau_gain = int(plateau_n), float(plateau_gain)
        self.n_stable = 0
        self.scores = []
        self.last_t = None

    def reset(self):
        """확정 · 거절 뒤 처음부터 다시 센다 (간격은 그대로 지킨다)"""
        self.n_stable = 0
        self.scores = []

    def same_as(self, m, confirmed):
        """m 이 확정 판과 거의 같은가 (복셀 수 · 덩어리 변화가 max_change 아래)"""
        if not confirmed:
            return False
        v, cv = m.get("voxels"), confirmed.get("voxels")
        dv = None if v is None or cv is None else abs(int(v) - int(cv)) / max(int(cv), 1)
        do = sig_change(m.get("occ_sig"), confirmed.get("occ_sig"))
        if do is not None:                                   # 배치 요약이 있으면 그것으로 (복셀 수는 잡음으로 는다)
            return do < self.max_change
        return dv is not None and dv < self.max_change

    def feed(self, m: dict, now: float, confirmed: dict | None = None):
        """→ 제안이면 {"reason": [...], "metrics": m}, 아니면 None"""
        ch = m.get("change")
        self.n_stable = self.n_stable + 1 if (ch is not None and ch < self.max_change) else 0
        score = float(m.get("score") or 0.0)
        self.scores = (self.scores + [score])[-max(self.plateau_n, 1):]
        plateau = (score < self.min_score and self.plateau_n > 0 and self.n_stable >= self.plateau_n
                   and len(self.scores) >= self.plateau_n and max(self.scores) - min(self.scores) <= self.plateau_gain)
        if self.n_stable < self.stable_n or (score < self.min_score and not plateau):
            return None
        if self.last_t is not None and now - self.last_t < self.min_interval_s:
            return None
        if self.same_as(m, confirmed):
            return None
        self.last_t = now
        reason = [f"완성도 {float(m['score']) * 100:.0f}%",
                  f"연속 {self.n_stable}번 변화 {self.max_change * 100:g}% 미만 (마지막 {float(ch) * 100:.2f}%)"]
        if plateau:
            reason.insert(0, f"더 채워지지 않음 — 완성도 {score * 100:.0f}% 에서 {self.n_stable}번 그대로 (확정은 사람이 판단)")
        if m.get("missing"):
            reason.append("남은 것: " + ", ".join(m["missing"]))
        return {"reason": reason, "metrics": m, "plateau": bool(plateau)}
