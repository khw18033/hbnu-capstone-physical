"""지도 품질 지표 — map 좌표(z 위, 바닥 z=0) 점군에서 (numpy · opencv 만).

  python -m ds_resources.twin.metrics <map.ply> [--summary summary.json] [--max-range 4]

- floor_rms_m     바닥 띠(|z| < 0.12 m) 점에 평면을 다시 맞추고 3σ 밖(낮은 물체)을 뺀 잔차 RMS — 바닥의 두께
                  (floor_band_rms_m 은 띠 전부의 RMS)
- plane_thickness_m  바닥 밖의 면 조각(30 cm 칸, 벽 · 책상판)마다 법선 방향 두께(강건 σ × 3.29 = 90% 폭)의 중앙값
- empty_ratio     위에서 본 5 cm 격자로, 점이 덮은 영역의 볼록 껍질 안에서 점이 하나도 없는 칸의 비율
- voxels          점(복셀) 수
max_range 를 주면 map 원점(카메라 발밑)에서 수평 거리 그 안만 잰다 — 다른 지도와 같은 조건으로.
"""
from __future__ import annotations

import argparse
import json

import cv2
import numpy as np

FLOOR_BAND_M = 0.12


def _fit(q):
    c = q.mean(axis=0)
    _, _, vt = np.linalg.svd(q - c, full_matrices=False)
    n = vt[-1]
    return n, -float(n @ c)


def floor_stats(xyz):
    """바닥 띠 점에 평면을 맞추고 3σ(MAD) 밖을 빼며 다시 맞추기를 되풀이 → 남은 점의 잔차 RMS.
    띠 안의 낮은 물체(바퀴 · 가방 · 책상 다리 끝) 는 시그마 자르기로 빠진다 — 바닥 자체의 두께만 잰다."""
    band = xyz[np.abs(xyz[:, 2]) < FLOOR_BAND_M].astype(np.float64)
    if len(band) < 50:
        return {"floor_points": int(len(band)), "floor_rms_m": None}
    keep = np.ones(len(band), bool)
    for _ in range(6):
        n, d = _fit(band[keep])
        r = band @ n + d
        med = np.median(r[keep])
        sig = 1.4826 * np.median(np.abs(r[keep] - med)) + 1e-4
        new = np.abs(r - med) < 3 * sig
        if (new == keep).all():
            break
        keep = new
    rk = r[keep]
    tilt = float(np.degrees(np.arccos(min(1.0, abs(n[2])))))
    return {"floor_points": int(len(band)), "floor_kept": round(float(keep.mean()), 3),
            "floor_rms_m": round(float(np.sqrt(np.mean(rk ** 2))), 4),
            "floor_band_rms_m": round(float(np.sqrt(np.mean(r ** 2))), 4), "floor_tilt_deg": round(tilt, 2)}


def _robust_sigma(r, iters=4):
    """MAD 로 σ 를 재고 3σ 밖(곁의 다른 면 · 물체)을 빼며 되풀이 → σ."""
    keep = np.ones(len(r), bool)
    sig = 0.0
    for _ in range(iters):
        med = np.median(r[keep])
        sig = 1.4826 * np.median(np.abs(r[keep] - med)) + 1e-5
        new = np.abs(r - med) < 3 * sig
        if (new == keep).all() or new.sum() < 10:
            break
        keep = new
    return float(sig)


