"""특징점 매칭으로 소스끼리 정합 · 로봇 카메라 시각 재위치 (디지털 트윈, 2026-11-30 실험에서 나온 재사용 부분)

  Matcher          ALIKED(BSD-3) 또는 DISK(Apache-2.0) 특징점 + LightGlue(Apache-2.0) — 선택 의존.
                   없으면 MatchUnavailable 에 설치 안내. SuperPoint 가중치는 쓰지 않는다(라이선스).
  lift             2D 특징점 + 깊이 지도 → 3D (광학 좌표). 깊이가 튀는 가장자리는 버린다.
  umeyama          3D-3D 대응 → Sim(3) (s, R, t): dst ≈ s·R·src + t
  ransac_sim3      Umeyama + RANSAC — 고정 카메라 두 대(RealSense 실측 ↔ 360 DA3) 상대 자세와 축척
  ransac_4dof      두 소스 모두 바닥(중력)을 알 때 s · yaw · tx · ty 만 (7 자유도보다 틀린 해가 적다) + 가설 여럿
  degeneracy       인라이어가 한 평면 · 한 곳 · 한 장에 몰렸는지 (몰리면 정합 거절)
  pnp              2D-3D 대응 → 지도 좌표 카메라 자세 (OpenCV solvePnPRansac)
  pnp_planar       바닥 로봇 사전지식(카메라 높이 고정 · roll 0)으로 PnP 를 x · y · yaw (· pitch) 로 다시 맞춘다
  aligned_depth_to_color   RealSense 깊이(깊이 이미저 기준) → 컬러 영상 화소에 맞춘 깊이 지도
  fisheye_to_pinhole       어안(등거리 r = f·θ 가정) → 원근 장. Go1 어안처럼 보정값이 없을 때 쓰는 가정이다.

좌표는 geometry 와 같다(광학: x 오른쪽, y 아래, z 앞, m). core 의존: numpy · opencv. torch · lightglue 는
Matcher 를 만들 때만 import 한다.

설치(선택, 본 venv 의 torch 재사용):
  python -m venv --system-site-packages .venvs/match
  .venvs/match/bin/pip install "lightglue @ git+https://github.com/cvg/LightGlue.git"
가중치: 처음 쓸 때 원래 배포처에서 torch hub 캐시로 받는다
  ALIKED  https://github.com/Shiaoming/ALIKED/raw/main/models/aliked-n16.pth          (BSD-3-Clause)
  LightGlue(ALIKED용) https://github.com/cvg/LightGlue/releases/download/v0.1_arxiv/aliked_lightglue.pth (Apache-2.0)
"""
from __future__ import annotations

import math
import time

import cv2
import numpy as np

INSTALL_HINT = ("특징점 매칭은 선택 의존이다 — python -m venv --system-site-packages .venvs/match && "
                ".venvs/match/bin/pip install 'lightglue @ git+https://github.com/cvg/LightGlue.git' "
                "(ALIKED BSD-3 · DISK Apache-2.0 · LightGlue Apache-2.0)")

ALLOWED_FEATURES = ("aliked", "disk")      # superpoint 는 비상업 가중치 — 일부러 뺀다


class MatchUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------- 매칭 (선택 의존)
class Matcher:
    """ALIKED/DISK + LightGlue. extract(bgr) → 특징(장치에 둔 채), match(f0, f1) → (k0 N×2, k1 N×2, score N)."""

    def __init__(self, features="aliked", max_keypoints=2048, device=None, depth_confidence=-1,
                 width_confidence=-1, filter_threshold=0.1):
        features = str(features).lower()
        if features not in ALLOWED_FEATURES:
            raise ValueError("register.Matcher: features 는 %s 중 하나 (superpoint 금지)" % (ALLOWED_FEATURES,))
        try:
            import torch
            from lightglue import ALIKED, DISK, LightGlue
        except Exception as e:  # ImportError, 깨진 설치
            raise MatchUnavailable("%s (%s)" % (INSTALL_HINT, e)) from e
        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        ext = ALIKED if features == "aliked" else DISK
        self.extractor = ext(max_num_keypoints=int(max_keypoints)).eval().to(self.device)
        self.matcher = LightGlue(features=features, depth_confidence=depth_confidence,
                                 width_confidence=width_confidence,
                                 filter_threshold=filter_threshold).eval().to(self.device)
        self.features = features

    def _tensor(self, bgr):
        rgb = cv2.cvtColor(np.asarray(bgr), cv2.COLOR_BGR2RGB)
        return self.torch.from_numpy(rgb).permute(2, 0, 1).float().div(255.0).to(self.device)

    def extract(self, bgr):
        with self.torch.inference_mode():
            return self.extractor.extract(self._tensor(bgr))

    def match(self, f0, f1):
        with self.torch.inference_mode():
            out = self.matcher({"image0": f0, "image1": f1})
        m = out["matches"][0].long()
        sc = out["scores"][0]
        k0 = f0["keypoints"][0][m[:, 0]].cpu().numpy().astype(np.float64)
        k1 = f1["keypoints"][0][m[:, 1]].cpu().numpy().astype(np.float64)
        return k0, k1, sc.cpu().numpy().astype(np.float64)

    def match_idx(self, f0, f1):
        """→ (m N×2 int: [f0 의 점 번호, f1 의 점 번호], score N) — 3D 를 미리 올려 둔 쪽과 짝을 지을 때"""
        with self.torch.inference_mode():
            out = self.matcher({"image0": f0, "image1": f1})
        return out["matches"][0].long().cpu().numpy(), out["scores"][0].cpu().numpy().astype(np.float64)

    @staticmethod
    def keypoints(f):
        return f["keypoints"][0].cpu().numpy().astype(np.float64)

    def sync(self):
        if self.device != "cpu":
            self.torch.cuda.synchronize()


# ---------------------------------------------------------------- 깊이 · 2D → 3D
def lift(kpts, depth, K, dist=None, max_rel_spread=0.05, dmin=0.1, dmax=20.0):
    """특징점 (N,2, 화소) → (pts3d (N,3) 광학 좌표 m, valid (N,) bool).

    깊이는 가까운 화소의 3×3 창에서 읽고, 창 안 깊이가 max_rel_spread 이상 벌어지면(물체 가장자리) 버린다.
    dist 가 있으면 화소를 cv2.undistortPoints 로 펴서 시선을 만든다."""
    k = np.asarray(kpts, np.float64).reshape(-1, 2)
    d = np.asarray(depth, np.float32)
    H, W = d.shape[:2]
    n = len(k)
    out = np.zeros((n, 3), np.float64)
    valid = np.zeros(n, bool)
    if n == 0:
        return out, valid
    u = np.clip(np.round(k[:, 0]).astype(int), 1, W - 2)
    v = np.clip(np.round(k[:, 1]).astype(int), 1, H - 2)
    win = np.stack([d[v + dv, u + du] for dv in (-1, 0, 1) for du in (-1, 0, 1)], axis=1)
    winv = np.where(np.isfinite(win) & (win > 0), win, np.nan)
    import warnings
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        lo, hi, med = np.nanmin(winv, 1), np.nanmax(winv, 1), np.nanmedian(winv, 1)
        z = d[v, u].astype(np.float64)
        ok = np.isfinite(z) & (z > dmin) & (z < dmax) & np.isfinite(med) & ((hi - lo) <= max_rel_spread * med)
    inside = (k[:, 0] >= 0) & (k[:, 0] < W) & (k[:, 1] >= 0) & (k[:, 1] < H)
    ok &= inside
    K = np.asarray(K, np.float64)
    if dist is not None and np.any(np.asarray(dist) != 0):
        xy = cv2.undistortPoints(k.reshape(-1, 1, 2), K, np.asarray(dist, np.float64)).reshape(-1, 2)
    else:
        xy = np.stack([(k[:, 0] - K[0, 2]) / K[0, 0], (k[:, 1] - K[1, 2]) / K[1, 1]], 1)
    out[:, 0] = xy[:, 0] * z
    out[:, 1] = xy[:, 1] * z
    out[:, 2] = z
    valid = ok
    out[~valid] = 0
    return out, valid


