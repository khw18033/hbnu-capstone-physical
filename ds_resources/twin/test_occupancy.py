"""2D 갈 수 있는 바닥 격자 (occupancy.grid · to_ros/from_ros · traversable)"""
import numpy as np

from ds_resources.twin import occupancy as O


def _room(step=0.04):
    """바닥 0~4 × 0~3 m, 둘레 벽 (높이 0.2~2.5 — 1.8 위는 버려져야), 상자 (1.5~2.0, 1.0~1.5, 높이 0.6), 천장 z=2.6"""
    xs, ys = np.meshgrid(np.arange(0.0, 4.0, step), np.arange(0.0, 3.0, step))
    floor = np.stack([xs.ravel(), ys.ravel(), np.random.default_rng(0).normal(0, 0.02, xs.size)], 1)
    ceil = floor.copy()
    ceil[:, 2] = 2.6
    zs = np.arange(0.2, 2.5, 0.1)
    walls = []
    for x in np.arange(0.0, 4.0, step):
        for yw in (0.0, 2.98):
            walls.append(np.stack([np.full(zs.size, x), np.full(zs.size, yw), zs], 1))
    for y in np.arange(0.0, 3.0, step):
        for xw in (0.0, 3.98):
            walls.append(np.stack([np.full(zs.size, xw), np.full(zs.size, y), zs], 1))
    bx, by, bz = np.meshgrid(np.arange(1.5, 2.0, step), np.arange(1.0, 1.5, step), np.arange(0.2, 0.61, 0.1))
    box = np.stack([bx.ravel(), by.ravel(), bz.ravel()], 1)
    return np.concatenate([floor, ceil, *walls, box])


def test_room_classes():
    g = O.grid(_room(), cell=0.1, bounds=(-1.0, -1.0, 5.0, 4.0))
    occ = g["occ"]
    assert occ.shape == (50, 60)
    at = lambda x, y: occ[O.cell_of(g, x, y)]
    assert at(2.0, 2.5) == O.FREE and at(0.5, 0.5) == O.FREE
    assert at(1.75, 1.25) == O.OCC                      # 상자
    assert at(0.02, 1.5) == O.OCC and at(2.0, 2.99) == O.OCC   # 벽
    assert at(-0.5, -0.5) == O.UNKNOWN and at(4.6, 3.6) == O.UNKNOWN
    h = g["height_max"][O.cell_of(g, 1.75, 1.25)]
    assert abs(h - 0.6) < 1e-5                          # 상자 꼭대기
    assert g["height_max"][O.cell_of(g, 0.02, 1.5)] <= 1.8   # 벽 위쪽 · 천장은 버림
    assert np.isnan(g["height_max"][O.cell_of(g, 2.5, 2.5)])
    s = O.stats(g)
    assert 9.0 < s["free_m2"] < 12.0 and s["bounds"] == [-1.0, -1.0, 5.0, 4.0]


def test_ceiling_only_is_unknown():
    P = np.array([[1.0, 1.0, 2.5], [1.0, 1.0, 2.6]])
    g = O.grid(P, cell=0.1, bounds=(0, 0, 2, 2))
    assert (g["occ"] == O.UNKNOWN).all()


def test_fill_one_cell_hole():
    xs, ys = np.meshgrid(np.arange(0.05, 1.0, 0.1), np.arange(0.05, 1.0, 0.1))
    P = np.stack([xs.ravel(), ys.ravel(), np.zeros(xs.size)], 1)
    P = P[~((np.abs(P[:, 0] - 0.45) < 1e-6) & (np.abs(P[:, 1] - 0.45) < 1e-6))]
    g = O.grid(P, cell=0.1, bounds=(0, 0, 1, 1))
    assert g["occ"][4, 4] == O.FREE
    g = O.grid(P, cell=0.1, bounds=(0, 0, 1, 1), fill_holes=False)
    assert g["occ"][4, 4] == O.UNKNOWN


