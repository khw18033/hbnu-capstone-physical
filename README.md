# 피지컬팀 MK2 — 백엔드(Backend)

로봇(라즈베리파이) 데이터를 받는 **엣지 노트북**과, 그 노트북이 맡는 **서버 역할**(임무 이력 서버)의 코드다.
엣지-서버 사이의 업무 데이터 파이프라인(MQTT → Kafka → 저장 · WebSocket 게이트웨이)도 함께 들어 있다.

노트북 한 대에서 **받기 · 판정 · 저장 · 임무 기록 · 백업 · 상태 확인**을 한다.

---

## 데이터 흐름

```
라즈베리파이 브로커(:1883)
   │  state · status · heartbeat (받기만 — 파이에는 아무것도 쓰지 않는다)
   ▼
Mosquitto + 파이 브리지(:1883) ──► 가용성 판정기(:9105) ──► Prometheus(:9090, 15초 수집 · 15일 보관)
                                        장치마다 online · offline_planned · offline_fault · stale

말단 관측(OTel) ──► Collector(:4317) ──► 지표는 Prometheus, 로그 · 추적은 파일

가시화(VZ) ──► 임무 이력 서버(:8850) ──► PostgreSQL + 그림 파일 ──► 매일 자동 백업
```

---

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `launcher/` | Windows 런처(PowerShell). 엣지 구성요소를 켜고 끄기 · 상태 확인 · 상태판 · 바탕화면 바로가기 |
| `mosquitto_edge.conf` | 엣지 브로커 설정 + 파이 브로커 다섯 곳에서 끌어오는 브리지 |
| `obs/` | `otel-agent.yaml`(Collector) · `prometheus.yml`(엣지 Prometheus) 설정. `obs/README.md` 는 Collector 배포본이 함께 주는 안내다 |
| `hw/edge/` | 가용성 판정기 `availability.py`, H.264 RTP 수신단 `media_gateway.py`, 자체 시험 `test_edge.py` |
| `mission_history_laptop/` | 임무 이력 서버(`mission_history_server.py`), DB 초기화 SQL, systemd 유닛 · 타이머, 백업 스크립트, 적합성 검사(`check-history-server.mjs`) |
| `Physical-Project-mk2/` | 백엔드 파이썬 패키지 `backend/`, 메시지 규약(JSON Schema) `contracts/common/`, 시험 `tests/` |
| `requirements_edge.txt` · `requirements_probe.txt` | 엣지 가상환경 두 벌의 고정 패키지 목록 |

### `Physical-Project-mk2/backend/`

| 모듈 | 하는 일 |
|---|---|
| `ingest/bridge.py` | MQTT 구독 → 공통 헤더 · 채널 본문 2단 검증 → Kafka produce. 불합격은 격리 파일로 |
| `storage/consumer.py` | Kafka 3토픽 구독(그룹 `mk2-storage`) → 계측 TSDB(PostgreSQL) · MySQL 저장 |
| `gateway/ws_echo.py` | WebSocket 게이트웨이 — 상태 push `/state`, 영상 중계 `/media`(:8765) · 엣지 입구 `/ingest`(:8766) |
| `gateway/capture.py` | 촬영본(정지 촬영 세션) HTTP PUT 수신단(:8767) + MySQL 메타 기록 |
| `settings.py` | 접속 주소 · 토픽 · 경로를 환경변수로 받는 단일 지점 (표는 파일 맨 위 주석) |
| `observability.py` | OpenTelemetry 계측 어댑터. SDK 가 없으면 no-op 으로 돈다 |

---

## 준비물

