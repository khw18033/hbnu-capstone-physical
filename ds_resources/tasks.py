"""작업 센터 — 오래 걸리는 일을 따로 띄우고 상태를 파일로 남긴다 (2026-11-30, 표준 라이브러리만).

런처(또는 다른 무엇)가 「모델 받기 · 클러스터 붙이기 · 미리보기 · 소스 시험 · 도커 빌드」 처럼 몇 분 걸리는 일을
시작해 두고 창을 닫아도 일은 계속된다. 다시 열면 같은 파일을 읽어 이어서 보인다.

    python -m ds_resources.tasks start <kind> [--args JSON]      → {"id": ...}
    python -m ds_resources.tasks list [--json] [--tail N]         → [{id, kind, title, status, progress, started, ended, rc, log_tail}]
         [--log ID [--log-tail N]] [--out 파일]                    (런처: 고른 작업의 긴 꼬리를 log 칸에 · 파일로)
    (start 는 --args 대신 --args-b64 <UTF-8 JSON 의 base64> 도 받는다 — Windows 명령줄 따옴표를 피한다)
    python -m ds_resources.tasks log <id> [--tail N]              → 로그 꼬리 (글자 그대로)
    python -m ds_resources.tasks cancel <id>                      → 프로세스 묶음을 끈다 (TERM → 3초 → KILL)
    python -m ds_resources.tasks retry <id>                       → 같은 종류 · 인자로 새로 시작 → {"id": ...}
    python -m ds_resources.tasks clear                            → 끝난 것(done · failed · cancelled)의 폴더를 지운다
    python -m ds_resources.tasks wait <id> [--timeout S]          → 끝날 때까지 기다린다 (런처가 숨겨 띄워 WSL 을 깨워 둔다)
    python -m ds_resources.tasks kinds [--json]                   → 등록된 종류와 이름(한/영)

상태 자리: <state>/tasks/<id>/{task.json, log.txt}. <state> 는 DS_HOME/state (시험은 DS_TASKS_DIR 로 tasks 폴더를 바꾼다).

어떻게 도나
  start  — task.json 을 status=queued 로 쓰고, 「달리는 이」(python -m ds_resources.tasks _run <id>)를 새 세션으로 띄운다.
           부른 쪽(런처의 wsl.exe)이 끝나도 달리는 이는 남는다.
  _run   — 명령을 또 새 세션(=프로세스 묶음)으로 띄워 출력을 log.txt 에 붙이고, 끝나면 rc 와 status 를 적는다.
  cancel — 명령의 프로세스 묶음 전체에 TERM(안 끝나면 KILL)을 보낸다. 달리는 이가 그것을 보고 cancelled 로 적는다.
           달리는 이가 이미 없으면(기기를 껐다 켬) cancel 이 직접 cancelled 로 적는다.
  list   — running 인데 달리는 이가 사라졌으면 failed(lost) 로 보인다 (파일도 고친다).

진행률 — 명령이 로그에 「@@progress 0.42」 또는 「@@progress 3/10」 줄을 찍을 때만 0~1. 아니면 null (가짜 % 를 만들지 않는다).

종류 늘리기 — KINDS 표에 한 줄: kind → Kind(이름 ko, 이름 en, 명령 만드는 함수(args) → argv, 제목 꼬리 함수).
  명령은 저장소 루트에서 돈다. 밖에서 받은 문자열을 셸로 돌리지 않는다 — 인자 목록(argv)으로만 띄운다.
"""
import argparse
import base64
import binascii
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ds_resources import settings  # noqa: E402

STATUSES = ("queued", "running", "done", "failed", "cancelled")
FINISHED = ("done", "failed", "cancelled")
TAIL_LIST = 3            # list 의 log_tail 줄 수
TAIL_LOG = 40            # log 의 기본 줄 수
KILL_WAIT_S = 3.0        # TERM 뒤 KILL 까지
PROGRESS_RE = re.compile(r"^@@progress\s+(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?\s*$")


# ---------------------------------------------------------------- 종류 표
class Kind:
    def __init__(self, ko, en, build, tail=None):
        self.ko = ko          # 화면 이름 (한국어)
        self.en = en          # 화면 이름 (영어)
        self.build = build    # args(dict) → argv(list[str]). 틀린 인자면 ValueError
        self.tail = tail      # args → 제목 꼬리 (「yoloe river」). 없으면 비운다


def _py():
    return settings.python()


