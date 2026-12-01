# Physical-Project-mk2: Backend

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[한국어](README.ko.md)

[Repository layout](#repository-layout) • [Dependencies](#dependencies) • [Installing](#installing) • [Quick Start](#quick-start) • [Mission history server](#mission-history-server) • [Backend pipeline](#backend-pipeline) • [Diagnostic tools](#diagnostic-tools) • [Ports](#ports) • [Not in this repository](#not-in-this-repository)

## Introduction

This is the code of the **edge laptop** that receives data from the robots
(Raspberry Pis), and of the **server role** that laptop takes on (the mission
history server). The operational data pipeline between edge and server
(MQTT → Kafka → storage, WebSocket gateway) is included as well.

One laptop **receives, judges, stores, records missions, backs up and checks
status**.

```
Raspberry Pi brokers (:1883)
   │  state, status, heartbeat (receive only: nothing is written to the Pis)
   ▼
Mosquitto + Pi bridges (:1883) ──► availability judge (:9105) ──► Prometheus (:9090, 15 s scrape, 15 days kept)
                                        per device: online, offline_planned, offline_fault, stale

End node observability (OTel) ──► Collector (:4317) ──► metrics to Prometheus, logs and traces to files

Visualization (VZ) ──► mission history server (:8850) ──► PostgreSQL + image files ──► automatic daily backup
```

## Repository layout

| Path | Contents |
|------|----------|
| [`launcher/`](launcher/) | Windows launcher (PowerShell). Turning edge components on and off, status checks, status board, desktop shortcuts |
| [`mosquitto_edge.conf`](mosquitto_edge.conf) | Edge broker settings + bridges pulling from five Pi brokers |
| [`obs/`](obs/) | Settings `otel-agent.yaml` (Collector) and `prometheus.yml` (edge Prometheus). `obs/README.md` is the note shipped with the Collector distribution |
| [`hw/edge/`](hw/edge/) | The hardware part's edge reference implementation: availability judge `availability.py` (runs on the edge), H.264 RTP receiver `media_gateway.py` (not used in the current setup), self-test `test_edge.py` |
| [`mission_history_laptop/`](mission_history_laptop/) | Mission history server (`mission_history_server.py`), DB init SQL, systemd units and timers, backup script, conformance check (`check-history-server.mjs`) |
| [`Physical-Project-mk2/`](Physical-Project-mk2/) | Backend Python package `backend/`, message contracts (JSON Schema) `contracts/common/`, tests `tests/` |
| [`requirements_edge.txt`](requirements_edge.txt), [`requirements_probe.txt`](requirements_probe.txt) | Pinned package lists for the two edge virtual environments |

#### `Physical-Project-mk2/backend/`

| Module | What it does |
|--------|--------------|
| `ingest/bridge.py` | MQTT subscription → two-stage check of common header and channel body → Kafka produce. Rejects go to a quarantine file |
| `storage/consumer.py` | Subscribes to three Kafka topics (group `mk2-storage`) → stores to the measurement TSDB (TimescaleDB) and MySQL |
| `gateway/ws_echo.py` | WebSocket gateway: state push `/state`, video relay `/media` (:8765), edge ingest `/ingest` (:8766) |
| `gateway/console.html` | Browser console for checking the gateway: `/state` text, `/media` statistics and preview (the token is entered on the page) |
| `gateway/capture.py` | HTTP PUT receiver for captures (still capture sessions) (:8767) + MySQL metadata |
| `settings.py` | Single point that takes addresses, topics and paths from environment variables (table in the comment at the top of the file) |
| `observability.py` | OpenTelemetry instrumentation adapter. Runs as a no-op without the SDK |

## Dependencies

| What | Version | Where to get it, SHA256 |
|------|---------|-------------------------|
| Windows 10/11 + Git, Python | Python 3.12 | `winget install --id Git.Git -e`, `winget install --id Python.Python.3.12 -e` |
| Tailscale | | Install on **both Windows and WSL** and log in to the same tailnet as the Pis and the other devices. The mission history server opens on WSL's tailnet address |
| Mosquitto | 2.1.2 | https://mosquitto.org/download/ → `mosquitto-2.1.2-install-windows-x64.exe`<br>`58008AD7A22ADA0B4073AFA415801746E027C5F583E4FA52D0F4E9193B98D6AA` |
| OpenTelemetry Collector Contrib | 0.150.1 | https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v0.150.1/otelcol-contrib_0.150.1_windows_amd64.tar.gz<br>`53466D9A16B0D8BC6CB9A7A24EDA306751AFBD28BB115BEE1D2B11E9AF65A334` |
| Prometheus | 3.9.1 | https://github.com/prometheus/prometheus/releases/download/v3.9.1/prometheus-3.9.1.windows-amd64.zip<br>`50E29E701FEFA961C880109F017DB3900BAA106E9B0BFE95888E86FF97DBCD6E` |
| WSL for the mission history server | Ubuntu (systemd on) + PostgreSQL 18 | Installed inside WSL (see [Mission history server](#mission-history-server)) |

The Collector and Prometheus executables exceed GitHub's file limit (100 MB)
and are not in the repository. Download them from the addresses above.

## Installing

Installed on the edge (Windows).

#### 1. Getting the repository

The launcher path is fixed to `C:\mk2_edge` (`launcher/edge_common.ps1`). Clone it exactly there.

```
git clone -b Backend https://github.com/khw18033/hbnu-capstone-physical.git C:\mk2_edge
```

#### 2. Mosquitto (administrator PowerShell)

```powershell
$EXE = "$env:USERPROFILE\Downloads\mosquitto-2.1.2-install-windows-x64.exe"
(Get-FileHash $EXE -Algorithm SHA256).Hash        # must match the value in the table above
Unblock-File $EXE
Start-Process -FilePath $EXE -ArgumentList "/S" -Wait
Stop-Service mosquitto -ErrorAction SilentlyContinue
Set-Service mosquitto -StartupType Manual          # on the edge the launcher starts it with our settings
```

#### 3. Unpacking the Collector and Prometheus

```powershell
tar -xzf "$env:USERPROFILE\Downloads\otelcol-contrib_0.150.1_windows_amd64.tar.gz" -C C:\mk2_edge\obs otelcol-contrib.exe
Expand-Archive -Path "$env:USERPROFILE\Downloads\prometheus-3.9.1.windows-amd64.zip" -DestinationPath C:\mk2_edge\obs -Force
C:\mk2_edge\obs\otelcol-contrib.exe validate --config=C:\mk2_edge\obs\otel-agent.yaml
C:\mk2_edge\obs\prometheus-3.9.1.windows-amd64\promtool.exe check config C:\mk2_edge\obs\prometheus.yml
```

The Collector archive holds only `otelcol-contrib.exe` and `README.md`. Only
the executable is extracted, so the repository's `obs\README.md` and the two
settings files stay as they are.

#### 4. Two Python virtual environments

```powershell
py -3.12 -m venv C:\mk2_edge\venv
C:\mk2_edge\venv\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_edge.txt
py -3.12 -m venv C:\mk2_edge\venv_probe
C:\mk2_edge\venv_probe\Scripts\python.exe -m pip install -r C:\mk2_edge\requirements_probe.txt
```

`venv` is for the availability judge and the self-tests; `venv_probe` is for
the fake observability publisher (`tests/edge_probe_publisher.py`).

#### 5. Setting the Pi addresses

Set the five bridges in `mosquitto_edge.conf` (the `address` of
`connection pi7` … `pi10`) to those Pis' tailnet addresses.
`obs/prometheus.yml` scrapes only the same laptop (localhost), so it is not
changed. For other devices to reach this laptop, open ports 1883 and 4317 in
the Windows firewall to the tailnet addresses only.

#### 6. Self-tests (without server or Pis)

```powershell
cd C:\mk2_edge\Physical-Project-mk2
C:\mk2_edge\venv\Scripts\python.exe -m pytest -q tests\test_bridge_unsent.py
cd C:\mk2_edge\hw\edge
C:\mk2_edge\venv\Scripts\python.exe test_edge.py
```

- `test_bridge_unsent.py` must pass entirely.
- For `test_edge.py`, passing **1–5 (availability judge)** is enough. 6 and 7
  (media gateway) import the Pi-side device code (`hw/pi`), so in this
  repository they stop at 6 with `No module named 'bench'`. Only the judge
  runs on the edge, so this does not affect the installation.

## Quick Start

#### Shortcuts (recommended)

Run once in a normal PowerShell to create desktop shortcuts.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts.ps1          # "MK2 엣지", "MK2 엣지 상태 확인"
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcuts_all_v5.ps1   # "MK2 전체 켜기"
powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcut_360cam_v1.ps1  # "360 카메라 실행"
```

| Shortcut | What it does |
|----------|--------------|
| **MK2 엣지** (edge, `edge_launcher.ps1`) | A window to pick the four edge components and turn them on and off. Buttons for status check, the Prometheus page and an observability chain test |
| **MK2 엣지 상태 확인** (edge status, `edge_status.ps1`) | Shows at once what is running and what is coming in, and writes it to a file in `logs\` |
| **MK2 전체 켜기** (start all, `mk2_all_start_v5.ps1`) | Starts the four edge components + the laptop server at once. Saves status to `logs\mk2_status\` every 30 seconds and turns everything off with **Q → Y**. Opens the status board (`mk2_board_v1.ps1`) as well; if it was closed, **B** opens it again |
| **360 카메라 실행** (run the 360 camera; made by `make_shortcut_360cam_v1.ps1`) | Starts `360camera_work/stream_to_server.py` from the data stream repository in WSL and sends the 360 camera video to this PC's data stream 360 inlet (`http://127.0.0.1:10001/upload_pano`). The distribution and repository location are read from `%USERPROFILE%\DataStreamLauncher\launcher.local.json`, written by the data stream launcher; without it, `Ubuntu-26.04` and `~/data_stream` are assumed (change them with `-Distro` and `-RepoDir`). It does not create the repository or the virtual environment if they are missing |

"MK2 전체 켜기" also starts and checks the mission history server in WSL. On
another device, first set the [values to match the device](#values-to-match-the-device).

#### Starting by hand

Run each component in a new PowerShell window. Start the broker first.

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name mosquitto
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name otelcol
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name prometheus
powershell -NoExit -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\run_component.ps1 -Name availability
```

To stop, press `Ctrl+C` in each window.

## Mission history server

The HTTP API to which the visualization (VZ) uploads mission runs
(`mission.json`, `progress.json`, images) and from which it reads the list
and replays. It runs in WSL.

| Endpoint (root `/api/v1`) | Contents |
|---------------------------|----------|
| `GET /health` | Server check |
| `GET /runs` | List of runs |
| `PUT /runs/{date}/{run}/{mission\|progress}.json` | Overwrite a JSON document |
| `POST /runs/{date}/{run}/images/{detect\|robot}/{name}` | Upload an image |
| `GET /files/{date}/{run}/...` | Read documents and images |

Documents are stored in PostgreSQL tables and images on disk. There is no
delete endpoint.

Installation is done inside WSL (Ubuntu).

#### Preparing WSL

- systemd must be on (`systemd=true` under `[boot]` in `/etc/wsl.conf`; recent Ubuntu has it on by default).
- Install Tailscale inside WSL too and log in. The server opens on WSL's
  tailnet address given by `tailscale ip -4`. Without this address the
  server cannot start and retries every 10 seconds.

```bash
sudo apt-get update
sudo apt-get install -y postgresql python3-venv     # Ubuntu 26.04 installs PostgreSQL 18 (the launcher looks at postgresql@18-main)
```

#### Values to match the device

The files in the repository are for the laptop that was set up first (WSL
user `khw67`, WSL tailnet address `100.125.104.23`, distribution name
`Ubuntu-26.04`). On another device, change the following to that device's
values.

| File | What to change |
|------|----------------|
| `mission_history_laptop/mission-history.service` | `User=`, `/home/khw67/…` paths, `MH_HOST=` (WSL tailnet address) |
| `mission_history_laptop/mission-history-backup.service` | `User=`, `/home/khw67/…` paths |
| `mission_history_laptop/backup.sh` | `BASE="/home/khw67/mission_history"` |
| `mission_history_laptop/laptop_db_init.sql` | Read account `khw67`. Must match the WSL default user name (backup and the "MK2 전체 켜기" status window read with this account without a password) |
| `launcher/mk2_all_start_v5.ps1` | `$DISTRO` (the name shown by `wsl -l -v`), `$MH_URL` (`http://<WSL tailnet address>:8850`), backup folder `/home/khw67/mission_history/backups` |
| `launcher/mk2_board_v1.ps1` | The on-screen text `WSL (Ubuntu-26.04)`. Display only, so it runs unchanged |

The four WSL-side files can be changed at once before installing. Edit the
two launcher files with Notepad (keep their encoding). The changed files hold
that device's values, so do not push them back to the repository.

```bash
cd /mnt/c/mk2_edge/mission_history_laptop
WSL_IP=$(tailscale ip -4 | head -n1); echo "$WSL_IP"     # should print 100.x.x.x
sed -i "s/khw67/$USER/g" mission-history.service mission-history-backup.service backup.sh laptop_db_init.sql
sed -i "s/100\.125\.104\.23/$WSL_IP/g" mission-history.service
```

#### Installing the server

```bash
# Program location and virtual environment (the units use ~/mission_history/server and ~/mission_history/venv)
mkdir -p ~/mission_history/server ~/mission_history/images ~/mission_history/backups
cp /mnt/c/mk2_edge/mission_history_laptop/{mission_history_server.py,backup.sh} ~/mission_history/server/
python3 -m venv ~/mission_history/venv && ~/mission_history/venv/bin/pip install "psycopg[binary]"

cd /mnt/c/mk2_edge/mission_history_laptop
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -f laptop_db_init.sql    # DB mk2, accounts, tables (schema_v2.sql)
sudo -u postgres psql -X -c '\password mk2_app'                       # set the program account's password

# Environment file: copy the template and fill in only the MK2_TSDB_PASSWORD line (mode 600, never committed)
install -m 600 mission-history.env.example ~/mission_history/mission-history.env

# Service and daily backup timer (22:00)
sudo install -m 644 mission-history.service mission-history-backup.service mission-history-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mission-history mission-history-backup.timer
```

- Manual backup: `bash backup.sh manual "note"` (daily backups keep only the last 30 days)
- Conformance check (Node 18+): `node check-history-server.mjs http://<server address>:8850`
- Logs: `journalctl -u mission-history -f`

## Backend pipeline

[`Physical-Project-mk2/`](Physical-Project-mk2/) is the backend code from the
stage with a separate central server. **It does not run in the current edge
laptop setup.** Running it needs Kafka, TimescaleDB and MySQL up on a server
with the storage tables created in advance. The table definitions (DDL) and
the query files some tests read (`docs/be/queries/`) are not in this
repository. All connection settings come from environment variables
(`backend/settings.py`).

```bash
cd Physical-Project-mk2
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

python -m backend.ingest.bridge          # MQTT → Kafka bridge
python -m backend.storage.consumer       # Kafka → storage
python -m backend.gateway.ws_echo        # WebSocket gateway (:8765 /state, /media, :8766 /ingest)
python -m backend.gateway.capture        # capture PUT receiver (:8767)

pytest --ignore=tests/test_pipeline.py   # tests that run without servers (DB and Prometheus tests are skipped when absent)
pytest                                   # everything; test_pipeline.py needs Mosquitto, Kafka and the gateway running
```

Main environment variables:

| Variable | Default | Meaning |
|----------|---------|---------|
| `MK2_MQTT_HOST` / `MK2_MQTT_PORT` | `localhost` / `1883` | Broker the bridge subscribes to |
| `MK2_KAFKA_BOOTSTRAP` | `localhost:9092` | Kafka address |
| `MK2_WS_HOST` / `MK2_WS_PORT` | `127.0.0.1` / `8765` | Gateway binding (several addresses separated by commas) |
| `MK2_MEDIA_INGEST_PORT` | `8766` | Edge video ingest. `0` keeps it closed |
| `MK2_TSDB_HOST`, `_PORT`, `_DB`, `_USER`, `_PASSWORD` | `127.0.0.1`, `7859`, `mk2`, `mk2_app` | Measurement TSDB (TimescaleDB) |
| `MK2_MYSQL_HOST`, `_PORT`, `_DB`, `_USER`, `_PASSWORD` | `127.0.0.1`, `7858`, `mk2`, `mk2_app` | Audit and registry MySQL |
| `MK2_CONTRACTS_DIR` | `contracts/common` | Location of the message contracts (JSON Schema) |

## Diagnostic tools

Both **only read**. They do not publish to brokers or change server settings.

| File | What it does, how to run |
|------|--------------------------|
| [`docs/edge_tools/pi_broker_scan.py`](docs/edge_tools/pi_broker_scan.py) | Attaches only as a subscriber to the five Pi brokers (:1883) and counts which topics flow during a set time. Used when designing or checking bridges. Addresses are read from the data stream's `hosts.local.json` (needs paho-mqtt). When run outside the data stream folder, point to that file with `--hosts`<br>`python docs/edge_tools/pi_broker_scan.py --hosts <data stream folder>/hosts.local.json --seconds 20` |
| `docs/엣지_세우기_261113/mk2_record.sh` | Joint measurement recorder used on the central server in the stage with a separate server (it assumes that server's repository path, Prometheus, DB containers and service names; it does not run on the edge laptop). Records service state and measurements at start, marks and end, and at the end bundles them into one `~/mk2_joint/<name>.tar.gz`. `token=` values in logs are masked<br>`bash mk2_record.sh start <name>` → `mark <name> "<note>"` → `end <name>` |

## Ports

On the edge laptop.

| Port | What |
|------|------|
| 1883 | Mosquitto (edge broker) |
| 4317 | OpenTelemetry Collector (OTLP gRPC) |
| 9090 | Edge Prometheus |
| 9105 | Availability judge `/metrics` |
| 8850 | Mission history server (WSL) |
| 5432 | PostgreSQL (inside WSL only) |

## Not in this repository

| What | Why, how to make it |
|------|---------------------|
| `obs/otelcol-contrib.exe`, `obs/prometheus-3.9.1.windows-amd64/` | Over the 100 MB limit → download from [Dependencies](#dependencies) above |
| `venv/`, `venv_probe/` | Paths differ per device → installing step 4 |
| `logs/`, `obs/prom_data/`, `otel_queue/` | Created while running |
| `Physical-Project-mk2/.venv/`, `*.egg-info/`, backend run records (three `.jsonl` files under `backend/`), `media_capture/` | Created when the backend pipeline is installed and run |
| `mission-history.env` | Password file → made from the template |

## License

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

Maintainer: @daegyu10 (backend)

License: MIT. The full license text is in [LICENSE](LICENSE).
