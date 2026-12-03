# data_stream_fix — 데이터 스트림 · MK2 연동과 DS 기록 DB 저장 (2026-12-04)

이 폴더 하나만 Backend 브랜치에 더한다. **Backend 의 기존 폴더 · 파일은 하나도 고치지 않는다.** 데이터 스트림(DS) 저장소 · Data_stream 브랜치도 고치지 않는다.

하는 일:

1. **같이 켜고 끄기** — DS 런처에서 「실행」을 누르면 MK2 엣지 스택 넷이 같이 켜지고, 「정지」 · 창 닫기를 하면 같이 꺼진다.
   - 엣지 스택 넷: 브로커 Mosquitto 1883 · OpenTelemetry Collector 4317 · Prometheus · 가용성 판정기 9105
   - 임무 이력 서버 · PostgreSQL · 「WSL 을 켜 두는 창」은 늘 켜 둔다.
2. **Prometheus 9091** — 이 폴더의 런처 판은 Prometheus 를 9091 로 띄운다. 9090 은 DS 디지털 트윈 3D 창(웹)이 쓴다.
3. **DS 기록을 DB 에** — DS 가 파일 · Redis 에만 남기던 기록 3 실행 이력 · 4 자원 기억 · 5 이동 감사 · 6 작업 센터를 PostgreSQL(`mk2`)에 쌓는다.
   - 적재기는 WSL 서비스 `ds-history` 로 늘 돌고, DS 가 켜져 있을 때만 새 기록이 생긴다.

## 구성

```
data_stream_fix/
├─ README.md                     이 파일
├─ launcher/                     Windows 쪽 (노트북 C:\mk2_edge\data_stream_fix\launcher\)
│   ├─ mk2_link_v1.ps1           새로 — DS 를 따라 엣지 스택 켜기 · 끄기 · 상태 (-Action Start | Stop | Status)
│   ├─ ds_link_apply_v1.ps1      새로 — 노트북에 적용
│   ├─ ds_link_rollback_v1.ps1   새로 — 적용 전으로 되돌리기
│   ├─ edge_common.ps1           원본 복사 + Prometheus 9091
│   ├─ run_component.ps1         원본 복사 + Prometheus 를 9091 로 띄움
│   ├─ edge_status.ps1           원본 복사 + 9091 에 물음
│   ├─ edge_launcher.ps1         원본 복사 + 「Prometheus 화면」 단추 9091
│   ├─ edge_probe_test.ps1       원본 그대로 복사 (같은 폴더의 edge_status 를 부르려고)
│   ├─ mk2_all_start_v6.ps1      원본 mk2_all_start_v5.ps1 바탕
│   └─ mk2_board_v2.ps1          원본 mk2_board_v1.ps1 바탕
├─ ds_history_laptop/            새로 — DS 기록 적재기 (WSL)
│   ├─ ds_history_ingester.py    적재기
│   ├─ ds_history_schema_v1.sql  표 아홉 개 + mk2_app 권한
│   ├─ ds-history.service        systemd 유닛 (설치 스크립트가 사용자 · 경로를 그 기기 값으로 바꿔 넣는다)
│   ├─ ds-history.env.example    환경 값 견본 (비밀번호 없음 — DB 접속 값은 임무 이력 서버의 환경 파일을 같이 읽는다)
│   ├─ ds_history_install_v1.sh  WSL 설치 (root)
│   ├─ ds_history_uninstall_v1.sh  WSL 되돌리기 (root)
│   ├─ ds_history_check_v1.sql   확인 (읽기만)
│   └─ ds_history_drop_v1.sql    표 지우기 (되돌리기에서 고를 때만)
└─ ds_launcher/                  DS 런처에 넣는 조각
    ├─ parts/15_mk2.ps1          새 부품 — 노트북에 깔린 DS 런처의 parts\ 로 복사된다
    └─ launcher.ps1              참고용 — DS 런처(Data_stream 5b57600)에 두 줄을 넣은 모습. 노트북에 통째로 덮어쓰지 않는다
```

## 원본과 다른 점 (launcher/ 의 복사본)

