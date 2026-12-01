# Physical-Project-mk2: 하드웨어

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md)

[저장소 구성](#저장소-구성) • [메시지 경로](#메시지-경로) • [설치](#설치) • [360° 앵커 카메라와 Unity 트윈](#360-앵커-카메라와-unity-트윈) • [엣지 참조 구현](#엣지-참조-구현) • [저장소에 없는 것](#저장소에-없는-것)

## 소개

로봇, 센서, 액추에이터에 붙는 **라즈베리파이 말단 노드**와, 그 둘레의 **360° 앵커 카메라, Unity 디지털 트윈 연동,
엣지 참조 구현** 코드다. 말단 노드는 상태를 MQTT 로 올리고, 물리 명령 규약(MQTT 5 + Protobuf)으로 명령을 받는다.

```
┌─ 말단 (Raspberry Pi) ─────────────────────────┐          ┌─ 엣지 · 관제 ───────────────┐
│ systemd — 안전 루프, 항상 상주                  │  state   │ Mosquitto (MQTT 5)           │
│   robot-node    로봇 온보드 (Go1 · EP)          │ status ─►│ 가용성 판정 · 관측 수집       │
│   sensor-node   센서 (수위)                     │heartbeat │ 관제 웹 · 데이터 스트림       │
│   actuator-node 액추에이터 (수문 · 차수벽 · 펌프) │◄─ 명령 ──│ (terminal/<id>/downlink)     │
│ 카메라 · 트윈 중계 — 영상 송출, Unity 브리지     │─ 영상 ──►│ Unity 디지털 트윈             │
│ k3s agent — 증강 분석 워크로드(선택)             │          │                              │
└────────────────────────────────────────────────┘          └──────────────────────────────┘
```

안전 루프(계측, 임계 판정, 주기 전환, 두절 버퍼링)는 systemd 로 상주시키고, 증강 기능만 k3s 로 배포한다.
k3s agent 는 제어평면에 못 붙으면 컨테이너를 띄우지 못하므로, 안전 루프를 거기 넣으면 그 실패를 물려받는다.

## 저장소 구성

| 경로 | 내용 |
|------|------|
| [`pi/common/`](pi/common/) | 세 노드가 상속하는 공통 코어: 생애주기(`node.py`), 설정(`config.py`, `HW_*` 환경변수), 메시지 봉투(`schema.py`), 두절 버퍼(`spool.py`), 물리 명령 서버(`physical_command.py`), 자기 관측 metric, trace(`otel_*.py`) |
| [`pi/robot/`](pi/robot/) | 로봇 온보드 노드와 로봇별 링크, 카메라, 중계 (아래 표) |
| [`pi/sensor/`](pi/sensor/), [`pi/actuator/`](pi/actuator/) | 센서 노드, 액추에이터 제어노드(4단계 진행, 안전 잠금) |
| [`pi/deploy/`](pi/deploy/) | systemd 유닛과 타이머, 현장 설정 견본(`*.env.example`), udev 규칙, 로봇 자동 선택, k8s 매니페스트, docker-compose |
| [`pi/bench/`](pi/bench/) | 시험과 진단 도구: 카메라 뷰어, 명령 송신기, ACK 시뮬레이터, 주기 실측, OTLP 수신단, 인코딩 벤치 |
| [`pi/augment/`](pi/augment/) | k3s 로 배포하는 증강 분석 워크로드(Dockerfile 포함) |
| [`pi/edge/monitor.py`](pi/edge/monitor.py) | 구역 내 노드의 오프라인 판정, 상태 관찰(엣지 대행) |
| [`pi/pi_base_setup.sh`](pi/pi_base_setup.sh) | 말단 프로비저닝(멱등). `--role sensor \| robot \| actuator` |
| [`schema/physical_command.proto`](schema/physical_command.proto) | **물리 명령 규약** 정본. `pi/common/physical_command_pb2.py` 와 같은 디스크립터 |
| [`anchor360/local/`](anchor360/local/) | 360° 앵커 카메라 → 장애물, 로봇 마커 검출 → Unity 파이프라인(PC 한 대 판)과 Unity 수신 스크립트, 보정 파일 |
| [`unity-twin/`](unity-twin/) | Unity 디지털 트윈 쪽 소스(경로 계획, 국소 제어, 실험 러너, 맵 생성 에디터 도구)와 평가 스크립트 |
| [`edge/`](edge/) | 엣지 참조 구현: 가용성 판정기 `availability.py`, H.264 RTP 수신단 `media_gateway.py`, 로컬 검증 `test_edge.py` |
| [`k3s/`](k3s/) | K3s 편입, 복구 정보 |
| [`HW-interface/`](HW-interface/) | 물리 명령 규약을 말단 노드에 맞춘 조율 정리 |

#### `pi/robot/`

| 파일 | 하는 일 |
|------|---------|
| `robot_node.py` | 로봇 온보드 노드. 공통 코어를 상속해 상태 수집, 보고, 임무 처리를 한다. 링크는 `HW_CONTROLLER_LINK` 로 고른다 |
| `go1_link.py`, `ep_link.py` | **Unitree Go1**, **DJI RoboMaster EP** 링크(`ControllerLink` 구현). Go1 링크는 내부 MQTT 를 구독만 한다 |
| `go1_sdk_pc.cpp` | Go1 텔레옵 + 경로 추종(Unity 경로, 자율주행, 임무), 파이 상주 |
| `hw_highcmd.cpp`, `hw_highcmd_daemon.cpp`, `sdk_control.py` | Go1 HighCmd 송신(단발, 500 Hz 스트리밍, 무입력 0.4초면 정지)과 구동 브리지 온디맨드 기동 |
| `go1_mission.py` | 규약 명령 `scan_mission`(문 탐색)을 `go1_sdk_pc` 에 넘기는 임무 클라이언트 |
| `go1_camera.py`, `frame_ring.py`, `go1_relay.py` | Go1 어안 카메라의 H.264 를 그대로 받고, 원하는 순간의 한 장을 꺼내고, 무변환 RTP 로 엣지에 보낸다 |
| `ep_camera.py` | EP 카메라 H.264 를 디코드 없이 WebSocket 으로 관제 웹에 중계 |
| `media.py` | 온디맨드 영상 송출(JPEG/RTP over UDP) |
| `detect_bridge.py`, `detect_sink.py` | 스캔 임무 중 방향마다 사진 한 장을 객체 탐지 쪽으로 보낸다 |
| `go1_front_upload.py`, `go1_detect_forward.py` | Go1 정면 영상을 인지 서버에 올리고, 탐지 결과를 Unity 트윈의 장애물 포트로 넘긴다 |
| `unity_bridge.py`, `twin_relay_out.py`, `robot_state_relay.py` | Unity 가 계산한 경로, 텔레옵을 로봇으로, 로봇 상태를 (어느 파이가 전달했는지 찍어) Unity 로 |
| `viz_nav_feed.py` | 「문 앞까지 자율주행」에서 받은 것을 관제 웹으로 중계 |
| `virtual_robot_feeder.py`, `path_probe.py`, `tools/coord_contract_check.py` | 실물 없이 트윈 경로 검증, 경로 수신 확인, 좌표 규약 전 구간 재현 |
| `capture_upload.py` | 촬영 세션을 서버가 받는 꼴(매니페스트 + `tar.gz` PUT)로 올린다 |
| `go1_face_light_bridge.cpp` | Go1 헤드 보드에 상주하는 얼굴 라이트 브리지 |

## 메시지 경로

**상태(업무 데이터):** `{zone}/{type}/{entity}/{channel}` (예: `zoneA/robot/go1-001/state`)

| 채널 | QoS | retained | 내용 |
|------|-----|----------|------|
| `status` | 1 | ○ | birth, 10초 요약, rebirth, shutdown, death(LWT) |
| `heartbeat` | 0 | | 5초. 로봇은 임무 중에는 멈춘다 |
| `state` | 센서, 액추에이터 1 / 로봇 0 | | 계측, 로봇 상태(임무 20 Hz / 대기 5초), 액추에이터 상태 |

**명령:** 물리 명령 규약(`schema/physical_command.proto`). 페이로드는 `PhysicalCommandEnvelope` 직렬화 바이트, QoS 1.

| 토픽 | 방향 | 봉투 종류 |
|------|------|-----------|
| `terminal/<device-id>/downlink` | 상위 → 장치 | `command`, `cancel_request` |
| `terminal/<device-id>/uplink` | 장치 → 상위 | `acceptance`, `status`, `result`, `cancel_response`, `capability` |

토픽에는 방향만 담고, 메시지 종류는 봉투가 정한다. 생사는 MQTT LWT 로 다룬다.

## 설치

라즈베리파이에서 설치하고 실행한다.

```bash
# 1) 프로비저닝 (멱등). 역할에 따라 설치할 서비스가 갈린다
cd pi && ./pi_base_setup.sh --entity go1-001 --node <파이 이름> --zone zoneA --role robot --broker <엣지 주소>

# 2) 현장 설정. 견본을 복사해 값만 채운다 (코드는 고치지 않는다)
sudo cp deploy/hw-robot.env.example /etc/hw-robot.env      # Go1 (EP 는 hw-robot-ep.env.example)

# 3) 서비스 기동
sudo systemctl enable --now robot-node
journalctl -u robot-node -f
```

설정은 `/etc/hw-node.env`(공통) → 역할별 파일(`/etc/hw-robot.env` 등) 순으로 읽고, `HW_*` 환경변수로 바꾼다.
로봇 링크는 `HW_CONTROLLER_LINK`(`sim` 기본, `go1`, `ep`), 식별자는 `HW_ENTITY_ID` 로 준다. 센서 노드와 같은 id 를 쓰면 서로를 끊는다.

**Go1, EP 자동 선택:** `robot-autoselect.timer` 가 실제로 응답하는 로봇을 찾아 그 컨테이너를 띄운다. 둘 다 붙어 있으면 둘 다 띄운다.
설치 절차는 [`pi/deploy/robot-autoselect.sh`](pi/deploy/robot-autoselect.sh) 머리말에 있다.

#### systemd 유닛 (`pi/deploy/`)

| 유닛 | 하는 일 |
|------|---------|
| `robot-node`, `sensor-node`, `actuator-node` | 말단 노드 셋 |
| `go1-sdk` | Go1 SDK PC 브리지(Unity, 자율주행, 텔레옵, 임무) |
| `robot-relay` | 로봇 상태에 파이 식별을 찍어 Unity, 서버로 |
| `detect-bridge` | 스캔 촬영 → 객체 탐지 송신 |
| `go1-front-upload`, `go1-detect-forward` | Go1 정면 영상 업로드, 탐지 결과를 Unity 트윈으로 |
| `go1-camview`, `pi-camview` | 카메라 뷰어(Go1, 파이 카메라 모듈) |
| `go1-watchdog`(+timer) | 5분마다 Go1 카메라 멈춤 감시 |
| `viz-nav-feed` | 자율주행 관제 웹 중계 |
| `ack-sim` | 관제 웹 시험용 ACK 시뮬레이터 |
| `robot-autoselect`(+timer) | 붙어 있는 로봇에 컨테이너 맞추기 |

#### 명령 보내 보기

```bash
cd pi
python3 -m bench.send_physical_command --help      # 규약 봉투로 명령 하나를 보낸다
python3 -m bench.physical_command_test             # 규약 왕복 시험
```

## 360° 앵커 카메라와 Unity 트윈

- **[`anchor360/local/`](anchor360/local/):** Insta360 Pro2 영상에서 장애물과 로봇 등의 ArUco 마커를 찾아 Unity 가상 공간에 놓는다.
  카메라 자세 자동 맞춤(`anchor360_pose.py`), 데이터 스트림의 Go1 정면 탐지 결과 받기(`datastream_front_reader.py`),
  Go1 정면 근접 경고(`go1_front_guard.py`)가 함께 있다. Unity 쪽 수신 스크립트와 장소별 보정 파일은 `anchor360/local/unity/`.
  실행 순서는 [`anchor360/local/README.md`](anchor360/local/README.md).
- **[`unity-twin/`](unity-twin/):** Unity 프로젝트 전체가 아니라 바꾸거나 새로 만든 소스, 에디터 도구만 있다(씬, 모형, NavMesh 는 에디터 스크립트로 다시 만든다).
  D* Lite 경로 계획, DWA 국소 제어, 경로 선제 갱신, 사람 탐지 표시, 발표장, 쇼핑몰 맵 생성, 가상 실험, 실주행 러너.
  자세한 것은 [`unity-twin/README.md`](unity-twin/README.md).

## 엣지 참조 구현

[`edge/`](edge/) 는 브로커도 실물도 없이 판정, 수신 규칙을 시험할 수 있다.

```bash
cd edge
python3 test_edge.py                 # 가용성 판정, RTP 수신 규칙 로컬 검증
python3 -m availability --help       # 장치별 online, offline_planned, offline_fault, stale 판정, /metrics
python3 media_gateway.py --help      # H.264 RTP(RFC 6184) 수신단
```

## 저장소에 없는 것

| 무엇 | 까닭 |
|------|------|
| Unitree Legged SDK | 배포 대상이 아니다. Go1 C++ 코드(`go1_sdk_pc.cpp`, `hw_highcmd*.cpp`)를 빌드할 때 따로 받는다 |
| `/etc/hw-*.env` | 기기마다 다른 현장 설정. `pi/deploy/*.env.example` 에서 만든다 |
| Unity 씬, 모형, NavMesh | 용량, 라이선스. `unity-twin/` 의 에디터 스크립트로 다시 만든다 |

## 라이선스

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

메인테이너: @choBottle (하드웨어)

라이선스: MIT. 전문은 [LICENSE](LICENSE).
