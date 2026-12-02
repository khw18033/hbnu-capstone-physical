#!/usr/bin/env python3
"""guard.py — 자원 지킴이: 실행 중 Redis · 서버 메모리 · GPU · CPU 가 터지지 않게 자동으로 관리한다 (2026-12-02).

런처가 실행할 때 창 하나(ds_guard)로 띄우고, 끌 때 같이 끈다. 몇 초마다 한 바퀴:

  1) Redis — 스트림마다 메모리 예산(기본 150 MB, Redis 가 70 % 넘게 차면 절반)을 넘으면 XTRIM 으로 오래된 항목만
     덜어 낸다. 최신 항목과 메시지 꼴은 그대로다(읽는 쪽은 최근 것만 본다). Redis 의 allkeys-lru 가 꽉 차서 스트림을
     통째로 지우는 일을 막는다.
  2) CPU — 무거운 보조 작업(트윈 지도 러너 · VLM)을 nice 10 으로 낮춰 데이터 서버 · 인지(실시간)가 먼저 돌게 한다.
  3) 부하 단계(pressure.py) — 2분 추세로 정상 · 주의 · 경고 · 위험을 정해 Redis ds_pressure 에 쓴다. 오케스트레이터가
     읽어 서버에 한도를 걸고 배치를 다시 계산한다(CPU 단계는 소스 파이로, GPU 는 fps 를 낮춤).
  4) 서버 메모리(MemAvailable) · GPU(nvidia-smi) — 위험 선을 연달아 넘으면 덜 중요한 창부터 끈다:
     상황 분석(VLM, ds_vlm*) → 디지털 트윈(ds_twin*). 데이터 서버 · 인지는 끄지 않는다. 끈 것은 창에 적는다.

기존 것을 쓴다: 창 끄기는 tools/ds_stop.sh(이름표 확인), GPU 는 twin.hud.nvidia_smi. 새 의존 없음.

  python -m ds_resources.guard --redis redis://127.0.0.1:6380/0
  python -m ds_resources.guard --once          # 한 바퀴만 (시험)
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from ds_resources import pressure

REPO = Path(__file__).resolve().parents[1]
PID_DIR = Path("/tmp/ds_launcher")
STREAM_PATTERNS = ("camera_stream:*", "vision_stream:*", "twin_stream:*", "vlm_stream:*")
STREAM_BUDGET_MB = 150.0          # 스트림 하나가 쥘 최대 메모리
STREAM_MIN_KEEP = 20              # 아무리 줄여도 남길 항목 수
REDIS_TIGHT = 0.70                # Redis 가 이만큼 차면 예산을 절반으로
NICE_NAMES = ("ds_twin", "ds_vlm")            # 보조 작업 — CPU 를 양보시킨다
SHED_ORDER = ("ds_vlm", "ds_twin")            # 위험할 때 끄는 차례 (데이터 서버 · 인지는 끄지 않는다)
RAM_MIN_MB = 1500                 # MemAvailable 이 이보다 적으면 위험
GPU_SPARE_MB = 200                # GPU 남은 것이 이보다 적으면 위험
DANGER_TICKS = 3                  # 위험이 이만큼 연달아 이어지면 하나 끈다


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- Redis
def trim_plan(usage_bytes, length, budget_mb, min_keep=STREAM_MIN_KEEP):
    """스트림 메모리 · 항목 수 · 예산 → 남길 항목 수 (줄일 필요 없으면 None)"""
    budget = budget_mb * 1e6
    if not usage_bytes or usage_bytes <= budget or length <= min_keep:
        return None
    keep = int(length * budget / float(usage_bytes))
    return max(min_keep, keep)


def redis_step(r, budget_mb=STREAM_BUDGET_MB, patterns=STREAM_PATTERNS):
    """→ [(키, 줄이기 전 MB, 남긴 항목 수)]"""
    try:
        info = r.info("memory")
        used, mx = float(info.get("used_memory") or 0), float(info.get("maxmemory") or 0)
    except Exception:  # noqa: BLE001
        return []
    if mx and used / mx >= REDIS_TIGHT:
        budget_mb = budget_mb / 2.0
    done = []
    for pat in patterns:
        for k in r.scan_iter(match=pat, count=500):
            try:
                if (r.type(k) or b"").decode() != "stream":
                    continue
                usage = r.memory_usage(k, samples=5) or 0
                n = r.xlen(k)
                keep = trim_plan(usage, n, budget_mb)
                if keep is None:
                    continue
                r.xtrim(k, maxlen=keep, approximate=True)
                done.append((k.decode() if isinstance(k, bytes) else k, round(usage / 1e6, 1), keep))
            except Exception:  # noqa: BLE001 — 한 키 문제로 멈추지 않는다
                continue
    return done


# ---------------------------------------------------------------- 창(이름표) · CPU · 끄기
def running(names_prefix):
    """이름표(/tmp/ds_launcher/<이름>.pid)가 살아 있는 것 → {이름: 묶음 번호}"""
    out = {}
    for f in sorted(PID_DIR.glob("*.pid")):
        name = f.stem
        if not any(name.startswith(p) for p in names_prefix):
            continue
        try:
            pid = int(f.read_text().split("\t", 1)[0])
            os.kill(pid, 0)
            out[name] = pid
        except (OSError, ValueError):
            continue
    return out


def group_pids(pgid):
    pids = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if os.getpgid(int(d.name)) == pgid:
                pids.append(int(d.name))
        except OSError:
            continue
    return pids


def nice_step(done, level=10):
    """보조 작업 묶음을 nice level 로 (한 번만) → 새로 낮춘 이름들"""
    new = []
    for name, pgid in running(NICE_NAMES).items():
        for pid in group_pids(pgid):
            if pid in done:
                continue
            try:
                os.setpriority(os.PRIO_PROCESS, pid, level)
                done.add(pid)
                if name not in new:
                    new.append(name)
            except OSError:
                continue
    return new


def shed_one(stop=None):
    """끄는 차례에서 지금 돌고 있는 첫 묶음을 끈다 → 끈 이름 또는 None"""
    alive = running(SHED_ORDER)
    for pre in SHED_ORDER:
        for name in sorted(alive):
            if name.startswith(pre):
                (stop or _ds_stop)(name)
                return name
    return None


def _ds_stop(name):
    subprocess.run([str(REPO / "tools" / "ds_stop.sh"), name], cwd=str(REPO), capture_output=True, timeout=60)


# ---------------------------------------------------------------- 메모리 · GPU
def mem_available_mb():
    try:
        for line in open("/proc/meminfo", encoding="utf-8"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


def gpu_free_mb():
    try:
        from ds_resources.twin.hud import nvidia_smi
        got = nvidia_smi()
    except Exception:  # noqa: BLE001
        got = None
    if not got:
        return None
    used, total = got
    return total - used


def server_sources():
    """데이터 서버가 받는 소스 — 이름표 ds_server.pid 의 명령줄 --on 뒤 이름들"""
    try:
        cmd = (PID_DIR / "ds_server.pid").read_text(encoding="utf-8").split("\t", 1)[1].split()
    except (OSError, IndexError):
        return []
    out, on = [], False
    for w in cmd:
        if w == "--on":
            on = True
            continue
        if on:
            if w.startswith("--"):
                break
            out.append(w)
    return out


class LinkWatch:
    """소스 기기 Wi-Fi 신호를 모아(twin/wifi.Collector, SSH 읽기만) 링크 상태(ds_link:<소스>)를 쓰고, 약해지면 알린다"""

    def __init__(self, r, every=10.0, log=log):
        self.r, self.every, self.log = r, every, log
        self.col, self.hosts, self.warned = None, {}, {}

    def step(self, now=None):
        from ds_resources import link
        try:
            from ds_resources import settings as st
            known = st.load_hosts() or {}
        except Exception:  # noqa: BLE001
            known = {}
        hosts = {s: known[s] for s in server_sources() if known.get(s)}
        if hosts != self.hosts:                         # 소스가 바뀌면 모으는 스레드를 새로
            if self.col is not None:
                self.col.close()
            self.col = None
            self.hosts = hosts
            if hosts:
                from ds_resources.twin import wifi
                self.col = wifi.Collector(hosts, every=self.every, r=self.r, log=self.log).start()
        out = {}
        for src in hosts:
            stt = link.state(link.history(self.r, src), now=now)
            if not stt:
                continue
            link.write(self.r, src, stt)
            out[src] = stt
            was = self.warned.get(src, False)
            if stt["weak"] and not was:
                self.log("신호 약함: %s %d dBm (1분 중앙값 %d, %+.0f dB/분) — 끊김 대비: 입력 끊김 판단을 늦춤" % (
                    src, stt["dbm"], stt["median_dbm"], stt["trend_db_min"]))
            elif was and not stt["weak"]:
                self.log("신호 회복: %s %d dBm" % (src, stt["dbm"]))
            self.warned[src] = stt["weak"]
        return out


def danger(ram_mb, gpu_mb, ram_min=RAM_MIN_MB, gpu_spare=GPU_SPARE_MB):
    """→ 위험 까닭 글 또는 None"""
    if ram_mb is not None and ram_mb < ram_min:
        return "서버 메모리 남은 %d MB" % ram_mb
    if gpu_mb is not None and gpu_mb < gpu_spare:
        return "GPU 남은 %d MB" % gpu_mb
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="자원 지킴이 — Redis · 메모리 · GPU · CPU 자동 관리")
    ap.add_argument("--redis", default="redis://127.0.0.1:6380/0")
    ap.add_argument("--every", type=float, default=5.0)
    ap.add_argument("--budget-mb", type=float, default=STREAM_BUDGET_MB, help="스트림 하나의 메모리 예산(MB)")
    ap.add_argument("--no-shed", action="store_true", help="위험해도 창을 끄지 않는다 (알리기만)")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    import redis
    r = redis.Redis.from_url(a.redis, socket_timeout=10)
    log("자원 지킴이 — 스트림 예산 %.0f MB, 메모리 하한 %d MB, GPU 여유 %d MB, 위험 %d번 이어지면 %s 차례로 끔"
        % (a.budget_mb, RAM_MIN_MB, GPU_SPARE_MB, DANGER_TICKS, " → ".join(SHED_ORDER)))
    niced, ticks, last_report, net_seen = set(), 0, 0.0, set()
    links = LinkWatch(r)
    press = pressure.Pressure()
    while True:
        for k, mb, keep in redis_step(r, a.budget_mb):
            log("Redis %s %.0f MB → 최근 %d개만 남김" % (k, mb, keep))
        for f in PID_DIR.glob("*.log"):                  # 실행 창 로그(ds_run.sh)는 20 MB 넘으면 뒤쪽 2 MB 만 남긴다
            try:
                if f.stat().st_size > 20e6:
                    with open(f, "rb") as fh:
                        fh.seek(-2_000_000, 2)
                        keep = fh.read()
                    with open(f, "wb") as fh:
                        fh.write(keep)
            except OSError:
                pass
        try:
            links.step()
        except Exception as e:  # noqa: BLE001 — 신호 모으기 문제로 지킴이가 멈추지 않게
            log("신호 확인 실패: %s" % e)
        for name in nice_step(niced):
            log("CPU 양보: %s 를 낮은 우선순위로 (실시간 처리 먼저)" % name)
        ram, gpu = mem_available_mb(), gpu_free_mb()
        ch = press.add(ram, gpu, press.sample_cpu(), gpu_pct=pressure.gpu_util())       # 2분 추세로 부하 단계 — 오케스트레이터가 배치를 다시 계산
        pressure.write(r, press.state())
        if ch:
            log("부하 단계 %s → %s: %s%s" % (pressure.NAMES[ch[0]], pressure.NAMES[ch[1]], press.why or "여유",
                                          " (2분 뒤 예상 메모리 %s MB · GPU 여유 %s MB)" % (
                                              press.pred.get("ram_mb"), press.pred.get("gpu_mb")) if ch[1] else ""))
        why = danger(ram, gpu)
        ticks = ticks + 1 if why else 0
        if why and ticks >= DANGER_TICKS:
            if a.no_shed:
                log("위험: %s (끄지 않음 --no-shed)" % why)
            else:
                name = shed_one()
                log("위험: %s → %s 끔" % (why, name) if name else "위험: %s — 끌 보조 작업이 없음" % why)
            ticks = 0
        if time.time() - last_report >= 60:
            last_report = time.time()
            try:                                           # VPN · MTU · WSL — 실행 중에 바뀌면(VPN 끊김 등) 알린다
                from ds_resources.preflight import _check_network
                now = {i["id"]: i for i in _check_network()}
                for iid in sorted(set(now) - net_seen):
                    log("네트워크: %s — %s" % (now[iid]["title"], now[iid]["detail"]))
                for iid in sorted(net_seen - set(now)):
                    log("네트워크: %s 해결됨" % iid)
                net_seen = set(now)
            except Exception:  # noqa: BLE001
                pass
            try:
                info = r.info("memory")
                rm = "%.2f / %.2f GB" % (info["used_memory"] / 1e9, (info.get("maxmemory") or 0) / 1e9)
            except Exception:  # noqa: BLE001
                rm = "?"
            log("상태: 메모리 남은 %s MB, GPU 남은 %s MB, Redis %s, 부하 %s" % (ram, gpu, rm, pressure.NAMES[press.level]))
        if a.once:
            return 0
        time.sleep(max(1.0, a.every))


if __name__ == "__main__":
    sys.exit(main())