def aligned_depth_to_color(depth_m, calib, color_wh=None):
    """RealSense 깊이 지도(깊이 이미저 기준, m) → 컬러 영상 화소에 맞춘 깊이 지도 (H_c, W_c) float32.

    깊이 화소를 3D 로 올려 T_color_depth 로 옮기고 컬러 intrinsics(+왜곡)로 투영, z-버퍼(가까운 것). 빈 곳 0."""
    dep, col = calib["depth"], calib["color"]
    d = np.asarray(depth_m, np.float32)
    h, w = d.shape
    sx, sy = w / float(dep["width"]), h / float(dep["height"])
    fx, fy, cx, cy = dep["fx"] * sx, dep["fy"] * sy, dep["ppx"] * sx, dep["ppy"] * sy
    vv, uu = np.mgrid[0:h, 0:w]
    m = np.isfinite(d) & (d > 0)
    z = d[m].astype(np.float64)
    P = np.stack([(uu[m] - cx) * z / fx, (vv[m] - cy) * z / fy, z], 1)
    T = np.asarray(calib.get("T_color_depth", np.eye(4)), np.float64)
    Pc = P @ T[:3, :3].T + T[:3, 3]
    Wc, Hc = color_wh or (int(col["width"]), int(col["height"]))
    Kc = color_K(calib, Wc, Hc)
    distc = np.asarray(col.get("coeffs", [0] * 5), np.float64)
    front = Pc[:, 2] > 0.05
    Pc = Pc[front]
    uv, _ = cv2.projectPoints(Pc.reshape(-1, 1, 3), np.zeros(3), np.zeros(3), Kc, distc)
    uv = uv.reshape(-1, 2)
    ui, vi = np.round(uv[:, 0]).astype(int), np.round(uv[:, 1]).astype(int)
    ok = (ui >= 0) & (ui < Wc) & (vi >= 0) & (vi < Hc)
    ui, vi, zc = ui[ok], vi[ok], Pc[ok, 2]
    out = np.full((Hc, Wc), np.inf, np.float64)
    np.minimum.at(out, (vi, ui), zc)
    out[~np.isfinite(out)] = 0
    # 깊이(848)가 컬러(1280)보다 성겨 생기는 구멍을 작은 닫기로 메운다 (0 은 메우지 않은 채 둔다)
    o32 = out.astype(np.float32)
    filled = cv2.morphologyEx(np.where(o32 > 0, o32, 0).astype(np.float32), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    o32 = np.where(o32 > 0, o32, filled)
    return o32


def color_K(calib, w=None, h=None):
    col = calib["color"]
    w = w or col["width"]
    h = h or col["height"]
    sx, sy = w / float(col["width"]), h / float(col["height"])
    return np.array([[col["fx"] * sx, 0, col["ppx"] * sx], [0, col["fy"] * sy, col["ppy"] * sy], [0, 0, 1]],
                    np.float64)


# ---------------------------------------------------------------- Sim(3)
def umeyama(src, dst, with_scale=True):
    """dst ≈ s·R·src + t 의 최소제곱 해 (Umeyama 1991). 반환 (s, R 3×3, t 3)."""
    X = np.asarray(src, np.float64)
    Y = np.asarray(dst, np.float64)
    n = len(X)
    if n < 3:
        raise ValueError("umeyama: 점이 3개 이상 필요")
    mx, my = X.mean(0), Y.mean(0)
    Xc, Yc = X - mx, Y - my
    S = Yc.T @ Xc / n
    U, D, Vt = np.linalg.svd(S)
    E = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        E[2, 2] = -1
    R = U @ E @ Vt
    var = (Xc ** 2).sum() / n
    s = float(np.trace(np.diag(D) @ E) / var) if with_scale and var > 0 else 1.0
    t = my - s * R @ mx
    return s, R, t


def sim3_matrix(s, R, t):
    T = np.eye(4)
    T[:3, :3] = s * np.asarray(R)
    T[:3, 3] = t
    return T


def apply_sim3(s, R, t, P):
    return s * np.asarray(P, np.float64) @ np.asarray(R).T + np.asarray(t)


def ransac_sim3(src, dst, thresh_m=0.15, iters=2000, min_inliers=6, with_scale=True, seed=0,
                rel_thresh=0.0):
    """3D-3D 대응(서로 다른 축척일 수 있음) → RANSAC + Umeyama Sim(3).

    잔차는 dst 좌표(m)에서 |s·R·src + t − dst|. rel_thresh > 0 이면 문턱을 max(thresh_m, rel_thresh·|dst|) 로
    — 먼 점일수록 깊이 오차가 커지는 것을 허용한다. 반환 dict: ok, s, R, t, inliers(bool), n_inliers,
    inlier_ratio, residual_median_m, residual_p90_m."""
    X = np.asarray(src, np.float64)
    Y = np.asarray(dst, np.float64)
    n = len(X)
    res = {"ok": False, "n": n, "n_inliers": 0, "inlier_ratio": 0.0, "s": None, "R": None, "t": None,
           "inliers": np.zeros(n, bool), "residual_median_m": None, "residual_p90_m": None}
    if n < max(3, min_inliers):
        return res
    rng = np.random.default_rng(seed)
    thr = np.maximum(thresh_m, rel_thresh * np.linalg.norm(Y, axis=1)) if rel_thresh > 0 else np.full(n, thresh_m)
    best = None
    for _ in range(int(iters)):
        idx = rng.choice(n, 3, replace=False)
        a = X[idx]
        if np.linalg.norm(np.cross(a[1] - a[0], a[2] - a[0])) < 1e-6:
            continue
        try:
            s, R, t = umeyama(a, Y[idx], with_scale)
        except np.linalg.LinAlgError:
            continue
        if not (s > 0 and np.isfinite(s)):
            continue
        r = np.linalg.norm(apply_sim3(s, R, t, X) - Y, axis=1)
        inl = r < thr
        c = int(inl.sum())
        if best is None or c > best[0]:
            best = (c, inl)
    if best is None or best[0] < min_inliers:
        return res
    inl = best[1]
    for _ in range(3):                       # 인라이어로 다시 맞추고 다시 고른다
        s, R, t = umeyama(X[inl], Y[inl], with_scale)
        r = np.linalg.norm(apply_sim3(s, R, t, X) - Y, axis=1)
        new = r < thr
        if new.sum() < min_inliers or (new == inl).all():
            break
        inl = new
    s, R, t = umeyama(X[inl], Y[inl], with_scale)
    r = np.linalg.norm(apply_sim3(s, R, t, X) - Y, axis=1)
    res.update(ok=True, s=float(s), R=R, t=t, inliers=inl, n_inliers=int(inl.sum()),
               inlier_ratio=round(float(inl.mean()), 4), residual_median_m=round(float(np.median(r[inl])), 4),
               residual_p90_m=round(float(np.percentile(r[inl], 90)), 4))
    return res


# ---------------------------------------------------------------- 4 자유도 (바닥 · 중력을 아는 두 소스)
def Rz(theta):
    c, s_ = math.cos(theta), math.sin(theta)
    return np.array([[c, -s_, 0], [s_, c, 0], [0, 0, 1.0]])


def similarity_4dof(src, dst):
    """두 점군이 모두 바닥 좌표(z 위, 바닥 z=0)일 때 dst ≈ s·Rz(θ)·src + (tx, ty, 0).

    roll · pitch 는 바닥으로 이미 정해졌으니 풀지 않는다. θ 는 xy 의 2D Umeyama, (s, tx, ty) 는
    xy 와 z 를 함께 쓰는 선형 최소제곱(z 가 축척을 잡는다 — 바닥 원점 기준 높이가 s 배). 반환 (s, θ, t(3))."""
    X = np.asarray(src, np.float64)
    Y = np.asarray(dst, np.float64)
    if len(X) < 2:
        raise ValueError("similarity_4dof: 점 2개 이상")
    mx, my = X[:, :2].mean(0), Y[:, :2].mean(0)
    Xc, Yc = X[:, :2] - mx, Y[:, :2] - my
    a = float((Xc * Yc).sum())
    b = float((Xc[:, 0] * Yc[:, 1] - Xc[:, 1] * Yc[:, 0]).sum())
    th = math.atan2(b, a)
    RX = X @ Rz(th).T
    n = len(X)
    A = np.zeros((3 * n, 3))
    y = np.zeros(3 * n)
    A[0::3, 0], A[0::3, 1], y[0::3] = RX[:, 0], 1, Y[:, 0]
    A[1::3, 0], A[1::3, 2], y[1::3] = RX[:, 1], 1, Y[:, 1]
    A[2::3, 0], y[2::3] = RX[:, 2], Y[:, 2]
    sol = np.linalg.lstsq(A, y, rcond=None)[0]
    return float(sol[0]), th, np.array([sol[1], sol[2], 0.0])


def apply_4dof(s, th, t, P):
    return s * np.asarray(P, np.float64) @ Rz(th).T + np.asarray(t)


def ransac_4dof(src, dst, thresh_m=0.15, rel_thresh=0.04, iters=3000, min_inliers=8, seed=0,
                s_range=(0.3, 3.0), top_k=10):
    """4 자유도 RANSAC (표본 2쌍). 반환 (best dict, 서로 다른 가설 top_k 목록) — 가설은 인라이어 수 순,
    θ 가 10° · t 가 0.5 m 넘게 다른 것만 따로 센다(인라이어 수만으로 고르지 않고 독립 점수로 다시 보려고)."""
    X = np.asarray(src, np.float64)
    Y = np.asarray(dst, np.float64)
    n = len(X)
    thr = np.maximum(thresh_m, rel_thresh * np.linalg.norm(Y[:, :2], axis=1))
    rng = np.random.default_rng(seed)
    hyps = []
    for _ in range(int(iters)):
        i, j = rng.choice(n, 2, replace=False)
        if np.linalg.norm(X[i, :2] - X[j, :2]) < 0.2:
            continue
        try:
            s, th, t = similarity_4dof(X[[i, j]], Y[[i, j]])
        except (ValueError, np.linalg.LinAlgError):
            continue
        if not (s_range[0] <= s <= s_range[1]):
            continue
        inl = np.linalg.norm(apply_4dof(s, th, t, X) - Y, axis=1) < thr
        hyps.append((int(inl.sum()), inl))
    hyps.sort(key=lambda h: -h[0])
    out = []
    for c, inl in hyps:
        if c < min_inliers:
            break
        s, th, t = similarity_4dof(X[inl], Y[inl])
        for _ in range(2):
            new = np.linalg.norm(apply_4dof(s, th, t, X) - Y, axis=1) < thr
            if new.sum() < min_inliers:
                break
            inl = new
            s, th, t = similarity_4dof(X[inl], Y[inl])
        if any(abs((th - o["theta"] + math.pi) % (2 * math.pi) - math.pi) < math.radians(10)
               and np.linalg.norm(t - o["t"]) < 0.5 for o in out):
            continue
        r = np.linalg.norm(apply_4dof(s, th, t, X) - Y, axis=1)
        out.append({"ok": True, "s": s, "theta": th, "theta_deg": round(math.degrees(th), 2), "t": t,
                    "inliers": inl, "n_inliers": int(inl.sum()), "inlier_ratio": round(float(inl.mean()), 4),
                    "residual_median_m": round(float(np.median(r[inl])), 4)})
        if len(out) >= top_k:
            break
    best = out[0] if out else {"ok": False, "n_inliers": 0}
    return best, out


def degeneracy(points, groups=None, min_groups=2, min_planarity=0.08, min_spread_m=0.6):
    """인라이어 3D 점이 한 평면 · 한 곳에 몰렸는지. planarity = √(λ3/λ2) (PCA, 0 이면 완전 평면),
    spread = 수평(xy) 둘째 주축 표준편차의 2배, groups = 점이 나온 장(방향) 별 개수 (4점 이상 장 수).
    ok 는 수평 퍼짐 · 입체성 · 장 수가 모두 넉넉할 때만 참."""
    P = np.asarray(points, np.float64)
    if len(P) < 4:
        return {"ok": False, "reason": "점이 4개보다 적다"}
    C = np.cov((P - P.mean(0)).T)
    ev = np.sort(np.linalg.eigvalsh(C))[::-1]
    planarity = float(math.sqrt(max(ev[2], 0) / max(ev[1], 1e-12)))
    evxy = np.sort(np.linalg.eigvalsh(np.cov((P[:, :2] - P[:, :2].mean(0)).T)))
    spread = float(2 * math.sqrt(max(evxy[0], 0)))
    ng = None
    if groups is not None:
        g, c = np.unique(np.asarray(groups), return_counts=True)
        ng = int((c >= 4).sum())
    # 4 자유도에서 yaw 를 묶는 것은 수평으로 퍼진 점이다 — 한 덩어리(포스터 한 장)나 한 줄(벽 하나)이면
    # 그 둘레로 돌린 해가 모두 비슷하게 맞는다(실측 2026-11-30). 그래서 수평 퍼짐은 반드시 넉넉해야 한다.
    ok = spread >= min_spread_m and planarity >= min_planarity and (ng is None or ng >= min_groups)
    return {"ok": bool(ok), "planarity": round(planarity, 4), "spread_xy_m": round(spread, 3), "n_groups": ng}


# ---------------------------------------------------------------- PnP (재위치)
def pnp(pts3d, pts2d, K, dist=None, reproj_px=4.0, iters=2000, min_inliers=15, confidence=0.999):
    """지도 좌표 3D (N,3) ↔ 영상 2D (N,2) → 카메라 자세.

    반환 dict: ok, T_map_cam (4×4, 카메라 → 지도), n_inliers, inlier_ratio, reproj_median_px, inliers(bool).
    ok 는 인라이어 ≥ min_inliers 일 때만 참."""
    P = np.asarray(pts3d, np.float64).reshape(-1, 3)
    p = np.asarray(pts2d, np.float64).reshape(-1, 2)
    n = len(P)
    res = {"ok": False, "n": n, "n_inliers": 0, "inlier_ratio": 0.0, "T_map_cam": None,
           "reproj_median_px": None, "inliers": np.zeros(n, bool)}
    if n < 6:
        return res
    K = np.asarray(K, np.float64)
    D = None if dist is None else np.asarray(dist, np.float64)
    try:
        ok, rvec, tvec, idx = cv2.solvePnPRansac(P, p, K, D, iterationsCount=int(iters),
                                                 reprojectionError=float(reproj_px), confidence=confidence,
                                                 flags=cv2.SOLVEPNP_SQPNP)
    except cv2.error:
        return res
    if not ok or idx is None or len(idx) < 4:
        return res
    idx = idx.reshape(-1)
    try:
        rvec, tvec = cv2.solvePnPRefineLM(P[idx], p[idx], K, D, rvec, tvec)
    except cv2.error:
        pass
    proj, _ = cv2.projectPoints(P, rvec, tvec, K, D)
    err = np.linalg.norm(proj.reshape(-1, 2) - p, axis=1)
    Rc, _ = cv2.Rodrigues(rvec)
    zc = (P @ Rc.T + tvec.reshape(1, 3))[:, 2]
    inl = (err < reproj_px) & (zc > 0)
    T_cam_map = np.eye(4)
    T_cam_map[:3, :3] = Rc
    T_cam_map[:3, 3] = tvec.reshape(3)
    res.update(T_map_cam=np.linalg.inv(T_cam_map), inliers=inl, n_inliers=int(inl.sum()),
               inlier_ratio=round(float(inl.mean()), 4),
               reproj_median_px=round(float(np.median(err[inl])), 3) if inl.any() else None)
    res["ok"] = res["n_inliers"] >= int(min_inliers)
    return res


def R_map_cam_planar(yaw, pitch):
    """바닥에 선 로봇 카메라 (roll 0): map(z 위)에서 yaw(정면 방향, rad) · pitch(위 +, rad) → R_map_cam (광학 축)."""
    c, s = math.cos(yaw), math.sin(yaw)
    base = np.array([[s, 0.0, c], [-c, 0.0, s], [0.0, -1.0, 0.0]])      # 열 = 광학 x(오른쪽) · y(아래) · z(앞)
    cp, sp = math.cos(pitch), math.sin(pitch)
    rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])                # 광학 x 축 회전, pitch>0 이면 위를 본다
    return base @ rx


