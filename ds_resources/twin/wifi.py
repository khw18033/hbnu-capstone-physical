"""기기 Wi-Fi 신호(RSSI) — 연결 정보 · 신호 세기 · 신호로 추정한 위치를 트윈 지도에.

수집: 기기(파이)에 SSH 키로 들어가 읽기만 한다 (sources._ssh 와 같은 방식, 비밀번호 없음).
  iw dev <wlan> link                       연결된 AP: SSID · BSSID · 주파수 · 신호(dBm) · 전송 속도
  nmcli -t ... dev wifi list --rescan no   주변 AP 캐시 목록(다시 훑지 않는다): BSSID · SSID · 신호(%)
  → Redis wifi_stream:<소스> 에 JSON 한 건 (최근 100)

위치 추정: config/twin_wifi.json 에 AP 위치(지도 좌표, m)를 적어 두면 거리-감쇠 모델
  RSSI = tx_dbm_1m - 10·n·log10(d)  →  d = 10^((tx_dbm_1m - RSSI) / (10·n))
  AP 셋 이상 → 바닥 평면 삼변측량(가중 최소제곱), 하나 · 둘 → 가장 센 AP 둘레 고리(그 거리 어딘가).
  실내 RSSI 는 벽 · 사람 · 방향에 따라 몇 dB 씩 흔들린다 — 추정 위치는 「대략」이고 오차 반지름을 함께 낸다.

kind "wifi" 메시지 (twin_stream):
  {"kind":"wifi","schema":"twin/1","ts_ms","aps":[{"name","xyz"}],
   "devices":[{"source","ssid","bssid","signal_dbm","level":"강|중|약","freq_mhz","tx_mbps","age_s",
               "est":{"method":"trilateration|ring|none","xyz":[x,y,z]|null,"radius_m","center":[x,y,z]|null,"aps":[이름]}}]}
SSID · BSSID 는 기본으로 가린다(영상에 네트워크 이름이 드러나지 않게). --wifi-show-ssid 면 그대로.

설정 예 (config/twin_wifi.example.json):
  {"tx_dbm_1m": -40, "path_loss_n": 2.7,
   "aps": [{"name": "AP 1", "bssid": "aa:bb:cc:dd:ee:01", "xyz": [2.0, 1.0, 2.2]}]}
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
APS_PATH = REPO / "config" / "twin_wifi.json"
STREAM = "wifi_stream:%s"
MAXLEN = 100
TX_DBM_1M = -40.0
PATH_LOSS_N = 2.7
CMD = ("w=$(iw dev 2>/dev/null | awk '/Interface/{print $2; exit}'); "
       "[ -z \"$w\" ] && w=$(awk 'NR>2{sub(\":\",\"\",$1); print $1; exit}' /proc/net/wireless 2>/dev/null); "
       "w=${w:-wlan0}; echo IFACE=$w; iw dev $w link 2>/dev/null; "
       "echo PROC=$(awk -v w=\"$w:\" '$1==w{print $4}' /proc/net/wireless 2>/dev/null); echo ---SCAN---; "
       "nmcli -t -f IN-USE,SSID,BSSID,SIGNAL,FREQ,RATE dev wifi list --rescan no 2>/dev/null | head -40")


def level_of(dbm):
    if dbm is None:
        return None
    return "강" if dbm >= -60 else ("중" if dbm >= -72 else "약")


def parse(text):
    """기기에서 읽은 글 → {iface, connected, ssid, bssid, freq_mhz, signal_dbm, tx_mbps, scan:[{bssid, ssid, signal_dbm, in_use}]}"""
    link, _, scan = (text or "").partition("---SCAN---")
    out = {"iface": None, "connected": False, "ssid": None, "bssid": None, "freq_mhz": None, "signal_dbm": None,
           "tx_mbps": None, "scan": []}
    m = re.search(r"IFACE=(\S+)", link)
    out["iface"] = m.group(1) if m else None
    m = re.search(r"Connected to ([0-9a-fA-F:]{17})", link)
    if m:
        out["connected"], out["bssid"] = True, m.group(1).lower()
    for key, pat, cast in (("ssid", r"SSID:\s*(.+)", str), ("freq_mhz", r"freq:\s*([\d.]+)", float),
                           ("signal_dbm", r"signal:\s*(-?[\d.]+)\s*dBm", float),
                           ("tx_mbps", r"tx bitrate:\s*([\d.]+)", float)):
        m = re.search(pat, link)
        if m:
            out[key] = cast(m.group(1).strip())
    m = re.search(r"PROC=(-?[\d.]+)", link)              # iw 가 없는 기기 — 커널이 주는 연결 신호(dBm)
    proc_dbm = float(m.group(1)) if m else None
    for line in scan.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"(?<!\\):", line)                   # nmcli -t 는 BSSID 안의 : 를 \: 로 적는다
        if len(parts) < 5:
            continue
        in_use, ssid, bssid, sig, freq = parts[0], parts[1], parts[2].replace("\\:", ":").lower(), parts[3], parts[4]
        rate = parts[5] if len(parts) > 5 else ""
        try:
            pct = float(sig)
        except ValueError:
            continue
        item = {"bssid": bssid, "ssid": ssid.replace("\\:", ":"), "signal_dbm": round(pct / 2.0 - 100.0, 1),
                "in_use": in_use.strip() == "*", "freq": freq.split()[0] if freq else None}
        out["scan"].append(item)
        if item["in_use"] and not out["connected"]:     # iw 가 없으면 nmcli 의 사용 중 항목이 연결 정보
            out.update(connected=True, ssid=item["ssid"], bssid=bssid)
            try:
                out["freq_mhz"] = float(item["freq"]) if item["freq"] else None
                out["tx_mbps"] = float(rate.split()[0]) if rate else None
            except ValueError:
                pass
            out["signal_dbm"] = proc_dbm if proc_dbm is not None else item["signal_dbm"]
            if proc_dbm is not None:
                item["signal_dbm"] = proc_dbm
    if out["connected"] and out["bssid"] and not any(s["bssid"] == out["bssid"] for s in out["scan"]) \
            and out["signal_dbm"] is not None:
        out["scan"].append({"bssid": out["bssid"], "ssid": out["ssid"], "signal_dbm": out["signal_dbm"], "in_use": True,
                            "freq": out["freq_mhz"]})
    return out


def read(host, ssh=None, timeout=10):
    """그 기기의 Wi-Fi 상태 (parse 결과) — SSH 키로 읽기만. 실패면 {"error": 까닭}"""
    if ssh is None:
        from ds_resources.twin.sources import _ssh as ssh
    try:
        r = ssh(host, CMD, timeout=timeout)
    except Exception as e:  # noqa: BLE001 — 꺼진 기기 · 시간 초과
        return {"error": type(e).__name__}
    if getattr(r, "returncode", 1) != 0 and not getattr(r, "stdout", ""):
        return {"error": (getattr(r, "stderr", "") or "ssh 실패").strip()[:120]}
    return parse(r.stdout)


def load_aps(path=None):
    """→ (aps [{name, bssid, ssid, xyz}], model {tx_dbm_1m, path_loss_n}). 파일이 없으면 ([], 기본 모델)"""
    model = {"tx_dbm_1m": TX_DBM_1M, "path_loss_n": PATH_LOSS_N}
    p = Path(path) if path else APS_PATH
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], model
    model["tx_dbm_1m"] = float(doc.get("tx_dbm_1m", TX_DBM_1M))
    model["path_loss_n"] = float(doc.get("path_loss_n", PATH_LOSS_N))
    aps = []
    for a in doc.get("aps") or []:
        try:
            aps.append({"name": str(a.get("name") or a.get("bssid") or "AP"), "bssid": (a.get("bssid") or "").lower(),
                        "ssid": a.get("ssid"), "xyz": [float(v) for v in a["xyz"]]})
        except (KeyError, TypeError, ValueError):
            continue
    return aps, model


def load_devices(path=None):
    """AP 위치 파일의 "devices": {소스: {"xyz": [x,y,z], "method": "feature_match"...}} — 지도에 놓인 고정 기기(기준점).
    트윈 러너가 위치를 모르는 기기(지도 밖 고정 카메라 등)도 그 자리에 신호를 표시한다"""
    p = Path(path) if path else APS_PATH
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in (doc.get("devices") or {}).items():
        try:
            out[str(k)] = [float(c) for c in (v.get("xyz") if isinstance(v, dict) else v)]
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def distance_m(dbm, model):
    return 10.0 ** ((model["tx_dbm_1m"] - float(dbm)) / (10.0 * model["path_loss_n"]))


def estimate(state, aps, model):
    """한 기기의 Wi-Fi 상태 → 추정 위치 {method, xyz, radius_m, center, aps}"""
    none = {"method": "none", "xyz": None, "radius_m": None, "center": None, "aps": []}
    if not state or not aps:
        return none
    by_bssid = {a["bssid"]: a for a in aps if a.get("bssid")}
    obs = []
    for s in state.get("scan") or []:
        a = by_bssid.get((s.get("bssid") or "").lower())
        if a is not None and s.get("signal_dbm") is not None:
            obs.append((a, float(s["signal_dbm"])))
    if not obs:
        return none
    obs.sort(key=lambda t: -t[1])
    if len(obs) < 3:
        a, dbm = obs[0]
        return {"method": "ring", "xyz": None, "radius_m": round(distance_m(dbm, model), 2), "center": a["xyz"],
                "aps": [a["name"]]}
    P = np.array([a["xyz"][:2] for a, _ in obs], np.float64)
    d = np.array([distance_m(dbm, model) for _, dbm in obs], np.float64)
    w = 1.0 / np.maximum(d, 0.5) ** 2                          # 가까운(센) AP 를 더 믿는다
    # |x - p_i|^2 = d_i^2 를 첫 식에서 빼서 선형화 → 가중 최소제곱
    A = 2.0 * (P[1:] - P[0])
    b = (d[0] ** 2 - d[1:] ** 2) + (P[1:] ** 2).sum(1) - (P[0] ** 2).sum()
    W = np.sqrt(w[1:])[:, None]
    try:
        xy, *_ = np.linalg.lstsq(A * W, b * W[:, 0], rcond=None)
    except np.linalg.LinAlgError:
        return none
    for _ in range(10):                                        # 가우스-뉴턴으로 원래 식에 다듬기
        diff = xy - P
        r = np.linalg.norm(diff, axis=1)
        J = diff / np.maximum(r, 1e-6)[:, None]
        res = r - d
        step, *_ = np.linalg.lstsq(J * np.sqrt(w)[:, None], -res * np.sqrt(w), rcond=None)
        xy = xy + step
        if np.linalg.norm(step) < 1e-3:
            break
    resid = np.linalg.norm(xy - P, axis=1) - d
    return {"method": "trilateration", "xyz": [round(float(xy[0]), 3), round(float(xy[1]), 3), 0.05],
            "radius_m": round(float(max(0.5, np.sqrt(np.mean(resid ** 2)))), 2), "center": None,
            "aps": [a["name"] for a, _ in obs]}


def _mask(v, show):
    if v is None or show:
        return v
    v = str(v)
    return (v[:1] + "*" * max(0, len(v) - 1)) if v else v


def message(states, aps, model, show_ssid=False, now=None):
    """{소스: (읽은 시각, 상태)} → kind "wifi" 메시지"""
    now = time.time() if now is None else now
    devs = []
    for src, (ts, st) in sorted(states.items()):
        if not st or st.get("error"):
            devs.append({"source": src, "error": (st or {}).get("error", "읽지 못함"), "age_s": round(now - ts, 1)})
            continue
        devs.append({"source": src, "ssid": _mask(st.get("ssid"), show_ssid),
                     "bssid": st.get("bssid") if show_ssid else (st.get("bssid")[:8] + ":**:**:**" if st.get("bssid") else None),
                     "signal_dbm": st.get("signal_dbm"), "level": level_of(st.get("signal_dbm")),
                     "freq_mhz": st.get("freq_mhz"), "tx_mbps": st.get("tx_mbps"), "age_s": round(now - ts, 1),
                     "ap_dist_m": None if st.get("signal_dbm") is None else round(distance_m(st["signal_dbm"], model), 1),
                     "n_aps_seen": len(st.get("scan") or []), "est": estimate(st, aps, model)})
    return {"kind": "wifi", "schema": "twin/1", "ts_ms": int(now * 1000),
            "aps": [{"name": a["name"], "xyz": a["xyz"]} for a in aps], "devices": devs}


class Collector:
    """기기마다 every 초에 한 번 Wi-Fi 를 읽는 스레드. latest = {소스: (시각, 상태)}. Redis 가 있으면 wifi_stream 에도"""

    def __init__(self, hosts, every=5.0, r=None, ssh=None, log=print):
        self.hosts, self.every, self.r, self.ssh, self.log = dict(hosts), float(every), r, ssh, log
        self.latest = {}
        self.stop = threading.Event()
        self.thread = None

    def once(self):
        for src, host in self.hosts.items():
            st = read(host, ssh=self.ssh)
            self.latest[src] = (time.time(), st)
            if self.r is not None and not st.get("error"):
                try:
                    self.r.xadd(STREAM % src, {"data": json.dumps(st, ensure_ascii=False)}, maxlen=MAXLEN, approximate=True)
                except Exception:  # noqa: BLE001
                    pass

    def start(self):
        def run():
            while not self.stop.is_set():
                t0 = time.time()
                self.once()
                self.stop.wait(max(0.5, self.every - (time.time() - t0)))
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.stop.set()
