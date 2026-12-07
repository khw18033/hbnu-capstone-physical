"""사건 카드 — 장면 물체(scene_objects)의 변화 사건마다 '전 / 지금' 사진 한 쌍과 숫자 근거를 맵 폴더에 남긴다 (numpy · cv2 만).

맵 폴더 maps/<zone>/<map_id>/ 에 (판 work/vNNNN 밖 — 판을 다시 저장해도 지워지지 않게)
    events.jsonl            한 줄 = 사건 (덧붙이기만). VLM 작업자가 설명 줄(kind "note")을 덧붙인다
    events/<eid>_before.jpg 전 (배경 층 색)
    events/<eid>_after.jpg  지금 (이번 장 사진)
    events/<eid>_pair.jpg   왼쪽 전 · 오른쪽 지금, 위에 BEFORE / NOW, 물체 자리에 상자
판정은 숫자로만 (moved_m · area_m2 · zmax_m · depth_change_m). VLM 은 설명만 — vlm "pending" 인 사건은
Redis twin_events:<zone> 에도 낸다 (작업자가 받아 설명). 사람으로 본 물체는 사진을 남기지 않고 vlm "skip".

'전' 사진을 어디서 가져오나 (사건마다 배경 층이 바뀌는 때가 다르다)
- 나타남 · 이동 물체로 : 물체는 아직 움직임 층 — 지금 배경 층 색 C 가 곧 '전'
- 이동 시작            : 떠난 자리(frm)는 이미 치워져 C 가 빈 바닥 → BEFORE_LAG_S 전 C 사본
- 옮겨짐 · 배경이 됨    : 새 자리는 이미 배경으로 올라감 → 올라가기 전(PROMOTE_S + LINK_S) C 사본
옮겨짐 · 이동 시작은 frm(옛 자리)과 xy(새 자리)를 한 시야에 함께 담아 전/지금 둘 다에 두 상자(FROM 주황 ·
TO 초록)를 그린다 — '전'에는 옛 자리에 물체가 있고 새 자리는 비어 있고, '지금'은 반대. 한 시야에 안 들어가면
자리마다 한 줄씩 (위 = 옛 자리, 아래 = 새 자리) 쌓는다.
"""
from __future__ import annotations

import json
import os
import time
from collections import deque

import numpy as np

TYPES = ("옮겨짐", "나타남", "이동 시작", "이동 물체로", "배경이 됨")
TYPE_EN = {"옮겨짐": "moved", "나타남": "appeared", "이동 시작": "started moving", "이동 물체로": "mobile",
           "배경이 됨": "settled", "움직임": "moving", "사라짐": "removed"}
