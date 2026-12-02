"""Wi-Fi 신호(RSSI)로 링크 상태 판단 (2026-12-02) — 위치가 아니라 연결 품질에 쓴다.

  wifi_stream:<소스>   기기 Wi-Fi 상태 기록 (ds_resources/twin/wifi.py Collector — 자원 지킴이 · 트윈이 쓴다)
  ds_link:<소스>       지킴이가 몇 초마다 쓰는 링크 상태 JSON (60초 뒤 사라짐)
                       {dbm, median_dbm, trend_db_min, weak, level, ts}
쓰는 곳
  - tools/source_probe.py  끊긴 소스의 이유를 가른다: 끊기기 전 신호가 약했나(신호 약함) · 좋았나(기기 꺼짐 · 프로그램 멈춤)
  - ds_resources/controller.py  신호가 약한 소스는 입력 끊김 판단을 늦춰(15 → 45초) 잠깐 끊김에 다시 배치하지 않는다
  - 3D 창 Wi-Fi 신호 지도 (viewer_wifi)
"""
from __future__ import annotations

import json
import time

WEAK_DBM = -72.0          # 이보다 약하면 약함 (twin/wifi.level_of 의 「약」)
FALL_DB_MIN = -6.0        # 1분에 이만큼 넘게 떨어지면 나빠지는 중
WINDOW_S = 60.0
LINK_KEY = "ds_link:%s"
WIFI_STREAM = "wifi_stream:%s"
LINK_TTL_S = 60


def history(r, src, count=30):
    """wifi_stream:<소스> → [(시각 초, dBm)] 오래된 것부터 (신호를 못 읽은 기록은 뺀다)"""
    out = []
    try:
        rows = r.xrevrange(WIFI_STREAM % src, count=count)
    except Exception:  # noqa: BLE001
        return out
    for eid, f in reversed(rows or []):
        try:
            st = json.loads(f.get(b"data") or f.get("data"))
            dbm = st.get("signal_dbm")
            if dbm is None:
                continue
            t = int((eid.decode() if isinstance(eid, bytes) else eid).split("-")[0]) / 1000.0
            out.append((t, float(dbm)))
        except (ValueError, TypeError, AttributeError):
            continue
    return out


def state(hist, now=None, window=WINDOW_S):
    """[(시각, dBm)] → {dbm, age_s, median_dbm, trend_db_min, weak, falling, level} 또는 None"""
    if not hist:
        return None
    now = time.time() if now is None else now
    t_last, last = hist[-1]
    win = [(t, d) for t, d in hist if t >= t_last - window] or [hist[-1]]
    ds = sorted(d for _, d in win)
    med = ds[len(ds) // 2]
    trend = 0.0
    if len(win) >= 3 and win[-1][0] - win[0][0] >= 10:
        trend = (win[-1][1] - win[0][1]) / ((win[-1][0] - win[0][0]) / 60.0)
    falling = trend <= FALL_DB_MIN and last < WEAK_DBM + 6
    weak = med < WEAK_DBM or falling
    level = "강" if med >= -60 else ("중" if med >= WEAK_DBM else "약")
    return {"dbm": last, "age_s": round(now - t_last, 1), "median_dbm": med, "trend_db_min": round(trend, 1),
            "weak": bool(weak), "falling": bool(falling), "level": level, "ts": t_last}


def why_down(st):
    """끊긴 소스의 이유 한 줄 (링크 상태 → 글). 모르면 빈 글"""
    if not st:
        return ""
    if st["weak"]:
        return "끊기기 전 신호 약함 (%d dBm, %d초 전) — 신호가 약해 끊긴 것으로 보임 (가까이 옮기거나 AP 확인)" % (
            st["dbm"], st["age_s"])
    return "끊기기 전 신호 정상 (%d dBm, %d초 전) — 기기 꺼짐 · 프로그램 멈춤으로 보임" % (st["dbm"], st["age_s"])


def write(r, src, st):
    try:
        r.set(LINK_KEY % src, json.dumps(st), ex=LINK_TTL_S)
    except Exception:  # noqa: BLE001
        pass


def read(r, src):
    try:
        raw = r.get(LINK_KEY % src)
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None
