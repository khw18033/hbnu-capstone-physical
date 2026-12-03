#!/usr/bin/env bash
# DS 기록 적재기 되돌리기 (v1 · 261204) — WSL 안에서 root 로 돈다. 롤백 스크립트(data_stream_fix\launcher\ds_link_rollback_v1.ps1)가 부른다:
#   wsl -d Ubuntu-26.04 -u root -- bash /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_uninstall_v1.sh               (서비스만 끔 · 표와 기록은 남김)
#   wsl -d Ubuntu-26.04 -u root -- bash /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_uninstall_v1.sh --drop-tables (표까지 지움)
# 하는 일: 서비스 ds-history 끄기 · 자동 시작 빼기 · 유닛 파일 지우기 · (고르면) 표 아홉 개 지우기.
# 임무 이력 서버 · PostgreSQL · 임무 이력 표는 건드리지 않는다. ~/ds_history(프로그램 · 가상환경)는 남긴다 — 다시 깔 때 쓴다.
set -uo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
[ "$(id -u)" = 0 ] || { echo "!! root 로 돌린다: wsl -d <배포판> -u root -- bash $0"; exit 1; }

echo "# DS 기록 적재기 되돌리기"
echo "== 1 서비스 ds-history 끄기 · 자동 시작 빼기"
systemctl disable --now ds-history >/dev/null 2>&1 || true
rm -f /etc/systemd/system/ds-history.service
systemctl daemon-reload
echo "   서비스: $(systemctl is-active ds-history 2>/dev/null || true) (inactive 면 꺼진 것)"

if [ "${1:-}" = "--drop-tables" ]; then
  echo "== 2 표 지우기 (DB mk2 · 관리자 postgres)"
  runuser -u postgres -- psql -X -q -d mk2 -v ON_ERROR_STOP=1 < "$SRC/ds_history_drop_v1.sql"
else
  echo "== 2 표는 남겨 둔다 (쌓인 기록 보존). 지우려면 --drop-tables 를 붙여 다시 돌린다"
fi
echo "# 끝 — 남겨 둔 것: ~/ds_history (프로그램 · 가상환경 · 환경 파일). 필요 없으면 지워도 된다"
