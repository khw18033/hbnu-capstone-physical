#!/usr/bin/env bash
# DS 기록 적재기 설치 (v1 · 261204) — WSL 안에서 root 로 돈다. 적용 스크립트(data_stream_fix\launcher\ds_link_apply_v1.ps1)가 부른다:
#   wsl -d Ubuntu-26.04 -u root -- bash /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_install_v1.sh <WSL 사용자> <데이터 스트림 저장소 자리>
#   예) ... ds_history_install_v1.sh khw67 /home/khw67/data_stream
# 하는 일
#   1 프로그램 자리 ~<사용자>/ds_history/{server, venv} — 가상환경에 psycopg · redis
#   2 표 — DB mk2 에 ds_history_schema_v1.sql (관리자 postgres, 다시 돌려도 된다)
#   3 환경 파일 ~<사용자>/ds_history/ds-history.env — DS 상태 폴더 · Redis 주소 (비밀번호 없음)
#   4 systemd 서비스 ds-history — 사용자 · 경로를 이 기기 값으로 바꿔 넣고 켠다(enable --now)
#   5 확인 — 서비스 상태와 로그 끝
# 다시 돌려도 된다(있는 것은 덮어쓴다). 되돌리기는 ds_history_uninstall_v1.sh.
set -euo pipefail

USER_NAME="${1:?WSL 사용자 이름을 준다 (예: khw67)}"
REPO_DIR="${2:?데이터 스트림 저장소 자리를 준다 (예: /home/khw67/data_stream)}"
SRC="$(cd "$(dirname "$0")" && pwd)"

[ "$(id -u)" = 0 ] || { echo "!! root 로 돌린다: wsl -d <배포판> -u root -- bash $0 ..."; exit 1; }
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
[ -n "$HOME_DIR" ] || { echo "!! WSL 사용자 $USER_NAME 이 없다"; exit 1; }
GROUP_NAME="$(id -gn "$USER_NAME")"
BASE="$HOME_DIR/ds_history"
MH_ENV="$HOME_DIR/mission_history/mission-history.env"

echo "# DS 기록 적재기 설치 — 사용자 $USER_NAME · 자리 $BASE · DS 상태 폴더 $REPO_DIR/state"
[ -f "$MH_ENV" ] || { echo "!! $MH_ENV 가 없다 — 임무 이력 서버가 먼저 깔려 있어야 한다(같은 DB 계정 mk2_app 의 비밀번호를 거기서 읽는다)"; exit 1; }
[ -d "$REPO_DIR" ] || { echo "!! 데이터 스트림 저장소 $REPO_DIR 이 없다"; exit 1; }
[ -d "$REPO_DIR/state" ] || echo "   알림: $REPO_DIR/state 가 아직 없다 — 데이터 스트림을 한 번 돌리면 생긴다(적재기는 그때부터 읽는다)"

echo "== 1 프로그램 자리 · 가상환경"
install -d -o "$USER_NAME" -g "$GROUP_NAME" -m 755 "$BASE" "$BASE/server"
install -o "$USER_NAME" -g "$GROUP_NAME" -m 644 "$SRC/ds_history_ingester.py" "$BASE/server/ds_history_ingester.py"
if [ ! -x "$BASE/venv/bin/python" ]; then
  runuser -u "$USER_NAME" -- python3 -m venv "$BASE/venv"
fi
runuser -u "$USER_NAME" -- "$BASE/venv/bin/pip" install -q --disable-pip-version-check "psycopg[binary]" redis
runuser -u "$USER_NAME" -- "$BASE/venv/bin/python" -c "import psycopg, redis; print('   psycopg', psycopg.__version__, '· redis', redis.__version__)"

echo "== 2 표 (DB mk2 · 관리자 postgres)"
runuser -u postgres -- psql -X -q -d mk2 -v ON_ERROR_STOP=1 < "$SRC/ds_history_schema_v1.sql"

echo "== 3 환경 파일 $BASE/ds-history.env"
cat > "$BASE/ds-history.env" <<ENVEOF
# DS 기록 적재기 — 이 기기 값 (ds_history_install_v1.sh 가 만듦 · 비밀번호 없음. DB 접속 값은 $MH_ENV 를 같이 읽는다)
DS_STATE_DIR=$REPO_DIR/state
DS_REDIS_URL=redis://127.0.0.1:6380/0
DSH_POLL_S=5
ENVEOF
chown "$USER_NAME:$GROUP_NAME" "$BASE/ds-history.env"
chmod 644 "$BASE/ds-history.env"
cat "$BASE/ds-history.env" | sed 's/^/   /'

echo "== 4 서비스 ds-history"
sed -e "s#/home/khw67#$HOME_DIR#g" -e "s#^User=khw67\$#User=$USER_NAME#" "$SRC/ds-history.service" > /etc/systemd/system/ds-history.service
chmod 644 /etc/systemd/system/ds-history.service
systemctl daemon-reload
systemctl enable ds-history >/dev/null 2>&1
systemctl restart ds-history

echo "== 5 확인 (5초 뒤)"
sleep 5
echo "   서비스: $(systemctl is-active ds-history)"
journalctl -u ds-history -n 8 --no-pager | sed 's/^/   /'
echo "# 끝 — 로그 따라 보기: journalctl -u ds-history -f"
