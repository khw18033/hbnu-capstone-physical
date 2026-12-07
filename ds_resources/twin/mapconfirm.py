"""맵 확정 흐름 — 자동 갱신(work/)은 시스템이, 확정(versions/vNNNN)은 사람이 한다.

파일 (maps/<zone>/<map_id>/ 아래)
    work/                 자동 갱신 판 (mapstore.save 가 덮어씀)
    proposal.json         확정 제안 (twin_proposal/1) — 러너가 propose 로 쓴다. 시스템은 제안만 하고 확정하지 않는다
    proposal_diff.png     제안 판과 마지막 확정 판의 바닥 격자 차이 (회색 그대로 · 초록 새로 앎 · 빨강 새로 막힘
                          (빈곳·모름 → 막힘) · 파랑 새로 빔 (막힘 → 빈곳) · 노랑 앎 → 모름 · 검정 모름)
    versions/vNNNN/       확정 판 — work 를 통째로 복사, manifest.confirmed = {by, at_ms, note, from_work_saved_at_ms}
    versions/current.json 마지막 확정 {"version", "at_ms", "by"}
    confirm.jsonl         확정 · 거절 기록 한 줄씩

웹 확정 버튼: Redis 스트림 twin_map_cmd:<zone> 항목 {"data": JSON {"cmd": "confirm"|"reject", "map_id", "by", "note",
"expect_work_saved_at_ms"}} — 러너가 읽어 handle_cmd 를 부르고 결과를 twin_stream 에 낸다.

CLI: python -m ds_resources.twin.mapconfirm {list,show,confirm,reject} [--zone Z] [--map MAP_ID] [--maps-dir D]
     [--by 이름] [--note ..] [--expect MS]
numpy · cv2 만 (cv2 는 diff 그림 때만).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sys
import time

import numpy as np

from ds_resources.twin import mapstore

PROPOSAL_SCHEMA = "twin_proposal/1"
PROPOSAL = "proposal.json"
DIFF_PNG = "proposal_diff.png"
LOG = "confirm.jsonl"
CURRENT = "current.json"
WAIT_WRITE_S = 20.0            # work 가 쓰는 중이면 이만큼까지 기다린다
DIFF_MIN_PX = 400              # diff 그림 긴 변 최소 화소 (작은 격자는 칸을 키워 그린다)

# diff 색 (BGR)
COL_UNKNOWN = (40, 40, 40)
COL_SAME_FREE = (200, 200, 200)
COL_SAME_OCC = (110, 110, 110)
COL_NEW_KNOWN = (60, 190, 60)
COL_NEW_OCC = (40, 40, 230)
COL_NEW_FREE = (230, 120, 30)
COL_LOST = (0, 200, 230)        # 앎 → 모름 (노랑) — 드묾


def _now_ms():
    return int(time.time() * 1000)


def _write_json_atomic(path, obj):
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mapstore._jsonable(obj), f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _append_log(md, rec):
    with open(os.path.join(md, LOG), "a", encoding="utf-8") as f:
        f.write(json.dumps(mapstore._jsonable(rec), ensure_ascii=False) + "\n")


def _read_json(p):
    return mapstore._read_json(p)


def _work(md):
    return os.path.join(md, "work")


def _writing(md):
    """work 를 바꿔 끼우는 중인가 (work.tmp-* 또는 work.old)"""
    return bool(glob.glob(_work(md) + ".tmp-*")) or os.path.isdir(_work(md) + ".old")


def _versions(md):
    """[(번호, 이름, 경로)] — 번호 순 (다 쓴 판만: manifest 있음)"""
    vd = os.path.join(md, "versions")
    out = []
    if os.path.isdir(vd):
        for v in os.listdir(vd):
            m = re.match(r"v(\d+)$", v)
            if m and os.path.isfile(os.path.join(vd, v, "manifest.json")):
                out.append((int(m.group(1)), v, os.path.join(vd, v)))
    return sorted(out)


def current_version(md):
    """마지막 확정 판 경로 — current.json, 없으면 가장 큰 번호. 확정 판이 없으면 None"""
    vs = _versions(md)
    cur = _read_json(os.path.join(md, "versions", CURRENT)) or {}
    for _, name, p in vs:
        if name == cur.get("version"):
            return p
    return vs[-1][2] if vs else None


# ---------------------------------------------------------------- 격자 차이
def _load_occ(pkg_dir):
    """판의 바닥 격자 → {"occ", "res", "origin"} 또는 None (occupancy.npz, 없으면 pgm/yaml)"""
    if not pkg_dir:
        return None
    z = mapstore._read_npz(os.path.join(pkg_dir, "occupancy.npz"))
    if z and "occ" in z:
        return {"occ": z["occ"].astype(np.uint8), "res": float(z["res"]), "origin": [float(v) for v in z["origin"]]}
    pp, yp = os.path.join(pkg_dir, "occupancy.pgm"), os.path.join(pkg_dir, "occupancy.yaml")
    if os.path.isfile(pp) and os.path.isfile(yp):
        from ds_resources.twin import occupancy as oc
        try:
            with open(pp, "rb") as f, open(yp, encoding="utf-8") as g:
                return oc.from_ros(f.read(), g.read())
        except (OSError, ValueError, TypeError, AttributeError):
            return None
    return None


def _common(a, b):
    """두 격자를 같은 칸 틀로 → (A, B, res, origin). 칸 크기가 다르면 None"""
    from ds_resources.twin.occupancy import UNKNOWN
    r = float(a["res"])
    if abs(r - float(b["res"])) > 1e-6:
        return None
    o = []
    for g in (a, b):
        H, W = g["occ"].shape
        ix0 = int(round(g["origin"][0] / r))
        iy0 = int(round(g["origin"][1] / r))
        o.append((ix0, iy0, W, H))
    X0, Y0 = min(t[0] for t in o), min(t[1] for t in o)
    X1, Y1 = max(t[0] + t[2] for t in o), max(t[1] + t[3] for t in o)
    out = []
    for g, (ix0, iy0, W, H) in zip((a, b), o):
        M = np.full((Y1 - Y0, X1 - X0), UNKNOWN, np.uint8)
        M[iy0 - Y0:iy0 - Y0 + H, ix0 - X0:ix0 - X0 + W] = g["occ"]
        out.append(M)
    return out[0], out[1], r, [X0 * r, Y0 * r]


def occ_diff(prev, now, png_path=None):
    """확정 판 격자 prev → 지금 격자 now 의 칸 변화 요약 (+ png). 둘 중 하나라도 없으면 None"""
    from ds_resources.twin.occupancy import FREE, OCC, UNKNOWN
    if prev is None or now is None:
        return None
    c = _common(prev, now)
    if c is None:
        return {"error": "칸 크기가 다름 (%.3f ↔ %.3f)" % (prev["res"], now["res"])}
    A, B, r, origin = c
    a2 = r * r
    kA, kB = A != UNKNOWN, B != UNKNOWN
    new_known = ~kA & kB
    lost = kA & ~kB
    new_occ = (A == FREE) & (B == OCC)
    new_free = (A == OCC) & (B == FREE)
    unk_occ = ~kA & (B == OCC)                              # 모름 → 막힘 (새로 앎이면서 새로 막힘 — 그림은 빨강)
    out = {"res": r, "origin": origin, "shape": list(A.shape),
           "unknown_to_known": int(new_known.sum()), "known_to_unknown": int(lost.sum()),
           "free_to_occ": int(new_occ.sum()), "occ_to_free": int(new_free.sum()),
           "unknown_to_occ": int(unk_occ.sum())}
    out.update({k + "_m2": round(out[k] * a2, 3) for k in ("unknown_to_known", "known_to_unknown",
                                                            "free_to_occ", "occ_to_free", "unknown_to_occ")})
    if png_path:
        import cv2
        img = np.empty(A.shape + (3,), np.uint8)
        img[:] = COL_UNKNOWN
        img[kA & kB & (B == FREE)] = COL_SAME_FREE
        img[kA & kB & (B == OCC)] = COL_SAME_OCC
        img[new_known] = COL_NEW_KNOWN
        img[lost] = COL_LOST
        img[new_occ | unk_occ] = COL_NEW_OCC
        img[new_free] = COL_NEW_FREE
        img = img[::-1]                                     # 영상 행 0 = 가장 큰 y
        s = max(1, int(np.ceil(DIFF_MIN_PX / max(img.shape[:2]))))
        if s > 1:
            img = np.repeat(np.repeat(img, s, 0), s, 1)
        tmp = png_path + ".tmp.png"
        if cv2.imwrite(tmp, img):
            os.replace(tmp, png_path)
            out["png"] = os.path.basename(png_path)
    return out


def _voxels(man):
    try:
        return int(((man or {}).get("stats") or {}).get("voxels"))
    except (TypeError, ValueError):
        return None


def diff_against_confirmed(md, png=True):
    """work 와 마지막 확정 판 비교 → dict, 확정 판이 없으면 None"""
    cur = current_version(md)
    if not cur:
        return None
    mw = _read_json(os.path.join(_work(md), "manifest.json")) or {}
    mc = _read_json(os.path.join(cur, "manifest.json")) or {}
    vw, vc = _voxels(mw), _voxels(mc)
    d = {"against": os.path.basename(cur), "against_saved_at_ms": mc.get("saved_at_ms"),
         "voxels_now": vw, "voxels_confirmed": vc,
         "voxels_delta": None if vw is None or vc is None else vw - vc,
         "occupancy": occ_diff(_load_occ(cur), _load_occ(_work(md)),
                               os.path.join(md, DIFF_PNG) if png else None)}
    return d


# ---------------------------------------------------------------- 제안 · 확정 · 거절
def propose(map_dir, metrics, reason, now_ms=None):
    """work 판에 대한 확정 제안을 proposal.json 에 쓴다 (원자적) → 제안 dict. 확정은 하지 않는다"""
    md = os.path.abspath(str(map_dir))
    man = _read_json(os.path.join(_work(md), "manifest.json"))
    if not isinstance(man, dict):
        raise FileNotFoundError("work 판이 없다: %s" % _work(md))
    p = {"schema": PROPOSAL_SCHEMA, "map_id": man.get("map_id") or os.path.basename(md),
         "zone": man.get("zone") or os.path.basename(os.path.dirname(md)),
         "ts_ms": int(now_ms if now_ms is not None else _now_ms()),
         "work_saved_at_ms": man.get("saved_at_ms"), "metrics": dict(metrics or {}),
         "reason": list(reason or []), "diff": diff_against_confirmed(md), "state": "open"}
    _write_json_atomic(os.path.join(md, PROPOSAL), p)
    return p


def _set_proposal(md, state, extra):
    pp = os.path.join(md, PROPOSAL)
    p = _read_json(pp)
    if isinstance(p, dict) and p.get("state") == "open":
        p["state"] = state
        p.update(extra)
        _write_json_atomic(pp, p)
    return p


def _copy_work(md, wait_s):
    """work 를 versions/vNNNN.tmp-<pid> 로 일관되게 복사 → (tmp 경로, 복사한 판 manifest)"""
    t_end = time.time() + wait_s
    vd = os.path.join(md, "versions")
    os.makedirs(vd, exist_ok=True)
    tmp = os.path.join(vd, "copy.tmp-%d" % os.getpid())
    while True:
        man0 = _read_json(os.path.join(_work(md), "manifest.json"))
        if not _writing(md) and isinstance(man0, dict):
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                shutil.copytree(_work(md), tmp)
            except (OSError, shutil.Error):
                man0 = None                                 # 복사 중 바꿔 끼움 — 다시
            man1 = _read_json(os.path.join(_work(md), "manifest.json")) or {}
            manc = _read_json(os.path.join(tmp, "manifest.json")) or {}
            if man0 is not None and man1.get("saved_at_ms") == man0.get("saved_at_ms") == manc.get("saved_at_ms"):
                return tmp, manc
        elif man0 is None and not _writing(md) and not os.path.isdir(_work(md)):
            raise FileNotFoundError("work 판이 없다: %s" % _work(md))
        if time.time() > t_end:
            shutil.rmtree(tmp, ignore_errors=True)
            raise TimeoutError("work 판이 계속 쓰는 중 — 나중에 다시")
        time.sleep(0.2)


def confirm(map_dir, by, note="", expect_work_saved_at_ms=None, wait_s=WAIT_WRITE_S):
    """사람이 확정 — work 를 versions/vNNNN 으로 복사 → 버전 이름 ("v0001").
    expect_work_saved_at_ms 가 있는데 work 가 그 사이 바뀌었으면 ValueError("제안 뒤 지도가 바뀜")"""
    md = os.path.abspath(str(map_dir))
    if not by:
        raise ValueError("확정한 사람(by)이 필요하다")
    tmp, man = _copy_work(md, wait_s)
    try:
        saved = man.get("saved_at_ms")
        if expect_work_saved_at_ms is not None and int(expect_work_saved_at_ms) != int(saved or 0):
            raise ValueError("제안 뒤 지도가 바뀜 (제안 %s · 지금 %s)" % (expect_work_saved_at_ms, saved))
        at = _now_ms()
        vd = os.path.join(md, "versions")
        n = (_versions(md)[-1][0] if _versions(md) else 0) + 1
        while True:
            name = "v%04d" % n
            man["confirmed"] = {"by": str(by), "at_ms": at, "note": note or "", "from_work_saved_at_ms": saved}
            man["version"] = name
            mapstore._write_json(os.path.join(tmp, "manifest.json"), man)
            dst = os.path.join(vd, name)
            if not os.path.exists(dst):
                try:
                    os.rename(tmp, dst)
                    break
                except OSError:
                    pass
            n += 1                                          # 다른 확정이 먼저 그 번호를 가져감
            if n > 9999:
                raise OSError("확정 판 이름을 못 정함: %s" % vd)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    _write_json_atomic(os.path.join(vd, CURRENT), {"version": name, "at_ms": at, "by": str(by)})
    _set_proposal(md, "confirmed", {"version": name, "decided_by": str(by), "decided_at_ms": at})
    _append_log(md, {"ts_ms": at, "action": "confirm", "version": name, "by": str(by), "note": note or "",
                     "work_saved_at_ms": saved, "expect_work_saved_at_ms": expect_work_saved_at_ms})
    return name


def reject(map_dir, by, note=""):
    """제안 거절 → 바뀐 proposal dict (열린 제안이 없으면 그대로). 다음 제안은 Proposer 가 min_interval 뒤에"""
    md = os.path.abspath(str(map_dir))
    at = _now_ms()
    p = _set_proposal(md, "rejected", {"decided_by": str(by), "decided_at_ms": at, "reject_note": note or ""})
    _append_log(md, {"ts_ms": at, "action": "reject", "by": str(by), "note": note or "",
                     "proposal_ts_ms": (p or {}).get("ts_ms"),
                     "work_saved_at_ms": (p or {}).get("work_saved_at_ms")})
    return p


def status(map_dir):
    """work saved_at · 제안 상태 · 확정 판 목록 · current"""
    md = os.path.abspath(str(map_dir))
    mw = _read_json(os.path.join(_work(md), "manifest.json"))
    p = _read_json(os.path.join(md, PROPOSAL))
    vers = []
    for _, name, path in _versions(md):
        m = _read_json(os.path.join(path, "manifest.json")) or {}
        c = m.get("confirmed") if isinstance(m.get("confirmed"), dict) else {}
        vers.append({"version": name, "saved_at_ms": m.get("saved_at_ms"), "voxels": _voxels(m),
                     "by": c.get("by"), "at_ms": c.get("at_ms"), "note": c.get("note")})
    cur = _read_json(os.path.join(md, "versions", CURRENT))
    prop = None
    if isinstance(p, dict):
        prop = {k: p.get(k) for k in ("state", "ts_ms", "work_saved_at_ms", "reason", "version", "decided_by")}
        prop["score"] = (p.get("metrics") or {}).get("score")
        prop["stale"] = bool(mw) and p.get("work_saved_at_ms") != mw.get("saved_at_ms")   # 제안 뒤 다시 저장됨
        occ = ((p.get("diff") or {}).get("occupancy") or {})
        prop["diff"] = None if not p.get("diff") else {
            "against": p["diff"].get("against"), "voxels_delta": p["diff"].get("voxels_delta"),
            **{k: occ.get(k) for k in ("unknown_to_known_m2", "free_to_occ_m2", "occ_to_free_m2", "png")}}
    return {"map_dir": md, "zone": os.path.basename(os.path.dirname(md)), "map_id": os.path.basename(md),
            "work": None if not isinstance(mw, dict) else {"saved_at_ms": mw.get("saved_at_ms"),
                                                           "voxels": _voxels(mw), "writing": _writing(md)},
            "proposal": prop, "versions": vers, "current": cur}


# ---------------------------------------------------------------- Redis 명령
def cmd_key(zone):
    return "twin_map_cmd:%s" % zone


def handle_cmd(root, zone, data):
    """웹 명령 하나 처리 → 결과 dict {ok, cmd, map_id, version?, error?, by, ts_ms}.
    data: {"cmd","map_id","by","note","expect_work_saved_at_ms"} 또는 스트림 항목 {"data": JSON 글}"""
    if isinstance(data, dict) and isinstance(data.get("data") or data.get(b"data"), (str, bytes)):
        raw = data.get("data") or data.get(b"data")
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
    data = data if isinstance(data, dict) else {}
    cmd, mid = data.get("cmd"), data.get("map_id")
    by = data.get("by") or "web"
    res = {"ok": False, "cmd": cmd, "map_id": mid, "by": by, "ts_ms": _now_ms()}
    if not mid:
        m = [r for r in mapstore.list_maps(root) if r["zone"] in (zone, mapstore._safe(zone))]
        if not m:
            res["error"] = "맵이 없다"
            return res
        mid = res["map_id"] = m[0]["map_id"]
    md = mapstore.map_dir(root, zone, mid)
    if not os.path.isdir(md):
        res["error"] = "맵이 없다: %s" % mid
        return res
    try:
        if cmd == "confirm":
            res["version"] = confirm(md, by, data.get("note") or "", data.get("expect_work_saved_at_ms"))
            res["ok"] = True
        elif cmd == "reject":
            p = reject(md, by, data.get("note") or "")
            res["ok"] = True
            res["proposal_state"] = (p or {}).get("state")
        else:
            res["error"] = "모르는 명령: %s" % (cmd,)
    except (ValueError, FileNotFoundError, TimeoutError, OSError) as e:
        res["error"] = str(e)
    return res


def poll(redis, root, zone, last_id="0-0", count=10):
    """twin_map_cmd:<zone> 에서 last_id 뒤 명령들을 처리 → (결과 목록, 새 last_id). 기다리지 않는다"""
    out = []
    got = redis.xread({cmd_key(zone): last_id}, count=count) or []
    for _, items in got:
        for mid, fields in items:
            last_id = mid.decode() if isinstance(mid, bytes) else mid
            out.append(handle_cmd(root, zone, fields))
    return out, last_id


# ---------------------------------------------------------------- CLI
def _root(a):
    if a.maps_dir:
        return a.maps_dir
    from ds_resources.twin import persist
    return os.environ.get("DS_TWIN_MAPS") or persist.DEFAULT_ROOT


def _find(root, zone, map_id):
    rows = mapstore.list_maps(root)
    if zone:
        rows = [r for r in rows if r["zone"] in (zone, mapstore._safe(zone))]
    if map_id:
        rows = [r for r in rows if r["map_id"] in (map_id, mapstore._safe(map_id))]
    if not rows:
        raise SystemExit("맵을 못 찾음 (zone=%s map=%s, %s)" % (zone, map_id, root))
    return rows[0]["path"]                                  # 가장 최근


def _ts(ms):
    return time.strftime("%m-%d %H:%M:%S", time.localtime((ms or 0) / 1000)) if ms else "-"


def main(argv=None, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="python -m ds_resources.twin.mapconfirm", description="트윈 맵 확정 · 거절 · 상태")
    ap.add_argument("action", choices=["list", "show", "confirm", "reject"])
    ap.add_argument("--zone")
    ap.add_argument("--map", dest="map_id")
    ap.add_argument("--maps-dir")
    ap.add_argument("--by", default=os.environ.get("USER") or "cli")
    ap.add_argument("--note", default="")
    ap.add_argument("--expect", type=int, default=None, help="이 work saved_at_ms 일 때만 확정")
    ap.add_argument("--json", action="store_true", help="show 를 JSON 으로")
    a = ap.parse_args(argv)
    root = _root(a)
    if a.action == "list":
        rows = mapstore.list_maps(root)
        if a.zone:
            rows = [r for r in rows if r["zone"] in (a.zone, mapstore._safe(a.zone))]
        if not rows:
            print("맵 없음 (%s)" % root, file=out)
        for r in rows:
            s = status(r["path"])
            p = s["proposal"] or {}
            print("%-12s %-28s 저장 %s  확정 %d판 (current %s)  제안 %s%s" % (
                r["zone"], r["map_id"], _ts(r["saved_at_ms"]), len(s["versions"]),
                (s["current"] or {}).get("version", "-"), p.get("state", "-"),
                " (지도 바뀜)" if p.get("stale") and p.get("state") == "open" else ""), file=out)
        return 0
    md = _find(root, a.zone, a.map_id)
    if a.action == "show":
        s = status(md)
        if a.json:
            print(json.dumps(s, ensure_ascii=False, indent=1), file=out)
            return 0
        w = s["work"] or {}
        print("맵 %s / %s  (%s)" % (s["zone"], s["map_id"], md), file=out)
        print("  work: 저장 %s · 복셀 %s%s" % (_ts(w.get("saved_at_ms")), w.get("voxels"),
                                          " · 쓰는 중" if w.get("writing") else ""), file=out)
        p = s["proposal"]
        if p:
            print("  제안: %s · %s · 점수 %s · %s%s" % (p["state"], _ts(p["ts_ms"]), p.get("score"),
                                                   ", ".join(p.get("reason") or []),
                                                   " · 제안 뒤 지도 바뀜" if p.get("stale") else ""), file=out)
            if p.get("diff"):
                print("  차이(%s 대비): %s" % (p["diff"].get("against"),
                                           json.dumps({k: v for k, v in p["diff"].items() if k != "against"},
                                                      ensure_ascii=False)), file=out)
        else:
            print("  제안: 없음", file=out)
        for v in s["versions"]:
            print("  %s  %s · %s · %s%s" % (v["version"], _ts(v["at_ms"]), v["by"], v["voxels"],
                                          (" · " + v["note"]) if v.get("note") else ""), file=out)
        print("  current: %s" % ((s["current"] or {}).get("version") or "없음"), file=out)
        return 0
    if a.action == "confirm":
        try:
            v = confirm(md, a.by, a.note, a.expect)
        except (ValueError, TimeoutError, FileNotFoundError) as e:
            print("확정 안 함: %s" % e, file=out)
            return 2
        print("확정: %s → %s" % (md, v), file=out)
        return 0
    p = reject(md, a.by, a.note)
    print("거절: %s (제안 %s)" % (md, (p or {}).get("state", "없음")), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