def test_ros_round_trip():
    g = O.grid(_room(), cell=0.05)
    pgm, yaml = O.to_ros(g, "occupancy")
    assert pgm.startswith(b"P5\n") and "image: occupancy.pgm" in yaml and "negate: 0" in yaml
    h = O.from_ros(pgm, yaml)
    assert np.array_equal(h["occ"], g["occ"])
    assert h["res"] == g["res"] and h["origin"] == g["origin"]
    vals = set(np.unique(np.frombuffer(pgm[-g["occ"].size:], np.uint8)).tolist())
    assert vals <= {O.ROS_FREE, O.ROS_OCC, O.ROS_UNKNOWN}


def test_ros_orientation():
    """(x, y) 한 점 → ROS 영상 화소 (행 0 = 가장 큰 y) 와 되읽은 칸이 맞나"""
    P = np.array([[0.32, 0.17, 0.5], [0.32, 0.17, 0.6]])   # 장애물 한 칸
    g = O.grid(P, cell=0.1, bounds=(-0.5, -1.0, 1.0, 1.0))
    assert g["origin"] == [-0.5, -1.0] and g["occ"].shape == (20, 15)
    pgm, yaml = O.to_ros(g, "m")
    img = np.frombuffer(pgm[-300:], np.uint8).reshape(20, 15)
    col = int((0.32 + 0.5) / 0.1)                        # 8
    row = 20 - 1 - int((0.17 + 1.0) / 0.1)               # 영상 위가 최대 y → 8
    assert img[row, col] == O.ROS_OCC and (img == O.ROS_OCC).sum() == 1
    h = O.from_ros(pgm, yaml)
    assert h["occ"][O.cell_of(h, 0.32, 0.17)] == O.OCC


def test_from_ros_comment_header():
    pgm = b"P5\n# made by map_saver\n2 1\n255\n" + bytes([254, 0])
    yaml = "image: a.pgm\nresolution: 0.05\norigin: [1.0, 2.0, 0.0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n"
    h = O.from_ros(pgm, yaml)
    assert h["occ"].tolist() == [[O.FREE, O.OCC]] and h["origin"] == [1.0, 2.0]


def test_traversable_shrinks():
    g = O.grid(_room(), cell=0.05, bounds=(-1.0, -1.0, 5.0, 4.0))
    free = g["occ"] == O.FREE
    t0 = O.traversable(g, 0.0)
    t3 = O.traversable(g, 0.3)
    assert np.array_equal(t0, free)
    assert t3.sum() < free.sum() and not (t3 & ~free).any()
    assert t3[O.cell_of(g, 2.0, 2.4)]                    # 벽에서 0.58 m
    assert not t3[O.cell_of(g, 2.0, 2.8)]                # 벽에서 0.18 m
    assert not t3[O.cell_of(g, 1.75, 0.85)]              # 상자에서 0.15 m


def test_inflate():
    g0 = O.grid(_room(), cell=0.1, bounds=(-1.0, -1.0, 5.0, 4.0))
    g1 = O.grid(_room(), cell=0.1, bounds=(-1.0, -1.0, 5.0, 4.0), inflate_m=0.2)
    assert (g1["occ"] == O.OCC).sum() > (g0["occ"] == O.OCC).sum()
    assert g1["occ"][O.cell_of(g1, 1.75, 0.85)] == O.OCC


def _ray_room():
    """방 0~4 × 0~3 m 벽(0.2~1.5 m) + 방 밖 x 5.5~6 에도 바닥 점(벽 뒤), 방 안 바닥 점은 x 0.5~1.0 · 3.0~3.5 띠뿐,
    상자 (2.0~2.3, 0.5~0.8) — 카메라는 (0.75, 1.5)"""
    step = 0.04
    zs = np.arange(0.2, 1.5, 0.1)
    pts = []
    for x0, x1 in ((0.5, 1.0), (3.0, 3.5), (5.5, 6.0)):
        xs, ys = np.meshgrid(np.arange(x0, x1, step), np.arange(0.1, 2.9, step))
        pts.append(np.stack([xs.ravel(), ys.ravel(), np.zeros(xs.size)], 1))
    for x in np.arange(0.0, 4.0, step):
        for yw in (0.0, 2.98):
            pts.append(np.stack([np.full(zs.size, x), np.full(zs.size, yw), zs], 1))
    for y in np.arange(0.0, 3.0, step):
        for xw in (0.0, 3.98):
            pts.append(np.stack([np.full(zs.size, xw), np.full(zs.size, y), zs], 1))
    bx, by, bz = np.meshgrid(np.arange(2.0, 2.3, step), np.arange(0.5, 0.8, step), np.arange(0.2, 0.61, 0.1))
    pts.append(np.stack([bx.ravel(), by.ravel(), bz.ravel()], 1))
    return np.concatenate(pts)