# 전 사진: 사건 시각에서 이만큼 앞선 배경 층 사본 (0 = 지금 배경 층). scene_layers PROMOTE_S 60 s ·
# scene_objects LINK_S 90 s 를 보고 정했다 — 옮겨짐은 옛 자리가 치워진 뒤 최대 90 s 안에, 새 자리에 60 s 머문 뒤에 난다
BEFORE_LAG_S = {"나타남": 0.0, "이동 물체로": 0.0, "이동 시작": 100.0, "옮겨짐": 160.0, "배경이 됨": 75.0}
SNAP_EVERY_S = 30.0     # 배경 층 사본 간격
SNAP_KEEP_S = 600.0     # 사본을 이만큼 쥔다 (6 시야 × 259² 기준 사본 하나 ~1 MB — 20 개 ~20 MB)
MIN_AREA_M2 = 0.05      # 이보다 작은 덩어리 사건은 카드로 만들지 않는다 (깊이 잡음)
MAX_PER_MIN = 6         # 1 분에 사진 카드 최대
MAX_SKIP_PER_MIN = 10   # 사람(사진 없음 · vlm skip) 줄은 따로 1 분에 이만큼
MAX_APPEAR_PER_MIN = 2  # 그 가운데 나타남 최대 (걸어 다니는 사람 · 잡음이 몫을 다 쓰지 않게)
DEDUPE_S = 300.0        # 같은 물체 · 같은 사건은 이 안에 한 번만
DEDUPE_M = 0.7          # 다른 번호라도 같은 사건이 이만큼 가까우면 같은 것 (나타남 — 자취가 끊겼다 다시 잡힘)
APPEAR_HOLD_S = 15.0    # 나타남은 이만큼 기다렸다가 아직 있고 사람이 아니면 카드 (scene 이 있을 때)
SEEN_S = 3.0            # 기다린 나타남은 이만큼 안에 다시 보였어야 (자취만 남은 것 버림)
SHOW_NOW = ("나타남", "이동 물체로")   # 지금 사진에 물체가 앞에 있어야 하는 사건 — 깊이 차가 없으면 버림
PERSON_FRAC = 0.25
PERSON_CHANGE_FRAC = 0.5   # 자른 사진의 바뀐 화소 가운데 사람 가리개가 이보다 많으면 사람 사건 (상자가 비껴도)
MIN_KNOWN = 0.5         # '전' 자른 사진에서 배경을 아는 화소가 이보다 적으면 사진 없이 (vlm skip)      # 물체 상자 안 사람 가리개 비율이 이보다 크면 사람
MIN_CROP_PX = 96        # 자른 사진 최소 변 (배경 층 해상도 화소)
MIN_SIDE_M = 0.4        # 물체 상자 최소 변 (m)
PAD = 0.35              # 상자 둘레 여백 (상자 변 비율)
OUT_H = 256             # 카드 사진 높이
TAU = 0.06              # 깊이 차 판정 (scene_layers TAU 와 같게)
REDIS_MAXLEN = 500
JPEG_Q = 90
COL_TO, COL_FROM = (60, 220, 60), (0, 150, 255)


def stream_key(zone):
    return "twin_events:%s" % zone


