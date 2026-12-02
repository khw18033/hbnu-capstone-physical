"""Wi-Fi 신호(RSSI) — 기기 글 해석, 거리 모델, 삼변측량, 가림, 3D 창 그리기"""
import math
import time

import numpy as np

from ds_resources.twin import viewer_wifi as VW
from ds_resources.twin import wifi as W

IW = """IFACE=wlan0
Connected to aa:bb:cc:dd:ee:01 (on wlan0)
	SSID: LabNet
	freq: 5180
	signal: -58 dBm
	tx bitrate: 433.3 MBit/s
PROC=
---SCAN---
*:LabNet:AA\\:BB\\:CC\\:DD\\:EE\\:01:84:5180 MHz:540 Mbit/s
 :Other:AA\\:BB\\:CC\\:DD\\:EE\\:02:40:2412 MHz:130 Mbit/s
"""
NO_IW = """IFACE=wlan0
PROC=-45.
---SCAN---
 :K:11\\:22\\:33\\:44\\:55\\:66:89:2472 MHz:130 Mbit/s
*:S:04\\:42\\:1A\\:00\\:00\\:01:74:2447 MHz:540 Mbit/s
"""


def test_parse_with_iw_and_without_iw():
    a = W.parse(IW)
    assert a["connected"] and a["ssid"] == "LabNet" and a["bssid"] == "aa:bb:cc:dd:ee:01"
    assert a["signal_dbm"] == -58.0 and a["freq_mhz"] == 5180.0 and a["tx_mbps"] == 433.3
    assert {s["bssid"] for s in a["scan"]} == {"aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"}
    b = W.parse(NO_IW)                                   # iw 가 없는 기기(pi13 실측) — nmcli 사용 중 항목 + /proc 신호
    assert b["connected"] and b["ssid"] == "S" and b["signal_dbm"] == -45.0 and b["tx_mbps"] == 540.0
    assert b["freq_mhz"] == 2447.0 and len(b["scan"]) == 2


def test_trilateration_recovers_position_and_ring_with_one_ap(tmp_path):
    model = {"tx_dbm_1m": -40.0, "path_loss_n": 2.7}
    aps = [{"name": "A", "bssid": "a", "xyz": [0.0, 0.0, 2.0]}, {"name": "B", "bssid": "b", "xyz": [6.0, 0.0, 2.0]},
           {"name": "C", "bssid": "c", "xyz": [0.0, 5.0, 2.0]}]
    true = np.array([2.0, 1.5])

    def dbm(p):
        return -40.0 - 27.0 * math.log10(float(np.linalg.norm(true - np.array(p[:2]))))
    st = {"scan": [{"bssid": a["bssid"], "signal_dbm": dbm(a["xyz"])} for a in aps]}
    e = W.estimate(st, aps, model)
    assert e["method"] == "trilateration" and np.allclose(e["xyz"][:2], true, atol=0.1)
    one = W.estimate({"scan": [{"bssid": "a", "signal_dbm": -67.0}]}, aps, model)
    assert one["method"] == "ring" and one["center"] == [0.0, 0.0, 2.0] and abs(one["radius_m"] - 10.0) < 0.1
    assert W.estimate({"scan": []}, aps, model)["method"] == "none"
    p = tmp_path / "w.json"
    p.write_text('{"tx_dbm_1m": -38, "aps": [{"name": "X", "bssid": "AA:BB", "xyz": [1, 2, 3]}]}')
    got, m = W.load_aps(p)
    assert got[0]["bssid"] == "aa:bb" and m["tx_dbm_1m"] == -38.0 and m["path_loss_n"] == W.PATH_LOSS_N


def test_message_masks_network_names_by_default():
    st = W.parse(IW)
    msg = W.message({"ep-001": (time.time(), st), "pi12": (time.time(), {"error": "TimeoutExpired"})}, [],
                    {"tx_dbm_1m": -40.0, "path_loss_n": 2.7})
    ep = [d for d in msg["devices"] if d["source"] == "ep-001"][0]
    assert ep["ssid"] == "L*****" and ep["bssid"].endswith(":**:**:**") and ep["level"] == "강"
    assert ep["ap_dist_m"] > 0 and [d for d in msg["devices"] if d["source"] == "pi12"][0]["error"]
    shown = W.message({"ep-001": (time.time(), st)}, [], {"tx_dbm_1m": -40.0, "path_loss_n": 2.7}, show_ssid=True)
    assert shown["devices"][0]["ssid"] == "LabNet"


def test_viewer_draws_aps_bars_and_estimate():
    logged = []

    class RR:
        def __getattr__(self, k):
            return lambda *a, **kw: (k, a, kw)

        def log(self, path, x):
            logged.append((path, x[0]))
    msg = {"aps": [{"name": "A", "xyz": [0, 0, 2]}],
           "devices": [{"source": "ep-001", "signal_dbm": -58.0, "level": "강", "at": [1, 1, 0.2], "freq_mhz": 5180,
                        "est": {"method": "trilateration", "xyz": [2, 1.5, 0.05], "radius_m": 1.0}}]}
    VW.log(RR(), msg)
    paths = {p for p, _ in logged}
    # Wi-Fi 로 위치(AP · 추정 자리)를 그리지 않는다 — 신호 막대 · 시계열 · 신호 지도만 (2026-12-02)
    assert "map/wifi/aps/A" not in paths and "map/wifi/devices/ep-001/position" not in paths
    assert "map/wifi/devices/ep-001/bars/2" in paths and "hud/wifi/ep-001/dbm" in paths and "map/wifi_heat" in paths
