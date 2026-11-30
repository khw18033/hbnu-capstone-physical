#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_device.py — 기기 단계 모델을 실제 파이에서 잰다 (2026-11-30).

노드 하나에 모델 하나씩 **차례로** 일회성 파드를 띄워 vision/device_stage.py 를 돌리고, 그 파드가 Redis 에 내는
결과(device_stage:<소스>:<기능>)로 fps · 처리 ms(p50 · p90) · 추론 ms · RSS · CPU% 를, 같은 동안 SSH 로 읽은
SoC 온도(vcgencmd · thermal_zone)로 최고 온도를 낸다. 결과는 JSON 하나(--out)에 노드 · 모델별로 쌓는다.

파드는 orchestrator/k3s_executor.py 가 만드는 것과 같은 모양이다 — 노드 고정(kubernetes.io/hostname),
ds.role taint 견딤, PriorityClass ds-vision-low, 기능 계약의 기기 단계 cpu_m · mem_mb 를 limits 로(그래서 스레드는
DS_CPU_M 으로 정해진다). 다른 점: 라벨 app=ds-bench(컨트롤러가 손대지 않게), restartPolicy Never(OOM 이면 그대로
남아 원인을 읽는다), --fps 5(계약 상한 — 처리 여력을 보려고), 소스 이름 bench-<노드>(실제 스트림과 섞이지 않게).

  python orchestrator/cluster/bench_device.py --nodes pi7 pi13 pi12 --seconds 30 \
      --redis redis://100.64.0.1:6380/15 --out orchestrator/cluster/bench_<날짜>.json \
      --camera pi7=http://<카메라 파이>:8090/stream/1      # 카메라가 없는 노드만 다른 파이 영상을 받는다

지키는 것: 실제 Redis db 0 을 쓰지 않는다(--redis 의 db 가 0 이면 멈춘다). 카메라 송출 · 로봇 서비스는 건드리지 않는다
(파드만 띄우고 지운다). 온도가 --temp-stop(기본 75 °C)을 넘으면 그 노드의 남은 모델을 건너뛴다. 끝나면 띄운 파드와
이 시험이 만든 Redis 키만 지운다(같은 db 의 다른 키는 두다).
의존: 표준 라이브러리 + redis(이미 있는 패키지) · kubectl · ssh(키 로그인).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
NAMESPACE = "ds-system"

