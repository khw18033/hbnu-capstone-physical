"""외부 기능 팩 — 공개 · 무료 오픈소스를 우리 기능(capability)의 공급자로 붙인다 (ext/1, core, 2026-11-30).

표준 라이브러리 + PyYAML 만 쓴다 (redis 는 실행기 `run` 안에서만 늦게 부른다). 목적은 「우리 확장 구조가
남의 모델도 코드 수정 없이 받는다」를 보이는 것이다. **성능은 보장하지 않는다** — 화면에는 늘
「외부 · 성능 보장 안 함」 꼬리표가 붙는다.

팩 = extensions/<id>/ (DS_EXT_DIR 로 바꿀 수 있다)
  manifest.yaml        팩 정의 (커밋한다) — 칸은 아래 MANIFEST_KEYS, 설명은 docs/외부_기능_팩_만들기.md
  adapter.py           class Adapter: __init__(cfg, pack_dir) · step(frame_bgr, ctx) -> dict · close()
  requirements.txt     팩 전용 환경에 깔 것 (core 에는 깔지 않는다)
  vendor/  weights/  .venv/  .state.json      설치가 만든다 (git 제외)

라이선스 — 코드(license) · 가중치(weights_license) 를 적어야 하고, 검사가 종류를 알려 준다(허용형 · 카피레프트 ·
  비상업 · 불명). 어떤 라이선스를 쓸지는 사용자의 선택이다 — 막지 않는다. 허용형(PERMISSIVE_LICENSES)이 아니면 경고로
  보여 주고, 설치할 때 사용자의 동의(--accept-license)를 받는다. warranty: none 은 반드시 적는다.

명령
  python -m ds_resources.extensions list [--json]
  python -m ds_resources.extensions info <id> [--json]
  python -m ds_resources.extensions check <id | 폴더 | manifest.yaml | https://…/manifest.yaml> [--json]
  python -m ds_resources.extensions add <폴더 | manifest.yaml | URL> [--json]       (팩 폴더로 복사만)
  python -m ds_resources.extensions install <id | 폴더 | URL> [--json]              (add → 코드 · 가중치 · venv)
  python -m ds_resources.extensions test <id> [--image 파일] [--json]               (장 한 장으로 Adapter.step)
  python -m ds_resources.extensions register <id> [--force] · unregister <id>      (레지스트리 공급자로 보이기)
  python -m ds_resources.extensions uninstall <id> [--purge]
  python -m ds_resources.extensions run <id> --source <src> --redis <url> [--fps N]   (실행기 — 계약 1)
  python -m ds_resources.extensions task-start <ext_install | ext_test> --args-b64 <JSON base64>   (작업 센터로)

실행기 run — camera_stream:<src> 의 가장 최근 장을 읽어 팩 호스트(ds_resources/ext_host.py, **팩 venv 의
python** 으로 띄운 자식)에 넘기고, 결과를 nav_stream:<src> (XADD maxlen 300, 필드 data = nav/1 JSON) 에 쓴다.
하트비트 ext_telemetry:<id>:<src> (SET, 15초 뒤 사라짐). 자식이 죽거나 멈추면 그 팩만 다시 띄운다(뒤로 물러나며);
연달아 MAX_RESTARTS 번 실패하면 실행기도 끝난다(코드 3). core 프로세스는 건드리지 않는다.

레지스트리 연결 — overlay(reg): **등록한** 팩을 레지스트리 models.<id> 로 얹는다 (provides = [capability, …]).
그 기능의 슬롯이 needs: [<capability>] · auto 면 팩 id 가 선택지에 저절로 뜬다. 파일(model_registry.yaml)은 고치지 않는다.
"""
import argparse
import base64
import hashlib
import json
import math
import os
import queue
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ds_resources import settings  # noqa: E402

FORMAT = "ext/1"
NAV_SCHEMA = "nav/1"
HOST = REPO / "ds_resources" / "ext_host.py"
#: 허용형 라이선스 (SPDX) — 이것이면 경고 없이 설치한다. 아니면 막지 않고 경고 · 동의만 받는다
PERMISSIVE_LICENSES = ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0")
ALLOWED_LICENSES = PERMISSIVE_LICENSES          # 옛 이름
MANIFEST_REQUIRED = ("id", "version", "name", "license", "warranty", "source", "capability", "stage", "runs_on",
                     "resources", "inputs", "outputs", "entry")
#: 칸 — 추가만 한다
MANIFEST_KEYS = MANIFEST_REQUIRED + ("weights_license", "python", "note", "provides", "files", "config", "homepage",
                                     "test_image",
                                     # 기기 단계 팩(twinlite 등): 팩을 담은 기기 이미지 · 라이선스 근거 URL · 설치 전 준비(ONNX 내보내기 등)
                                     "image", "license_evidence", "prepare")
