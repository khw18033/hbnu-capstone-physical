#!/usr/bin/env bash
# fix_docker_mtu.sh <mtu> — /etc/docker/daemon.json 의 mtu 만 바꾸고(다른 설정은 그대로) 도커를 다시 시작한다. root 로.
# 런처 시작 점검 「도커 MTU 가 VPN MTU 보다 큼」의 고치기 (ds_resources/preflight.py). 바꾸기 전 파일은 .bak 으로 남긴다.
set -eu
mtu="${1:-1230}"
f=/etc/docker/daemon.json
[ "$(id -u)" = 0 ] || { echo "root 로 실행하세요 (sudo)"; exit 1; }
mkdir -p /etc/docker
[ -f "$f" ] && cp "$f" "$f.bak"
python3 - "$f" "$mtu" <<'PY'
import json, sys
f, mtu = sys.argv[1], int(sys.argv[2])
try:
    d = json.load(open(f))
except (OSError, ValueError):
    d = {}
d["mtu"] = mtu
json.dump(d, open(f, "w"), indent=2)
print("daemon.json:", json.dumps(d))
PY
systemctl restart docker
ip link show docker0 2>/dev/null | head -1
echo "도커 MTU $mtu 로 바꿈 — 이미 돌던 컨테이너는 다시 만들어야 새 MTU 를 씁니다"