def _safe(v, key="값"):
    """사람이 준 값 하나 → 문자열. '-' 로 시작하면 거절한다 — 받는 쪽 명령이 그것을 옵션으로 읽는다(옵션 주입).
    예: host="--help" · models="yoloe --all" · files=["--force"]. 셸은 쓰지 않지만 argv 안에서도 옵션은 옵션이다."""
    s = str(v)
    if s.lstrip().startswith("-"):
        raise ValueError("%s 는 '-' 로 시작할 수 없습니다 (옵션으로 읽힘): %r" % (key, s[:60]))
    return s


def _words(v, key="값"):
    """"a b" · "a,b" · ["a","b"] → ["a","b"]. 낱말마다 _safe"""
    if v is None:
        return []
    if isinstance(v, str):
        return [_safe(x, key) for x in re.split(r"[\s,]+", v) if x]
    return [_safe(x, key) for x in v if str(x).strip()]


def _need(args, key):
    v = args.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise ValueError("%s 가 필요합니다" % key)
    return _safe(v, key) if isinstance(v, str) else v


def _check_args(args):
    """start 가 부르는 공통 거름 — 인자의 문자열 값(목록 안 포함)이 '-' 로 시작하면 거절.
    종류마다 만든 명령(KINDS · register 로 더한 것)이 따로 거르지 않아도 막힌다."""
    for k, v in args.items():
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            if isinstance(x, str):
                _safe(x, k)


def _fetch_models(a):
    models = _words(a.get("models"), "models")
    argv = [_py(), "tools/fetch_models.py"]
    argv += (["--models"] + models) if models and models != ["all"] else ["--all"]
    if a.get("check"):
        argv.append("--check")
    return argv


def _cluster_join(a):
    step = str(a.get("step") or "all")
    if step not in ("prep", "join", "registry", "caps", "all"):
        raise ValueError("step 은 prep · join · registry · caps · all 중 하나")
    return ["bash", "orchestrator/cluster/cluster_up.sh", step] + _words(a.get("nodes"), "nodes")


def _preview_test(a):
    argv = [_py(), "tools/preview_apply.py", "--image", str(_need(a, "image"))]
    models = _words(a.get("models"), "models")
    if models:
        argv += ["--models"] + models
    argv += ["--out", _safe(a.get("out") or "state/preview", "out")]
    if a.get("profile"):
        argv += ["--profile", _safe(a["profile"], "profile")]
    if a.get("frames"):
        argv += ["--frames", str(int(a["frames"]))]
    return argv


def _source_test(a):
    argv = [_py(), "tools/source_add.py", "--test", "--host", str(_need(a, "host"))]
    for key, flag in (("name", "--name"), ("port", "--port"), ("cam_port", "--cam-port"), ("path", "--path"),
                      ("timeout", "--timeout")):
        if a.get(key) not in (None, ""):
            argv += [flag, _safe(a[key], key)]
    return argv


#: 도커 빌드 프로필 → 명령 (docker/README.md 의 이미지 표와 같다)
DOCKER_PROFILES = {
    "core":            ["docker", "build", "-t", "ds-core:dev", "--target", "ds-core", "-f", "docker/core/Dockerfile", "."],
    "vision-cpu":      ["docker", "build", "-t", "ds-vision-cpu:dev", "--target", "ds-vision-cpu", "-f", "docker/core/Dockerfile", "."],
    "core-k3s":        ["docker", "build", "-t", "ds-core:dev-k3s", "--target", "ds-core-k3s", "-f", "docker/core/Dockerfile", "."],
    "vision-gpu-base": ["docker", "build", "-t", "ds-vision-gpu-base:dev", "--target", "ds-vision-gpu-base", "docker/vision-gpu"],
    "vision-gpu":      ["docker", "build", "-t", "ds-vision-gpu:dev", "--target", "ds-vision-gpu", "-f", "docker/vision-gpu/Dockerfile.app", "."],
    "device-runner":   ["bash", "docker/device-runner/build.sh"],
}


def _docker_build(a):
    p = str(a.get("profile") or "core")
    if p not in DOCKER_PROFILES:
        raise ValueError("profile 은 %s 중 하나" % " · ".join(DOCKER_PROFILES))
    argv = list(DOCKER_PROFILES[p])
    if p == "device-runner" and a.get("push"):
        argv.append("--push")
    return argv


def _place_model(a):
    """런처 확장 탭: 받은 가중치 파일을 제자리에 넣는다 (fetch_models.py --place)."""
    files = _words(a.get("files"), "files") if isinstance(a.get("files"), str) else \
        [_safe(x, "files") for x in (a.get("files") or []) if str(x).strip()]
    if not files:
        raise ValueError("files 가 필요합니다")
    return [_py(), "tools/fetch_models.py", "--place"] + files + ["--json"]


