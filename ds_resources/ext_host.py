"""외부 기능 팩 호스트 — 팩 전용 Python 으로 도는 작은 자식 프로세스 (ext/1, 2026-11-30).

**팩 venv 의 python 으로 띄운다** (ds_resources/extensions.py 의 실행기 · 시험이 띄운다). 그래서 이 파일은
표준 라이브러리 + numpy 만 쓴다 (장 풀기는 cv2 가 있으면 cv2, 없으면 PIL). ds_resources 의 다른 모듈을
import 하지 않는다 — 팩 venv 에는 core 패키지가 없을 수 있다. Redis 도 모른다: 프레임은 부모가 읽어 넘기고
결과도 부모가 쓴다. 그래서 팩이 무엇을 하든(예외 · 멈춤 · 프로세스 죽음) 죽는 것은 이 자식 하나다.

    <팩 venv python> -I ds_resources/ext_host.py --pack-dir <dir> --entry adapter:Adapter [--cfg-b64 <JSON base64>]

주고받기 (표준 입력 · 출력, 이 파일과 extensions.HostProc 이 같은 약속)
  부모 → 자식   [4바이트 길이][meta JSON] [4바이트 길이][이미지 바이트]  (big-endian). 입력이 닫히면 close() 후 끝
                meta = {ctx: {...}, synthetic: bool}  synthetic 이면 이미지 대신 회색 시험 장(480x640)을 만든다
  자식 → 부모   한 줄에 JSON 하나
                {"t": "ready", "numpy": ..., "decoder": "cv2"|"pil"|null}
                {"t": "result", "ok": true, "out": {...}, "ms": 12.3}
                {"t": "result", "ok": false, "error": "..."}     — step 의 예외 (자식은 계속 산다)
                {"t": "fatal", "error": "..."}                   — 불러오기 실패 (자식은 끝난다)
  팩이 print 해도 약속이 깨지지 않게 표준 출력(fd 1)은 표준 오류로 돌리고, 약속은 처음의 fd 1 복사본에만 쓴다.
"""
import argparse
import base64
import importlib
import json
import os
import struct
import sys
import time
import traceback


def _jsonable(o):
    """numpy 값 · 튜플을 JSON 으로 — 팩이 numpy 배열을 그대로 돌려줘도 받는다"""
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, (set, tuple)):
        return list(o)
    if isinstance(o, bytes):
        return base64.b64encode(o).decode("ascii")
    raise TypeError("JSON 으로 못 바꿈: %s" % type(o).__name__)


class _Proto:
    def __init__(self):
        self.out = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
        os.dup2(2, 1)                      # 팩의 print 는 표준 오류로
        sys.stdout = sys.stderr
        self.inp = sys.stdin.buffer

    def send(self, **msg):
        self.out.write(json.dumps(msg, ensure_ascii=False, default=_jsonable) + "\n")
        self.out.flush()

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.inp.read(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def recv(self):
        """→ (meta, 이미지 바이트) 또는 None (입력이 닫힘)"""
        head = self._read(4)
        if head is None:
            return None
        meta = json.loads(self._read(struct.unpack(">I", head)[0]) or b"{}")
        head = self._read(4)
        if head is None:
            return None
        n = struct.unpack(">I", head)[0]
        data = self._read(n) if n else b""
        return meta, data


def _decoder():
    try:
        import cv2  # noqa: F401
        return "cv2"
    except Exception:  # noqa: BLE001
        pass
    try:
        import PIL  # noqa: F401
        return "pil"
    except Exception:  # noqa: BLE001
        return None


def decode(data, synthetic, np, how):
    """이미지 바이트 → BGR uint8 (H, W, 3). synthetic 이면 위가 밝고 아래가 어두운 회색 장"""
    if synthetic or not data:
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        img[:] = np.linspace(200, 60, 480, dtype=np.uint8)[:, None, None]
        return img
    if how == "cv2":
        import cv2
        img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("이미지를 풀지 못함 (cv2)")
        return img
    if how == "pil":
        import io

        from PIL import Image
        rgb = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
        return np.ascontiguousarray(rgb[:, :, ::-1])
    raise ValueError("이미지를 풀 도구가 없음 — 팩 requirements 에 opencv-python-headless 나 pillow 를 넣는다")


def main(argv=None):
    ap = argparse.ArgumentParser(description="외부 기능 팩 호스트 (ext/1)")
    ap.add_argument("--pack-dir", required=True)
    ap.add_argument("--entry", default="adapter:Adapter")
    ap.add_argument("--cfg-b64", default="")
    a = ap.parse_args(argv)
    proto = _Proto()
    pack = os.path.abspath(a.pack_dir)
    for p in (os.path.join(pack, "vendor"), pack):
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        import numpy as np
        cfg = json.loads(base64.b64decode(a.cfg_b64).decode("utf-8")) if a.cfg_b64 else {}
        mod_name, _, cls_name = a.entry.partition(":")
        cls = getattr(importlib.import_module(mod_name), cls_name or "Adapter")
        inst = cls(cfg, pack)
    except BaseException as e:  # noqa: BLE001 — 무엇이든 부모에게 알리고 끝낸다
        proto.send(t="fatal", error="%s: %s" % (type(e).__name__, e), trace=traceback.format_exc()[-2000:])
        return 2
    how = _decoder()
    proto.send(t="ready", numpy=np.__version__, decoder=how, pid=os.getpid())
    try:
        while True:
            got = proto.recv()
            if got is None:
                break
            meta, data = got
            t0 = time.perf_counter()
            try:
                frame = decode(data, bool(meta.get("synthetic")), np, how)
                out = inst.step(frame, dict(meta.get("ctx") or {}))
                if not isinstance(out, dict):
                    raise TypeError("step 은 dict 를 돌려줘야 한다 (받은 것: %s)" % type(out).__name__)
                proto.send(t="result", ok=True, out=out, ms=round((time.perf_counter() - t0) * 1000, 1),
                           shape=list(frame.shape))
            except Exception as e:  # noqa: BLE001 — 한 장의 실패는 알리고 다음 장으로
                proto.send(t="result", ok=False, error="%s: %s" % (type(e).__name__, e),
                           trace=traceback.format_exc()[-2000:])
    finally:
        close = getattr(inst, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
