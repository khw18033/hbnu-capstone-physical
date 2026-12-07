"""2D 갈 수 있는 바닥 격자 (occupancy grid) — 지도 점 → 칸마다 빈곳 / 막힘 / 모름.

지도 틀: z 위, 바닥 z=0 (m). 점은 TwinMap.voxels() 의 xyz.
  - 바닥 띠(floor_band, 기본 ±8 cm) 점이 있는 칸 → 바닥 보임
  - 장애물 띠(obstacle_band, 기본 0.15~1.8 m) 점이 min_obstacle_pts 개 이상인 칸 → 막힘
    (0.15 m 아래는 바닥 깊이 잡음 — scene_objects.Z_MIN 과 같은 뜻. 1.8 m 위는 천장 · 높은 선반이라 로봇 통행과 무관해 버린다)
  - 막힘이 아니고 바닥 점이 min_floor_pts 개 이상 → 빈곳, 나머지 → 모름
  - 정리 한 번: 상하좌우 네 이웃이 모두 빈곳인 모름 칸(1칸 구멍)은 빈곳으로 메운다 (바닥 점이 성긴 곳)
  - 광선(origins 를 줄 때): 카메라(시점) 수평 자리에서 각도 칸마다 「가장 가까운 막힘 칸」·「관측된(바닥 · 장애물 점이 있는)
    가장 먼 칸」·ray_max_m 중 가장 짧은 거리까지를 보인 공간으로 보고, 그 안의 모름 칸을 빈곳으로 (free_ray).
    막힘 칸은 절대 빈곳으로 바꾸지 않는다. 칸은 각도 폭만큼 여러 각도 칸에 걸쳐 넣는다(먼 벽 사이로 새지 않게).

칸 값 (occ, uint8): FREE=0, OCC=100, UNKNOWN=255. occ[iy, ix] — 행 iy 가 y 증가 방향 (행 0 = 가장 작은 y),
칸 (ix, iy) 의 왼쪽 아래 모서리 = origin + (ix, iy) * res. ROS 영상으로 쓸 때만 위아래를 뒤집는다(영상 행 0 = 가장 큰 y).
numpy 만 쓴다.
"""
from __future__ import annotations

import re

import numpy as np

FREE, OCC, UNKNOWN = 0, 100, 255
ROS_FREE, ROS_OCC, ROS_UNKNOWN = 254, 0, 205   # map_server 화소 값 (negate 0)
OCC_THRESH, FREE_THRESH = 0.65, 0.196
FAR_BLOCK = 8                                  # 광선: 창 밖 관측을 묶는 칸 수 (한 변)
MAX_CELLS = 4000 * 4000                        # 격자 크기 상한 (잘못된 점 하나가 수 km 격자를 만들지 않게)


def _disk(r_cells):
    """반지름 r_cells 칸 원 안의 (dy, dx) 목록"""
    r = int(np.ceil(r_cells))
    dy, dx = np.mgrid[-r:r + 1, -r:r + 1]
    keep = dy * dy + dx * dx <= r_cells * r_cells + 1e-9
    return list(zip(dy[keep].tolist(), dx[keep].tolist()))


def _dilate(mask, r_cells):
    """bool 격자를 반지름 r_cells 칸 원으로 부풀림 (밀어 겹치기)"""
    if r_cells <= 0 or not mask.any():
        return mask.copy()
    H, W = mask.shape
    out = np.zeros_like(mask)
    for dy, dx in _disk(r_cells):
        if abs(dy) >= H or abs(dx) >= W:
            continue
        ys, yd = (slice(0, H - dy), slice(dy, H)) if dy >= 0 else (slice(-dy, H), slice(0, H + dy))
        xs, xd = (slice(0, W - dx), slice(dx, W)) if dx >= 0 else (slice(-dx, W), slice(0, W + dx))
        out[yd, xd] |= mask[ys, xs]
    return out


def _spans(theta, half, nb):
    """각도 theta ± half (라디안) 를 덮는 각도 칸 번호들 → (칸 번호, 원래 순번) — 0/2π 경계는 감아 돈다"""
    bw = 2.0 * np.pi / nb
    lo = np.floor((theta - half) / bw).astype(np.int64)
    hi = np.floor((theta + half) / bw).astype(np.int64)
    n = np.minimum(hi - lo + 1, nb)
    owner = np.repeat(np.arange(len(theta)), n)
    start = np.repeat(np.cumsum(n) - n, n)
    b = np.repeat(lo, n) + (np.arange(int(n.sum())) - start)
    return np.mod(b, nb), owner