def _model_check(a):
    """런처 확장 탭: 넣은 모델이 실제로 열리는지 (model_check.py)."""
    models = _words(a.get("models"), "models")
    if not models:
        raise ValueError("models 가 필요합니다")
    return [_py(), "tools/model_check.py", "--json", "--models"] + models


KINDS = {
    "fetch_models": Kind("모델 받기", "Fetch models", _fetch_models,
                         lambda a: " ".join(_words(a.get("models"))) or "all"),
    "cluster_join": Kind("클러스터 붙이기", "Join cluster", _cluster_join,
                         lambda a: " ".join(_words(a.get("nodes"))) or "all"),
    "preview_test": Kind("미리보기", "Preview", _preview_test,
                         lambda a: " ".join(_words(a.get("models"))) or os.path.basename(str(a.get("image") or ""))),
    "source_test":  Kind("소스 시험", "Source test", _source_test, lambda a: str(a.get("host") or "")),
    "docker_build": Kind("도커 빌드", "Docker build", _docker_build, lambda a: str(a.get("profile") or "core")),
    "place_model":  Kind("모델 넣기", "Place model", _place_model,
                         lambda a: " ".join(os.path.basename(str(x)) for x in (a.get("files") or []))),
    "model_check":  Kind("모델 열기 시험", "Model open test", _model_check,
                         lambda a: " ".join(_words(a.get("models")))),
}


def register(kind, ko, en, build, tail=None):
    """종류를 더한다 (확장 · 시험). 같은 이름이면 바꾼다."""
    KINDS[kind] = Kind(ko, en, build, tail)


# ---------------------------------------------------------------- 파일
def tasks_dir():
    v = os.environ.get("DS_TASKS_DIR")
    return Path(v).expanduser().resolve() if v else settings.ds_home() / "state" / "tasks"


