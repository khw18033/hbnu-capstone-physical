#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""바꾸면 무엇이 달라지는지 — 저장된 이미지에 지금 설정을 **한 번** 걸어 본다 (2026-11-26).

    venv/bin/python tools/preview_apply.py --image stream_data/pi12/20261126_155152 --models yoloe
    venv/bin/python tools/preview_apply.py --image <폴더|파일> --models yoloe \
        --profile A.json --profile-b B.json --out state/preview --json

저장 결과 다시 그리기 — 모델 호출 0회 (2026-11-30, 런처 3단계 오버레이가 체크마다 부른다)
    venv/bin/python tools/preview_apply.py --rerender --run stream_data/ep-001/20261130_125542 \\
        --model yoloe [--frame 695] --profile P.json --out /tmp/ds_rr --json
    → {ok, overlay, ms, n, drawn, source: "cached", frame, model, run, cache: hit|miss, summary}
    results.jsonl 한 줄 + 원본 장만으로 오버레이 설정(클래스명 · 신뢰도 · 트랙 · 거리 · 개수 · 카드 · 구역)을
    다시 건다. 캐시 열쇠는 (결과 줄 해시, 오버레이 설정 해시). 아래 「저장 결과 다시 그리기」 머리 주석 참고.

왜 있나: 런처에서 모델·가중치·파라미터·프롬프트·오버레이를 바꾸면 지금은 **실행해야** 화면이 어떻게
달라지는지 안다. 저장된 장에 미리 걸어 결과 그림과 숫자를 내놓는다. 실시간이 아니다 — 몇 장에 한 번 돈다.

하는 일
  1. 그림 고르기  --image 가 파일이면 그 하나. 폴더면 **최근 --recent 장에서 --frames 개를 고르게**(기본 3장).
                  stream_data/<소스>/<실행>/ (또는 그 안의 frames/)을 주면 frames.jsonl 의 그 장 기록도 읽는다.
  2. 걸어 보기    vision/vision_infer.py 의 적재·추론·오버레이를 **그대로 불러 쓴다**(infer_frame).
                  프로필은 vision/cue_catalog.py 의 resolve_profile 로 확정한다. 여기서 다시 만드는 것은 없다.
  3. 내놓기       --out 폴더에 오버레이 그림을 저장하고, 화면(또는 --json)에
                  {검출 수 · 라벨 · 신뢰도 · 걸린 ms · 결과 그림 경로} 를 돌려준다.
                  검출 수(n)와 **그린 것(drawn)은 다를 수 있다** — 오버레이 min_conf 아래는 결과에는
                  남고 그림에는 없다(운영과 같은 규칙). 둘이 다르면 그렇게 적는다.

런처가 읽는 네 칸 (--json 의 맨 위, 2026-11-26)
  ok        되었는가 (참/거짓)
  overlay   결과 창에 띄울 그림 하나 — 견주기면 나란히 붙인 그림, 아니면 첫 장의 오버레이
  why       안 됐을 때의 까닭 한 줄 (됐으면 빈 글자)
  summary   한 줄 요약 (「yoloe 검출 7개, 61 ms, 1장」)
  나머지 칸(images · sides · totals · missing · warn)은 더 자세히 보려는 쪽이 읽는다.

두 설정 견주기 — 「바꾸면 무엇이 달라지는가」
  --profile-b B.json      프로필(오버레이 · 지정 클래스 대상 · 근거 · 기능)
  --config-b <yaml>       설정 파일 전체. **가중치 · 임계값 · 프롬프트는 프로필이 아니라 여기 있다**
  --set-b models.yoloe.conf=0.4
                          그 자리만 고쳐서. --set 은 A 쪽, --set-b 는 B 쪽(A 위에 더 얹는다)
  셋 중 하나라도 주면 같은 그림에 둘을 돌려 나란히 붙인 그림(<이름>_ab_<모델>.jpg)과
  차이(검출 수 · 한쪽에만 있는 라벨 · 개수가 바뀐 라벨 · ms)를 낸다.

읽기만 한다
  Redis · 스트림 · stream_data 에 아무것도 쓰지 않는다. 그림은 --out 폴더(기본 state/preview)에만 쓴다.
  가시화가 읽는 vision_stream:* 은 건드리지 않는다.

무거운 것
  모델 적재가 오래 걸린다(이 PC 에서 yoloe-11l-seg-pf 실측 2.5~3.3초, 추론은 장당 25~76 ms)
  — **한 번 적재해 여러 장을 돌린다**.
  A·B 의 그 모델 설정(models.<모델>)이 같으면 가중치도 한 번만 적재해 둘이 함께 쓴다.
  가중치가 없으면 **무엇이 없어 못 하는지** 돌려준다 (ok=false · missing). 조용히 빈 결과를 내지 않는다.

미리보기와 실시간이 다른 점 (일부러)
  - 장 사이 안정화·추적(stabilize)을 끈다. 고른 장이 연속이 아니라 이어 붙일 것이 없고,
    min_hits 때문에 첫 장의 검출이 전부 사라진다. 장마다 처음부터 본다.
  - 탐지 영역(ROI)은 없다 — 웹 화면에서 끌어 정하는 것이라 미리보기에 들어오지 않는다.
  - 오버레이 제목의 실행 이름은 `<실행>-a` · `<실행>-b` 다 (두 쪽의 기억을 섞지 않으려고).