#: 모델 → (기능, 기능 계약 기기 단계의 cpu_m · mem_mb). vision/model_registry.yaml functions.<기능>.stages.device 와 같게.
#: 레지스트리를 읽어 덮어쓴다(--registry) — 여기 값은 읽지 못했을 때의 기본.
MODELS = {
    "yolo26n_ncnn": ("object_detect", 1600, 512),
    "yolo26n_seg_cpu": ("segmentation", 1500, 512),
    "yoloe26n_vocab_cpu": ("zeroshot_detect", 1200, 512),
    "da3_small_cpu": ("depth_estimate", 1200, 512),
}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
TEMP_CMD = ("(vcgencmd measure_temp 2>/dev/null | sed -n 's/^temp=\\([0-9.]*\\).*/\\1/p'; "
            "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null | awk '{printf \"%.1f\\n\", $1/1000}') | head -1")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def kubectl(*args, input=None, timeout=60):
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", str(Path.home() / ".kube" / "config"))
    p = subprocess.run(["kubectl", *args], input=input, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, p.stdout, p.stderr


def node_ip(node):
    rc, out, _ = kubectl("get", "node", node, "-o", "jsonpath={.status.addresses[?(@.type=='InternalIP')].address}")
    return out.strip() if rc == 0 else ""


def node_model(node):
    rc, out, _ = kubectl("get", "node", node, "-o", "jsonpath={.metadata.annotations.ds\\.model}")
    return out.strip() if rc == 0 else ""


def read_temp(user, node):
    try:
        p = subprocess.run([*SSH, "%s@%s" % (user, node), TEMP_CMD], capture_output=True, text=True, timeout=12)
        return float(p.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001 — 온도를 못 읽으면 None (짐작하지 않는다)
        return None


def contract_from_registry(path):
    """레지스트리의 기능 계약에서 모델별 (기능, cpu_m, mem_mb) 를 갱신한다. 실패하면 기본값."""
    try:
        import yaml
        d = yaml.safe_load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    fn = d.get("functions") or {}
    for key, (func, _c, _m) in list(MODELS.items()):
        dv = ((fn.get(func) or {}).get("stages") or {}).get("device") or {}
        if dv.get("cpu_m") and dv.get("mem_mb"):
            MODELS[key] = (func, int(dv["cpu_m"]), int(dv["mem_mb"]))


def pctl(xs, q):
    if not xs:
        return None
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return round(s[i], 1)


def pod_spec(name, node, model, func, cpu_m, mem_mb, image, redis_url, camera_url, source, unit_id, fps):
    cmd = ["python", "/ds/vision/device_stage.py", "--function", func, "--source", source, "--model", model,
           "--fps", str(fps), "--imgsz", "320", "--camera-url", camera_url, "--redis", redis_url,
           "--unit-id", unit_id, "--maxlen", "2000"]
    env = [{"name": "REDIS_URL", "value": redis_url}, {"name": "UNIT_ID", "value": unit_id},
           {"name": "NODE_NAME", "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}},
           {"name": "HOST_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.hostIP"}}},
           {"name": "DS_CPU_M", "value": str(cpu_m)}, {"name": "DS_MEM_MB", "value": str(mem_mb)}]
    return {"apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": name, "namespace": NAMESPACE, "labels": {"app": "ds-bench", "ds-bench-node": node}},
            "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": node},
                     "tolerations": [{"key": "ds.role", "operator": "Exists", "effect": "NoSchedule"}],
                     "priorityClassName": "ds-vision-low", "terminationGracePeriodSeconds": 2,
                     "containers": [{"name": "task", "image": image, "imagePullPolicy": "IfNotPresent",
                                     "command": cmd, "env": env,
                                     "resources": {"requests": {"cpu": "250m", "memory": "128Mi"},
                                                   "limits": {"cpu": "%dm" % cpu_m, "memory": "%dMi" % mem_mb}}}]}}


def pod_state(name):
    rc, out, _ = kubectl("-n", NAMESPACE, "get", "pod", name, "-o", "json")
    if rc != 0:
        return None
    return json.loads(out)


def term_reason(pod):
    for cs in (pod.get("status") or {}).get("containerStatuses") or []:
        for k in ("state", "lastState"):
            t = (cs.get(k) or {}).get("terminated")
            if t:
                return "%s (exit %s)" % (t.get("reason"), t.get("exitCode"))
        w = (cs.get("state") or {}).get("waiting")
        if w and w.get("reason") not in (None, "ContainerCreating"):
            return "waiting:%s" % w.get("reason")
    return None


def delete_pod(name):
    kubectl("-n", NAMESPACE, "delete", "pod", name, "--grace-period=0", "--force", "--wait=false", timeout=30)
    for _ in range(30):
        if pod_state(name) is None:
            return
        time.sleep(1)