def pnp_planar_multi(pts3d, pts2d, K, T_init, cam_height_m, slides=(0.0, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0), **kw):
    """pnp_planar 를 여러 초기값으로 — 6 자유도 PnP 가 먼 벽을 볼 때 높이 · pitch 를 맞바꿔(bas-relief) 위치가
    시선 방향으로 밀린 경우가 많아, 시선 방향으로 앞뒤로 민 초기값과 pitch 0 초기값을 모두 돌려 인라이어 최다를 고른다."""
    T0 = np.asarray(T_init, np.float64)
    fwd = T0[:3, :3] @ np.array([0, 0, 1.0])
    yaw = math.atan2(fwd[1], fwd[0])
    best = None
    for sl in slides:
        for pitch0 in (0.0, None):
            T = np.eye(4)
            T[:3, :3] = R_map_cam_planar(yaw, 0.0) if pitch0 == 0.0 else T0[:3, :3]
            T[:3, 3] = [T0[0, 3] + sl * math.cos(yaw), T0[1, 3] + sl * math.sin(yaw), cam_height_m]
            r = pnp_planar(pts3d, pts2d, K, T, cam_height_m, **kw)
            key = (r["n_inliers"], -(r["reproj_median_px"] or 1e9))
            if best is None or key > best[0]:
                best = (key, r)
    return best[1]


