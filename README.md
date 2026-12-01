# Physical-Project-mk2: Hardware

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[한국어](README.ko.md)

[Repository layout](#repository-layout) • [Message paths](#message-paths) • [Installing](#installing) • [360° anchor camera and Unity twin](#360-anchor-camera-and-unity-twin) • [Edge reference implementation](#edge-reference-implementation) • [Not in this repository](#not-in-this-repository)

## Introduction

This is the code of the **Raspberry Pi end nodes** attached to robots, sensors
and actuators, and around them the **360° anchor camera, the Unity digital
twin integration and the edge reference implementation**. An end node
publishes its state over MQTT and receives commands through the physical
command protocol (MQTT 5 + Protobuf).

```
┌─ End node (Raspberry Pi) ─────────────────────┐          ┌─ Edge, console ─────────────┐
│ systemd: safety loop, always resident          │  state   │ Mosquitto (MQTT 5)           │
│   robot-node    robot onboard (Go1, EP)        │ status ─►│ availability, observability  │
│   sensor-node   sensor (water level)           │heartbeat │ console, data stream         │
│   actuator-node actuator (gate, wall, pump)    │◄ command │ (terminal/<id>/downlink)     │
│ camera, twin relay: video out, Unity bridge    │─ video ─►│ Unity digital twin           │
│ k3s agent: augmentation workloads (optional)   │          │                              │
└────────────────────────────────────────────────┘          └──────────────────────────────┘
```

The safety loop (measurement, threshold decisions, period switching,
buffering while disconnected) stays resident under systemd; only the
augmentation features are deployed with k3s. A k3s agent cannot start
containers when it cannot reach the control plane, so a safety loop placed
there would inherit that failure.

## Repository layout

| Path | Contents |
|------|----------|
| [`pi/common/`](pi/common/) | Common core inherited by the three nodes: lifecycle (`node.py`), settings (`config.py`, `HW_*` environment variables), message envelope (`schema.py`), disconnect buffer (`spool.py`), physical command server (`physical_command.py`), self-observation metrics and traces (`otel_*.py`) |
| [`pi/robot/`](pi/robot/) | Robot onboard node and the per-robot links, cameras and relays (table below) |
| [`pi/sensor/`](pi/sensor/), [`pi/actuator/`](pi/actuator/) | Sensor node; actuator control node (four-stage progress, safety lock) |
| [`pi/deploy/`](pi/deploy/) | systemd units and timers, site setting templates (`*.env.example`), udev rules, robot auto-select, k8s manifests, docker-compose |
| [`pi/bench/`](pi/bench/) | Test and diagnostic tools: camera viewer, command sender, ACK simulator, period measurement, OTLP receiver, encoding bench |
| [`pi/augment/`](pi/augment/) | Augmentation workloads deployed with k3s (Dockerfile included) |
| [`pi/edge/monitor.py`](pi/edge/monitor.py) | Offline decisions and state watching for the nodes in a zone (acting for the edge) |
| [`pi/pi_base_setup.sh`](pi/pi_base_setup.sh) | End node provisioning (idempotent). `--role sensor \| robot \| actuator` |
| [`schema/physical_command.proto`](schema/physical_command.proto) | The **physical command protocol** source. Same descriptor as `pi/common/physical_command_pb2.py` |
| [`anchor360/local/`](anchor360/local/) | 360° anchor camera → obstacle and robot marker detection → Unity pipeline (single-PC version), with the Unity receiving scripts and calibration files |
| [`unity-twin/`](unity-twin/) | Unity digital twin sources (path planning, local control, experiment runners, map generation editor tools) and evaluation scripts |
| [`edge/`](edge/) | Edge reference implementation: availability judge `availability.py`, H.264 RTP receiver `media_gateway.py`, local checks `test_edge.py` |
| [`k3s/`](k3s/) | K3s joining and recovery notes |
| [`HW-interface/`](HW-interface/) | Notes on fitting the physical command protocol to the end nodes |

#### `pi/robot/`

| File | What it does |
|------|--------------|
| `robot_node.py` | Robot onboard node. Inherits the common core and collects state, reports and handles missions. The link is chosen with `HW_CONTROLLER_LINK` |
| `go1_link.py`, `ep_link.py` | **Unitree Go1** and **DJI RoboMaster EP** links (`ControllerLink` implementations). The Go1 link only subscribes to the internal MQTT |
| `go1_sdk_pc.cpp` | Go1 teleoperation + path following (Unity path, autonomous driving, missions), resident on the Pi |
| `hw_highcmd.cpp`, `hw_highcmd_daemon.cpp`, `sdk_control.py` | Go1 HighCmd sending (single shot, 500 Hz streaming, stops after 0.4 s without input) and on-demand start of the drive bridge |
| `go1_mission.py` | Mission client that hands the protocol command `scan_mission` (door search) to `go1_sdk_pc` |
| `go1_camera.py`, `frame_ring.py`, `go1_relay.py` | Takes the Go1 fisheye camera's H.264 as it is, pulls out one frame at the wanted moment, and sends it to the edge as unconverted RTP |
| `ep_camera.py` | Relays the EP camera's H.264 to the console over WebSocket without decoding |
| `media.py` | On-demand video out (JPEG/RTP over UDP) |
| `detect_bridge.py`, `detect_sink.py` | Sends one photo per direction to object detection during a scan mission |
| `go1_front_upload.py`, `go1_detect_forward.py` | Uploads the Go1 front video to the perception server and forwards the detections to the Unity twin's obstacle port |
| `unity_bridge.py`, `twin_relay_out.py`, `robot_state_relay.py` | Unity's computed path and teleoperation to the robot; robot state to Unity (stamped with which Pi relayed it) |
| `viz_nav_feed.py` | Relays what "문 앞까지 자율주행" (autonomous driving to the door) receives to the console |
| `virtual_robot_feeder.py`, `path_probe.py`, `tools/coord_contract_check.py` | Twin path checks without hardware, path reception check, end-to-end replay of the coordinate convention |
| `capture_upload.py` | Uploads a capture session in the shape the server accepts (manifest + `tar.gz` PUT) |
| `go1_face_light_bridge.cpp` | Face light bridge resident on the Go1 head board |

## Message paths

**State (operational data):** `{zone}/{type}/{entity}/{channel}` (e.g. `zoneA/robot/go1-001/state`)

| Channel | QoS | retained | Contents |
|---------|-----|----------|----------|
| `status` | 1 | ○ | birth, 10 s summary, rebirth, shutdown, death (LWT) |
| `heartbeat` | 0 | | 5 s. Robots stop it during a mission |
| `state` | sensor, actuator 1 / robot 0 | | Measurements, robot state (20 Hz in a mission / 5 s idle), actuator state |

**Commands:** the physical command protocol (`schema/physical_command.proto`). The payload is a serialized `PhysicalCommandEnvelope`, QoS 1.

| Topic | Direction | Envelope kinds |
|-------|-----------|----------------|
| `terminal/<device-id>/downlink` | upstream → device | `command`, `cancel_request` |
| `terminal/<device-id>/uplink` | device → upstream | `acceptance`, `status`, `result`, `cancel_response`, `capability` |

The topic carries only the direction; the envelope decides the message kind. Liveness is handled with MQTT LWT.

## Installing

Installed and run on the Raspberry Pi.

```bash
# 1) Provisioning (idempotent). The services installed depend on the role
cd pi && ./pi_base_setup.sh --entity go1-001 --node <pi name> --zone zoneA --role robot --broker <edge address>

# 2) Site settings. Copy the template and fill in the values (do not change the code)
sudo cp deploy/hw-robot.env.example /etc/hw-robot.env      # Go1 (EP: hw-robot-ep.env.example)

# 3) Start the service
sudo systemctl enable --now robot-node
journalctl -u robot-node -f
```

Settings are read from `/etc/hw-node.env` (common), then the role file
(`/etc/hw-robot.env` and so on), and overridden with `HW_*` environment
variables. The robot link is set with `HW_CONTROLLER_LINK` (`sim` default,
`go1`, `ep`) and the identifier with `HW_ENTITY_ID`. Using the same id as a
sensor node makes them disconnect each other.

**Go1, EP auto-select:** `robot-autoselect.timer` finds the robot that
actually answers and starts its container. If both are attached, both are
started. The install steps are in the header of
[`pi/deploy/robot-autoselect.sh`](pi/deploy/robot-autoselect.sh).

#### systemd units (`pi/deploy/`)

| Unit | What it does |
|------|--------------|
| `robot-node`, `sensor-node`, `actuator-node` | The three end nodes |
| `go1-sdk` | Go1 SDK PC bridge (Unity, autonomous driving, teleoperation, missions) |
| `robot-relay` | Stamps robot state with the Pi's identity and sends it to Unity and the server |
| `detect-bridge` | Scan capture → object detection |
| `go1-front-upload`, `go1-detect-forward` | Go1 front video upload; detections to the Unity twin |
| `go1-camview`, `pi-camview` | Camera viewers (Go1, Pi camera module) |
| `go1-watchdog` (+timer) | Checks every 5 minutes whether the Go1 camera has frozen |
| `viz-nav-feed` | Autonomous driving relay to the console |
| `ack-sim` | ACK simulator for testing the console |
| `robot-autoselect` (+timer) | Matches containers to the attached robots |

#### Sending a command

```bash
cd pi
python3 -m bench.send_physical_command --help      # sends one command in a protocol envelope
python3 -m bench.physical_command_test             # protocol round-trip test
```

## 360° anchor camera and Unity twin

- **[`anchor360/local/`](anchor360/local/):** finds obstacles and the ArUco
  markers of robots and others in Insta360 Pro2 video and places them in the
  Unity virtual space. Automatic camera pose fitting (`anchor360_pose.py`),
  receiving the data stream's Go1 front detections
  (`datastream_front_reader.py`) and the Go1 front proximity warning
  (`go1_front_guard.py`) are included. The Unity receiving scripts and the
  per-site calibration files are in `anchor360/local/unity/`. The run order
  is in [`anchor360/local/README.md`](anchor360/local/README.md).
- **[`unity-twin/`](unity-twin/):** not the whole Unity project, only the
  changed or new sources and editor tools (scenes, models and NavMesh are
  rebuilt with editor scripts). D* Lite path planning, DWA local control,
  early path updates, person detection display, presentation hall and
  shopping mall map generation, virtual experiment and real driving runners.
  Details are in [`unity-twin/README.md`](unity-twin/README.md).

## Edge reference implementation

[`edge/`](edge/) tests the judging and receiving rules without a broker or
real devices.

```bash
cd edge
python3 test_edge.py                 # local check of availability judging and RTP receiving rules
python3 -m availability --help       # per-device online, offline_planned, offline_fault, stale; /metrics
python3 media_gateway.py --help      # H.264 RTP (RFC 6184) receiver
```

## Not in this repository

| What | Why |
|------|-----|
| Unitree Legged SDK | Not distributed here. Downloaded separately when building the Go1 C++ code (`go1_sdk_pc.cpp`, `hw_highcmd*.cpp`) |
| `/etc/hw-*.env` | Site settings that differ per device. Made from `pi/deploy/*.env.example` |
| Unity scenes, models, NavMesh | Size and licensing. Rebuilt with the editor scripts in `unity-twin/` |

## License

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

Maintainer: @choBottle (hardware)

License: MIT. The full license text is in [LICENSE](LICENSE).