STAGES = ("server", "device")
RUNS_ON = ("gpu", "cpu_x86", "cpu_arm64")
INPUTS = ("camera", "depth", "goal_image")
OUTPUT_STREAMS = ("nav_stream",)
OUTPUT_KINDS = ("waypoints", "drivable_mask")
ID_RE = re.compile(r"[a-z][a-z0-9_]{1,40}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
COMMIT_RE = re.compile(r"[0-9a-f]{40}\Z")
ENTRY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*\Z")
#: 팩 폴더로 복사 · 내려받는 작은 파일의 크기 한도 (manifest · adapter · requirements · 시험 장)
SMALL_MAX = 8 * 1024 * 1024
NAV_MAXLEN = 300
TELEMETRY_TTL_S = 15
LOAD_TIMEOUT_S = 300.0       # 자식이 팩을 불러오기(가중치 적재 포함)까지
STEP_TIMEOUT_S = 30.0        # 장 하나
MAX_RESTARTS = 5             # 연달아 실패하면 실행기도 끝낸다
TAG_KO = "외부 · 성능 보장 안 함"
TAG_EN = "external · no performance guarantee"


class ExtError(RuntimeError):
    """사람이 읽는 한 줄 — 팩 하나의 문제 (core 는 그대로)"""


# ---------------------------------------------------------------- 자리
def ext_dir():
    v = os.environ.get("DS_EXT_DIR")
    return Path(v).expanduser().resolve() if v else settings.ds_home() / "extensions"


def pack_dir(pid):
    if not ID_RE.match(str(pid)):
        raise ExtError("팩 id %r 는 영문 소문자로 시작하고 영문 소문자 · 숫자 · _ 만 (2~41자)" % (pid,))
    return ext_dir() / str(pid)


def _now():
    return datetime.now().isoformat(timespec="seconds")


def read_state(pid):
    try:
        d = json.loads((pack_dir(pid) / ".state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, ExtError):
        return {}


def write_state(pid, **kw):
    st = read_state(pid)
    st.update(kw)
    p = pack_dir(pid) / ".state.json"
    tmp = p.with_name(".state.json.%d.tmp" % os.getpid())
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return st


# ---------------------------------------------------------------- 라이선스
def license_verdict(spdx):
    """SPDX 식 → (허용형인가, 까닭). OR 는 하나만 허용형이면 되고, AND 는 모두 허용형이어야 한다.
    허용형이 아니어도 막지 않는다 — 까닭은 사용자가 고를 수 있게 보여 주는 설명이다"""
    s = str(spdx or "").strip()
    if not s or s.lower() in ("none", "unknown", "noassertion", "null", "?"):
        return False, "라이선스 불명 — 쓰기 전에 원래 배포처에서 확인"
    s = s.strip("()").strip()
    if re.search(r"\s+OR\s+", s):
        parts = [x.strip("() ") for x in re.split(r"\s+OR\s+", s)]
        vs = [license_verdict(x) for x in parts]
        ok = [p for p, v in zip(parts, vs) if v[0]]
        return (True, "%s 로 씀 (허용형)" % ok[0]) if ok else (False, "; ".join(v[1] for v in vs))
    if re.search(r"\s+AND\s+", s):
        vs = [license_verdict(x.strip("() ")) for x in re.split(r"\s+AND\s+", s)]
        bad = [v[1] for v in vs if not v[0]]
        return (False, "; ".join(bad)) if bad else (True, "허용형")
    if " WITH " in s:
        return False, "%s — 예외 조항이 붙은 라이선스, 조건 확인" % s
    low = s.lower()
    if "-nc" in low or "noncommercial" in low or "non-commercial" in low:
        return False, "%s — 비상업(NC) 라이선스, 상업 사용 불가" % s
    if re.match(r"(a|l)?gpl", low):
        return False, "%s — 카피레프트(GPL 계열), 배포 · 서비스 시 소스 공개 조건 확인" % s
    if s in PERMISSIVE_LICENSES:
        return True, "허용형"
    return False, "%s — 허용형 목록(%s) 밖, 조건 확인" % (s, ", ".join(PERMISSIVE_LICENSES))


# ---------------------------------------------------------------- manifest 읽기 · 검사
def _is_url(s):
    return str(s).startswith(("http://", "https://"))


def _fetch_small(url, limit=SMALL_MAX, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "data-stream-ext/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — https 주소만 받는다(_is_url)
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ExtError("%s 가 너무 큼 (%d 바이트 넘음)" % (url, limit))
    return data


def _manifest_path(src):
    """id · 폴더 · manifest.yaml → manifest.yaml 경로 (URL 은 None)"""
    s = str(src)
    if _is_url(s):
        return None
    if ID_RE.match(s) and (ext_dir() / s / "manifest.yaml").is_file():
        return ext_dir() / s / "manifest.yaml"
    p = Path(s).expanduser()
    if p.is_dir():
        p = p / "manifest.yaml"
    if not p.is_file():
        raise ExtError("manifest 를 찾지 못함: %s" % s)
    return p.resolve()


def load_manifest(src):
    """→ (manifest 사전, 팩 원본 자리: 폴더 Path | 기본 URL 글)"""
    p = _manifest_path(src)
    if p is None:
        raw = _fetch_small(str(src))
        base = str(src).rsplit("/", 1)[0] + "/"
    else:
        raw = p.read_bytes()
        base = p.parent
    try:
        m = yaml.safe_load(raw.decode("utf-8")) or {}
    except (ValueError, yaml.YAMLError) as e:
        raise ExtError("manifest 를 읽지 못함: %s" % e)
    if not isinstance(m, dict):
        raise ExtError("manifest 는 사전이어야 한다")
    return m, base


def _rel_ok(name):
    p = Path(str(name))
    return bool(str(name)) and not p.is_absolute() and ".." not in p.parts and not str(name).startswith("~")


def entry_file(m):
    mod = str(m.get("entry") or "adapter:Adapter").partition(":")[0]
    return mod.replace(".", "/") + ".py"


def requirements_file(m):
    py = m.get("python") or {}
    return str(py.get("requirements") or "") if isinstance(py, dict) else ""


def pack_files(m):
    """팩 폴더에 있어야 하는 작은 파일 — files 칸이 있으면 그것, 없으면 manifest · 진입 모듈 · requirements · 시험 장"""
    out = ["manifest.yaml"]
    extra = m.get("files") or [entry_file(m), requirements_file(m), m.get("test_image")]
    for f in extra:
        if f and str(f) not in out:
            out.append(str(f))
    return out


def _function_names(funcs=None):
    if funcs is not None:
        return set(funcs)
    from ds_resources import functions as fnc
    return set(fnc.load())


def check(m, funcs=None):
    """manifest 사전 → {ok, errors, warnings, licenses, …}. 예외 대신 까닭을 모두 모은다 (화면이 한 번에 보인다)"""
    errs, warns = [], []
    if not isinstance(m, dict):
        return {"ok": False, "errors": ["manifest 는 사전이어야 한다"], "warnings": [], "licenses": {}}
    extra = sorted(set(m) - set(MANIFEST_KEYS))
    if extra:
        errs.append("모르는 칸 %s (가능: %s)" % (", ".join(extra), ", ".join(MANIFEST_KEYS)))
    for k in MANIFEST_REQUIRED:
        if m.get(k) in (None, "", [], {}):
            errs.append("%s 칸이 없다" % k)
    pid = str(m.get("id") or "")
    if pid and not ID_RE.match(pid):
        errs.append("id %r 는 영문 소문자로 시작하고 영문 소문자 · 숫자 · _ 만 (2~41자)" % pid)
    name = m.get("name")
    if name is not None and not (isinstance(name, dict) and name.get("ko") and name.get("en")):
        errs.append("name 은 {ko, en} 둘 다")
    if m.get("warranty") is not None and str(m.get("warranty")).lower() != "none":
        errs.append("warranty 는 none 이어야 한다 (성능 · 결과를 보장하지 않는다는 표시)")
    # 라이선스 — 코드와 가중치 둘 다
    src = m.get("source") if isinstance(m.get("source"), dict) else {}
    weights = src.get("weights") or []
    lic = {}
    ok, why = license_verdict(m.get("license"))
    lic["code"] = {"spdx": m.get("license"), "ok": ok, "why": why}
    if not ok:
        warns.append("코드 라이선스: " + why)
    wl = m.get("weights_license")
    if weights or wl not in (None, "", "none"):
        ok, why = license_verdict(wl)
        lic["weights"] = {"spdx": wl, "ok": ok, "why": why}
        if not ok:
            warns.append("가중치 라이선스: " + why)
    else:
        lic["weights"] = {"spdx": None, "ok": True, "why": "가중치 없음"}
    # 받을 것
    if m.get("source") is not None and not isinstance(m.get("source"), dict):
        errs.append("source 는 {code, weights} 사전")
    code = src.get("code")
    if code is not None:
        if not isinstance(code, dict) or not code.get("git") or not code.get("commit"):
            errs.append("source.code 는 {git, commit} 이나 null")
        else:
            if not COMMIT_RE.match(str(code["commit"])):
                errs.append("source.code.commit 은 40자리 커밋 해시 (가지 · 태그 이름은 안 됨 — 고정해야 재현된다)")
            g = str(code["git"])
            if not (g.startswith(("https://", "file://")) or Path(g).is_absolute()):
                errs.append("source.code.git 은 https:// 주소 (받은 것: %s)" % g)
    if not isinstance(weights, list):
        errs.append("source.weights 는 목록")
        weights = []
    for i, w in enumerate(weights):
        what = "source.weights[%d]" % i
        if not isinstance(w, dict):
            errs.append("%s 는 {url|hf, file, sha256}" % what)
            continue
        if not (w.get("url") or w.get("hf")):
            errs.append("%s 에 url 이나 hf 가 없다" % what)
        if w.get("url") and not str(w["url"]).startswith(("https://", "file://")):
            errs.append("%s.url 은 https:// (받은 것: %s)" % (what, w["url"]))
        if not w.get("file") or not _rel_ok(w.get("file")):
            errs.append("%s.file 은 weights/ 아래 상대 경로" % what)
        if not SHA_RE.match(str(w.get("sha256") or "").lower()):
            errs.append("%s.sha256 은 64자리 16진수 (받은 파일을 검증한다)" % what)
    # 기능 · 도는 곳
    cap = m.get("capability")
    if cap:
        try:
            names = _function_names(funcs)
            if str(cap) not in names:
                errs.append("capability %r 가 레지스트리 functions 에 없다" % cap)
        except Exception as e:  # noqa: BLE001
            errs.append("레지스트리를 읽지 못함: %s" % e)
    if m.get("stage") is not None and m.get("stage") not in STAGES:
        errs.append("stage 는 %s 중 하나" % " · ".join(STAGES))
    ro = m.get("runs_on")
    if ro is not None:
        bad = [x for x in (ro if isinstance(ro, list) else [ro]) if x not in RUNS_ON]
        if not isinstance(ro, list) or bad:
            errs.append("runs_on 은 %s 의 목록" % " · ".join(RUNS_ON))
    res = m.get("resources")
    if res is not None:
        if not isinstance(res, dict):
            errs.append("resources 는 {gpu_mb, mem_mb, cpu_m}")
        else:
            for k, v in res.items():
                if k not in ("gpu_mb", "mem_mb", "cpu_m"):
                    errs.append("resources 에 모르는 칸 %s" % k)
                elif v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                    errs.append("resources.%s 는 0 이상의 수" % k)
    inp = m.get("inputs")
    if inp is not None and (not isinstance(inp, list) or [x for x in inp if x not in INPUTS]):
        errs.append("inputs 는 %s 의 목록" % " · ".join(INPUTS))
    out = m.get("outputs")
    if out is not None:
        if not isinstance(out, dict) or out.get("stream") not in OUTPUT_STREAMS or out.get("kind") not in OUTPUT_KINDS:
            errs.append("outputs 는 {stream: %s, kind: %s}" % ("|".join(OUTPUT_STREAMS), "|".join(OUTPUT_KINDS)))
    if m.get("entry") and not ENTRY_RE.match(str(m["entry"])):
        errs.append("entry 는 「모듈:클래스」 (예: adapter:Adapter)")
    py = m.get("python")
    if py is not None:
        if not isinstance(py, dict) or set(py) - {"requirements", "inherit_system"}:
            errs.append("python 은 {requirements, inherit_system}")
        elif py.get("requirements") and not _rel_ok(py["requirements"]):
            errs.append("python.requirements 는 팩 폴더 안의 상대 경로")
    for f in (m.get("files") or []):
        if not _rel_ok(f):
            errs.append("files 의 %r 는 팩 폴더 안의 상대 경로여야 한다" % f)
    if m.get("provides") is not None and not isinstance(m.get("provides"), list):
        errs.append("provides 는 능력 이름 목록")
    if m.get("config") is not None and not isinstance(m.get("config"), dict):
        errs.append("config 는 사전 (Adapter 의 cfg 로 간다)")
    if m.get("stage") == "device" and isinstance(ro, list) and "cpu_arm64" not in ro:
        warns.append("기기 단계(device)인데 runs_on 에 cpu_arm64 가 없다 — 파이에는 놓이지 않는다")
    return {"ok": not errs, "errors": errs, "warnings": warns, "licenses": lic, "id": pid or None,
            "license_consent": any(not v.get("ok") for v in lic.values()),     # 설치 때 사용자 동의가 필요한가
            "name": name if isinstance(name, dict) else None, "version": m.get("version"),
            "capability": cap, "stage": m.get("stage"), "runs_on": ro, "warranty": m.get("warranty"),
            "tag": {"ko": TAG_KO, "en": TAG_EN}}


def check_src(src, funcs=None):
    """id · 폴더 · URL 을 읽어 검사 → check 결과 + installed · tested · registered"""
    try:
        m, _base = load_manifest(src)
    except (ExtError, OSError) as e:
        return {"ok": False, "errors": [str(e)], "warnings": [], "licenses": {}}
    r = check(m, funcs)
    if r.get("id") and ID_RE.match(r["id"]):
        st = read_state(r["id"])
        r.update(installed=bool(st.get("installed")), tested=bool((st.get("tested") or {}).get("ok")),
                 registered=bool(st.get("registered")))
    return r


# ---------------------------------------------------------------- 더하기 · 설치
def _say(log, msg):
    if log:
        log(msg)


def add(src, funcs=None, log=None):
    """팩 원본(폴더 · manifest · URL)을 extensions/<id>/ 로 들인다 → id. 검사를 통과해야 들인다"""
    s = str(src)
    if ID_RE.match(s) and (ext_dir() / s / "manifest.yaml").is_file():
        m, _ = load_manifest(s)
        r = check(m, funcs)
        if not r["ok"]:
            raise ExtError("; ".join(r["errors"]))
        return s
    m, base = load_manifest(s)
    r = check(m, funcs)
    if not r["ok"]:
        raise ExtError("; ".join(r["errors"]))
    pid = r["id"]
    dest = pack_dir(pid)
    if isinstance(base, Path) and base.resolve() == dest.resolve():
        return pid
    dest.mkdir(parents=True, exist_ok=True)
    for f in pack_files(m):
        target = dest / f
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(base, Path):
            srcf = base / f
            if not srcf.is_file():
                if f == m.get("test_image"):
                    continue
                raise ExtError("팩 파일이 없다: %s" % srcf)
            if srcf.stat().st_size > SMALL_MAX:
                raise ExtError("팩 파일이 너무 큼: %s (가중치는 source.weights 로)" % srcf)
            shutil.copyfile(srcf, target)
        else:
            try:
                target.write_bytes(_fetch_small(urllib.parse.urljoin(base, f)))
            except Exception as e:  # noqa: BLE001
                if f == m.get("test_image"):
                    continue
                raise ExtError("팩 파일을 받지 못함 %s: %s" % (f, e))
        _say(log, "팩 파일: %s" % f)
    return pid


def _git(argv, cwd=None, timeout=900):
    p = subprocess.run(["git"] + argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise ExtError("git %s 실패: %s" % (argv[0], (p.stderr or p.stdout).strip()[-400:]))
    return p.stdout.strip()


def fetch_code(pid, m, log=None):
    """source.code → vendor/ (커밋 고정). 이미 그 커밋이면 건너뛴다 → 커밋 | None"""
    code = (m.get("source") or {}).get("code")
    if not code:
        return None
    d = pack_dir(pid)
    vendor = d / "vendor"
    want = str(code["commit"])
    if (vendor / ".git").exists():
        try:
            if _git(["rev-parse", "HEAD"], cwd=vendor) == want:
                _say(log, "코드: 이미 %s" % want[:12])
                return want
        except ExtError:
            pass
        shutil.rmtree(vendor)
    tmp = d / "vendor.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    _say(log, "코드 받기: %s @ %s" % (code["git"], want[:12]))
    _git(["clone", "--quiet", "--no-checkout", str(code["git"]), str(tmp)])
    try:
        _git(["checkout", "--quiet", "--detach", want], cwd=tmp)
        got = _git(["rev-parse", "HEAD"], cwd=tmp)
        if got != want:
            raise ExtError("받은 코드의 커밋이 다르다 (%s ≠ %s)" % (got, want))
    except ExtError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    os.replace(tmp, vendor)
    return want


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def weight_url(w):
    if w.get("url"):
        return str(w["url"])
    rev = str(w.get("revision") or "main")
    return "https://huggingface.co/%s/resolve/%s/%s" % (w["hf"], urllib.parse.quote(rev), urllib.parse.quote(w["file"]))


def fetch_weights(pid, m, log=None):
    """source.weights → weights/<file>, sha256 로 검증. 틀리면 지우고 ExtError → [{file, sha256}]"""
    out = []
    ws = (m.get("source") or {}).get("weights") or []
    for i, w in enumerate(ws):
        dest = pack_dir(pid) / "weights" / str(w["file"])
        want = str(w["sha256"]).lower()
        if dest.is_file() and sha256_file(dest) == want:
            _say(log, "가중치: 이미 있음 %s" % w["file"])
            out.append({"file": str(w["file"]), "sha256": want})
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        url = weight_url(w)
        _say(log, "가중치 받기: %s" % url)
        h = hashlib.sha256()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "data-stream-ext/1"})
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:  # noqa: S310
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
        except Exception as e:  # noqa: BLE001
            part.unlink(missing_ok=True)
            raise ExtError("가중치를 받지 못함 %s: %s" % (w["file"], e))
        got = h.hexdigest()
        if got != want:
            part.unlink(missing_ok=True)
            raise ExtError("sha256 불일치 %s — 받은 것 %s, manifest %s (파일을 지웠다)" % (w["file"], got[:16], want[:16]))
        os.replace(part, dest)
        out.append({"file": str(w["file"]), "sha256": want})
        print("@@progress %d/%d" % (i + 1, len(ws)), flush=True)
    return out


def venv_python(pid):
    return pack_dir(pid) / ".venv" / "bin" / "python"


def _core_site():
    """core venv 의 site-packages (inherit_system 일 때 팩 venv 가 같이 본다)"""
    p = subprocess.run([settings.python(), "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
                       capture_output=True, text=True, timeout=60)
    return p.stdout.strip() if p.returncode == 0 else ""


def make_venv(pid, m, log=None):
    """팩 전용 환경 extensions/<id>/.venv — 시스템 site 를 상속하지 않는다.
    python.inherit_system: true 면 --system-site-packages 와 core venv site-packages(.pth)를 함께 본다
    (torch 같은 큰 것을 다시 받지 않게). requirements 가 있으면 pip 로 깐다 → venv python 경로"""
    d = pack_dir(pid)
    py = m.get("python") or {}
    inherit = bool(py.get("inherit_system"))
    reqf = requirements_file(m)
    req = d / reqf if reqf else None
    has_req = bool(req and req.is_file() and any(
        ln.strip() and not ln.strip().startswith("#") for ln in req.read_text(encoding="utf-8").splitlines()))
    stamp = hashlib.sha256(((req.read_bytes() if has_req else b"") + (b"inherit" if inherit else b""))).hexdigest()
    vpy = venv_python(pid)
    if vpy.exists() and (d / ".venv" / ".ds_stamp").is_file() and (d / ".venv" / ".ds_stamp").read_text() == stamp:
        _say(log, "환경: 이미 있음")
        return str(vpy)
    if (d / ".venv").exists():
        shutil.rmtree(d / ".venv")
    argv = [settings.python(), "-m", "venv"]
    if inherit:
        argv.append("--system-site-packages")
    if not has_req:
        argv.append("--without-pip")
    argv.append(str(d / ".venv"))
    _say(log, "환경 만들기: %s" % " ".join(argv[2:]))
    p = subprocess.run(argv, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise ExtError("venv 를 만들지 못함: %s" % (p.stderr or p.stdout).strip()[-400:])
    if inherit:
        site = _core_site()
        q = subprocess.run([str(vpy), "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
                           capture_output=True, text=True, timeout=60)
        if site and q.returncode == 0 and q.stdout.strip() != site:
            Path(q.stdout.strip(), "_ds_core.pth").write_text(site + "\n", encoding="utf-8")
    if has_req:
        _say(log, "패키지 깔기: %s" % reqf)
        p = subprocess.run([str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)],
                           text=True, timeout=3600)
        if p.returncode != 0:
            raise ExtError("pip install 실패 (rc=%d) — 위 로그를 본다" % p.returncode)
    (d / ".venv" / ".ds_stamp").write_text(stamp)
    return str(vpy)


def install(src, funcs=None, log=print, accept_license=False):
    """add → 코드(커밋 고정) → 가중치(sha256) → 팩 venv → .state.json installed. 실패하면 ExtError (core 는 그대로).
    라이선스가 허용형이 아니면 accept_license(사용자 동의)가 있어야 받는다 — 막는 것이 아니라 확인을 받는 것이다"""
    print("@@progress 0/4", flush=True)
    pid = add(src, funcs, log)
    m, _ = load_manifest(pid)
    lic = check(m, funcs).get("licenses") or {}
    need = ["%s %s" % ({"code": "코드", "weights": "가중치"}[k], v.get("why")) for k, v in lic.items() if not v.get("ok")]
    if need and not accept_license:
        raise ExtError("라이선스 동의가 필요합니다 (" + "; ".join(need) + ") — 확인 후 --accept-license 로 설치")
    print("@@progress 1/4", flush=True)
    commit = fetch_code(pid, m, log)
    print("@@progress 2/4", flush=True)
    weights = fetch_weights(pid, m, log)
    print("@@progress 3/4", flush=True)
    py = make_venv(pid, m, log)
    print("@@progress 4/4", flush=True)
    st = write_state(pid, installed={"version": str(m.get("version")), "commit": commit, "weights": weights,
                                     "python": py, "inherit_system": bool((m.get("python") or {}).get("inherit_system")),
                                     "at": _now()}, tested=None)
    return {"ok": True, "id": pid, "installed": st["installed"]}


def uninstall(pid, purge=False):
    d = pack_dir(pid)
    if not d.exists():
        raise ExtError("없는 팩: %s" % pid)
    removed = []
    for name in (".venv", "vendor", "vendor.tmp", "weights", ".state.json"):
        p = d / name
        if p.is_dir():
            shutil.rmtree(p)
            removed.append(name)
        elif p.exists():
            p.unlink()
            removed.append(name)
    if purge:
        shutil.rmtree(d)
        removed.append("(팩 폴더)")
    return {"ok": True, "id": pid, "removed": removed}


# ---------------------------------------------------------------- 자식 호스트
class HostProc:
    """팩 호스트 자식 하나 — 띄우기 · 장 보내기 · 결과 받기 · 끄기. 자식이 무엇을 하든 여기서 예외는 ExtError 뿐이다"""

    def __init__(self, pid, python=None, cfg=None, stderr=None):
        self.pid = pid
        m, _ = load_manifest(pid)
        self.m = m
        st = read_state(pid)
        self.python = python or (st.get("installed") or {}).get("python") or str(venv_python(pid))
        if not Path(self.python).exists():
            raise ExtError("팩 환경이 없다 (%s) — 먼저 install" % self.python)
        conf = dict(m.get("config") or {})
        conf.update(cfg or {})
        self.cfg = conf
        self.stderr = stderr
        self.p = None
        self.q = queue.Queue()
        self.info = {}

    def start(self, timeout=LOAD_TIMEOUT_S):
        b64 = base64.b64encode(json.dumps(self.cfg, ensure_ascii=False).encode("utf-8")).decode("ascii")
        argv = [self.python, "-I", str(HOST), "--pack-dir", str(pack_dir(self.pid)),
                "--entry", str(self.m.get("entry") or "adapter:Adapter"), "--cfg-b64", b64]
        self.p = subprocess.Popen(argv, cwd=str(pack_dir(self.pid)), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.stderr, start_new_session=True, close_fds=True)
        threading.Thread(target=self._pump, args=(self.p, self.q), daemon=True).start()
        msg = self._get(timeout, "불러오기")
        if msg.get("t") == "fatal":
            self.kill()
            raise ExtError("팩을 불러오지 못함: %s" % msg.get("error"))
        if msg.get("t") != "ready":
            self.kill()
            raise ExtError("팩 호스트가 이상한 답: %r" % (msg,))
        self.info = msg
        return msg

    @staticmethod
    def _pump(p, q):
        for line in p.stdout:
            try:
                q.put(json.loads(line.decode("utf-8")))
            except ValueError:
                continue
        q.put(None)

    def _get(self, timeout, what):
        try:
            msg = self.q.get(timeout=timeout)
        except queue.Empty:
            self.kill()
            raise ExtError("팩이 %s 에서 %.0f초 동안 답이 없다 — 끔" % (what, timeout))
        if msg is None:
            rc = self.p.wait(timeout=5) if self.p else None
            raise ExtError("팩 호스트가 끝남 (rc=%s) — %s 중" % (rc, what))
        return msg

    def step(self, image=b"", ctx=None, synthetic=False, timeout=STEP_TIMEOUT_S):
        """→ {t: result, ok, out|error, ms}. 자식이 죽었거나 멈추면 ExtError"""
        if self.p is None or self.p.poll() is not None:
            raise ExtError("팩 호스트가 돌고 있지 않다")
        meta = json.dumps({"ctx": ctx or {}, "synthetic": bool(synthetic)}, ensure_ascii=False).encode("utf-8")
        data = bytes(image or b"")
        try:
            self.p.stdin.write(struct.pack(">I", len(meta)) + meta + struct.pack(">I", len(data)) + data)
            self.p.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise ExtError("팩 호스트에 장을 못 보냄: %s" % e)
        return self._get(timeout, "step")

    def close(self, wait=5.0):
        if self.p is None:
            return
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            self.kill()
        self.p = None

    def kill(self):
        if self.p is None:
            return
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# ---------------------------------------------------------------- 결과 고르기 (nav/1)
def _pt(v, what):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ExtError("%s 는 [a, b] 쌍이어야 한다" % what)
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
            raise ExtError("%s 에 수가 아닌 값 %r" % (what, x))
        out.append(round(float(x), 4))
    return out


def nav_record(out, pid, capability, frame_n, source=None, entry_id=None, ts=None):
    """Adapter.step 의 dict → nav/1 기록. 틀린 모양이면 ExtError"""
    if not isinstance(out, dict):
        raise ExtError("step 결과는 dict")
    wps = out.get("waypoints")
    if wps is not None:
        if not isinstance(wps, (list, tuple)):
            raise ExtError("waypoints 는 [[x_m, y_m], …] 이나 null")
        wps = [_pt(p, "waypoints[%d]" % i) for i, p in enumerate(list(wps)[:64])]
    ip = out.get("image_path") or []
    if not isinstance(ip, (list, tuple)):
        raise ExtError("image_path 는 [[u, v], …]")
    ip = [_pt(p, "image_path[%d]" % i) for i, p in enumerate(list(ip)[:256])]
    c = out.get("confidence", 0.0)
    if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c):
        raise ExtError("confidence 는 0~1 수")
    rec = {"schema": NAV_SCHEMA, "ts": round(ts if ts is not None else time.time(), 3), "frame_n": int(frame_n),
           "pack": pid, "capability": capability, "advisory": True, "waypoints": wps, "image_path": ip,
           "confidence": round(min(1.0, max(0.0, float(c))), 4)}
    mask = out.get("drivable_mask_png_b64")
    if mask:
        if not isinstance(mask, str) or len(mask) > 4 * 1024 * 1024:
            raise ExtError("drivable_mask_png_b64 는 4MB 이하의 base64 글")
        rec["drivable_mask_png_b64"] = mask
    if out.get("note"):
        rec["note"] = str(out["note"])[:300]
    if source is not None:
        rec["source"] = source                      # 칸 추가 — 어느 소스의 장인가
    if entry_id is not None:
        rec["stream_entry_id"] = entry_id           # 칸 추가 — 원본 camera_stream 항목 ID (오버레이가 그 장을 찾는다)
    return rec


# ---------------------------------------------------------------- 시험 · 등록
def test(pid, image=None, timeout=LOAD_TIMEOUT_S, python=None):
    """저장된 장 한 장(없으면 팩의 test_image, 그것도 없으면 회색 시험 장)으로 Adapter.step 한 번 → 결과"""
    m, _ = load_manifest(pid)
    data, used = b"", "synthetic"
    if image:
        data, used = Path(image).read_bytes(), str(image)
    elif m.get("test_image") and (pack_dir(pid) / str(m["test_image"])).is_file():
        data, used = (pack_dir(pid) / str(m["test_image"])).read_bytes(), str(m["test_image"])
    res = {"ok": False, "id": pid, "image": used, "load_ms": None, "at": _now()}
    msg = None
    try:
        h = HostProc(pid, python=python, stderr=subprocess.DEVNULL)
        t0 = time.perf_counter()
        try:
            h.start(timeout)
            res["load_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            msg = h.step(data, {"source": "test", "frame_n": 0}, synthetic=not data, timeout=timeout)
        finally:
            h.close()
    except ExtError as e:
        res["error"] = str(e)
    if msg is None:
        pass
    elif not msg.get("ok"):
        res["error"] = msg.get("error")
    else:
        try:
            rec = nav_record(msg.get("out"), pid, m.get("capability"), 0, source="test")
            res.update(ok=True, ms=msg.get("ms"), shape=msg.get("shape"), confidence=rec["confidence"],
                       n_waypoints=None if rec["waypoints"] is None else len(rec["waypoints"]),
                       n_image_path=len(rec["image_path"]), mask=bool(rec.get("drivable_mask_png_b64")),
                       note=rec.get("note"))
        except ExtError as e:
            res["error"] = "결과 모양이 계약과 다름: %s" % e
    write_state(pid, tested={k: v for k, v in res.items() if k != "id"})
    return res


def register(pid, force=False):
    st = read_state(pid)
    if not st.get("installed"):
        raise ExtError("설치하지 않은 팩: %s" % pid)
    if not force and not (st.get("tested") or {}).get("ok"):
        raise ExtError("시험을 통과하지 않은 팩: %s (--force 로 무시)" % pid)
    m, _ = load_manifest(pid)
    r = check(m)
    if not r["ok"]:
        raise ExtError("; ".join(r["errors"]))
    write_state(pid, registered=True, registered_at=_now())
    return {"ok": True, "id": pid, "capability": m.get("capability"), "tag": {"ko": TAG_KO, "en": TAG_EN}}


def unregister(pid):
    write_state(pid, registered=False)
    return {"ok": True, "id": pid}


# ---------------------------------------------------------------- 목록 · 레지스트리 연결
def pack_ids():
    d = ext_dir()
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_dir() and ID_RE.match(p.name) and (p / "manifest.yaml").is_file())


def info(pid, funcs=None):
    m, _ = load_manifest(pid)
    r = check(m, funcs)
    st = read_state(pid)
    name = m.get("name") if isinstance(m.get("name"), dict) else {}
    return {"id": pid, "version": m.get("version"), "name": name, "capability": m.get("capability"),
            "stage": m.get("stage"), "runs_on": m.get("runs_on"), "license": m.get("license"),
            "weights_license": m.get("weights_license"), "warranty": m.get("warranty"),
            "ok": r["ok"], "errors": r["errors"], "licenses": r["licenses"],
            "installed": bool(st.get("installed")), "tested": bool((st.get("tested") or {}).get("ok")),
            "registered": bool(st.get("registered")), "state": st, "tag": {"ko": TAG_KO, "en": TAG_EN}}


def list_packs(funcs=None):
    out = []
    for pid in pack_ids():
        try:
            out.append(info(pid, funcs))
        except Exception as e:  # noqa: BLE001 — 팩 하나가 깨져도 목록은 낸다
            out.append({"id": pid, "ok": False, "errors": [str(e)]})
    return out


def registered():
    """등록한 팩 → [(id, manifest)]. 읽지 못한 팩은 빠진다 (core 는 그대로)"""
    out = []
    for pid in pack_ids():
        try:
            st = read_state(pid)
            if st.get("registered") and st.get("installed"):
                m, _ = load_manifest(pid)
                out.append((pid, m))
        except Exception:  # noqa: BLE001
            continue
    return out


def providers(capability):
    """그 기능의 공급자 팩 id 들 (등록한 것만)"""
    return [pid for pid, m in registered() if m.get("capability") == capability]


def run_argv(pid, source, redis_url, fps=None):
    """실행기 명령 (core python) — 배치 · 실행 쪽이 extension 실행체로 띄울 때"""
    argv = [settings.python(), "-m", "ds_resources.extensions", "run", pid, "--source", source, "--redis", redis_url]
    if fps:
        argv += ["--fps", str(fps)]
    return argv


def overlay(reg):
    """레지스트리 사전 → 등록한 팩을 models.<id> 로 얹은 새 사전. 무엇이 틀려도 원래 사전을 돌려준다.

    얹은 항목: shown(「이름 — 외부 · 성능 보장 안 함」) · provides([capability] + manifest.provides) · runs_on ·
    runner("extension:<id>") · license · gpu_mb · mem_mb · cpu_m · note · extension{…}. 같은 키가 이미 있으면 얹지 않는다."""
    try:
        packs = registered()
    except Exception:  # noqa: BLE001
        return reg
    if not packs or not isinstance(reg, dict):
        return reg
    out = dict(reg)
    models = dict(reg.get("models") or {})
    taken = set(models) | set(reg.get("options") or {})
    for pid, m in packs:
        if pid in taken:
            continue
        name = m.get("name") if isinstance(m.get("name"), dict) else {}
        res = m.get("resources") or {}
        provides = [str(m.get("capability"))] + [str(x) for x in (m.get("provides") or []) if x]
        models[pid] = {"shown": "%s — %s" % (name.get("ko") or pid, TAG_KO), "shown_en": "%s — %s" % (name.get("en") or pid, TAG_EN),
                       "provides": list(dict.fromkeys(provides)), "runs_on": list(m.get("runs_on") or []),
                       "runner": "extension:%s" % pid, "license": "%s (가중치 %s)" % (m.get("license"), m.get("weights_license") or "없음"),
                       "gpu_mb": res.get("gpu_mb"), "mem_mb": res.get("mem_mb"), "cpu_m": res.get("cpu_m"),
                       "note": "%s — %s" % (TAG_KO, m.get("note") or name.get("ko") or pid),
                       "extension": {"id": pid, "version": str(m.get("version")), "capability": m.get("capability"),
                                     "stage": m.get("stage"), "warranty": "none", "tag": TAG_KO, "tag_en": TAG_EN,
                                     "outputs": m.get("outputs")}}
    out["models"] = models
    return out


# ---------------------------------------------------------------- 실행기 (계약 1)
class _Stop:
    flag = False


def _field(fields, name):
    v = fields.get(name.encode()) if isinstance(next(iter(fields), None), bytes) else fields.get(name)
    return v


def run(pid, source, redis_url=None, fps=2.0, r=None, frames=None, max_seconds=None, step_timeout=STEP_TIMEOUT_S,
        load_timeout=LOAD_TIMEOUT_S, max_restarts=MAX_RESTARTS, python=None, log=print, stop=None):
    """camera_stream:<src> → 팩 → nav_stream:<src>. 반환: 끝 코드 (0 정상 · 3 팩이 거듭 죽음)"""
    m, _ = load_manifest(pid)
    cap = m.get("capability")
    if r is None:
        import redis
        r = redis.Redis.from_url(redis_url)
    stop = stop or _Stop
    cam_key, out_key, tel_key = "camera_stream:" + source, "nav_stream:" + source, "ext_telemetry:%s:%s" % (pid, source)
    tel = {"schema": "ext_telemetry/1", "pack": pid, "source": source, "capability": cap, "status": "loading",
           "frames": 0, "errors": 0, "restarts": 0, "last_ms": None, "last_error": None, "pid": os.getpid()}

    def beat(**kw):
        tel.update(kw, ts=round(time.time(), 3))
        try:
            r.set(tel_key, json.dumps(tel, ensure_ascii=False), ex=TELEMETRY_TTL_S)
        except Exception as e:  # noqa: BLE001
            log("하트비트를 못 씀: %s" % e)

    period = 1.0 / fps if fps and fps > 0 else 0.0
    t_end = time.time() + max_seconds if max_seconds else None
    last_id, n_out, fails, host, last_beat = None, 0, 0, None, 0.0
    try:
        while not stop.flag and (t_end is None or time.time() < t_end) and (frames is None or n_out < frames):
            if host is None:
                try:
                    beat(status="loading" if not tel["restarts"] else "restarting")
                    host = HostProc(pid, python=python, stderr=None)
                    host.start(load_timeout)
                    beat(status="running")
                except ExtError as e:
                    host = None
                    fails += 1
                    tel["restarts"] += 1
                    beat(status="error", last_error=str(e))
                    log("팩 %s 시작 실패 (%d/%d): %s" % (pid, fails, max_restarts, e))
                    if fails >= max_restarts:
                        return 3
                    time.sleep(min(30.0, 0.5 * 2 ** fails))
                    continue
            t0 = time.time()
            got = r.xrevrange(cam_key, "+", "-", count=1)
            if not got or got[0][0] == last_id:
                if t0 - last_beat > 2.0:
                    beat()
                    last_beat = t0
                time.sleep(min(0.2, period) if period else 0.05)
                continue
            eid, fields = got[0]
            last_id = eid
            eid_s = eid.decode() if isinstance(eid, bytes) else str(eid)
            img = _field(fields, "image") or b""
            hdr_raw = _field(fields, "header")
            try:
                header = json.loads(hdr_raw) if hdr_raw else {}
            except ValueError:
                header = {}
            ctx = {"source": source, "frame_n": n_out, "stream_entry_id": eid_s, "header": header}
            try:
                msg = host.step(img, ctx, timeout=step_timeout)
            except ExtError as e:            # 자식이 죽거나 멈춤 — 그 팩만 다시
                host.kill()
                host = None
                fails += 1
                tel["restarts"] += 1
                beat(status="error", errors=tel["errors"] + 1, last_error=str(e))
                log("팩 %s 오류 (%d/%d): %s" % (pid, fails, max_restarts, e))
                if fails >= max_restarts:
                    return 3
                time.sleep(min(30.0, 0.5 * 2 ** fails))
                continue
            if not msg.get("ok"):
                beat(errors=tel["errors"] + 1, last_error=str(msg.get("error")))
            else:
                try:
                    rec = nav_record(msg.get("out"), pid, cap, n_out, source=source, entry_id=eid_s)
                    r.xadd(out_key, {"data": json.dumps(rec, ensure_ascii=False)}, maxlen=NAV_MAXLEN, approximate=True)
                    n_out += 1
                    fails = 0
                    beat(status="running", frames=n_out, last_ms=msg.get("ms"))
                    last_beat = time.time()
                except ExtError as e:
                    beat(errors=tel["errors"] + 1, last_error="결과 모양: %s" % e)
            rest = period - (time.time() - t0)
            if rest > 0:
                time.sleep(rest)
        return 0
    finally:
        if host is not None:
            host.close()
        beat(status="stopped")


# ---------------------------------------------------------------- 작업 센터 (tasks.py 는 고치지 않는다)
def _task_install(a):
    src = a.get("src") or a.get("id")
    if not src:
        raise ValueError("src(팩 id · 폴더 · URL)가 필요합니다")
    return [settings.python(), "-m", "ds_resources.extensions", "install", str(src), "--json"] + \
        (["--accept-license"] if a.get("accept_license") else [])


def _task_test(a):
    if not a.get("id"):
        raise ValueError("id 가 필요합니다")
    argv = [settings.python(), "-m", "ds_resources.extensions", "test", str(a["id"]), "--json"]
    if a.get("image"):
        argv += ["--image", str(a["image"])]
    return argv


def register_tasks():
    """작업 센터에 ext_install · ext_test 종류를 더한다 (tasks.register — 이 프로세스 안에서만 보인다)"""
    try:
        from ds_resources import tasks
    except Exception:  # noqa: BLE001
        return False
    tasks.register("ext_install", "외부 기능 설치", "Install extension", _task_install,
                   lambda a: str(a.get("id") or os.path.basename(str(a.get("src") or "")).replace("manifest.yaml", "")))
    tasks.register("ext_test", "외부 기능 시험", "Test extension", _task_test, lambda a: str(a.get("id") or ""))
    return True


register_tasks()


# ---------------------------------------------------------------- CLI
def _out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.extensions", description="외부 기능 팩 (ext/1)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list")
    s.add_argument("--json", action="store_true")
    for name in ("info", "check", "add", "install", "unregister"):
        s = sub.add_parser(name)
        s.add_argument("src")
        s.add_argument("--json", action="store_true")
        if name == "install":
            s.add_argument("--accept-license", action="store_true", help="허용형이 아닌 라이선스를 확인하고 동의함")
    s = sub.add_parser("register")
    s.add_argument("src")
    s.add_argument("--force", action="store_true")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("uninstall")
    s.add_argument("src")
    s.add_argument("--purge", action="store_true")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("test")
    s.add_argument("src")
    s.add_argument("--image")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("run")                       # 팩 id 로 직접, 또는 오케스트레이터 계약(functions.EXTENSION_COMMAND)으로
    s.add_argument("src", nargs="?")
    s.add_argument("--source")
    s.add_argument("--function", help="팩 id 대신: 이 기능의 등록된 공급자 팩을 쓴다")
    s.add_argument("--stage")
    s.add_argument("--unit-id")
    s.add_argument("--node")
    s.add_argument("--redis", default=os.environ.get("DS_REDIS_URL", "redis://127.0.0.1:6380/0"))
    s.add_argument("--fps", type=float, default=2.0)
    s.add_argument("--frames", type=int)
    s.add_argument("--max-seconds", type=float)
    s = sub.add_parser("task-start")
    s.add_argument("kind", choices=("ext_install", "ext_test"))
    s.add_argument("--args-b64", default="")
    s.add_argument("--args", default="{}")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            rows = list_packs()
            if a.json:
                _out(rows)
            else:
                for x in rows:
                    flags = "".join(c if x.get(k) else "-" for c, k in (("I", "installed"), ("T", "tested"), ("R", "registered")))
                    print("%-20s %s %-14s %-8s %s" % (x["id"], flags, x.get("capability") or "", x.get("license") or "",
                                                      "" if x.get("ok") else "✕ " + "; ".join(x.get("errors") or [])))
            return 0
        if a.cmd == "check":
            r = check_src(a.src)
            if a.json:
                _out(r)
            else:
                print(("✓ " if r["ok"] else "✕ ") + (r.get("id") or a.src))
                for k, v in (r.get("licenses") or {}).items():
                    print("  %s 라이선스 %s — %s" % ("코드" if k == "code" else "가중치", v.get("spdx"), v.get("why")))
                for e in r["errors"]:
                    print("  ✕ " + e)
                for w in r.get("warnings") or []:
                    print("  ! " + w)
            return 0 if r["ok"] else 1
        if a.cmd == "task-start":
            import binascii

            from ds_resources import tasks
            try:
                raw = base64.b64decode(a.args_b64).decode("utf-8") if a.args_b64 else a.args
                args = json.loads(raw or "{}")
            except (ValueError, binascii.Error) as e:
                raise ValueError("--args 가 JSON 이 아닙니다: %s" % e)
            rec = tasks.start(a.kind, args)
            _out({"ok": True, "id": rec["id"], "title": rec["title"]})
            return 0
        if a.cmd == "run":
            def _term(*_):
                _Stop.flag = True
            signal.signal(signal.SIGTERM, _term)
            signal.signal(signal.SIGINT, _term)
            pid = a.src
            if not pid:
                provs = providers(a.function) if a.function else []
                if not provs:
                    raise ExtError("팩 id 가 없고 %s 기능의 등록된 공급자 팩도 없습니다" % (a.function or "?"))
                pid = provs[0]
            if not a.source:                        # 소스 없는 단계(서버 단계) — 같은 소스는 기기 단계가 맡는다
                print("%s %s 단계: 소스가 없어 할 일 없음 (팩 %s)" % (a.function or "", a.stage or "", pid), flush=True)
                return 0
            return run(pid, a.source, a.redis, fps=a.fps, frames=a.frames, max_seconds=a.max_seconds)
        fn = {"info": lambda: info(a.src), "add": lambda: {"ok": True, "id": add(a.src, log=None)},
              "install": lambda: install(a.src, log=(lambda t: print(t, file=sys.stderr, flush=True)) if a.json else print,
                                        accept_license=a.accept_license),
              "test": lambda: test(a.src, a.image), "register": lambda: register(a.src, a.force),
              "unregister": lambda: unregister(a.src), "uninstall": lambda: uninstall(a.src, a.purge)}[a.cmd]
        r = fn()
        _out(r)
        return 0 if r.get("ok", True) else 1
    except (ExtError, ValueError, OSError, subprocess.SubprocessError) as e:
        _out({"ok": False, "error": str(e)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
