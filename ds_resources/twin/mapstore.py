"""맵 묶음 (twin_map/1) — 트윈 지도를 폴더 하나로 저장하고 다시 불러 쓴다 (numpy · cv2 만).

폴더 구조
    maps/<zone>/<map_id>/work/          자동 갱신(중간 저장) — 덮어쓴다
    maps/<zone>/<map_id>/versions/vNNNN 사람이 확정한 판 (2단계, 같은 구조)
한 판 안
    manifest.json · background.ply · background.npz · layers/<source>.npz · objects.json
    keyframes/<source>_<i>.jpg|.npz + keyframes/index.json · (호출자가 준) occupancy.* · coverage.npz …

저장은 <판>.tmp-<pid> 에 다 쓴 뒤 바꿔 끼운다 (옛 판 → <판>.old, tmp → 판, .old 지움) — 쓰다 죽어도 옛 판이 남는다.
불러오기는 없는 파일을 None 으로 읽는다 (옛 판 · 덜 쓴 판도 읽힌다).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time

import numpy as np

from .core import read_ply

SCHEMA = "twin_map/1"
FRAME = "map (z 위, 바닥 z=0)"
JPEG_Q = 90


# ---------------------------------------------------------------- 경로
def map_dir(root, zone, map_id):
    """maps/<zone>/<map_id>"""
    return os.path.join(str(root), _safe(zone), _safe(map_id))


def work_dir(root, zone, map_id):
    """자동 갱신 판 — maps/<zone>/<map_id>/work"""
    return os.path.join(map_dir(root, zone, map_id), "work")


def version_dir(root, zone, map_id, n):
    return os.path.join(map_dir(root, zone, map_id), "versions", "v%04d" % int(n))


def _safe(name):
    """파일 이름에 쓸 수 있게 (/ · 공백 등 → _)."""
    s = re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", str(name)).strip("._")
    return s or "_"


def _now_ms():
    return int(time.time() * 1000)


def _mat(T):
    return None if T is None else [[float(v) for v in row] for row in np.asarray(T, float).reshape(4, 4)]


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, np.generic):
        return v.item()
    return v


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_jsonable(obj), f, ensure_ascii=False, indent=1)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _read_npz(path):
    try:
        with np.load(path, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}
    except (OSError, ValueError, KeyError, EOFError):
        return None


# ---------------------------------------------------------------- 저장
def save(pkg_dir, *, tmap, sources=None, layers=None, scene=None, scene_now=None, keyframes=None, files=None,
         stats=None, note="", confirmed=False, saved_at_ms=None):
    """한 판을 통째로 쓴다 (원자적으로 바꿔 끼움) → manifest dict.

    sources   : {이름: {provider, T_map_rig (4x4), method, floor}}
    layers    : {소스: [PixelLayers 또는 export_state dict, …]} 또는 {소스: {"views": [...], "angles": [...]}}
    scene     : SceneObjects (scene_now 기준으로 저장) 또는 그 export_state dict
    keyframes : [(source, bgr, depth, K, T_rig_cam, T_map_rig)] 또는 같은 키의 dict 목록
    files     : {역할: (상대 경로, 내용)} — 내용은 bytes · str · {이름: 배열}(→ npz) · 배열(→ npy)
    """
    pkg_dir = os.path.abspath(str(pkg_dir)).rstrip(os.sep)
    old_man = _read_json(os.path.join(pkg_dir, "manifest.json")) or {}
    tmp = "%s.tmp-%d" % (pkg_dir, os.getpid())
    old = pkg_dir + ".old"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        man = _write_all(tmp, tmap=tmap, sources=sources, layers=layers, scene=scene, scene_now=scene_now,
                         keyframes=keyframes, files=files, stats=stats, note=note, confirmed=confirmed,
                         saved_at_ms=saved_at_ms, created_at_ms=old_man.get("created_at_ms"))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    # 바꿔 끼우기 — 옛 판을 .old 로 비키고 새 판을 놓은 뒤 .old 를 지운다
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(pkg_dir):
        os.rename(pkg_dir, old)
    os.rename(tmp, pkg_dir)
    shutil.rmtree(old, ignore_errors=True)
    return man


def _write_all(d, *, tmap, sources, layers, scene, scene_now, keyframes, files, stats, note, confirmed,
               saved_at_ms, created_at_ms):
    now_ms = int(saved_at_ms if saved_at_ms is not None else _now_ms())
    out_files = {}
    # 배경 복셀
    st = tmap.export_state()
    tmap.to_ply(os.path.join(d, "background.ply"))
    out_files["background_ply"] = "background.ply"
    np.savez_compressed(os.path.join(d, "background.npz"), xyz=st["xyz"], rgb=st["rgb"], hits=st["hits"],
                        npts=st["npts"], src=st["src"], has_color=st["has_color"],
                        srcs=np.asarray(st["srcs"], dtype=str).reshape(-1),
                        poses_json=np.asarray(json.dumps(_jsonable(st["poses"]), ensure_ascii=False)))
    out_files["background"] = "background.npz"
    # 고정 카메라 배경 층
    for src, val in (layers or {}).items():
        if isinstance(val, dict):
            views, angles = val.get("views") or [], val.get("angles")
        else:
            views, angles = list(val or []), None
        arrs = {}
        for i, v in enumerate(views):
            if v is None:
                continue
            e = v.export_state() if hasattr(v, "export_state") else v
            arrs["v%d_B" % i] = np.asarray(e["B"], np.float32)
            arrs["v%d_C" % i] = np.asarray(e["C"], np.uint8)
        if not arrs:
            continue
        arrs["n_views"] = np.asarray(len(views))
        if angles is not None:
            arrs["angles"] = np.asarray(angles, float)
        rel = "layers/%s.npz" % _safe(src)
        os.makedirs(os.path.join(d, "layers"), exist_ok=True)
        np.savez_compressed(os.path.join(d, rel), source=np.asarray(str(src)), **arrs)
        out_files["layers:%s" % src] = rel
    # 장면 물체
    if scene is not None:
        if hasattr(scene, "export_state"):
            scene = scene.export_state(time.time() if scene_now is None else scene_now)
        _write_json(os.path.join(d, "objects.json"), scene)
        out_files["objects"] = "objects.json"
    # 키프레임
    if keyframes:
        out_files["keyframes"] = _write_keyframes(d, keyframes)
    # 호출자가 준 파일 (occupancy · coverage …)
    for role, (rel, data) in (files or {}).items():
        rel = os.path.normpath(str(rel))
        if os.path.isabs(rel) or rel.startswith(".."):
            raise ValueError("맵 묶음 밖 경로는 쓸 수 없다: %s" % rel)
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p) or d, exist_ok=True)
        if isinstance(data, (bytes, bytearray)):
            with open(p, "wb") as f:
                f.write(data)
        elif isinstance(data, str):
            with open(p, "w", encoding="utf-8") as f:
                f.write(data)
        elif isinstance(data, dict):
            with open(p, "wb") as f:
                np.savez_compressed(f, **{k: np.asarray(v) for k, v in data.items()})
        elif isinstance(data, np.ndarray):
            with open(p, "wb") as f:
                np.save(f, data)
        else:
            raise TypeError("files[%s] 내용 형식을 모른다: %s" % (role, type(data).__name__))
        out_files[str(role)] = rel.replace(os.sep, "/")
    man = {"schema": SCHEMA, "zone": tmap.zone, "map_id": tmap.map_id, "saved_at_ms": now_ms,
           "created_at_ms": int(created_at_ms) if created_at_ms else now_ms, "voxel_m": tmap.voxel_m,
           "frame": FRAME,
           "sources": {str(k): {"provider": v.get("provider"), "T_map_rig": _mat(v.get("T_map_rig")),
                                "method": v.get("method"), "floor": _jsonable(v.get("floor"))}
                       for k, v in (sources or {}).items()},
           "files": out_files, "stats": _jsonable(dict(stats or {}, voxels=int(len(st["xyz"])))),
           "confirmed": bool(confirmed), "note": note or ""}
    _write_json(os.path.join(d, "manifest.json"), man)      # 마지막에 — manifest 가 있으면 다 쓴 판
    return man


def _write_keyframes(d, keyframes):
    import cv2
    kd = os.path.join(d, "keyframes")
    os.makedirs(kd, exist_ok=True)
    index, count = [], {}
    for kf in keyframes:
        if not isinstance(kf, dict):
            kf = dict(zip(("source", "bgr", "depth", "K", "T_rig_cam", "T_map_rig"), kf))
        src = str(kf["source"])
        i = count.get(src, 0)
        count[src] = i + 1
        stem = "%s_%d" % (_safe(src), i)
        rec = {"source": src, "i": i, "stem": stem, "T_map_rig": _mat(kf.get("T_map_rig"))}
        if kf.get("bgr") is not None:
            ok, buf = cv2.imencode(".jpg", np.asarray(kf["bgr"], np.uint8), [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
            if not ok:
                raise ValueError("키프레임 영상 부호화 실패: %s" % stem)
            with open(os.path.join(kd, stem + ".jpg"), "wb") as f:
                f.write(buf.tobytes())
        arrs = {}
        if kf.get("depth") is not None:
            arrs["depth"] = np.asarray(kf["depth"], np.float32).astype(np.float16)
        if kf.get("K") is not None:
            arrs["K"] = np.asarray(kf["K"], float)
        if kf.get("T_rig_cam") is not None:
            arrs["T_rig_cam"] = np.asarray(kf["T_rig_cam"], float).reshape(4, 4)
        if arrs:
            np.savez_compressed(os.path.join(kd, stem + ".npz"), **arrs)
        index.append(rec)
    _write_json(os.path.join(kd, "index.json"), index)
    return "keyframes/index.json"


# ---------------------------------------------------------------- 불러오기
class MapPackage:
    """불러온 한 판. 없는 것은 None (빈 목록 · 빈 dict)."""

    def __init__(self, path):
        self.path = path
        self.manifest = None
        self.background = None      # {xyz, rgb, hits, npts, src, has_color, srcs, poses}
        self.layers = {}            # 소스 → {"views": [{"shape","B","C"} 또는 None], "angles": 배열 또는 None}
        self.objects = None         # SceneObjects.export_state dict
        self.keyframes = []         # [{source, i, bgr, depth float32, K, T_rig_cam, T_map_rig}]
        self.files = {}             # 역할 → 절대 경로 (없는 파일이면 None)

    def file(self, role):
        return self.files.get(role)

    def source_T(self, name):
        """manifest 의 소스 T_map_rig (4x4) 또는 None."""
        s = ((self.manifest or {}).get("sources") or {}).get(name) or {}
        return None if s.get("T_map_rig") is None else np.asarray(s["T_map_rig"], float)

    def restore(self, tmap, *, base=False):
        """배경을 TwinMap 에 싣는다 (base=True 면 clear() 뒤에도 남는 고정 바탕) → 실은 복셀 수."""
        if self.background is None:
            return 0
        return tmap.load_state(self.background, base=base)


def load(pkg_dir):
    """한 판 → MapPackage, 판이 없으면 None. 판이 없고 <판>.old 가 있으면(바꿔 끼우다 죽음) 그것을 읽는다."""
    pkg_dir = os.path.abspath(str(pkg_dir)).rstrip(os.sep)
    if not os.path.isfile(os.path.join(pkg_dir, "manifest.json")) and \
            os.path.isfile(os.path.join(pkg_dir + ".old", "manifest.json")):
        pkg_dir = pkg_dir + ".old"
    if not os.path.isdir(pkg_dir):
        return None
    pkg = MapPackage(pkg_dir)
    pkg.manifest = _read_json(os.path.join(pkg_dir, "manifest.json"))
    roles = dict((pkg.manifest or {}).get("files") or {})
    for role, rel in roles.items():
        p = os.path.join(pkg_dir, rel)
        pkg.files[role] = p if os.path.exists(p) else None
    pkg.background = _load_background(pkg_dir, pkg.manifest)
    # 배경 층 — manifest 에 없어도 layers/ 폴더를 본다
    lay = {r[len("layers:"):]: p for r, p in pkg.files.items() if r.startswith("layers:") and p}
    ld = os.path.join(pkg_dir, "layers")
    if os.path.isdir(ld):
        for fn in sorted(os.listdir(ld)):
            p = os.path.join(ld, fn)
            if fn.endswith(".npz") and p not in lay.values():
                z = _read_npz(p)
                name = str(z["source"]) if z and "source" in z else fn[:-4]
                lay.setdefault(name, p)
    for name, p in lay.items():
        z = _read_npz(p)
        if not z:
            continue
        n = int(z["n_views"]) if "n_views" in z else 1 + max([int(k[1:].split("_")[0]) for k in z
                                                              if re.match(r"v\d+_B$", k)] or [-1])
        views = []
        for i in range(n):
            B = z.get("v%d_B" % i)
            views.append(None if B is None else {"shape": tuple(B.shape), "B": B, "C": z.get("v%d_C" % i)})
        pkg.layers[name] = {"views": views, "angles": z.get("angles")}
    pkg.objects = _read_json(os.path.join(pkg_dir, "objects.json"))
    pkg.keyframes = _load_keyframes(pkg_dir)
    return pkg


def _load_background(d, man):
    z = _read_npz(os.path.join(d, "background.npz"))
    if z is not None and "xyz" in z:
        poses = {}
        if "poses_json" in z:
            try:
                poses = json.loads(str(z["poses_json"]))
            except ValueError:
                poses = {}
        n = len(z["xyz"])
        return {"xyz": z["xyz"].astype(np.float32), "rgb": z.get("rgb"), "hits": z.get("hits"),
                "npts": z.get("npts"), "src": z.get("src"),
                "has_color": z.get("has_color", np.ones(n, bool)),
                "srcs": [str(s) for s in z.get("srcs", np.asarray(["base"]))], "poses": poses}
    p = os.path.join(d, "background.ply")          # 빠른 적재본이 없으면 PLY 로
    if os.path.isfile(p):
        try:
            xyz, rgb = read_ply(p)
        except (OSError, ValueError):
            return None
        return {"xyz": xyz.astype(np.float32), "rgb": rgb, "hits": None, "npts": None, "src": None,
                "has_color": np.ones(len(xyz), bool), "srcs": ["base"], "poses": {}}
    return None


def _load_keyframes(d):
    import cv2
    kd = os.path.join(d, "keyframes")
    index = _read_json(os.path.join(kd, "index.json"))
    if not isinstance(index, list):
        return []
    out = []
    for rec in index:
        try:
            src, i = rec["source"], int(rec["i"])
        except (KeyError, TypeError, ValueError):
            continue
        stem = rec.get("stem") or "%s_%d" % (_safe(src), i)
        jp = os.path.join(kd, stem + ".jpg")
        bgr = cv2.imread(jp, cv2.IMREAD_COLOR) if os.path.isfile(jp) else None
        z = _read_npz(os.path.join(kd, stem + ".npz")) or {}
        T = rec.get("T_map_rig")
        out.append({"source": src, "i": i, "bgr": bgr,
                    "depth": None if z.get("depth") is None else z["depth"].astype(np.float32),
                    "K": z.get("K"), "T_rig_cam": z.get("T_rig_cam"),
                    "T_map_rig": None if T is None else np.asarray(T, float)})
    return out


# ---------------------------------------------------------------- 찾기
def _pkg_info(p):
    m = _read_json(os.path.join(p, "manifest.json"))
    if not isinstance(m, dict):
        return None
    return {"path": p, "saved_at_ms": int(m.get("saved_at_ms") or 0), "confirmed": bool(m.get("confirmed")),
            "manifest": m}


def list_maps(root):
    """[{zone, map_id, path, work, versions[], saved_at_ms}] — 최근 저장 순."""
    out = []
    root = str(root)
    if not os.path.isdir(root):
        return out
    for zone in sorted(os.listdir(root)):
        zd = os.path.join(root, zone)
        if not os.path.isdir(zd):
            continue
        for mid in sorted(os.listdir(zd)):
            md = os.path.join(zd, mid)
            if not os.path.isdir(md):
                continue
            work = _pkg_info(os.path.join(md, "work")) or _pkg_info(os.path.join(md, "work.old"))
            vers = []
            vd = os.path.join(md, "versions")
            if os.path.isdir(vd):
                for v in sorted(os.listdir(vd)):
                    if re.match(r"v\d+$", v):
                        info = _pkg_info(os.path.join(vd, v))
                        if info:
                            vers.append(info)
            if not work and not vers:
                continue
            saved = max([i["saved_at_ms"] for i in vers] + [work["saved_at_ms"] if work else 0])
            out.append({"zone": zone, "map_id": mid, "path": md, "work": work["path"] if work else None,
                        "versions": [i["path"] for i in vers], "saved_at_ms": saved})
    out.sort(key=lambda r: r["saved_at_ms"], reverse=True)
    return out


def latest(root, zone, prefer="work", fallback=True):
    """구역의 가장 최근 판 경로. 없으면 None.

    prefer="work"      : 가장 최근에 저장된 맵의 work/ (없으면 그 맵의 마지막 확정 판) — 예전과 같음
    prefer="confirmed" : 확정 판이 있는 맵 가운데 가장 최근 것의 current (versions/current.json, 없으면 가장 큰 번호).
                         확정 판이 하나도 없으면 fallback=True 일 때 work 쪽으로, False 면 None
    """
    rows = [m for m in list_maps(root) if m["zone"] in (_safe(zone), zone)]
    if prefer == "confirmed":
        for m in rows:
            if m["versions"]:
                cur = _read_json(os.path.join(m["path"], "versions", "current.json")) or {}
                p = os.path.join(m["path"], "versions", str(cur.get("version") or ""))
                return p if cur.get("version") and p in m["versions"] else m["versions"][-1]
        if not fallback:
            return None
    elif prefer != "work":
        raise ValueError("prefer 는 work 또는 confirmed: %r" % (prefer,))
    for m in rows:
        if m["work"]:
            return m["work"]
        if m["versions"]:
            return m["versions"][-1]
    return None


class Checkpointer:
    """중간 저장 시각 도우미 — due(now) 가 every_s 마다 한 번 True (첫 부름은 시계만 맞춘다)."""

    def __init__(self, every_s):
        self.every_s = float(every_s or 0)
        self.last = None

    def due(self, now):
        if self.every_s <= 0:
            return False
        if self.last is None:
            self.last = now
            return False
        if now - self.last >= self.every_s:
            self.last = now
            return True
        return False

    def mark(self, now):
        """방금 저장했다 (종료 저장 등)."""
        self.last = now
