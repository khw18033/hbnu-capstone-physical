"""궤적 기록 — 합성 사람 · 로봇: 두 소스 합치기 · 번호 바뀜 잇기 · 건너뜀 · 익명 · 30일 삭제 · 통계"""
import json
import os
import time
from types import SimpleNamespace

import numpy as np

from ds_resources.twin import tracks as tk


def _walk(p0, p1, t0, dur, hz=5.0):
    n = int(dur * hz)
    return [(t0 + i / hz, np.asarray(p0) + (np.asarray(p1) - np.asarray(p0)) * i / max(n - 1, 1)) for i in range(n)]


def test_two_sources_and_id_switch_make_one_track(tmp_path):
    rng = np.random.default_rng(0)
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    walk = _walk((0, 0), (6, 0), 1000.0, 6.0)               # 1 m/s
    for i, (t, p) in enumerate(walk):
        rec.observe("cam360", 7 if i < 15 else 9, t, p + rng.normal(0, 0.05, 2), "person", 0.2)   # 중간에 번호 바뀜
        rec.observe("realsense", 3, t + 0.05, p + rng.normal(0, 0.05, 2), "person", 0.05)
    rec.close()
    rs = tk.load(tmp_path)
    assert len(rs) == 1, [r["tid"] for r in rs]
    r = rs[0]
    assert r["kind"] == "person" and set(r["sources"]) == {"cam360", "realsense"}
    assert abs(r["speed_med"] - 1.0) < 0.6 and r["pts"][0][1] < 0.3 and r["pts"][-1][1] > 5.6
    assert rec.counts["merged"] >= 2


def test_two_people_stay_apart_and_jump_splits(tmp_path):
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    for (t, a), (_, b) in zip(_walk((0, 0), (5, 0), 0.0, 5.0), _walk((0, 3), (5, 3), 0.0, 5.0)):
        rec.observe("c", 1, t, a, "person")
        rec.observe("c", 2, t, b, "person")
    for t, p in _walk((0, -5), (3, -5), 10.0, 6.0):
        rec.observe("c", 3, t, p if t < 13.0 else p + [8, 0], "person")      # 순간 8 m 건너뜀
    rec.close()
    rs = tk.load(tmp_path, kinds=["person"])
    ys = sorted(round(r["pts"][0][2]) for r in rs)
    assert ys[-2:] == [0, 3] and rec.counts["jump"] == 1
    assert any("jump" in r["flags"] for r in rs)


def test_robot_named_and_anonymous_people(tmp_path):
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    T0 = time.time()                                                       # 지금 시각 (1970 이면 30일 규칙에 지워진다)
    for t, p in _walk((0, 0), (3, 0), T0, 4.0):
        rec.observe("go1-001", "go1-001", t, p, "robot")
        rec.observe("c", 5, t, p + [0, 2], "person")
    rec.close()
    rec2 = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    for t, p in _walk((0, 0), (3, 0), T0 + 100.0, 4.0):
        rec2.observe("c", 5, t, p + [0, 2], "person")
    rec2.close()
    rs = tk.load(tmp_path)
    robots = [r for r in rs if r["kind"] == "robot"]
    people = [r for r in rs if r["kind"] == "person"]
    assert [r["tid"] for r in robots] == ["go1-001"]
    assert len(people) == 2 and people[0]["tid"] != people[1]["tid"]     # 실행마다 다른 번호
    files = os.listdir(tmp_path / "tracks")
    assert any(f.startswith("robots_") for f in files) and any(f.startswith("people_") for f in files)
    for r in people:                                                       # 위치 · 움직임만
        assert set(r) <= {"schema", "tid", "cls", "kind", "t0", "t1", "n", "pts", "len_m", "speed_med", "err_med",
                          "sources", "flags"}