def test_ray_fills_between_bands():
    P, B = _ray_room(), (-0.5, -0.5, 6.5, 3.5)
    g0 = O.grid(P, cell=0.1, bounds=B)
    g1 = O.grid(P, cell=0.1, bounds=B, origins=[(0.75, 1.5)])
    at0 = lambda x, y: g0["occ"][O.cell_of(g0, x, y)]
    at1 = lambda x, y: g1["occ"][O.cell_of(g1, x, y)]
    assert at0(2.0, 1.5) == O.UNKNOWN and at1(2.0, 1.5) == O.FREE        # 두 띠 사이
    assert g1["free_ray"][O.cell_of(g1, 2.0, 1.5)]
    assert at1(4.8, 1.5) == O.UNKNOWN                                     # 벽 뒤 — 더 먼 관측 점이 있어도 못 간다
    assert at1(5.7, 1.5) == O.FREE                                        # 벽 뒤 점 칸은 점 기준 빈곳 그대로
    assert at1(2.15, 0.65) == O.OCC                                       # 상자 그대로
    assert at1(2.6, 0.2) == O.UNKNOWN                                     # 상자 그림자 (카메라에서 상자 뒤)
    assert np.array_equal(g0["occ"] == O.OCC, g1["occ"] == O.OCC)         # 막힘 불변
    assert not (g1["free_ray"] & (g0["occ"] != O.UNKNOWN)).any()          # 새로 빈 칸은 원래 모름 칸만
    assert at1(-0.3, 1.5) == O.UNKNOWN                                    # 왼쪽 벽 밖
    s = O.stats(g1)
    assert s["free_m2"] > O.stats(g0)["free_m2"] + 4.0 and s["free_ray_m2"] > 4.0


def test_ray_limits():
    """관측된 가장 먼 칸 · ray_max_m 를 넘지 않는다, origins 없음 · 빈 목록은 지금과 같다"""
    xs, ys = np.meshgrid(np.arange(0.0, 6.0, 0.04), np.arange(-0.2, 0.2, 0.04))
    P = np.stack([xs.ravel(), ys.ravel(), np.zeros(xs.size)], 1)
    P = P[(P[:, 0] < 0.5) | (P[:, 0] > 5.5)]                              # 가까운 곳 · 5.5~6 m 만 바닥 점
    B = (-1.0, -1.0, 7.0, 1.0)
    g = O.grid(P, cell=0.1, bounds=B, origins=[(0.0, 0.0)], ray_max_m=3.0)
    assert g["occ"][O.cell_of(g, 2.5, 0.0)] == O.FREE
    assert g["occ"][O.cell_of(g, 3.5, 0.0)] == O.UNKNOWN                  # ray_max 너머
    assert g["occ"][O.cell_of(g, 0.0, 0.7)] == O.UNKNOWN                  # 관측이 없는 방향
    a = O.grid(P, cell=0.1, bounds=B)
    for b in (O.grid(P, cell=0.1, bounds=B, origins=[]), O.grid(P, cell=0.1, bounds=B, origins=None)):
        assert np.array_equal(a["occ"], b["occ"]) and not b["free_ray"].any()
    far = O.grid(P, cell=0.1, bounds=B, origins=[(100.0, 100.0), (np.nan, 0.0)])
    assert np.array_equal(a["occ"], far["occ"])
