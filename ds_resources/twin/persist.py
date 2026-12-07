"""러너와 맵 묶음(mapstore, twin_map/1) 사이 — 지금 실행의 상태를 한 판으로 모으고, 불러온 판을 실행에 되살린다.

저장 (save_now)
  - 배경: TwinMap 확정 복셀 (불러온 바탕 포함)
  - 소스 자세: 첫 고정 카메라와 놓인 둘째 이후 고정 카메라의 T_map_rig · 바닥 정보
  - 배경 층: 360 provider 의 화소별 배경 깊이 · 색 (_layers, angles)
  - 장면 물체 상태, 다시 찾기용 키프레임(지금 장의 views), 2D 이동 지도(ROS pgm/yaml), 바닥 칸(있으면)
  - stats: 장 수 · 복셀 · 바닥 품질 (inlier 가 낮으면 경고를 함께 적는다)
불러오기 (open_resume)
  - --resume latest | <판 폴더> → MapPackage. 배경은 TwinMap 의 고정 바탕(base)으로 싣는다.
  - 카메라가 옮겨졌는지는 바닥을 맞춘 뒤 reloc 으로 판단한다 (러너 쪽). 안 옮겨졌을 때만 배경 층 · 물체를 되살린다.
"""
from __future__ import annotations

import os
import time

import numpy as np

from ds_resources.twin import mapstore

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_ROOT = os.environ.get("DS_TWIN_MAPS") or os.path.join(REPO, "maps")   # 시험은 DS_TWIN_MAPS 로 임시 폴더에
STORE_VOXEL_M = 0.05           # 맵 묶음의 배경 복셀 (실행 지도 2.5 cm 를 합쳐 크기 약 1/4~1/8)
FLOOR_WARN_INLIER = 0.15        # 바닥 맞춤 inlier 가 이보다 낮으면 바닥을 잘못 잡았을 수 있다 (2026-12-04 지도에서 3 %)


def floor_check(floor, xyz=None):
    """바닥 품질 → (ok, 까닭 글). inlier 비율과, 점이 있으면 바닥 띠(|z|<0.08) 비율."""
    why = []
    r = (floor or {}).get("inlier_ratio")
    if r is not None and r < FLOOR_WARN_INLIER:
        why.append("바닥 맞춤 inlier %.0f%%" % (r * 100))
    if xyz is not None and len(xyz):
        z = np.asarray(xyz)[:, 2]
        # 바닥 봉우리: z=0 둘레 10 cm 칸의 점 수가 0.3~2 m 칸들의 중앙값보다 뚜렷이 많아야 (벽 · 천장이 큰 방도 같은 잣대)
        h, _ = np.histogram(z, bins=np.arange(-0.15, 2.05, 0.1))
        peak = float(h[:3].max())
        mid = float(np.median(h[4:])) or 1.0
        below = float(np.mean(z < -0.3))
        if peak < 1.5 * mid:
            why.append("바닥 봉우리 약함 (%.1f 배)" % (peak / mid))
        if below > 0.10:
            why.append("바닥 아래 점 %.0f%%" % (below * 100))
    return (not why), ", ".join(why)


