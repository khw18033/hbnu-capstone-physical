"""맵 확정 흐름 — 제안 · 확정 · 거절 · CLI · resume confirmed · db15 명령 왕복 (GPU · 네트워크 없음)"""
import io
import json
import os
import subprocess
import sys
import uuid

import numpy as np
import pytest

from ds_resources.twin import mapconfirm as mc
from ds_resources.twin import mapstore, persist
from ds_resources.twin import occupancy as oc
from ds_resources.twin.core import TwinMap

REDIS_TEST = "redis://127.0.0.1:6380/15"
ZONE, MID = "zoneC", "zoneC-test"
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _scene(x_max=2.0, box=False, seed=0):
    """바닥 (-2..x_max) × (-2..2) + x=-2 벽, box=True 면 (1,1) 에 상자"""
    r = np.random.default_rng(seed)
    n = 6000
    fl = np.c_[r.uniform(-2, x_max, n), r.uniform(-2, 2, n), r.normal(0, 0.005, n)]
    wall = np.c_[np.full(1500, -2.0), r.uniform(-2, 2, 1500), r.uniform(0.2, 1.5, 1500)]
    P = [fl, wall]
    if box:
        P.append(np.c_[r.uniform(0.8, 1.2, 600), r.uniform(0.8, 1.2, 600), r.uniform(0.2, 0.6, 600)])
    return np.concatenate(P)


def _save(root, P, saved_at_ms):
    t = TwinMap(voxel_m=0.05, zone=ZONE, map_id=MID, min_hits=1)
    t.integrate("cam", P, np.full((len(P), 3), 120, np.uint8), np.eye(4), 0)
    g = oc.grid(t.voxels()[0])
    pgm, yml = oc.to_ros(g, "occupancy")
    files = {"occupancy_pgm": ("occupancy.pgm", pgm), "occupancy_yaml": ("occupancy.yaml", yml),
             "occupancy": ("occupancy.npz", {"occ": g["occ"], "res": np.float32(g["res"]),
                                             "origin": np.asarray(g["origin"])})}
    wd = mapstore.work_dir(root, ZONE, MID)
    mapstore.save(wd, tmap=t, files=files, saved_at_ms=saved_at_ms,
                  sources={"cam": {"provider": "x", "T_map_rig": np.eye(4)}})
    return mapstore.map_dir(root, ZONE, MID)