def pnp_planar(pts3d, pts2d, K, T_init, cam_height_m, dist=None, reproj_px=4.0, free_pitch=True, iters=30,
               huber_px=3.0, min_inliers=15):
    """로봇 카메라는 바닥 위 일정 높이 · roll 0 라는 사전지식으로 PnP 자세를 3~4 자유도(x, y, yaw[, pitch])로 다시 맞춘다.

    먼 벽 위 점만 보일 때 6 자유도 PnP 는 '시선 방향으로 미끄러짐'(앞뒤 · 높이가 같이 흔들림)이 크다 — 높이를
    고정하면 그 축이 묶인다. map 은 z 위 · 바닥 z=0 (geometry 와 같다). T_init 은 pnp() 의 T_map_cam.
    가우스-뉴턴 + Huber 가중(수치 미분). 반환은 pnp() 와 같은 꼴 + params."""
    P = np.asarray(pts3d, np.float64).reshape(-1, 3)
    p = np.asarray(pts2d, np.float64).reshape(-1, 2)
    K = np.asarray(K, np.float64)
    D = None if dist is None else np.asarray(dist, np.float64)
    T0 = np.asarray(T_init, np.float64)
    fwd = T0[:3, :3] @ np.array([0, 0, 1.0])
    x = np.array([T0[0, 3], T0[1, 3], math.atan2(fwd[1], fwd[0]),
                  math.asin(float(np.clip(fwd[2], -1, 1))) if free_pitch else 0.0])
    h = float(cam_height_m)
    n_par = 4 if free_pitch else 3

    def resid(q):
        R = R_map_cam_planar(q[2], q[3] if free_pitch else 0.0)
        C = np.array([q[0], q[1], h])
        pc = (P - C) @ R                                  # = R^T (P - C)
        z = np.maximum(pc[:, 2], 1e-3)
        if D is None:
            uv = np.stack([K[0, 0] * pc[:, 0] / z + K[0, 2], K[1, 1] * pc[:, 1] / z + K[1, 2]], 1)
        else:
            uv = cv2.projectPoints(pc.reshape(-1, 1, 3), np.zeros(3), np.zeros(3), K, D)[0].reshape(-1, 2)
        r = uv - p
        r[pc[:, 2] <= 1e-3] = 1e3
        return r

    for _ in range(int(iters)):
        r = resid(x)
        e = np.linalg.norm(r, axis=1)
        w = np.where(e <= huber_px, 1.0, huber_px / np.maximum(e, 1e-9))
        w = np.where(e > 50 * reproj_px, 0.0, w)
        J = np.zeros((len(P) * 2, n_par))
        for j in range(n_par):
            dx = np.zeros(4)
            dx[j] = 1e-4 if j >= 2 else 1e-3
            J[:, j] = ((resid(x + dx) - r) / dx[j]).reshape(-1)
        W = np.repeat(w, 2)
        A = J.T @ (J * W[:, None]) + 1e-6 * np.eye(n_par)
        b = J.T @ (W * r.reshape(-1))
        step = np.linalg.solve(A, -b)
        x[:n_par] += step
        if np.abs(step).max() < 1e-6:
            break
    r = resid(x)
    e = np.linalg.norm(r, axis=1)
    inl = e < reproj_px
    T = np.eye(4)
    T[:3, :3] = R_map_cam_planar(x[2], x[3] if free_pitch else 0.0)
    T[:3, 3] = [x[0], x[1], h]
    out = {"ok": int(inl.sum()) >= int(min_inliers), "n": len(P), "n_inliers": int(inl.sum()),
           "inlier_ratio": round(float(inl.mean()), 4) if len(P) else 0.0, "T_map_cam": T, "inliers": inl,
           "reproj_median_px": round(float(np.median(e[inl])), 3) if inl.any() else None,
           "params": {"x": float(x[0]), "y": float(x[1]), "yaw_deg": math.degrees(x[2]),
                      "pitch_deg": math.degrees(x[3]) if free_pitch else 0.0, "height_m": h}}
    return out