def _dir(tid):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(tid or "")):
        raise ValueError("틀린 작업 id: %r" % tid)
    return tasks_dir() / tid


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read(tid):
    try:
        return json.loads((_dir(tid) / "task.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(rec):
    d = _dir(rec["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / ("task.json.%d.tmp" % os.getpid())
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, d / "task.json")


def _update(tid, **kw):
    rec = _read(tid)
    if rec is None:
        return None
    rec.update(kw)
    _write(rec)
    return rec


def _alive(pid, tid=None):
    """pid 가 살아 있나. tid 를 주면 그 프로세스의 명령줄에 tid 가 있어야 한다 (pid 재사용을 거른다)."""
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except (OSError, ValueError):
        return False
    try:
        st = Path("/proc/%d/stat" % int(pid)).read_text()
        if st.rsplit(")", 1)[-1].split()[0] == "Z":       # 좀비 — 끝났는데 아직 거둬 가지 않았다
            return False
    except OSError:
        pass
    if tid:
        try:
            cmd = Path("/proc/%d/cmdline" % int(pid)).read_bytes()
            return tid.encode() in cmd
        except OSError:
            return True
    return True


def _group_alive(pgid):
    if not pgid:
        return False
    try:
        os.killpg(int(pgid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


#: 런처 실행 창(tools/ds_run.sh 이름표) — 작업 탭에 「실행 창」 줄로 함께 보인다 (2026-12-02).
#: 이름표 /tmp/ds_launcher/<이름>.pid, 로그 /tmp/ds_launcher/<이름>.log (ds_run.sh 가 창 출력을 같이 적는다)
RUN_DIR = Path("/tmp/ds_launcher")
RUN_TITLES = {"ds_server": ("데이터 서버", "Data server"), "ds_vision_orch": ("인지 오케스트레이터", "Perception orchestrator"),
              "ds_twin": ("디지털 트윈 지도", "Digital twin map"), "ds_vlm": ("상황 분석(VLM)", "Scene analysis (VLM)"),
              "ds_vlm_prompt": ("VLM 질문 입력", "VLM prompt"), "ds_slice": ("360 슬라이스", "360 slice"),
              "ds_guard": ("자원 지킴이", "Resource guard"), "ds_cam360": ("360 카메라", "360 camera")}


def _run_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


ERR_RE = re.compile(r"(Traceback \(most recent|^\S*(Error|Exception)\b.*:|\bERROR\b|오류|실패|끝남 \(코드 [1-9]"
                    r"|영상 안 됨|상태 .* 끊김|입력 끊김|노드 \S+ 빠짐|\bfailed\b|timed out|Stream timeout|하트비트 없음)")
ERR_SKIP_RE = re.compile(r"(오류 없음|실패 0|해결됨|^WARN\b|자원 기억:)")
RESOLVE_LINES = 15       # 소스를 모르는 오류는 그 뒤에 정상 줄이 이만큼 이어지면 「해결」로 본다
ENDED_KEEP_S = 12 * 3600  # 끝난 실행 창은 이만큼 목록에 남긴다
#: 소스 · 노드 이름 — 오류가 어느 기기 것인지 (그 기기가 다시 살아난 줄이 나와야 「해결」)
SRC_TOKEN_RE = re.compile(r"\b(cam360(?:_slice)?|robot\d+|ep-\d+|realsense|drone\d*|a2|pi\d+|ds\d+)\b")
RATE_RE = re.compile(r"\b([\w\-]+) 영상\s+([0-9.]+)장/초")      # 데이터 서버의 몇 초마다 줄
UP_RE = re.compile(r"(입력 들어옴|다시 붙음|받는 중|처리 시작|복구)")


def _recovered(line):
    """이 줄로 다시 살아난 소스들 (집합)"""
    up = set()
    for name, rate in RATE_RE.findall(line):
        try:
            if float(rate) > 0:
                up.add(name)
        except ValueError:
            pass
    if UP_RE.search(line) and not ERR_RE.search(line):
        up |= set(SRC_TOKEN_RE.findall(line))
    return up


def scan_errors(lines, ended_rc=None):
    """로그 줄들 → [{line, text, state: current|resolved, sources}]. Traceback 묶음은 마지막 예외 줄 하나로.
    기기(소스 · 노드) 오류는 그 기기가 다시 살아난 줄(영상 장/초 > 0, 입력 들어옴 …)이 뒤에 있어야 resolved.
    기기를 모르는 오류는 뒤에 다른 오류가 오거나 정상 줄이 RESOLVE_LINES 넘게 이어지면 resolved.
    같은 오류가 되풀이되면 앞의 것은 resolved(지금 것은 마지막 하나). 0 이 아닌 코드로 끝났으면 마지막 오류는 current"""
    errs = []
    in_tb = False
    for i, ln in enumerate(lines):
        t = ln.strip()
        if not t:
            continue
        if t.startswith("Traceback (most recent"):
            in_tb = True
            continue
        if in_tb:
            if ln[:1] in (" ", "\t") or t.startswith(("File ", "^", "~", "...")):
                continue
            in_tb = False
            errs.append({"line": i, "text": t[:200], "sources": sorted(set(SRC_TOKEN_RE.findall(t)))})
            continue
        if ERR_RE.search(t) and not ERR_SKIP_RE.search(t):
            errs.append({"line": i, "text": t[:200], "sources": sorted(set(SRC_TOKEN_RE.findall(t)))})
    n = len(lines)
    ups = {}                                          # 줄 번호 → 다시 살아난 소스
    for i, ln in enumerate(lines):
        u = _recovered(ln)
        if u:
            ups[i] = u
    def key(e):
        return re.sub(r"[\d.:]+", "#", e["text"])[:80]
    last_of = {}
    for k, e in enumerate(errs):
        last_of[key(e)] = k
    for k, e in enumerate(errs):
        if e["sources"]:
            back = any(i > e["line"] and (u & set(e["sources"])) for i, u in ups.items())
            e["state"] = "resolved" if (back or last_of[key(e)] != k) else "current"
        else:                                          # 기기를 모름 — 같은 오류가 다시 나왔거나 뒤에 정상 줄이 충분하면 해결
            normal = sum(1 for ln in lines[e["line"] + 1:] if ln.strip() and not ERR_RE.search(ln))
            e["state"] = "resolved" if (last_of[key(e)] != k or normal > RESOLVE_LINES) else "current"
    if ended_rc not in (None, 0) and errs:
        errs[-1]["state"] = "current"
    return errs


def _read_log(p, max_bytes=2_000_000):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    data = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", data)
    return [ln.split("\r")[-1] for ln in data.replace("\r\n", "\n").split("\n")]


def _log_view(p, tail_n, ended_rc=None):
    """→ (꼬리 글, 꼬리 안의 오류 표시 [{line, state}], 전체 오류 요약 [{text, state}], 오류 상태)"""
    lines = _read_log(p)
    while lines and not lines[-1].strip():
        lines.pop()
    errs = scan_errors(lines, ended_rc)
    start = max(0, len(lines) - tail_n) if tail_n > 0 else len(lines)
    marks = [{"line": e["line"] - start, "state": e["state"]} for e in errs if e["line"] >= start]
    state = "current" if any(e["state"] == "current" for e in errs) else ("resolved" if errs else None)
    seen, summ = set(), []
    for e in reversed(errs):                          # 최근 것부터, 같은 글은 가장 최근 것 하나로
        k = re.sub(r"[\d.:]+", "#", e["text"])[:80]
        if k in seen:
            continue
        seen.add(k)
        summ.append({"text": e["text"], "state": e["state"]})
    summ.sort(key=lambda e: e["state"] != "current")
    return "\n".join(lines[start:]), marks, summ[:8], state


def run_windows(tail_n=TAIL_LIST, now=None):
    """런처 실행 창 → 작업 목록 꼴 [{id: run:<이름>, kind: run, status, log_tail, errors, error_state, log_marks …}].
    도는 창은 running, 끝난 창(로그만 남음, ENDED_KEEP_S 안)은 done 또는 failed"""
    out = []
    if not RUN_DIR.is_dir():
        return out
    now = time.time() if now is None else now
    alive = set()
    for f in sorted(RUN_DIR.glob("*.pid")):
        name = f.stem
        try:
            pid = int(f.read_text(encoding="utf-8").split("\t", 1)[0])
        except (OSError, ValueError):
            continue
        if not _run_alive(pid):
            continue
        alive.add(name)
        ko, en = RUN_TITLES.get(name, RUN_TITLES.get(name.rsplit("_", 1)[0], (name, name)))
        if name.startswith("ds_vision_") and name != "ds_vision_orch":
            ko, en = "인지 추론 (%s)" % name, "Perception (%s)" % name
        started = None
        try:
            started = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime))
        except OSError:
            pass
        text, marks, errs, est = _log_view(RUN_DIR / ("%s.log" % name), tail_n)
        out.append({"id": "run:" + name, "kind": "run", "title": "실행 창 · " + ko, "title_en": "Run · " + en,
                    "status": "running", "progress": None, "created": started, "started": started, "ended": None,
                    "rc": None, "note": "런처 실행과 함께 뜬 창 — 끄기는 「취소」 또는 런처 정지", "args": {"pid": pid},
                    "log_tail": text, "log_marks": marks, "errors": errs, "error_state": est})
    for lg in sorted(RUN_DIR.glob("*.log")):                 # 끝난 창 — 로그 마지막 「끝남 (코드 N)」 · 「런처가 끔」
        name = lg.stem
        if name in alive:
            continue
        try:
            mt = lg.stat().st_mtime
        except OSError:
            continue
        if now - mt > ENDED_KEEP_S:
            continue
        lines = [ln for ln in _read_log(lg, 4096) if ln.strip()]
        rc = None
        for ln in reversed(lines[-5:]):
            m = re.search(r"끝남 \(코드 (\d+)\)", ln)
            if m:
                rc = int(m.group(1))
                break
            if "런처가 끔" in ln:
                rc = 0
                break
        if rc is None:
            continue                                         # 끝맺음 줄이 없다 — 예전 창이거나 아직 쓰는 중
        ko, en = RUN_TITLES.get(name, RUN_TITLES.get(name.rsplit("_", 1)[0], (name, name)))
        text, marks, errs, est = _log_view(lg, tail_n, ended_rc=rc)
        ended = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mt))
        out.append({"id": "run:" + name, "kind": "run", "title": "실행 창 · " + ko, "title_en": "Run · " + en,
                    "status": "failed" if rc else "done", "progress": None, "created": ended, "started": ended,
                    "ended": ended, "rc": rc, "note": "끝난 실행 창", "args": {}, "log_tail": text, "log_marks": marks,
                    "errors": errs, "error_state": est})
    return out


def _tail_file(p, n):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    data = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", data)       # 색 코드
    lines = [ln.split("\r")[-1] for ln in data.replace("\r\n", "\n").split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines[-n:]) if n > 0 else ""


def tail(tid, n=TAIL_LOG):
    """log.txt 의 마지막 n 줄 (진행률 줄은 뺀다)."""
    if str(tid).startswith("run:"):
        return _log_view(RUN_DIR / ("%s.log" % str(tid)[4:]), n)[0]
    p = _dir(tid) / "log.txt"
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [ln.rstrip("\r") for ln in data.replace("\r\n", "\n").split("\n")]
    # \r 로 덮어 그리는 진행 막대는 마지막 조각만
    lines = [ln.split("\r")[-1] for ln in lines]
    lines = [ln for ln in lines if not PROGRESS_RE.match(ln.strip())]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines[-n:]) if n > 0 else ""


