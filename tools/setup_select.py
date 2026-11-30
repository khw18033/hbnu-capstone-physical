#!/usr/bin/env python3
"""설치 때 쓸 기능 · 모델 고르기 (2026-11-30).

    python tools/setup_select.py                       묻고 고른다 (터미널)
    python tools/setup_select.py --list                고를 수 있는 기능 · 모델만 보여 준다
    python tools/setup_select.py --features object_detect --pick object_detect.server.model=rf_detr_m --accept-licenses
    python tools/setup_select.py --features targeted_detect --tested --accept-licenses   우리가 시험한 구성 그대로

왜 있나: 설치 파일이 모든 기능 · 모델을 한꺼번에 깔면 쓰지 않는 기능의 큰 의존성(torch · CUDA)과 가중치까지 받는다.
여기서 **이 기기에서 돌 수 있는 기능 중 원하는 것만** 고르고, 기능의 역할 자리(슬롯)마다 **쓸 모델을 사용자가 고른다**.

모델은 모두 외부 오픈소스다. data_stream 은 모델을 **추천하지 않는다** — 우리가 시험해 본 모델에 "(우리가 시험함)" 이라는
사실만 표시한다. 받기 전에 모델마다 라이선스와 **원래 배포처**를 보여 주고 사용자의 동의를 받는다. 받기는 원래 배포처에서만
(fetch_models.py 가 레지스트리 source 의 GitHub 릴리스 · Hugging Face 주소에서 받는다). 성능과 라이선스 준수는 사용자의 몫이다.

결과: config/features.json (기기마다 다른 설정이라 git 에 넣지 않는다)
  {schema: "features/1", machine, features: [키], picks: {기능: {단계: {역할: 모델}}}, models: [받을 모델 키 — 동의한 것만],
   profile: core|cpu|gpu, extra_env: [추가로 필요한 환경], licenses: {모델: {license, source, accepted, accepted_at}}}
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

NOTICE = ("모델은 모두 외부 오픈소스입니다. data_stream 은 모델을 추천하지 않으며 성능을 보장하지 않습니다. "
          "\"(우리가 시험함)\" 은 우리가 써 본 구성이라는 사실일 뿐입니다. 받기 전에 각 모델의 라이선스를 "
          "원래 배포처에서 확인하세요 — 라이선스를 지키는 것은 사용자의 책임입니다.")
PERMISSIVE = ("mit", "apache", "bsd", "isc", "mpl", "cc-by-4.0", "cc0", "unlicense")


def license_kind(lic):
    """라이선스 글 → permissive | copyleft | noncommercial | unknown (안내용 — 법률 판단이 아니다)."""
    t = (lic or "").lower()
    if not t:
        return "unknown"
    if "-nc" in t or "non-commercial" in t or "noncommercial" in t or " nc" in t:
        return "noncommercial"
    if "gpl" in t:                     # GPL · AGPL · LGPL
        return "copyleft"
    if any(p in t for p in PERMISSIVE):
        return "permissive"
    return "unknown"


LIC_NOTE = {"permissive": "", "copyleft": "카피레프트 — 배포 · 서비스 시 소스 공개 조건 확인",
            "noncommercial": "비상업 전용 — 상업 이용 불가", "unknown": "레지스트리에 라이선스 미기재 — 배포처에서 직접 확인"}


def source_of(spec):
    """레지스트리 source 에서 원래 배포처(사람이 읽을 주소)를 뽑는다."""
    out = []
    for s in (spec or {}).get("source") or []:
        if s.get("hf"):
            out.append("https://huggingface.co/%s" % s["hf"])
        elif s.get("git"):
            out.append(s["git"])
        elif s.get("url"):
            u = urlparse(s["url"])
            parts = [p for p in u.path.split("/") if p]
            out.append("%s://%s/%s" % (u.scheme, u.netloc, "/".join(parts[:2])) if u.netloc == "github.com" else "%s://%s" % (u.scheme, u.netloc))
    seen = []
    for o in out:
        if o not in seen:
            seen.append(o)
    return seen


def model_info(reg, key):
    """모델 키 또는 선택지(options) 이름 → (라이선스, 원래 배포처들). 선택지는 실제로 쓰는 모델(cue_models)을 따라간다."""
    models, opts = reg.get("models", {}), reg.get("options", {})
    if key in models:
        return models[key].get("license") or "", source_of(models[key])
    o = opts.get(key)
    if not o:
        return "", []
    under = o.get("cue_models")
    keys = [m for v in under.values() for m in (v if isinstance(v, list) else [v])] if isinstance(under, dict) else []
    lic = o.get("license") or " / ".join(sorted({models.get(m, {}).get("license") or "" for m in keys} - {""}))
    src = []
    for m in keys:
        for u in source_of(models.get(m)):
            if u not in src:
                src.append(u)
    if isinstance(under, str):
        lic = lic or "구성 모델마다 다름 — 대상 · 근거에 따라 정해짐"
    return lic, src


def machine_info():
    """preflight 로 이 기기를 읽는다 (읽기만)."""
    try:
        out = subprocess.run([sys.executable, "-m", "ds_resources.cli", "preflight", "--json"], cwd=REPO,
                             capture_output=True, text=True, timeout=180).stdout
        rep = json.loads(out)
        return rep.get("machine", {}), {f["key"]: f for f in rep.get("features", [])}
    except Exception as e:   # noqa: BLE001 — 점검이 안 돼도 고르기는 된다
        return {"error": str(e)}, {}


def platforms_of(mach):
    have = {"cpu_x86"} if os.uname().machine in ("x86_64", "AMD64") else {"cpu_arm64"}
    if mach.get("gpu"):
        have.add("gpu")
    return have


def fn_name(spec, key):
    note = str((spec or {}).get("note") or "")
    return note.split(" — ")[0].strip() or key


def catalog(reg, mach, feats):
    """고를 수 있는 기능 목록 — 실행체가 있는 것만(계약만 있는 기능은 뺀다)."""
    from ds_resources import slots
    fslots = slots.function_slots(reg)
    models = reg.get("models", {})
    have = platforms_of(mach)
    rows = []
    for key, spec in sorted(reg.get("functions", {}).items()):
        f = feats.get(key, {})
        if f and f.get("runnable") is False:
            continue
        sides, need_gpu = {}, False
        for side, slot_list in (fslots.get(key) or {}).items():
            out = []
            for s in slot_list:
                ch = []
                for c in s.get("choices") or []:
                    ro = set(c.get("runs_on") or ["gpu"])
                    lic, src = model_info(reg, c["key"])
                    lic = c.get("license") or lic
                    ch.append({"key": c["key"], "shown": c.get("shown") or c["key"], "runs_on": sorted(ro),
                               "fits": bool(ro & have), "size": c.get("size"), "gpu_mb": c.get("gpu_mb"),
                               "license": lic, "lic": license_kind(lic), "source": src})
                if not ch:
                    continue
                fit = [c for c in ch if c["fits"]]
                if side == "server" and not s.get("optional") and not fit and any("gpu" in c["runs_on"] for c in ch):
                    need_gpu = True
                out.append({"role": s["role"], "label": s.get("label") or s["role"], "optional": bool(s.get("optional")),
                            "multi": bool(s.get("multi")), "tested": s.get("default"), "choices": ch})
            if out:
                sides[side] = out
        dev_cpu = any(r.startswith("cpu") for s in sides.get("device", []) for c in s["choices"] for r in c["runs_on"])
        rows.append({"key": key, "name": fn_name(spec, key), "sides": sides, "need_gpu": need_gpu,
                     "device_stage": "device" in sides, "device_cpu": dev_cpu, "note": str(spec.get("note") or "")})
    return rows


def extra_env(rows, chosen, mach, picks, reg):
    """고른 기능 · 모델을 돌리려면 더 있어야 하는 환경."""
    env, models = [], reg.get("models", {})
    gpu_needed = any(r["need_gpu"] for r in rows if r["key"] in chosen) or any(
        set(models.get(m, {}).get("runs_on") or ["gpu"]) == {"gpu"}
        for m in picked_keys(picks))
    if gpu_needed and not mach.get("gpu"):
        env.append("NVIDIA GPU + 드라이버 (Windows 는 NVIDIA App 으로 최신 드라이버 — WSL 안에는 깔지 않는다)")
    if gpu_needed and mach.get("docker") and not mach.get("nvidia_toolkit"):
        env.append("Docker 로 GPU 를 쓰려면 NVIDIA 컨테이너 툴킷: sudo bash tools/docker/install_docker_wsl.sh")
    if any(r["device_stage"] for r in rows if r["key"] in chosen) and not mach.get("kubectl"):
        env.append("(선택) 기기 단계를 라즈베리파이에서 돌리려면 k3s 클러스터: bash orchestrator/cluster/install_server.sh")
    return env


def profile_of(keys, reg):
    """받을 모델로 설치할 패키지 묶음을 정한다 — torch 가 필요하면 gpu, ONNX 만이면 cpu, 모델이 없으면 core."""
    models = reg.get("models", {})
    if not keys:
        return "core"
    for m in keys:
        spec = models.get(m, {})
        if set(spec.get("runs_on") or ["gpu"]) == {"gpu"}:
            return "gpu"
        if any("torch" in str(p) or "ultralytics" in str(p) for p in (spec.get("packages") or [])):
            return "gpu"
    return "cpu"


def picked_keys(picks):
    """picks 안의 모델 키를 모두 (multi 자리는 목록)."""
    out = set()
    for fn in picks.values():
        for side in fn.values():
            for m in side.values():
                for k in (m if isinstance(m, list) else [m]):
                    if k:
                        out.add(k)
    return sorted(out)


def ask(prompt, default=""):
    try:
        v = input(prompt).strip()
    except EOFError:
        return default
    return v or default


def gpu_note(r):
    """GPU 가 필요한 곳을 정확히 — 기기 단계가 CPU 로 되면 서버 단계만 GPU 다"""
    return " — 서버 단계는 GPU 필요 (기기 단계는 CPU 로 됨)" if r.get("device_cpu") else " — GPU 필요"


def show_choice(j, c, tested):
    tag = "  (우리가 시험함)" if c["key"] == tested else ""
    note = LIC_NOTE[c["lic"]]
    # 동의의 근거라 자르지 않는다 — 이름 다음 줄에 라이선스와 배포처를 그대로 적는다
    print("     %d. %s%s" % (j, c["shown"], tag))
    print("        라이선스: %s" % (c["license"] or "라이선스 미기재"))
    print("        배포처:   %s" % (", ".join(c["source"]) if c["source"] else "배포처 미기재"))
    if note:
        print("        ! " + note)


def interactive(rows, mach):
    print("\n== 기능 고르기  (이 기기: %s · %s · GPU %s)" % (mach.get("host", "?"), os.uname().machine, mach.get("gpu") or "없음"))
    print("  데이터 수집(영상 · 상태 받기 · 저장 · Redis) · 런처는 늘 들어갑니다. 비전 기능을 고르세요.\n")
    for i, r in enumerate(rows, 1):
        warn = gpu_note(r) if r["need_gpu"] and not mach.get("gpu") else ""
        dev = " · 파이 기기 단계 가능" if r["device_stage"] else ""
        print("  %2d. %s (%s)%s%s" % (i, r["name"], r["key"], dev, warn))
    sel = ask("\n번호를 쉼표로 (예: 1,3 · 비우면 비전 기능 없이): ")
    chosen = [rows[int(t) - 1]["key"] for t in sel.replace(" ", "").split(",") if t.isdigit() and 1 <= int(t) <= len(rows)]
    picks = {}
    for r in rows:
        if r["key"] not in chosen:
            continue
        print("\n== %s — 모델 고르기" % r["name"])
        for side, slot_list in r["sides"].items():
            if side == "device" and not mach.get("kubectl"):
                continue                      # 파이 클러스터가 없으면 기기 단계 모델은 나중에
            for s in slot_list:
                fit = [c for c in s["choices"] if c["fits"]]
                if not fit:
                    print("  [%s · %s] 이 기기에서 도는 모델이 없습니다 — 건너뜀" % (side, s["label"]))
                    continue
                print("  [%s · %s]%s" % ("서버" if side == "server" else "기기", s["label"], " (선택)" if s["optional"] else ""))
                for j, c in enumerate(fit, 1):
                    show_choice(j, c, s["tested"])
                if s["optional"]:
                    print("     0. 쓰지 않음")
                while True:
                    v = ask("     번호: ")
                    if v == "0" and s["optional"]:
                        pick = None
                        break
                    if v.isdigit() and 1 <= int(v) <= len(fit):
                        pick = fit[int(v) - 1]["key"]
                        break
                    print("     번호를 고르세요%s." % (" (0 = 쓰지 않음)" if s["optional"] else ""))
                picks.setdefault(r["key"], {}).setdefault(side, {})[s["role"]] = pick
    return chosen, picks


def noninteractive(rows, features, picks_args, tested):
    chosen = [f for f in features if any(r["key"] == f for r in rows)]
    unknown = [f for f in features if f not in chosen]
    if unknown:
        raise SystemExit("모르는 기능: %s (--list 로 확인)" % ", ".join(unknown))
    picks = {}
    if tested:                                 # 우리가 시험한 구성 그대로 (추천이 아니라 예시)
        for r in rows:
            if r["key"] in chosen:
                for side, slot_list in r["sides"].items():
                    for s in slot_list:
                        if side == "server" and s["tested"]:
                            picks.setdefault(r["key"], {}).setdefault(side, {})[s["role"]] = s["tested"]
    for a in picks_args:                       # 기능.단계.역할=모델
        lhs, _, model = a.partition("=")
        parts = lhs.split(".")
        if len(parts) != 3 or not model:
            raise SystemExit("--pick 형식: 기능.단계.역할=모델 (예 object_detect.server.model=rf_detr_m)")
        fn, side, role = parts
        r = next((x for x in rows if x["key"] == fn), None)
        slot = next((s for s in (r or {}).get("sides", {}).get(side, []) if s["role"] == role), None)
        if not slot:
            raise SystemExit("그런 자리가 없다: %s" % lhs)
        if model not in [c["key"] for c in slot["choices"]]:
            raise SystemExit("%s 에 고를 수 없는 모델: %s (가능: %s)" % (lhs, model, ", ".join(c["key"] for c in slot["choices"])))
        picks.setdefault(fn, {}).setdefault(side, {})[role] = model
        if fn not in chosen:
            chosen.append(fn)
    return chosen, picks


def consent(keys, reg, interactive_mode, accept_flag):
    """모델마다 라이선스 · 원래 배포처를 보여 주고 동의를 받는다. 동의한 것만 받는다."""
    rows = {}
    for k in keys:
        lic, src = model_info(reg, k)
        rows[k] = {"license": lic, "source": src}
    if not keys:
        return rows, []
    print("\n== 받을 모델과 라이선스 (원래 배포처에서 받습니다)")
    for k, v in rows.items():
        note = LIC_NOTE[license_kind(v["license"])]
        print("  - %-22s %-28s %s%s" % (k, v["license"] or "라이선스 미기재", ", ".join(v["source"]) or "배포처 미기재",
                                       ("\n      ! " + note) if note else ""))
    if accept_flag:
        ok = True
    elif interactive_mode:
        ok = ask("\n위 모델들의 라이선스를 배포처에서 확인했고, 이를 지키는 데 동의합니까? (y/N): ").lower() in ("y", "yes", "예", "ㅇ")
    else:
        ok = False
        print("  (동의하지 않아 받지 않습니다 — 묻지 않는 모드에서는 --accept-licenses 가 있어야 받는다)")
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    for v in rows.values():
        v["accepted"] = ok
        v["accepted_at"] = now if ok else None
    return rows, (list(keys) if ok else [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="설치할 기능 · 모델 고르기 (모델은 추천하지 않는다 — 사용자가 고르고 라이선스에 동의)")
    ap.add_argument("--list", action="store_true", help="고를 수 있는 기능 · 모델만 보여 준다")
    ap.add_argument("--features", default="", help="쉼표로 기능 키 (묻지 않는다)")
    ap.add_argument("--pick", action="append", default=[], metavar="기능.단계.역할=모델")
    ap.add_argument("--tested", action="store_true", help="고른 기능의 서버 자리에 우리가 시험한 모델을 쓴다 (추천 아님 — 예시 구성)")
    ap.add_argument("--accept-licenses", action="store_true", help="표시된 라이선스에 동의한 것으로 하고 받는다 (묻지 않는 모드)")
    ap.add_argument("--yes", action="store_true", help="묻지 않는다")
    ap.add_argument("--out", default=str(REPO / "config" / "features.json"))
    ap.add_argument("--json", action="store_true", help="결과를 JSON 으로 표준출력에")
    a = ap.parse_args(argv)

    import yaml
    reg = yaml.safe_load((REPO / "vision" / "model_registry.yaml").read_text(encoding="utf-8"))
    mach, feats = machine_info()
    rows = catalog(reg, mach, feats)

    if a.list:
        if a.json:
            print(json.dumps({"machine": mach, "functions": rows, "notice": NOTICE}, ensure_ascii=False, indent=1))
            return 0
        print(NOTICE)
        for r in rows:
            print("\n%s (%s)%s" % (r["name"], r["key"], gpu_note(r) if r["need_gpu"] else ""))
            if not r["sides"]:
                print("  (고를 모델 없음 — 기능만 켠다)")
            for side, sl in r["sides"].items():
                for s in sl:
                    print("  [%s · %s]" % (side, s["label"]))
                    for j, c in enumerate(s["choices"], 1):
                        show_choice(j, c, s["tested"])
        return 0

    interactive_mode = not (a.features or a.pick or a.yes) and sys.stdin.isatty()
    if interactive_mode:
        print(NOTICE)
        chosen, picks = interactive(rows, mach)
    else:
        chosen, picks = noninteractive(rows, [f for f in a.features.split(",") if f], a.pick, a.tested)

    picked = picked_keys(picks)
    licenses, keys = consent(picked, reg, interactive_mode, a.accept_licenses)
    res = {"schema": "features/1", "machine": mach, "features": chosen, "picks": picks, "models": keys,
           "profile": profile_of(keys, reg), "extra_env": extra_env(rows, chosen, mach, picks, reg),
           "licenses": licenses, "notice": NOTICE}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print("\n== 고른 것")
        print("  기능: %s" % (", ".join(chosen) or "없음 (데이터 수집 · 런처만)"))
        print("  받을 모델: %s" % (", ".join(keys) or "없음"))
        print("  설치 묶음: %s" % res["profile"])
        for e in res["extra_env"]:
            print("  [추가 환경] %s" % e)
        print("  저장: %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
