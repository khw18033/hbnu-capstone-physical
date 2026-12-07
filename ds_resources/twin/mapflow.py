"""맵 갱신 → 완성도 → 확정 제안 → 사람 확정 (러너가 쓰는 연결 고리).

자동 갱신(work/ 저장)이 끝날 때마다 completeness.measure 로 완성도를 재고, Proposer 가 「확정해도 될 만하다」고 하면
mapconfirm.propose 로 proposal.json 을 쓰고 twin_stream 에 kind "map_proposal" 을 낸다 (제안이 날 때만 — 최소
min_interval_s 간격, twin_stream 구독자(Robot-FMS) 보호). 확정은 사람이 한다:
  CLI  python -m ds_resources.twin.mapconfirm confirm --zone <zone> --by <이름>
  웹   Redis 스트림 twin_map_cmd:<zone> 에 {"data": {"cmd": "confirm"|"reject", "map_id", "by", "note",
       "expect_work_saved_at_ms"}} — 러너가 poll 로 읽어 처리하고 kind "map_confirmed" 를 낸다.
자동 확정은 없다.
"""
from __future__ import annotations

import time

from ds_resources.twin import completeness as cm
from ds_resources.twin import mapconfirm as mc
from ds_resources.twin import mapstore

STATUS_KEYS = ("score", "known_m2", "free_m2", "occ_m2", "free_ray_m2", "unknown_in_hull_ratio", "seen_ratio",
               "layer_known_ratio", "voxels", "change", "missing")


def brief(m):
    """measure 결과 → 메시지 · 요약용 작은 dict (occ_sig 같은 긴 값은 뺀다)"""
    return {k: m[k] for k in STATUS_KEYS if k in m and m[k] is not None}


def _diff_brief(d):
    if not d:
        return None
    o = d.get("occupancy") or {}
    out = {k: d[k] for k in ("against", "voxels_delta") if k in d}
    out.update({k: o[k] for k in ("unknown_to_known_m2", "known_to_unknown_m2", "free_to_occ_m2", "occ_to_free_m2")
                if k in o})
    return out


class MapFlow:
    brief = staticmethod(brief)

    def __init__(self, root, zone, send, redis=None, log=print, proposer=None):
        self.root, self.zone, self.send, self.r, self.log = root, zone, send, redis, log
        self.proposer = proposer or cm.Proposer()
        self.prev = None                      # 직전 measure (변화율)
        self.last = None                      # 마지막 measure
        self.confirmed = {}                   # map_id → (확정 판 경로, 배치 요약)
        self.cmd_last = "0-0"
        self.stats = {"measured": 0, "proposed": 0, "confirmed": 0, "rejected": 0, "cmd_errors": 0}
        if redis is not None:                 # 켜기 전 명령은 다시 하지 않는다
            try:
                got = redis.xrevrange(mc.cmd_key(zone), count=1)
                if got:
                    mid = got[0][0]
                    self.cmd_last = mid.decode() if isinstance(mid, bytes) else mid
            except Exception:  # noqa: BLE001
                pass

    def _confirmed_metrics(self, map_dir, map_id):
        """마지막 확정 판의 배치 요약 {"occ_sig"} — 확정 판의 바닥 격자에서 (CLI · 웹 어느 쪽으로 확정했든). 없으면 None"""
        v = mc.current_version(map_dir)
        if v is None:
            return None
        if self.confirmed.get(map_id, (None,))[0] != v:
            g = mc._load_occ(v)
            self.confirmed[map_id] = (v, {"occ_sig": cm.occ_signature(g)} if g is not None else None)
        return self.confirmed[map_id][1]

    def on_saved(self, map_id, *, grid, layers, coverage, voxels, now=None):
        """자동 갱신 한 번 끝 → 완성도 (그리고 제안이면 proposal.json + map_proposal). 쓰는 스레드에서 불린다"""
        now = time.time() if now is None else now
        map_dir = mapstore.map_dir(self.root, self.zone, map_id)
        lv = [v for d in (layers or {}).values() for v in (d.get("views") or []) if v is not None]
        m = cm.measure(occ_grid=grid, coverage=coverage, layers=lv or None, voxels=voxels, prev=self.prev)
        self.prev = self.last = m
        self.stats["measured"] += 1
        self.log("맵 완성도 %.0f%%%s" % (100 * float(m.get("score") or 0),
                                     (" — " + ", ".join(m["missing"])) if m.get("missing") else ""))
        prop = self.proposer.feed(m, now, confirmed=self._confirmed_metrics(map_dir, map_id))
        if prop is None:
            return None
        p = mc.propose(map_dir, m, prop["reason"], now_ms=int(now * 1000))
        self.stats["proposed"] += 1
        self.log("확정 제안: %s (사람이 확정 — python -m ds_resources.twin.mapconfirm confirm --zone %s --by <이름>)"
                 % (" · ".join(prop["reason"]), self.zone))
        self.send({"schema": "twin/1", "kind": "map_proposal", "zone": self.zone, "map_id": map_id,
                   "ts_ms": int(now * 1000), "work_saved_at_ms": p.get("work_saved_at_ms"),
                   "score": m.get("score"), "plateau": bool(prop.get("plateau")), "reason": prop["reason"],
                   "metrics": brief(m), "diff": _diff_brief(p.get("diff"))})
        return p

    def poll(self):
        """확정 · 거절 명령 (twin_map_cmd:<zone>) 처리 → 결과 목록. 기다리지 않는다"""
        if self.r is None:
            return []
        try:
            res, self.cmd_last = mc.poll(self.r, self.root, self.zone, self.cmd_last)
        except Exception as e:  # noqa: BLE001 — 명령 문제로 지도가 멈추지 않게
            self.log("맵 확정 명령 읽기 실패 (%s)" % e)
            return []
        for x in res:
            if not x.get("ok"):
                self.stats["cmd_errors"] += 1
                self.log("맵 확정 명령 거절: %s" % x.get("error"))
            elif x.get("cmd") == "confirm":
                self.stats["confirmed"] += 1
                self.proposer.reset()
                self.log("맵 확정: %s %s (%s)" % (x.get("map_id"), x.get("version"), x.get("by")))
            elif x.get("cmd") == "reject":
                self.stats["rejected"] += 1
                self.proposer.reset()
                self.log("맵 확정 제안 거절 (%s)" % x.get("by"))
            self.send({"schema": "twin/1", "kind": "map_confirmed", "zone": self.zone,
                       "ts_ms": int(time.time() * 1000), **{k: x.get(k) for k in
                                                            ("ok", "cmd", "map_id", "version", "by", "error")}})
        return res