def patch_thickness(xyz, *, cell_m=0.3, min_pts=30, reach_m=0.15):
    """바닥 띠 밖을 cell_m 정육면체로 나눠, 면처럼 퍼진 조각(PCA λ2 > 0.1·λ1)마다 그 면의 두께를 잰다:
    조각 중심에서 면 방향으로 reach_m 안, 법선 방향으로 ±reach_m 안의 점(이웃 칸 포함 — 면이 칸 경계에
    걸쳐 잘려 얇게 재이지 않게)의 잔차를 MAD 3σ 자르기로 곁의 다른 면 · 물체를 빼고 잰 σ × 3.29
    (정규분포의 5~95 백분위 폭과 같은 값). 벽(수직) · 책상판 등(수평) 으로 나눠 모은다.
    한 덩어리 RANSAC 평면은 문턱 폭에 두께가 묶여 버려서(잡음이 커도 문턱만큼) 조각 단위로 잰다."""
    pts = xyz[xyz[:, 2] >= FLOOR_BAND_M].astype(np.float64)
    out = {"vertical": [], "horizontal": []}
    if len(pts) < min_pts:
        return out
    keys = np.floor(pts / cell_m).astype(np.int64)
    uk, inv, cnt = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    order = np.argsort(inv, kind="stable")
    groups = np.split(order, np.cumsum(cnt)[:-1])
    where = {tuple(k): g for k, g in zip(uk.tolist(), groups)}
    offs = [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)]
    for key, grp in where.items():
        if len(grp) < min_pts:
            continue
        q = pts[grp]
        c0 = q.mean(axis=0)
        w, v = np.linalg.eigh((q - c0).T @ (q - c0) / len(q))     # 오름차순
        if w[1] < 0.1 * w[2]:                                     # 선 모양 (다리 · 모서리) — 면이 아니다
            continue
        n = v[:, 0]
        near = np.concatenate([where.get((key[0] + a, key[1] + b, key[2] + c), order[:0]) for a, b, c in offs])
        d = pts[near] - c0
        r = d @ n
        tang = np.linalg.norm(d - r[:, None] * n, axis=1)
        sel = (tang < reach_m) & (np.abs(r) < reach_m)
        if sel.sum() < min_pts:
            continue
        t = 3.29 * _robust_sigma(r[sel])
        if abs(n[2]) < 0.3:
            out["vertical"].append(t)
        elif abs(n[2]) > 0.9:
            out["horizontal"].append(t)
    return out


def empty_ratio(xyz, cell_m=0.05):
    if len(xyz) < 3:
        return None
    ij = np.floor(xyz[:, :2] / cell_m).astype(np.int64)
    lo = ij.min(axis=0)
    ij -= lo
    w, h = (ij.max(axis=0) + 1).tolist()
    if w * h > 4e7:
        return None
    occ = np.zeros((h, w), np.uint8)
    occ[ij[:, 1], ij[:, 0]] = 1
    hull = cv2.convexHull(ij.astype(np.int32).reshape(-1, 1, 2))
    mask = np.zeros_like(occ)
    cv2.fillPoly(mask, [hull], 1)
    inside = int(mask.sum())
    return round(float(((mask == 1) & (occ == 0)).sum()) / max(inside, 1), 4)


def measure(xyz, *, max_range=None):
    xyz = np.asarray(xyz, dtype=np.float64)
    if max_range:
        xyz = xyz[np.linalg.norm(xyz[:, :2], axis=1) <= max_range]
    th = patch_thickness(xyz)
    res = {"voxels": int(len(xyz)), **floor_stats(xyz), "empty_ratio": empty_ratio(xyz)}
    for kind, v in th.items():
        res["%s_patches" % kind] = len(v)
        res["%s_thickness_m" % kind] = round(float(np.median(v)), 4) if v else None
    allv = th["vertical"] + th["horizontal"]
    res["plane_thickness_m"] = round(float(np.median(allv)), 4) if allv else None
    return res


def main(argv=None):
    from .core import read_ply
    ap = argparse.ArgumentParser()
    ap.add_argument("ply")
    ap.add_argument("--summary")
    ap.add_argument("--max-range", type=float)
    a = ap.parse_args(argv)
    xyz, _ = read_ply(a.ply)
    res = measure(xyz, max_range=a.max_range)
    if a.summary:
        with open(a.summary) as f:
            s = json.load(f)
        res.update({k: s.get(k) for k in ("proc_ms_mean", "proc_ms_p95", "fuse_ms_mean", "wall_s", "frames",
                                          "fusion", "voxel_m")})
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
