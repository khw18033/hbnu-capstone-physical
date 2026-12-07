"""저장한 맵을 다시 불러올 때(--resume) 첫 고정 카메라가 옛 지도의 어디에 있나 — 옮겨졌나, 그대로인가, 못 찾았나.

방식은 multi.level_solve 와 같다 (바닥 먼저):
  1) 새 실행에서 자기 점으로 바닥을 다시 맞춘다 → T_level (rig → 바닥 z=0 · z 위, 수평 방향은 임의)
  2) 지금 장들과 저장된 키프레임을 특징점으로 짝짓고, 짝의 3D 점(지금은 바닥 좌표, 키프레임은 지도 좌표)으로
     수평 위치 · 방향(yaw)만 RANSAC 으로 푼다 (높이 · 기울기는 바닥이 정한다)
  3) 옛 T_map_rig 와 비교 — 수평 위치 < same_pos_m 이고 yaw < same_yaw_deg 면 "same"(옛 T 를 그대로 돌려준다),
     아니면 "moved"(새 T), 짝이 모자라거나 오차가 크면 "not_found"(다른 장소이거나 못 찾음 → 새 맵으로)
한 장의 답은 틀릴 수 있어(반복되는 장면 · 사람) Relocator 가 여러 번 모아 서로 맞는 것끼리의 가운데로 정한다
(multi.ExtraCamera 의 fixes · 중앙값과 같은 생각).

키프레임 입력 형식은 mapstore 가 저장하는 것과 같다: [(source, bgr, depth, K, T_rig_cam, T_map_rig), …]
"""
from __future__ import annotations

import math

import numpy as np

from ds_resources.twin import multi

SAME_POS_M = 0.10        # 이보다 덜 움직였으면 "안 옮겨짐"
SAME_YAW_DEG = 3.0
MIN_INLIERS = 25         # 한 번의 답으로 쳐 주는 최소 인라이어 (level_place 의 최소 6 보다 훨씬 엄하게 — 다른 장소 거르기)
MIN_INLIER_FRAC = 0.05   # 짝 가운데 인라이어 비율이 이보다 낮으면 우연으로 본다
MAX_RMSE_M = 0.12        # 인라이어 수평 오차(level_place 의 인라이어 문턱 0.15 m 안)


def keyframe_groups(keyframes):
    """[(source, bgr, depth, K, T_rig_cam, T_map_rig), …] → RobotLocalizer.set_keyframes 의 [(views, T_map_rig), …].
    같은 소스 · 같은 T_map_rig 인 연속 장을 한 무리로 묶는다"""
    groups = []
    for src, bgr, depth, K, T_rig_cam, T_map_rig in keyframes:
        T = np.asarray(T_map_rig, np.float64)
        view = (bgr, None if depth is None else np.asarray(depth, np.float32), np.asarray(K, np.float64),
                np.asarray(T_rig_cam, np.float64))
        if groups and groups[-1][0] == src and np.array_equal(groups[-1][2], T):
            groups[-1][1].append(view)
        else:
            groups.append([src, [view], T])
    return [(vs, T) for _src, vs, T in groups]


def make_localizer(keyframes, matcher=None):
    """키프레임 목록 → 키프레임을 실은 RobotLocalizer (로봇 없이 매칭만). matcher 를 안 주면 ALIKED+LightGlue
    (없으면 register.MatchUnavailable)"""
    from ds_resources.twin import localize as lz
    loc = lz.RobotLocalizer({}, publish=lambda m: None, log=lambda *a: None, matcher=matcher, fetch=None)
    if len(keyframes):                                  # 없으면 매칭 모델도 싣지 않는다
        loc.set_keyframes(keyframe_groups(keyframes))
    return loc


def level_pairs(loc, views, T_level):
    """지금 장들 ↔ 키프레임 특징점 짝 → (바닥 좌표 3D (N,3), 지도 좌표 3D (N,3)). multi.level_solve 의 짝 모으기와 같다"""
    from ds_resources.twin import register as rg
    with loc.lock:
        kfs = list(loc.kfs)
    A, B = [], []
    if not kfs:
        return np.zeros((0, 3)), np.zeros((0, 3))
    with loc.mlock:
        M = loc._matcher()
        for bgr, depth, K, T_rig_cam in views:
            if depth is None:
                continue
            f = M.extract(bgr)
            P, ok = rg.lift(M.keypoints(f), depth, K, None, max_rel_spread=0.05, dmin=0.3, dmax=6.0)
            Tl = np.asarray(T_level) @ np.asarray(T_rig_cam)
            Pl = P @ Tl[:3, :3].T + Tl[:3, 3]
            for kf in kfs:
                m, _sc = M.match_idx(f, kf["f"])
                if len(m) == 0:
                    continue
                good = ok[m[:, 0]] & kf["ok"][m[:, 1]]
                A.append(Pl[m[good, 0]])
                B.append(kf["P"][m[good, 1]])
    if not A:
        return np.zeros((0, 3)), np.zeros((0, 3))
    return np.concatenate(A), np.concatenate(B)


