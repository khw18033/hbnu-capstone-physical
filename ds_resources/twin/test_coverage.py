"""사각지대 칸 계산 (coverage.compute) 과 3D 창 그림 (viewer_coverage.log)"""
import time

import numpy as np

from ds_resources.twin import coverage as C, viewer_coverage as VC


def _floor(x0=-1.0, x1=5.0, y0=-2.0, y1=2.0, step=0.1):
    xs, ys = np.meshgrid(np.arange(x0, x1, step), np.arange(y0, y1, step))
    return np.stack([xs.ravel(), ys.ravel(), np.zeros(xs.size)], axis=1)


def _wall(x=2.0, y0=-2.0, y1=2.0, z0=0.2, z1=2.0, step=0.05):
    ys, zs = np.meshgrid(np.arange(y0, y1, step), np.arange(z0, z1, step))
    return np.stack([np.full(ys.size, x), ys.ravel(), zs.ravel()], axis=1)


def _T(o, R=None):
    T = np.eye(4)
    T[:3, 3] = o
    if R is not None:
        T[:3, :3] = R
    return T.tolist()


def _cell(msg, x, y):
    ix = int((x - msg["x0"]) / msg["cell_m"])
    iy = int((y - msg["y0"]) / msg["cell_m"])
    return iy * msg["nx"] + ix


def test_wall_hides_cells_behind_it_pano_sees_around():
    pts = np.concatenate([_floor(), _wall()])
    pano = {"source": "cam360", "kind": "pano", "T": _T([0, 0, 1.5]), "K": None, "width": 3840, "height": 1920}
    m = C.compute([pano], pts)
    assert m["kind"] == "coverage" and m["estimate"] is True and len(m["counts"]) == m["nx"] * m["ny"]
    assert m["known"][_cell(m, 1.0, 0.0)] == 1
    assert m["counts"][_cell(m, 1.0, 0.0)] == 1           # 벽 앞
    assert m["counts"][_cell(m, -0.8, 1.0)] == 1          # 뒤쪽도 (360)
    assert m["counts"][_cell(m, 4.0, 0.0)] == 0           # 벽 뒤 — 가림
    # 벽 너머 카메라를 하나 더 두면 벽 뒤가 보인다
    pano2 = dict(pano, source="b", T=_T([4.5, 0, 1.5]))
    m2 = C.compute([pano, pano2], pts)
    assert m2["counts"][_cell(m2, 4.0, 0.0)] == 1 and m2["counts"][_cell(m2, 3.0, 1.0)] >= 1


def test_pinhole_sees_only_inside_its_frustum():
    pts = _floor()
    # 카메라 축: z 앞 = 지도 +x, x 오른쪽 = 지도 -y, y 아래 = 지도 -z
    R = np.array([[0, 0, 1], [-1, 0, 0], [0, -1, 0]], float)
    K = [[320.0, 0, 320], [0, 320.0, 240], [0, 0, 1]]
    cam = {"source": "rs", "kind": "pinhole", "T": _T([0, 0, 1.0], R), "K": K, "width": 640, "height": 480}
    m = C.compute([cam], pts)
    assert m["counts"][_cell(m, 3.0, 0.0)] == 1           # 앞
    assert m["counts"][_cell(m, -0.8, 0.0)] == 0          # 뒤
    assert m["counts"][_cell(m, 1.0, 1.9)] == 0           # 옆 (시야각 밖)


def test_unknown_cells_and_empty_input():
    pts = np.concatenate([_floor(0, 1, 0, 1), [[3.0, 3.0, 1.0]]])
    m = C.compute([], pts)
    assert m["known"][_cell(m, 0.5, 0.5)] == 1 and m["known"][_cell(m, 2.5, 2.5)] == 0
    assert C.compute([], np.zeros((0, 3)))["nx"] == 0 and C.compute([], None)["counts"] == []


def test_speed_300k_points():
    rng = np.random.default_rng(0)
    floor = np.concatenate([rng.uniform([0, 0, 0], [12, 12, 0.1], (150000, 3))])
    walls = rng.uniform([0, 0, 0.2], [12, 12, 2.5], (150000, 3))
    views = [{"kind": "pano", "T": _T([2, 2, 1.5])}, {"kind": "pano", "T": _T([9, 9, 1.5])},
             {"kind": "pinhole", "T": _T([6, 1, 1.0], np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)),
              "K": [[320.0, 0, 320], [0, 320.0, 240], [0, 0, 1]], "width": 640, "height": 480}]
    t = time.time()
    m = C.compute(views, np.concatenate([floor, walls]))
    assert time.time() - t < 5.0 and m["nx"] * m["ny"] >= 2000


class FakeRR:
    def __init__(self):
        self.calls = []

    def log(self, path, x):
        self.calls.append((path, x))

    def Clear(self, recursive=False):
        return ("Clear", recursive)

    def Boxes3D(self, **kw):
        return ("Boxes3D", kw)

    def Points3D(self, pts, **kw):
        return ("Points3D", pts, kw)


