#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vlm_prompt.py — 상황 분석(VLM) 질문 입력 창.

한 줄 질문을 치면 Redis vlm_prompt 에 넣고, 돌고 있는 vision/vlm_describe.py 가 다음 장부터 그 질문으로 답한다.
답은 Redis vlm_stream:<소스> 에 남고 트윈 지도(--labels)가 카메라 위에 띄운다. 이 창에도 최근 답을 보여 준다.
  situation · describe 는 미리 정한 질문, 그 밖의 글은 그대로 질문.

  python vision/vlm_prompt.py --sources ep-001
"""
import argparse
import time

import redis

KEY = "vlm_prompt"


def main(argv=None):
    ap = argparse.ArgumentParser(description="상황 분석(VLM) 질문 입력")
    ap.add_argument("--sources", nargs="*", default=[])
    ap.add_argument("--redis", default="redis://127.0.0.1:6380/0")
    a = ap.parse_args(argv)
    r = redis.Redis.from_url(a.redis)
    print("상황 분석(VLM) 질문 입력 — 한 줄을 치고 Enter. 비우면 지금 질문 유지, Ctrl+C 로 끝", flush=True)
    print("대상 소스: %s" % (", ".join(a.sources) if a.sources else "(VLM 이 켠 소스 전부)"), flush=True)
    cur = r.get(KEY)
    if cur:
        print("지금 질문: %s" % cur.decode("utf-8", "replace"), flush=True)
    while True:
        try:
            q = input("\n질문> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q:
            r.set(KEY, q)
            print("[%s] 보냄 → 대상 %s. 다음 장부터 이 질문으로 답합니다 (한 장에 수십 초)" % (
                time.strftime("%H:%M:%S"), ", ".join(a.sources) or "VLM 소스 전부"), flush=True)
        t0 = time.time()
        seen = set()
        while time.time() - t0 < 120 and len(seen) < max(1, len(a.sources)):  # 새 답을 기다려 보여 준다
            for src in a.sources:
                got = r.xrevrange("vlm_stream:%s" % src, count=1)
                if not got or src in seen:
                    continue
                eid, f = got[0]
                if int(eid.decode().split("-")[0]) / 1000.0 > t0 + 1.0:
                    seen.add(src)
                    print("[%s] 답 (%s): %s" % (time.strftime("%H:%M:%S"), src,
                                               (f.get(b"text") or b"").decode("utf-8", "replace")), flush=True)
            time.sleep(0.5)
    return 0


if __name__ == "__main__":
    main()
