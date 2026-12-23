"""같은 zone 의 저장된 맵 여러 개를 한 좌표로 맞춰 한 맵으로 합친다 (오프라인 — 카메라 · Redis 없이).

맵마다 원점은 그 실행 첫 고정 카메라 발밑, x 는 카메라 정면, 축척은 깊이 모델 따라 조금씩 다르다. 그래서
  1) 짝 맞추기   맵마다 저장된 키프레임(색 · 깊이 · 자세)에서 특징점을 뽑아 3D 로 올리고(그 맵 좌표), 맵 둘씩
                 짝지어 매칭 → 3D-3D 짝 → 바닥은 둘 다 z=0 이라 4 자유도(축척 · 방향 · 수평 위치,
                 register.ransac_4dof)만 푼다. 거꾸로도 풀어 서로 맞는지(왕복) 본다.
  2) 잇기        받아들인 짝으로 기준 맵까지 가장 굵은 길(최대 신장 나무)을 잇고, 남는 짝으로 고리 오차를 잰다.
  3) 확인 자료   맞춘 맵을 기준과 같은 시점으로 나란히 그리고(render.render_compare), 이동 지도 막힘 칸이
                 기준과 얼마나 겹치는지(맞추기 전 · 후) 숫자로.
  4) 합치기      배경 점: 15 cm 칸으로 몇 개 맵이 봤는지 세어 2개 이상 맵이 본 칸 + 가장 최근 맵의 칸만 남긴다.
                 이동 지도: 합친 점과 모든 카메라 자리(광선 빈곳)로 다시. 키프레임: 모두 기준 좌표로(깊이에 축척).
                 배경 층 · 장면 물체 상태: 카메라 자리에 묶여 있어 기준 맵 것만. 다른 맵 물체 · 사건 · 로봇 궤적은
                 좌표만 바꿔 어느 맵에서 왔는지 붙여 둔다.
  5) 저장        새 맵 폴더(twin_map/1) — 원래 맵은 건드리지 않는다. 확정 제안(proposal.json)까지만, 확정은 사람이
                 (python -m ds_resources.twin.mapconfirm confirm --zone <zone> --map <새 id> --by <이름>).

  python -m ds_resources.twin.merge --zone twin --maps A B C D [--base A] [--report <폴더>] [--dry-run]

특징점 매칭(lightglue)은 선택 의존 — 없으면 MatchUnavailable. 계산(축척 · 합치기 · 좌표 바꾸기)은 numpy 만.
한계: 축척은 기준 맵의 것(360 단안 깊이)이다. 바닥 맞춤이 약한 맵은 기울기 오차가 그대로 남는다.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import time
import uuid

import numpy as np

from ds_resources.twin import mapstore
from ds_resources.twin import persist
from ds_resources.twin import register as rg

SUPPORT_CELL_M = 0.15      # 몇 개 맵이 봤나 세는 칸 (맞춤 오차 ~10 cm 보다 크게)
MIN_SUPPORT = 2            # 이만큼의 맵이 본 칸은 남긴다 (가장 최근 맵의 칸은 늘 남긴다)
MIN_INLIERS = 25           # reloc.py 와 같은 문턱
MIN_FRAC = 0.05
MAX_RESID_M = 0.12
MAX_AMBIG = 0.7            # 둘째 가설 인라이어가 첫째의 이만큼 넘으면 헷갈림 — 받지 않는다
ROUND_TRIP_M, ROUND_TRIP_DEG, ROUND_TRIP_S = 0.25, 3.0, 0.05
S_RANGE = (0.5, 2.0)


# ---------------------------------------------------------------- 4 자유도 변환 (4x4: [s·Rz | t])
def sim_matrix(s, theta, t):
    c, n = math.cos(theta), math.sin(theta)
    M = np.eye(4)
    M[:3, :3] = float(s) * np.array([[c, -n, 0], [n, c, 0], [0, 0, 1]])
    M[:3, 3] = np.asarray(t, np.float64)[:3]
    return M


def sim_parts(M):
    """4x4 → (s, theta 라디안, t(3))"""
    M = np.asarray(M, np.float64)
    s = float(np.cbrt(np.linalg.det(M[:3, :3])))
    return s, math.atan2(M[1, 0], M[0, 0]), M[:3, 3].copy()


def sim_apply(M, P):
    P = np.asarray(P, np.float64).reshape(-1, 3)
    return P @ np.asarray(M)[:3, :3].T + np.asarray(M)[:3, 3]


def sim_brief(M):
    s, th, t = sim_parts(M)
    return {"s": round(s, 4), "yaw_deg": round(math.degrees(th), 2), "t": [round(float(v), 3) for v in t[:2]]}


def move_pose(M, T, T_rig_cam=None):
    """맵 좌표 자세 T(강체) 를 M(축척 s) 뒤 좌표로 → (T_new 강체, T_rig_cam_new, s).
    점 p = T·T_rc·(d·광선) 이 s·R·p + t 가 되려면 깊이 d 와 T_rc 이동을 s 배, T 이동을 s·R·t_o + t 로"""
    s, th, t = sim_parts(M)
    R = np.asarray(M)[:3, :3] / s
    T = np.asarray(T, np.float64)
    Tn = np.eye(4)
    Tn[:3, :3] = R @ T[:3, :3]
    Tn[:3, 3] = s * (R @ T[:3, 3]) + t
    Trc = None
    if T_rig_cam is not None:
        Trc = np.asarray(T_rig_cam, np.float64).reshape(4, 4).copy()
        Trc[:3, 3] *= s
    return Tn, Trc, s


def xy_apply(M, xy):
    p = sim_apply(M, [[float(xy[0]), float(xy[1]), 0.0]])[0]
    return [round(float(p[0]), 3), round(float(p[1]), 3)]


# ---------------------------------------------------------------- 1) 짝 맞추기
def map_features(M, pkg, dmax=8.0):
    """맵 키프레임 → [{source, f, P (맵 좌표), ok}] (깊이 있는 장만)"""
    out = []
    for kf in pkg.keyframes:
        if kf.get("bgr") is None or kf.get("depth") is None or kf.get("K") is None or kf.get("T_map_rig") is None:
            continue
        f = M.extract(kf["bgr"])
        P, ok = rg.lift(M.keypoints(f), kf["depth"], kf["K"], None, max_rel_spread=0.05, dmin=0.3, dmax=dmax)
        T = np.asarray(kf["T_map_rig"]) @ (np.eye(4) if kf.get("T_rig_cam") is None else np.asarray(kf["T_rig_cam"]))
        out.append({"source": kf["source"], "f": f, "P": P @ T[:3, :3].T + T[:3, 3], "ok": ok})
    return out


def pair_points(M, fa, fb):
    """두 맵의 특징 → (A 점, B 점, 짝 종류 목록 'cam360~realsense' …)"""
    A, B, kinds = [], [], []
    for a in fa:
        for b in fb:
            m, _sc = M.match_idx(a["f"], b["f"])
            if len(m) == 0:
                continue
            good = a["ok"][m[:, 0]] & b["ok"][m[:, 1]]
            if not good.any():
                continue
            A.append(a["P"][m[good, 0]])
            B.append(b["P"][m[good, 1]])
            kinds += ["%s~%s" % (a["source"], b["source"])] * int(good.sum())
    if not A:
        return np.zeros((0, 3)), np.zeros((0, 3)), []
    return np.concatenate(A), np.concatenate(B), kinds


def solve(A, B, kinds=None, seed=0):
    """3D 짝 → 결과 dict (ok, M (A→B), 인라이어 …, 안 받는 까닭 why)"""
    n = len(A)
    res = {"ok": False, "pairs": int(n), "why": ""}
    if n < MIN_INLIERS:
        res["why"] = "짝 %d 개 — 너무 적다" % n
        return res
    best, hyps = rg.ransac_4dof(A, B, thresh_m=0.15, rel_thresh=0.04, iters=3000, min_inliers=8, seed=seed,
                                s_range=S_RANGE)
    if not best.get("ok"):
        res["why"] = "맞는 가설 없음"
        return res
    inl = best["inliers"]
    res.update({"M": sim_matrix(best["s"], best["theta"], best["t"]), "inliers": int(best["n_inliers"]),
                "ratio": float(best["inlier_ratio"]), "resid_m": float(best["residual_median_m"]),
                "second": int(hyps[1]["n_inliers"]) if len(hyps) > 1 else 0})
    if kinds:
        k = np.asarray(kinds)[inl]
        res["inlier_kinds"] = {str(u): int((k == u).sum()) for u in np.unique(k)}
    why = []
    if res["inliers"] < MIN_INLIERS:
        why.append("인라이어 %d < %d" % (res["inliers"], MIN_INLIERS))
    if res["ratio"] < MIN_FRAC:
        why.append("인라이어 비율 %.1f%% < %.0f%%" % (100 * res["ratio"], 100 * MIN_FRAC))
    if res["resid_m"] > MAX_RESID_M:
        why.append("오차 %.2f m > %.2f m" % (res["resid_m"], MAX_RESID_M))
    if res["second"] > MAX_AMBIG * res["inliers"]:
        why.append("헷갈림 — 둘째 가설 %d / 첫째 %d" % (res["second"], res["inliers"]))
    res["ok"], res["why"] = not why, ", ".join(why)
    return res


def round_trip(M_ab, M_ba):
    """A→B 와 B→A 를 이은 것이 제자리인가 → (ok, {dpos_m, dyaw_deg, ds})"""
    s, th, t = sim_parts(np.asarray(M_ba) @ np.asarray(M_ab))
    d = {"dpos_m": round(float(np.linalg.norm(t[:2])), 3), "dyaw_deg": round(math.degrees(th), 2),
         "ds": round(s - 1.0, 4)}
    return (d["dpos_m"] < ROUND_TRIP_M and abs(d["dyaw_deg"]) < ROUND_TRIP_DEG and abs(d["ds"]) < ROUND_TRIP_S), d


def match_all(pkgs, matcher=None, log=print, feats=None):
    """{id: MapPackage} → 짝 결과 목록 [{a, b, ok, M (a→b), …, back, round_trip}]. feats(dict)를 주면 맵별 특징을 담아 준다"""
    M = matcher or rg.Matcher("aliked", max_keypoints=1024)
    feats = {} if feats is None else feats
    for mid, pkg in pkgs.items():
        feats[mid] = map_features(M, pkg)
        log("특징: %s 키프레임 %d" % (mid, len(feats[mid])))
    ids = list(pkgs)
    edges = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            A, B, kinds = pair_points(M, feats[a], feats[b])
            fw = solve(A, B, kinds)
            bw = solve(B, A, [k.split("~")[1] + "~" + k.split("~")[0] for k in kinds], seed=1)
            e = {"a": a, "b": b, **fw, "back": {k: v for k, v in bw.items() if k != "M"}}
            if fw.get("M") is not None and bw.get("M") is not None:
                rt_ok, rt = round_trip(fw["M"], bw["M"])
                e["round_trip"] = rt
                if fw["ok"] and not rt_ok:
                    e["ok"], e["why"] = False, "왕복이 안 맞음 (%.2f m · %.1f° · 축척 %+.3f)" % (
                        rt["dpos_m"], rt["dyaw_deg"], rt["ds"])
            log("짝 %s ↔ %s: %s 인라이어 %s · 비율 %s · 오차 %s m%s" % (
                a, b, "받음" if e["ok"] else "안 받음", e.get("inliers"), _pct(e.get("ratio")), e.get("resid_m"),
                "" if e["ok"] else " — " + e["why"]))
            edges.append(e)
    return edges


def _pct(v):
    return None if v is None else "%.1f%%" % (100 * v)


# ---------------------------------------------------------------- 2) 잇기
def chain(ids, edges, base):
    """받은 짝으로 기준까지 잇는다 (인라이어가 굵은 길 먼저) → ({id: M (id→base)}, {id: 길}, 고리 오차 목록)"""
    ok = [e for e in edges if e.get("ok")]
    to_base = {base: np.eye(4)}
    path = {base: [base]}
    used = set()
    while True:
        cand = []
        for k, e in enumerate(ok):
            if (e["a"] in to_base) != (e["b"] in to_base):
                cand.append((e["inliers"], k, e))
        if not cand:
            break
        _, k, e = max(cand, key=lambda c: (c[0], -c[1]))
        used.add(k)
        if e["b"] in to_base:                            # a → b → base
            to_base[e["a"]] = to_base[e["b"]] @ e["M"]
            path[e["a"]] = [e["a"]] + path[e["b"]]
        else:                                            # b → a → base  (a→b 를 뒤집는다)
            to_base[e["b"]] = to_base[e["a"]] @ np.linalg.inv(e["M"])
            path[e["b"]] = [e["b"]] + path[e["a"]]
    loops = []
    for k, e in enumerate(ok):
        if k in used or e["a"] not in to_base or e["b"] not in to_base:
            continue
        direct = to_base[e["b"]] @ e["M"]                # a 를 b 로 거쳐서
        ok_, d = round_trip(direct, np.linalg.inv(to_base[e["a"]]))
        loops.append({"a": e["a"], "b": e["b"], "ok": ok_, **d})
    return to_base, path, loops


# ---------------------------------------------------------------- 3) 확인 자료
WALL_BAND = (0.3, 1.5)     # 바닥 · 천장을 뺀 높이 (벽 · 가구)


def _walls(P, band=WALL_BAND, max_n=None, seed=0):
    P = np.asarray(P, np.float64)
    P = P[(P[:, 2] > band[0]) & (P[:, 2] < band[1])]
    if max_n and len(P) > max_n:
        P = P[np.random.default_rng(seed).choice(len(P), max_n, replace=False)]
    return P


def wall_fit(xyz_ref, xyz, tol_m=0.10):
    """벽 높이 점 가운데 기준 맵 벽 높이 점에서 tol_m 안인 비율 (scipy 가 있으면 최근접, 없으면 칸 셈)"""
    try:
        from scipy.spatial import cKDTree
    except ImportError:
        return near_fraction(xyz_ref, xyz, tol_m=tol_m / 2)
    R, A = _walls(xyz_ref), _walls(xyz, max_n=40000)
    if not len(R) or not len(A):
        return None
    d, _ = cKDTree(R).query(A, distance_upper_bound=tol_m)
    return round(float(np.isfinite(d).mean()), 4)


REFINE_MAX_MOVE_M, REFINE_MAX_YAW_DEG, REFINE_MAX_DS = 1.0, 10.0, 0.25   # 단안 깊이: 가까운 특징점과 먼 벽의 축척이 10~16 % 다르다 (2026-12-11)


def refine(xyz_ref, xyz, M0, radii=(0.5, 0.3, 0.2, 0.12), iters=12):
    """특징점으로 찾은 M0 (xyz → 기준) 를 벽 높이 점끼리 4 자유도 ICP 로 다듬는다 → (M, 결과 dict).
    scipy 가 없거나, 나아지지 않거나, M0 에서 너무 멀어지면 M0 그대로"""
    try:
        from scipy.spatial import cKDTree
    except ImportError:
        return M0, {"used": False, "why": "scipy 없음"}
    B = _walls(xyz_ref)
    A = _walls(xyz, max_n=30000)
    if len(A) < 500 or len(B) < 500:
        return M0, {"used": False, "why": "벽 점이 모자람"}
    tree = cKDTree(B)
    M = np.asarray(M0, np.float64)
    for r in radii:
        for _ in range(iters):
            d, i = tree.query(sim_apply(M, A), distance_upper_bound=r)
            ok = np.isfinite(d)
            if ok.sum() < 300:
                break
            s, th, t = rg.similarity_4dof(A[ok], B[i[ok]])
            Mn = sim_matrix(s, th, t)
            step = np.linalg.norm(Mn[:3, 3] - M[:3, 3])
            M = Mn
            if step < 0.002:
                break
    before, after = wall_fit(xyz_ref, sim_apply(M0, xyz)), wall_fit(xyz_ref, sim_apply(M, xyz))
    s0, th0, t0 = sim_parts(M0)
    s1, th1, t1 = sim_parts(M)
    d = {"used": False, "fit_before": before, "fit_after": after, "move_m": round(float(np.linalg.norm(t1[:2] - t0[:2])), 3),
         "dyaw_deg": round(math.degrees((th1 - th0 + math.pi) % (2 * math.pi) - math.pi), 2), "ds": round(s1 / s0 - 1, 4)}
    if after is None or before is None or after <= before:
        d["why"] = "나아지지 않음"
        return M0, d
    if d["move_m"] > REFINE_MAX_MOVE_M or abs(d["dyaw_deg"]) > REFINE_MAX_YAW_DEG or abs(d["ds"]) > REFINE_MAX_DS:
        d["why"] = "너무 많이 움직임"
        return M0, d
    d["used"] = True
    return M, d


def near_fraction(xyz_ref, xyz, tol_m=0.15, band=WALL_BAND):
    """벽 높이 점 가운데 기준 맵 벽 높이 점과 tol_m 칸(이웃 포함) 안에 있는 비율 — 높을수록 잘 겹침"""
    def sel(P):
        P = np.asarray(P, np.float64)
        return P[(P[:, 2] > band[0]) & (P[:, 2] < band[1])]
    R, A = sel(xyz_ref), sel(xyz)
    if not len(R) or not len(A):
        return None
    ref = _pack(_neighbor_keys(np.unique(np.floor(R / tol_m).astype(np.int64), axis=0)))
    return round(float(np.isin(_pack(np.floor(A / tol_m).astype(np.int64)), ref).mean()), 4)


def occ_agreement(xyz_ref, xyz, cell=0.1):
    """막힘 칸 겹침: xyz 의 막힘 칸 가운데 기준 막힘 칸(한 칸 여유) 근처인 비율"""
    from ds_resources.twin import occupancy as oc
    both = np.concatenate([xyz_ref, xyz])
    z = both[:, 2]
    use = (z > -0.1) & (z < 1.8)
    lo, hi = both[use, :2].min(0) - cell, both[use, :2].max(0) + cell
    b = (float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1]))
    try:
        g0 = oc.grid(xyz_ref, cell=cell, bounds=b, fill_holes=False)
        g1 = oc.grid(xyz, cell=cell, bounds=b, fill_holes=False)
    except ValueError:
        return None
    o0, o1 = g0["occ"] == oc.OCC, g1["occ"] == oc.OCC
    if not o1.any():
        return None
    near = o0.copy()
    near[1:, :] |= o0[:-1, :]
    near[:-1, :] |= o0[1:, :]
    near[:, 1:] |= o0[:, :-1]
    near[:, :-1] |= o0[:, 1:]
    return round(float((o1 & near).sum() / o1.sum()), 4)


# ---------------------------------------------------------------- 4) 합치기
def _neighbor_keys(keys):
    off = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)], np.int64)
    return np.unique((keys[:, None, :] + off[None]).reshape(-1, 3), axis=0)


def _pack(ijk):
    ijk = np.asarray(ijk, np.int64) + (1 << 20)
    return (ijk[:, 0] << 42) | (ijk[:, 1] << 21) | ijk[:, 2]


def merge_background(parts, newest, voxel_m=persist.STORE_VOXEL_M, support_m=SUPPORT_CELL_M,
                     min_support=MIN_SUPPORT):
    """parts: {id: background state (기준 좌표로 옮긴 xyz)} → (합친 state, 통계).
    칸 support_m 으로 몇 개 맵이 봤는지(이웃 칸까지) 세어 min_support 이상이거나 newest 맵의 점이면 남긴다"""
    ids = list(parts)
    srcs = []
    for mid in ids:
        for s in parts[mid].get("srcs") or ["base"]:
            if s not in srcs:
                srcs.append(s)
    seen = {}
    for mid in ids:
        k = np.unique(np.floor(np.asarray(parts[mid]["xyz"], np.float64) / support_m).astype(np.int64), axis=0)
        seen[mid] = _pack(_neighbor_keys(k))
    X, C, H, N, S, HC, F = [], [], [], [], [], [], []
    for mid in ids:
        st = parts[mid]
        xyz = np.asarray(st["xyz"], np.float64)
        n = len(xyz)
        X.append(xyz)
        C.append(np.asarray(st["rgb"] if st.get("rgb") is not None else np.full((n, 3), 128), np.float64))
        H.append(np.asarray(st["hits"] if st.get("hits") is not None else np.ones(n), np.int64))
        N.append(np.asarray(st["npts"] if st.get("npts") is not None else np.ones(n), np.int64))
        names = st.get("srcs") or ["base"]
        sid = np.asarray(st["src"] if st.get("src") is not None else np.zeros(n), np.int64)
        S.append(np.asarray([srcs.index(names[i]) if 0 <= i < len(names) else 0 for i in sid], np.int16))
        HC.append(np.asarray(st["has_color"] if st.get("has_color") is not None else np.ones(n), bool))
        F.append(np.full(n, mid == newest))
    X, C, H, N, S, HC, F = (np.concatenate(v) for v in (X, C, H, N, S, HC, F))
    key = _pack(np.floor(X / support_m).astype(np.int64))
    support = np.zeros(len(X), np.int16)
    for mid in ids:
        support += np.isin(key, seen[mid]).astype(np.int16)
    keep = (support >= min_support) | F
    X, C, H, N, S, HC, support = X[keep], C[keep], H[keep], N[keep], S[keep], HC[keep], support[keep]
    _, inv = np.unique(np.floor(X / voxel_m).astype(np.int64), axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    m = int(inv.max()) + 1 if len(inv) else 0
    w = np.maximum(N, 1).astype(np.float64)
    ws = np.bincount(inv, w, m)
    xyz = np.stack([np.bincount(inv, w * X[:, k], m) for k in range(3)], 1) / ws[:, None]
    rgb = np.clip(np.stack([np.bincount(inv, w * C[:, k], m) for k in range(3)], 1) / ws[:, None], 0, 255)
    order = np.argsort(-w)                               # 점이 가장 많은 쪽의 소스
    src = np.zeros(m, np.int16)
    src[inv[order[::-1]]] = S[order[::-1]]
    sup = np.zeros(m, np.int16)
    np.maximum.at(sup, inv, support)
    hc = np.zeros(m, bool)
    np.logical_or.at(hc, inv, HC)
    st = {"voxel_m": voxel_m, "xyz": xyz.astype(np.float32), "rgb": rgb.astype(np.uint8),
          "hits": np.bincount(inv, H, m).astype(np.int32), "npts": np.bincount(inv, N, m).astype(np.int64),
          "src": src, "has_color": hc, "srcs": srcs, "poses": {}}
    stats = {"voxels_in": int(len(keep)), "dropped_single": int((~keep).sum()), "voxels_out": int(m),
             "support_hist": {str(int(k)): int((sup == k).sum()) for k in np.unique(sup)}}
    return st, sup, stats


# ---------------------------------------------------------------- 벽 기준 맞추기 (방이 직사각형일 때)
RECT_CELL_M = 0.05
RECT_NEAR_CAM_M = 2.0      # 카메라 둘레 잡동사니는 벽 찾기에서 뺀다
RECT_MIN_LEN_M = 2.0       # 벽으로 칠 선의 최소 덮은 길이
RECT_DIM_TOL = 0.12        # 방 크기가 맵들 가운데 값과 이만큼 넘게 다르면 벽 사각형을 믿지 않는다
WALL_NEAR_M = 0.25         # 사각형 선에서 이 안의 점을 그 맵의 벽 점으로


def _rot(P, deg):
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    return P[:, 0] * c + P[:, 1] * s, -P[:, 0] * s + P[:, 1] * c


def _line_lengths(a, b, cell=RECT_CELL_M):
    """a 축 칸마다 그 선을 따라 덮은 길이 (b 축 칸 수 × cell, 이웃 3칸 합) → (첫 칸 번호, 길이 배열)"""
    ia, ib = np.floor(a / cell).astype(np.int64), np.floor(b / cell).astype(np.int64)
    u = np.unique(np.c_[ia, ib], axis=0)
    o = int(u[:, 0].min())
    cnt = np.bincount(u[:, 0] - o).astype(np.float64) * cell
    return o, np.convolve(cnt, [1, 1, 1], "same")


def room_rect(xyz, origin=(0.0, 0.0), band=WALL_BAND):
    """벽 높이 점 → 방 사각형 {axis_deg, x: (lo, hi), y: (lo, hi), len: [4], span: (x, y)} 또는 None.
    방향: 0~90° 를 0.5° 씩 돌려 긴 선(덮은 길이 위 6개 합)이 가장 길게 나오는 각. 벽: 각 방향 가장 바깥의 긴 선"""
    P = np.asarray(xyz, np.float64)
    P = P[(P[:, 2] > band[0]) & (P[:, 2] < band[1])][:, :2]
    P = P[np.linalg.norm(P - np.asarray(origin)[:2], axis=1) > RECT_NEAR_CAM_M]
    if len(P) < 2000:
        return None
    best = None
    for d in np.arange(0.0, 90.0, 0.5):
        x, y = _rot(P, d)
        sc = sum(np.sort(_line_lengths(a, b)[1])[-6:].sum() for a, b in ((x, y), (y, x)))
        if best is None or sc > best[1]:
            best = (float(d), sc)
    d = best[0]
    x, y = _rot(P, d)
    out = {"axis_deg": d, "len": []}
    for name, (a, b) in (("x", (x, y)), ("y", (y, x))):
        o, sm = _line_lengths(a, b)
        idx = np.where(sm >= RECT_MIN_LEN_M)[0]
        if len(idx) < 2:
            return None
        ends = []
        for k in (idx.min(), idx.max()):
            g = np.arange(max(k - 2, 0), min(k + 3, len(sm)))
            ends.append(float((o + np.average(g, weights=sm[g] + 1e-9) + 0.5) * RECT_CELL_M))
            out["len"].append(round(float(sm[k]), 2))
        out[name] = (round(ends[0], 3), round(ends[1], 3))
    out["span"] = (round(out["x"][1] - out["x"][0], 3), round(out["y"][1] - out["y"][0], 3))
    return out


def rect_center(r):
    cx, cy = (r["x"][0] + r["x"][1]) / 2, (r["y"][0] + r["y"][1]) / 2
    t = math.radians(r["axis_deg"])
    return np.array([cx * math.cos(t) - cy * math.sin(t), cx * math.sin(t) + cy * math.cos(t), 0.0])


def rect_transform(ra, rb, yaw_hint_deg):
    """사각형 a → b 의 4 자유도 변환. 방이 거의 정사각형이면 90° 넷 가운데 무엇인지 벽만으로 모른다 — yaw_hint(특징점)에
    가장 가까운 것 → (M, k)"""
    best = None
    for k in range(4):
        phi = rb["axis_deg"] - ra["axis_deg"] + 90.0 * k
        diff = abs((phi - yaw_hint_deg + 180.0) % 360.0 - 180.0)
        if best is None or diff < best[0]:
            best = (diff, k, phi)
    _, k, phi = best
    sa = ra["span"] if k % 2 == 0 else ra["span"][::-1]
    s = float(np.mean([rb["span"][0] / sa[0], rb["span"][1] / sa[1]]))
    Rm = sim_matrix(s, math.radians(phi), [0, 0, 0])
    t = rect_center(rb) - sim_apply(Rm, [rect_center(ra)])[0]
    t[2] = 0.0
    return sim_matrix(s, math.radians(phi), t), k


def wall_points(xyz, r, near=WALL_NEAR_M, band=WALL_BAND):
    """사각형 선 근처의 벽 높이 점 (잡동사니를 뺀 벽만)"""
    P = np.asarray(xyz, np.float64)
    P = P[(P[:, 2] > band[0]) & (P[:, 2] < band[1])]
    x, y = _rot(P, r["axis_deg"])
    inx = (x > r["x"][0] - near) & (x < r["x"][1] + near) & (y > r["y"][0] - near) & (y < r["y"][1] + near)
    on = (np.minimum(abs(x - r["x"][0]), abs(x - r["x"][1])) < near) | \
         (np.minimum(abs(y - r["y"][0]), abs(y - r["y"][1])) < near)
    return P[inx & on]


def yaw_deg(M):
    return math.degrees(sim_parts(M)[1])


def align_walls(pkgs, to_base, base, log=print):
    """특징점으로 이은 to_base(id → 기준) 를 벽으로 다시 정한다 → (새 to_base, 보고 dict).
    1) 맵마다 방 사각형. 크기가 가운데 값에 맞는 맵 = 벽 기준 맵(anchor)
    2) anchor 끼리 사각형으로 (방향 · 축척 · 중심), 90° 는 특징점이 고른다
    3) 사각형이 없거나 크기가 안 맞는 맵은 anchor 들의 벽 점에 ICP (특징점 결과에서 시작)
    4) 기준 맵 좌표로 되돌린다"""
    rep = {"rects": {}, "anchors": [], "method": {}}
    rects = {}
    for m in to_base:
        o = ((pkgs[m].manifest or {}).get("sources") or {})
        org = (0.0, 0.0)
        for src in o.values():
            if src.get("method") == "floor_plane" and src.get("T_map_rig") is not None:
                org = tuple(np.asarray(src["T_map_rig"])[:2, 3])
        rects[m] = room_rect(pkgs[m].background["xyz"], origin=org)
        rep["rects"][m] = rects[m]
    spans = {m: sorted(r["span"]) for m, r in rects.items() if r}
    if len(spans) < 2:
        rep["why"] = "방 사각형이 둘 이상 맵에서 안 잡힘 — 특징점 결과 그대로"
        return to_base, rep
    med = np.median(np.asarray(list(spans.values())), axis=0)
    anchors = [m for m, sp in spans.items()
               if all(abs(a / b - 1) <= RECT_DIM_TOL for a, b in zip(sp, med))]
    rep["median_span"] = [round(float(v), 3) for v in med]
    if len(anchors) < 2:
        rep["why"] = "크기가 맞는 방 사각형이 둘 미만 — 특징점 결과 그대로"
        return to_base, rep
    ref = max(anchors, key=lambda m: int((pkgs[m].manifest.get("stats") or {}).get("frames") or 0))
    rep["anchors"], rep["room_ref"] = anchors, ref
    to_ref = {ref: np.eye(4)}
    for m in anchors:
        if m == ref:
            continue
        feat = np.linalg.inv(to_base[ref]) @ to_base[m]          # 특징점으로 본 m → ref
        M, k = rect_transform(rects[m], rects[ref], yaw_deg(feat))
        to_ref[m] = M
        rep["method"][m] = {"how": "벽 사각형", "k90": k, "feature_vs_wall": {
            "dyaw_deg": round((yaw_deg(M) - yaw_deg(feat) + 180) % 360 - 180, 2),
            "ds": round(sim_parts(M)[0] / sim_parts(feat)[0] - 1, 4),
            "dpos_m": round(float(np.linalg.norm(M[:2, 3] - feat[:2, 3])), 3)}}
        log("벽 사각형 %s → %s: %s (특징점과 방향 차 %s°)" % (m, ref, sim_brief(M), rep["method"][m]["feature_vs_wall"]["dyaw_deg"]))
    W = np.concatenate([sim_apply(to_ref[m], wall_points(pkgs[m].background["xyz"], rects[m])) for m in anchors])
    for m in to_base:
        if m in to_ref:
            continue
        raw = np.asarray(pkgs[m].background["xyz"], np.float64)
        init = np.linalg.inv(to_base[ref]) @ to_base[m]
        M, d = refine(W, raw, init)
        d["fit_walls_before"] = wall_fit(W, sim_apply(init, raw))
        d["fit_walls_after"] = wall_fit(W, sim_apply(M, raw))
        to_ref[m] = M
        rep["method"][m] = {"how": "벽 점 ICP", **d}
        log("벽 점 ICP %s → %s: %s · 벽 10 cm 안 %s → %s%s" % (m, ref, sim_brief(M), d["fit_walls_before"],
                                                         d["fit_walls_after"], "" if d.get("used") else " (안 씀: %s)" % d.get("why")))
    back = np.linalg.inv(to_ref[base])                           # ref 좌표 → 기준 맵 좌표
    out = {m: back @ to_ref[m] for m in to_ref}
    rep["wall_fit"] = {m: wall_fit(sim_apply(back, W), sim_apply(out[m], pkgs[m].background["xyz"])) for m in out}
    return out, rep


# ---------------------------------------------------------------- 방 밖에 놓인 소스 다시 놓기
SRC_OUT_M = 0.5            # 카메라 자리가 방 사각형 밖으로 이만큼 넘으면 잘못 놓인 소스로 본다
REPLACE_MIN_INLIERS = 15
REPLACE_MIN_IN_ROOM = 0.85  # 다시 놓은 소스 점 가운데 방 안 비율


def rect_outside(r, P, margin=0.0):
    """방 사각형 밖으로 나간 거리 (안이면 음수) — P (N,3)"""
    x, y = _rot(np.asarray(P, np.float64).reshape(-1, 3), r["axis_deg"])
    return np.maximum.reduce([r["x"][0] - x, x - r["x"][1], r["y"][0] - y, y - r["y"][1]]) - margin


def base_rect(pkgs, to_base, wrep):
    """기준 좌표의 방 사각형 (벽 기준 맵 room_ref 의 점으로) 또는 None"""
    ref = (wrep or {}).get("room_ref")
    if not ref or ref not in to_base:
        return None
    org = [0.0, 0.0, 0.0]
    for src in ((pkgs[ref].manifest or {}).get("sources") or {}).values():
        if src.get("method") == "floor_plane" and src.get("T_map_rig") is not None:
            org = np.asarray(src["T_map_rig"])[:3, 3]
    o = sim_apply(to_base[ref], [org])[0]
    return room_rect(sim_apply(to_base[ref], pkgs[ref].background["xyz"]), origin=tuple(o[:2]))


def misplaced_sources(pkgs, to_base, rect):
    """카메라 자리가 방 밖인 (맵, 소스) 목록 — 첫 고정 카메라(floor_plane)는 맵 원점이라 빼고 본다"""
    out = []
    for m, M in to_base.items():
        for name, src in ((pkgs[m].manifest or {}).get("sources") or {}).items():
            if src.get("method") == "floor_plane" or src.get("T_map_rig") is None:
                continue
            p = sim_apply(M, [np.asarray(src["T_map_rig"])[:3, 3]])
            d = float(rect_outside(rect, p)[0])
            if d > SRC_OUT_M:
                out.append({"map": m, "source": name, "outside_m": round(d, 2)})
    return out


def _src_points(pkg, name):
    st = pkg.background
    names = st.get("srcs") or []
    if name not in names or st.get("src") is None:
        return np.zeros((0, 3))
    return np.asarray(st["xyz"], np.float64)[np.asarray(st["src"]) == names.index(name)]


def replace_source(M, feats, pkgs, to_base, m, name, ref_xyz, rect, log=print):
    """잘못 놓인 소스 하나를 기준 좌표에서 다시 놓는다 → 결과 dict {ok, C (지금 기준 좌표 → 바른 자리), …}.
    바닥(기울기 · 높이)은 그 맵에서 맞춘 것을 믿고, 수평 위치 · 방향 · 축척만 다시 찾는다:
      1) 그 소스 키프레임 ↔ 모든 맵의 첫 고정 카메라(360) 키프레임 특징점 짝 (둘 다 기준 좌표) → 4 자유도 가설 여럿
      2) 가설마다 카메라가 방 안인지, 소스 점이 방 안에 드는 비율, 다른 맵 점과의 일치(벽 10 cm)로 고른다
      3) 벽 높이 점 ICP 로 다듬는다"""
    res = {"map": m, "source": name, "ok": False}
    fa = [f for f in feats[m] if f["source"] == name]
    fb = []
    for mm, fs in feats.items():
        if mm not in to_base:
            continue
        prim = [k for k, v in ((pkgs[mm].manifest or {}).get("sources") or {}).items() if v.get("method") == "floor_plane"]
        for f in fs:
            if f["source"] in prim:
                fb.append((f, sim_apply(to_base[mm], f["P"])))
    if not fa or not fb:
        res["why"] = "키프레임 없음"
        return res
    A, B = [], []
    for a in fa:
        Pa = sim_apply(to_base[m], a["P"])
        for b, Pb in fb:
            mi, _ = M.match_idx(a["f"], b["f"])
            if len(mi) == 0:
                continue
            good = a["ok"][mi[:, 0]] & b["ok"][mi[:, 1]]
            A.append(Pa[mi[good, 0]])
            B.append(Pb[mi[good, 1]])
    A = np.concatenate(A) if A else np.zeros((0, 3))
    B = np.concatenate(B) if B else np.zeros((0, 3))
    res["pairs"] = int(len(A))
    hyps = []
    if len(A) >= REPLACE_MIN_INLIERS:
        _, hyps = rg.ransac_4dof(A, B, thresh_m=0.2, rel_thresh=0.05, iters=5000, min_inliers=REPLACE_MIN_INLIERS,
                                 s_range=(0.6, 1.6), top_k=10)
    pts = sim_apply(to_base[m], _src_points(pkgs[m], name))
    cam0 = sim_apply(to_base[m], [np.asarray(pkgs[m].manifest["sources"][name]["T_map_rig"])[:3, 3]])

    def score(C):
        Q = sim_apply(C, pts)
        return {"cam_outside_m": round(float(rect_outside(rect, sim_apply(C, cam0))[0]), 2),
                "in_room": round(float((rect_outside(rect, Q) < 0.3).mean()), 4) if len(Q) else 0.0,
                "fit": wall_fit(ref_xyz, Q, tol_m=0.10) or 0.0}
    res["before"] = score(np.eye(4))
    cands = []
    for h in hyps:
        C = sim_matrix(h["s"], h["theta"], h["t"])
        sc = score(C)
        cands.append({"C": C, "how": "특징점", "inliers": h["n_inliers"], **sc, **sim_brief(C)})
    # 특징점은 카메라 종류 · 시점이 크게 다르면 우연 수준이다 (2026-12-12: RealSense ↔ 360 짝 1,200 개 가운데 2 %) —
    # 소스의 실측 깊이 모양(벽 · 책상)을 위에서 본 그림으로 맞춘 후보를 함께 본다
    for c2 in search_2d(ref_xyz, pts, cam0[0], rect):
        sc = score(c2["C"])
        cands.append({"C": c2["C"], "how": "벽 그림", "inliers": 0, "map_score": c2["score"], **sc, **sim_brief(c2["C"])})
    res["hypotheses"] = [{k: v for k, v in c.items() if k != "C"} for c in cands]
    good = [c for c in cands if c["cam_outside_m"] < 0 and c["in_room"] >= REPLACE_MIN_IN_ROOM]
    if not good:
        res["why"] = "방 안에 놓이는 가설 없음 (가설 %d)" % len(cands)
        return res
    best = max(good, key=lambda c: (c["fit"], c["inliers"]))
    C1, rd = refine(ref_xyz, pts, best["C"])
    res.update({"ok": True, "C": C1, "chosen": {k: v for k, v in best.items() if k != "C"}, "refine": rd,
                "after": score(C1), "M_src": C1 @ to_base[m]})
    log("다시 놓음 %s/%s: %s 후보 (가설 %d 가운데) · 방 안 %.0f%% → %.0f%% · 벽 10 cm %.3f → %.3f" % (
        m, name, best["how"], len(cands), 100 * res["before"]["in_room"], 100 * res["after"]["in_room"],
        res["before"]["fit"], res["after"]["fit"]))
    return res


def search_2d(ref_xyz, pts, cam, rect, cell=0.1, yaw_step=1.0, s=1.0, top=3):
    """벽 높이 점을 위에서 본 그림끼리 맞춘다 — 방향을 yaw_step 씩 돌리며 평행 이동은 템플릿 매칭(cv2)으로,
    카메라가 방 안인 자리만. 축척은 s 로 고정 (소스 점은 이미 그 맵 축척 — 점수가 작은 축척 쪽으로 기운다).
    → 방향이 60° 넘게 다른 후보 top 개 [{C, score, yaw_deg, cam_xy}] (점수 순)"""
    import cv2
    W = _walls(ref_xyz)
    P = _walls(pts, max_n=8000) - np.asarray(cam, np.float64)
    if len(W) < 500 or len(P) < 200:
        return []
    lo = W[:, :2].min(0) - 1.0
    hi = W[:, :2].max(0) + 1.0
    H, Wd = int((hi[1] - lo[1]) / cell) + 1, int((hi[0] - lo[0]) / cell) + 1
    G = np.zeros((H, Wd), np.float32)
    ix = ((W[:, :2] - lo) / cell).astype(int)
    np.add.at(G, (ix[:, 1], ix[:, 0]), 1)
    G = cv2.GaussianBlur(np.minimum(G, 3), (0, 0), 1.0)
    yy, xx = np.mgrid[0:H, 0:Wd]
    ctr = np.c_[lo[0] + (xx.ravel() + .5) * cell, lo[1] + (yy.ravel() + .5) * cell, np.zeros(H * Wd)]
    inside = (rect_outside(rect, ctr) < -0.2).reshape(H, Wd)
    res = []
    for yaw in np.arange(0.0, 360.0, yaw_step):
        Q = sim_apply(sim_matrix(s, math.radians(yaw), [0, 0, 0]), P)[:, :2]
        qlo = Q.min(0)
        qi = ((Q - qlo) / cell).astype(int)
        h, w = qi[:, 1].max() + 1, qi[:, 0].max() + 1
        if h >= H or w >= Wd:
            continue
        T = np.zeros((h, w), np.float32)
        np.add.at(T, (qi[:, 1], qi[:, 0]), 1)
        T = np.minimum(T, 3)
        R = cv2.matchTemplate(G, T, cv2.TM_CCORR) / T.sum()
        off = (-qlo / cell).astype(int)
        ok = inside[off[1]:off[1] + R.shape[0], off[0]:off[0] + R.shape[1]]
        if ok.shape != R.shape or not ok.any():
            continue
        R = np.where(ok, R, -1)
        y0, x0 = np.unravel_index(R.argmax(), R.shape)
        res.append((float(R.max()), float(yaw), lo + (np.array([x0, y0]) + off + 0.5) * cell))
    res.sort(key=lambda r: -r[0])
    out = []
    for v, yaw, cxy in res:
        if any(abs((yaw - o["yaw_deg"] + 180) % 360 - 180) < 60 for o in out):
            continue
        C = sim_matrix(1, 0, [cxy[0], cxy[1], 0]) @ sim_matrix(s, math.radians(yaw), [0, 0, 0]) @ \
            sim_matrix(1, 0, [-cam[0], -cam[1], 0])
        out.append({"C": C, "score": round(v, 4), "yaw_deg": yaw, "cam_xy": [round(float(c), 2) for c in cxy]})
        if len(out) >= top:
            break
    return out


def projection_check(pkg, name, M_src, targets):
    """다시 놓은 소스 카메라에서 본 다른 카메라 자리(targets {이름: 기준 좌표 xyz}) → {이름: (u, v, 깊이) 또는 None}.
    키프레임 사진에 그 카메라(삼각대)가 보이면 그 화소 근처여야 한다"""
    kf = next((k for k in pkg.keyframes if k["source"] == name and k.get("K") is not None), None)
    if kf is None:
        return {}, None
    T, Trc, _ = move_pose(M_src, kf["T_map_rig"], kf.get("T_rig_cam"))
    Tc = T @ (np.eye(4) if Trc is None else Trc)
    inv = np.linalg.inv(Tc)
    K = np.asarray(kf["K"], np.float64)
    out = {}
    for k, p in targets.items():
        q = inv[:3, :3] @ np.asarray(p, np.float64) + inv[:3, 3]
        if q[2] <= 0.1:
            out[k] = None
            continue
        u = K @ (q / q[2])
        out[k] = (round(float(u[0]), 1), round(float(u[1]), 1), round(float(q[2]), 2))
    return out, kf


class MergedSnapshot(persist.MapSnapshot):
    """합친 state 를 mapstore.save 에 넘기는 그릇 (MapSnapshot 과 같은 모양)"""

    def __init__(self, st, zone, map_id):
        self.zone, self.map_id = zone, map_id
        self._st = st
        self._want = self.voxel_m = float(st["voxel_m"])


def _src_M(M, over, src):
    """소스별 변환 — over {소스: M 또는 None(뺌)} 에 있으면 그것, 없으면 맵의 M"""
    return over[src] if over and src in over else M


def move_keyframes(pkg, M, tag, over=None):
    out = []
    for kf in pkg.keyframes:
        Mk = _src_M(M, over, kf["source"])
        if kf.get("T_map_rig") is None or Mk is None:
            continue
        T, Trc, s = move_pose(Mk, kf["T_map_rig"], kf.get("T_rig_cam"))
        out.append({"source": kf["source"], "bgr": kf.get("bgr"),
                    "depth": None if kf.get("depth") is None else np.asarray(kf["depth"], np.float32) * s,
                    "K": kf.get("K"), "T_rig_cam": Trc, "T_map_rig": T, "from_map": tag})
    return out


def camera_origins(pkg, M, over=None):
    out = []
    for name, src in ((pkg.manifest or {}).get("sources") or {}).items():
        Mk = _src_M(M, over, name)
        if src.get("T_map_rig") is not None and Mk is not None:
            out.append((name, sim_apply(Mk, [np.asarray(src["T_map_rig"])[:3, 3]])[0]))
    return out


def move_background(st, M, over=None):
    """배경 state → 기준 좌표 (소스별 변환 · 뺀 소스는 점도 뺀다)"""
    st = dict(st)
    xyz = np.asarray(st["xyz"], np.float64)
    if not over:
        st["xyz"] = sim_apply(M, xyz).astype(np.float32)
        return st
    names = st.get("srcs") or ["base"]
    sid = np.asarray(st["src"] if st.get("src") is not None else np.zeros(len(xyz)), np.int64)
    out = np.empty_like(xyz)
    keep = np.ones(len(xyz), bool)
    for i in np.unique(sid):
        sel = sid == i
        Mk = _src_M(M, over, names[i] if 0 <= i < len(names) else "base")
        if Mk is None:
            keep &= ~sel
        else:
            out[sel] = sim_apply(Mk, xyz[sel])
    st["xyz"] = out.astype(np.float32)
    for k in ("xyz", "rgb", "hits", "npts", "src", "has_color"):
        if st.get(k) is not None:
            st[k] = np.asarray(st[k])[keep]
    return st


def move_objects(objs, M, mid):
    """장면 물체 상태 → 좌표만 바꾼 목록 (자리 · 시작 · 지나온 길)"""
    out = []
    for o in (objs or {}).get("objs") or []:
        r = {k: o.get(k) for k in ("id", "state", "evidence", "cls", "area", "zmax", "moved", "moves", "color")}
        r["from_map"] = mid
        for k in ("xy", "start"):
            if o.get(k) is not None:
                r[k] = xy_apply(M, o[k])
        if o.get("path"):
            r["path"] = [[p[0]] + xy_apply(M, p[1:3]) for p in o["path"]]
        out.append(r)
    return out


def move_events(map_dir, M, mid, out_dir):
    """맵 폴더 events.jsonl → 좌표 바꾼 줄 목록 (사진은 out_dir/events 로 복사)"""
    p = os.path.join(map_dir, "events.jsonl")
    rows = []
    if not os.path.isfile(p):
        return rows
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("xy") is not None:
                e["xy"] = xy_apply(M, e["xy"])
            e["from_map"] = mid
            for rel in (e.get("images") or {}).values() if isinstance(e.get("images"), dict) else []:
                src = os.path.join(map_dir, rel)
                if os.path.isfile(src):
                    os.makedirs(os.path.join(out_dir, os.path.dirname(rel)), exist_ok=True)
                    shutil.copy2(src, os.path.join(out_dir, rel))
            rows.append(e)
    return rows


def move_tracks(map_dir, M, mid, out_dir):
    """맵 폴더 tracks/*.jsonl (궤적) → 좌표 바꿔 out_dir/tracks 에. 사람 궤적의 보관 기한은 파일 이름(날짜)이 그대로 지킨다"""
    td = os.path.join(map_dir, "tracks")
    n = 0
    if not os.path.isdir(td):
        return n
    od = os.path.join(out_dir, "tracks")
    os.makedirs(od, exist_ok=True)
    for fn in sorted(os.listdir(td)):
        if not fn.endswith(".jsonl"):
            continue
        with open(os.path.join(td, fn), encoding="utf-8") as f, \
                open(os.path.join(od, fn), "a", encoding="utf-8") as g:   # 이름이 같으면 이어 쓴다
            for line in f:
                try:
                    t = json.loads(line)
                except ValueError:
                    continue
                t["pts"] = [[p[0]] + xy_apply(M, p[1:3]) for p in t.get("pts") or []]
                t["from_map"] = mid
                g.write(json.dumps(t, ensure_ascii=False) + "\n")
                n += 1
    return n


# ---------------------------------------------------------------- 전체
def run(root, zone, ids, base=None, report_dir=None, dry_run=False, matcher=None, log=print, align="walls",
        replace="auto"):
    t0 = time.time()
    pkgs = {}
    for mid in ids:
        pkg = mapstore.load(mapstore.work_dir(root, zone, mid))
        if pkg is None or pkg.background is None:
            raise FileNotFoundError("맵을 못 읽음: %s/%s" % (zone, mid))
        pkgs[mid] = pkg
    saved = {mid: int(p.manifest.get("saved_at_ms") or 0) for mid, p in pkgs.items()}
    newest = max(saved, key=saved.get)
    base = base or max(pkgs, key=lambda m: int((pkgs[m].manifest.get("stats") or {}).get("frames") or 0))
    log("기준 맵 %s · 가장 최근 맵 %s" % (base, newest))

    matcher = matcher or rg.Matcher("aliked", max_keypoints=1024)
    feats = {}
    edges = match_all(pkgs, matcher, log=log, feats=feats)
    to_base, path, loops = chain(ids, edges, base)
    left = [m for m in ids if m not in to_base]
    for m in left:
        log("빠짐: %s — 기준까지 받은 짝으로 이어지지 않음" % m)

    rep = {"schema": "twin_merge/1", "zone": zone, "base": base, "newest": newest, "inputs": ids,
           "edges": [{k: (sim_brief(v) if k == "M" else v) for k, v in e.items()} for e in edges],
           "placed": {m: {"to_base": sim_brief(to_base[m]), "path": path[m]} for m in to_base},
           "left_out": left, "loops": loops}

    walls_used = False
    if align == "walls" and len(to_base) > 1:
        to_base, wrep = align_walls(pkgs, to_base, base, log=log)
        rep["walls"] = wrep
        walls_used = bool(wrep.get("anchors"))
        if not walls_used:
            log("벽 기준 못 씀 (%s) — 특징점 + 벽 ICP 로" % wrep.get("why"))
    parts, agree = {}, {}
    ref = np.asarray(pkgs[base].background["xyz"], np.float64)
    for m in list(to_base):
        raw = np.asarray(pkgs[m].background["xyz"], np.float64)
        if m != base and walls_used:
            rep["placed"][m]["to_base"] = sim_brief(to_base[m])
            agree[m] = {"fit_unaligned": wall_fit(ref, raw), "fit_final": wall_fit(ref, sim_apply(to_base[m], raw)),
                        "fit_walls": rep["walls"]["wall_fit"].get(m)}
        elif m != base:
            M1, rd = refine(ref, raw, to_base[m])
            to_base[m] = M1
            rep["placed"][m]["to_base"] = sim_brief(M1)
            rep["placed"][m]["refine"] = rd
            agree[m] = {"fit_unaligned": wall_fit(ref, raw), "fit_features": rd.get("fit_before"),
                        "fit_final": wall_fit(ref, sim_apply(M1, raw))}
            log("벽 점 10 cm 안 비율 %s: 안 맞춤 %s → 특징점 %s → 다듬기 %s%s" % (
                m, agree[m]["fit_unaligned"], agree[m]["fit_features"], agree[m]["fit_final"],
                "" if rd.get("used") else " (다듬기 안 씀: %s)" % rd.get("why")))
        st = dict(pkgs[m].background)
        st["xyz"] = sim_apply(to_base[m], raw).astype(np.float32)
        parts[m] = st
    rep["wall_fit"] = agree

    over = {}                                           # 맵 → {소스: 바른 변환 또는 None(뺌)}
    rect = base_rect(pkgs, to_base, rep.get("walls")) if replace != "off" else None
    if rect is not None:
        bad = misplaced_sources(pkgs, to_base, rect)
        rep["misplaced"] = bad
        badset = {(b["map"], b["source"]) for b in bad}
        if bad:
            ref_xyz = np.concatenate([np.asarray(move_background(pkgs[m].background, to_base[m],
                                                                 {s_: None for (mm, s_) in badset if mm == m})["xyz"])
                                      for m in to_base])
            rep["replaced"] = []
            for b in bad:
                log("방 밖에 놓인 소스: %s/%s (벽 밖 %.1f m)" % (b["map"], b["source"], b["outside_m"]))
                r = replace_source(matcher, feats, pkgs, to_base, b["map"], b["source"], ref_xyz, rect, log=log) \
                    if replace == "auto" else {"ok": False, "why": "--replace drop"}
                over.setdefault(b["map"], {})[b["source"]] = r["M_src"] if r.get("ok") else None
                if not r.get("ok"):
                    log("  다시 놓지 못함 (%s) — 그 소스의 점 · 키프레임을 뺀다" % r.get("why"))
                if r.get("ok") and report_dir:
                    _projection_image(report_dir, pkgs, to_base, over, b["map"], b["source"], r, log)
                rep["replaced"].append({k: (sim_brief(v) if k in ("C", "M_src") else v) for k, v in r.items()})
        for m in over:
            parts[m] = move_background(pkgs[m].background, to_base[m], over[m])

    merged, support, mstats = merge_background(parts, newest if newest in parts else base)
    bp = pkgs[base].background.get("poses") or {}
    merged["poses"] = bp
    rep["background"] = mstats
    log("배경: %d 복셀 → %d (한 맵만 본 칸 %d 뺌)" % (mstats["voxels_in"], mstats["voxels_out"], mstats["dropped_single"]))

    if report_dir:
        _report_images(report_dir, pkgs, parts, base, merged, log)

    new_id = None
    if not dry_run and len(to_base) > 1:
        new_id = "%s-%s" % (zone, uuid.uuid4().hex[:8])
        new_id = save_merged(root, zone, new_id, pkgs, to_base, base, merged, support, rep, log, over=over)
    rep["map_id"] = new_id
    rep["seconds"] = round(time.time() - t0, 1)
    if report_dir:
        os.makedirs(report_dir, exist_ok=True)
        with open(os.path.join(report_dir, "report.json"), "w", encoding="utf-8") as f:
            json.dump(_jsonable(rep), f, ensure_ascii=False, indent=1)
    return rep


def save_merged(root, zone, new_id, pkgs, to_base, base, merged, support, rep, log=print, over=None):
    over = over or {}
    from ds_resources.twin import completeness as cm
    from ds_resources.twin import mapconfirm as mc
    md = mapstore.map_dir(root, zone, new_id)
    snap = MergedSnapshot(merged, zone, new_id)
    origins = []
    cams = {}
    for m in to_base:
        for name, p in camera_origins(pkgs[m], to_base[m], over.get(m)):
            origins.append(p[:2])
            cams["%s@%s" % (name, m)] = [round(float(v), 3) for v in p]
    kept = {}
    files, occ_stats = persist.occupancy_files(snap, origins=origins, keep=kept)
    files["support"] = ("merged/support.npz", {"support": support, "cell_m": np.float32(SUPPORT_CELL_M)})
    others = []
    for m in to_base:
        if m != base:
            others += move_objects(pkgs[m].objects, to_base[m], m)
    files["objects_other"] = ("merged/objects_other.json", json.dumps(others, ensure_ascii=False))
    cov = (pkgs[base].files or {}).get("coverage")
    if cov and os.path.isfile(cov):
        with open(cov, encoding="utf-8") as f:
            files["coverage"] = ("coverage.json", f.read())          # 기준 카메라 시야 (다음 실행이 새로 잰다)
    kfs = []
    for m in to_base:
        kfs += move_keyframes(pkgs[m], to_base[m], m, over.get(m))
    src_base = (pkgs[base].manifest or {}).get("sources") or {}
    sources = {k: {"provider": v.get("provider"), "T_map_rig": v.get("T_map_rig"), "method": v.get("method"),
                   "floor": v.get("floor")} for k, v in src_base.items()}
    ok, why = persist.floor_check((src_base.get(next(iter(src_base), "")) or {}).get("floor"), merged["xyz"])
    stats = {"frames": sum(int((pkgs[m].manifest.get("stats") or {}).get("frames") or 0) for m in to_base),
             "occupancy": occ_stats, "floor_ok": ok, "floor_warning": why or None,
             "merged_from": {m: {"to_base": sim_brief(to_base[m]), "path": rep["placed"][m]["path"]} for m in to_base},
             "merged_left_out": rep["left_out"], "merged_cameras": cams, "merged_background": rep["background"],
             "merged_sources": {m: {k: (None if v is None else sim_brief(v)) for k, v in o.items()} for m, o in over.items()}}
    man = mapstore.save(mapstore.work_dir(root, zone, new_id), tmap=snap, sources=sources,
                        layers=pkgs[base].layers or None, scene=pkgs[base].objects, keyframes=kfs, files=files,
                        stats=stats, note="merged: %s (기준 %s)" % (", ".join(to_base), base))
    events = []
    for m in to_base:
        events += move_events(mapstore.map_dir(root, zone, m), to_base[m], m, md)
        move_tracks(mapstore.map_dir(root, zone, m), to_base[m], m, md)
    events.sort(key=lambda e: float(e.get("t") or 0))
    with open(os.path.join(md, "events.jsonl"), "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    lv = [v for d in (pkgs[base].layers or {}).values() for v in (d.get("views") or []) if v is not None]
    cov_msg = None
    if "coverage" in files:
        try:
            cov_msg = json.loads(files["coverage"][1])
        except ValueError:
            cov_msg = None
    m_ = cm.measure(occ_grid=kept.get("grid"), coverage=cov_msg, layers=lv or None, voxels=man["stats"]["voxels"])
    reason = ["맵 결합: %s (기준 %s)" % (", ".join(to_base), base), "완성도 %.0f%%" % (100 * float(m_.get("score") or 0))]
    if rep["left_out"]:
        reason.append("빠진 맵: " + ", ".join(rep["left_out"]))
    mc.propose(md, m_, reason)
    rep["completeness"] = {k: m_.get(k) for k in ("score", "missing")}
    log("저장: %s (복셀 %d · 키프레임 %d · 사건 %d) — 확정 제안까지, 확정은 사람이" % (
        md, man["stats"]["voxels"], len(kfs), len(events)))
    return new_id


def _projection_image(out, pkgs, to_base, over, m, name, r, log):
    """다시 놓은 소스 키프레임 사진 위에 기준 좌표의 다른 카메라 자리(첫 고정 카메라)를 찍는다 — 삼각대와 겹치면 맞다"""
    import cv2
    targets = {}
    for mm in to_base:
        for nm, p in camera_origins(pkgs[mm], to_base[mm], over.get(mm)):
            if (mm, nm) != (m, name) and ((pkgs[mm].manifest or {}).get("sources") or {}).get(nm, {}).get("method") == "floor_plane":
                targets["%s@%s" % (nm, mm[-8:])] = p
    for label, M_src in (("before", to_base[m]), ("after", r["M_src"])):
        proj, kf = projection_check(pkgs[m], name, M_src, targets)
        r.setdefault("projection", {})[label] = proj
        if kf is None or kf.get("bgr") is None:
            continue
        img = kf["bgr"].copy()
        h, w = img.shape[:2]
        for i, (k, uv) in enumerate(proj.items()):
            if uv is None or not (0 <= uv[0] < w and 0 <= uv[1] < h):
                continue
            c = (0, 255, 255) if k.endswith(m[-8:]) else (255, 0, 255)
            cv2.circle(img, (int(uv[0]), int(uv[1])), 18, c, 3)
            cv2.putText(img, "%s %.1fm" % (k, uv[2]), (int(uv[0]) + 22, int(uv[1]) + 8 + 26 * i),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, c, 2, cv2.LINE_AA)
        cv2.putText(img, "%s/%s %s" % (m, name, label), (14, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2, cv2.LINE_AA)
        os.makedirs(os.path.join(out, "replaced"), exist_ok=True)
        cv2.imwrite(os.path.join(out, "replaced", "%s_%s_%s.jpg" % (m, name, label)), img)
    log("  투영 확인: %s" % r["projection"].get("after"))


def _report_images(out, pkgs, parts, base, merged, log):
    from ds_resources.twin import render
    os.makedirs(out, exist_ok=True)
    ref = parts[base]
    for m, st in parts.items():
        if m == base:
            continue
        d = os.path.join(out, "compare_%s" % m)
        render.render_compare([("base " + base, np.asarray(ref["xyz"], np.float64), np.asarray(ref["rgb"])),
                               ("aligned " + m, np.asarray(st["xyz"], np.float64), np.asarray(st["rgb"]))],
                              d, extent_m=(-5.0, 7.0, -6.0, 6.0))
    over = []                                            # 겹쳐 보기: 맵마다 한 색
    pal = [(60, 200, 255), (80, 220, 80), (255, 120, 60), (220, 80, 220), (240, 240, 80), (80, 160, 255)]
    for i, (m, st) in enumerate(parts.items()):
        P = np.asarray(st["xyz"], np.float64)
        P = P[(P[:, 2] > WALL_BAND[0]) & (P[:, 2] < WALL_BAND[1])]          # 천장 · 바닥을 빼야 벽이 보인다
        over.append((P, np.tile(np.asarray(pal[i % len(pal)], np.uint8), (len(P), 1))))
    xyz = np.concatenate([o[0] for o in over])
    rgb = np.concatenate([o[1] for o in over])
    render.render_compare([("overlay " + " / ".join(parts), xyz, rgb)], os.path.join(out, "overlay"),
                          extent_m=(-5.0, 7.0, -6.0, 6.0))
    with open(os.path.join(out, "overlay", "colors.json"), "w", encoding="utf-8") as f:
        json.dump({m: list(pal[i % len(pal)][::-1]) for i, m in enumerate(parts)}, f)   # RGB
    render.render_views(np.asarray(merged["xyz"], np.float64), np.asarray(merged["rgb"]), os.path.join(out, "merged"),
                        title="merged %d voxels" % len(merged["xyz"]))
    log("확인 그림: %s" % out)


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin.merge", description=__doc__.split("\n")[0])
    ap.add_argument("--zone", required=True)
    ap.add_argument("--maps", nargs="+", required=True, help="합칠 map_id (둘 이상)")
    ap.add_argument("--base", help="기준 맵 (기본: 장 수가 가장 많은 맵)")
    ap.add_argument("--maps-dir", default=persist.DEFAULT_ROOT)
    ap.add_argument("--report", help="확인 그림 · report.json 폴더")
    ap.add_argument("--dry-run", action="store_true", help="맞추고 그림만 — 새 맵은 저장하지 않는다")
    ap.add_argument("--replace", choices=["auto", "drop", "off"], default="auto",
                    help="카메라가 방 밖에 놓인 소스: auto 다시 놓기(못 하면 뺌), drop 빼기, off 그대로")
    ap.add_argument("--align", choices=["walls", "features"], default="walls",
                    help="walls: 방 벽 사각형 기준 (90° 는 특징점이 고름, 못 찾으면 features), features: 특징점 + 벽 ICP")
    a = ap.parse_args(argv)
    if len(a.maps) < 2:
        ap.error("--maps 는 둘 이상")
    rep = run(a.maps_dir, a.zone, a.maps, base=a.base, report_dir=a.report, dry_run=a.dry_run, align=a.align, replace=a.replace)
    print(json.dumps({"map_id": rep["map_id"], "placed": list(rep["placed"]), "left_out": rep["left_out"],
                      "background": rep["background"], "seconds": rep["seconds"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
