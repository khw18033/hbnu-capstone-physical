# -*- coding: utf-8 -*-
"""외부 기능 팩 → 기기(파이) 이미지 · 일회성 실측 파드 (2026-11-30).

기기 단계(stage: device) 팩을 파이에서 돌리는 일반 방법이다. 팩마다 Dockerfile 을 쓰지 않는다:
**ds-device-runner 이미지 위에 팩 파일과 실행체(ext_device_runner.py) 만 얹는다.** 기기 이미지에 이미 있는
numpy · opencv · onnxruntime · redis · PyYAML 로 도는 팩이면 더 깔 것이 없고, 층 하나(수백 KB)만 새로 받는다.

  python -m ds_resources.ext_image build <id> [--push | --load | --arm64-load | --dry-run] [--base 이미지]
      extensions/<id>/ 를 스테이징하고 buildx 로 만든다. 태그 = 스테이징 내용의 sha256 앞 12자 (가중치가 git 밖이라
      git 해시 대신 내용 해시 — 같은 파일이면 같은 태그). --push 는 runs_on 의 아키텍처(cpu_arm64 → linux/arm64,
      cpu_x86 → linux/amd64) 로 사설 레지스트리 DS_REGISTRY(기본 127.0.0.1:5000) 에 ds-ext-<id>:<태그> 로 민다.
  python -m ds_resources.ext_image bench <id> --node pi13 --image <당길 이미지> --redis redis://<주소>:6380/15
      그 노드에 일회성 파드(라벨 app=ds-bench)를 띄워 --seconds(기본 30) 동안 nav_stream 결과로 fps · 처리 ms ·
      RSS 를, SSH 로 SoC 온도를 잰다. 온도가 --temp-stop(75 °C)을 넘으면 멈춘다. 끝나면 파드와 이 시험의 키를 지운다.
      db 0 은 거절한다. 결과는 JSON 한 장(--out).

`python -m ds_resources.extensions build-image <id>` 는 이 모듈의 build 를 부르면 된다(같은 인자).

검사 (build 전에 — 어기면 만들지 않는다)
  - license · weights_license 가 허용형(MIT · Apache-2.0 · BSD-2/3-Clause · ISC · MPL-2.0)인가. 아니면 막지 않고
    사용자 동의(--accept-license)를 받는다 — 어떤 라이선스를 쓸지는 사용자의 선택이다
  - stage 가 device 인가, runs_on 에 CPU 아키텍처가 있는가
  - 넣을 가중치의 sha256 이 manifest(source.weights · prepare.produces)와 같은가
  - requirements.txt 가 기기 이미지 판(docker/device-runner/requirements.txt)과 다른 판을 요구하지 않는가.
    기기 이미지에 없는 패키지는 --no-deps 로 더 깐다(팩 이미지 안에서만 — core 의존성은 그대로).
의존: 표준 라이브러리 + PyYAML · docker buildx (build) · kubectl · ssh · redis (bench).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extensions"
RUNNER = Path(__file__).resolve().parent / "ext_device_runner.py"
BASE_REQ = ROOT / "docker" / "device-runner" / "requirements.txt"
ALLOWED_LICENSES = ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0")
ARCH = {"cpu_arm64": "linux/arm64", "cpu_x86": "linux/amd64", "cpu_amd64": "linux/amd64"}
DEFAULT_BASE = "ds-device-runner:0165c53"
NAMESPACE = "ds-system"


class PackError(ValueError):
    pass


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_manifest(pack_dir):
    import yaml
    p = Path(pack_dir) / "manifest.yaml"
    if not p.exists():
        raise PackError("manifest.yaml 이 없다: %s" % p)
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def pins(text):
    """requirements 글 → {정규화 이름: 판 또는 None}"""
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9_.\-]+)\s*(?:==\s*([^\s;]+))?", line)
        if m:
            out[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(2)
    return out


def check_license(m, accept=False):
    """허용형이 아니면 동의(accept)를 요구한다 → 허용형이 아닌 (칸, 값) 목록"""
    bad = [(k, m.get(k)) for k in ("license", "weights_license") if m.get(k) not in ALLOWED_LICENSES]
    if bad and not accept:
        raise PackError("라이선스 동의가 필요합니다: %s (허용형: %s) — 조건을 확인한 뒤 --accept-license" % (
            ", ".join("%s=%s" % kv for kv in bad), ", ".join(ALLOWED_LICENSES)))
    return bad


def platforms(m):
    pl = list(dict.fromkeys(ARCH[r] for r in (m.get("runs_on") or []) if r in ARCH))
    if not pl:
        raise PackError("runs_on 에 CPU 아키텍처(cpu_arm64 · cpu_x86)가 없다 — 기기 이미지를 만들 수 없다")
    return pl


def known_sha(m):
    out = {}
    for w in ((m.get("source") or {}).get("weights") or []) + ((m.get("prepare") or {}).get("produces") or []):
        if isinstance(w, dict) and w.get("file") and w.get("sha256"):
            out[Path(w["file"]).name] = w["sha256"]
    return out


def pack_files(pack_dir, m):
    """이미지에 넣을 팩 파일 (팩 기준 상대 경로). image.files 가 없으면 manifest · entry 모듈 · requirements · weights/*"""
    files = list((m.get("image") or {}).get("files") or [])
    if not files:
        entry = (m.get("entry") or "adapter:Adapter").split(":")[0].replace(".", "/") + ".py"
        files = ["manifest.yaml", entry]
        req = (m.get("python") or {}).get("requirements")
        if req:
            files.append(req)
        wd = Path(pack_dir) / "weights"
        if wd.is_dir():
            files += sorted("weights/" + p.name for p in wd.iterdir() if p.is_file() and p.suffix != ".pth")
    if "manifest.yaml" not in files:
        files.insert(0, "manifest.yaml")
    return files


def extra_requirements(pack_dir, m, base_req=BASE_REQ):
    """팩 requirements 중 기기 이미지에 없는 줄. 판이 다르면 PackError"""
    req = (m.get("python") or {}).get("requirements")
    if not req or not (Path(pack_dir) / req).exists():
        return []
    want = pins((Path(pack_dir) / req).read_text(encoding="utf-8"))
    have = pins(Path(base_req).read_text(encoding="utf-8")) if Path(base_req).exists() else {}
    extra, clash = [], []
    for name, ver in want.items():
        if name in have:
            if ver and have[name] and ver != have[name]:
                clash.append("%s==%s (기기 이미지 %s)" % (name, ver, have[name]))
        else:
            extra.append("%s==%s" % (name, ver) if ver else name)
    if clash:
        raise PackError("기기 이미지와 판이 다르다: %s — 팩 requirements 를 기기 이미지 판에 맞추세요" % ", ".join(clash))
    return extra


DOCKERFILE = """# syntax=docker/dockerfile:1
# 자동 생성 — ds_resources/ext_image.py (팩 {id} {version}). 손으로 고치지 않는다.
ARG BASE
FROM ${{BASE}}
{pip}COPY ext_runner.py /ds/ext_runner.py
COPY pack/ /ds/ext/{id}/
ENV DS_EXT_PACK=/ds/ext/{id} DS_VISION_DIR=/ds/vision
LABEL ds.ext.id="{id}" ds.ext.version="{version}" ds.ext.capability="{capability}" ds.ext.license="{license}" ds.ext.weights_license="{weights_license}"
USER 1000:1000
CMD ["python", "/ds/ext_runner.py", "--help"]
"""


def stage(pack_id, out, ext_dir=EXT_DIR, base_req=BASE_REQ, accept_license=False):
    """빌드 컨텍스트를 out 에 만든다 → {tag, files, extra, platforms, manifest}. 검사를 모두 통과해야 만든다."""
    pack_dir = Path(ext_dir) / pack_id
    m = load_manifest(pack_dir)
    if m.get("id") != pack_id:
        raise PackError("manifest id(%s) 가 폴더 이름(%s)과 다르다" % (m.get("id"), pack_id))
    check_license(m, accept_license)
    if m.get("stage") != "device":
        raise PackError("stage 가 device 가 아니다(%s) — 기기 이미지는 기기 단계 팩만" % m.get("stage"))
    pl = platforms(m)
    extra = extra_requirements(pack_dir, m, base_req)
    sums = known_sha(m)
    out = Path(out)
    (out / "pack").mkdir(parents=True, exist_ok=True)
    files = pack_files(pack_dir, m)
    for rel in files:
        src = pack_dir / rel
        if not src.is_file():
            raise PackError("넣을 파일이 없다: %s (팩 준비 단계를 먼저 — README)" % src)
        want = sums.get(src.name)
        if want and sha256_file(src) != want:
            raise PackError("sha256 이 manifest 와 다르다: %s" % rel)
        dst = out / "pack" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    shutil.copy2(RUNNER, out / "ext_runner.py")
    pip = ""
    if extra:
        (out / "ext-requirements.txt").write_text("\n".join(extra) + "\n", encoding="utf-8")
        pip = ("USER root\nCOPY ext-requirements.txt /tmp/ext-requirements.txt\n"
               "RUN pip install --no-cache-dir --no-deps -r /tmp/ext-requirements.txt && rm -f /tmp/ext-requirements.txt\n")
    (out / "Dockerfile").write_text(DOCKERFILE.format(
        id=pack_id, version=m.get("version", "0"), capability=m.get("capability", ""), license=m.get("license"),
        weights_license=m.get("weights_license"), pip=pip), encoding="utf-8")
    h = hashlib.sha256()
    for p in sorted(x for x in out.rglob("*") if x.is_file()):
        h.update(str(p.relative_to(out)).encode())
        h.update(b"\0")
        h.update(p.read_bytes())
    return {"tag": h.hexdigest()[:12], "files": files, "extra": extra, "platforms": pl, "manifest": m}


def image_name(pack_id):
    return "ds-ext-%s" % pack_id.lower()


def build(pack_id, mode="--load", registry=None, base=None, tag=None, ext_dir=EXT_DIR, run=subprocess.run,
          accept_license=False):
    """→ {image, tag, platforms, cmd} . mode: --push | --load (amd64) | --arm64-load | --dry-run"""
    registry = registry or os.environ.get("DS_REGISTRY") or "127.0.0.1:5000"
    with tempfile.TemporaryDirectory(prefix="ds-ext-%s." % pack_id) as ctx:
        st = stage(pack_id, ctx, ext_dir, accept_license=accept_license)
        m = st["manifest"]
        base = base or (m.get("image") or {}).get("base") or DEFAULT_BASE
        if "/" not in base.split(":")[0]:
            base = "%s/%s" % (registry, base)            # 사설 레지스트리의 기기 이미지
        tag = tag or st["tag"]
        name = image_name(pack_id)
        if mode == "--push":
            ref, pl, tail = "%s/%s:%s" % (registry, name, tag), st["platforms"], ["--push"]
        elif mode == "--arm64-load":
            ref, pl, tail = "%s:%s-arm64" % (name, tag), ["linux/arm64"], ["--load"]
        else:
            ref, pl, tail = "%s:%s" % (name, tag), ["linux/amd64"], ["--load"]
        cmd = ["docker", "buildx", "build", "--platform", ",".join(pl), "--build-arg", "BASE=%s" % base,
               "-f", str(Path(ctx) / "Dockerfile"), "-t", ref, *tail, ctx]
        res = {"image": ref, "tag": tag, "base": base, "platforms": pl, "files": st["files"], "extra": st["extra"],
               "cmd": cmd}
        if mode == "--dry-run":
            return res
        p = run(cmd)
        if getattr(p, "returncode", 0) != 0:
            raise PackError("docker buildx 실패 (exit %s)" % p.returncode)
        return res


# ---------------------------------------------------------------- 일회성 실측 파드
TEMP_CMD = ("(vcgencmd measure_temp 2>/dev/null | sed -n 's/^temp=\\([0-9.]*\\).*/\\1/p'; "
            "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null | awk '{printf \"%.1f\\n\", $1/1000}') | head -1")


