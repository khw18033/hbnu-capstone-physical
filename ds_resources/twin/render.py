"""지도를 그림으로 — numpy + opencv 만으로 점군을 투영해 z-버퍼로 찍는다 (Open3D 없이 사람이 보는 확인용).

  python -m ds_resources.twin.render <map.ply> <출력 폴더> [--summary summary.json]
  → top.png (위에서), oblique.png (비스듬히), front.png (카메라 뒤 위에서)
  python -m ds_resources.twin.render <map.ply> <출력 폴더> --no-clip      # 높이 자르기 없이
  python -m ds_resources.twin.render --compare a.ply b.ply <출력 폴더> [--labels A,B] [--max-range 4]
  → 같은 배경 · 같은 시점 · 같은 축척 · 높이 자르기 없이 나란히 (compare_<view>.png)
"""
from __future__ import annotations

import argparse
import json
import os

import cv2
import numpy as np

from .core import read_ply


def look_at(eye, target, up=(0, 0, 1)):
    """map 좌표 → 보는 카메라(광학) 좌표 R, t."""
    eye, target, up = (np.asarray(v, dtype=np.float64) for v in (eye, target, up))
    f = target - eye
    f /= np.linalg.norm(f)
    r = np.cross(f, up)
    if np.linalg.norm(r) < 1e-6:
        r = np.cross(f, (0, 1, 0))
    r /= np.linalg.norm(r)
    d = np.cross(f, r)                      # 아래
    R = np.stack([r, d, f])
    return R, -R @ eye


def splat(xyz, rgb, R, t, size=(1280, 800), fov_deg=60.0, ortho=None, radius=2):
    """원근(또는 ortho=m/화소 평행) 투영 + z-버퍼. 가까운 점이 이긴다."""
    w, h = size
    pc = xyz.astype(np.float64) @ R.T + t
    if ortho:
        u = pc[:, 0] / ortho + w / 2
        v = pc[:, 1] / ortho + h / 2
        z = pc[:, 2]
        ok = np.ones(len(pc), bool)
    else:
        f = (w / 2) / np.tan(np.deg2rad(fov_deg) / 2)
        z = pc[:, 2]
        ok = z > 0.05
        u = np.where(ok, pc[:, 0] * f / np.maximum(z, 1e-6) + w / 2, -1)
        v = np.where(ok, pc[:, 1] * f / np.maximum(z, 1e-6) + h / 2, -1)
    img = np.full((h, w, 3), 24, np.uint8)
    zbuf = np.full((h, w), np.inf)
    order = np.argsort(-z)                  # 먼 것부터 그리면 가까운 것이 덮는다
    ui, vi = np.round(u[order]).astype(int), np.round(v[order]).astype(int)
    col = rgb[order][:, ::-1]
    okk = ok[order]
    for du in range(-radius + 1, radius):
        for dv in range(-radius + 1, radius):
            uu, vv = ui + du, vi + dv
            m = okk & (uu >= 0) & (uu < w) & (vv >= 0) & (vv < h)
            img[vv[m], uu[m]] = col[m]
            zbuf[vv[m], uu[m]] = np.minimum(zbuf[vv[m], uu[m]], z[order][m])
    return img


def axes_overlay(img, R, t, size, fov_deg=60.0, ortho=None, length=1.0):
    """map 원점 축(x 빨강 · y 초록 · z 파랑) 과 1 m 바닥 격자."""
    w, h = size

    def proj(p):
        pc = R @ np.asarray(p, dtype=np.float64) + t
        if ortho:
            return int(pc[0] / ortho + w / 2), int(pc[1] / ortho + h / 2), True
        if pc[2] <= 0.05:
            return 0, 0, False
        f = (w / 2) / np.tan(np.deg2rad(fov_deg) / 2)
        return int(pc[0] * f / pc[2] + w / 2), int(pc[1] * f / pc[2] + h / 2), True

    for a in range(-6, 7):
        for p, q in (((a, -6, 0), (a, 6, 0)), ((-6, a, 0), (6, a, 0))):
            pu, qu = proj(p), proj(q)
            if pu[2] and qu[2]:
                cv2.line(img, pu[:2], qu[:2], (70, 70, 70), 1, cv2.LINE_AA)
    o = proj((0, 0, 0))
    for vec, c in (((length, 0, 0), (60, 60, 255)), ((0, length, 0), (60, 220, 60)), ((0, 0, length), (255, 120, 60))):
        e = proj(vec)
        if o[2] and e[2]:
            cv2.arrowedLine(img, o[:2], e[:2], c, 3, cv2.LINE_AA, tipLength=0.08)
    return img


