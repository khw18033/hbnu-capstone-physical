#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vlm_describe.py — 상황 분석(VLM): 고른 소스의 최근 장을 Qwen3-VL 에 넣어 장면을 글로 적는다.

런처에서 기능 「상황 분석(VLM)」(vlm)을 고르면 부품 76_vlm 이 이 스크립트를 창 하나로 띄운다.
  1) Redis camera_stream:<소스> 에서 소스마다 가장 최근 장만 꺼낸다 (데이터 서버가 넣는 것 — vision_infer 와 같은 입력)
  2) runners/qwen3_vl.py 의 describe(장, 질문) 로 답을 받는다 (가중치 models/qwen3-vl-2b-instruct, GPU 약 4.5 GB)
  3) 답을 창에 찍고 Redis vlm_stream:<소스> 에 넣고 --out 폴더의 <소스>.jsonl 에 적는다
     vlm_stream 항목: ts_ms · source · model · prompt · text · ms · stream_entry_id (원본 camera_stream 항목)

질문은 --prompt 로 고른다: situation(기본, 사람 · 장애물 · 위험 요소 두세 문장) | describe(한 문장) | 직접 쓴 글.
VLM 은 무겁다(한 장 약 1~3 초). --every 초마다 소스를 돌아가며 한 장씩 본다. 성능은 외부 모델의 것이다.

  python vision/vlm_describe.py --sources pi12 realsense
  python vision/vlm_describe.py --sources pi12 --once --image some.jpg   # 저장된 사진 한 장 (Redis 없이)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "vision"))

MAXLEN = 300
PROMPT_KEY = "vlm_prompt"   # 질문 입력 창(vision/vlm_prompt.py)이 쓰는 Redis 키


def decode(buf):
    import cv2
    import numpy as np
    return cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)


def latest(r, src):
    """camera_stream:<소스> 의 가장 최근 장 → (항목 id, bgr) 또는 None"""
    got = r.xrevrange("camera_stream:%s" % src, count=1)
    if not got:
        return None
    eid, f = got[0]
    buf = f.get(b"image") or f.get("image")
    if not buf:
        return None
    img = decode(buf)
    return None if img is None else ((eid.decode() if isinstance(eid, bytes) else eid), img)


def question(kind):
    from runners.qwen3_vl import PROMPTS
    return PROMPTS.get(kind, kind)


def record(src, text, ms, prompt, eid=None):
    return {"ts_ms": int(time.time() * 1000), "source": src, "model": "qwen3_vl_2b", "prompt": prompt,
            "text": text, "ms": round(ms, 1), "stream_entry_id": eid}


def main(argv=None):
    ap = argparse.ArgumentParser(description="상황 분석(VLM) — 고른 소스의 최근 장을 글로 적는다")
    ap.add_argument("--sources", nargs="+", required=True)
    ap.add_argument("--prompt", default="situation", help="situation | describe | 직접 쓴 질문")
    ap.add_argument("--every", type=float, default=3.0, help="한 소스를 본 뒤 쉬는 초")
    ap.add_argument("--redis", default="redis://127.0.0.1:6380/0")
    ap.add_argument("--out", default=None, help="결과 jsonl 폴더 (기본 stream_data/vlm/<시각>)")
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--quant", default="none", help="none | 4bit (bitsandbytes — GPU 를 약 1.5 GB 로 줄여 트윈 지도와 함께 돌린다)")
    ap.add_argument("--once", action="store_true", help="소스마다 한 번만 보고 끝낸다")
    ap.add_argument("--image", default=None, help="Redis 대신 이 사진 한 장 (시험용, --once 와 함께)")
    a = ap.parse_args(argv)

    prompt = question(a.prompt)
    out = Path(a.out or (REPO / "stream_data" / "vlm" / time.strftime("%Y%m%d_%H%M%S")))
    out.mkdir(parents=True, exist_ok=True)
    print("상황 분석(VLM) — Qwen3-VL-2B 를 올립니다 (처음 한 번 10~30 초)", flush=True)
    from runners.qwen3_vl import Runner
    t0 = time.time()
    vlm = Runner({"quant": a.quant} if a.quant != "none" else {}, a.device)
    print("  준비 (%.1fs) — 질문: %s" % (time.time() - t0, prompt), flush=True)

    r = None
    if a.image is None:
        import redis
        r = redis.Redis.from_url(a.redis)
    last = {}
    try:
        while True:
            if r is not None:                                   # 질문 입력 창(vlm_prompt.py)이 바꾼 질문
                try:
                    q = r.get(PROMPT_KEY)
                    q = q.decode("utf-8", "replace").strip() if q else ""
                    if q and question(q) != prompt:
                        prompt = question(q)
                        print("[%s] 질문 바뀜: %s" % (time.strftime("%H:%M:%S"), prompt), flush=True)
                        last.clear()                            # 새 질문은 지금 장부터 다시 답한다
                except Exception:  # noqa: BLE001
                    pass
            for src in a.sources:
                if a.image is not None:
                    import cv2
                    got = (None, cv2.imread(a.image))
                else:
                    got = latest(r, src)
                if got is None or got[1] is None:
                    print("[%s] %s: 영상이 아직 없습니다" % (time.strftime("%H:%M:%S"), src), flush=True)
                    continue
                eid, img = got
                if eid is not None and last.get(src) == eid:
                    continue                                  # 새 장이 없다
                last[src] = eid
                t1 = time.perf_counter()
                text = vlm.describe(img, prompt).strip()
                rec = record(src, text, (time.perf_counter() - t1) * 1000, prompt, eid)
                print("[%s] %s (%.1fs): %s" % (time.strftime("%H:%M:%S"), src, rec["ms"] / 1000, text), flush=True)
                with open(out / ("%s.jsonl" % src), "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                if r is not None:
                    r.xadd("vlm_stream:%s" % src, {k: ("" if v is None else str(v)) for k, v in rec.items()},
                           maxlen=MAXLEN, approximate=True)
                if not a.once:
                    time.sleep(max(0.0, a.every))
            if a.once:
                break
    except KeyboardInterrupt:
        pass
    finally:
        vlm.close()
    print("끝 — 결과 %s" % out, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