| 무엇 | 판 | 받는 곳 · SHA256 |
|---|---|---|
| Windows 10/11 + Git · Python | Python 3.12 | `winget install --id Git.Git -e` · `winget install --id Python.Python.3.12 -e` |
| Tailscale | — | 파이 · 다른 기기와 같은 tailnet 에 로그인 |
| Mosquitto | 2.1.2 | https://mosquitto.org/download/ → `mosquitto-2.1.2-install-windows-x64.exe`<br>`58008AD7A22ADA0B4073AFA415801746E027C5F583E4FA52D0F4E9193B98D6AA` |
| OpenTelemetry Collector Contrib | 0.150.1 | https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v0.150.1/otelcol-contrib_0.150.1_windows_amd64.tar.gz<br>`53466D9A16B0D8BC6CB9A7A24EDA306751AFBD28BB115BEE1D2B11E9AF65A334` |
| Prometheus | 3.9.1 | https://github.com/prometheus/prometheus/releases/download/v3.9.1/prometheus-3.9.1.windows-amd64.zip<br>`50E29E701FEFA961C880109F017DB3900BAA106E9B0BFE95888E86FF97DBCD6E` |
| 임무 이력 서버용 WSL | Ubuntu + PostgreSQL 18 | WSL 안에 설치 |

Collector · Prometheus 실행 파일은 GitHub 파일 한도(100MB)를 넘어 저장소에 없다. 위 주소에서 받는다.

---

## 설치 (엣지 — Windows)

### 1. 저장소 받기

런처 경로가 `C:\mk2_edge` 로 정해져 있다(`launcher/edge_common.ps1`). 반드시 그 자리에 받는다.

```
git clone -b Backend https://github.com/khw18033/hbnu-capstone-physical.git C:\mk2_edge
```

### 2. Mosquitto (관리자 PowerShell)

```powershell
$EXE = "$env:USERPROFILE\Downloads\mosquitto-2.1.2-install-windows-x64.exe"
(Get-FileHash $EXE -Algorithm SHA256).Hash        # 위 표의 값과 같아야 한다
Unblock-File $EXE
Start-Process -FilePath $EXE -ArgumentList "/S" -Wait
Stop-Service mosquitto -ErrorAction SilentlyContinue
Set-Service mosquitto -StartupType Manual          # 엣지는 런처가 우리 설정으로 띄운다
```

### 3. Collector · Prometheus 풀기

```powershell
tar -xzf "$env:USERPROFILE\Downloads\otelcol-contrib_0.150.1_windows_amd64.tar.gz" -C C:\mk2_edge\obs
Expand-Archive -Path "$env:USERPROFILE\Downloads\prometheus-3.9.1.windows-amd64.zip" -DestinationPath C:\mk2_edge\obs -Force
C:\mk2_edge\obs\otelcol-contrib.exe validate --config=C:\mk2_edge\obs\otel-agent.yaml
C:\mk2_edge\obs\prometheus-3.9.1.windows-amd64\promtool.exe check config C:\mk2_edge\obs\prometheus.yml
```

tar 가 `obs\README.md` 를 Collector 안내로 덮어쓴다. 설정 파일 두 개는 압축에 없어 그대로 남는다.

### 4. 파이썬 가상환경 두 벌

```powershell
py -3.12 -m venv C:\mk2_edge\venv
C:\mk2_edge\venv\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_edge.txt
py -3.12 -m venv C:\mk2_edge\venv_probe
C:\mk2_edge\venv_probe\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_probe.txt
```

`venv` 는 엣지 브릿지 · 가용성 판정기용이고, `venv_probe` 는 가짜 관측 발신기(`tests/edge_probe_publisher.py`)용이다.

### 5. 파이 주소 맞추기

`mosquitto_edge.conf` 의 브리지 다섯 곳(`connection pi7` … `pi10` 의 `address`)을 그 파이들의 tailnet 주소로 맞춘다.
`obs/prometheus.yml` 은 같은 노트북(localhost)만 수집하므로 고치지 않는다.
다른 기기가 이 노트북에 붙으려면 Windows 방화벽에서 1883 · 4317 포트를 tailnet 주소에만 열어 준다.

### 6. 자체 시험 (서버 · 파이 없이)

```powershell
cd C:\mk2_edge\Physical-Project-mk2
C:\mk2_edge\venv\Scripts\python.exe -m pytest -q tests\test_bridge_unsent.py
cd C:\mk2_edge\hw\edge
C:\mk2_edge\venv\Scripts\python.exe test_edge.py
```