def kubectl(*args, input=None, timeout=60):
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", str(Path.home() / ".kube" / "config"))
    p = subprocess.run(["kubectl", *args], input=input, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, p.stdout, p.stderr


def bench_pod_spec(name, node, image, pack_id, source, redis_url, camera_url, fps, cpu_m, mem_mb, unit_id, cfg=None):
    cmd = ["python", "/ds/ext_runner.py", "--pack", "/ds/ext/%s" % pack_id, "--source", source, "--redis", redis_url,
           "--fps", str(fps), "--camera-url", camera_url, "--unit-id", unit_id, "--maxlen", "2000"]
    if cfg:
        cmd += ["--cfg", json.dumps(cfg)]
    env = [{"name": "REDIS_URL", "value": redis_url}, {"name": "UNIT_ID", "value": unit_id},
           {"name": "NODE_NAME", "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}},
           {"name": "HOST_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.hostIP"}}},
           {"name": "DS_CPU_M", "value": str(cpu_m)}, {"name": "DS_MEM_MB", "value": str(mem_mb)}]
    return {"apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": name, "namespace": NAMESPACE,
                         "labels": {"app": "ds-bench", "ds-bench-node": node, "ds-ext": pack_id.replace("_", "-")}},
            "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": node},
                     "tolerations": [{"key": "ds.role", "operator": "Exists", "effect": "NoSchedule"}],
                     "priorityClassName": "ds-vision-low", "terminationGracePeriodSeconds": 2,
                     "containers": [{"name": "task", "image": image, "imagePullPolicy": "IfNotPresent",
                                     "command": cmd, "env": env,
                                     "resources": {"requests": {"cpu": "250m", "memory": "128Mi"},
                                                   "limits": {"cpu": "%dm" % cpu_m, "memory": "%dMi" % mem_mb}}}]}}


