# Physical-Project-mk2

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[한국어](README.ko.md)

[Installing](#installing) • [Quick Start](#quick-start) • [Ports](#ports) • [Security](#security) • [Gallery](#gallery)

[![Physical-Project-mk2](docs/assets/readme-hero.jpg)](docs/assets/readme-hero.jpg)

## Introduction

Physical-Project-mk2 is an edge-to-cloud platform for physical AI at
disaster-response and infrastructure sites. Sensors, legged robots, drones
and 360-degree cameras publish to a zone edge node; a central server stores
the data, exposes it to operator consoles and a Unity digital twin, and
monitors both the devices and itself.

Data is routed by its nature. Business data (device state, events, mission
records) travels over MQTT at the edge and Kafka in the core, and lands in
TimescaleDB (telemetry) and MySQL (registry, audit, mission records).
Observability data (metrics, logs, traces) travels over OpenTelemetry to
Prometheus, Loki and Tempo. Video uses its own relay path. Browsers receive
live state and video over WebSocket. The interfaces between parts are JSON
Schema contracts in [`server/contracts/common/`](server/contracts/common/);
MQTT, Kafka, OpenTelemetry and Tailscale are the current implementations,
not fixed dependencies.

The central stack is 13 containers started by one `docker compose` command.
`deploy/scripts/healthcheck.sh` and `deploy/scripts/e2e-sim.sh` check a
running stack, including an end-to-end test with the real device-node code.

The current release is `v1.0.0-rc.3`, a release candidate. Authentication,
role-based access control and TLS are not implemented yet; until they are,
run the platform only inside a private network or tunnel (see
[Security](#security)).

### New in 1.0.0-rc.3

- **Edge to central over MQTT.** The edge broker bridges device topics to the
  central broker and receives commands back; verified against a real central
  stack.
- **Upgrades that keep site settings.** Site changes live in gitignored
  override files, `deploy/scripts/migrate.sh` tracks the DB schema version, and
  the upgrade procedure was
  run from rc.2 to this release with data kept.
- **Security fixes.** The 360-camera upload receiver no longer accepts `..`
  paths, has a size limit and needs a token off loopback; capture archives
  have a size limit; optional MQTT passwords for the backend.
- **One command contract.** A single `physical_command.proto` for hardware,
  console and AI.
- **Air-gapped install** (`deploy/scripts/bundle-offline.sh` and
  `load-offline.sh`) and backend builds for amd64 and arm64.
- **Before upgrading from rc.2** run `./scripts/migrate.sh` once, set `MK2_PANO_BIND` /
  `MK2_PANO_TOKEN` for the 360-camera receiver, and `MK2_CENTRAL_MQTT_HOST`
  on edge nodes.

## Repository layout

| Folder | Contents |
|--------|----------|
| [`server/`](server/) | Backend: MQTT ingest, storage writers, WebSocket gateway, capture upload, common data contracts, database schema |
| [`hardware/`](hardware/) | Raspberry Pi nodes for sensors, robots (Unitree Go1, DJI RoboMaster EP) and actuators; Unity bridge; edge reference setup |
| [`ai/`](ai/) | `perception-framework`: capability-based perception, risk assessment and planning, with a DEVS simulator |
| [`visualization/`](visualization/) | `viz-debugger` operator console (including the drone SAR views), console contracts, speech and generation experiments |
| [`drone/`](drone/) | PX4 synthetic aperture radar (SAR) passes, RTK relay, flight data, radar integration |
| [`camera360/`](camera360/) | Insta360 anchor camera: panorama capture, obstacle detection on the ground plane, UDP feed to Unity |
| [`osmocam/`](osmocam/) | DJI Osmo camera as a wireless MJPEG source (fork of an MIT project) |
| [`deploy/`](deploy/) | Central and edge Compose stacks, observability configuration, database initialization, operations scripts |
| [`docs/`](docs/) | Images used in this README |

## Installing

The central server needs only Docker:

```
git clone -b main https://github.com/khw18033/hbnu-capstone-physical.git
cd hbnu-capstone-physical/deploy
./scripts/init-env.sh
docker compose up -d --build --wait
```

`init-env.sh` writes `deploy/.env` with generated passwords and tokens. That
file holds every secret and is not committed. The first start builds the
backend image and takes three to five minutes.

The central stack runs on x86-64 and on 64-bit ARM (arm64/aarch64) hosts.
Every pinned third-party image in `deploy/docker-compose.yml` has an arm64
variant, so Docker pulls the right one. Building from source on arm64 works
the same way; the backend dependencies install from prebuilt wheels.

On Windows, run the scripts from Git Bash or WSL2. In Git Bash, run
`export MSYS_NO_PATHCONV=1` first: otherwise Git Bash rewrites container
paths in documented commands such as `docker compose exec ... /opt/...` and
`promtool check config /etc/prometheus/...` into Windows paths.

`COMPOSE_PROJECT_NAME` in `deploy/.env` (default `mk2`) prefixes the volume
names (`mk2_mysql_data`, ...). If volumes from an earlier deployment remain on
the same host, a new deployment reuses them together with their old database
passwords; `init-env.sh` prints a warning when it finds them.

## Dependencies

Central server:

- Docker Engine with Compose v2.24 or later
- 4 CPU cores and 8 GB RAM minimum; 8 cores, 16 GB and 200 GB of SSD are
  recommended for continuous use
- Pinned images: Apache Kafka 4.1.0, Eclipse Mosquitto 2.0.22, MySQL 8.4,
  TimescaleDB 2.30.0 (PostgreSQL 16), OpenTelemetry Collector Contrib
  0.150.1, Prometheus 3.9.1, Grafana 12.2.0, Loki 3.5.5, Tempo 2.8.2

Parts, needed only to develop or run them outside the containers:

- Python 3.10 or later (`ai/perception-framework`, `drone/`)
- Node.js 22 (`visualization/viz-debugger`)
- Raspberry Pi OS with Python 3 for the device nodes; the Go1 node also
  needs the Unitree Legged SDK, which is not distributed here
- A CUDA GPU for the camera360 vision server (`requirements-vision.txt`)

End-to-end test (`deploy/scripts/e2e-sim.sh`):

- pulls the `python:3.12-slim` image
- installs the node libraries with pip inside that container, so it needs
  internet access unless `MK2_WHEELHOUSE=<wheel directory>` points at a
  local wheelhouse (`wheels/e2e` from `bundle-offline.sh`)

## Quick Start

After `docker compose up`, run the checks from `deploy/`:

```
./scripts/seed-demo.sh       # optional: declare two demo zones and devices
./scripts/healthcheck.sh     # 35 checks
./scripts/e2e-sim.sh         # 10 checks, needs internet for pip unless MK2_WHEELHOUSE is set
```

`healthcheck.sh` checks that the services are running, that a test message
passes from MQTT through Kafka into TimescaleDB and MySQL, that metrics,
logs and traces reach their stores, and that the application database
account cannot modify audit and mission records. It prints
`결과: 통과 35 · 실패 0` (35 passed, 0 failed) on success.

The operations scripts print their progress and results in Korean. Each
check line starts with ✅ (pass) or ❌ (fail), and a complete run of
`healthcheck.sh` or `e2e-sim.sh` ends with `결과: 통과 N · 실패 M`
("result: N passed · M failed"). The run succeeded only when M is 0; the
script then exits with status 0, otherwise non-zero.

Send test data and look at it:

```
docker compose exec be-ingest python tests/publisher.py --host mosquitto --count 10
```

Grafana listens on <http://127.0.0.1:7862> (port: `MK2_PORT_GRAFANA` in
`deploy/.env`). Log in with `GRAFANA_ADMIN_USER` (default `admin`) and
`GRAFANA_ADMIN_PASSWORD` (generated by `init-env.sh`) from `deploy/.env`.
Open the **MK2 Backend Overview** dashboard.

To watch live state in the operator console:

```
cd visualization/viz-debugger
npm ci
npm run dev
```

In the console's connection manager, set the gateway to
`ws://127.0.0.1:8765/state?token=<MK2_WS_TOKEN>` and the zone to `zoneA`.

### End-to-end test

`e2e-sim.sh` starts `hardware/pi/sensor/sensor_node.py`, unchanged, in a
`python:3.12-slim` container attached to the central stack. Only the sensor
input is simulated: the node's built-in water-level model and its rain
switch. The script subscribes to `/state` with the same message the console
sends and checks that:

- periodic reports arrive;
- turning the rain switch on produces a `threshold_exceeded` event and a
  switch to the 1 Hz event mode, and turning it off produces
  `threshold_cleared` and a return to normal mode;
- TimescaleDB holds at least as many rows as the console received, including
  both events, and MySQL registers the device;
- the node's own metrics reach Prometheus.

On the 2026-10-27 run the median delay from publish to console was 9 ms. The
test does not cover physical sensors, the command path from console to
device, or video.

## Ports

The central stack binds device-facing ports to `MK2_EDGE_BIND` and operator
ports to `MK2_ADMIN_BIND`; both default to `127.0.0.1`.

| Port | Service | Used by |
|------|---------|---------|
| 1883, 9001 | Mosquitto (MQTT, MQTT over WebSocket) | devices, edge nodes, browser tools |
| 4316, 4317, 4318 | OpenTelemetry Collector (OTLP gRPC on 4316 and 4317, HTTP on 4318) | backend, device nodes, AI, edge collectors, browsers |
| 8765 | WebSocket gateway `/state`, `/media` | operator consoles (token) |
| 8766 | WebSocket gateway `/ingest` | edge video senders (token) |
| 8767 | Capture upload `PUT /capture` | robots (token) |
| 9095 | Kafka edge listener (`MK2_KAFKA_EDGE_BIND`, unused in 1.0) | future edge Kafka bridges |
| 9092 | Kafka internal listener (always `127.0.0.1`) | host processes on the server (pytest) |
| 7858, 7859 | MySQL, TimescaleDB | operators |
| 7861, 7862 | Prometheus, Grafana | operators |
| 3100, 3200 | Loki, Tempo | operators |

## Security

The platform currently assumes that every client is inside a trusted private
network or tunnel. MQTT accepts anonymous clients, OTLP and Kafka are
plaintext, and access is limited by the bind addresses above and by tokens on
the gateway and capture endpoints. Do not expose these ports to the
internet. Authentication, RBAC and TLS are on the 1.x roadmap.

## Gallery

#### Digital twin

*The same Go1 route in both twins of the lab. Left: Unity — the Go1 drives itself from the left corridor, around the central desks, to the goal at the lower right (yellow: planned path, green: camera field of view). Right: Gazebo — Nav2 drives the Go1 model from the same start to the same goal (green: path driven, about 4x speed).*

<a href="docs/assets/g-unity-go1.gif"><img src="docs/assets/g-unity-go1.gif" width="49%"></a> <a href="docs/assets/g-gazebo-go1.gif"><img src="docs/assets/g-gazebo-go1.gif" width="49%"></a>

<a href="docs/assets/readme-unity-twin.jpg"><img src="docs/assets/g-unity-twin.jpg" width="49%"></a> <a href="docs/assets/readme-unity-path.jpg"><img src="docs/assets/g-unity-path.jpg" width="49%"></a>

#### Real Go1

*The real Go1 walking through the lab with the digital twin running on the tablet on its back: the map view with the planned route on the left, the robot's view in the twin on the right (4.5x speed).*

<a href="docs/assets/g-real-go1.gif"><img src="docs/assets/g-real-go1.gif" width="66%"></a>

#### Object detection

*YOLO-World on a 360-degree photo: the view turns through the room and each view is detected (`camera360/anchor360_live.py`).*

<a href="docs/assets/g-detect-sweep.gif"><img src="docs/assets/g-detect-sweep.gif" width="32%"></a> <a href="docs/assets/g-detect.jpg"><img src="docs/assets/g-detect.jpg" width="49%"></a>

#### Operator console

*Robots, cameras and the twin screen in one console (`visualization/viz-debugger`).*

<a href="docs/assets/readme-console.jpg"><img src="docs/assets/readme-console.jpg" width="49%"></a> <a href="docs/assets/readme-console-devices.jpg"><img src="docs/assets/readme-console-devices.jpg" width="49%"></a>

#### Observability

*The MK2 dashboard (`deploy/server/grafana/dashboards/`) on the bundled Grafana.*

[![](docs/assets/readme-grafana.jpg)](docs/assets/readme-grafana.jpg)

#### Drone SAR

*Synthetic aperture radar passes from the drone, compared and focused in the console.*

<a href="drone/screenshots/31_SAR_%ED%8C%A8%EC%8A%A4%EB%B9%84%EA%B5%90.png"><img src="docs/assets/g-sar-compare.jpg" width="49%"></a> <a href="drone/screenshots/13_SAR%EC%98%81%EC%83%81_3_RTK%EC%98%A4%EC%B0%A82cm_%EC%9E%90%EB%8F%99%EC%B4%88%EC%A0%90.png"><img src="docs/assets/g-sar-image.jpg" width="49%"></a>

## License

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

Maintainers: @daegyu10 (backend, camera360), @choBottle (hardware,
deployment), @JNY03 (AI), @khw18033 (visualization, osmocam), jhjeong (drone)

License: MIT. The full license text is in [LICENSE](LICENSE). Bundled
third-party components keep their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
