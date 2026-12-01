# Physical-Project-mk2: 백엔드

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md)

[저장소 구성](#저장소-구성) • [요구 사항](#요구-사항) • [설치](#설치) • [빠른 시작](#빠른-시작) • [임무 이력 서버](#임무-이력-서버) • [백엔드 파이프라인](#백엔드-파이프라인) • [진단 도구](#진단-도구) • [포트](#포트) • [저장소에 없는 것](#저장소에-없는-것)

## 소개

로봇(라즈베리파이) 데이터를 받는 **엣지 노트북**과, 그 노트북이 맡는 **서버 역할**(임무 이력 서버)의 코드다.
엣지-서버 사이의 업무 데이터 파이프라인(MQTT → Kafka → 저장, WebSocket 게이트웨이)도 함께 들어 있다.

노트북 한 대에서 **받기, 판정, 저장, 임무 기록, 백업, 상태 확인**을 한다.

```
라즈베리파이 브로커(:1883)
   │  state · status · heartbeat (받기만 — 파이에는 아무것도 쓰지 않는다)
   ▼
Mosquitto + 파이 브리지(:1883) ──► 가용성 판정기(:9105) ──► Prometheus(:9090, 15초 수집 · 15일 보관)
                                        장치마다 online · offline_planned · offline_fault · stale

말단 관측(OTel) ──► Collector(:4317) ──► 지표는 Prometheus, 로그 · 추적은 파일

가시화(VZ) ──► 임무 이력 서버(:8850) ──► PostgreSQL + 그림 파일 ──► 매일 자동 백업
```

## 저장소 구성

| 경로 | 내용 |
|------|------|
| [`launcher/`](launcher/) | Windows 런처(PowerShell). 엣지 구성요소를 켜고 끄기, 상태 확인, 상태판, 바탕화면 바로가기 |
| [`mosquitto_edge.conf`](mosquitto_edge.conf) | 엣지 브로커 설정 + 파이 브로커 다섯 곳에서 끌어오는 브리지 |
| [`obs/`](obs/) | `otel-agent.yaml`(Collector), `prometheus.yml`(엣지 Prometheus) 설정. `obs/README.md` 는 Collector 배포본이 함께 주는 안내다 |
| [`hw/edge/`](hw/edge/) | 하드웨어 파트의 엣지 참조 구현: 가용성 판정기 `availability.py`(엣지에서 돈다), H.264 RTP 수신단 `media_gateway.py`(지금 구성에서는 쓰지 않는다), 자체 시험 `test_edge.py` |
| [`mission_history_laptop/`](mission_history_laptop/) | 임무 이력 서버(`mission_history_server.py`), DB 초기화 SQL, systemd 유닛과 타이머, 백업 스크립트, 적합성 검사(`check-history-server.mjs`) |
| [`Physical-Project-mk2/`](Physical-Project-mk2/) | 백엔드 파이썬 패키지 `backend/`, 메시지 규약(JSON Schema) `contracts/common/`, 시험 `tests/` |
| [`requirements_edge.txt`](requirements_edge.txt), [`requirements_probe.txt`](requirements_probe.txt) | 엣지 가상환경 두 벌의 고정 패키지 목록 |

#### `Physical-Project-mk2/backend/`

| 모듈 | 하는 일 |
|------|---------|
| `ingest/bridge.py` | MQTT 구독 → 공통 헤더, 채널 본문 2단 검증 → Kafka produce. 불합격은 격리 파일로 |
| `storage/consumer.py` | Kafka 3토픽 구독(그룹 `mk2-storage`) → 계측 TSDB(TimescaleDB), MySQL 저장 |
| `gateway/ws_echo.py` | WebSocket 게이트웨이: 상태 push `/state`, 영상 중계 `/media`(:8765), 엣지 입구 `/ingest`(:8766) |
| `gateway/console.html` | 게이트웨이 확인용 브라우저 콘솔: `/state` 글, `/media` 통계와 미리보기(토큰은 화면에서 넣는다) |
| `gateway/capture.py` | 촬영본(정지 촬영 세션) HTTP PUT 수신단(:8767) + MySQL 메타 기록 |
| `settings.py` | 접속 주소, 토픽, 경로를 환경변수로 받는 단일 지점 (표는 파일 맨 위 주석) |
| `observability.py` | OpenTelemetry 계측 어댑터. SDK 가 없으면 no-op 으로 돈다 |

## 요구 사항

| 무엇 | 판 | 받는 곳, SHA256 |
|------|----|-----------------|
| Windows 10/11 + Git, Python | Python 3.12 | `winget install --id Git.Git -e`, `winget install --id Python.Python.3.12 -e` |
| Tailscale | | **Windows 와 WSL 양쪽**에 깔고 파이, 다른 기기와 같은 tailnet 에 로그인한다. 임무 이력 서버는 WSL 의 tailnet 주소로 열린다 |
| Mosquitto | 2.1.2 | https://mosquitto.org/download/ → `mosquitto-2.1.2-install-windows-x64.exe`<br>`58008AD7A22ADA0B4073AFA415801746E027C5F583E4FA52D0F4E9193B98D6AA` |
| OpenTelemetry Collector Contrib | 0.150.1 | https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v0.150.1/otelcol-contrib_0.150.1_windows_amd64.tar.gz<br>`53466D9A16B0D8BC6CB9A7A24EDA306751AFBD28BB115BEE1D2B11E9AF65A334` |
| Prometheus | 3.9.1 | https://github.com/prometheus/prometheus/releases/download/v3.9.1/prometheus-3.9.1.windows-amd64.zip<br>`50E29E701FEFA961C880109F017DB3900BAA106E9B0BFE95888E86FF97DBCD6E` |
| 임무 이력 서버용 WSL | Ubuntu(systemd 켜짐) + PostgreSQL 18 | WSL 안에 설치(아래 [임무 이력 서버](#임무-이력-서버)) |

Collector, Prometheus 실행 파일은 GitHub 파일 한도(100MB)를 넘어 저장소에 없다. 위 주소에서 받는다.

## 설치

엣지(Windows)에 설치한다.

#### 1. 저장소 받기

런처 경로가 `C:\mk2_edge` 로 정해져 있다(`launcher/edge_common.ps1`). 반드시 그 자리에 받는다.

```
git clone -b Backend https://github.com/khw18033/hbnu-capstone-physical.git C:\mk2_edge
```

#### 2. Mosquitto (관리자 PowerShell)

```powershell
$EXE = "$env:USERPROFILE\Downloads\mosquitto-2.1.2-install-windows-x64.exe"
(Get-FileHash $EXE -Algorithm SHA256).Hash        # 위 표의 값과 같아야 한다
Unblock-File $EXE
Start-Process -FilePath $EXE -ArgumentList "/S" -Wait
Stop-Service mosquitto -ErrorAction SilentlyContinue
Set-Service mosquitto -StartupType Manual          # 엣지는 런처가 우리 설정으로 띄운다
```

#### 3. Collector, Prometheus 풀기

```powershell
tar -xzf "$env:USERPROFILE\Downloads\otelcol-contrib_0.150.1_windows_amd64.tar.gz" -C C:\mk2_edge\obs otelcol-contrib.exe
Expand-Archive -Path "$env:USERPROFILE\Downloads\prometheus-3.9.1.windows-amd64.zip" -DestinationPath C:\mk2_edge\obs -Force
C:\mk2_edge\obs\otelcol-contrib.exe validate --config=C:\mk2_edge\obs\otel-agent.yaml
C:\mk2_edge\obs\prometheus-3.9.1.windows-amd64\promtool.exe check config C:\mk2_edge\obs\prometheus.yml
```

Collector 압축에는 `otelcol-contrib.exe` 와 `README.md` 둘만 있다. 실행 파일만 꺼내므로 저장소의 `obs\README.md` 와 설정 파일 두 개는 그대로 남는다.

#### 4. 파이썬 가상환경 두 벌

```powershell
py -3.12 -m venv C:\mk2_edge\venv
C:\mk2_edge\venv\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_edge.txt
py -3.12 -m venv C:\mk2_edge\venv_probe
C:\mk2_edge\venv_probe\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_probe.txt
```

`venv` 는 가용성 판정기, 자체 시험용이고, `venv_probe` 는 가짜 관측 발신기(`tests/edge_probe_publisher.py`)용이다.

#### 5. 파이 주소 맞추기

`mosquitto_edge.conf` 의 브리지 다섯 곳(`connection pi7` … `pi10` 의 `address`)을 그 파이들의 tailnet 주소로 맞춘다.
`obs/prometheus.yml` 은 같은 노트북(localhost)만 수집하므로 고치지 않는다.
다른 기기가 이 노트북에 붙으려면 Windows 방화벽에서 1883, 4317 포트를 tailnet 주소에만 열어 준다.

#### 6. 자체 시험 (서버, 파이 없이)

```powershell
cd C:\mk2_edge\Physical-Project-mk2
C:\mk2_edge\venv\Scripts\python.exe -m pytest -q tests\test_bridge_unsent.py
cd C:\mk2_edge\hw\edge
C:\mk2_edge\venv\Scripts\python.exe test_edge.py
```

- `test_bridge_unsent.py` 는 전부 통과해야 한다.
- `test_edge.py` 는 **1~5(가용성 판정기)** 가 통과하면 된다. 6, 7(미디어 게이트웨이)은 파이 쪽 장치 코드(`hw/pi`)를 불러 쓰는 시험이라, 이 저장소에서는 6번에서 `No module named 'bench'` 로 멈춘다. 엣지에서 도는 것은 판정기뿐이므로 설치에는 지장이 없다.

## 빠른 시작

#### 바로가기 (권장)

일반 PowerShell 에서 한 번 실행하면 바탕화면에 바로가기가 생긴다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts.ps1          # 「MK2 엣지」, 「MK2 엣지 상태 확인」
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts_all_v5.ps1   # 「MK2 전체 켜기」
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcut_360cam_v1.ps1  # 「360 카메라 실행」
```

| 바로가기 | 하는 일 |
|----------|---------|
| **MK2 엣지** (`edge_launcher.ps1`) | 엣지 구성요소 넷을 골라 켜고 끄는 창. 상태 확인, Prometheus 화면, 관측 사슬 시험 단추 |
| **MK2 엣지 상태 확인** (`edge_status.ps1`) | 무엇이 떠 있고 무엇이 들어오는지 한 번에 보고 `logs\` 에 파일로 남긴다 |
| **MK2 전체 켜기** (`mk2_all_start_v5.ps1`) | 엣지 넷 + 노트북 서버를 한 번에 켠다. 30초마다 상태를 `logs\mk2_status\` 에 저장하고, **Q → Y** 로 모두 끈다. 상태판(`mk2_board_v1.ps1`)을 같이 띄운다. 상태판을 닫았으면 **B** 로 다시 연다 |
| **360 카메라 실행** (`make_shortcut_360cam_v1.ps1` 이 만듦) | WSL 의 데이터 스트림 저장소에서 `360camera_work/stream_to_server.py` 를 띄워 360 카메라 영상을 이 PC 의 데이터 스트림 360 입구(`http://127.0.0.1:10001/upload_pano`)로 보낸다. 배포판, 저장소 자리는 데이터 스트림 런처가 적어 둔 `%USERPROFILE%\DataStreamLauncher\launcher.local.json` 에서 읽고, 없으면 `Ubuntu-26.04`, `~/data_stream` 으로 본다(`-Distro`, `-RepoDir` 로 바꿀 수 있다). 저장소나 가상환경이 없으면 만들지 않는다 |

「MK2 전체 켜기」는 WSL 의 임무 이력 서버까지 켜고 본다. 다른 기기에서는 먼저 아래 [기기에 맞출 값](#기기에-맞출-값)을 맞춘다.

#### 손으로 켜기

구성요소마다 새 PowerShell 창에서 실행한다. 브로커를 먼저 켠다.

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name mosquitto
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name otelcol
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name prometheus
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name availability
```

끌 때는 각 창에서 `Ctrl+C` 를 누른다.

## 임무 이력 서버

가시화(VZ)가 임무 판(`mission.json`, `progress.json`, 그림)을 올리고, 목록과 다시보기로 읽는 HTTP API 다. WSL 에서 돈다.

| 창구 (뿌리 `/api/v1`) | 내용 |
|------------------------|------|
| `GET /health` | 서버 확인 |
| `GET /runs` | 판 목록 |
| `PUT /runs/{date}/{run}/{mission\|progress}.json` | JSON 문서 덮어쓰기 |
| `POST /runs/{date}/{run}/images/{detect\|robot}/{name}` | 그림 올리기 |
| `GET /files/{date}/{run}/...` | 문서, 그림 읽기 |

문서는 PostgreSQL 표에, 그림은 디스크에 저장한다. 지우는 창구는 없다.

설치는 WSL(Ubuntu) 안에서 한다.

#### WSL 준비

- systemd 가 켜져 있어야 한다(`/etc/wsl.conf` 의 `[boot]` 아래 `systemd=true`. 최근 Ubuntu 는 기본으로 켜져 있다).
- WSL 안에도 Tailscale 을 깔고 로그인한다. 서버는 `tailscale ip -4` 로 나오는 WSL 의 tailnet 주소로 열린다. 이 주소가 없으면 서버가 뜨지 못하고 10초마다 다시 시도한다.

```bash
sudo apt-get update
sudo apt-get install -y postgresql python3-venv     # Ubuntu 26.04 에서는 PostgreSQL 18 이 깔린다(런처가 postgresql@18-main 을 본다)
```

#### 기기에 맞출 값

저장소의 파일은 처음 세운 노트북 기준이다(WSL 사용자 `khw67`, WSL tailnet 주소 `100.125.104.23`, 배포판 이름 `Ubuntu-26.04`). 다른 기기에 세우면 아래를 그 기기 값으로 바꾼다.

| 파일 | 바꿀 것 |
|------|---------|
| `mission_history_laptop/mission-history.service` | `User=`, `/home/khw67/…` 경로, `MH_HOST=`(WSL tailnet 주소) |
| `mission_history_laptop/mission-history-backup.service` | `User=`, `/home/khw67/…` 경로 |
| `mission_history_laptop/backup.sh` | `BASE="/home/khw67/mission_history"` |
| `mission_history_laptop/laptop_db_init.sql` | 읽기 계정 `khw67`. WSL 기본 사용자 이름과 같아야 한다(백업과 「MK2 전체 켜기」 상태 창이 비밀번호 없이 이 계정으로 읽는다) |
| `launcher/mk2_all_start_v5.ps1` | `$DISTRO`(`wsl -l -v` 에 나오는 이름), `$MH_URL`(`http://<WSL tailnet 주소>:8850`), 백업 폴더 `/home/khw67/mission_history/backups` |
| `launcher/mk2_board_v1.ps1` | 화면에 쓰는 글자 `WSL (Ubuntu-26.04)`. 표시만이라 안 바꿔도 돈다 |

WSL 쪽 네 파일은 설치 전에 한 번에 바꿀 수 있다. 런처 두 파일은 메모장으로 고친다(인코딩은 그대로 둔다). 바꾼 파일은 그 기기의 값이므로 저장소에 다시 올리지 않는다.

```bash
cd /mnt/c/mk2_edge/mission_history_laptop
WSL_IP=$(tailscale ip -4 | head -n1); echo "$WSL_IP"     # 100.x.x.x 가 나와야 한다
sed -i "s/khw67/$USER/g" mission-history.service mission-history-backup.service backup.sh laptop_db_init.sql
sed -i "s/100\.125\.104\.23/$WSL_IP/g" mission-history.service
```

#### 서버 설치

```bash
# 프로그램 자리, 가상환경 (유닛이 ~/mission_history/server 와 ~/mission_history/venv 를 쓴다)
mkdir -p ~/mission_history/server ~/mission_history/images ~/mission_history/backups
cp /mnt/c/mk2_edge/mission_history_laptop/{mission_history_server.py,backup.sh} ~/mission_history/server/
python3 -m venv ~/mission_history/venv && ~/mission_history/venv/bin/pip install "psycopg[binary]"

cd /mnt/c/mk2_edge/mission_history_laptop
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -f laptop_db_init.sql    # DB mk2, 계정, 표(schema_v2.sql)
sudo -u postgres psql -X -c '\password mk2_app'                       # 프로그램 계정 비밀번호 설정

# 환경 파일: 견본을 복사해 MK2_TSDB_PASSWORD 한 줄만 채운다 (권한 600, 저장소에 올리지 않는다)
install -m 600 mission-history.env.example ~/mission_history/mission-history.env

# 서비스, 매일 백업 타이머(22:00)
sudo install -m 644 mission-history.service mission-history-backup.service mission-history-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mission-history mission-history-backup.timer
```

- 수동 백업: `bash backup.sh manual "메모"` (매일 백업은 최근 30일치만 남긴다)
- 적합성 검사(Node 18+): `node check-history-server.mjs http://<서버 주소>:8850`
- 로그: `journalctl -u mission-history -f`

## 백엔드 파이프라인

[`Physical-Project-mk2/`](Physical-Project-mk2/) 는 중앙 서버를 따로 두던 단계의 백엔드 코드다. **지금의 엣지 노트북 구성에서는 돌지 않는다.**
돌리려면 서버에 Kafka, TimescaleDB, MySQL 이 떠 있고 저장할 표가 미리 만들어져 있어야 한다. 표 정의(DDL)와 일부 시험이 읽는 질의 파일(`docs/be/queries/`)은 이 저장소에 없다.
접속 정보는 전부 환경변수로 받는다(`backend/settings.py`).

```bash
cd Physical-Project-mk2
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

python -m backend.ingest.bridge          # MQTT → Kafka 브릿지
python -m backend.storage.consumer       # Kafka → 저장
python -m backend.gateway.ws_echo        # WebSocket 게이트웨이 (:8765 /state, /media, :8766 /ingest)
python -m backend.gateway.capture        # 촬영본 PUT 수신단 (:8767)

pytest --ignore=tests/test_pipeline.py   # 서버 없이 도는 시험 (DB, Prometheus 가 없으면 그 시험은 건너뛴다)
pytest                                   # 전체. test_pipeline.py 는 Mosquitto, Kafka, 게이트웨이가 떠 있어야 통과한다
```

주요 환경변수:

| 환경변수 | 기본값 | 뜻 |
|----------|--------|-----|
| `MK2_MQTT_HOST` / `MK2_MQTT_PORT` | `localhost` / `1883` | 브릿지가 구독할 브로커 |
| `MK2_KAFKA_BOOTSTRAP` | `localhost:9092` | Kafka 주소 |
| `MK2_WS_HOST` / `MK2_WS_PORT` | `127.0.0.1` / `8765` | 게이트웨이 바인딩(쉼표로 여러 주소) |
| `MK2_MEDIA_INGEST_PORT` | `8766` | 엣지 영상 입구. `0` 이면 열지 않는다 |
| `MK2_TSDB_HOST`, `_PORT`, `_DB`, `_USER`, `_PASSWORD` | `127.0.0.1`, `7859`, `mk2`, `mk2_app` | 계측 TSDB(TimescaleDB) |
| `MK2_MYSQL_HOST`, `_PORT`, `_DB`, `_USER`, `_PASSWORD` | `127.0.0.1`, `7858`, `mk2`, `mk2_app` | 감사, 레지스트리 MySQL |
| `MK2_CONTRACTS_DIR` | `contracts/common` | 메시지 규약(JSON Schema) 위치 |

## 진단 도구

둘 다 **읽기만** 한다. 브로커에 발행하거나 서버 설정을 바꾸지 않는다.

| 파일 | 하는 일, 실행 |
|------|---------------|
| [`docs/edge_tools/pi_broker_scan.py`](docs/edge_tools/pi_broker_scan.py) | 파이 브로커(:1883) 다섯 곳에 구독자로만 붙어, 정한 시간 동안 어떤 토픽이 흐르는지 센다. 브리지를 설계하거나 점검할 때 쓴다. 주소는 데이터 스트림의 `hosts.local.json` 을 읽는다(paho-mqtt 필요). 데이터 스트림 폴더 밖에서 실행하면 `--hosts` 로 그 파일을 알려 준다<br>`python docs/edge_tools/pi_broker_scan.py --hosts <데이터 스트림 폴더>/hosts.local.json --seconds 20` |
| `docs/엣지_세우기_261113/mk2_record.sh` | 중앙 서버를 따로 두던 단계에 그 서버에서 쓰던 합동 실측 기록 도구(서버의 저장소 경로, Prometheus, DB 컨테이너, 서비스 이름을 전제한다. 엣지 노트북에서는 돌지 않는다). 시작, 표시, 끝 시점의 서비스 상태와 계측을 남기고, 끝나면 `~/mk2_joint/<이름>.tar.gz` 하나로 묶는다. 로그의 `token=` 값은 가린다<br>`bash mk2_record.sh start <이름>` → `mark <이름> "<메모>"` → `end <이름>` |

## 포트

엣지 노트북 기준이다.

| 포트 | 무엇 |
|------|------|
| 1883 | Mosquitto (엣지 브로커) |
| 4317 | OpenTelemetry Collector (OTLP gRPC) |
| 9090 | 엣지 Prometheus |
| 9105 | 가용성 판정기 `/metrics` |
| 8850 | 임무 이력 서버 (WSL) |
| 5432 | PostgreSQL (WSL 안에서만) |

## 저장소에 없는 것

| 무엇 | 까닭, 만드는 법 |
|------|-----------------|
| `obs/otelcol-contrib.exe`, `obs/prometheus-3.9.1.windows-amd64/` | 100MB 한도 초과 → 위 [요구 사항](#요구-사항)에서 받는다 |
| `venv/`, `venv_probe/` | 기기마다 경로가 다르다 → 설치 4단계 |
| `logs/`, `obs/prom_data/`, `otel_queue/` | 실행 중에 생긴다 |
| `Physical-Project-mk2/.venv/`, `*.egg-info/`, 백엔드 실행 기록(`backend/` 아래 `.jsonl` 셋), `media_capture/` | 백엔드 파이프라인을 설치, 실행하면 생긴다 |
| `mission-history.env` | 비밀번호 파일 → 견본에서 만든다 |

## 라이선스

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

메인테이너: @daegyu10 (백엔드)

라이선스: MIT. 전문은 [LICENSE](LICENSE).
