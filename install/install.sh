#!/usr/bin/env bash
# install.sh — data_stream 을 이 리눅스(WSL 포함) 기기에 설치한다 (2026-11-30).
#
#   bash install/install.sh --check                 무엇을 할지만 본다 (아무것도 바꾸지 않는다)
#   bash install/install.sh                         자동: docker 가 되면 Docker, 아니면 venv · GPU 가 있으면 gpu
#   bash install/install.sh --mode venv --profile core
#   bash install/install.sh --mode docker --profile gpu --models yoloe targeted
#
# 고르는 것
#   --mode     auto | docker | venv       docker = compose.yaml 로 컨테이너, venv = 이 저장소 venv/ 에 직접
#   --profile  auto | core | cpu | gpu    core = 데이터 서버 · 웹 런처만 (GPU 불필요), cpu = + ONNX 비전 조각, gpu = + GPU 비전
#   (기본) 기능 · 모델 고르기              --profile · --models 를 주지 않으면 기본(core)만 깐 뒤 tools/setup_select.py 로
#                                         원하는 기능과 그 기능에 쓸 모델을 **사용자가** 고른다(추천하지 않는다 — 라이선스 · 원래
#                                         배포처를 보여 주고 동의를 받는다). 고른 것에 필요한 패키지 묶음 · 모델만 더 깐다.
#   --features 키,키 / --pick 기능.단계.역할=모델 / --tested / --accept-licenses   고르기를 묻지 않고 (setup_select.py 와 같은 뜻)
#   --models   이름...                    (예전 방식) 받을 가중치를 바로 준다 — 고르기를 건너뛴다
#   --no-models                           가중치를 받지 않는다
#   --service                             [venv] 웹 런처 · 감독자를 사용자 systemd 서비스로 (WSL 을 켜면 저절로 뜬다)
#   --k3s                                 [docker] compose.k3s.yaml 을 얹는다 (config/kubeconfig · DS_REDIS_PUBLIC 필요)
#
# 하는 일 (다시 돌려도 된다 — 이미 된 단계는 건너뛴다)
#   1. 이 기기 읽기 — OS · arch · WSL · GPU · docker · NVIDIA 툴킷 · Python · Redis · systemd
#   2. 모자란 시스템 패키지가 있으면 **sudo 명령 한 줄을 보여 주고 멈춘다** (이 스크립트는 sudo 를 쓰지 않는다)
#   3. config/hosts.json 이 없으면 예시에서 만든다 (옛 hosts.local.json 이 있으면 그대로 둔다)
#   4. docker: 이미지 빌드 → 프로필 up   /   venv: venv · 패키지 → Redis(:6380) 사용자 서비스
#   5. 가중치 받기 → preflight (무엇이 되는지 한 장) → 접속 주소
#
# 바꾸지 않는 것: 가시화(별도 저장소)가 읽는 포트 · 스트림 · 형식. 저장소의 추적 파일. 이미 떠 있는 Redis.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE=auto PROFILE=auto CHECK=0 SERVICE=0 K3S=0 NO_MODELS=0
MODELS=()
SEL_ARGS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --mode) MODE="$2"; shift 2 ;;
        --profile) PROFILE="$2"; shift 2 ;;
        --models) shift; while [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; do MODELS+=("$1"); shift; done ;;
        --no-models) NO_MODELS=1; shift ;;
        --features) SEL_ARGS+=(--features "$2"); shift 2 ;;
        --pick) SEL_ARGS+=(--pick "$2"); shift 2 ;;
        --tested) SEL_ARGS+=(--tested); shift ;;
        --accept-licenses) SEL_ARGS+=(--accept-licenses); shift ;;
        --service) SERVICE=1; shift ;;
        --k3s) K3S=1; shift ;;
        --check) CHECK=1; shift ;;
        -h|--help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "모르는 인자: $1 (--help)"; exit 64 ;;
    esac
done
case "$MODE" in auto|docker|venv) ;; *) echo "--mode 는 auto · docker · venv"; exit 64 ;; esac
case "$PROFILE" in auto|core|cpu|gpu) ;; *) echo "--profile 은 auto · core · cpu · gpu"; exit 64 ;; esac

