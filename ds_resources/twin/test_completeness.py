"""배경 완성도 지표 (completeness.measure) 와 확정 제안 (Proposer)"""
import json

import numpy as np

from ds_resources.twin import completeness as C
from ds_resources.twin import occupancy as O


def _grid(hole=False, box=False):
    """4 × 3 m 바닥, 0.1 m 칸. hole: 가운데 2 × 1 m 모름, box: (3.0~3.5, 2.0~2.5) 막힘"""
    occ = np.full((30, 40), O.FREE, np.uint8)
    if hole:
        occ[10:20, 10:30] = O.UNKNOWN
    if box:
        occ[20:25, 30:35] = O.OCC
    return {"occ": occ, "res": 0.1, "origin": [0.0, 0.0]}


def test_measure_occ():
    m = C.measure(occ_grid=_grid())
    assert m["unknown_in_hull_ratio"] == 0.0 and abs(m["known_m2"] - 12.0) < 1e-6
    m = C.measure(occ_grid=_grid(hole=True, box=True))
    assert abs(m["unknown_in_hull_ratio"] - 200 / 1200) < 0.01
    assert abs(m["occ_m2"] - 0.25) < 1e-6 and abs(m["free_m2"] - (12.0 - 2.0 - 0.25)) < 1e-6
    assert any(r.startswith("사각지대 17%") for r in m["missing"])
    json.dumps(m)                                        # JSON 으로 쓸 수 있다


def test_hull_l_shape():
    """L 자 바닥 — 껍질 안 오목한 곳이 모름으로 잡힌다"""
    occ = np.full((40, 40), O.UNKNOWN, np.uint8)
    occ[:10, :] = O.FREE
    occ[:, :10] = O.FREE
    m = C.measure(occ_grid={"occ": occ, "res": 0.1, "origin": [0.0, 0.0]})
    assert 0.3 < m["unknown_in_hull_ratio"] < 0.5
    empty = C.measure(occ_grid={"occ": np.full((5, 5), O.UNKNOWN, np.uint8), "res": 0.1, "origin": [0, 0]})
    assert "바닥 지도 없음" in empty["missing"] and empty["score"] == 0.0


def test_coverage_and_grades():
    msg = {"kind": "coverage", "cell_m": 1.0, "x0": 0.0, "y0": 0.0, "nx": 4, "ny": 1,
           "known": [1, 1, 1, 0], "counts": [1, 1, 0, 0], "room": [1, 1, 1, 1], "occupied": [0, 0, 0, 0]}
    m = C.measure(coverage=msg)
    assert abs(m["seen_ratio"] - 2 / 3) < 1e-3 and abs(m["blind_ratio"] - 0.5) < 1e-3
    assert "grades" not in m
    T = np.eye(4)
    T[2, 3] = 1.4                                        # 360 카메라 (0, 0, 1.4)
    views = [{"source": "cam360", "kind": "pano", "T": T.tolist()}]
    m = C.measure(coverage=msg, views=views, fixed={"cam360"})
    g = m["grades"]
    assert abs(sum(g.values()) - 1.0) < 1e-3 and g["blind"] == 0.5
    assert g["good"] > 0                                 # 0.5 m 칸 — 오차 2 cm
    assert abs(m["parts"]["seen"] - (g["good"] + g["fair"])) < 1e-3


def test_layers():
    B1 = np.zeros((10, 10), np.float32)
    B1[:5] = 2.0
    B2 = np.full((4, 4), 3.0, np.float32)
    B2[0, 0] = np.nan

    class L:
        B = B2
    m = C.measure(layers=[{"shape": (10, 10), "B": B1, "C": None}, L()])
    assert abs(m["layer_known_ratio"] - (0.5 + 15 / 16) / 2) < 1e-4
    assert any("배경 층" in r for r in m["missing"])
    m2 = C.measure(layers={"cam360": {"views": [{"B": B1}, None, L()], "angles": None}})   # mapstore 꼴
    assert m2["layer_known_ratio"] == m["layer_known_ratio"]