---

## 실행

### 바로가기 (권장)

일반 PowerShell 에서 한 번 실행하면 바탕화면에 바로가기가 생긴다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts.ps1          # 「MK2 엣지」 · 「MK2 엣지 상태 확인」
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts_all_v5.ps1   # 「MK2 전체 켜기」
```

| 바로가기 | 하는 일 |
|---|---|
| **MK2 엣지** (`edge_launcher.ps1`) | 엣지 구성요소 넷을 골라 켜고 끄는 창. 상태 확인 · Prometheus 화면 · 관측 사슬 시험 단추 |
| **MK2 엣지 상태 확인** (`edge_status.ps1`) | 무엇이 떠 있고 무엇이 들어오는지 한 번에 보고 `logs\` 에 파일로 남긴다 |
| **MK2 전체 켜기** (`mk2_all_start_v5.ps1`) | 엣지 넷 + 노트북 서버를 한 번에 켠다. 30초마다 상태를 `logs\mk2_status\` 에 저장하고, **Q → Y** 로 모두 끈다. 상태판(`mk2_board_v1.ps1`)을 같이 띄운다. 상태판을 닫았으면 **B** 로 다시 연다 |

### 손으로 켜기

구성요소마다 새 PowerShell 창에서 실행한다. 브로커를 먼저 켠다.

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name mosquitto
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name otelcol
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name prometheus
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name availability
```

끌 때는 각 창에서 `Ctrl+C` 를 누른다.

---

## 임무 이력 서버 (WSL)

가시화(VZ)가 임무 판(`mission.json` · `progress.json` · 그림)을 올리고, 목록과 다시보기로 읽는 HTTP API 다.

| 창구 (뿌리 `/api/v1`) | 내용 |
|---|---|
| `GET /health` | 서버 확인 |
| `GET /runs` | 판 목록 |
| `PUT /runs/{date}/{run}/{mission\|progress}.json` | JSON 문서 덮어쓰기 |
| `POST /runs/{date}/{run}/images/{detect\|robot}/{name}` | 그림 올리기 |
| `GET /files/{date}/{run}/...` | 문서 · 그림 읽기 |

문서는 PostgreSQL 표에, 그림은 디스크에 저장한다. 지우는 창구는 없다.

설치는 WSL(Ubuntu) 안에서 한다. systemd 유닛 파일 안의 사용자 이름 · 경로 · 바인딩 주소(`MH_HOST`)는 그 기기에 맞게 고친다.

```bash
# 프로그램 자리 · 가상환경 (유닛이 ~/mission_history/server 와 ~/mission_history/venv 를 쓴다)
mkdir -p ~/mission_history/server ~/mission_history/images ~/mission_history/backups
cp /mnt/c/mk2_edge/mission_history_laptop/{mission_history_server.py,backup.sh} ~/mission_history/server/
python3 -m venv ~/mission_history/venv && ~/mission_history/venv/bin/pip install "psycopg[binary]"

cd /mnt/c/mk2_edge/mission_history_laptop
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -f laptop_db_init.sql    # DB mk2 · 계정 · 표(schema_v2.sql)
sudo -u postgres psql -X -c '\password mk2_app'                       # 프로그램 계정 비밀번호 설정

# 환경 파일: 견본을 복사해 MK2_TSDB_PASSWORD 한 줄만 채운다 (권한 600, 저장소에 올리지 않는다)
install -m 600 mission-history.env.example ~/mission_history/mission-history.env

# 서비스 · 매일 백업 타이머(22:00)
sudo install -m 644 mission-history.service mission-history-backup.service mission-history-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mission-history mission-history-backup.timer
```

- 수동 백업: `bash backup.sh manual "메모"` (매일 백업은 최근 30일치만 남긴다)
- 적합성 검사(Node 18+): `node check-history-server.mjs http://<서버 주소>:8850`
- 로그: `journalctl -u mission-history -f`

---

## 백엔드 파이프라인 (`Physical-Project-mk2/`)