def downsample_state(st, voxel_m=STORE_VOXEL_M):
    """TwinMap.export_state → 더 굵은 복셀로 합친 state (점 수 npts 로 가중 평균, hits 는 최대)"""
    xyz = np.asarray(st["xyz"], np.float64)
    if not len(xyz) or voxel_m <= float(st.get("voxel_m") or 0):
        return st
    w = np.maximum(np.asarray(st.get("npts", np.ones(len(xyz))), np.float64), 1)
    _, inv = np.unique(np.floor(xyz / voxel_m).astype(np.int64), axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    n = inv.max() + 1
    ws = np.bincount(inv, w, n)
    out = dict(st)
    out["xyz"] = np.stack([np.bincount(inv, w * xyz[:, k], n) for k in range(3)], 1) / ws[:, None]
    rgb = np.asarray(st["rgb"], np.float64)
    out["rgb"] = np.clip(np.stack([np.bincount(inv, w * rgb[:, k], n) for k in range(3)], 1) / ws[:, None],
                         0, 255).astype(np.uint8)
    out["npts"] = ws.astype(np.int64)
    hits = np.zeros(n, np.int32)
    np.maximum.at(hits, inv, np.asarray(st["hits"], np.int32))
    out["hits"] = hits
    first = np.full(n, -1, np.int64)                         # 소스 · 색 여부는 그 칸 첫 복셀의 것
    first[inv[::-1]] = np.arange(len(inv))[::-1]
    for k in ("src", "has_color"):
        if st.get(k) is not None:
            out[k] = np.asarray(st[k])[first]
    out["voxel_m"] = voxel_m
    return out


class MapSnapshot:
    """저장용으로 얼린 지도 — mapstore.save 가 부르는 것만 (export_state · to_ply · zone · map_id · voxel_m · voxels · count).
    러너는 이것만 만들고 넘긴다 (파일 쓰기는 뒤 스레드에서, 지도는 그동안 계속 쌓인다)"""

    def __init__(self, tmap, voxel_m=STORE_VOXEL_M):
        self.zone, self.map_id = tmap.zone, tmap.map_id
        self._st = tmap.export_state()                  # 여기까지만 러너 스레드에서 (배열 복사)
        self._want, self.voxel_m = voxel_m, float(tmap.voxel_m)

    def coarsen(self):
        """굵은 복셀로 합친다 (느림 — 쓰기 스레드에서)"""
        self._st = downsample_state(self._st, self._want)
        self.voxel_m = float(self._st.get("voxel_m") or self.voxel_m)
        return self

    def export_state(self):
        return self._st

    def voxels(self):
        return self._st["xyz"], self._st["rgb"], self._st.get("src")

    def count(self):
        return int(len(self._st["xyz"]))

    def to_ply(self, path):
        xyz, rgb = np.asarray(self._st["xyz"]), np.asarray(self._st["rgb"])
        rec = np.zeros(len(xyz), dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                         ("red", "u1"), ("green", "u1"), ("blue", "u1")])
        rec["x"], rec["y"], rec["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
        rec["red"], rec["green"], rec["blue"] = rgb[:, 0], rgb[:, 1], rgb[:, 2]
        head = ("ply\nformat binary_little_endian 1.0\ncomment ds_twin map=%s frame=map z-up voxel_m=%g\n"
                "element vertex %d\nproperty float x\nproperty float y\nproperty float z\n"
                "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
                % (self.map_id, self.voxel_m, len(rec)))
        with open(path, "wb") as f:
            f.write(head.encode("ascii"))
            f.write(rec.tobytes())
        return len(rec)


def occupancy_files(tmap, origins=None, keep=None):
    """지금 지도 → {"occupancy_pgm": …, "occupancy_yaml": …, "occupancy": …} 와 통계 (점이 없으면 빈 dict).
    origins: 시점 수평 자리 [(x, y), …] — 주면 광선으로 카메라와 관측 점 사이를 빈곳으로 (occupancy.grid)"""
    from ds_resources.twin import occupancy as oc
    xyz = tmap.voxels()[0]
    if len(xyz) < 100:
        return {}, {}
    g = oc.grid(np.asarray(xyz, np.float64), origins=origins)
    if keep is not None:
        keep["grid"] = g                                 # 완성도 계산용 (save_now 의 on_saved)
    pgm, yml = oc.to_ros(g, "occupancy.pgm")
    arrs = {"occ": g["occ"], "res": np.float32(g["res"]), "origin": np.asarray(g["origin"], np.float64)}
    if g.get("height_max") is not None:
        arrs["height_max"] = g["height_max"]
    return ({"occupancy_pgm": ("occupancy.pgm", pgm), "occupancy_yaml": ("occupancy.yaml", yml),
             "occupancy": ("occupancy.npz", arrs)}, oc.stats(g))


_writer = {"thread": None}


def save_now(pkg_dir, *, tmap, source, prov, T_map_rig, floor, extras=(), frame=None, scene=None, coverage=None,
             stats=None, log=print, background=False, origins=None, on_saved=None):
    """지금 상태를 pkg_dir 에 한 판으로 → manifest (실패하면 None, 지도는 계속).
    background=True: 상태만 얼려 두고 쓰기는 뒤 스레드에서 (앞 저장이 아직이면 이번은 건너뛴다) → "started" 또는 None
    origins: 시점 수평 자리 — 이동 지도의 광선 빈곳. on_saved(manifest, grid, layers): 다 쓴 뒤 (쓰는 스레드에서) 부른다"""
    if T_map_rig is None:
        return None
    th = _writer["thread"]
    if th is not None and th.is_alive():
        if background:
            log("맵 저장: 앞 저장이 아직 쓰는 중 — 이번은 건너뜀")
            return None
        th.join()                                       # 끝 저장은 앞 저장을 기다린다
    t0 = time.time()
    try:
        from ds_resources.twin import localize as lz
        sources = {source: {"provider": getattr(prov, "name", None), "T_map_rig": T_map_rig,
                            "method": "floor_plane", "floor": floor}}
        kfs = []
        if frame is not None:
            for bgr, depth, K, T_rc in lz.views_of(prov, frame):
                kfs.append((source, bgr, depth, K, T_rc, T_map_rig))
        for ex in extras:
            if getattr(ex, "T", None) is None:
                continue
            sources[ex.name] = {"provider": getattr(ex.prov, "name", None), "T_map_rig": ex.T,
                                "method": getattr(ex, "method", None)}
            try:
                for bgr, depth, K, T_rc in ex.views():
                    kfs.append((ex.name, bgr, depth, K, T_rc, ex.T))
            except Exception:  # noqa: BLE001 — 둘째 카메라 장이 없으면 키프레임만 빠진다
                pass
        layers = {}
        Ls = getattr(prov, "_layers", None)
        if Ls and any(L is not None for L in Ls):
            layers[source] = {"views": [L.export_state() if L is not None else None for L in Ls],
                              "angles": np.asarray(getattr(prov, "angles", []), np.float32)}
        snap = MapSnapshot(tmap)
        scene_st = scene.export_state(time.time()) if scene is not None else None
        st = dict(stats or {}, run_voxels=int(tmap.count()))
        t_freeze = time.time() - t0
    except Exception as e:  # noqa: BLE001 — 저장 실패로 지도가 멈추지 않게
        log("맵 저장 실패 (%s)" % e)
        return None

    def write():
        t1 = time.time()
        try:
            snap.coarsen()
            kept = {}
            files, occ_stats = occupancy_files(snap, origins=origins, keep=kept)
            if coverage is not None:
                files["coverage"] = ("coverage.json", __import__("json").dumps(coverage, ensure_ascii=False))
            ok, why = floor_check(floor, snap.voxels()[0])
            st.update({"occupancy": occ_stats, "floor_ok": ok, "floor_warning": why or None})
            man = mapstore.save(pkg_dir, tmap=snap, sources=sources, layers=layers, scene=scene_st,
                                keyframes=kfs, files=files, stats=st)
            log("맵 저장: %s (복셀 %d → 저장 %d · 키프레임 %d · 멈춤 %.1fs · 쓰기 %.1fs)%s" % (
                pkg_dir, st["run_voxels"], snap.count(), len(kfs), t_freeze, time.time() - t1,
                "" if ok else " — 바닥 경고: " + why))
            if on_saved is not None:
                try:
                    on_saved(man, kept.get("grid"), layers)
                except Exception as e:  # noqa: BLE001 — 완성도 · 제안 문제로 저장이 실패로 보이지 않게
                    log("맵 완성도 계산 실패 (%s)" % e)
            return man
        except Exception as e:  # noqa: BLE001
            log("맵 저장 실패 (%s)" % e)
            return None
    if not background:
        return write()
    import threading
    _writer["thread"] = threading.Thread(target=write, name="map-save", daemon=False)
    _writer["thread"].start()
    return "started"


def resolve(resume, root, zone):
    """--resume 값 → 판 폴더 또는 None.
    latest = 가장 최근 맵의 work/ · confirmed = 사람이 확정한 마지막 판 (versions/current.json, 없으면 None → 새 맵)"""
    if not resume:
        return None
    if resume == "latest":
        return mapstore.latest(root, zone)
    if resume == "confirmed":
        return mapstore.latest(root, zone, prefer="confirmed", fallback=False)
    return resume


def open_resume(resume, root, zone, log=print):
    """--resume → MapPackage 또는 None (없으면 새 맵이라고 알린다)"""
    path = resolve(resume, root, zone)
    pkg = mapstore.load(path) if path else None
    if pkg is None or pkg.manifest is None:
        log("이어 쓸 맵이 없다 (%s) — 새 맵으로 시작" % (resume,))
        return None
    m = pkg.manifest
    log("맵 불러옴: %s (map_id %s · 저장 %s · 복셀 %d · 키프레임 %d)" % (
        path, m.get("map_id"), time.strftime("%m-%d %H:%M", time.localtime((m.get("saved_at_ms") or 0) / 1000)),
        len(pkg.background["xyz"]) if pkg.background is not None else 0, len(pkg.keyframes)))
    return pkg


def restore_layers(prov, pkg, source):
    """안 옮겨진 카메라 — 배경 층을 provider 에 미리 넣는다 → 되살린 시야 수"""
    from ds_resources.twin.scene_layers import PixelLayers
    d = (pkg.layers or {}).get(source) or {}
    views = d.get("views") or []
    if not views:
        return 0
    Ls, n = [], 0
    for v in views:
        if v is None:
            Ls.append(None)
            continue
        L = PixelLayers(tuple(v["shape"])[:2] if v.get("shape") is not None else v["B"].shape)
        n += bool(L.load_state(v))
        Ls.append(L)
    prov._layers = Ls
    return n