# ---------------------------------------------------------------- 어안 → 원근 (가정 모델)
def fisheye_maps(src_wh, f_fish, center, out_wh=(480, 480), fov_out_deg=100.0, R=None):
    """등거리 어안(r = f_fish·θ) 가정으로 원근 장을 뽑을 remap 표 (map_x, map_y) 와 원근 K.

    Go1 머리 카메라처럼 보정값을 모를 때 쓰는 가정이다 — f_fish 는 실측이 아니라 원 반지름 / (화각/2) 어림."""
    Wo, Ho = out_wh
    f = 0.5 * Wo / math.tan(math.radians(fov_out_deg) / 2)
    K = np.array([[f, 0, Wo / 2.0], [0, f, Ho / 2.0], [0, 0, 1]], np.float64)
    vv, uu = np.mgrid[0:Ho, 0:Wo].astype(np.float64)
    x = (uu + 0.5 - Wo / 2.0) / f
    y = (vv + 0.5 - Ho / 2.0) / f
    d = np.stack([x, y, np.ones_like(x)], -1)
    if R is not None:
        d = d @ np.asarray(R, np.float64).T
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    theta = np.arccos(np.clip(d[..., 2], -1, 1))
    phi = np.arctan2(d[..., 1], d[..., 0])
    r = f_fish * theta
    mx = (center[0] + r * np.cos(phi)).astype(np.float32)
    my = (center[1] + r * np.sin(phi)).astype(np.float32)
    return mx, my, K


def fisheye_to_pinhole(img, f_fish, center=None, out_wh=(480, 480), fov_out_deg=100.0, maps=None):
    h, w = img.shape[:2]
    if maps is None:
        maps = fisheye_maps((w, h), f_fish, center or (w / 2.0, h / 2.0), out_wh, fov_out_deg)
    mx, my, K = maps
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT), K


def now_ms():
    return time.perf_counter() * 1000.0