서버(또는 엣지)에서 Kafka · MySQL · PostgreSQL 과 함께 돈다. 접속 정보는 전부 환경변수로 받는다(`backend/settings.py`).

```bash
cd Physical-Project-mk2
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

python -m backend.ingest.bridge          # MQTT → Kafka 브릿지
python -m backend.storage.consumer       # Kafka → 저장
python -m backend.gateway.ws_echo        # WebSocket 게이트웨이 (:8765 /state · /media, :8766 /ingest)
python -m backend.gateway.capture        # 촬영본 PUT 수신단 (:8767)

pytest                                   # 시험 (tests/)
```

주요 환경변수:

| 환경변수 | 기본값 | 뜻 |
|---|---|---|
| `MK2_MQTT_HOST` / `MK2_MQTT_PORT` | `localhost` / `1883` | 브릿지가 구독할 브로커 |
| `MK2_KAFKA_BOOTSTRAP` | `localhost:9092` | Kafka 주소 |
| `MK2_WS_HOST` / `MK2_WS_PORT` | `127.0.0.1` / `8765` | 게이트웨이 바인딩(쉼표로 여러 주소) |
| `MK2_MEDIA_INGEST_PORT` | `8766` | 엣지 영상 입구. `0` 이면 열지 않는다 |
| `MK2_TSDB_HOST` · `_PORT` · `_DB` · `_USER` · `_PASSWORD` | `127.0.0.1` · `7859` · `mk2` · `mk2_app` | 계측 TSDB(PostgreSQL) |
| `MK2_MYSQL_HOST` · `_PORT` · `_DB` · `_USER` · `_PASSWORD` | `127.0.0.1` · `7858` · `mk2` · `mk2_app` | 감사 · 레지스트리 MySQL |
| `MK2_CONTRACTS_DIR` | `contracts/common` | 메시지 규약(JSON Schema) 위치 |

---

## 진단 도구

둘 다 **읽기만** 한다. 브로커에 발행하거나 서버 설정을 바꾸지 않는다.

| 파일 | 하는 일 · 실행 |
|---|---|
| `docs/edge_tools/pi_broker_scan.py` | 파이 브로커(:1883) 다섯 곳에 구독자로만 붙어, 정한 시간 동안 어떤 토픽이 흐르는지 센다. 브리지를 설계하거나 점검할 때 쓴다. 주소는 데이터 스트림의 `hosts.local.json` 을 읽는다(paho-mqtt 필요)<br>`python docs/edge_tools/pi_broker_scan.py --seconds 20` |
| `docs/엣지_세우기_261113/mk2_record.sh` | 합동 실측 때 서버 창에서 돌리는 기록 도구. 시작 · 표시 · 끝 시점의 서비스 상태 · 계측을 남기고, 끝나면 `~/mk2_joint/<이름>.tar.gz` 하나로 묶는다. 로그의 `token=` 값은 가린다<br>`bash mk2_record.sh start <이름>` → `mark <이름> "<메모>"` → `end <이름>` |

---

## 포트 (엣지 노트북)

| 포트 | 무엇 |
|---|---|
| 1883 | Mosquitto (엣지 브로커) |
| 4317 | OpenTelemetry Collector (OTLP gRPC) |
| 9090 | 엣지 Prometheus |
| 9105 | 가용성 판정기 `/metrics` |
| 8850 | 임무 이력 서버 (WSL) |
| 5432 | PostgreSQL (WSL 안에서만) |

---

## 저장소에 없는 것

| 무엇 | 까닭 · 만드는 법 |
|---|---|
| `obs/otelcol-contrib.exe` · `obs/prometheus-3.9.1.windows-amd64/` | 100MB 한도 초과 → 위 「준비물」에서 받는다 |
| `venv/` · `venv_probe/` | 기기마다 경로가 다르다 → 설치 4단계 |
| `logs/` · `obs/prom_data/` · `otel_queue/` | 실행 중에 생긴다 |
| `mission-history.env` | 비밀번호 파일 → 견본에서 만든다 |