class EventCards:
    def __init__(self, map_dir, zone, map_id, source, *, redis=None, types=TYPES, min_area_m2=MIN_AREA_M2,
                 max_per_min=MAX_PER_MIN, log=print):
        self.map_dir, self.zone, self.map_id, self.source = str(map_dir), zone, map_id, source
        self.redis, self.types, self.min_area, self.max_per_min, self.log = redis, tuple(types), min_area_m2, \
            max_per_min, log
        self.snaps = deque()            # [(t, [C jpg bytes], [B float16])] 시야마다
        self.recent = deque()           # 최근 카드 [[t, type, id, xy, 사진?]] — 속도 · 겹침 막기
        self.held = []                  # 기다리는 나타남 [(t_release, event)]
        self.stats = {"written": 0, "images": 0, "skip": 0, "dedupe": 0, "rate": 0, "small": 0, "gone": 0,
                      "no_change": 0, "no_before": 0, "no_view": 0}
        self.n = self._last_number()

    # ---------------------------------------------------------------- 밖
    def handle(self, events, prov, T_map_rig, now_ms, scene=None):
        """이번 장 사건 → 쓴 사건 줄 목록. now_ms: 장 시각(ms, 녹화 재생이면 녹화 시각). scene: SceneObjects
        (있으면 나타남을 APPEAR_HOLD_S 기다렸다 아직 있는지 · 사람인지 보고 쓴다)"""
        now = float(now_ms) / 1000.0
        self._snapshot(prov, now)
        out = []
        todo = []
        for e in events or []:
            if e.get("type") not in self.types:
                continue
            if e["type"] == "나타남" and scene is not None:
                self.held.append((float(e.get("t", now)) + APPEAR_HOLD_S, e))
                continue
            todo.append(e)
        keep = []
        for tr, e in self.held:
            if now < tr:
                keep.append((tr, e))
                continue
            o = scene.objs.get(e.get("id")) if scene is not None else None
            if o is None or not o.get("alive") or now - float(o.get("t", now)) > SEEN_S:
                self.stats["gone"] += 1                 # 잠깐 나타났다 사라짐 (지나가는 사람 · 잡음)
                continue
            e = dict(e, xy=[round(float(v), 2) for v in o["xy"]], cls=o.get("cls") or e.get("cls"),
                     evidence=list(o.get("evidence") or e.get("evidence") or []))
            todo.append(e)
        self.held = keep
        for e in todo:
            if scene is not None and e.get("id") in scene.objs and scene.objs[e["id"]].get("cls"):
                e = dict(e, cls=scene.objs[e["id"]]["cls"])
            try:
                rec = self._one(e, prov, T_map_rig, now, now_ms)
            except Exception as ex:  # noqa: BLE001 — 카드 하나 실패로 지도가 멈추지 않게
                self.log("사건 카드 실패: %s" % ex)
                rec = None
            if rec is not None:
                out.append(rec)
        return out

    # ---------------------------------------------------------------- 안쪽
    def _last_number(self):
        p = os.path.join(self.map_dir, "events.jsonl")
        n = 0
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                        if d.get("kind") == "event":
                            n = max(n, int(str(d["eid"]).rsplit("-e", 1)[1]))
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue
        except OSError:
            pass
        return n

    def _snapshot(self, prov, now):
        Ls = getattr(prov, "_layers", None)
        if not Ls or any(L is None for L in Ls):
            return
        if self.snaps and now - self.snaps[-1][0] < SNAP_EVERY_S:
            return
        import cv2
        Cs, Bs = [], []
        for L in Ls:
            ok, buf = cv2.imencode(".jpg", L.C, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
            Cs.append(buf.tobytes() if ok else None)
            Bs.append(L.B.astype(np.float16))
        self.snaps.append((now, Cs, Bs))
        while self.snaps and now - self.snaps[0][0] > SNAP_KEEP_S:
            self.snaps.popleft()

    def _before_layer(self, prov, vi, t_ev, lag):
        """→ (C, B, 나이 s). lag 0 이면 지금 배경 층. 사본이 모자라면 가장 오래된 사본 (나이로 알린다)"""
        import cv2
        L = prov._layers[vi]
        if lag <= 0 or not self.snaps:
            return L.C, L.B, 0.0
        pick = None
        for s in self.snaps:
            if s[0] <= t_ev - lag:
                pick = s
        if pick is None:
            pick = self.snaps[0]
        C = cv2.imdecode(np.frombuffer(pick[1][vi], np.uint8), cv2.IMREAD_COLOR) if pick[1][vi] else L.C
        return C, pick[2][vi].astype(np.float32), max(0.0, t_ev - pick[0])

    def _gate(self, e, now):
        """속도 제한 · 겹침 막기 → None(통과) 또는 이유"""
        while self.recent and now - self.recent[0][0] > DEDUPE_S:
            self.recent.popleft()
        xy = np.asarray(e.get("xy") or [0, 0], float)
        for t, ty, oid, rxy, _ in self.recent:
            if ty == e["type"] and (oid == e.get("id") or np.hypot(*(xy - rxy)) < DEDUPE_M):
                return "dedupe"
        person = e.get("cls") == "person"              # 사진 없는 줄과 사진 카드는 몫을 따로 센다
        last = [r for r in self.recent if now - r[0] < 60.0 and r[4] == (not person)]
        if len(last) >= (MAX_SKIP_PER_MIN if person else self.max_per_min):
            return "rate"
        if e["type"] == "나타남" and sum(r[1] == "나타남" for r in last) >= MAX_APPEAR_PER_MIN:
            return "rate"
        return None

    def _one(self, e, prov, T_map_rig, now, now_ms):
        area = e.get("area")
        if area is not None and float(area) < self.min_area:
            self.stats["small"] += 1
            return None
        why = self._gate(e, now)
        if why:
            self.stats[why] += 1
            return None
        t_ev = float(e.get("t", now))
        self.recent.append([now, e["type"], e.get("id"), np.asarray(e.get("xy") or [0, 0], float),
                            e.get("cls") != "person"])
        self.n += 1
        eid = "%s-e%d" % (self.map_id, self.n)
        nums = {}
        if e.get("frm") is not None:
            nums["moved_m"] = round(float(np.hypot(*(np.subtract(e["xy"], e["frm"])))), 2)
        elif e.get("moved") is not None:
            nums["moved_m"] = round(float(e["moved"]), 2)
        if area is not None:
            nums["area_m2"] = round(float(area), 2)
        if e.get("zmax") is not None:
            nums["zmax_m"] = round(float(e["zmax"]), 2)
        rec = {"kind": "event", "eid": eid, "ts_ms": int(now_ms), "t": round(t_ev, 3), "type": e["type"],
               "id": e.get("id"), "xy": e.get("xy"), "cls": e.get("cls"), "evidence": list(e.get("evidence") or []),
               "numbers": nums, "source": self.source, "zone": self.zone, "map_id": self.map_id, "images": None,
               "vlm": "skip"}
        if e.get("frm") is not None:
            rec["frm"] = e["frm"]
        if e.get("why"):
            rec["why"] = e["why"]
        person = e.get("cls") == "person"
        if not person and T_map_rig is not None and getattr(prov, "_views", None) and getattr(prov, "_layers", None):
            card = self._card(e, prov, np.asarray(T_map_rig, float), t_ev)
            if card is None:
                self.stats["no_view"] += 1
            elif card.get("no_mask"):
                self.stats["no_mask"] = self.stats.get("no_mask", 0) + 1
                rec["evidence"].append("사람 가리개 없음 — 사진 안 남김")
            elif card.get("no_before") is not None:
                self.stats["no_before"] += 1
                rec["evidence"].append("전 배경 모름 (%.0f%%만 앎)" % (100 * card["no_before"]))
            elif card.get("no_change"):
                self.stats["no_change"] += 1
                self.n -= 1
                self.recent.pop()                          # 몫을 쓰지 않는다
                return None
            elif card.get("person"):
                person = True
                rec["evidence"].append("사람 가리개 %.0f%%" % (100 * card["person"]))
            else:
                nums.update(card["numbers"])
                rec["images"] = self._save(eid, card)
                rec["vlm"] = "pending"
                self.stats["images"] += 1
        if person:
            rec["cls"] = rec["cls"] or "person"
            self.recent[-1][4] = False                     # 사진 카드 몫은 돌려준다
            self.stats["skip"] += 1
        self._append(rec)
        self.stats["written"] += 1
        if rec["vlm"] == "pending" and self.redis is not None:
            try:
                self.redis.xadd(stream_key(self.zone), {"data": json.dumps(rec, ensure_ascii=False),
                                                        "dir": os.path.abspath(self.map_dir)},
                                maxlen=REDIS_MAXLEN, approximate=True)
            except Exception as ex:  # noqa: BLE001
                self.log("사건 XADD 실패: %s" % ex)
        return rec

    def _append(self, rec):
        os.makedirs(self.map_dir, exist_ok=True)
        with open(os.path.join(self.map_dir, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _save(self, eid, card):
        import cv2
        d = os.path.join(self.map_dir, "events")
        os.makedirs(d, exist_ok=True)
        out = {}
        for k in ("before", "after", "pair"):
            rel = "events/%s_%s.jpg" % (eid, k)
            cv2.imwrite(os.path.join(self.map_dir, rel), card[k], [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
            out[k] = rel
        return out

    # ---------------------------------------------------------------- 사진
    def _card(self, e, prov, T_map_rig, t_ev):
        """→ {before, after, pair, numbers} · {person: 비율} · None(담을 시야 없음)"""
        zmax = float(e.get("zmax") or 0.5)
        side = max(MIN_SIDE_M, float(np.sqrt(max(float(e.get("area") or 0.0), 0.0))))
        spots = []                                       # [(이름, xy, 색)] — 옛 자리 먼저
        if e.get("frm") is not None:
            spots.append(("FROM", e["frm"], COL_FROM))
        spots.append(("TO" if e.get("frm") is not None else "", e["xy"], COL_TO))
        T_rig_map = np.linalg.inv(T_map_rig)
        vi = _best_view(prov, T_rig_map, [s[1] for s in spots], zmax)
        rows = [(vi, spots)] if vi is not None else []
        if vi is None and len(spots) > 1:                # 한 시야에 안 들어간다 — 자리마다 한 줄
            for s in spots:
                v1 = _best_view(prov, T_rig_map, [s[1]], zmax)
                if v1 is not None:
                    rows.append((v1, [s]))
        if not rows:
            return None
        lag = BEFORE_LAG_S.get(e["type"], 0.0)
        befores, afters, nums = [], [], {}
        for vi, sp in rows:
            v, L = prov._views[vi], prov._layers[vi]
            h, w = L.C.shape[:2]
            boxes = [(nm, _box(v, T_rig_map, s_xy, side, zmax, w, h), col) for nm, s_xy, col in sp]
            boxes = [b for b in boxes if b[1] is not None]
            if not boxes:
                continue
            if v.get("person_mask") is None:            # 사람 가리개가 없다 (seg 모델 없음 · --no-mask-people) —
                return {"no_mask": True}                # 얼굴이 남을 수 있어 사진을 만들지 않는다 (근거 숫자만)
            frac = _person_frac(v.get("person_mask"), L, boxes[-1][1], w, h)    # 지금 자리(TO)에 사람이 있나
            if frac > PERSON_FRAC:
                return {"person": frac}
            C, Bb, age = self._before_layer(prov, vi, t_ev, lag)
            img = _hide_people(_resize(v["img"], w, h), v.get("person_mask"))   # 곁에 지나는 사람은 회색으로
            # 배경을 아직 모르는 화소는 회색 (지금 사진으로 채우면 지금 있는 사람 · 물체가 '전'에 끼어든다)
            before = np.where((Bb > 0)[..., None], C, np.uint8(110))
            crop = _crop_rect([b[1] for b in boxes], w, h)
            pc = _person_frac(v.get("person_mask"), L, crop, w, h)      # 자른 사진의 바뀐 화소가 대부분 사람이면
            if pc > PERSON_CHANGE_FRAC:                                  # (상자가 사람 옆으로 비껴도) 사람 사건
                return {"person": max(frac, pc)}
            cx0, cy0, cx1, cy1 = crop
            known = float((Bb[cy0:cy1, cx0:cx1] > 0).mean())
            if known < MIN_KNOWN:
                return {"no_before": known}                # 그때 배경을 아직 몰랐다 — 회색뿐인 '전'은 근거가 못 된다
            dch = _depth_change(Bb, getattr(L, "last_d", None), boxes[-1][1])
            if dch is not None:
                nums["depth_change_m"] = dch
            if len(boxes) > 1:
                d0 = _depth_change(Bb, getattr(L, "last_d", None), boxes[0][1])
                if d0 is not None:
                    nums["depth_change_from_m"] = d0
            if lag > 0:
                nums["before_age_s"] = round(age, 1)
            nums["view"] = int(vi)
            if e["type"] in SHOW_NOW and nums.get("depth_change_m") == 0.0:
                return {"no_change": True}                 # 지금 사진에 앞에 선 것이 없다 — 근거 없는 카드는 안 만든다
            befores.append(_draw(before, crop, boxes))
            afters.append(_draw(img, crop, boxes))
        if not befores:
            return None
        title = TYPE_EN.get(e["type"], "event")
        before, after = _stack(befores), _stack(afters)
        pair = _pair(before, after, "%s #%s" % (title, e.get("id")))
        return {"before": before, "after": after, "pair": pair, "numbers": nums}


# ---------------------------------------------------------------- 도움
def _project(v, T_rig_map, P):
    """지도 점 (N,3) → 시야 화소 (N,2), 앞에 있나 (N,)"""
    P = np.asarray(P, float).reshape(-1, 3)
    pr = P @ T_rig_map[:3, :3].T + T_rig_map[:3, 3]
    pc = pr @ np.asarray(v["R"], float)               # R: 카메라 → rig 회전 (T_rig_cam) — rig → 카메라는 R.T
    K = np.asarray(v["K"], float)
    z = pc[:, 2]
    zs = np.where(z > 1e-6, z, 1e-6)
    u = K[0, 0] * pc[:, 0] / zs + K[0, 2] - 0.5        # 광선 = (u + 0.5 - cx) / fx (mono360_depth 과 같게)
    vv = K[1, 1] * pc[:, 1] / zs + K[1, 2] - 0.5
    return np.stack([u, vv], 1), z > 0.1


def _best_view(prov, T_rig_map, xys, zmax):
    """모든 자리가 앞에 · 안에 보이는 시야 중 가장 가운데 → 번호 또는 None"""
    best, bs = None, None
    for vi, (v, L) in enumerate(zip(prov._views, prov._layers)):
        if L is None:
            continue
        h, w = L.C.shape[:2]
        P = [[x, y, 0.5 * zmax] for x, y in xys]
        uv, front = _project(_kv(v, w), T_rig_map, P)
        if not front.all():
            continue
        m = 0.06 * w
        if not ((uv[:, 0] > m) & (uv[:, 0] < w - m) & (uv[:, 1] > m) & (uv[:, 1] < h - m)).all():
            continue
        s = float(np.max(np.hypot(uv[:, 0] - w / 2, uv[:, 1] - h / 2)))
        if bs is None or s < bs:
            best, bs = vi, s
    return best


def _kv(v, w):
    """K 를 배경 층 해상도로 (provider 가 K 를 다른 크기로 줄 때)"""
    K = np.asarray(v["K"], float)
    kw = 2 * K[0, 2]
    if abs(kw - w) < 2:
        return v
    s = w / kw
    K2 = K.copy()
    K2[:2] *= s
    return {"R": v["R"], "K": K2}


def _box(v, T_rig_map, xy, side, zmax, w, h):
    """물체 상자 (바닥 정사각 side × 높이 zmax) 8 모서리 → 화소 상자 (x0, y0, x1, y1) 또는 None"""
    x, y = float(xy[0]), float(xy[1])
    s = side / 2
    P = [[x + a, y + b, z] for a in (-s, s) for b in (-s, s) for z in (0.0, max(zmax, 0.2))]
    uv, front = _project(_kv(v, w), T_rig_map, P)
    if not front.any():
        return None
    uv = uv[front]
    x0, y0 = np.clip(uv.min(0), 0, [w - 1, h - 1])
    x1, y1 = np.clip(uv.max(0), 0, [w - 1, h - 1])
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return int(x0), int(y0), int(np.ceil(x1)) + 1, int(np.ceil(y1)) + 1


def _crop_rect(boxes, w, h):
    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes); y1 = max(b[3] for b in boxes)
    pw, ph = PAD * (x1 - x0), PAD * (y1 - y0)
    x0, x1, y0, y1 = x0 - pw, x1 + pw, y0 - ph, y1 + ph
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    bw, bh = max(x1 - x0, min(MIN_CROP_PX, w)), max(y1 - y0, min(MIN_CROP_PX, h))
    x0, x1 = cx - bw / 2, cx + bw / 2
    y0, y1 = cy - bh / 2, cy + bh / 2
    # 가장자리에서는 밀어 넣는다 (크기는 지킨다)
    if x0 < 0:
        x1, x0 = x1 - x0, 0
    if x1 > w:
        x0, x1 = max(0, x0 - (x1 - w)), w
    if y0 < 0:
        y1, y0 = y1 - y0, 0
    if y1 > h:
        y0, y1 = max(0, y0 - (y1 - h)), h
    return int(x0), int(y0), int(np.ceil(x1)), int(np.ceil(y1))


def _depth_change(B, d, box):
    """상자 안 배경 깊이와 이번 장 깊이가 TAU 넘게 다른 화소의 |차| 중앙값 (m) 또는 None"""
    if B is None or d is None:
        return None
    B, d = np.asarray(B, np.float32), np.asarray(d, np.float32)
    if B.shape != d.shape:
        return None
    x0, y0, x1, y1 = box
    b, c = B[y0:y1, x0:x1], d[y0:y1, x0:x1]
    ok = (b > 0) & (c > 0) & np.isfinite(c)
    if ok.sum() < 10:
        return None
    diff = np.abs(c[ok] - b[ok])
    ch = diff > TAU * b[ok]
    if ch.sum() < 5:
        return 0.0
    return round(float(np.median(diff[ch])), 2)


def _person_frac(pm, L, box, w, h):
    """상자 안 사람 가리개 비율 — 바뀐 화소(배경과 깊이 차)가 충분하면 그 가운데 비율, 아니면 상자 전체 비율"""
    if pm is None:
        return 0.0
    import cv2
    pm = np.asarray(pm, bool)
    if pm.shape != (h, w):
        pm = cv2.resize(pm.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
    x0, y0, x1, y1 = box
    if y1 <= y0 or x1 <= x0:
        return 0.0
    m = pm[y0:y1, x0:x1]
    B, d = getattr(L, "B", None), getattr(L, "last_d", None)
    if B is not None and d is not None and np.shape(B) == np.shape(d) == (h, w):
        b, c = B[y0:y1, x0:x1], d[y0:y1, x0:x1]
        ch = (b > 0) & (c > 0) & (np.abs(c - b) > TAU * np.maximum(b, 1e-3))
        if ch.sum() >= 20:
            return float(m[ch].mean())
    return float(m.mean())


def _hide_people(img, pm):
    """사람 가리개(조금 넓혀)를 회색으로 — 사람 사건이 아닌 카드에 곁의 사람 얼굴이 남지 않게"""
    if pm is None:
        return img
    import cv2
    h, w = img.shape[:2]
    pm = np.asarray(pm, np.uint8)
    if pm.shape != (h, w):
        pm = cv2.resize(pm, (w, h), interpolation=cv2.INTER_NEAREST)
    if not pm.any():
        return img
    k = max(3, int(0.02 * w) | 1)
    m = cv2.dilate(pm, np.ones((k, k), np.uint8)) > 0
    out = img.copy()
    out[m] = 110
    return out


def _resize(img, w, h):
    import cv2
    img = np.asarray(img)
    return img if img.shape[:2] == (h, w) else cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)


def _draw(img, crop, boxes):
    """자르고 키워 상자를 그린다 → 높이 OUT_H"""
    import cv2
    x0, y0, x1, y1 = crop
    c = np.ascontiguousarray(img[y0:y1, x0:x1])
    s = OUT_H / max(1, c.shape[0])
    c = cv2.resize(c, (max(1, int(round(c.shape[1] * s))), OUT_H), interpolation=cv2.INTER_CUBIC)
    for nm, (bx0, by0, bx1, by1), col in boxes:
        p0 = (int((bx0 - x0) * s), int((by0 - y0) * s))
        p1 = (int((bx1 - x0) * s), int((by1 - y0) * s))
        cv2.rectangle(c, p0, p1, col, 2)
        if nm:
            cv2.putText(c, nm, (p0[0] + 3, max(14, p0[1] - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
    return c


def _stack(tiles):
    import cv2
    if len(tiles) == 1:
        return tiles[0]
    W = max(t.shape[1] for t in tiles)
    return np.vstack([cv2.copyMakeBorder(t, 0, 0, 0, W - t.shape[1], cv2.BORDER_CONSTANT, value=(0, 0, 0))
                      for t in tiles])


def _pair(before, after, title):
    """왼쪽 전 · 오른쪽 지금, 위 글자 띠 (cv2 는 한글이 안 되어 BEFORE / NOW)"""
    import cv2
    H = max(before.shape[0], after.shape[0])
    gap = 6
    W = before.shape[1] + gap + after.shape[1]
    band = 26
    out = np.zeros((H + 2 * band, W, 3), np.uint8)       # 위 띠 BEFORE / NOW · 아래 띠 사건 이름
    out[band:band + before.shape[0], :before.shape[1]] = before
    out[band:band + after.shape[0], before.shape[1] + gap:] = after
    f = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(out, "BEFORE", (6, 18), f, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(out, "NOW", (before.shape[1] + gap + 6, 18), f, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(out, title, (6, H + 2 * band - 8), f, 0.45, (180, 220, 255), 1, cv2.LINE_AA)
    return out