def _lines(md):
    with open(os.path.join(md, mc.LOG), encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def test_propose_confirm_then_diff(tmp_path):
    root = tmp_path / "maps"
    md = _save(root, _scene(x_max=0.0), 1000)
    p = mc.propose(md, {"score": 0.8}, ["안정 3회"], now_ms=5000)
    assert p["state"] == "open" and p["diff"] is None and p["work_saved_at_ms"] == 1000
    assert p["schema"] == "twin_proposal/1" and p["map_id"] == MID and p["zone"] == ZONE
    v = mc.confirm(md, "kim", "첫 판", expect_work_saved_at_ms=1000)
    assert v == "v0001"
    vd = os.path.join(md, "versions", "v0001")
    man = json.load(open(os.path.join(vd, "manifest.json"), encoding="utf-8"))
    assert man["confirmed"]["by"] == "kim" and man["confirmed"]["from_work_saved_at_ms"] == 1000
    assert man["version"] == "v0001" and os.path.isfile(os.path.join(vd, "background.npz"))
    assert json.load(open(os.path.join(md, "versions", "current.json")))["version"] == "v0001"
    assert json.load(open(os.path.join(md, "proposal.json")))["state"] == "confirmed"
    assert not [f for f in os.listdir(os.path.join(md, "versions")) if "tmp" in f]
    assert mapstore.load(vd).background is not None
    # work 는 그대로 남고 자동 갱신은 계속된다
    md2 = _save(root, _scene(x_max=2.0, box=True), 2000)
    assert md2 == md
    p = mc.propose(md, {"score": 0.9}, ["넓어짐"], now_ms=6000)
    d = p["diff"]
    assert d["against"] == "v0001" and d["voxels_delta"] > 0
    o = d["occupancy"]
    assert o["unknown_to_known_m2"] > 1.0                  # 바닥이 x 0..2 로 넓어짐
    assert o["free_to_occ"] + o["unknown_to_known"] > 0
    assert o["png"] == "proposal_diff.png"
    import cv2
    img = cv2.imread(os.path.join(md, "proposal_diff.png"))
    assert img is not None and max(img.shape[:2]) >= mc.DIFF_MIN_PX
    green = (img == mc.COL_NEW_KNOWN).all(axis=2).mean()
    assert green > 0.05
    # 두 번째 확정 → v0002, current 가 따라감
    assert mc.confirm(md, "lee") == "v0002"
    s = mc.status(md)
    assert [x["version"] for x in s["versions"]] == ["v0001", "v0002"]
    assert s["current"]["version"] == "v0002" and s["proposal"]["state"] == "confirmed"
    assert [x["action"] for x in _lines(md)] == ["confirm", "confirm"]


def test_diff_new_occ_red(tmp_path):
    root = tmp_path / "maps"
    md = _save(root, _scene(), 1000)
    mc.confirm(md, "kim")
    _save(root, _scene(box=True, seed=1), 2000)
    o = mc.propose(md, {}, [])["diff"]["occupancy"]
    assert o["free_to_occ"] > 20                           # 상자 0.4×0.4 m ≈ 64 칸
    assert o["occ_to_free"] < o["free_to_occ"]


def test_expect_mismatch_rejected(tmp_path):
    root = tmp_path / "maps"
    md = _save(root, _scene(), 1000)
    p = mc.propose(md, {"score": 0.8}, [])
    _save(root, _scene(seed=2), 1500)                     # 제안 뒤 다시 저장
    assert mc.status(md)["proposal"]["stale"]
    with pytest.raises(ValueError, match="제안 뒤 지도가 바뀜"):
        mc.confirm(md, "kim", expect_work_saved_at_ms=p["work_saved_at_ms"])
    assert mc.status(md)["versions"] == []
    assert not os.listdir(os.path.join(md, "versions"))   # 복사본 남지 않음
    assert json.load(open(os.path.join(md, "proposal.json")))["state"] == "open"


def test_waits_while_work_is_swapping(tmp_path, monkeypatch):
    root = tmp_path / "maps"
    md = _save(root, _scene(), 1000)
    old = os.path.join(md, "work.old")
    os.makedirs(old)
    calls = {"n": 0}
    real_sleep = mc.time.sleep

    def fake_sleep(s):
        calls["n"] += 1
        if calls["n"] == 2:
            os.rmdir(old)                                 # 바꿔 끼우기 끝
        real_sleep(0)
    monkeypatch.setattr(mc.time, "sleep", fake_sleep)
    assert mc.confirm(md, "kim") == "v0001" and calls["n"] >= 2
    os.makedirs(old)
    with pytest.raises(TimeoutError):
        mc.confirm(md, "kim", wait_s=0)


def test_reject(tmp_path):
    root = tmp_path / "maps"
    md = _save(root, _scene(), 1000)
    mc.propose(md, {"score": 0.75}, ["점수 0.75"])
    p = mc.reject(md, "park", "아직 의자 치우는 중")
    assert p["state"] == "rejected" and p["decided_by"] == "park"
    assert mc.status(md)["versions"] == []
    rec = _lines(md)[-1]
    assert rec["action"] == "reject" and rec["note"] == "아직 의자 치우는 중"
    assert mc.reject(md, "park")["state"] == "rejected"   # 열린 제안이 없으면 그대로


def test_latest_prefer_and_resume_confirmed(tmp_path):
    root = str(tmp_path / "maps")
    assert persist.resolve("confirmed", root, ZONE) is None
    md = _save(root, _scene(), 1000)
    assert mapstore.latest(root, ZONE) == os.path.join(md, "work")
    assert mapstore.latest(root, ZONE, prefer="confirmed") == os.path.join(md, "work")      # 확정 없음 → work
    assert mapstore.latest(root, ZONE, prefer="confirmed", fallback=False) is None
    assert persist.resolve("confirmed", root, ZONE) is None
    assert persist.open_resume("confirmed", root, ZONE, log=lambda *_: None) is None
    mc.confirm(md, "kim")
    mc.confirm(md, "kim")
    json.dump({"version": "v0001"}, open(os.path.join(md, "versions", "current.json"), "w"))   # 되돌린 current
    want = os.path.join(md, "versions", "v0001")
    assert mapstore.latest(root, ZONE, prefer="confirmed") == want
    assert persist.resolve("confirmed", root, ZONE) == want
    assert persist.resolve("latest", root, ZONE) == os.path.join(md, "work")
    pkg = persist.open_resume("confirmed", root, ZONE, log=lambda *_: None)
    assert pkg is not None and pkg.manifest["confirmed"]["by"] == "kim"
    with pytest.raises(ValueError):
        mapstore.latest(root, ZONE, prefer="x")


def test_handle_cmd(tmp_path):
    root = str(tmp_path / "maps")
    assert not mc.handle_cmd(root, ZONE, {"cmd": "confirm"})["ok"]          # 맵 없음
    md = _save(root, _scene(), 1000)
    mc.propose(md, {"score": 0.8}, [])
    r = mc.handle_cmd(root, ZONE, {"cmd": "confirm", "map_id": MID, "by": "web-kim",
                                   "expect_work_saved_at_ms": 999})
    assert not r["ok"] and "바뀜" in r["error"]
    r = mc.handle_cmd(root, ZONE, {"data": json.dumps({"cmd": "confirm", "by": "web-kim",
                                                       "expect_work_saved_at_ms": 1000})})
    assert r["ok"] and r["version"] == "v0001" and r["map_id"] == MID
    mc.propose(md, {}, [])
    r = mc.handle_cmd(root, ZONE, {"cmd": "reject", "map_id": MID, "by": "web"})
    assert r["ok"] and r["proposal_state"] == "rejected"
    assert not mc.handle_cmd(root, ZONE, {"cmd": "rm", "map_id": MID})["ok"]
    assert not mc.handle_cmd(root, ZONE, {"cmd": "confirm", "map_id": "없는맵"})["ok"]


def test_cli_main(tmp_path):
    root = str(tmp_path / "maps")
    md = _save(root, _scene(), 1000)
    mc.propose(md, {"score": 0.8}, ["안정"])

    def run(*a):
        buf = io.StringIO()
        rc = mc.main(list(a) + ["--maps-dir", root], out=buf)
        return rc, buf.getvalue()
    rc, txt = run("list")
    assert rc == 0 and MID in txt and "제안 open" in txt
    rc, txt = run("show", "--zone", ZONE, "--map", MID)
    assert rc == 0 and "제안: open" in txt and "current: 없음" in txt
    rc, txt = run("confirm", "--map", MID, "--by", "cli-kim", "--expect", "5")
    assert rc == 2 and "바뀜" in txt
    rc, txt = run("confirm", "--map", MID, "--by", "cli-kim", "--note", "좋음")
    assert rc == 0 and "v0001" in txt
    rc, txt = run("show", "--json")
    s = json.loads(txt)
    assert s["current"]["version"] == "v0001" and s["versions"][0]["by"] == "cli-kim"
    rc, txt = run("reject", "--map", MID)
    assert rc == 0


def test_cli_subprocess_env_root(tmp_path):
    root = str(tmp_path / "maps")
    _save(root, _scene(), 1000)
    env = dict(os.environ, DS_TWIN_MAPS=root)
    out = subprocess.run([sys.executable, "-m", "ds_resources.twin.mapconfirm", "list"], cwd=REPO, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert MID in out.stdout


def test_redis_db15_round_trip(tmp_path):
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(REDIS_TEST)
    try:
        r.ping()
    except Exception:
        pytest.skip("db15 Redis 없음")
    assert r.connection_pool.connection_kwargs.get("db") == 15
    root = str(tmp_path / "maps")
    md = _save(root, _scene(), 1000)
    mc.propose(md, {"score": 0.8}, [])
    zone = "%s_%s" % (ZONE, uuid.uuid4().hex[:6])
    # 다른 구역 이름이라 맵 폴더를 그 구역 아래로 옮긴다
    os.rename(os.path.dirname(md), os.path.join(root, zone))
    key = mc.cmd_key(zone)
    try:
        r.xadd(key, {"data": json.dumps({"cmd": "confirm", "map_id": MID, "by": "web",
                                         "expect_work_saved_at_ms": 1000})})
        res, last = mc.poll(r, root, zone)
        assert len(res) == 1 and res[0]["ok"] and res[0]["version"] == "v0001"
        assert mc.poll(r, root, zone, last)[0] == []
    finally:
        r.delete(key)