ok()   { printf '  [ok]   %s\n' "$*"; }
todo() { printf '  [할 일] %s\n' "$*"; }
skip() { printf '  [건너뜀] %s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
run()  { if [ "$CHECK" = 1 ]; then printf '  (할 것) %s\n' "$*"; else "$@"; fi; }
have() { command -v "$1" >/dev/null 2>&1; }

# ------------------------------------------------------------------ 1. 이 기기 읽기
step "1. 이 기기"
. /etc/os-release 2>/dev/null || true
ARCH="$(uname -m)"
WSL=0; grep -qi microsoft /proc/version 2>/dev/null && WSL=1
GPU=""; have nvidia-smi && GPU="$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -1 || true)"
DOCKER=0; have docker && docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1 && DOCKER=1
DOCKER_NOPERM=0; [ "$DOCKER" = 0 ] && have docker && docker compose version >/dev/null 2>&1 && DOCKER_NOPERM=1
TOOLKIT=0; [ "$DOCKER" = 1 ] && docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia && TOOLKIT=1
PY=""; have python3 && PY="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
REDIS=0; (exec 3<>/dev/tcp/127.0.0.1/6380) 2>/dev/null && REDIS=1
SYSD_USER=0; systemctl --user show-environment >/dev/null 2>&1 && SYSD_USER=1

printf '  OS %s · %s%s\n' "${PRETTY_NAME:-알 수 없음}" "$ARCH" "$([ "$WSL" = 1 ] && echo ' · WSL')"
printf '  GPU %s\n' "${GPU:-없음}"
printf '  docker %s · NVIDIA 툴킷 %s\n' "$([ "$DOCKER" = 1 ] && echo 됨 || { [ "$DOCKER_NOPERM" = 1 ] && echo '있음(권한 없음)' || echo 없음; })" \
    "$([ "$TOOLKIT" = 1 ] && echo 있음 || echo 없음)"
printf '  Python %s · Redis(:6380) %s · systemd 사용자 서비스 %s\n' "${PY:-없음}" \
    "$([ "$REDIS" = 1 ] && echo 떠 있음 || echo 없음)" "$([ "$SYSD_USER" = 1 ] && echo 됨 || echo 안 됨)"

# 고르기
# 고르기 모드: --profile · --models · --no-models 를 주지 않았으면 기본(core)만 먼저 깔고, 기능 · 모델은 사용자가 고른다
SELECT=0
if [ "$PROFILE" = auto ] && [ ${#MODELS[@]} = 0 ] && [ "$NO_MODELS" = 0 ]; then SELECT=1; PROFILE=core; fi
if [ "$PROFILE" = auto ]; then PROFILE=core; [ -n "$GPU" ] && PROFILE=gpu; fi
if [ "$MODE" = auto ]; then MODE=venv; [ "$DOCKER" = 1 ] && MODE=docker; fi
if [ "$PROFILE" = gpu ] && [ -z "$GPU" ]; then
    echo "  GPU 가 보이지 않는다 — --profile core 또는 cpu 로 하세요 (WSL 은 Windows 쪽 NVIDIA 드라이버가 GPU 를 넘겨 준다)"; exit 3
fi
[ "$NO_MODELS" = 1 ] && MODELS=()
if [ "$SELECT" = 1 ]; then printf '  → 방식 %s · 기본(core) 설치 뒤 기능 · 모델을 고른다\n' "$MODE"
else printf '  → 방식 %s · 프로필 %s · 가중치 %s\n' "$MODE" "$PROFILE" "${MODELS[*]:-없음}"; fi

# ------------------------------------------------------------------ 2. 시스템 패키지 (sudo 는 사람이)
step "2. 시스템 패키지"
NEED=()
have git || NEED+=(git)
have curl || NEED+=(curl)
if [ "$MODE" = venv ]; then
    if [ -z "$PY" ]; then NEED+=(python3)
    else
        python3 -c 'import ensurepip, venv' 2>/dev/null || NEED+=("python3-venv" "python${PY}-venv")
        python3 -c 'import sysconfig, os, sys; sys.exit(0 if os.path.exists(os.path.join(sysconfig.get_paths()["include"], "Python.h")) else 1)' \
            2>/dev/null || NEED+=(python3-dev)
        have gcc || NEED+=(build-essential)
    fi
    [ "$REDIS" = 1 ] || have redis-server || NEED+=(redis-server)
fi
SUDO_CMDS=()
[ ${#NEED[@]} -gt 0 ] && SUDO_CMDS+=("sudo apt-get install -y ${NEED[*]}")
if [ "$MODE" = docker ] && [ "$DOCKER" = 0 ]; then
    if [ "$DOCKER_NOPERM" = 1 ]; then SUDO_CMDS+=("sudo usermod -aG docker $USER   # 그 뒤 창을 다시 연다")
    else SUDO_CMDS+=("sudo bash tools/docker/install_docker_wsl.sh $USER   # docker-ce · compose · NVIDIA 툴킷"); fi
fi
if [ "$MODE" = docker ] && [ "$PROFILE" = gpu ] && [ "$DOCKER" = 1 ] && [ "$TOOLKIT" = 0 ]; then
    SUDO_CMDS+=("sudo bash tools/docker/install_docker_wsl.sh $USER   # NVIDIA 컨테이너 툴킷")
fi
if [ ${#SUDO_CMDS[@]} -gt 0 ]; then
    for c in "${SUDO_CMDS[@]}"; do todo "$c"; done
    if [ "$CHECK" = 0 ]; then echo "  위 명령을 돌린 뒤 이 스크립트를 다시 실행하세요."; exit 2; fi
else
    ok "필요한 시스템 패키지가 다 있다"
fi
[ "$MODE" = venv ] && [ -n "$PY" ] && [ "$PY" != 3.14 ] && echo "  주의: requirements/ 는 Python 3.14 에서 고정했다 — $PY 에서는 일부 패키지가 안 맞을 수 있다"

# ------------------------------------------------------------------ 3. 설정
step "3. 설정 (config/)"
if [ -f config/hosts.json ]; then ok "config/hosts.json 있음"
elif [ -f hosts.local.json ]; then ok "옛 hosts.local.json 을 그대로 읽는다 (옮기려면 config/hosts.json 으로 복사)"
else
    run cp config/hosts.example.json config/hosts.json
    todo "config/hosts.json 에 기기(파이) 테일넷 주소를 채운다 — 비워 두면 그 소스만 안 닿는다"
fi

# ------------------------------------------------------------------ 4. 설치
COMPOSE=(docker compose)
[ "$K3S" = 1 ] && COMPOSE=(docker compose -f compose.yaml -f compose.k3s.yaml)
PROFILES=(--profile core)
[ "$PROFILE" = cpu ] && PROFILES+=(--profile vision-cpu)
[ "$PROFILE" = gpu ] && PROFILES+=(--profile vision-gpu)
[ "$MODE" = docker ] && [ "$REDIS" = 0 ] && PROFILES+=(--profile redis)

if [ "$MODE" = docker ]; then
    step "4. Docker"
    # compose 가 바인드로 쓰는 폴더를 먼저 내 것으로 만든다 — 없으면 Docker 가 root 소유로 만들어 컨테이너(uid 1000)가 못 쓴다
    run mkdir -p state stream_data models external hf_cache
    if [ "$K3S" = 1 ]; then
        [ -f config/kubeconfig ] || { todo "config/kubeconfig 가 없다 — k3s 서버의 k3s.yaml 을 복사한다 (compose.k3s.yaml 머리 참고)"; [ "$CHECK" = 1 ] || exit 4; }
        [ -n "${DS_REDIS_PUBLIC:-}" ] || grep -qs '^DS_REDIS_PUBLIC=' .env || {
            todo "DS_REDIS_PUBLIC=redis://<이 기기 테일넷 주소>:6380/0 를 .env 에 적는다"; [ "$CHECK" = 1 ] || exit 4; }
    fi
    if [ "$PROFILE" = gpu ]; then
        if docker image inspect ds-vision-gpu-base:dev >/dev/null 2>&1; then ok "GPU 베이스 이미지 있음"
        else
            echo "  GPU 베이스 이미지를 만든다 — torch 를 받아 10~30분 걸린다 (한 번만)"
            run docker build -t ds-vision-gpu-base:dev --target ds-vision-gpu-base docker/vision-gpu
        fi
    fi
    run "${COMPOSE[@]}" "${PROFILES[@]}" build
    [ "$REDIS" = 1 ] && ok "Redis 는 이미 떠 있는 :6380 을 쓴다 (redis 프로필은 띄우지 않는다)"
else
    step "4. venv"
    if [ -x venv/bin/python ]; then ok "venv/ 있음"; else run python3 -m venv venv; fi
    REQ=requirements/core.txt
    [ "$PROFILE" = cpu ] && REQ=requirements/vision-cpu.txt
    [ "$PROFILE" = gpu ] && REQ=requirements/vision-gpu.txt
    echo "  패키지: $REQ$([ "$PROFILE" = gpu ] && echo ' (torch 포함, 10분 이상)')"
    run venv/bin/pip install -q --upgrade pip
    run venv/bin/pip install -q -r "$REQ"

    step "4-1. Redis (:6380)"
    if [ "$REDIS" = 1 ]; then ok "이미 떠 있다 — 그대로 쓴다"
    elif [ "$SYSD_USER" = 1 ] && have redis-server; then
        UNIT="$HOME/.config/systemd/user/redis-datastream.service"
        if [ "$CHECK" = 1 ]; then printf '  (할 것) %s 를 만들고 켠다\n' "$UNIT"
        else
            mkdir -p "$(dirname "$UNIT")"
            cat > "$UNIT" <<EOF
[Unit]
Description=data_stream Redis (port 6380, localhost + tailscale IP)

[Service]
Type=simple
ExecStart=/bin/bash -c 'for i in \$\$(seq 60); do ip=\$\$(tailscale ip -4 2>/dev/null | head -1); [ -n "\$\$ip" ] && break; sleep 1; done; exec $(command -v redis-server) --port 6380 --bind "127.0.0.1 \$\${ip}" --protected-mode no --save "" --appendonly no --daemonize no'
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
            systemctl --user daemon-reload
            systemctl --user enable --now redis-datastream
            ok "redis-datastream 사용자 서비스를 켰다"
        fi
        todo "로그인 없이도 켜지게: sudo loginctl enable-linger $USER"
    else
        todo "Redis 를 :6380 에 띄운다: redis-server --port 6380 --save \"\" --daemonize yes"
    fi
fi

# ------------------------------------------------------------------ 4-2. 기능 · 모델 고르기
if [ "$SELECT" = 1 ]; then
    step "4-2. 기능 · 모델 고르기 (모델은 추천하지 않는다 — 사용자가 고르고 라이선스에 동의)"
    if [ "$MODE" = venv ]; then SEL=(venv/bin/python tools/setup_select.py)
    else
        TTY=(); [ -t 0 ] && TTY=(-it)
        SEL=(docker run --rm "${TTY[@]}" --user "$(id -u):$(id -g)" -e HOME=/tmp -e DS_HOME=/ds -e DS_PREFLIGHT=0 \
             -v "$ROOT:/ds" -w /ds --network host ds-core:dev python tools/setup_select.py)
    fi
    if [ ! -t 0 ] && [ ${#SEL_ARGS[@]} = 0 ]; then
        todo "터미널이 아니라 기능을 물을 수 없다 — 비전 기능 없이(데이터 수집 · 런처만) 간다. 고르려면 --features 키,키 --accept-licenses 를 준다 (목록: python3 tools/setup_select.py --list)"
    fi
    run "${SEL[@]}" "${SEL_ARGS[@]}"
    if [ "$CHECK" = 0 ] && [ -f config/features.json ]; then
        PROFILE="$(python3 -c 'import json;print(json.load(open("config/features.json"))["profile"])')"
        mapfile -t MODELS < <(python3 -c 'import json;[print(m) for m in json.load(open("config/features.json"))["models"]]')
        while IFS= read -r e; do [ -n "$e" ] && todo "$e"; done < <(python3 -c 'import json;[print(e) for e in json.load(open("config/features.json"))["extra_env"]]')
        echo "  → 설치 묶음 $PROFILE · 받을 모델 ${MODELS[*]:-없음}"
        if [ "$PROFILE" != core ]; then
            if [ "$MODE" = venv ]; then
                REQ=requirements/vision-$PROFILE.txt
                echo "  패키지 더 깔기: $REQ$([ "$PROFILE" = gpu ] && echo ' (torch 포함, 10분 이상)')"
                run venv/bin/pip install -q -r "$REQ"
            else
                [ "$PROFILE" = cpu ] && PROFILES+=(--profile vision-cpu)
                if [ "$PROFILE" = gpu ]; then
                    if [ "$TOOLKIT" = 0 ]; then todo "GPU 컨테이너에는 NVIDIA 컨테이너 툴킷이 필요하다: sudo bash tools/docker/install_docker_wsl.sh $USER — 그 뒤 다시 실행"; VISION_OFF=1
                    else
                        PROFILES+=(--profile vision-gpu)
                        docker image inspect ds-vision-gpu-base:dev >/dev/null 2>&1 || \
                            run docker build -t ds-vision-gpu-base:dev --target ds-vision-gpu-base docker/vision-gpu
                    fi
                fi
                run "${COMPOSE[@]}" "${PROFILES[@]}" build
            fi
        fi
    fi
fi

# ------------------------------------------------------------------ 5. 가중치
step "5. 가중치"
if [ ${#MODELS[@]} = 0 ]; then skip "받을 가중치 없음 (기능 · 모델을 고르지 않았거나 라이선스에 동의하지 않음)"
elif [ "$MODE" = venv ]; then
    run venv/bin/python tools/fetch_models.py --models "${MODELS[@]}"
else
    # 컨테이너에는 models/ 가 읽기 전용이다 → 받는 일만 같은 이미지로 저장소를 쓰기로 붙여 돌린다
    run docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e DS_HOME=/ds -e DS_PREFLIGHT=0 -v "$ROOT:/ds" -w /ds \
        --network host ds-core:dev python tools/fetch_models.py --models "${MODELS[@]}"
fi

# ------------------------------------------------------------------ 6. 띄우기 · 점검
step "6. 띄우기 · 점검"
if [ "$MODE" = docker ]; then
    echo "  (아래 점검은 컨테이너 안에서 본 값이다 — GPU · docker · k3s 는 위 1단계(이 기기)를 본다)"
    run "${COMPOSE[@]}" run --rm preflight
    run "${COMPOSE[@]}" "${PROFILES[@]}" up -d
    echo "  끄기: ${COMPOSE[*]} ${PROFILES[*]} down"
else
    run venv/bin/python -m ds_resources.cli preflight
    if [ "$SERVICE" = 1 ]; then
        if [ "$SYSD_USER" = 0 ]; then todo "systemd 사용자 서비스를 쓸 수 없다 — 손으로 띄운다 (아래)"
        elif [ "$CHECK" = 1 ]; then echo "  (할 것) ds-weblauncher · ds-supervisor 사용자 서비스를 만들고 켠다"
        else
            D="$HOME/.config/systemd/user"; mkdir -p "$D"
            for svc in "weblauncher:-m ds_resources.weblauncher" "supervisor:-m ds_resources.supervisor --role all"; do
                n="${svc%%:*}" a="${svc#*:}"
                cat > "$D/ds-$n.service" <<EOF
[Unit]
Description=data_stream $n
After=redis-datastream.service

[Service]
WorkingDirectory=$ROOT
ExecStart=$ROOT/venv/bin/python $a
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
            done
            systemctl --user daemon-reload
            systemctl --user enable --now ds-weblauncher ds-supervisor
            ok "ds-weblauncher · ds-supervisor 사용자 서비스를 켰다"
        fi
    else
        echo "  웹 런처:  venv/bin/python -m ds_resources.weblauncher"
        echo "  감독자:   venv/bin/python -m ds_resources.supervisor --role all"
        echo "  (늘 띄워 두려면 --service 를 붙여 다시 실행)"
    fi
fi

step "끝"
if [ "$CHECK" = 0 ]; then
    NFEAT="$(python3 -c 'import json;print(len(json.load(open("config/features.json")).get("features") or []))' 2>/dev/null || echo 0)"
    [ "$NFEAT" = 0 ] && todo "비전 기능을 고르지 않았다 — 데이터 수집 · 런처만 깔렸다. 고르려면 설치를 다시 실행한다"
    [ "${VISION_OFF:-0}" = 1 ] && todo "GPU 비전 컨테이너는 띄우지 않았다 (NVIDIA 컨테이너 툴킷 없음) — 가중치는 받았지만 비전 기능은 아직 돌지 않는다"
fi
WEB_PORT="${DS_WEB_PORT:-$( { sed -n 's/^DS_WEB_PORT=//p' .env 2>/dev/null || true; } | tail -1)}"
echo "  웹 런처: http://127.0.0.1:${WEB_PORT:-10080}/"
[ "$WSL" = 1 ] && echo "  Windows 바탕화면 런처: PowerShell 에서 install\\install.ps1 (또는 tools\\launcher\\install_desktop.ps1)"
echo "  사용법: README.ko.md"
[ "$CHECK" = 1 ] && echo "  (--check: 아무것도 바꾸지 않았다)"
exit 0