def test_short_dropped_and_stats(tmp_path):
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    rec.observe("c", 1, 0.0, (0, 0), "person")
    rec.observe("c", 1, 0.5, (0.1, 0), "person")
    for t, p in _walk((0, 5), (0, 5.01), 10.0, 6.0):                      # 6 초 서 있음
        rec.observe("c", 2, t, p, "person")
    rec.close()
    assert rec.counts["short"] == 1 and rec.counts["tracks"] == 1
    s = json.load(open(tmp_path / "tracks" / "stats.json"))
    k = s["kinds"]["person"]
    assert k["tracks"] == 1 and sum(k["dwell"].values()) > 4.5 and k["speed_hist"][0] > 20
    assert sum(k["enter"].values()) == 1 and sum(k["hour"]) == 1
    rec2 = tk.TrackRecorder(tmp_path, log=lambda *a: None)                # 통계는 이어 쌓인다
    for t, p in _walk((0, 5), (0, 5.01), 50.0, 6.0):
        rec2.observe("c", 2, t, p, "person")
    rec2.close()
    assert json.load(open(tmp_path / "tracks" / "stats.json"))["kinds"]["person"]["tracks"] == 2


def test_purge_after_30_days(tmp_path):
    d = tmp_path / "tracks"
    d.mkdir()
    now = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, -1))
    for name in ("people_20261120_1000_abcdef.jsonl", "people_20261215_1000_abcdef.jsonl",
                 "robots_20261101_1000_abcdef.jsonl", "stats.json"):
        (d / name).write_text("{}\n")
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None, now=now)
    assert rec.counts["purged"] == 1
    assert sorted(os.listdir(d)) == ["people_20261215_1000_abcdef.jsonl", "robots_20261101_1000_abcdef.jsonl",
                                     "stats.json"]


def test_feeds(tmp_path):
    rec = tk.TrackRecorder(tmp_path, log=lambda *a: None)
    fd = tk.Feeds(rec, err_of=lambda s, xy: 0.3)
    from collections import deque
    lab = SimpleNamespace(trails={("cam360", 4): {"name": "person", "pts": deque([(1.0, [0, 0, 0]), (1.5, [0.5, 0, 0])])},
                                  ("cam360", 5): {"name": "chair", "pts": deque([(1.0, [3, 3, 0])])}})
    fd.labeler(lab)
    fd.labeler(lab)                                                        # 같은 점 두 번 안 넣음
    sc = SimpleNamespace(objs={1: {"id": 1, "alive": True, "state": "이동 물체", "cls": None, "t": 2.0, "xy": np.array([5.0, 5.0])},
                               2: {"id": 2, "alive": True, "state": "배경", "cls": None, "t": 2.0, "xy": np.array([9.0, 9.0])}})
    fd.scene(sc, "cam360")
    fd.robot_pose({"source": "go1-001", "ts_ms": 2000, "pose": {"xyz": [1, 1, 0]}})
    assert rec.counts["obs"] == 4
    assert {t["kind"] for t in rec.live.values()} == {"person", "object", "robot"}