def progress(tid):
    """로그의 마지막 「@@progress」 줄 → 0~1. 없으면 None."""
    p = _dir(tid) / "log.txt"
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 64 * 1024))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for ln in reversed(data.replace("\r", "\n").split("\n")):
        m = PROGRESS_RE.match(ln.strip())
        if m:
            a = float(m.group(1))
            v = a / float(m.group(2)) if m.group(2) and float(m.group(2)) > 0 else a
            return max(0.0, min(1.0, v))
    return None


# ---------------------------------------------------------------- 시작 · 달리기
def _new_id():
    return datetime.now().strftime("t%y%m%d-%H%M%S-") + secrets.token_hex(2)


def start(kind, args=None):
    """작업을 시작한다 → 기록. 틀린 종류 · 인자면 ValueError (아무것도 남기지 않는다)."""
    k = KINDS.get(kind)
    if k is None:
        raise ValueError("모르는 종류: %s (있는 것: %s)" % (kind, " · ".join(sorted(KINDS))))
    args = dict(args or {})
    _check_args(args)
    argv = [str(x) for x in k.build(args)]
    t = (k.tail(args) if k.tail else "") or ""
    tid = _new_id()
    while _dir(tid).exists():
        tid = _new_id()
    rec = {"id": tid, "kind": kind, "args": args, "argv": argv, "cwd": str(REPO),
           "title": ("%s · %s" % (k.ko, t)) if t else k.ko, "title_en": ("%s · %s" % (k.en, t)) if t else k.en,
           "status": "queued", "created": _now(), "created_ts": time.time(), "started": None, "ended": None, "rc": None,
           "runner_pid": None, "pgid": None, "cancel": False, "note": ""}
    _write(rec)
    (_dir(tid) / "log.txt").write_bytes(b"")
    env = dict(os.environ)
    env["DS_TASKS_DIR"] = str(tasks_dir())
    env["PYTHONPATH"] = str(REPO) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    # 달리는 이가 쓰러지면(가져오기 실패 등) 그 까닭이 로그에 남게 — 표준 오류를 로그에 붙인다
    with open(_dir(tid) / "log.txt", "ab") as err:
        p = subprocess.Popen([sys.executable, "-m", "ds_resources.tasks", "_run", tid], cwd=str(REPO), env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                             start_new_session=True, close_fds=True)
    # task.json 은 달리는 이가 고쳐 쓴다 — 여기서 다시 쓰면(읽고-고치고-쓰기) 그 사이 달리는 이가 적은 것을 덮는다.
    # 달리는 이의 pid 는 옆 파일에 따로 둔다
    (_dir(tid) / "runner.pid").write_text(str(p.pid), encoding="ascii")
    rec["runner_pid"] = p.pid
    return rec