원본은 Backend 의 `launcher/`(노트북 `C:\mk2_edge\launcher\`)에 그대로 있다. 복사본마다 머리에 「data_stream_fix 판」 주석을 한두 줄 더했고, 그 밖에 바뀐 곳은 아래뿐이다.

| 이 폴더의 파일 | 원본 | 바뀐 곳 |
|---|---|---|
| `edge_common.ps1` | `launcher/edge_common.ps1` | `$PROM_PORT = 9091` · `$PROM_URL = "http://127.0.0.1:$PROM_PORT"` 두 줄 추가, `prometheus` 의 `Port = 9090` → `Port = $PROM_PORT` |
| `run_component.ps1` | `launcher/run_component.ps1` | Prometheus 실행 줄에 `--web.listen-address=:$PROM_PORT` 추가, 안내 글에 포트. 듣는 주소(전부) · 저장 폴더(`obs\prom_data`)는 원본과 같다 |
| `edge_status.ps1` | `launcher/edge_status.ps1` | Prometheus 주소 세 곳 `http://127.0.0.1:9090` → `$PROM_URL`, 꺼짐 글의 9090 → `$PROM_PORT` |
| `edge_launcher.ps1` | `launcher/edge_launcher.ps1` | 「Prometheus 화면」 단추 `http://127.0.0.1:9090` → `$PROM_URL` |
| `edge_probe_test.ps1` | `launcher/edge_probe_test.ps1` | 없음 (주석만) |
| `mk2_all_start_v6.ps1` | `launcher/mk2_all_start_v5.ps1` | Prometheus 주소 다섯 곳 → `$PROM_URL` · `$PROM_PORT`, 상태판을 `mk2_board_v2.ps1` 로, Q → Y 로 끌 때 「WSL 을 켜 두는 창」은 끄지 않음, 화면 글 v5 → v6 |
| `mk2_board_v2.ps1` | `launcher/mk2_board_v1.ps1` | 글 `Prometheus (9090)` → 포트 변수, 제목 v1 → v2 |

복사본들은 같은 폴더의 파일끼리 부른다(`$PSScriptRoot`). 실행 파일 · 설정 · 로그 자리는 원본과 같다(`C:\mk2_edge\obs\…`, `C:\mk2_edge\logs\…`).

## 노트북에서 어떻게 도나

- **DS 「실행」:** DS 런처 부품 `15_mk2.ps1` → `launcher.local.json` 의 `"mk2Ctl"`(= `C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1`) → `-Action Start`
  - WSL 을 켜 두는 창이 없으면 띄운다.
  - 엣지 넷을 이 폴더의 `run_component.ps1` 창으로 켠다(작게). Prometheus 는 9091 에 뜬다.
- **DS 「정지」 · 창 닫기:** `-Action Stop` — 엣지 넷만 끈다. WSL 창 · 임무 이력 서버 · PostgreSQL · 적재기는 그대로 둔다.
- **DS 쪽에 넣는 것:** 노트북에 깔린 런처(`%USERPROFILE%\DataStreamLauncher\`)에만 적용 스크립트가 넣는다.
  - 부품 `parts\15_mk2.ps1`
  - `launcher.ps1` 의 Start-All · Stop-All 에 두 줄 — 줄 내용으로 자리를 찾아 끼우고, 파일을 통째로 바꾸지 않는다.
    ```powershell
        Part-Hook "Mk2Start"     # Start-All 의 Set-Status (L "s_starting") $true 바로 뒤
        Part-Hook "Mk2Stop"      # Stop-All 의 Stop-Windows (@(Vision-Names) + @("ds_slice", "ds_server", "ds_guard")) 바로 뒤
    ```
  - DS 런처를 다시 깔면(`install_desktop.ps1`) 빠지므로 적용 스크립트를 다시 돌린다.
  - `"mk2Ctl"` 이 없는 기기에서는 부품이 아무 일도 하지 않는다.
- **바탕화면 바로가기:** 적용 스크립트가 「MK2 전체 켜기」 · 「MK2 엣지」 · 「MK2 엣지 상태 확인」을 이 폴더의 판으로 돌려 놓는다. 되돌리기는 원본으로 돌려 놓는다.

## DS 기록 표 (DB `mk2`, 계정 `mk2_app` — 읽기 · 넣기 · 덮어쓰기, 지우기 없음)

| DS 기록 | 읽는 곳 | 표 | 한 줄 = |
|---|---|---|---|
| 3 실행 이력 · 사건 | Redis `orchestration_stream` | `ds_orch_events` | 사건 하나 (event_id 로 겹침 거름) |
| 3 실행 이력 · 요청 · 실행 단위 | `state/orchestrator_state.json` | `ds_orch_requests` · `ds_orch_units` | 요청 하나 · 단위 하나 (바뀌면 덮어씀) |
| 4 자원 기억 · 변화 | Redis `node_resource_stream` | `ds_node_events` | 노드 변화 하나 |
| 4 자원 기억 · 지금 값 | `state/resource_memory.json` | `ds_resource_nodes` · `ds_resource_combos` | 노드 하나 · 모델 조합 하나 (덮어씀) |
| 5 이동 감사 | `state/nav_audit.jsonl` | `ds_nav_events` | 줄 하나 (줄 내용 해시로 겹침 거름) |
| 6 작업 센터 | `state/tasks/<id>/task.json` · `log.txt` 마지막 40줄 | `ds_tasks` | 작업 하나 (바뀌면 덮어씀) |
| (적재기) | — | `ds_ingest_marks` | 어디까지 읽었나 |

- 표마다 원본 문서를 통째로 `doc`(JSONB)에 넣는다. 공통 규약(통합데이터규약 v2)으로 바꾸는 일은 나중에 `doc` 을 풀어 한다.
- 적재기는 DS 의 파일 · Redis 를 읽기만 하고, 5초마다 새로 생긴 것만 넣는다.

## 적용 · 확인 · 되돌리기 (노트북 cmd)

```
cd /d C:\mk2_edge
git pull
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_apply_v1.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1 -Action Status
wsl -d Ubuntu-26.04 -u postgres -- psql -X -d mk2 -f /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_check_v1.sql
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_rollback_v1.ps1
```

- 적용 전에 DS 런처를 「정지」하고 창을 닫는다.
- 되돌리기는 표 · 쌓인 기록을 남긴다. 표까지 지우려면 끝에 `-DropTables` 를 붙인다.
- 적용 · 되돌리기 기록은 `C:\mk2_edge\logs\ds_link\` 에 남는다.
- 차례대로 따라 하는 설명은 `261204_DS_MK2연동_적용매뉴얼_v3.md` 에 있다.
