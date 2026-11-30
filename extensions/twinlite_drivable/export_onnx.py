#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TwinLiteNet+ 의 .pth 를 ONNX 로 내보낸다 — 팩 준비 단계 (한 번만, torch 가 있는 Python 으로).

팩 실행 환경(.venv · 파이 이미지)에는 torch 가 없다. 그래서 내보내기는 **torch 가 이미 있는 Python**(예: 저장소 venv)
으로 따로 돌리고, 결과 ONNX 만 weights/ 에 둔다. 받은 코드(vendor/)는 import 만 한다(학습 · demo 는 안 부른다).

  # 1) 받은 코드: manifest source.code 의 git · commit 을 vendor/ 에
  git clone https://github.com/chequanghuy/TwinLiteNetPlus extensions/twinlite_drivable/vendor
  git -C extensions/twinlite_drivable/vendor checkout 90f1b8695ae311d5123b05f8534b2e11e42499d2
  # 2) 가중치(.pth): manifest source.weights 의 url 에서 weights/ 로 (sha256 은 아래가 확인한다)
  # 3) 내보내기 (+ torch 와 onnxruntime 출력이 같은지 확인)
  python extensions/twinlite_drivable/export_onnx.py --variants nano small

받은 .pth 의 sha256 이 manifest 와 다르면 멈춘다. 내보낸 ONNX 의 sha256 은 torch 판에 따라 바뀔 수 있어 다르면
알리기만 한다(출력 비교가 통과하면 같은 모델이다). 의존: torch · onnxruntime · PyYAML(없으면 sha 확인을 건너뜀).
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def manifest_weights():
    try:
        import yaml
        m = yaml.safe_load(open(HERE / "manifest.yaml", encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {w["file"]: w for w in (m.get("source") or {}).get("weights") or []}
    for w in (m.get("prepare") or {}).get("produces") or []:
        out[w["file"]] = w
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="TwinLiteNet+ .pth → ONNX (팩 준비)")
    ap.add_argument("--variants", nargs="+", default=["nano", "small"], choices=["nano", "small", "medium", "large"])
    ap.add_argument("--vendor", default=str(HERE / "vendor"))
    ap.add_argument("--weights", default=str(HERE / "weights"))
    ap.add_argument("--height", type=int, default=384)
    ap.add_argument("--width", type=int, default=640)
    a = ap.parse_args(argv)
    known = manifest_weights()
    sys.path.insert(0, a.vendor)
    try:
        import matplotlib  # noqa: F401 — 받은 model.py 가 import 만 한다
    except ImportError:
        m = types.ModuleType("matplotlib")
        m.pyplot = types.ModuleType("matplotlib.pyplot")
        sys.modules["matplotlib"], sys.modules["matplotlib.pyplot"] = m, m.pyplot
    import numpy as np
    import onnxruntime as ort
    import torch
    from model.model import TwinLiteNetPlus  # vendor/model/model.py
    rc = 0
    for v in a.variants:
        pth = Path(a.weights) / ("%s.pth" % v)
        want = (known.get(pth.name) or {}).get("sha256")
        got = sha256(pth)
        if want and want != got:
            print("%s: sha256 다름 (%s ≠ manifest %s) — 멈춤" % (pth.name, got, want))
            return 2
        net = TwinLiteNetPlus(argparse.Namespace(config=v))
        net.load_state_dict(torch.load(pth, map_location="cpu", weights_only=True), strict=True)
        net.eval()
        out = Path(a.weights) / ("twinlitenetplus_%s_%dx%d.onnx" % (v, a.height, a.width))
        torch.onnx.export(net, torch.zeros(1, 3, a.height, a.width), str(out), input_names=["images"],
                          output_names=["drivable", "lane"], opset_version=17, dynamo=False)
        xi = torch.rand(1, 3, a.height, a.width)
        with torch.no_grad():
            da, _ll = net(xi)
        oda = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"]).run(None, {"images": xi.numpy()})[0]
        diff = float(np.abs(oda - da.numpy()).max())
        s = sha256(out)
        exp = (known.get(out.name) or {}).get("sha256")
        print("%s → %s  sha256 %s  maxdiff %.2e%s" % (pth.name, out.name, s, diff,
              "" if not exp or exp == s else "  (manifest 의 %s 와 다름 — torch 판 차이일 수 있음)" % exp[:12]))
        if diff > 1e-2:
            print("  torch 와 onnxruntime 출력이 크게 다르다 — 쓰지 말 것")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