def _pctl(xs, q):
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))], 1)


def summarize(rows, t0, t1):
    """nav_stream 의 nav/1 결과(창 안) → fps · proc_ms · rss"""
    rows = [d for d in rows if t0 <= float(d.get("ts_unix") or 0) <= t1]
    if len(rows) < 2:
        return {"frames": len(rows)}
    ts = [float(d["ts_unix"]) for d in rows]
    rt = [d.get("runtime") or {} for d in rows]
    proc = [float(x["proc_ms"]) for x in rt if x.get("proc_ms") is not None]
    rss = [float(x["rss_mb"]) for x in rt if x.get("rss_mb") is not None]
    cpu = [float(x["cpu_pct"]) for x in rt if x.get("cpu_pct")]
    conf = [float(d.get("confidence") or 0) for d in rows]
    out = {"frames": len(rows), "window_s": round(ts[-1] - ts[0], 2),
           "fps": round((len(rows) - 1) / (ts[-1] - ts[0]), 2) if ts[-1] > ts[0] else None,
           "proc_ms_p50": _pctl(proc, 0.5), "proc_ms_p90": _pctl(proc, 0.9),
           "rss_mb_max": max(rss) if rss else None, "cpu_pct": _pctl(cpu, 0.5),
           "confidence_p50": round(sorted(conf)[len(conf) // 2], 3), "via": rt[-1].get("via"),
           "frame_wh": [rt[-1].get("width"), rt[-1].get("height")]}
    if out["proc_ms_p50"]:
        out["fps_capacity"] = round(1000.0 / out["proc_ms_p50"], 2)
    return out


def bench(a):
    if re.search(r"/0/?$", a.redis) or not re.search(r"/\d+/?$", a.redis):
        raise PackError("--redis 에 db 번호를 0 이 아닌 값으로 주세요 (실제 db 0 금지)")
    import redis
    m = load_manifest(EXT_DIR / a.pack_id)
    res = m.get("resources") or {}
    cpu_m, mem_mb = int(a.cpu_m or res.get("cpu_m") or 1500), int(a.mem_mb or res.get("mem_mb") or 512)
    r = redis.Redis.from_url(a.redis)
    r.ping()
    source = "bench-ext-%s" % a.node
    unit_id = "bench.%s.ext.%s" % (a.node, a.pack_id)
    stream = (m.get("outputs") or {}).get("stream") or "nav_stream"
    out_key, tel_key = "%s:%s" % (stream, source), "cpu_telemetry:" + unit_id
    r.delete(out_key, tel_key)
    rc, ip, _ = kubectl("get", "node", a.node, "-o", "jsonpath={.status.addresses[?(@.type=='InternalIP')].address}")
    cam = a.camera or "http://%s:8090/stream/1" % ip.strip()
    name = ("ds-bench-ext-%s-%s" % (a.node, a.pack_id.replace("_", "-")))[:63]
    cfg = json.loads(a.cfg) if a.cfg else None
    spec = bench_pod_spec(name, a.node, a.image, a.pack_id, source, a.redis, cam, a.fps, cpu_m, mem_mb, unit_id, cfg)
    rec = {"node": a.node, "pack": a.pack_id, "image": a.image, "camera_url": cam, "fps_target": a.fps,
           "limits": {"cpu_m": cpu_m, "mem_mb": mem_mb}, "cfg": cfg,
           "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    temps, stop = [], threading.Event()

    def temp_loop():
        while not stop.is_set():
            try:
                p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "%s@%s" % (a.user, a.node),
                                   TEMP_CMD], capture_output=True, text=True, timeout=12)
                temps.append(float(p.stdout.strip().splitlines()[0]))
            except Exception:  # noqa: BLE001 — 못 읽으면 건너뛴다(짐작하지 않는다)
                pass
            stop.wait(3)

    kubectl("-n", NAMESPACE, "delete", "pod", name, "--ignore-not-found", "--wait=true", timeout=60)
    rc, _o, err = kubectl("apply", "-f", "-", input=json.dumps(spec))
    if rc != 0:
        rec.update(ok=False, error="파드 생성 실패: " + err.strip()[:300])
        return rec
    th = threading.Thread(target=temp_loop, daemon=True)
    th.start()
    error, t_create = None, time.time()
    t_run = t_first = None
    try:
        while time.time() - t_create < a.pull_timeout:
            rc, ph, _ = kubectl("-n", NAMESPACE, "get", "pod", name, "-o", "jsonpath={.status.phase}")
            if ph == "Running":
                t_run = time.time()
                break
            if ph in ("Failed", "Succeeded"):
                error = "시작 실패 (%s)" % ph
                break
            time.sleep(2)
        else:
            error = "Running 이 안 됨 (%ds)" % a.pull_timeout
        while not error and time.time() - t_run < a.load_timeout:
            if r.xlen(out_key) > 0:
                t_first = time.time()
                break
            time.sleep(1)
        else:
            error = error or "첫 결과가 %ds 안에 없음" % a.load_timeout
        if not error:
            time.sleep(a.warmup)
            t0 = time.time()
            while time.time() - t0 < a.seconds:
                if temps and temps[-1] >= a.temp_stop:
                    error = "온도 %.1f°C ≥ %.0f — 멈춤" % (temps[-1], a.temp_stop)
                    break
                time.sleep(1)
            t1 = time.time()
            rows = []
            for _id, f in r.xrange(out_key):
                try:
                    rows.append(json.loads(f.get(b"data") or f.get("data")))
                except Exception:  # noqa: BLE001
                    pass
            rec.update(summarize(rows, t0, t1))
            if rows:
                last = dict(rows[-1])
                last.pop("drivable_mask_png_b64", None)
                rec["last_result"] = last
    finally:
        stop.set()
        th.join(timeout=15)
        if error:
            _rc, logs, _ = kubectl("-n", NAMESPACE, "logs", name, "--tail", "20")
            rec["log_tail"] = logs.strip().splitlines()[-20:]
        kubectl("-n", NAMESPACE, "delete", "pod", name, "--grace-period=0", "--force", "--wait=false", timeout=30)
        time.sleep(5)
        r.delete(out_key, tel_key)                     # 강제 삭제 뒤 마지막 한 번을 더 쓸 수 있어 조금 뒤 지운다
    rec["temp_c_max"] = max(temps) if temps else None
    rec["temp_c_start"] = temps[0] if temps else None
    rec["startup_s"] = {"to_running": round(t_run - t_create, 1) if t_run else None,
                        "to_first_result": round(t_first - t_run, 1) if (t_first and t_run) else None}
    rec["ok"] = error is None
    if error:
        rec["error"] = error
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.ext_image", description="외부 기능 팩 기기 이미지 · 실측")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="팩 기기 이미지 만들기")
    b.add_argument("pack_id")
    g = b.add_mutually_exclusive_group()
    for flag in ("--push", "--load", "--arm64-load", "--dry-run"):
        g.add_argument(flag, dest="mode", action="store_const", const=flag)
    b.set_defaults(mode="--load")
    b.add_argument("--registry", default=None)
    b.add_argument("--base", default=None)
    b.add_argument("--tag", default=None)
    b.add_argument("--accept-license", action="store_true", help="허용형이 아닌 라이선스를 확인하고 동의함")
    s = sub.add_parser("bench", help="노드 하나에 일회성 파드로 실측")
    s.add_argument("pack_id")
    s.add_argument("--node", required=True)
    s.add_argument("--image", required=True, help="노드가 당길 이미지 (예: <테일넷 주소>:5000/ds-ext-<id>:<태그>)")
    s.add_argument("--redis", required=True, help="노드가 닿는 Redis (db 0 금지)")
    s.add_argument("--camera", default=None, help="없으면 http://<노드 IP>:8090/stream/1")
    s.add_argument("--fps", type=float, default=5.0)
    s.add_argument("--seconds", type=float, default=30.0)
    s.add_argument("--warmup", type=float, default=3.0)
    s.add_argument("--cfg", default=None, help="Adapter cfg JSON")
    s.add_argument("--cpu-m", type=int, default=None)
    s.add_argument("--mem-mb", type=int, default=None)
    s.add_argument("--pull-timeout", type=float, default=900.0)
    s.add_argument("--load-timeout", type=float, default=240.0)
    s.add_argument("--temp-stop", type=float, default=75.0)
    s.add_argument("--user", default=os.environ.get("PI_USER", "physical"))
    s.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            res = build(a.pack_id, a.mode, a.registry, a.base, a.tag, accept_license=a.accept_license)
        else:
            res = bench(a)
            if a.out:
                p = Path(a.out)
                doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"results": []}
                doc["results"].append(res)
                p.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except PackError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