"""
import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
IMAGE_EXTS = (".jpg", ".jpeg", ".png")
#: 폴더를 줬을 때 고를 밑감 — 최근 이만큼에서 고르게 뽑는다
DEFAULT_RECENT = 200
#: JSON 에 남기는 검출 칸 (polygon 은 빼고 — 한 장에 수만 점이 된다)
DET_KEEP = ("label", "label_raw", "lead", "class_id", "confidence", "bbox", "track_id", "held",
            "depth_m", "range_m", "assess")


class Bad(Exception):
    """사람에게 그대로 보여 줄 까닭"""


class NoResults(Bad):
    """저장된 결과가 아직 없다 — 틀린 것이 아니라 빈 상태 (런처는 「무엇을 하면 채워지는지」를 보인다)"""


def _vision():
    """(vision_infer, cue_catalog) — 늦게 불러온다 (cv2 적재가 무겁다). 그 파일들을 고치지 않고 쓴다."""
    for p in (str(REPO), str(REPO / "vision")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import cue_catalog as cc
    import vision_infer as vi
    return vi, cc


def _why(exc):
    """SystemExit(까닭 글자) · 예외 → 한 줄"""
    if isinstance(exc, SystemExit):
        return str(exc.code)
    return "%s: %s" % (type(exc).__name__, str(exc)[:300])


# ---------------------------------------------------------------- 그림 고르기
def spread(items, k):
    """묶음에서 k 개를 고르게 (처음과 끝을 넣는다). k 가 1 이면 가장 최근 한 장"""
    k = max(1, min(int(k), len(items)))
    if k == 1:
        return [items[-1]]
    step = (len(items) - 1) / (k - 1)
    return [items[round(i * step)] for i in range(k)]


def _run_dir(p):
    """그 그림이 든 실행 폴더 (stream_data/<소스>/<실행>/frames/*.jpg) 또는 None"""
    if p.is_file() and p.parent.name == "frames":
        return p.parents[1]
    if p.is_dir() and (p / "frames").is_dir():
        return p
    if p.is_dir() and p.name == "frames":
        return p.parent
    return None


def source_of(p):
    """실행 폴더 위의 소스 이름 (stream_data/<소스>/<실행>) — 아니면 None"""
    run = _run_dir(p)
    if run is None:
        return None
    name = run.parent.name
    try:
        vi, _ = _vision()
    except Exception:                                      # noqa: BLE001 — 이름만 쓰는 길
        return name or None
    aliases = dict(vi.DEVICE_ALIASES)
    name = aliases.get(name, name)
    return name if name in vi.DEVICES else None


def header_of(p):
    """그 한 장의 frames.jsonl 기록(sender 포함) — 없으면 None. 줄 전체를 읽지 않고 이름으로 찾는다"""
    run = _run_dir(p)
    jl = None if run is None else run / "frames.jsonl"
    if jl is None or not jl.exists():
        return None
    want = p.name.encode()
    with open(jl, "rb") as f:
        for line in f:
            if want not in line:
                continue
            try:
                h = json.loads(line)
            except ValueError:
                continue
            got = str(h.get("frame_file") or h.get("file") or "")
            if Path(got).name == p.name:
                return h
    return None


def pick_images(path, frames=3, recent=DEFAULT_RECENT):
    """[(그림 경로, 그 장의 기록 또는 None)] — 파일 하나이거나, 폴더면 최근 묶음에서 고르게"""
    vi, _ = _vision()
    p = Path(path).expanduser()
    if p.is_file():
        return [(p.resolve(), header_of(p))]
    if not p.is_dir():
        raise Bad("--image 에 준 자리가 없습니다: %s" % p)
    run = _run_dir(p)
    if run is not None:
        items = [(q.resolve(), h) for q, h in vi.read_frame_list(run)]
    else:
        items = [(q.resolve(), None) for q in sorted(p.iterdir()) if q.suffix.lower() in IMAGE_EXTS]
    if not items:
        raise Bad("그림이 없습니다: %s" % p)
    return spread(items[-max(1, int(recent)):], frames)


# ---------------------------------------------------------------- 설정 고치기 (--set)
def set_one(cfg, item):
    """`models.yoloe.conf=0.4` → cfg["models"]["yoloe"]["conf"] = 0.4.
    값은 JSON 으로 읽고(0.4 · 1280 · true · ["person"]) 안 되면 글자 그대로."""
    key, sep, raw = str(item).partition("=")
    parts = [s for s in key.strip().split(".") if s]
    if not sep or not parts:
        raise Bad("--set 은 자리=값 꼴입니다: %r  (예: models.yoloe.conf=0.4)" % item)
    try:
        val = json.loads(raw)
    except ValueError:
        val = raw
    node = cfg
    for s in parts[:-1]:
        nxt = node.get(s)
        if not isinstance(nxt, dict):
            nxt = node[s] = {}
        node = nxt
    node[parts[-1]] = val
    return "%s=%s" % (".".join(parts), json.dumps(val, ensure_ascii=False))


# ---------------------------------------------------------------- 있어야 하는 파일
def _need(model, what, path, required=True):
    return None if not path else {"model": model, "what": what, "path": str(path), "required": bool(required)}


def needs(cfg, models, resolved):
    """적재하기 **전에** 무엇이 있어야 하는지 — [{model, what, path, required}]"""
    _vi, cc = _vision()
    mc = cfg.get("models") or {}
    out = []
    for m in models:
        c = mc.get(m) or {}
        if m == "yoloe":
            pr = c.get("prompt") or {}
            if str(pr.get("mode", "free")).lower() == "text":
                w = pr.get("text_weight") or c.get("weight")
                out.append(_need(m, "yoloe 텍스트 가중치", w))
                enc = Path(str(pr.get("text_encoder_dir") or Path(str(w)).parent)) / "mobileclip_blt.ts"
                # 없으면 ultralytics 가 받는다(~570MB) — 막는 것이 아니라 알리는 것
                out.append(_need(m, "MobileCLIP 텍스트 인코더", enc, required=False))
                out.append(_need(m, "학습 임베딩(learned_pe)", pr.get("learned_pe")))
            else:
                out.append(_need(m, "yoloe prompt-free 가중치", c.get("weight")))
        elif m == "river":
            for i, a in enumerate(c.get("arms") or [], 1):
                # arm 하나가 없어도 on_missing_arm: degrade 로 돈다 — **전부** 없을 때만 못 한다
                out.append(_need(m, "arm %d(%s) 가중치" % (i, a.get("kind") or "?"), a.get("weight"),
                                 required=False))
        elif m == "targeted":
            files = cc.model_files(c)
            for key in sorted(cc.needed_models((resolved or {}).get("targeted") or {}, c)):
                for q in files.get(key, []):
                    out.append(_need(m, "지정 클래스 %s" % key, q))
        elif m == "unidepth":
            out.append(_need(m, "UniDepth 코드(repo_path)", c.get("repo_path")))
            # model_name 은 HuggingFace 이름일 수도 있다 — 없다고 막지 않는다
            out.append(_need(m, "UniDepth 가중치", c.get("model_name"), required=False))
        elif m == "moge2_aerial":
            out.append(_need(m, "MoGe 코드(repo_path)", c.get("repo_path")))
            out.append(_need(m, "MoGe2-Aerial 가중치", c.get("checkpoint")))
    return [x for x in out if x]


def check_files(cfg, models, resolved):
    """(전부, 없어서 못 하는 것, 없지만 돌아가는 것)"""
    rows = needs(cfg, models, resolved)
    for r in rows:
        r["exists"] = Path(r["path"]).exists()
    miss = [r for r in rows if r["required"] and not r["exists"]]
    warn = [r for r in rows if not r["required"] and not r["exists"]]
    arms = [r for r in rows if r["model"] == "river" and r["what"].startswith("arm")]
    if arms and not any(r["exists"] for r in arms):        # arm 이 하나도 없으면 river 는 못 돈다
        miss += arms
        warn = [r for r in warn if r not in arms]
    return rows, miss, warn


# ---------------------------------------------------------------- 한 쪽(A · B) 준비
def pick_device(cfg, want):
    gpu = want or (cfg.get("runtime") or {}).get("device", "cuda:0")
    if str(gpu).startswith("cuda"):
        try:
            import torch
            if not torch.cuda.is_available():
                return "cpu"
        except Exception:                                  # noqa: BLE001
            return "cpu"
    return gpu


def build_side(name, models, config_path, profile_path, sets, gpu, raw=None):
    """설정 + 프로필 → 그 쪽의 cfg (적재는 아직 하지 않는다). raw 를 주면 프로필 파일 대신 그 사전을 쓴다"""
    vi, cc = _vision()
    cfg = vi.load_config(config_path)
    applied = [set_one(cfg, s) for s in sets or []]
    try:
        vi.check_overlay_cfg(cfg)
    except SystemExit as exc:
        raise Bad("설정 overlay 가 틀렸습니다 — %s" % _why(exc))
    if raw is None and profile_path:
        if not Path(profile_path).exists():
            raise Bad("프로필 파일이 없습니다: %s" % profile_path)
        try:
            raw = vi.load_profile_file(profile_path)
        except (ValueError, OSError) as exc:
            raise Bad("프로필을 읽지 못했습니다 (%s) — %s" % (profile_path, exc))
    raw = raw or {}
    try:
        resolved = cc.resolve_profile(raw, cfg, models)
    except (cc.ProfileError, ValueError, OSError) as exc:
        raise Bad("프로필이 틀렸습니다 (%s) — %s" % (profile_path or "yaml 기본", exc))
    vi.apply_profile(cfg, resolved)
    cfg["_device"] = gpu
    # 미리보기는 장 사이 안정화를 끈다 (머리말 「미리보기와 실시간이 다른 점」)
    cfg["stabilize"] = {"enabled": False}
    return {"name": name, "cfg": cfg, "resolved": resolved,
            "profile": str(profile_path) if profile_path else None, "config": str(config_path),
            "set": applied, "label": resolved.get("label"), "version": resolved.get("version"),
            "runners": {}, "load_ms": 0, "shared": []}


def _fingerprint(mcfg):
    return json.dumps(mcfg, sort_keys=True, ensure_ascii=False, default=str)


def load_runners(side, models, gpu, cache, make=None):
    """가중치 적재 — 설정이 같은 모델은 cache 에서 그대로 쓴다(한 번만 적재)"""
    vi, _cc = _vision()
    make = make or (lambda m, mcfg, dev: vi.RUNNERS[m](mcfg, dev))
    for m in models:
        mcfg = (side["cfg"].get("models") or {}).get(m) or {}
        key = (m, gpu, _fingerprint(mcfg))
        if key in cache:
            side["runners"][m] = cache[key]
            side["shared"].append(m)
            continue
        t0 = time.time()
        try:
            side["runners"][m] = cache[key] = make(m, mcfg, gpu)
        except (SystemExit, Exception) as exc:             # noqa: BLE001 — 까닭을 사람에게 그대로
            raise Bad("%s 모델을 적재하지 못했습니다 — %s" % (m, _why(exc)))
        side["load_ms"] += int((time.time() - t0) * 1000)
    return side


# ---------------------------------------------------------------- 한 장 돌리기
def summarize(rec, overlay_path, wall_ms):
    """결과 기록(v2) → {검출 수 · 라벨 · 신뢰도 · ms · 그림 경로}"""
    dets = rec.get("detections") or []
    labels, confs = {}, []
    for d in dets:
        name = str(d.get("label"))
        labels[name] = labels.get(name, 0) + 1
        c = d.get("confidence")
        if isinstance(c, (int, float)):
            confs.append(float(c))
    counts = rec.get("counts") or {}
    out = {"n": len(dets),
           # 그린 것 — 오버레이 min_conf 아래는 **결과에는 남고 그림에는 없다**(운영과 같은 규칙).
           # 둘이 다르면 "검출 2 (그린 것 1)" 로 보여 준다. 안 그러면 차이 요약과 그림이 어긋나 보인다
           "drawn": sum(counts.values()),
           "labels": dict(sorted(labels.items(), key=lambda t: (-t[1], t[0]))),
           "conf": ({"min": round(min(confs), 4), "max": round(max(confs), 4),
                     "mean": round(sum(confs) / len(confs), 4)} if confs else None),
           "infer_ms": rec.get("infer_ms"), "ms": round(float(wall_ms), 1),
           "overlay": str(overlay_path) if overlay_path else None,
           "counts": counts,
           "detections": [{k: v for k, v in d.items() if k in DET_KEEP} for d in dets]}
    for k in ("depth_stats", "missing_arms", "prompt", "model_file", "roi"):
        if rec.get(k) is not None:
            out[k] = rec[k]
    return out


def run_one(side, models, bgr, header, base, outdir, quality=90):
    """그 쪽 설정으로 한 장 — ({모델: 요약}, {모델: 오버레이 그림})"""
    vi, _cc = _vision()
    cfg = side["cfg"]
    for k in ("_stab", "_lab", "_asm", "_axes"):           # 장마다 처음부터 (고른 장이 연속이 아니다)
        cfg.pop(k, None)
    depth = [m for m in models if m in vi.DEPTH_MODELS]
    save = {m for m in models if m in vi.DETECT_MODELS}
    t0 = time.perf_counter()
    results = vi.infer_frame(bgr, base, header, base["source"], save, depth, side["runners"], cfg)
    wall = (time.perf_counter() - t0) * 1000
    out, imgs = {}, {}
    for m, rec, overlay, _d in results:
        path = None
        if overlay is not None:
            path = Path(outdir) / ("%s_%s_%s.jpg" % (Path(base["frame"]).stem, side["name"], m))
            vi.cv2.imwrite(str(path), overlay, [int(vi.cv2.IMWRITE_JPEG_QUALITY), int(quality)])
            imgs[m] = overlay
        out[m] = summarize(vi.v2_record(rec, header), path, wall)
    return out, imgs


# ---------------------------------------------------------------- 견주기
def diff_one(a, b, img_a=None, img_b=None):
    """한 모델의 두 결과 차이 — 검출 수 · 한쪽에만 있는 라벨 · 개수가 바뀐 라벨 · ms.

    **그림도 견준다**(image_same). 오버레이만 바꾸면 검출은 글자까지 같은데 화면은 달라진다 —
    그때 "같음" 이라고만 하면 바로 그 바뀐 것을 안 보여 주는 셈이다."""
    la, lb = a["labels"], b["labels"]
    changed = {k: [la[k], lb[k]] for k in sorted(set(la) & set(lb)) if la[k] != lb[k]}
    only_a, only_b = sorted(set(la) - set(lb)), sorted(set(lb) - set(la))
    out = {"n": [a["n"], b["n"]], "n_delta": b["n"] - a["n"], "only_a": only_a, "only_b": only_b,
           "changed": changed, "drawn": [a.get("drawn"), b.get("drawn")], "ms": [a["ms"], b["ms"]],
           "same": not (only_a or only_b or changed) and a["n"] == b["n"]}
    if img_a is not None and img_b is not None:
        vi, _cc = _vision()
        out["image_same"] = bool(img_a.shape == img_b.shape and vi.np.array_equal(img_a, img_b))
    return out


def caption(name, me, other):
    """나란히 붙인 그림의 글자 띠 — **무엇이 다른지**를 적는다 (같은 것은 적지 않는다)"""
    bits = [Path(me["profile"]).name if me["profile"] else "yaml 기본"]
    if me["config"] != other["config"]:
        bits.append(Path(me["config"]).name)
    bits += [s for s in me["set"] if s not in other["set"]]
    return "%s · %s" % (name.upper(), " · ".join(bits))


def side_by_side(img_a, img_b, cap_a, cap_b, gap=8):
    """두 오버레이를 나란히 — 글자 띠를 얹고 높이를 맞춰 붙인다 (왼쪽 A · 오른쪽 B)"""
    vi, _cc = _vision()
    np = vi.np
    a, b = vi.add_header(img_a, [cap_a], {}), vi.add_header(img_b, [cap_b], {})
    h = max(a.shape[0], b.shape[0])

    def pad(im):
        if im.shape[0] == h:
            return im
        return np.vstack([im, np.zeros((h - im.shape[0], im.shape[1], 3), im.dtype)])
    bar = np.full((h, max(1, int(gap)), 3), 60, np.uint8)
    return np.hstack([pad(a), bar, pad(b)])


# ---------------------------------------------------------------- 전체
def preview(image, models=None, out="state/preview", config=None, profile=None, sets=(),
            config_b=None, profile_b=None, sets_b=(), frames=3, recent=DEFAULT_RECENT,
            source=None, gpu=None, make=None, runner_cache=None):
    """저장된 그림에 설정을 걸어 본다 → JSON 사전. B 쪽을 주면 같은 그림에 둘을 돌려 견준다.

    runner_cache 에 사전을 주면 적재한 실행기를 거기 남긴다 — 상주 워커(--serve)가 두 번째부터 다시 적재하지 않게.

    make(모델, 모델설정, 장치) 를 주면 그것으로 실행기를 만든다 (시험에서 가짜를 넣는 자리)."""
    vi, _cc = _vision()
    config = str(config or (REPO / "vision" / "vision_config.yaml"))
    cfg0 = vi.load_config(config)
    want = models or (cfg0.get("defaults") or {}).get("models") or ["yoloe"]
    want = [want] if isinstance(want, str) else list(want)
    try:
        models = vi.normalize(want, vi.MODELS, vi.MODEL_ALIASES, "모델")
    except SystemExit as exc:
        raise Bad(_why(exc))
    models = [m for m in vi.MODELS if m in models]          # 검출을 먼저 (depth 결합 순서)
    gpu = pick_device(cfg0, gpu)
    compare = bool(profile_b or config_b or sets_b)

    picked = pick_images(image, frames, recent)
    src = source or source_of(picked[0][0]) or "preview"
    outdir = Path(out).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    outdir = outdir.resolve()

    sides = [build_side("a", models, config, profile, list(sets), gpu)]
    if compare:
        # B 는 **A 위에 바꾼 것만** — 설정·프로필은 준 것이 이기고, --set 은 A 것에 더 얹는다
        sides.append(build_side("b", models, config_b or config, profile_b or profile,
                                list(sets) + list(sets_b), gpu))
    # 런처가 읽는 네 칸을 맨 위에 둔다 (ok · overlay · why · summary)
    res = {"ok": True, "overlay": None, "why": "", "summary": "",
           "models": models, "device": gpu, "source": src, "out": str(outdir),
           "compare": compare, "frames": len(picked), "sides": {}, "missing": [], "warn": [],
           "images": []}
    for s in sides:
        _rows, miss, warn = check_files(s["cfg"], models, s["resolved"])
        for r in miss:
            r["side"] = s["name"]
        for r in warn:
            r["side"] = s["name"]
        res["missing"] += [r for r in miss if r not in res["missing"]]
        res["warn"] += [r for r in warn if r not in res["warn"]]
    if res["missing"]:
        res["ok"] = False
        res["why"] = "없는 파일이 있어 모델을 적재하지 않았습니다: " + " · ".join(
            "%s(%s)" % (r["what"], Path(r["path"]).name) for r in res["missing"])
        res["summary"] = res["why"]
        return res

    cache = runner_cache if runner_cache is not None else {}
    for s in sides:
        load_runners(s, models, gpu, cache, make)
        res["sides"][s["name"]] = {"profile": s["profile"], "config": s["config"], "set": s["set"],
                                   "label": s["label"], "version": s["version"],
                                   "load_ms": s["load_ms"], "shared_load": sorted(s["shared"])}

    quality = (cfg0.get("output") or {}).get("jpeg_quality", 90)
    for path, header in picked:
        bgr = vi.cv2.imread(str(path), vi.cv2.IMREAD_COLOR)
        if bgr is None:
            res["images"].append({"image": str(path), "error": "이미지를 읽지 못함"})
            continue
        h, w = bgr.shape[:2]
        run = _run_dir(path)
        row = {"image": str(path), "n": vi.frame_number(path), "width": w, "height": h}
        imgs = {}
        for s in sides:
            # frame 은 실행 폴더 기준 이름(운영 결과와 같은 자리). 실행 폴더 밖의 그림이면 파일 이름만
            base = {"n": vi.frame_number(path), "source": src,
                    "frame": "frames/%s" % path.name if run is not None else path.name,
                    "run": "%s-%s" % (run.name if run is not None else "preview", s["name"]),
                    "image_wh": [w, h]}
            row[s["name"]], imgs[s["name"]] = run_one(s, models, bgr, header, base, outdir, quality)
        if compare:
            row["diff"] = {}
            for m in models:
                a, b = row["a"].get(m), row["b"].get(m)
                if not (a and b):
                    continue
                ia, ib = imgs["a"].get(m), imgs["b"].get(m)
                d = diff_one(a, b, ia, ib)
                if ia is not None and ib is not None:
                    pair = outdir / ("%s_ab_%s.jpg" % (path.stem, m))
                    sa, sb = res["sides"]["a"], res["sides"]["b"]
                    vi.cv2.imwrite(str(pair), side_by_side(ia, ib, caption("a", sa, sb),
                                                           caption("b", sb, sa)),
                                   [int(vi.cv2.IMWRITE_JPEG_QUALITY), int(quality)])
                    d["image"] = str(pair)
                row["diff"][m] = d
        res["images"].append(row)
    res["totals"] = summarize_all(res, models, compare)
    res["overlay"] = primary_overlay(res)
    res["summary"] = one_line(res)
    if not res["images"] or all(r.get("error") for r in res["images"]):
        res["ok"] = False
        res["why"] = "그림을 읽지 못했습니다"
    return res


def primary_overlay(res):
    """결과 창에 띄울 그림 하나 — 견주기면 나란히 붙인 것, 아니면 첫 장의 오버레이"""
    for row in res.get("images") or []:
        for d in (row.get("diff") or {}).values():
            if d.get("image"):
                return d["image"]
        for m in res.get("models") or []:
            v = (row.get("a") or {}).get(m) or {}
            if v.get("overlay"):
                return v["overlay"]
    return None


def one_line(res):
    """한 줄 요약 — 런처 결과 창의 머리글"""
    t = res.get("totals") or {}
    if not t.get("images"):
        return "결과 없음"
    bits = []
    for m, v in (t.get("a") or {}).items():
        bits.append("%s 검출 %d개, %.0f ms" % (m, v["n"], v["ms"]))
    head = " / ".join(bits) or "검출 없음"
    if res.get("compare"):
        delta = []
        for m, v in (t.get("b") or {}).items():
            delta.append("%s %+d" % (m, v["n"] - ((t.get("a") or {}).get(m) or {}).get("n", 0)))
        tail = ""
        if t.get("changed_overlays"):
            tail = " (그림만 다른 장 %d)" % t["changed_overlays"]
        return "%s, B 와 견줌(%s), %d장 중 %d장 달라짐%s" % (head, " ".join(delta), t["images"],
                                                      t.get("changed_images", 0), tail)
    return "%s, %d장" % (head, t["images"])


def summarize_all(res, models, compare):
    """전체 요약 — 쪽·모델마다 검출 수 합과 ms 평균, 달라진 장 수"""
    out = {"images": len([r for r in res["images"] if not r.get("error")])}
    for side in ("a", "b") if compare else ("a",):
        part = {}
        for m in models:
            rows = [r[side][m] for r in res["images"] if r.get(side, {}).get(m)]
            if not rows:
                continue
            part[m] = {"n": sum(r["n"] for r in rows),
                       "ms": round(sum(r["ms"] for r in rows) / len(rows), 1),
                       "labels": sorted({k for r in rows for k in r["labels"]})}
        out[side] = part
    if compare:
        diffs = [(r.get("diff") or {}).values() for r in res["images"]]
        out["changed_images"] = len([ds for ds in diffs if any(not d.get("same") for d in ds)])
        # 검출은 같은데 **화면만** 달라진 장 (오버레이만 바꿨을 때)
        out["changed_overlays"] = len([ds for ds in diffs
                                       if any(d.get("same") and d.get("image_same") is False for d in ds)])
    return out


# ---------------------------------------------------------------- 저장 결과 다시 그리기 (모델 호출 0회, 2026-11-30)
# 오버레이만 바꿀 때는 모델을 다시 돌릴 까닭이 없다 — 박스 · 라벨 · 신뢰도 · 트랙 · 거리 · 판정은 이미
# stream_data/<소스>/<실행>/vision/<모델>/results.jsonl 에 있다. 그 한 줄과 원본 장(frames/)만으로
# vision_infer 의 오버레이 그리기(detect_overlay · count_dets · model_ocfg)를 **그대로** 다시 부른다.
#   - torch 를 부르지 않는다: 상자 색(class_color)이 ultralytics 를 거쳐 torch 를 적재한다(실측 1.4초) —
#     같은 색표를 여기 두고 그리는 동안만 바꿔 끼운다 (시험이 ultralytics 색표와 같은지 본다).
#   - 캐시: (결과 줄 해시, 오버레이 설정 해시) → 그림 + 곁 JSON. 맞으면 vision_infer 를 import 하지도 않는다.
#   - 못 하는 것: 깊이 모델(depth 지도는 저장하지 않는다) · 대상/임계값/프롬프트를 바꾼 효과(결과가 바뀌니
#     「실제로 돌려 보기」 = 모델 적재 경로). 결과에 없는 칸(예: 거리)을 켜면 그 칸은 비어 그려진다.
RERENDER_VERSION = 1
RERENDER_RECENT = DEFAULT_RECENT          # 장을 안 고르면 최근 이만큼의 결과 줄에서 고른다
#: ultralytics.utils.plotting.Colors 의 색표(RGB) — class_color 와 같은 색을 torch 없이
ULTRA_HEX = ("042AFF", "0BDBEB", "F3F3F3", "00DFB7", "111F68", "FF6FDD", "FF444F", "CCED00", "00F344", "BD00FF",
             "00B4FF", "DD00BA", "00FFFF", "26C000", "01FFB3", "7D24FF", "7B0068", "FF1B6C", "FC6D2F", "A2FF0B")
_ULTRA_BGR = tuple((int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)) for h in ULTRA_HEX)
#: 결과(v2) 칸 → 그리기 함수가 읽는 안쪽 칸 (vision_infer.DET_RENAME 의 거꾸로)
DET_BACK = {"bbox": "xyxy", "label": "name", "class_id": "cls", "confidence": "conf", "label_raw": "name_raw"}
DEPTH_ONLY = ("unidepth", "moge2_aerial")


def class_color_np(cls):
    """vision_infer.class_color 와 같은 색 (BGR) — ultralytics · torch 없이"""
    return _ULTRA_BGR[int(cls) % len(_ULTRA_BGR)]


@contextlib.contextmanager
def _light_colors(vi):
    """그리는 동안만 class_color 를 torch 없는 것으로 — 끝나면 되돌린다(같은 프로세스의 다른 길에 남지 않게)"""
    old = vi.class_color
    vi.class_color = class_color_np
    try:
        yield
    finally:
        vi.class_color = old


def _settings():
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from ds_resources import settings
    return settings


def _sha(*parts):
    import hashlib
    h = hashlib.sha1()
    for p in parts:
        h.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _results_of(run, model):
    return Path(run) / "vision" / model / "results.jsonl"


def _has_results(run, model):
    """그 실행에 그 모델 결과가 한 줄이라도 있나 (모델을 켰다 바로 끄면 빈 파일이 남는다)"""
    try:
        return _results_of(run, model).stat().st_size > 0
    except OSError:
        return False


def find_runs(root, models, limit=50):
    """[(실행 폴더, 모델)] — root(stream_data 또는 그 소스 폴더) 아래에서 그 모델 결과가 있는 실행, 최근 것부터"""
    root = Path(root)
    out = []
    for m in models:
        for jl in list(root.glob("*/vision/%s/results.jsonl" % m)) + list(root.glob("*/*/vision/%s/results.jsonl" % m)):
            try:
                st = jl.stat()
            except OSError:
                continue
            if st.st_size:
                out.append((st.st_mtime, jl.parents[2], m))
    out.sort(key=lambda t: -t[0])
    return [(r, m) for _t, r, m in out[:limit]]


#: 기본 미리보기 표본 — RealSense 한 장과 그 저장된 결과(yoloe). 기기 · 녹화 없이도 오버레이를 바꿔 볼 수 있다
SAMPLE_RUN = Path(__file__).resolve().parent / "launcher" / "sample" / "realsense" / "20261130_222934"


def prefer_run(sources, models):
    """고른 소스들 중 그 모델 결과가 있는 가장 최근 실행 폴더 (없으면 None → 전체에서 고른다).
    다른 소스나 시험 실행이 결과를 쓸 때마다 미리보기 장면이 바뀌지 않게 한다"""
    root = _settings().ds_home() / "stream_data"
    found = []
    for s in sources or []:
        d = root / str(s)
        if d.is_dir():
            found += [((r / "vision" / m / "results.jsonl").stat().st_mtime, r) for r, m in find_runs(d, models, limit=1)]
    found.sort(key=lambda t: -t[0])
    return str(found[0][1]) if found else None


def _no_results(where, models):
    return NoResults("저장된 결과가 없습니다 (%s · 모델 %s) — 그 모델을 켜고 한 번 실행하면 생깁니다"
               % (where, " ".join(models)))


def resolve_run(run, models):
    """--run 에 준 것 → (실행 폴더, 모델, 장 번호 또는 None).
    받는 것: 실행 폴더 · 그 frames/ · frames/ 안의 그림(그 장 번호도) · vision/<모델> 폴더 · results.jsonl ·
             소스 폴더(stream_data/<소스>) · stream_data 자체 · 없음(DS_HOME/stream_data 에서 가장 최근)"""
    models = list(models)
    frame = None
    if not run:
        root = _settings().ds_home() / "stream_data"
        found = find_runs(root, models) if root.is_dir() else []
        if not found:
            raise _no_results(root, models)
        return found[0][0], found[0][1], None
    p = Path(run).expanduser()
    if p.is_file():
        if p.parent.name == "frames":
            try:
                frame = int(p.stem)
            except ValueError:
                frame = None
            p = p.parents[1]
        elif p.name == "results.jsonl":
            models = [p.parent.name] + [m for m in models if m != p.parent.name]
            p = p.parents[2]
        else:
            raise Bad("저장된 결과를 찾을 자리가 아닙니다: %s (실행 폴더나 그 frames/ 의 그림을 주십시오)" % p)
    elif p.is_dir() and p.name == "frames":
        p = p.parent
    elif p.is_dir() and p.parent.name == "vision":
        models = [p.name] + [m for m in models if m != p.name]
        p = p.parents[1]
    if not p.is_dir():
        raise Bad("그 자리가 없습니다: %s" % p)
    for m in models:
        if _has_results(p, m):
            return p, m, frame
    found = find_runs(p, models)                           # 소스 폴더 · stream_data 를 준 경우
    if found:
        return found[0][0], found[0][1], None
    raise _no_results(p, models)


def _head_value(line, key, limit=800):
    """결과 줄 앞부분에서 한 칸의 글자 — 줄 전체를 읽지 않는다 (polygon 때문에 한 줄이 수십 KB)"""
    head = line[:limit]
    tag = b'"' + key + b'": '
    i = head.find(tag)
    if i < 0:
        return None
    j = i + len(tag)
    if head[j:j + 1] == b'"':
        k = head.find(b'"', j + 1)
        return head[j + 1:k].decode("utf-8", "replace") if k > j else None
    k = j
    while k < len(head) and head[k:k + 1].isdigit():
        k += 1
    return int(head[j:k]) if k > j else None


_LINES = {}        # 결과 파일 → ((크기, 고친 때), 줄들) — 상주 워커가 같은 파일을 다시 읽지 않게 (한 파일 수십 MB)


def _read_lines(results):
    st = Path(results).stat()
    sig = (st.st_size, st.st_mtime_ns)
    got = _LINES.get(str(results))
    if got is not None and got[0] == sig:
        return got[1]
    with open(results, "rb") as f:
        lines = [ln for ln in f.read().split(b"\n") if ln.strip()]
    _LINES.clear()                                         # 마지막 하나만 기억한다 (메모리)
    _LINES[str(results)] = (sig, lines)
    return lines


def pick_line(results, run, frame=None, recent=RERENDER_RECENT):
    """(결과 줄 bytes, 장 번호) — frame 을 주면 그 장(여러 번 있으면 마지막), 아니면 최근 recent 줄 중
    **검출이 가장 많은 장**(같으면 최근) — 오버레이를 바꿔 보려면 그릴 것이 있어야 한다. 원본 장이 없는 줄은 건너뛴다"""
    lines = _read_lines(results)
    if not lines:
        raise Bad("결과 파일이 비었습니다: %s" % results)
    if frame is not None:
        for ln in reversed(lines):
            if _head_value(ln, b"n") == int(frame):
                return ln, int(frame)
        raise Bad("그 장(#%s)의 결과가 없습니다: %s" % (frame, results))
    def best_of(rows, off):
        best = None
        for i, ln in enumerate(rows):
            ff = _head_value(ln, b"frame_file")
            if not ff or not (Path(run) / ff).is_file():
                continue
            score = (ln.count(b'"confidence"'), off + i)
            if best is None or score > best[0]:
                best = (score, ln)
        return best
    k = max(1, int(recent))
    best = best_of(lines[-k:], len(lines) - k)
    if best is not None and best[0][0] == 0 and len(lines) > k:
        # 최근 묶음에 검출이 하나도 없으면(예: 대상이 안 보이던 끝 무렵) 실행 전체에서 고른다
        more = best_of(lines[:-k], 0)
        if more is not None and more[0][0] > 0:
            best = more
    if best is None:
        raise Bad("결과에 맞는 원본 장(frames/)이 없습니다: %s" % run)
    return best[1], _head_value(best[1], b"n")


def settings_key(model, stream, config, profile, sets):
    """오버레이 설정 해시 — 프로필 내용 · --set · 설정 파일과 그리기 코드의 (이름, 크기, 고친 때).
    vision_infer 를 import 하지 않고 계산한다 (캐시가 맞으면 그것으로 끝이라 빨라야 한다)"""
    bits = [RERENDER_VERSION, model, stream, " ".join(sets or [])]
    if profile:
        try:
            bits.append(Path(profile).read_bytes())
        except OSError:
            bits.append("no-profile")
    files = [Path(config), Path(__file__)]
    files += sorted((REPO / "vision").glob("*.py")) + sorted((REPO / "vision").glob("*.yaml"))
    try:
        files += sorted(_settings().config_dir().glob("*.yaml"))
    except Exception:                                      # noqa: BLE001 — 설정 폴더가 없어도 그린다
        pass
    for p in files:
        try:
            st = p.stat()
            bits.append("%s:%d:%d" % (p, st.st_size, st.st_mtime_ns))
        except OSError:
            bits.append("%s:-" % p)
    return _sha(*bits)


def _back(d):
    """결과(v2) 검출 하나 → 그리기 함수가 읽는 꼴"""
    e = {DET_BACK.get(k, k): v for k, v in d.items()}
    e.setdefault("conf", 0.0)                              # 그리기가 읽는 칸이 비면 빈 값으로 (옛 기록)
    e.setdefault("cls", 0)
    e.setdefault("name", "")
    return e


def draw_record(vi, cfg, rec, bgr, model, stream):
    """결과 한 줄 + 원본 장 → (오버레이 그림, 그 설정으로 센 counts). 운영의 _detect_one 끝과 같은 길이다"""
    ocfg = cfg.get("overlay", {}) or {}
    om, _prefs = vi.model_ocfg(ocfg, cfg, model, stream)
    blk = (om.get(model) or {}) if isinstance(om.get(model), dict) else {}
    dets = [_back(d) for d in rec.get("detections") or []]
    H, W = bgr.shape[:2]
    roi = rec.get("roi") or None
    rects = vi.roi_rects_px(roi, W, H) if (roi and blk.get("roi", True) and roi.get("rects")) else []
    counts = vi.count_dets(model, dets, om)
    title = "%s  %s/%s #%s" % (model, stream, rec.get("run") or "live", rec.get("n"))
    with _light_colors(vi):
        img = vi.detect_overlay(bgr, dets, title, om, model, rec=dict(rec, counts=counts), rects=rects)
    return img, counts


#: 다시 그리기에 쓰는 프로필 칸 — 기능 · 기능 파라미터는 그림에 들지 않는다 (그 확정이 틀려도 그림은 그린다)
OVERLAY_PROFILE_KEYS = ("profile_version", "label", "models", "devices")


def side_for_overlay(model, config, profile, sets):
    """(그 쪽, 알림들) — 오버레이만 쓰니 프로필 확정이 그림과 상관없는 까닭으로 틀려도 그린다.
    ① 프로필 그대로 → ② 기능 · 기능 파라미터를 뺀 것(예: 재식별 가중치가 없는 PC) →
    ③ 모델 확정까지 빼고 그 모델의 오버레이 선택만 얹는다(예: 지정 클래스 대상 확정이 틀림). 알림에 까닭을 남긴다"""
    sets = list(sets or ())
    try:
        return build_side("a", [model], config, profile, sets, "cpu"), []
    except Bad as exc:
        first = str(exc)
    raw = {}
    if profile and Path(profile).exists():
        vi, _cc = _vision()
        try:
            raw = vi.load_profile_file(profile)
        except (ValueError, OSError):
            raw = {}
    slim = {k: v for k, v in (raw or {}).items() if k in OVERLAY_PROFILE_KEYS}
    try:
        return build_side("a", [model], config, profile, sets, "cpu", raw=slim), [first]
    except Bad:
        pass
    s = build_side("a", [], config, profile, sets, "cpu", raw={})
    cfg = s["cfg"]
    ov = (((slim.get("models") or {}).get(model) or {}).get("overlay"))
    if isinstance(ov, dict):
        cfg.setdefault("_overlay", {})[model] = dict(ov)
    for dv, part in (slim.get("devices") or {}).items():
        dov = ((((part or {}).get("models") or {}).get(model) or {}).get("overlay"))
        if isinstance(dov, dict):
            cfg.setdefault("_overlay_dev", {}).setdefault(dv, {})[model] = dict(dov)
    s["label"], s["version"] = slim.get("label"), slim.get("profile_version")
    return s, [first]


def _fill_target_style(vi, cc, cfg):
    """지정 클래스의 대상 색 · 보이는 이름 — 운영에서는 TargetedRunner 가 채운다(적재 없이 같은 값을).
    대상 선언 전부를 먼저 깔고 프로필이 확정한 대상으로 덮는다 (프로필에 없는 대상이 결과에 남아 있어도 같은 색)"""
    res = ((cfg.get("models") or {}).get("targeted") or {}).get("_resolved") or {}
    vi.TARGET_STYLE.clear()
    try:
        catalog = list(cc.load_targets().values())
    except Exception:                                      # noqa: BLE001 — 대상 폴더가 없어도 그린다
        catalog = []
    for t in catalog + list(res.get("targets") or []):
        rgb = t.get("colour_rgb") or [0, 200, 255]
        vi.TARGET_STYLE[t["name"]] = {"bgr": (int(rgb[2]), int(rgb[1]), int(rgb[0])),
                                      "shown": t.get("shown", t["name"])}


def rerender(run=None, models=None, frame=None, out="state/preview", config=None, profile=None, sets=(),
             recent=RERENDER_RECENT, cache=True, memo=None, sources=None, sample=False):
    """저장된 결과 한 줄을 지금 오버레이 설정으로 다시 그린다 — 모델 호출 0회.

    → {ok, overlay, ms, n, drawn, source: "cached", frame, model, run, stream, cache: hit|miss, summary, ...}
    models 는 바라는 순서 — 그 실행에 결과가 있는 첫 모델을 그린다(런처는 마지막에 고친 모델을 맨 앞에 둔다)"""
    t0 = time.perf_counter()
    want = [models] if isinstance(models, str) else list(models or ["yoloe", "targeted", "river"])
    want = [m for m in want if m and m not in DEPTH_ONLY]
    if not want:
        raise Bad("깊이 모델은 다시 그릴 수 없습니다 (깊이 지도를 저장하지 않습니다) — 「실제로 돌려 보기」를 쓰십시오")
    if not run and sample and any(_has_results(SAMPLE_RUN, m) for m in want):
        run = str(SAMPLE_RUN)                                # 기본 미리보기 — 저장소에 든 표본 장 (README 의 그림과 같은 장)
    if not run and sources:
        run = prefer_run(sources, want)                      # 런처에서 고른 소스의 최근 결과 — 없으면 전체에서
    run_dir, model, frame_from_path = resolve_run(run, want)
    frame = frame if frame is not None else frame_from_path
    results = _results_of(run_dir, model)
    try:
        line, n = pick_line(results, run_dir, frame, recent)
    except Bad:
        if frame is None or frame_from_path is None:
            raise
        line, n = pick_line(results, run_dir, None, recent)    # 고른 그림의 장에 결과가 없으면 가까운 결과 장으로
    stream = run_dir.parent.name
    config = str(config or (REPO / "vision" / "vision_config.yaml"))
    lkey = _sha(line)
    skey = settings_key(model, stream, config, profile, sets)
    outdir = Path(out).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    outdir = outdir.resolve()
    stem = "rr_%s_%s_%s_%s" % (model, n, lkey[:10], skey[:10])
    img_path, side = outdir / (stem + ".jpg"), outdir / (stem + ".json")
    base = {"ok": True, "why": "", "source": "cached", "model": model, "run": str(run_dir),
            "run_name": run_dir.name, "stream": stream, "frame": n, "results": str(results),
            "key": {"line": lkey[:16], "settings": skey[:16]}}
    if cache and img_path.is_file() and side.is_file():
        try:
            got = json.loads(side.read_text(encoding="utf-8"))
        except ValueError:
            got = None
        if got is not None:
            got.update(base, overlay=str(img_path), cache="hit", ms=round((time.perf_counter() - t0) * 1000, 1))
            got["summary"] = rr_line(got)
            return got
    vi, _cc = _vision()
    rec = json.loads(line.decode("utf-8"))
    frame_file = run_dir / str(rec.get("frame_file") or "")
    bgr = vi.cv2.imread(str(frame_file), vi.cv2.IMREAD_COLOR) if frame_file.is_file() else None
    if bgr is None:
        raise Bad("원본 장을 읽지 못했습니다: %s" % frame_file)
    memo = {} if memo is None else memo
    got = memo.get(("side", skey))
    if got is None:
        s, warn = side_for_overlay(model, config, profile, sets)
        style = None
        if model == "targeted":
            _fill_target_style(vi, _cc, s["cfg"])
            style = dict(vi.TARGET_STYLE)
        memo.clear()                                       # 마지막 설정 하나만 (설정이 바뀌면 옛 것은 다시 안 쓴다)
        got = memo[("side", skey)] = (s, warn, style)
    s, warn, style = got
    cfg = s["cfg"]
    if style is not None:
        vi.TARGET_STYLE.clear()
        vi.TARGET_STYLE.update(style)
    t1 = time.perf_counter()
    img, counts = draw_record(vi, cfg, rec, bgr, model, stream)
    draw_ms = (time.perf_counter() - t1) * 1000
    quality = (cfg.get("output") or {}).get("jpeg_quality", 90)
    vi.cv2.imwrite(str(img_path), img, [int(vi.cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    dets = rec.get("detections") or []
    labels = {}
    for d in dets:
        labels[str(d.get("label"))] = labels.get(str(d.get("label")), 0) + 1
    keep = {"n": len(dets), "drawn": sum(counts.values()), "counts": counts,
            "labels": dict(sorted(labels.items(), key=lambda t: (-t[1], t[0]))),
            "width": int(bgr.shape[1]), "height": int(bgr.shape[0]),
            "frame_file": str(frame_file), "draw_ms": round(draw_ms, 1),
            "infer_ms_then": rec.get("infer_ms"), "profile_label": s["label"], "warn": warn}
    side.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    prune_cache(outdir)
    keep.update(base, overlay=str(img_path), cache="miss", ms=round((time.perf_counter() - t0) * 1000, 1))
    keep["summary"] = rr_line(keep)
    return keep


RERENDER_KEEP = 64     # 캐시 그림을 이만큼만 남긴다 (오래된 것부터 지운다)


def prune_cache(outdir, keep=RERENDER_KEEP):
    pics = sorted(Path(outdir).glob("rr_*.jpg"), key=lambda p: p.stat().st_mtime)
    for p in pics[:max(0, len(pics) - int(keep))]:
        for q in (p, p.with_suffix(".json")):
            try:
                q.unlink()
            except OSError:
                pass


def rr_line(r):
    """한 줄 요약 — 「저장된 결과 · 모델 호출 없음 (20261130_125542 #695) — yoloe 검출 7 (그린 것 5), 41 ms」"""
    drawn = "" if r.get("drawn") == r.get("n") else " (그린 것 %s)" % r.get("drawn")
    return "저장된 결과 · 모델 호출 없음 (%s #%s) — %s 검출 %s%s, %.0f ms%s" % (
        r.get("run_name"), r.get("frame"), r.get("model"), r.get("n"), drawn, float(r.get("ms") or 0),
        " · 캐시" if r.get("cache") == "hit" else "")


# ---------------------------------------------------------------- 상주 워커 (--serve, 2026-11-30)
# 한 번 띄워 두고 요청을 줄마다 받는다 — 프로세스 시작 · cv2/vision_infer import(약 0.3초)를 한 번만 낸다.
#   표준입력  한 줄 = JSON 요청 하나 {"id", "op": rerender|preview|ping|unload|quit, …인자}
#   표준출력  한 줄 = JSON 답 하나 (ASCII 만 — 창 쪽 파이프 인코딩에 기대지 않는다). 그 밖의 출력은 없다:
#             fd 1 을 따로 떼어 두고 fd 1 · fd 2 는 로그 파일(--log)로 돌린다 (C 라이브러리의 출력까지)
#   rerender  인자는 rerender() 와 같다 (run · model · frame · out · config · profile · set · no_cache)
#   preview   「실제로 돌려 보기」 — preview() 인자 (image · models · out · profile · frames …).
#             **적재한 실행기를 남겨 두어 같은 모델은 두 번째부터 다시 적재하지 않는다** (sides.*.shared_load)
#   비우기    preview 요청이 idle_s 동안 없으면 실행기를 놓는다 (GPU 메모리를 오래 잡지 않게). 표준입력이 닫히면 끝
SERVE_IDLE_S = 180


def _drop_runners(cache):
    if not cache:
        return
    cache.clear()
    try:
        import gc
        gc.collect()
        if "torch" in sys.modules:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    except Exception:                                      # noqa: BLE001
        pass


def handle(req, state):
    """요청 하나 → 답 하나 (예외도 답으로 — 워커는 죽지 않는다)"""
    op = req.get("op") or "rerender"
    t0 = time.perf_counter()
    try:
        if op == "ping":
            if req.get("warm"):
                _vision()                                  # import 를 미리 (첫 다시 그리기가 0.3초를 넘지 않게)
            res = {"ok": True, "pid": os.getpid(), "runners": len(state["runners"])}
        elif op == "unload":
            _drop_runners(state["runners"])
            res = {"ok": True}
        elif op == "rerender":
            res = rerender(req.get("run"), req.get("model") or req.get("models"), req.get("frame"),
                           req.get("out") or "state/preview", req.get("config"), req.get("profile"),
                           req.get("set") or (), req.get("recent") or RERENDER_RECENT,
                           not req.get("no_cache"), state["memo"], req.get("sources"), bool(req.get("sample")))
        elif op == "preview":
            res = preview(req.get("image"), req.get("models"), req.get("out") or "state/preview",
                          req.get("config"), req.get("profile"), req.get("set") or (),
                          req.get("config_b"), req.get("profile_b"), req.get("set_b") or (),
                          int(req.get("frames") or 1), int(req.get("recent") or DEFAULT_RECENT),
                          req.get("source"), req.get("gpu"), runner_cache=state["runners"])
            state["last_run"] = time.time()
        else:
            res = {"ok": False, "why": "모르는 요청: %s" % op}
    except Bad as exc:
        res = {"ok": False, "overlay": None, "why": str(exc), "summary": str(exc), "empty": isinstance(exc, NoResults)}
    except Exception as exc:                               # noqa: BLE001 — 까닭을 그대로 돌려주고 다음 요청을 받는다
        res = {"ok": False, "overlay": None, "why": _why(exc), "summary": _why(exc)}
    if op == "rerender":
        res.setdefault("source", "cached")
    res["id"] = req.get("id")
    res["op"] = op
    res["worker_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return res


def serve(inp=None, out=None, log=None, idle_s=SERVE_IDLE_S, quit_after_s=1800):
    """요청을 줄마다 받아 답을 줄마다 낸다. inp · out 을 주면(시험) fd 를 건드리지 않는다"""
    import select
    real = inp is None
    if real:
        # 답 말고는 표준출력에 아무것도 없게 — fd 1 을 떼어 답 전용으로 두고, 나머지 출력은 로그로
        resp_fd = os.dup(1)
        out = os.fdopen(resp_fd, "w", encoding="ascii", buffering=1)
        logf = Path(log or "/tmp/ds_preview_worker.log")
        logf.parent.mkdir(parents=True, exist_ok=True)
        lfd = os.open(str(logf), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(lfd, 1)
        os.dup2(lfd, 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, encoding="utf-8", closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, encoding="utf-8", closefd=False)
    state = {"runners": {}, "memo": {}, "last_run": 0.0, "last_req": time.time()}
    out.write(json.dumps({"ok": True, "op": "hello", "pid": os.getpid()}) + "\n")
    out.flush()
    # 진짜 표준입력은 fd 에서 직접 읽는다 — sys.stdin(버퍼)으로 readline 하면 한 번에 들어온 두 줄 중 둘째가
    # 버퍼에 남고 select 는 「읽을 것 없음」이라 해서 답이 안 나간다 (2026-11-30 런처에서 실측)
    pending = b""
    while True:
        if real:
            while b"\n" not in pending:
                ready, _w, _x = select.select([0], [], [], 5.0)
                now = time.time()
                if state["runners"] and now - state["last_run"] > idle_s:
                    _drop_runners(state["runners"])
                if not ready:
                    if now - state["last_req"] > quit_after_s:
                        return 0
                    continue
                chunk = os.read(0, 65536)
                if not chunk:
                    return 0
                pending += chunk
            raw, pending = pending.split(b"\n", 1)
            line = raw.decode("utf-8", "replace")
        else:
            line = inp.readline()
            if not line:
                return 0
        line = line.strip()
        if not line:
            continue
        state["last_req"] = time.time()
        try:
            req = json.loads(line)
        except ValueError:
            req = {"op": "bad", "raw": line[:200]}
        if req.get("op") == "quit":
            out.write(json.dumps({"ok": True, "op": "quit", "id": req.get("id")}) + "\n")
            out.flush()
            return 0
        res = handle(req, state)
        out.write(json.dumps(res, ensure_ascii=True, default=str) + "\n")
        out.flush()


# ---------------------------------------------------------------- 사람이 읽는 꼴
def text(res):
    L = []
    if not res.get("ok"):
        L.append("못 했습니다 — %s" % res.get("why", "까닭 없음"))
        for r in res.get("missing") or []:
            L.append("  없는 파일  %-28s %s" % (r["what"], r["path"]))
        return "\n".join(L)
    L.append("소스 %s · 모델 %s · 장치 %s · %d장 → %s"
             % (res["source"], " ".join(res["models"]), res["device"], res["frames"], res["out"]))
    for s, v in res["sides"].items():
        L.append("  %s: 프로필 %s · 설정 %s%s · 적재 %.1fs%s"
                 % (s.upper(), Path(v["profile"]).name if v["profile"] else "(yaml 기본)",
                    Path(v["config"]).name, (" · " + " ".join(v["set"])) if v["set"] else "",
                    v["load_ms"] / 1000.0, " (함께 쓴 가중치: %s)" % " ".join(v["shared_load"])
                    if v["shared_load"] else ""))
    for r in res.get("warn") or []:
        L.append("  알림: %s 가 없습니다 (%s) — 그대로 돕니다" % (r["what"], r["path"]))
    for row in res["images"]:
        if row.get("error"):
            L.append("%s  %s" % (Path(row["image"]).name, row["error"]))
            continue
        L.append("%s  %dx%d" % (Path(row["image"]).name, row["width"], row["height"]))
        for s in ("a", "b"):
            for m, v in (row.get(s) or {}).items():
                c = v["conf"]
                L.append("  %s %-9s 검출 %3d%s  %6.1f ms  %s%s" % (
                    s, m, v["n"], "" if v["drawn"] == v["n"] else " (그린 것 %d)" % v["drawn"], v["ms"],
                    ", ".join("%s %d" % (k, n) for k, n in list(v["labels"].items())[:6]) or "-",
                    "  신뢰도 %.2f~%.2f" % (c["min"], c["max"]) if c else ""))
                if v["overlay"]:
                    L.append("      → %s" % v["overlay"])
        for m, d in (row.get("diff") or {}).items():
            bits = ["검출 %+d (%d→%d)" % (d["n_delta"], d["n"][0], d["n"][1])]
            if d["only_a"]:
                bits.append("A 만: " + ", ".join(d["only_a"]))
            if d["only_b"]:
                bits.append("B 만: " + ", ".join(d["only_b"]))
            if d["changed"]:
                bits.append("바뀜: " + ", ".join("%s %d→%d" % (k, v[0], v[1]) for k, v in d["changed"].items()))
            if d["same"]:
                bits = ["검출 같음" + ("" if d.get("image_same") is not False else " · **그림이 다름**(오버레이)")]
            L.append("  차이 %-9s %s" % (m, "  ".join(bits)))
            if d.get("image"):
                L.append("      → %s" % d["image"])
    L.append("→ %s" % res.get("summary", ""))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="저장된 이미지에 지금 설정을 걸어 본다 (읽기만 · 실시간 아님)",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--image", metavar="파일|폴더",
                    help="그림 하나, 또는 폴더(stream_data/<소스>/<실행> 이면 frames/ 와 그 기록을 읽는다)")
    ap.add_argument("--models", "-m", nargs="+", metavar="모델", help="yoloe river targeted unidepth moge2_aerial")
    ap.add_argument("--out", default="state/preview", metavar="폴더", help="결과 그림을 쓸 곳 (기본 state/preview)")
    ap.add_argument("--config", metavar="파일", help="vision_config.yaml (기본: vision/vision_config.yaml)")
    ap.add_argument("--profile", metavar="파일", help="프로필 JSON (런처가 만든다)")
    ap.add_argument("--set", action="append", default=[], metavar="자리=값",
                    help="설정 한 자리 고치기. 여러 번. 예) models.yoloe.conf=0.4")
    g = ap.add_argument_group("두 설정 견주기 (주면 같은 그림에 둘을 돌린다)")
    g.add_argument("--config-b", metavar="파일", help="B 쪽 설정 파일 (가중치·임계값·프롬프트는 여기 있다)")
    g.add_argument("--profile-b", metavar="파일", help="B 쪽 프로필 JSON")
    g.add_argument("--set-b", action="append", default=[], metavar="자리=값", help="B 쪽만 고치기 (A 위에 더)")
    ap.add_argument("--frames", type=int, default=3, metavar="N", help="폴더를 줬을 때 볼 장 수 (기본 3)")
    ap.add_argument("--recent", type=int, default=DEFAULT_RECENT, metavar="N",
                    help="최근 N장에서 고르게 뽑는다 (기본 %d)" % DEFAULT_RECENT)
    ap.add_argument("--source", metavar="기기", help="기기별 오버레이 지정에 쓸 이름 (기본: 경로에서 읽는다)")
    ap.add_argument("--gpu", metavar="장치", help="cuda:0 / cpu (기본: config runtime.device)")
    ap.add_argument("--json", action="store_true", help="JSON 한 줄로")
    r = ap.add_argument_group("저장 결과 다시 그리기 (모델 호출 0회 — 오버레이만 바꿀 때)")
    r.add_argument("--rerender", action="store_true",
                   help="results.jsonl 의 한 줄 + 원본 장으로 지금 오버레이를 다시 그린다 (모델 적재 없음)")
    r.add_argument("--run", metavar="폴더|그림",
                   help="실행 폴더 · 그 frames/ 의 그림 · 소스 폴더 (없으면 DS_HOME/stream_data 에서 가장 최근)")
    r.add_argument("--model", nargs="+", metavar="모델", help="그릴 모델 — 결과가 있는 첫 것 (기본 --models)")
    r.add_argument("--frame", type=int, metavar="N", help="그 장 번호 (없으면 최근 결과 중 검출이 가장 많은 장)")
    r.add_argument("--sample", action="store_true", help="--run 이 없을 때 저장소의 표본 장(README 의 그림)을 먼저 쓴다")
    r.add_argument("--sources", nargs="*", metavar="소스", help="--run 이 없을 때 이 소스들의 최근 결과를 먼저 쓴다")
    r.add_argument("--no-cache", action="store_true", help="캐시를 쓰지 않고 다시 그린다")
    w = ap.add_argument_group("상주 워커 (런처가 한 번 띄워 두고 줄마다 요청한다)")
    w.add_argument("--serve", action="store_true", help="표준입력 JSON 줄 → 표준출력 JSON 줄 (serve() 머리 주석)")
    w.add_argument("--log", metavar="파일", help="워커 로그 (기본 /tmp/ds_preview_worker.log)")
    w.add_argument("--idle", type=int, default=SERVE_IDLE_S, metavar="초",
                   help="실제로 돌려 보기가 이만큼 없으면 적재한 모델을 놓는다 (기본 %d)" % SERVE_IDLE_S)
    a = ap.parse_args(argv)
    if a.serve:
        return serve(log=a.log, idle_s=a.idle)
    if a.rerender:
        with contextlib.redirect_stdout(sys.stderr if a.json else sys.stdout):
            try:
                res = rerender(a.run or a.image, a.model or a.models, a.frame, a.out, a.config, a.profile, a.set,
                               a.recent if a.recent != DEFAULT_RECENT else RERENDER_RECENT, not a.no_cache,
                               sources=a.sources, sample=a.sample)
            except Bad as exc:
                res = {"ok": False, "overlay": None, "why": str(exc), "summary": str(exc), "source": "cached",
                       "empty": isinstance(exc, NoResults)}
        if a.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(res["summary"] + ("\n→ %s" % res["overlay"] if res.get("overlay") else ""))
        return 0 if res.get("ok") else 1
    if not a.image:
        ap.error("--image 가 필요합니다 (저장 결과 다시 그리기는 --rerender)")
    # **--json 이면 표준출력에 JSON 말고 아무것도 없다**(런처가 통째로 ConvertFrom-Json 한다).
    # 비전 쪽 적재 로그(vision_infer.log) · 진행 상황은 표준에러로 보낸다.
    with contextlib.redirect_stdout(sys.stderr if a.json else sys.stdout):
        try:
            res = preview(a.image, a.models, a.out, a.config, a.profile, a.set,
                          a.config_b, a.profile_b, a.set_b, a.frames, a.recent, a.source, a.gpu)
        except Bad as exc:
            res = {"ok": False, "overlay": None, "why": str(exc), "summary": str(exc),
                   "missing": [], "warn": [], "images": []}
        except KeyboardInterrupt:
            return 130
    print(json.dumps(res, ensure_ascii=False) if a.json else text(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