def _run(tid):
    """달리는 이 — 명령을 띄워 로그를 붙이고 끝을 적는다. start 가 새 세션으로 띄운다."""
    rec = _read(tid)
    if rec is None or rec.get("status") != "queued":
        return 2
    if rec.get("cancel"):
        _update(tid, status="cancelled", ended=_now(), note="cancelled before start")
        return 0
    logp = _dir(tid) / "log.txt"
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    with open(logp, "ab", buffering=0) as log:
        head = " ".join(shlex.quote(x) for x in rec["argv"]).replace("\n", " ⏎ ")
        log.write(("$ %s\n" % head).encode("utf-8"))
        try:
            p = subprocess.Popen(rec["argv"], cwd=rec.get("cwd") or str(REPO), env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        except OSError as e:
            log.write(("시작 못 함: %s\n" % e).encode("utf-8"))
            _update(tid, status="failed", started=_now(), ended=_now(), rc=127, runner_pid=os.getpid(),
                    note="spawn: %s" % e)
            return 1
        _update(tid, status="running", started=_now(), runner_pid=os.getpid(), pgid=p.pid, child_pid=p.pid)
        # 시작 사이에 cancel 이 왔으면(pgid 를 아직 몰랐다) 여기서 끈다
        if (_read(tid) or {}).get("cancel"):
            _kill_group(p.pid)
        rc = p.wait()
    rec = _read(tid) or rec
    if rec.get("cancel"):
        _kill_group(rec.get("pgid"), wait=0.5)        # 남은 손주까지
        st = "cancelled"
    else:
        st = "done" if rc == 0 else "failed"
    _update(tid, status=st, ended=_now(), rc=rc)
    return 0


def _kill_group(pgid, wait=KILL_WAIT_S):
    if not pgid:
        return
    try:
        os.killpg(int(pgid), signal.SIGTERM)
    except (OSError, ValueError):
        return
    end = time.time() + wait
    while time.time() < end and _group_alive(pgid):
        time.sleep(0.1)
    if _group_alive(pgid):
        try:
            os.killpg(int(pgid), signal.SIGKILL)
        except OSError:
            pass


# ---------------------------------------------------------------- 읽기 · 손대기
def _runner(rec):
    """달리는 이의 pid — task.json(달리는 이가 적음) 또는 runner.pid(start 가 적음)."""
    if rec.get("runner_pid"):
        return rec["runner_pid"]
    try:
        return int((_dir(rec["id"]) / "runner.pid").read_text(encoding="ascii").strip() or 0) or None
    except (OSError, ValueError):
        return None


def _settle(rec):
    """running · queued 인데 달리는 이가 사라졌으면 failed(lost) 로 고쳐 적는다."""
    if rec.get("status") not in ("queued", "running"):
        return rec
    tid = rec["id"]
    if _alive(_runner(rec), tid):
        return rec
    if rec.get("status") == "queued" and not _runner(rec):
        return rec                                   # start 가 아직 달리는 이의 pid 를 적기 전
    time.sleep(0.05)                                 # 달리는 이가 막 끝을 적는 중일 수 있다
    rec = _read(tid) or rec
    if rec.get("status") not in ("queued", "running"):
        return rec
    if _group_alive(rec.get("pgid")):
        return rec                                   # 명령은 아직 돈다 (달리는 이만 죽었다) — 그대로 둔다
    st = "cancelled" if rec.get("cancel") else "failed"
    return _update(tid, status=st, ended=rec.get("ended") or _now(), note=rec.get("note") or "lost") or rec


def get(tid, tail_n=TAIL_LIST):
    _dir(tid)                                        # 틀린 id 면 ValueError
    rec = _read(tid)
    if rec is None:
        return None
    rec = _settle(rec)
    return _view(rec, tail_n)


def _view(rec, tail_n):
    return {"id": rec["id"], "kind": rec.get("kind"), "title": rec.get("title"), "title_en": rec.get("title_en"),
            "status": rec.get("status"), "progress": progress(rec["id"]),
            "created": rec.get("created"), "started": rec.get("started"), "ended": rec.get("ended"),
            "rc": rec.get("rc"), "note": rec.get("note") or "", "args": rec.get("args") or {},
            "log_tail": tail(rec["id"], tail_n)}


def list_tasks(tail_n=TAIL_LIST):
    """새 것부터."""
    d = tasks_dir()
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        if not (p / "task.json").is_file():
            continue
        rec = _read(p.name)
        if rec is None or rec.get("id") != p.name:
            continue
        v = _view(_settle(rec), tail_n)
        v["_ts"] = float(rec.get("created_ts") or 0.0)
        out.append(v)
    out.sort(key=lambda r: (r.pop("_ts", 0.0), r["id"]), reverse=True)
    return out


def cancel(tid):
    """끄기 → 기록. 이미 끝났으면 그대로. run:<이름> 은 런처 실행 창 — tools/ds_stop.sh 로 끈다"""
    if str(tid).startswith("run:"):
        name = str(tid)[4:]
        if not re.match(r"^[A-Za-z0-9_\-]+$", name):
            raise KeyError(tid)
        subprocess.run([str(Path(__file__).resolve().parents[1] / "tools" / "ds_stop.sh"), name],
                       capture_output=True, timeout=60)
        return {"id": tid, "kind": "run", "status": "cancelled", "title": name, "log_tail": ""}
    rec = _read(tid)
    if rec is None:
        raise KeyError(tid)
    if rec.get("status") in FINISHED:
        return _view(rec, TAIL_LIST)
    rec = _update(tid, cancel=True) or rec
    killed = None
    if rec.get("pgid"):
        _kill_group(rec["pgid"])
        killed = rec["pgid"]
    # 달리는 이가 적기를 잠깐 기다린다. 달리는 이가 없으면 직접 적는다
    end = time.time() + 2.0 + KILL_WAIT_S
    while time.time() < end:
        rec = _read(tid) or rec
        if rec.get("status") in FINISHED:
            break
        if rec.get("pgid") and rec["pgid"] != killed:      # 기다리는 사이 명령이 막 떴다
            if not rec.get("cancel"):
                rec = _update(tid, cancel=True) or rec
            _kill_group(rec["pgid"])
            killed = rec["pgid"]
        if not _alive(_runner(rec), tid):
            if rec.get("status") == "queued" and not _runner(rec):
                time.sleep(0.05)
                continue
            rec = _update(tid, status="cancelled", ended=_now()) or rec
            break
        time.sleep(0.05)
    return _view(_read(tid) or rec, TAIL_LIST)


def retry(tid):
    rec = _read(tid)
    if rec is None:
        raise KeyError(tid)
    return start(rec["kind"], rec.get("args") or {})


def clear():
    """끝난 것의 폴더를 지운다 → 지운 id 목록."""
    gone = []
    for r in list_tasks(0):
        if r["status"] in FINISHED:
            shutil.rmtree(_dir(r["id"]), ignore_errors=True)
            gone.append(r["id"])
    return gone


def wait(tid, timeout=None, every=1.0):
    end = None if timeout is None else time.time() + timeout
    while True:
        r = get(tid, 0)
        if r is None or r["status"] in FINISHED:
            return r
        if end is not None and time.time() >= end:
            return r
        time.sleep(every)


# ---------------------------------------------------------------- 명령줄
def _out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ds_resources.tasks", description="작업 센터 — 오래 걸리는 일을 따로 돌린다")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="작업 시작 → {id}")
    s.add_argument("kind")
    s.add_argument("--args", default="{}", metavar="JSON")
    s.add_argument("--args-b64", metavar="BASE64", help="--args 를 UTF-8 base64 로 (Windows 명령줄의 따옴표를 피한다)")
    s = sub.add_parser("list", help="작업 목록")
    s.add_argument("--json", action="store_true")
    s.add_argument("--tail", type=int, default=TAIL_LIST)
    s.add_argument("--log", metavar="ID", help="이 작업 줄에만 긴 로그 꼬리(log 칸)를 더 싣는다 (런처의 아래 칸)")
    s.add_argument("--log-tail", type=int, default=TAIL_LOG)
    s.add_argument("--out", metavar="파일", help="화면 대신 이 파일에 쓴다 (다 쓴 뒤 바꿔 넣는다 — 읽는 쪽이 반쪽을 보지 않게)")
    s = sub.add_parser("log", help="로그 꼬리")
    s.add_argument("id")
    s.add_argument("--tail", type=int, default=TAIL_LOG)
    s = sub.add_parser("cancel", help="끄기")
    s.add_argument("id")
    s = sub.add_parser("retry", help="같은 것으로 다시")
    s.add_argument("id")
    sub.add_parser("clear", help="끝난 것 지우기")
    s = sub.add_parser("wait", help="끝날 때까지 기다리기")
    s.add_argument("id")
    s.add_argument("--timeout", type=float)
    s = sub.add_parser("kinds", help="등록된 종류")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("_run")
    s.add_argument("id")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "_run":
            return _run(a.id)
        if a.cmd == "start":
            try:
                raw = base64.b64decode(a.args_b64).decode("utf-8") if a.args_b64 else (a.args or "{}")
                args = json.loads(raw or "{}")
            except (ValueError, binascii.Error) as e:
                raise ValueError("--args 가 JSON 이 아닙니다: %s" % e)
            if not isinstance(args, dict):
                raise ValueError("--args 는 JSON 객체여야 합니다")
            rec = start(a.kind, args)
            _out({"ok": True, "id": rec["id"], "title": rec["title"]})
            return 0
        if a.cmd == "list":
            rows = run_windows(a.tail) + list_tasks(a.tail)
            if a.log:
                for r in rows:
                    if r["id"] == a.log:
                        if str(r["id"]).startswith("run:"):     # 실행 창 — 긴 꼬리에 맞춘 오류 줄 표시도 함께
                            rc = r.get("rc")
                            r["log"], r["log_marks"], _e, _s = _log_view(RUN_DIR / ("%s.log" % r["id"][4:]), a.log_tail,
                                                                       ended_rc=rc)
                        else:
                            r["log"] = tail(r["id"], a.log_tail)
            if a.out:
                out = Path(a.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_name(out.name + ".%d.tmp" % os.getpid())
                tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, out)
            elif a.json:
                _out(rows)
            else:
                for r in rows:
                    pr = "" if r["progress"] is None else " %3d%%" % round(r["progress"] * 100)
                    print("%-24s %-10s%s  %s" % (r["id"], r["status"], pr, r["title"]))
            return 0
        if a.cmd == "log":
            if _read(a.id) is None and not str(a.id).startswith("run:"):
                raise KeyError(a.id)
            sys.stdout.write(tail(a.id, a.tail) + "\n")
            return 0
        if a.cmd == "cancel":
            _out(dict(cancel(a.id), ok=True))
            return 0
        if a.cmd == "retry":
            rec = retry(a.id)
            _out({"ok": True, "id": rec["id"], "title": rec["title"]})
            return 0
        if a.cmd == "clear":
            _out({"ok": True, "cleared": clear()})
            return 0
        if a.cmd == "wait":
            r = wait(a.id, a.timeout)
            _out(r if r is not None else {"ok": False, "error": "없는 작업"})
            return 0
        if a.cmd == "kinds":
            rows = [{"kind": k, "ko": v.ko, "en": v.en} for k, v in KINDS.items()]
            if a.json:
                _out(rows)
            else:
                for r in rows:
                    print("%-14s %s / %s" % (r["kind"], r["ko"], r["en"]))
            return 0
    except KeyError as e:
        _out({"ok": False, "error": "없는 작업: %s" % e.args[0]})
        return 1
    except ValueError as e:
        _out({"ok": False, "error": str(e)})
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
