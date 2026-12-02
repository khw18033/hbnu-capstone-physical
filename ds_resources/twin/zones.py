"""트윈 구역 경보 — 지도 위 다각형 구역에 지정한 물체(이름)가 들어오면 경보.

config/twin_zones.json (예: config/twin_zones.example.json):
  {"zones": [{"name": "작업대", "polygon": [[x, y], ...], "targets": ["person"], "color": [255, 160, 0]}]}
  좌표는 지도 좌표(m): 원점 = 첫 고정 카메라 바로 아래 바닥, x = 카메라 정면, y = 왼쪽.
  targets 가 비면 어떤 이름이든.
check(zones, labels 메시지) → kind "zones" 메시지. labels 의 "labels" 와 "tracks" 의 xyz 를 본다(x, y 만).
"""
from __future__ import annotations

import json
import time

DEFAULT_COLOR = [255, 160, 0]


def load(path):
    """→ [{name, polygon [[x,y]...], targets [이름], color [r,g,b]}]. 파일이 없거나 틀리면 예외."""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    items = raw.get("zones", []) if isinstance(raw, dict) else raw
    out = []
    for i, z in enumerate(items or []):
        poly = [[float(p[0]), float(p[1])] for p in z.get("polygon") or []]
        if len(poly) < 3:
            continue
        col = z.get("color") or DEFAULT_COLOR
        out.append({"name": str(z.get("name") or "zone%d" % (i + 1)), "polygon": poly,
                    "targets": [str(t) for t in z.get("targets") or []],
                    "color": [int(c) for c in col[:3]]})
    return out


def inside(x, y, poly):
    """점이 다각형 안인가 (짝홀 규칙, 오목 다각형도 된다)"""
    hit = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xc:
                hit = not hit
    return hit


def _things(labels_msg):
    for key in ("labels", "tracks"):
        for x in (labels_msg or {}).get(key) or []:
            xyz = x.get("xyz")
            if x.get("name") and xyz and len(xyz) >= 2:
                yield {"name": str(x["name"]), "source": x.get("source"), "xyz": list(xyz)}


def check(zones, labels_msg):
    """→ {"kind": "zones", ...}. 구역마다 alert 와 안에 든 것(hits)"""
    things = list(_things(labels_msg))
    out = []
    for z in zones or []:
        tg = set(z.get("targets") or [])
        hits = [t for t in things if (not tg or t["name"] in tg) and inside(t["xyz"][0], t["xyz"][1], z["polygon"])]
        out.append({"name": z["name"], "polygon": z["polygon"], "color": z.get("color") or DEFAULT_COLOR,
                    "alert": bool(hits), "hits": hits})
    return {"kind": "zones", "schema": "twin/1", "ts_ms": int(time.time() * 1000), "zones": out}