def _big_stats(n=4000, seed=1):
    """칸 많은 합성 통계 (사람 · 물체 · 로봇)"""
    r = np.random.default_rng(seed)
    kinds = {}
    for kd, m in (("person", n), ("object", n // 10), ("robot", n // 2)):
        ix, iy = r.integers(-80, 80, m), r.integers(-60, 60, m)
        occ = {"%d,%d" % (a, b): round(float(s), 1) for a, b, s in zip(ix, iy, r.exponential(400, m))}
        dw = {c: round(v * 0.6, 1) for c, v in list(occ.items())[::2]}
        en = {"%d,%d" % (a, b): int(c) for a, b, c in zip(r.integers(-40, 40, 300), r.integers(-30, 30, 300),
                                                          r.integers(1, 30, 300))}
        hist = [0] * len(tk.SPEED_BINS)
        hist[3], hist[11], hist[12] = 10, 40, 30
        kinds[kd] = {"tracks": 500, "seconds": 123456.7, "len_m": 9876.5, "occupy": occ, "dwell": dw, "enter": en,
                     "exit": dict(list(en.items())[:100]), "speed_hist": hist, "hour": list(range(24))}
    return {"schema": "twin_track_stats/1", "heat_m": 0.25, "gate_m": 0.5, "kinds": kinds}


def test_stats_message_small_and_shaped():
    s = _big_stats()
    m = tk.stats_message(s, "lab", "m1")
    assert m["schema"] == "twin/1" and m["kind"] == "track_stats" and m["zone"] == "lab" and m["map_id"] == "m1"
    assert set(m["kinds"]) == {"person", "object", "robot"}
    n = sum(len(k["occupy"]) for k in m["kinds"].values())
    assert 1400 <= n <= 1500
    assert len(m["kinds"]["object"]["occupy"]) >= 100                     # 작은 종류도 몫
    size = len(json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode())
    assert size < 60_000, size
    p = m["kinds"]["person"]
    occ = p["occupy"]
    assert all(a[2] >= b[2] for a, b in zip(occ, occ[1:]))                # 큰 순
    assert all(abs((c[0] / 0.25) % 1 - 0.5) < 1e-6 for c in occ)          # 칸 중심 (m)
    assert len(p["gates"]) == tk.MSG_GATES and len(p["gates"][0]) == 4
    assert p["gates"][0][2] + p["gates"][0][3] >= p["gates"][-1][2] + p["gates"][-1][3]
    assert p["speed_med"] == 1.15 and p["hour"] == list(range(24)) and p["tracks"] == 500
    assert tk.stats_message({}, "z", "m")["kinds"] == {}
    small = tk.stats_message({"kinds": {"person": {"occupy": {"0,0": 5.0}}}}, "z", "m")
    assert small["kinds"]["person"]["occupy"] == [[0.125, 0.125, 5.0]] and small["kinds"]["person"]["speed_med"] == 0.0


def _map_with_tracks(root, zone="lab", mid="m1", saved=1000):
    md = root / zone / mid
    (md / "work").mkdir(parents=True)
    (md / "work" / "manifest.json").write_text(json.dumps({"saved_at_ms": saved}))
    occ = np.full((120, 160), 255, np.uint8)                              # 0.05 m, origin (-2, -1) → 8 × 6 m
    occ[10:110, 10:150] = 0
    occ[:, 0:4] = 100
    np.savez(md / "work" / "occupancy.npz", occ=occ, res=np.float32(0.05), origin=np.array([-2.0, -1.0]))
    rec = tk.TrackRecorder(md, log=lambda *a: None)
    T0 = time.time()
    for t, p in _walk((-1, 0), (4, 3), T0, 8.0):
        rec.observe("c", 1, t, p, "person")
    for t, p in _walk((2, 2), (2.01, 2), T0 + 20, 10.0):                  # 10 초 서 있음
        rec.observe("c", 2, t, p, "person")
    for t, p in _walk((0, 0), (5, 0), T0, 6.0):
        rec.observe("go1-001", "go1-001", t, p, "robot")
    rec.close()
    return md


def test_summary_cli_text_json_png(tmp_path):
    import io
    root = tmp_path / "maps"
    _map_with_tracks(root, mid="old", saved=500)
    _map_with_tracks(root, mid="m1", saved=2000)
    buf = io.StringIO()
    png = tmp_path / "out" / "heat.png"
    assert tk.main(["summary", "--maps-dir", str(root), "--png", str(png)], out=buf) == 0
    txt = buf.getvalue()
    assert "lab/m1" in txt and "[person] 궤적 2개" in txt and "[robot] 궤적 1개" in txt
    assert "사람 궤적 파일 1개" in txt and "오래 머문 곳" in txt and "드나드는 곳" in txt and "붐비는 시간" in txt
    import cv2
    img = cv2.imread(str(png))
    assert img is not None and img.shape[0] >= 120 and img.shape[1] >= 160
    assert (img.reshape(-1, 3) == (40, 40, 40)).all(axis=1).any()          # 바닥 격자 바탕 (막힘)
    buf = io.StringIO()
    assert tk.main(["summary", "--maps-dir", str(root), "--map", "old", "--json"], out=buf) == 0
    m = json.loads(buf.getvalue().splitlines()[0])
    assert m["kind"] == "track_stats" and m["map_id"] == "old" and m["kinds"]["person"]["tracks"] == 2
    assert tk.main(["summary", "--maps-dir", str(root), "--zone", "nope"], out=io.StringIO()) == 2
    p2 = tk.render_png(_big_stats(), str(tmp_path / "no_occ.png"))        # 바닥 격자 없이도
    assert p2 and cv2.imread(p2).shape[0] <= 2000