def test_change_and_sig():
    a = C.measure(occ_grid=_grid(), voxels=1000)
    assert "change_ratio" not in a and "stable" not in a["parts"]
    b = C.measure(occ_grid=_grid(box=True), voxels=1010, prev=a)
    assert abs(b["change_ratio"] - 0.01) < 1e-6
    assert 0 < b["occ_change_ratio"] < 0.1               # 0.5 m 덩어리 1개(48개 중) 바뀜
    assert b["change"] == b["occ_change_ratio"]          # 안정성은 배치 변화로 (복셀 수는 잡음으로 는다)
    c = C.measure(occ_grid=_grid(box=True), voxels=1010, prev=b)
    assert c["change"] == 0.0 and c["parts"]["stable"] == 1.0
    g = _grid()                                          # 다른 원점 · 크기 격자도 지도 좌표로 겹쳐 비교
    g2 = {"occ": np.full((40, 50), O.UNKNOWN, np.uint8), "res": 0.1, "origin": [-0.5, -0.5]}
    g2["occ"][5:35, 5:45] = g["occ"]
    assert C.sig_change(C.occ_signature(g), C.occ_signature(g2)) == 0.0
    assert len(json.dumps(c)) < 2000


def test_score_weights():
    full = C.measure(occ_grid=_grid(), layers=[{"B": np.ones((4, 4))}])
    assert full["score"] == 1.0 and full["missing"] == []
    half = C.measure(occ_grid=_grid(), layers=[{"B": np.zeros((4, 4))}])
    assert abs(half["score"] - C.W_HULL / (C.W_HULL + C.W_LAYER)) < 1e-4


def _m(score, change, voxels=1000, sig=None):
    return {"score": score, "change": change, "voxels": voxels, "missing": [], "occ_sig": sig}


def test_proposer():
    p = C.Proposer(min_score=0.7, stable_n=3, max_change=0.02, min_interval_s=600)
    assert p.feed(_m(0.9, None), 0) is None              # 처음 (prev 없음)
    assert p.feed(_m(0.9, 0.01), 10) is None
    assert p.feed(_m(0.9, 0.01), 20) is None
    r = p.feed(_m(0.9, 0.01), 30)
    assert r and r["metrics"]["score"] == 0.9 and "완성도 90%" in r["reason"][0]
    assert p.feed(_m(0.9, 0.01), 40) is None             # min_interval 안
    assert p.feed(_m(0.9, 0.01), 700) is not None        # 간격 뒤 다시
    p2 = C.Proposer(stable_n=2, min_interval_s=0)
    assert p2.feed(_m(0.5, 0.0), 0) is None and p2.feed(_m(0.5, 0.0), 1) is None   # 점수 모자람
    assert p2.feed(_m(0.9, 0.05), 2) is None             # 크게 바뀜 → 다시 셈
    assert p2.feed(_m(0.9, 0.0), 3) is None
    assert p2.feed(_m(0.9, 0.0), 4) is not None


def test_proposer_confirmed_same():
    sig = C.occ_signature(_grid())
    p = C.Proposer(stable_n=1, min_interval_s=0)
    conf = _m(0.9, 0.0, 1000, sig)
    assert p.feed(_m(0.9, 0.0, 1005, sig), 0, confirmed=conf) is None          # 확정 판과 거의 같다
    assert p.feed(_m(0.9, 0.0, 1100, sig), 1, confirmed=conf) is None          # 복셀만 10% (잡음) — 배치 그대로
    assert p.feed(_m(0.9, 0.0, 1100, None), 1, confirmed=_m(0.9, 0.0, 1000, None)) is not None   # 요약 없으면 복셀 수
    sig2 = C.occ_signature(_grid(hole=True))
    assert p.feed(_m(0.9, 0.0, 1000, sig2), 2, confirmed=conf) is not None     # 칸이 바뀜


def test_proposer_plateau():
    """점수가 문턱 아래여도 오래 그대로면 「더 채워지지 않음」 제안 (사람이 판단)"""
    p = C.Proposer(min_score=0.7, stable_n=3, min_interval_s=0, plateau_n=4)
    outs = [p.feed(_m(0.5, 0.0), t) for t in range(4)]
    assert outs[:3] == [None, None, None] and outs[3]["plateau"] and "더 채워지지 않음" in outs[3]["reason"][0]
    q = C.Proposer(min_score=0.7, stable_n=3, min_interval_s=0, plateau_n=4)
    assert all(q.feed(_m(0.3 + 0.05 * t, 0.0), t) is None for t in range(5))     # 아직 오르는 중
    assert C.Proposer(plateau_n=0, stable_n=1, min_interval_s=0).feed(_m(0.5, 0.0), 0) is None
    assert C.Proposer(stable_n=1, min_interval_s=0).feed(_m(0.9, 0.0), 0)["plateau"] is False