def pose_diff(T_new, T_old):
    """(수평 위치 차 m, yaw 차 도 (-180~180)). 둘 다 바닥 z=0 · z 위인 지도라 rig 회전 차는 거의 z 축 둘레뿐.
    높이(z)는 넣지 않는다 — 실행마다 바닥 정합이 정하는 값이라 안 옮겨도 흔들린다
    (2026-12-04 체육관 녹화, 같은 자리 몇 분 사이: 360 카메라 높이 1.28 ↔ 1.36 m → 3D 차가 0.10 m 문턱을 넘었다)"""
    T_new, T_old = np.asarray(T_new, float), np.asarray(T_old, float)
    dpos = float(np.linalg.norm(T_new[:2, 3] - T_old[:2, 3]))
    Rd = T_new[:3, :3] @ T_old[:3, :3].T
    dyaw = math.degrees(math.atan2(Rd[1, 0] - Rd[0, 1], Rd[0, 0] + Rd[1, 1]))
    return dpos, dyaw


def _result(status, T=None, inliers=0, rmse=None, dpos=None, dyaw=None, why="", **extra):
    out = {"status": status, "T_map_rig": None if T is None else np.asarray(T, np.float64),
           "inliers": int(inliers), "rmse_m": None if rmse is None else round(float(rmse), 4),
           "dpos_m": None if dpos is None else round(float(dpos), 4),
           "dyaw_deg": None if dyaw is None else round(float(dyaw), 2), "why": why}
    out.update(extra)
    return out


def classify(T_new, T_old, inliers, rmse, *, same_pos_m=SAME_POS_M, same_yaw_deg=SAME_YAW_DEG, **extra):
    """찾은 새 자세 → same(옛 T 그대로) / moved(새 T). 옛 T 가 없으면 moved(새 T)"""
    if T_old is None:
        return _result("moved", T_new, inliers, rmse, why="옛 자세 없음 — 찾은 자세를 쓴다", **extra)
    dpos, dyaw = pose_diff(T_new, T_old)
    extra.setdefault("dz_m", round(float(np.asarray(T_new)[2, 3] - np.asarray(T_old)[2, 3]), 4))
    if dpos < same_pos_m and abs(dyaw) < same_yaw_deg:
        return _result("same", np.asarray(T_old, np.float64).copy(), inliers, rmse, dpos, dyaw,
                       why="옛 자리와 %.2f m · %.1f° 차 — 안 옮겨짐" % (dpos, dyaw), **extra)
    return _result("moved", T_new, inliers, rmse, dpos, dyaw,
                   why="옛 자리에서 %.2f m · %.1f° 옮겨짐" % (dpos, dyaw), **extra)