def _ray_free(occ_m, seen_m, x0, y0, cell, origins, ray_max_m, ray_bins):
    """origins 에서 광선으로 보인 칸 (H,W) bool — 막힘 칸 · 그 너머는 들지 않는다"""
    H, W = occ_m.shape
    out = np.zeros((H, W), bool)
    nb = int(ray_bins)
    bw = 2.0 * np.pi / nb
    rc = int(np.ceil(ray_max_m / cell)) + 1
    f = FAR_BLOCK                                       # 창 밖 관측은 f×f 칸 덩어리로 성기게 (방향만 안다)
    Hf, Wf = -(-H // f), -(-W // f)
    pad = np.zeros((Hf * f, Wf * f), bool)
    pad[:H, :W] = seen_m
    by, bx = np.nonzero(pad.reshape(Hf, f, Wf, f).any(axis=(1, 3)))
    far_xy = np.stack([x0 + (bx + 0.5) * f * cell, y0 + (by + 0.5) * f * cell], 1)
    far_r = f * cell * 0.7072
    for ox, oy in origins:
        cx, cy = int(np.floor((ox - x0) / cell)), int(np.floor((oy - y0) / cell))
        ya, yb, xa, xb = max(0, cy - rc), min(H, cy + rc + 1), max(0, cx - rc), min(W, cx + rc + 1)
        if ya >= yb or xa >= xb:
            continue                                    # 격자에서 ray_max_m 넘게 떨어진 시점
        iy, ix = np.mgrid[ya:yb, xa:xb]
        dx = x0 + (ix + 0.5) * cell - ox
        dy = y0 + (iy + 0.5) * cell - oy
        dist = np.hypot(dx, dy)
        th = np.mod(np.arctan2(dy, dx), 2.0 * np.pi)
        half = np.arctan2(cell * 0.7072, np.maximum(dist, 1e-6))   # 칸 반 대각선이 보이는 각도
        lim_occ = np.full(nb, np.inf)
        lim_obs = np.zeros(nb)
        om = occ_m[ya:yb, xa:xb] & (dist <= ray_max_m + cell)
        if om.any():
            b, k = _spans(th[om], half[om], nb)
            np.minimum.at(lim_occ, b, dist[om][k] - cell * 0.5)    # 막힘 칸 앞면까지
        sm = seen_m[ya:yb, xa:xb]
        if sm.any():
            b, k = _spans(th[sm], half[sm], nb)
            np.maximum.at(lim_obs, b, dist[sm][k])
        if len(far_xy):                                 # 창 밖 관측(성긴 덩어리) — 그 방향은 ray_max_m 까지
            v = far_xy - (ox, oy)
            fd = np.hypot(v[:, 0], v[:, 1])
            fm = fd > ray_max_m
            if fm.any():
                fth = np.mod(np.arctan2(v[fm, 1], v[fm, 0]), 2.0 * np.pi)
                b, _ = _spans(fth, np.arctan2(far_r, fd[fm]), nb)
                lim_obs[b] = np.maximum(lim_obs[b], ray_max_m)
        lim = np.minimum(np.minimum(lim_occ, lim_obs), ray_max_m)
        bc = np.minimum((th / bw).astype(np.int64), nb - 1)
        out[ya:yb, xa:xb] |= dist < lim[bc]
    return out & ~occ_m


def grid(xyz, *, cell=0.05, floor_band=(-0.08, 0.08), obstacle_band=(0.15, 1.8), min_obstacle_pts=2,
         min_floor_pts=1, inflate_m=0.0, bounds=None, fill_holes=True, origins=None, ray_max_m=8.0, ray_bins=1440,
         max_origins=200):
    """지도 점 (N,3) → 격자 dict.

    bounds: (xmin, ymin, xmax, ymax) — 없으면 띠 안 점들의 xy 범위 + 한 칸 여유.
    inflate_m: 막힘 칸을 이만큼 부풀려 막힘으로 (지도 자체를 부풀림 — 로봇 반지름은 traversable 에서 따로).
    origins: [(x, y), …] 시점 수평 자리 (고정 카메라 T_map_rig 이동 · 로봇 궤적 점). 없으면 광선 없이 점 기준만.
             같은 칸 시점은 하나로, max_origins 개가 넘으면 고르게 솎는다.
    돌려줌: {"occ": (H,W) uint8, "res", "origin": [x0, y0], "height_max": (H,W) float32 (장애물 꼭대기 z, 없으면 nan),
            "floor_pts", "obst_pts": (H,W) int32 칸별 점 수, "free_ray": (H,W) bool 광선으로 새로 빈곳이 된 칸}
    """
    P = np.asarray(xyz, np.float64).reshape(-1, 3)
    P = P[np.isfinite(P).all(axis=1)]
    z = P[:, 2]
    fl = (z >= floor_band[0]) & (z <= floor_band[1])
    ob = (z >= obstacle_band[0]) & (z <= obstacle_band[1])
    use = fl | ob
    if bounds is None:
        if use.any():
            lo, hi = P[use, :2].min(axis=0) - cell, P[use, :2].max(axis=0) + cell
        else:
            lo, hi = np.zeros(2), np.full(2, cell)
    else:
        lo, hi = np.array(bounds[:2], np.float64), np.array(bounds[2:], np.float64)
    x0, y0 = np.floor(lo / cell) * cell                 # 칸 경계를 res 배수에 맞춘다 (판끼리 겹쳐 보기 쉽게)
    W = max(1, int(np.ceil((hi[0] - x0) / cell - 1e-9)))
    H = max(1, int(np.ceil((hi[1] - y0) / cell - 1e-9)))
    if W * H > MAX_CELLS:
        raise ValueError(f"격자가 너무 큼 {W}x{H} (cell={cell}) — bounds 를 주거나 칸을 키운다")

    def bins(m):
        ix = np.floor((P[m, 0] - x0) / cell).astype(np.int64)
        iy = np.floor((P[m, 1] - y0) / cell).astype(np.int64)
        k = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
        return iy[k] * W + ix[k], P[m, 2][k]

    fi, _ = bins(fl)
    oi, oz = bins(ob)
    floor_pts = np.bincount(fi, minlength=H * W).astype(np.int32).reshape(H, W)
    obst_pts = np.bincount(oi, minlength=H * W).astype(np.int32).reshape(H, W)
    hmax = np.full(H * W, -np.inf, np.float64)
    np.maximum.at(hmax, oi, oz)
    hmax = np.where(np.isfinite(hmax), hmax, np.nan).astype(np.float32).reshape(H, W)

    occ_m = obst_pts >= max(1, min_obstacle_pts)
    if inflate_m > 0:
        occ_m = _dilate(occ_m, inflate_m / cell)
    free_m = (floor_pts >= max(1, min_floor_pts)) & ~occ_m
    free_ray = np.zeros((H, W), bool)
    O = _origins(origins, x0, y0, cell, max_origins)
    if len(O):
        seen_m = (floor_pts > 0) | (obst_pts > 0)
        free_ray = _ray_free(occ_m, seen_m, x0, y0, cell, O, float(ray_max_m), ray_bins) & ~free_m
        free_m = free_m | free_ray
    if fill_holes and H >= 3 and W >= 3:                # 1칸 구멍 메우기: 네 이웃 모두 빈곳인 모름 칸
        unk = ~free_m & ~occ_m
        nb = np.zeros_like(free_m)
        nb[1:-1, 1:-1] = free_m[:-2, 1:-1] & free_m[2:, 1:-1] & free_m[1:-1, :-2] & free_m[1:-1, 2:]
        free_m = free_m | (unk & nb)
    occ = np.full((H, W), UNKNOWN, np.uint8)
    occ[free_m] = FREE
    occ[occ_m] = OCC
    return {"occ": occ, "res": float(cell), "origin": [float(x0), float(y0)], "height_max": hmax,
            "floor_pts": floor_pts, "obst_pts": obst_pts, "free_ray": free_ray}


def _origins(origins, x0, y0, cell, max_n):
    """시점 목록 → 유한한 (x, y) 배열, 같은 칸은 하나, max_n 개로 솎음"""
    if origins is None:
        return np.zeros((0, 2))
    O = np.atleast_2d(np.asarray(origins, np.float64))
    if O.size == 0 or O.shape[1] < 2:
        return np.zeros((0, 2))
    O = O[:, :2]
    O = O[np.isfinite(O).all(axis=1)]
    if not len(O):
        return O
    key = np.floor((O - [x0, y0]) / cell).astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    O = O[np.sort(first)]
    if max_n and len(O) > max_n:
        O = O[np.linspace(0, len(O) - 1, int(max_n)).round().astype(np.int64)]
    return O


def to_ros(g, name):
    """격자 → (pgm bytes, yaml 글) — ROS map_server 형식. yaml 의 image 는 f"{name}.pgm"."""
    occ = np.asarray(g["occ"])
    img = np.full(occ.shape, ROS_UNKNOWN, np.uint8)
    img[occ == FREE] = ROS_FREE
    img[occ == OCC] = ROS_OCC
    img = np.ascontiguousarray(img[::-1])               # 영상 행 0 = 가장 큰 y
    H, W = img.shape
    pgm = f"P5\n{W} {H}\n255\n".encode("ascii") + img.tobytes()
    x0, y0 = g["origin"]
    yaml = (f"image: {name}.pgm\n"
            f"resolution: {float(g['res'])!r}\n"
            f"origin: [{float(x0)!r}, {float(y0)!r}, 0.0]\n"
            f"negate: 0\n"
            f"occupied_thresh: {OCC_THRESH}\n"
            f"free_thresh: {FREE_THRESH}\n")
    return pgm, yaml


def _read_pgm(data):
    """P5 (8비트) PGM → (H,W) uint8. 머리의 # 주석도 건너뛴다."""
    toks, pos = [], 0
    while len(toks) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        start = pos
        while not data[pos:pos + 1].isspace():
            pos += 1
        toks.append(data[start:pos])
    if toks[0] != b"P5":
        raise ValueError("P5 PGM 만 읽는다")
    W, H, mx = int(toks[1]), int(toks[2]), int(toks[3])
    if mx > 255:
        raise ValueError("8비트 PGM 만 읽는다")
    pos += 1                                            # 머리 끝 공백 한 글자
    return np.frombuffer(data[pos:pos + W * H], np.uint8).reshape(H, W)


def _yaml_value(text, key):
    m = re.search(rf"^\s*{key}\s*:\s*(.+?)\s*$", text, re.M)
    return None if m is None else m.group(1)


def from_ros(pgm_bytes, yaml_text):
    """(pgm bytes, yaml 글) → 격자 dict (height_max 는 nan, 점 수는 0 — ROS 형식에 없다)."""
    img = _read_pgm(bytes(pgm_bytes))
    res = float(_yaml_value(yaml_text, "resolution"))
    org = [float(v) for v in _yaml_value(yaml_text, "origin").strip("[]").split(",")]
    neg = int(float(_yaml_value(yaml_text, "negate") or 0))
    ot = float(_yaml_value(yaml_text, "occupied_thresh") or OCC_THRESH)
    ft = float(_yaml_value(yaml_text, "free_thresh") or FREE_THRESH)
    p = img.astype(np.float64) / 255.0
    prob = p if neg else 1.0 - p                         # map_server 규칙: 어두울수록 막힘
    occ = np.full(img.shape, UNKNOWN, np.uint8)
    occ[prob < ft] = FREE
    occ[prob > ot] = OCC
    occ = np.ascontiguousarray(occ[::-1])               # 행 0 = 가장 작은 y 로
    H, W = occ.shape
    return {"occ": occ, "res": res, "origin": [org[0], org[1]],
            "height_max": np.full((H, W), np.nan, np.float32),
            "floor_pts": np.zeros((H, W), np.int32), "obst_pts": np.zeros((H, W), np.int32)}


def stats(g):
    """칸 넓이 합 (m²) 과 범위 [xmin, ymin, xmax, ymax]"""
    occ, r = np.asarray(g["occ"]), float(g["res"])
    a = r * r
    H, W = occ.shape
    x0, y0 = g["origin"]
    return {"free_m2": float((occ == FREE).sum() * a), "occupied_m2": float((occ == OCC).sum() * a),
            "unknown_m2": float((occ == UNKNOWN).sum() * a),
            "bounds": [float(x0), float(y0), float(x0 + W * r), float(y0 + H * r)],
            **({"free_ray_m2": float(np.asarray(g["free_ray"]).sum() * a)} if g.get("free_ray") is not None else {})}


def cell_of(g, x, y):
    """지도 (x, y) → (iy, ix) 칸 번호 (격자 밖이어도 그대로 돌려줌)"""
    r = float(g["res"])
    return int(np.floor((y - g["origin"][1]) / r)), int(np.floor((x - g["origin"][0]) / r))


def traversable(g, robot_radius_m):
    """로봇 가운데가 설 수 있는 칸 (H,W) bool — 빈곳이고 막힘 칸에서 반지름 안쪽이 아님.
    모름 칸은 갈 수 없다(가운데 기준). 반지름 안 모름 칸은 막지 않는다 — 보수적으로 하려면 호출 쪽에서 더한다."""
    occ = np.asarray(g["occ"])
    near = _dilate(occ == OCC, float(robot_radius_m) / float(g["res"]))
    return (occ == FREE) & ~near