def render_views(xyz, rgb, out_dir, cam_xyz=None, title="", clip=True):
    """clip=False 면 높이 자르기 없이 (다른 지도와 공정하게 견줄 때)."""
    os.makedirs(out_dir, exist_ok=True)
    size = (1280, 800)
    lo, hi = np.percentile(xyz, 2, axis=0), np.percentile(xyz, 98, axis=0)
    c = (lo + hi) / 2
    every = np.ones(len(xyz), bool)
    paths = {}
    # 위에서 (평행 투영, x 정면이 위쪽)
    span = max(hi[0] - lo[0], hi[1] - lo[1]) * 1.15
    scale = span / min(size)
    R = np.array([[0, -1, 0], [-1, 0, 0], [0, 0, -1]], dtype=np.float64)   # 영상 오른쪽 = -y, 아래 = -x
    t = -R @ np.array([c[0], c[1], 20.0])
    keep = xyz[:, 2] < 1.8 if clip else every                             # 천장 · 조명을 빼야 바닥 배치가 보인다
    img = splat(xyz[keep], rgb[keep], R, t, size, ortho=scale, radius=2)
    img = axes_overlay(img, R, t, size, ortho=scale)
    paths["top"] = os.path.join(out_dir, "top.png")
    _label(img, ("TOP (z<1.8 m)  " if clip else "TOP  ") + title)
    cv2.imwrite(paths["top"], img)
    tgt = np.array([c[0], c[1], 0.4])
    views = {"oblique": (np.array([-1.5, c[1] + 3.0, 3.6]), tgt, xyz[:, 2] < 2.0 if clip else every),  # 왼쪽 뒤 위
             "front": (np.array([-2.5, 0.0, 2.2]), np.array([c[0], 0.0, 0.6]), np.ones(len(xyz), bool))}
    for name, (eye, tgt, keep) in views.items():
        R, t = look_at(eye, tgt)
        img = splat(xyz[keep], rgb[keep], R, t, size, fov_deg=70, radius=2)
        img = axes_overlay(img, R, t, size, fov_deg=70)
        _label(img, "%s%s  %s" % (name.upper(), " (z<2.0 m)" if name == "oblique" and clip else "", title))
        paths[name] = os.path.join(out_dir, "%s.png" % name)
        cv2.imwrite(paths[name], img)
    return paths


COMPARE_VIEWS = {
    # 이름: (eye, target) map 좌표 — 원점 = 카메라 발밑, x = 카메라 정면. 두 지도 모두 같은 약속이라 같은 시점이다.
    "oblique": ((-2.0, 3.0, 3.2), (2.5, 0.0, 0.5)),
    "front": ((-1.2, 0.0, 1.6), (3.0, 0.0, 0.6)),
    "side": ((2.0, 6.0, 2.0), (2.0, 0.0, 0.6)),
}


def render_compare(maps, out_dir, *, size=(960, 640), extent_m=(-2.0, 6.0, -4.0, 4.0), max_range=None):
    """maps: [(이름, xyz, rgb)] → 같은 배경 · 같은 시점 · 같은 축척, 높이 자르기 없이 나란히 → {view: path}.
    top 은 x ∈ extent[0:2], y ∈ extent[2:4] 고정 평행 투영. max_range 를 주면 map 원점에서 수평 거리 그 안만."""
    os.makedirs(out_dir, exist_ok=True)
    w, h = size
    if max_range:
        maps = [(n, x[np.linalg.norm(x[:, :2], axis=1) <= max_range], c[np.linalg.norm(x[:, :2], axis=1) <= max_range])
                for n, x, c in maps]
    paths = {}
    x0, x1, y0, y1 = extent_m
    scale = max((x1 - x0) / h, (y1 - y0) / w)
    Rt = np.array([[0, -1, 0], [-1, 0, 0], [0, 0, -1]], dtype=np.float64)
    tt = -Rt @ np.array([(x0 + x1) / 2, (y0 + y1) / 2, 30.0])
    cams = {"top": (Rt, tt, scale)}
    for name, (eye, tgt) in COMPARE_VIEWS.items():
        R, t = look_at(eye, tgt)
        cams[name] = (R, t, None)
    for view, (R, t, ortho) in cams.items():
        panels = []
        for name, xyz, rgb in maps:
            img = splat(xyz, rgb, R, t, size, fov_deg=70, ortho=ortho, radius=2)
            img = axes_overlay(img, R, t, size, fov_deg=70, ortho=ortho)
            _label(img, "%s  %s  (%d pts, no height clip)" % (view.upper(), name, len(xyz)))
            panels.append(img)
        sep = np.full((h, 6, 3), 255, np.uint8)
        row = panels[0]
        for p in panels[1:]:
            row = np.hstack([row, sep, p])
        paths[view] = os.path.join(out_dir, "compare_%s.png" % view)
        cv2.imwrite(paths[view], row)
    return paths


def _label(img, text):
    cv2.putText(img, text, (14, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(img, "axes: x red (camera forward) / y green / z blue (up), grid 1 m",
                (14, img.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1, cv2.LINE_AA)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", help="<map.ply> <출력 폴더>  |  --compare 면 <a.ply> <b.ply> … <출력 폴더>")
    ap.add_argument("--title", default="")
    ap.add_argument("--no-clip", action="store_true", help="높이 자르기 없이")
    ap.add_argument("--compare", action="store_true", help="여러 지도를 같은 시점으로 나란히")
    ap.add_argument("--labels", help="쉼표로 나눈 이름들 (--compare)")
    ap.add_argument("--max-range", type=float)
    a = ap.parse_args(argv)
    if len(a.paths) < 2:
        ap.error("map.ply 와 출력 폴더가 필요하다")
    *plys, a.out_dir = a.paths
    if a.compare:
        labels = a.labels.split(",") if a.labels else \
            [os.path.basename(os.path.dirname(os.path.abspath(p))) for p in plys]
        maps = [(lb,) + tuple(read_ply(p)) for lb, p in zip(labels, plys)]
        print(json.dumps(render_compare(maps, a.out_dir, max_range=a.max_range), ensure_ascii=False))
        return
    if len(plys) != 1:
        ap.error("지도 하나만 (여럿이면 --compare)")
    xyz, rgb = read_ply(plys[0])
    paths = render_views(xyz, rgb, a.out_dir, title=a.title or "%d voxels" % len(xyz), clip=not a.no_clip)
    print(json.dumps(paths, ensure_ascii=False))


if __name__ == "__main__":
    main()