def solve_pairs(A, B, T_level, *, min_inliers=MIN_INLIERS, min_frac=MIN_INLIER_FRAC, max_rmse_m=MAX_RMSE_M):
    """3D 짝 → (T_map_rig, 인라이어, rmse, 까닭 None) 또는 (None, 인라이어, rmse, 까닭)"""
    n = len(A)
    if n < multi.LEVEL_MIN_PAIRS:
        return None, 0, None, "짝 %d 개 — 너무 적다" % n
    res = multi.level_place(A, B)
    if res is None:
        return None, 0, None, "짝 %d 개에서 맞는 수평 자세 없음" % n
    yaw, t, n_in, rmse = res
    if n_in < min_inliers:
        return None, n_in, rmse, "인라이어 %d < %d" % (n_in, min_inliers)
    if n_in < min_frac * n:
        return None, n_in, rmse, "인라이어 비율 %.1f%% < %.0f%%" % (100.0 * n_in / n, 100 * min_frac)
    if rmse > max_rmse_m:
        return None, n_in, rmse, "수평 오차 %.2f m > %.2f m" % (rmse, max_rmse_m)
    T2 = np.eye(4)
    T2[:2, :2] = [[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]
    T2[:2, 3] = t
    return T2 @ np.asarray(T_level, np.float64), n_in, rmse, None


def relocate(loc_or_keyframes, views_now, T_level_now, T_map_rig_old=None, *, same_pos_m=SAME_POS_M,
             same_yaw_deg=SAME_YAW_DEG, min_inliers=MIN_INLIERS, min_frac=MIN_INLIER_FRAC,
             max_rmse_m=MAX_RMSE_M, matcher=None):
    """한 번 찾기. loc_or_keyframes: 키프레임을 실은 RobotLocalizer 또는 mapstore 키프레임 목록.
    views_now: localize.views_of(prov, frame). T_level_now: 지금 바닥 (runner.fit_floor 의 T_map_rig).
    → {"status": same|moved|not_found, "T_map_rig", "inliers", "rmse_m", "dpos_m", "dyaw_deg", "why", "pairs"}"""
    loc = loc_or_keyframes
    if not hasattr(loc, "kfs"):
        loc = make_localizer(loc_or_keyframes, matcher)
    if not loc.kfs:
        return _result("not_found", why="옛 맵에 쓸 키프레임 없음", pairs=0)
    if T_level_now is None:
        return _result("not_found", why="지금 바닥을 못 맞춤", pairs=0)
    A, B = level_pairs(loc, views_now, T_level_now)
    T, n_in, rmse, why = solve_pairs(A, B, T_level_now, min_inliers=min_inliers, min_frac=min_frac,
                                     max_rmse_m=max_rmse_m)
    if T is None:
        return _result("not_found", None, n_in, rmse, why=why, pairs=len(A))
    return classify(T, T_map_rig_old, n_in, rmse, same_pos_m=same_pos_m, same_yaw_deg=same_yaw_deg, pairs=len(A))


class Relocator:
    """여러 번 찾아 정한다. add(...) 마다 한 번 찾고, 정해지면 결과 dict, 아직이면 None.
    - 찾은 답(fix)이 need 개 모이고 그 가운데 need 개 이상이 중앙값에서 agree_m · agree_deg 안이면:
      맞는 답들의 위치 중앙값 · yaw 중앙값 자세로 same/moved 를 가른다 (same 이면 옛 T 그대로)
    - max_tries 번 해도 정하지 못하면 not_found"""

    def __init__(self, loc_or_keyframes, T_map_rig_old=None, *, need=3, max_tries=8, agree_m=0.3, agree_deg=5.0,
                 matcher=None, **kw):
        self.loc = loc_or_keyframes if hasattr(loc_or_keyframes, "kfs") else make_localizer(loc_or_keyframes,
                                                                                            matcher)
        self.T_old = None if T_map_rig_old is None else np.asarray(T_map_rig_old, np.float64)
        self.need, self.max_tries, self.agree_m, self.agree_deg = need, max_tries, agree_m, agree_deg
        self.kw = kw
        self.tries = []          # 매번 결과 dict
        self.result = None

    def add(self, views_now, T_level_now):
        if self.result is not None:
            return self.result
        r = relocate(self.loc, views_now, T_level_now, None, **self.kw)   # 같음/옮김은 모은 뒤 가른다
        self.tries.append(r)
        return self.add_result(None)

    def add_result(self, r):
        """이미 구한 한 번의 결과(시험 · 다른 경로)를 더한다. r=None 이면 방금 add 한 것으로 판정만"""
        if self.result is not None:
            return self.result
        if r is not None:
            self.tries.append(r)
        fixes = [t for t in self.tries if t["T_map_rig"] is not None]
        if len(fixes) >= self.need:
            pos = np.array([t["T_map_rig"][:3, 3] for t in fixes])
            ref = fixes[0]["T_map_rig"]
            yaws = np.array([pose_diff(t["T_map_rig"], ref)[1] for t in fixes])     # 첫 답에 대한 yaw (축 고르기 무관)
            mid = np.median(pos, axis=0)
            ymid = _circ_median(yaws)
            near = [t for t, p, y in zip(fixes, pos, yaws)
                    if np.linalg.norm(p - mid) <= self.agree_m and abs(_wrap(y - ymid)) <= self.agree_deg]
            if len(near) >= self.need:
                T = _median_pose(near)
                n_in = int(np.median([t["inliers"] for t in near]))
                rmse = float(np.median([t["rmse_m"] for t in near]))
                spread = float(max(np.linalg.norm(t["T_map_rig"][:3, 3] - T[:3, 3]) for t in near))
                kw = {k: v for k, v in self.kw.items() if k in ("same_pos_m", "same_yaw_deg")}
                self.result = classify(T, self.T_old, n_in, rmse, agreed=len(near), tries=len(self.tries),
                                       spread_m=round(spread, 3), **kw)
                return self.result
        if len(self.tries) >= self.max_tries:
            whys = [t["why"] for t in self.tries if t["T_map_rig"] is None]
            self.result = _result("not_found", why="%d 번 중 맞는 답 %d 개 — 서로 맞는 답이 %d 개 안 됨%s"
                                  % (len(self.tries), len(fixes), self.need,
                                     (" (마지막: %s)" % whys[-1]) if whys else ""),
                                  inliers=max([t["inliers"] for t in self.tries] or [0]), tries=len(self.tries))
            return self.result
        return None


def _wrap(d):
    return (d + 180.0) % 360.0 - 180.0


def _circ_median(deg):
    """각도의 가운데 — 원형 평균 둘레로 펼친 뒤 중앙값"""
    a = np.radians(deg)
    m = math.degrees(math.atan2(np.sin(a).mean(), np.cos(a).mean()))
    return _wrap(m + float(np.median([_wrap(d - m) for d in deg])))


def _median_pose(fixes):
    """맞는 답들 → 위치 중앙값 + yaw 중앙값 자세. 기울기(바닥)는 인라이어가 가장 많은 답의 것을 쓰고 yaw 만 바꾼다"""
    best = max(fixes, key=lambda t: t["inliers"])
    T = np.array(best["T_map_rig"], np.float64)
    dy = math.radians(_circ_median([pose_diff(t["T_map_rig"], T)[1] for t in fixes]))
    Rz = np.array([[math.cos(dy), -math.sin(dy), 0], [math.sin(dy), math.cos(dy), 0], [0, 0, 1.0]])
    T[:3, :3] = Rz @ T[:3, :3]
    T[:3, 3] = np.median([t["T_map_rig"][:3, 3] for t in fixes], axis=0)
    return T