def test_viewer_coverage_colors_by_expected_error_not_count():
    """칸 색은 본 소스 수가 아니라 가장 잘 본 관측의 예상 오차로 — 360 카메라에서 멀면 보여도 사각지대에 가깝다"""
    cam = {"source": "cam360", "kind": "pano", "K": None,
           "T": [[1, 0, 0, 0.0], [0, 1, 0, 0.0], [0, 0, 1, 1.38], [0, 0, 0, 1]]}
    VC.SEEN.clear()
    msg = {"kind": "coverage", "cell_m": 1.0, "x0": 0.0, "y0": 0.0, "nx": 9, "ny": 1,
           "counts": [3, 3, 3, 3, 3, 3, 3, 3, 0], "known": [1, 1, 1, 1, 1, 1, 1, 1, 1]}
    cells = VC.classify(msg, views=[cam], fixed={"cam360"}, now=0.0)
    g = [c[1] for c in cells]
    assert g[0] == "good" and "fair" in g and g[7] == "poor" and g[8] == "poor"   # 0.5 m 믿음 · 7.5 m 비스듬 · 아무도 안 봄
    assert VC.err_pano(2.0, 1.38) < 0.12 and VC.err_pano(5.0, 1.38) > 0.2
    assert VC.err_depth_sensor(2.0) < 0.03 and VC.err_depth_sensor(5.0) < 0.1
    rr = FakeRR()
    VC.FIXED, VC.VIEWS = {"cam360"}, [cam]
    VC.log(rr, msg)
    boxes = dict(rr.calls)["map/coverage/cells"][1]
    assert len(boxes["centers"]) == 9 and boxes["colors"][0] == VC.COLORS["good"]
    assert "믿을 만함" in dict(rr.calls)["map/coverage/summary"][2]["labels"][0]
    rr2 = FakeRR()
    VC.log(rr2, {"nx": 0})
    assert rr2.calls == [("map/coverage", ("Clear", True))]


def test_robot_seen_cells_fade_back_to_blind():
    VC.SEEN.clear()
    robot = {"source": "ep-001", "kind": "pinhole", "K": [[300, 0, 320], [0, 300, 240], [0, 0, 1]], "width": 640,
             "height": 480, "T": [[0, 0, 1, 0.0], [-1, 0, 0, 0.0], [0, -1, 0, 0.2], [0, 0, 0, 1]]}   # 광축 → +x, 높이 0.2 m
    msg = {"kind": "coverage", "cell_m": 0.5, "x0": 0.5, "y0": -0.25, "nx": 1, "ny": 1, "counts": [1], "known": [1]}
    now = VC.classify(msg, views=[robot], fixed=set(), now=0.0)
    assert now[0][1] == "good" and now[0][3] == "ep-001"
    gone = dict(msg, counts=[0])                            # 로봇이 떠남 — 기억으로 잠시 남고 점점 나빠진다
    assert VC.classify(gone, views=[], fixed=set(), now=60.0)[0][1] in ("good", "fair")
    assert VC.classify(gone, views=[], fixed=set(), now=290.0)[0][1] == "poor"
    VC.SEEN.clear()


def test_depth_source_counts_cells_it_actually_saw_and_room_gaps_are_blind():
    """깊이 소스는 「실제로 바닥 점을 남긴 칸」을 본 칸으로 센다(기하 가림 검사가 틈 사이 바닥을 놓치지 않게).
    방 안인데 바닥 점도 물체 점도 없는 칸은 사각지대(정보가 필요한 곳), 물체만 있는 칸은 occupied"""
    import numpy as np
    from ds_resources.twin import coverage as cov
    xs, ys = np.meshgrid(np.arange(0.05, 2.0, 0.1), np.arange(0.05, 2.0, 0.1))
    floor = np.c_[xs.ravel(), ys.ravel(), np.zeros(xs.size)]
    floor = floor[~((floor[:, 0] > 1.0) & (floor[:, 1] > 1.0))]            # 한 귀퉁이는 아무도 못 봄
    desk = np.array([[0.3, 1.6, 0.75], [0.35, 1.65, 0.75]])
    floor = floor[~((floor[:, 0] < 0.5) & (floor[:, 1] > 1.5))]            # 책상 밑 바닥은 안 보임
    corner = np.array([[1.95, 1.95, 1.0]])                                  # 방 범위(껍질)를 만드는 벽 점
    pts = np.vstack([floor, desk, corner])
    src = np.zeros(len(pts), int)
    view = {"source": "cam360", "kind": "pano", "T": np.eye(4).tolist()}
    m = cov.compute([view], pts, cell_m=0.25, src=src, src_names=["cam360"])
    nx = m["nx"]
    known, counts, room, occ = (np.array(m[k]) for k in ("known", "counts", "room", "occupied"))
    assert (counts[known == 1] >= 1).all()                                  # 본 바닥은 모두 본 칸
    def at(x, y):
        return int((y - m["y0"]) / 0.25) * nx + int((x - m["x0"]) / 0.25)
    assert known[at(1.6, 1.6)] == 0 and room[at(1.6, 1.6)] == 1 and occ[at(1.6, 1.6)] == 0   # 사각지대
    assert occ[at(0.3, 1.6)] == 1                                            # 책상이 덮은 칸
    assert m["blind"] > 0