def bench_one(r, a, node, model, camera_url, image):
    func, cpu_m, mem_mb = MODELS[model]
    slug = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")
    name = ("ds-bench-%s-%s" % (node, slug))[:63]
    source = "bench-%s" % node
    unit_id = "bench.%s.%s" % (node, model)
    out_key = "device_stage:%s:%s" % (source, func)
    tel_key = "cpu_telemetry:" + unit_id
    r.delete(out_key, tel_key)
    rec = {"node": node, "model": model, "function": func, "imgsz": 320 if model != "da3_small_cpu" else None,
           "limits": {"cpu_m": cpu_m, "mem_mb": mem_mb}, "threads": max(1, min(4, -(-cpu_m // 1000))),
           "camera_url": camera_url, "fps_target": a.fps}
    delete_pod(name)
    spec = pod_spec(name, node, model, func, cpu_m, mem_mb, image, a.redis, camera_url, source, unit_id, a.fps)
    rc, _o, err = kubectl("apply", "-f", "-", input=json.dumps(spec))
    if rc != 0:
        rec.update(ok=False, error="파드 생성 실패: " + err.strip()[:300])
        return rec
    temps, stop = [], threading.Event()

    def temp_loop():
        while not stop.is_set():
            t = read_temp(a.user, node)
            if t is not None:
                temps.append((time.time(), t))
            stop.wait(3)

    th = threading.Thread(target=temp_loop, daemon=True)
    th.start()
    t_create = time.time()
    t_run = t_first = None
    error = None
    try:
        # 1) Running 까지 (이미지 받기 포함)
        while time.time() - t_create < a.pull_timeout:
            pod = pod_state(name) or {}
            phase = (pod.get("status") or {}).get("phase")
            reason = term_reason(pod)
            if phase == "Running":
                t_run = time.time()
                break
            if phase in ("Failed", "Succeeded") or (reason and ("Err" in reason or "BackOff" in reason)):
                error = "시작 실패: %s" % reason
                break
            time.sleep(2)
        else:
            error = "Running 이 안 됨 (%ds)" % a.pull_timeout
        # 2) 첫 결과까지 (모델 적재)
        if not error:
            while time.time() - t_run < a.load_timeout:
                if r.xlen(out_key) > 0:
                    t_first = time.time()
                    break
                pod = pod_state(name) or {}
                if (pod.get("status") or {}).get("phase") in ("Failed", "Succeeded") or term_reason(pod):
                    error = "적재 중 종료: %s" % term_reason(pod)
                    break
                time.sleep(1)
            else:
                error = "첫 결과가 %ds 안에 없음" % a.load_timeout
        # 3) 데우기 뒤 재는 창
        if not error:
            time.sleep(a.warmup)
            t0 = time.time()
            while time.time() - t0 < a.seconds:
                pod = pod_state(name) or {}
                if (pod.get("status") or {}).get("phase") in ("Failed", "Succeeded") or term_reason(pod):
                    error = "재는 중 종료: %s" % term_reason(pod)
                    break
                if temps and temps[-1][1] >= a.temp_stop:
                    error = "온도 %.1f°C ≥ %.0f — 멈춤" % (temps[-1][1], a.temp_stop)
                    break
                time.sleep(1)
            t1 = time.time()
            entries = r.xrange(out_key)
            rows = []
            for _id, f in entries:
                try:
                    d = json.loads(f.get(b"result") or f.get("result"))
                except Exception:  # noqa: BLE001
                    continue
                if t0 <= float(d.get("ts_unix") or 0) <= t1:
                    rows.append(d)
            if len(rows) >= 2:
                ts = [float(d["ts_unix"]) for d in rows]
                proc = [float(d["proc_ms"]) for d in rows if d.get("proc_ms") is not None]
                inf = [float(d["infer_ms"]) for d in rows if d.get("infer_ms") is not None]
                rss = [float(d["rss_mb"]) for d in rows if d.get("rss_mb") is not None]
                cpu = [float(d["cpu_pct"]) for d in rows if d.get("cpu_pct")]
                rec.update(frames=len(rows), window_s=round(ts[-1] - ts[0], 2),
                           fps=round((len(rows) - 1) / (ts[-1] - ts[0]), 2) if ts[-1] > ts[0] else None,
                           proc_ms_p50=pctl(proc, 0.5), proc_ms_p90=pctl(proc, 0.9),
                           infer_ms_p50=pctl(inf, 0.5), infer_ms_p90=pctl(inf, 0.9),
                           rss_mb_max=max(rss) if rss else None,
                           cpu_pct=pctl(cpu, 0.5), via=rows[-1].get("via"),
                           frame_wh=[rows[-1].get("width"), rows[-1].get("height")])
                p50 = rec.get("proc_ms_p50")
                rec["fps_capacity"] = round(1000.0 / p50, 2) if p50 else None   # 상한 없이 돌렸을 때의 어림
            elif not error:
                error = "재는 창에 결과가 %d 개뿐" % len(rows)
    finally:
        stop.set()
        th.join(timeout=15)
        pod = pod_state(name) or {}
        reason = term_reason(pod)
        if reason and "OOMKilled" in reason:
            rec["oom"] = True
            error = error or "OOMKilled"
        if error:
            rc, logs, _ = kubectl("-n", NAMESPACE, "logs", name, "--tail", "15")
            rec["log_tail"] = logs.strip().splitlines()[-15:] if rc == 0 else []
        delete_pod(name)
        r.delete(out_key, tel_key)
        # 강제 삭제는 API 객체만 먼저 지운다 — 노드의 컨테이너가 마지막 결과를 한 번 더 쓸 수 있어 조금 뒤 다시 지운다
        time.sleep(5)
        r.delete(out_key, tel_key)
    rec["temp_c_max"] = max(t for _, t in temps) if temps else None
    rec["temp_c_start"] = temps[0][1] if temps else None
    rec["startup_s"] = {"to_running": round(t_run - t_create, 1) if t_run else None,
                        "to_first_result": round(t_first - t_run, 1) if (t_first and t_run) else None}
    rec["ok"] = error is None
    if error:
        rec["error"] = error
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--nodes", nargs="+", required=True)
    ap.add_argument("--models", nargs="+", default=list(MODELS))
    ap.add_argument("--image", default=os.environ.get("DS_REGISTRY", "localhost:5000") + "/ds-device-runner:latest")
    ap.add_argument("--redis", required=True, help="결과를 받을 Redis (db 0 금지)")
    ap.add_argument("--camera", action="append", default=[], help="노드=URL — 없으면 http://<노드 IP>:8090/stream/1")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--warmup", type=float, default=3.0)
    ap.add_argument("--fps", type=float, default=5.0)
    ap.add_argument("--pull-timeout", type=float, default=900.0)
    ap.add_argument("--load-timeout", type=float, default=240.0)
    ap.add_argument("--temp-stop", type=float, default=75.0)
    ap.add_argument("--cool-s", type=float, default=10.0, help="모델 사이 쉬는 초")
    ap.add_argument("--user", default=os.environ.get("PI_USER", "physical"))
    ap.add_argument("--registry", default=str(HERE.parent.parent / "vision" / "model_registry.yaml"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if re.search(r"/0/?$", a.redis) or not re.search(r"/\d+/?$", a.redis):
        sys.exit("--redis 에 db 번호를 0 이 아닌 값으로 주세요 (실제 db 0 금지)")
    import redis
    r = redis.Redis.from_url(a.redis)
    r.ping()
    contract_from_registry(a.registry)
    cams = dict(c.split("=", 1) for c in a.camera)
    out = Path(a.out)
    doc = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    doc.setdefault("results", [])
    for node in a.nodes:
        ip = node_ip(node)
        cam = cams.get(node) or "http://%s:8090/stream/1" % ip
        hw = node_model(node)
        log("%s (%s, %s) 카메라 %s" % (node, hw or "?", ip, cam))
        hot = None   # 한 번 넘으면 그 노드의 남은 모델은 돌리지 않는다
        for model in a.models:
            t = read_temp(a.user, node)
            if hot is None and t is not None and t >= a.temp_stop:
                hot = t
            if hot is not None:
                log("%s: 온도 %.1f°C 를 넘었음 — %s 건너뜀" % (node, hot, model))
                doc["results"] = [x for x in doc["results"] if not (x.get("node") == node and x.get("model") == model)]
                doc["results"].append({"node": node, "model": model, "hw": hw, "ok": False, "skipped": True,
                                       "error": "이 노드가 앞서 %.1f°C ≥ %.0f — 시작 안 함" % (hot, a.temp_stop)})
                out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                continue
            started = datetime.now(KST).isoformat(timespec="seconds")
            rec = bench_one(r, a, node, model, cam, a.image)
            rec = {"measured_at": started, "hw": hw, **rec}
            log("%s %s → %s" % (node, model, json.dumps({k: rec.get(k) for k in (
                "ok", "fps", "proc_ms_p50", "proc_ms_p90", "rss_mb_max", "cpu_pct", "temp_c_max", "error")},
                ensure_ascii=False)))
            doc["results"] = [x for x in doc["results"] if not (x.get("node") == node and x.get("model") == model)]
            doc["results"].append(rec)
            out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            if rec.get("temp_c_max") is not None and rec["temp_c_max"] >= a.temp_stop:
                hot = rec["temp_c_max"]
            time.sleep(a.cool_s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
