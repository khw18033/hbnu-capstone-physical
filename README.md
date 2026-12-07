# Physical-Project-mk2: Robot FMS

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[한국어](README.ko.md)

[Installing](#installing) • [Quick Start](#quick-start) • [Using the console](#using-the-console) • [Feature reference](#feature-reference) • [Built-in missions](#built-in-missions) • [Connecting the other parts](#connecting-the-other-parts) • [Troubleshooting](#troubleshooting) • [Ports](#ports) • [Security](#security) • [Gallery](#gallery)

[![Robot FMS](docs/assets/readme-hero.jpg)](docs/assets/readme-hero.jpg)
## Introduction

Robot FMS is the operator console of Physical-Project-mk2. An operator says
or types what a robot or drone should do, checks the plan, approves it, starts
it and follows it on one screen. A mission is laid out as milestones and a
task graph, and device state, commands, video and detection results are
attached to the nodes of that graph, so the hierarchy and the timeline of a
run are visible together. Every run is recorded and can be replayed on the
same screen.

Nothing moves before a person approves. A sentence becomes a proposed plan;
the plan becomes commands only after "승인" (approve) and "▶ 임무 시작"
(start). Steps that need human judgement during a run stop and wait for a
button.

The console works without devices. A mock gateway publishes data, and every
place that waits for data from another part shows a "연결 예정" (to be
connected) card that says what is missing and who sends it.

```
Speech / text ──► STT (:8801) ──► script match or AI generation (gen-lab :8802) ──► proposed plan
                                                                                       │ approve, start
Robots (MQTT 5 + Protobuf) ◄─── commands ◄─── operator console (browser :5174) ◄───────┘
Robots, drones, cameras ───► state, video ───►   ├ milestones, task graph, view nodes
Data stream (:10001+) ──► detection video ───►   ├ device windows, manual control
                                                 └ mission records ──► history server (:8850)
```

## Features

- **Missions from a sentence.** Record speech (faster-whisper) or type a
  sentence. It is matched to a built-in mission by keywords, or a local LLM
  (llama.cpp) generates a new mission with milestones, tasks and action items.
  A short movement sentence such as "1m 전진 후 오른쪽 90도 회전" (forward 1 m,
  then turn right 90°) is read by rules into steps. The recognized text can be
  corrected; the original and the correction are both kept.
- **Approve, then run.** The plan appears as a proposal card with its
  evidence. Approve or reject it with a reason, then start it. Stop, pause,
  restart from the beginning and reset are on the top bar.
- **Node canvas.** Milestones open into a task graph whose nodes are coloured
  by state. Double-click a node for its action items: the commands sent to the
  device and the answers, the evaluation and the evidence. A failed node can
  be fixed and re-run.
- **View nodes.** Sixteen kinds of cards (video, inference video, detection
  log, metrics, control, device and risk, robot, virtual map, SAR, drone
  dashboard and others) are placed next to a task. A card linked to a task
  shows that task's device and time span.
- **Real devices.** Unitree Go1, DJI RoboMaster EP, a robot arm, a PX4 drone,
  fixed cameras and a 3D virtual environment. Each device has a window with
  its state, cameras and keyboard control. Dragging a device card onto a
  milestone makes it the device that runs the mission.
- **Object detection.** Inference video from the data stream is shown per
  device, with model choice, a detection area and re-identification. A
  detection status board shows which model runs on which port and device. A
  scan turns a robot 45° at a time, finds the target and drives it there.
- **Drone.** Follow a drone on a dashboard and a satellite map, run preset
  flights on the drone's Pi after a dry run and edit composite move missions
  step by step. A radar (SAR) capture flight is one of the drone missions.
- **Mission history and replay.** Every started run is written as it goes.
  Replay puts the whole screen back to any moment with a slider. Runs can be
  stored on a history server and opened from another PC.
- **Korean and English.** The whole screen switches language at once.

## Repository layout

| Path | Contents |
|------|----------|
| [`viz-debugger/`](viz-debugger/) | The console: screen (`src/`), gateway (`gateway/`), built-in missions (`scenarios/`), checks and tools (`scripts/`), STT service (`stt/`), drone-side code (`drone/`) |
| [`web-dashboard/`](web-dashboard/) | Data layer baseline and mock gateway. The console reads its mock gateway and device registry (`mock-gateway/registry.json`) |
| [`gen-lab/`](gen-lab/) | Mission generation service (llama.cpp) and the scoring gold set (`goldset/`) |
| [`stt-lab/`](stt-lab/) | Harness that compares STT engines and models on the same audio |
| [`contracts/`](contracts/) | JSON Schemas shared with the other parts, examples and validators |
| [`places/`](places/), [`equipment/`](equipment/) | Place contract (coordinates and meaning) and the equipment list |
| [`door_example/`](door_example/) | Example detection runs (door, pedestal) used by the screen |
| `viz-dev.exe`, `gen-lab-server.exe` | Windows launchers (source in `viz-debugger/scripts/launcher/`) |

## Installing

```
git clone -b Robot-FMS https://github.com/khw18033/hbnu-capstone-physical.git
cd hbnu-capstone-physical/viz-debugger
npm install
```

On Windows, `viz-dev.exe` at the top of the repository does the rest: it
creates the two Python environments, installs their packages, downloads
llama.cpp (a CUDA build when there is a GPU) and, if `gen-lab/models/` is
empty, Qwen3 4B (2.5 GB). It skips what is already there.

Speech recognition and mission generation are optional and need Python. To
set them up by hand:

```
cd viz-debugger/stt
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

cd ../../gen-lab
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The folders must be exactly `viz-debugger/stt/.venv` and `gen-lab/.venv`;
`npm run dev` looks only there. Without `llama-server` and weights in
`gen-lab/vendor/` and `gen-lab/models/`, generation runs as a stub; the steps
are in [`gen-lab/README.md`](gen-lab/README.md). The STT model
(`large-v3-turbo`, about 1.5 GB) is downloaded on the first recognition.

## Dependencies

- Node.js 22.18 or later (24 recommended). The gateway runs `.ts` files directly
- Chrome or Edge
- Optional: Python 3.10 or later, 64-bit, for STT and generation; the
  Microsoft Visual C++ Redistributable (2015–2022, x64) for the STT engine
- Optional: an NVIDIA GPU. Without one, STT runs on the CPU and generation uses the CPU build
- Devices on the same Tailscale network as the console

## Quick Start

```
cd viz-debugger
npm run dev
```

Open <http://localhost:5174>. `npm run dev` starts the gateway (8790), the
screen (5174), STT (8801) and generation (8802); the last two start only when
their Python environment exists, and the rest runs without them.

1. Open "⇄ 연결 관리" (connections), enter the robot broker address and press "확인" (check).
2. In the speech panel, open "예시 문장" (example sentences) and pick one, or
   type a sentence under "문장을 직접 넣기" and press "직접 입력으로 요청".
3. Read the proposal card and press "승인" (approve), then "▶ 임무 시작" (start).
4. Click a milestone to follow the task graph; double-click a node for its commands.
5. Open "◷ 임무 이력" (mission history) and press "다시보기" (replay) on the run.

Without devices, the built-in missions still run on the mock gateway.

## Using the console

The screen has two layers: the **first screen** (speech panel, proposal and
milestone cards, hardware panel, detection status board) and the **node
canvas** that opens from a milestone. Details open as overlays over the
screen; Esc, clicking outside or "닫기" (close) returns to the same place.
The UI is in Korean with an English switch on the top bar.

#### 1. Top bar

| Control | What it does |
|---------|--------------|
| Mission name | Back to the first screen |
| 한국어 / English | Switch the language |
| ? | Help for the current screen, or for the open node |
| ■ 정지 (stop) | End the mission and stop the devices. Approve again to run again |
| ⏸ 일시정지 (pause) | Stop but keep the progress |
| ▶ 임무 시작 / ▶ 재시작 | Start or restart the approved mission |
| Connection lamp | Summary of the checked connections; opens the connection manager |
| ◷ 임무 이력 | Mission history and replay |
| 알림 (notifications) | All notifications in one list, by source (robot, command, connection, generation, external AI) |
| ↻ 처음부터 | Run the same mission again from the start, without speaking and approving again |
| ↺ 초기화 | Clear everything (press twice). Device connections stay |
| ⇄ 연결 관리 | Connection manager |

The stop button is not a safety device: it is a network command and does not
arrive when the link is down. Keep a person with the device's physical stop
next to a moving device.

#### 2. Connections

<a href="docs/assets/readme-connections.jpg"><img src="docs/assets/readme-connections.jpg" width="66%"></a>

"⇄ 연결 관리" holds one row per target. Choose a preset or type an address,
press "확인" (check) or "적용" (apply), and read ✓ or ✕ on the status line.
Addresses are kept in the browser; "기본값 복원" restores the defaults.

| Target | What it is |
|--------|------------|
| 로봇 (MQTT 브로커) | Robot brokers: state, commands and answers (MQTT 5 + Protobuf) |
| 객체 탐지 추론 스트림 | Data stream server IP and one port per source; raw and per-model inference video |
| 카메라 | Fixed cameras, one row per camera; an image link per camera |
| 영상 소켓 | Second socket for robot camera video |
| 백엔드 WS 게이트웨이 | Live state, commands and registry |
| STT 서비스, 생성 서비스 | Speech recognition and mission generation |
| 자율주행 로봇 (pi1 중계), 장애물 탐지 영상 | Battery, heading and path events of a robot driven by Unity, and its obstacle detection video (receive only) |
| 가상 맵 (Unity, 2D 맵) | A Unity page for the virtual map node; empty means the built-in 2D map |
| 3D 가상환경 | The 3D digital twin page shown in the "3D 가상환경" node |
| SAR 영상, 3D 복원 | Image or file shown in the SAR and 3D reconstruction nodes |
| 드론 데이터 서버, 드론 지도 타일 | Flight position and raw radar data from the drone's Pi; satellite or map tiles (an offline tile server works) |
| 제어 노드 | Direct path to the edge control node |

#### 3. Making a mission

<a href="docs/assets/readme-mission-ai.jpg"><img src="docs/assets/readme-mission-ai.jpg" width="98%"></a>

In the speech panel on the left:

- **Speech:** "● 녹음" → speak → "■ 녹음 정지" → check and correct the text → "이 발화로 임무 생성 요청".
- **Text:** open "문장을 직접 넣기", type, "직접 입력으로 요청". Works without STT.
- **Examples:** "예시 문장" lists the sentences the built-in missions accept; clicking one fills the input.

The progress under "임무 생성 진행" shows which path was taken. A sentence
that matches a built-in mission gets the "대본" (script) badge and shows which
keywords matched; this is keyword matching, not an LLM. Otherwise the
generation service writes a new mission; its badge and timings are shown. If
nothing fits, the request is rejected instead of guessing. A movement
sentence (distance and turn) becomes a "정량 명령" (quantitative command)
with one step per movement.

#### 4. Approving and running

<a href="docs/assets/readme-mission-approve.jpg"><img src="docs/assets/readme-mission-approve.jpg" width="98%"></a>

1. Read the proposal card above the milestones. The evidence (and for a
   drone flight, wind, beam and battery budget) is shown open, before the
   decision. Press "승인", or "거부" with a reason.
2. After approval the card folds into one line: "✓ 승인됨", time and plan id.
3. Press "▶ 임무 시작" on the top bar.

During a run, buttons such as "확인" or "이동 전 승인 필요" (approval before
moving) appear where a person must decide, for example before the second
device moves in a two-device mission. Press them after looking.

#### 5. Hardware panel and device windows

The hardware panel lists every connected device, whether or not a mission
uses it. Drag a card onto a milestone to assign it; the dragged device is the
one that receives the mission's commands. "전체 장치 확인" (all devices) opens
the video and state of every device in one window.

<a href="docs/assets/readme-all-devices.jpg"><img src="docs/assets/readme-all-devices.jpg" width="98%"></a>

Double-click a card for the device window:

| Tab | When | Contents |
|-----|------|----------|
| 상태 (state) | Always | Link, battery, last received, recent trends. "소식 없음" when state stops |
| 카메라 (camera) | Devices with a camera | Live camera and the "객체 탐지 추론" (inference) section |
| 수동 제어 (manual control) | Moving devices | Keyboard control |

<a href="docs/assets/readme-device-state.jpg"><img src="docs/assets/readme-device-state.jpg" width="98%"></a>

Robots that report it also show the robot mode (motion state, posture lock,
lying down). The robot arm has its own panel: keyboard control by steps or
continuous jog, step size or speed, and a path designer.

#### 6. Manual control

<a href="docs/assets/readme-manual.jpg"><img src="docs/assets/readme-manual.jpg" width="98%"></a>

1. Press "수동 제어 꺼짐: 켜기". "키를 받고 있습니다" (receiving keys) means it is ready.
2. Drive with the keys. Two layouts:

   | Move | WASD + QE | Arrows + ZX |
   |------|-----------|-------------|
   | Forward / back | W / S | ↑ / ↓ |
   | Left / right | A / D | ← / → |
   | Turn left / right | Q / E | Z / X |
   | Stop all | Space | Space |

3. Turn it off with "수동 제어 켜짐: 끄기" or "끄기" on the
   "{device} 수동 제어 활성화" card at the top right.

- Velocity mode moves while a key is held; step mode makes one step or turn per press.
- Keys, speeds and step sizes can be changed. Devices that support it offer
  "모의 실행" (dry run, nothing moves) and "실제 제어" (live), and extra
  actions such as posture changes.
- Keys are ignored while typing, while a mission drives the device, and with
  Ctrl or Alt. In velocity mode the device stops when all keys are released,
  the browser loses focus, the tab is hidden or the link drops.
- Two devices on the same keys move together; a warning is shown, not a block.
- Reloading turns manual control off. Layouts and speeds are kept.

#### 7. Object detection

<a href="docs/assets/readme-detect-board.jpg"><img src="docs/assets/readme-detect-board.jpg" width="33%"></a>

<a href="docs/assets/readme-detect-window.jpg"><img src="docs/assets/readme-detect-window.jpg" width="98%"></a>

- **Per device:** devices bound to a detection port carry "추론 {name}" and
  per-model "{model} n장/초, 지연" chips. In the camera tab, the inference
  section binds a port automatically ("자동 (주소가 같은 소스)", the source
  with the same address), or a port can be chosen. Pick the models to show,
  show the raw video beside it, read the per-model summary (detections, delay,
  inference time, frames per second), draw a detection area ("영역 지정") and
  pick an object to re-identify ("재식별 선택").
- **Detection status board** (first screen, lower right): one card per
  port with a state dot, the bound device, raw frame rate, model chips and a
  thumbnail. Double-click a card or a model chip for the detection window,
  whose side panel shows where the model runs ("실행 장치"), what it is
  looking for ("지정 탐지"), the CPU task that produces the stream
  ("만드는 작업", for streams such as tracking) and the change log.
- **Scan:** missions with a scan target turn the robot 45° at a time through
  eight angles, take the data stream's verdict, bearing and distance for each
  angle, compute the move and drive to the target. The robot turns to the next
  angle only after that angle's image arrives; if it does not, the page asks
  again on the spot and stops the run after 60 seconds without one. If the scan
  desk refuses to prepare (`no_vision`) or preparing runs late, the page asks
  again on its own.
- **Path planning:** change these in the action items of the "이동 경로 산출"
  (path planning) task before the move. A change re-plans the path, and the new
  path leaves only after you press "이 경로로 이동" (move along this path).
  - "정지 거리" (stop distance): how far in front of the target to stop.
  - "거리 보정" (distance correction): a and b in `real = a × measured + b`.
    Defaults are a 0.85, b 0. Enter a tape-measured distance (cm) in
    "실측으로 맞추기" (fit to real distance) to fit a to that run. It is kept in
    the browser across reloads.
  - "거리 무시하고 진행" (ignore distance and proceed): when the data stream
    marks the distance unreliable and no path is planned, a person overrides
    that verdict.
- **Inference video node** puts the same video next to a task on the canvas.

#### 8. Node canvas

<a href="docs/assets/readme-canvas.jpg"><img src="docs/assets/readme-canvas.jpg" width="98%"></a>

- "마일스톤 › …" goes back; "이 마일스톤 / 임무 전체" switches the scope;
  "◀ 이전 마일스톤 / 다음 마일스톤 ▶" moves between milestones.
- Node colours: 대기 (waiting), ▶ 진행 (running), ✓ 완료 (done), × 실패
  (failed), ↷ 건너뜀 (skipped), ◌ 평가 대기 (awaiting evaluation),
  미수행 (not executed), ↻ 재실행 (re-running). "↺" marks a loop back,
  "↵ 줄바꿈" a line wrap.
- Click a node to select it; double-click for the action item popup with the
  command log (sent → done), evaluation and evidence; drag to move it. Failed
  nodes can be fixed and re-run ("수정 후 재실행").
- View nodes: select a task (optional), press "+ name" in the palette. Linked
  cards show "◂ T-xx 에 연결됨" and that task's device and span; unlinked
  cards are global. ⤢ enlarges, and the layout is saved per milestone
  ("기본 구성으로 되돌리기" resets it).

| View node | Shows |
|-----------|-------|
| 영상, 추론 영상, 탐지 영상, 물체 탐지 이미지, 카메라 | Robot video, inference video, obstacle detection video, detection images, camera feed |
| 객체 탐지 로그, 판단 근거 | Detection results over time and the evidence behind decisions |
| 장치, 위험 / 제어 / 지표 / 로봇 | Device state and risk, command history, metrics, robot state |
| 가상 맵 | Unity page or the built-in 2D map, with abnormal points |
| 트윈 요약 맵 (twin summary map) | Digital twin minimap: the 360 camera at the origin, other cameras, robots, people, moving obstacles (moving objects as brown circles, objects that stopped as dashed circles), blind spots (targets), and the robot's route. The Data stream point map seen from above can be laid underneath ("실물 바탕"); orange hatching marks cells the twin calls obstacles while their points lie near the floor. The enlarged view can confirm or reject the map ("맵 확정") |
| SAR, SAR 패스 비행, 드론 상태판, RTK 상태 | SAR image, pass flight progress, drone dashboard (arming, mode, altitude, speed, heading, satellites, battery), RTK fix |

#### 9. Drone

The console plans, sends and watches drone missions; the flying is done by the
runner on the drone's Pi.

- **Watching:** the drone dashboard shows arming, mode, altitude, speed,
  heading, satellites and battery, and the flight is followed on a satellite
  map with RTK and RTCM state.
- **Preset flight:** runs the scripts on the drone's Pi as they are, after a
  dry run.
- **Composite move mission:** edited step by step and previewed in the drone
  frame.
- **Radar (SAR) capture:** one of the drone missions, with a step panel from
  checks to results.

Commands are sent only to a drone that declares them; otherwise the button
explains what is missing.

#### 10. Mission history and replay

<a href="docs/assets/readme-history.jpg"><img src="docs/assets/readme-history.jpg" width="98%"></a>

A run is recorded from "▶ 임무 시작" to its end: the mission, the progress,
commands and answers, detection results and images, and the robot's photos.
Without a history server, runs are written to `mission-history/` at the top
of the repository (one folder per date and run; not committed).

1. Open "◷ 임무 이력" and choose a run on the left.
2. Press "다시보기" (replay). Move through time with the slider and ◀◀ ◀ ▶;
   node states, logs and view nodes follow.
3. Press "다시보기 닫기" to leave. It also clears a running mission, so do not use it during a run.

Blind spot runs also record the twin summary map (grid, robot position,
people, moving obstacles, planned route) over time. In replay, the time bar and play button
(1, 5, 20, 60x) on the twin summary map show the map and the path travelled at
that time; clicking a time under "When this node ran" in node details moves the
map there.

Nothing is sent to devices during replay. With a history server address in
the band at the top of the history view, runs are stored on the server and
runs from other PCs are listed.

#### 11. Recording

<a href="docs/assets/readme-recording.jpg"><img src="docs/assets/readme-recording.jpg" width="98%"></a>

Press "녹화" (record) on a live video and choose "이 탭" (this tab) in Chrome.
The recording is cropped to the video and saved when stopped ("정지 mm:ss")
or when the window closes. A "녹화 중" card shows at the top right.

## Feature reference

| Feature | Where | Needs |
|---------|-------|-------|
| Speech recognition | Speech panel | STT service (`viz-debugger/stt/.venv`) |
| Built-in mission match | Speech panel | Nothing |
| AI mission generation | Speech panel | Generation service (`gen-lab/.venv`, llama.cpp, weights) |
| Quantitative movement command | Speech panel | Robot broker |
| Plan approval and run | Proposal card, top bar | A robot broker for real devices |
| Node canvas, view nodes | Node canvas | Nothing (mock data without devices) |
| Device window, manual control | Hardware panel | Robot broker |
| Robot arm control | Hardware panel | Robot arm node |
| Inference video, detection status board | Device window, first screen | Data stream ports |
| Scan to target | Built-in scan missions | Data stream (scan desk), robot |
| Blind spot patrol | The fixed camera blind spot mission | Data stream digital twin map (Redis 6380), robot |
| Autonomous driving relay | "문 앞까지 자율주행" mission | Robot relay, obstacle detection video |
| Drone flight (preset, composite move, SAR capture) | Drone panels | Drone broker, flight runner on the drone's Pi |
| Mission history, replay | ◷ 임무 이력 | `npm run dev` (local) or a history server |
| Recording | Live video | Chrome or Edge |

## Built-in missions

Each mission is a JSON file in [`viz-debugger/scenarios/`](viz-debugger/scenarios/)
with an English copy (`*.en.json`). The sentence is what to say or type.

| Mission | Sentence (Korean) | Notes |
|---------|-------------------|-------|
| 문 쪽으로 이동 (to the door) | 저기 문 쪽으로 가 | Scan detection on the data stream |
| 박스 앞까지 이동 (to the box) | 박스 앞까지 이동해 | Scan detection on the data stream |
| 고정 카메라 사각지대 탐지 (fixed camera blind spots) | 고정 카메라의 사각지대를 탐지해줘 | Digital twin map on the data stream. The robot moves only on floor the map has already seen and never enters a blind spot: it stops near it, turns toward it (front, then 30° left and right) and waits until the map fills, moving closer when that opens a nearer spot. A person or moving object on the route makes it stop, and if it does not move away the robot takes another route ("이동 장애물 미리 피하기" avoids them from planning on). Repeats until "End patrol" is pressed |
| 장치 하나를 @까지 이동 (one device to @) | 장치 하나를 @까지 이동시켜 | `@` is replaced by the target named in the sentence |
| 장치 두 대를 @까지 이동 (two devices to @) | 장치 두 가지를 @까지 이동시켜 | Second device moves after a person confirms |
| 장치 두 가지로 이상 탐지 (anomaly detection) | 장치 두 가지로 이상 탐지를 진행해 | |
| 문 앞까지 자율주행 (drive to the door) | 문 앞까지 자율주행 진행해 | Receives the autonomous driving relay; sends nothing |
| 503호에서 복도 엘리베이터 앞까지 | 503호에서 복도에 있는 엘리베이터 앞까지 이동해줘. | Script playback |
| 월류방어벽 자동 개폐 (flood wall) | 월류방어벽 자동 개폐 시스템을 가동해. | Script playback |
| 415호에서 503호로 (room 415 to 503) | 415호에서 503호로 이동해줘 | Script playback, the first demo mission |

Three older missions that use the earlier detection path stay in the folder.
Of these, only "박스 앞까지 이동" (move to the box) is listed as an example,
marked "옛 탐지기 (:8000)" (old detector). Its sentence is the same as the new
mission's, so the "탐지 방식" (detection mode) setting in connection management
decides which one matches. After adding a mission, restart `npm run dev` so the
gateway loads it.

## Connecting the other parts

| Branch | What the console receives | Where |
|--------|---------------------------|-------|
| `Hardware` | Robot state and command answers (MQTT), camera video | 로봇 (MQTT 브로커), 영상 소켓 |
| `Data_stream` | Video and detection per source (ports 10001+), scan desk `/scan/*`, detection model placement, digital twin map (Redis `twin_stream:twin`) | 객체 탐지 추론 스트림 |
| `Backend` | Mission history server (:8850) | History band in ◷ 임무 이력 |

Tools for working without them:

```
npm run history:mock     # fake history server
npm run history:check    # does a history server answer as specified
npm run history:push     # upload local mission-history/ to a server
npm run scan:mock        # fake scan desk
npm run twin:mock -- --person stand   # fake digital twin map (Redis 6390, a person stands on the route)
npm run twin:mock -- --drift --proposal-every 30   # with floor seen floating and a map confirm proposal every 30 s
npm run twin:mock -- --mover cart   # with a cart going back and forth and a box that stopped
```

Checks: `npm run typecheck`, `npm run build` and 143 `npm run verify:*`
scripts (listed in `viz-debugger/package.json`). Most of them include a
negative control that must fail when the check is disabled.

## Troubleshooting

| Symptom | Cause | What to do |
|---------|-------|------------|
| Top bar stays "연결 중" (connecting) | Gateway not running | Start `npm run dev`; the console prints the command to free ports 8790, 5174, 8801, 8802, 8803 |
| Hardware panel is empty | No device connection | Enter the broker address in ⇄ 연결 관리 and press "확인" |
| Approved but nothing moves | Not started | Press "▶ 임무 시작" |
| "STT 서비스에 닿지 않습니다" | STT not running | Create `viz-debugger/stt/.venv`; type sentences meanwhile |
| STT 503, "등록된 STT 엔진이 없다" | Engine failed to load | Run `python -c "import service; print(service.engines.load_errors())"` in `viz-debugger/stt` |
| `DLL load failed` | Visual C++ Redistributable missing | Install it, reopen the terminal |
| First recognition 500 with HuggingFace or connection | Model download failed | Record once where the internet works |
| "생성 서비스에 닿지 않습니다" | No `gen-lab/.venv` | Create it and restart `npm run dev` |
| Generation result says stub | No `llama-server` or weights | Read `why` at `http://127.0.0.1:8802/generate/health` |
| `llama-server` exits | Usually out of VRAM | Use the 4B model or set `GEN_LAB_NGL=20` |
| "{name} 에 결과가 오는 모델이 없습니다" | The port answers but no model runs | Start a detection feature on the data stream |
| "추론 포트 후보 n곳, 상세에서 고르세요" | Several ports match the device | Choose a port in the camera tab |
| "멈춤: prepare, no_vision" or "timeout" | The targeted detection results the scan desk uses are late or stopped. The first run after the vision process restarts is slow while it loads models | If it still stops after the page asks again, check that targeted detection runs for that device in the data stream |
| A scan stays at one angle | It is waiting for that angle's image; slow targeted detection makes this long | After 60 seconds without one it stops with "멈춤: mark, no_frame". Check the data stream's targeted detection speed |
| The robot stops at the wrong distance from the target | The camera's distance estimate is off | Change a and b in "거리 보정" under path planning, or use "실측으로 맞추기" |
| The blind spot mission stops at "Check the twin connection" | The digital twin map is not running, or the Redis address is wrong | Start the digital twin map in the launcher and check that the Redis field in connection settings points to port 6380 of the data stream server |
| The blind spot patrol never ends | It is a mission that repeats | "End patrol" in the "Watch the last detection times" node details, or stop |
| "No place from which the blind spot can be seen" | The 360 depth map marks far empty floor as obstacles, so the robot has little room to move | Turn on "Trust map obstacles less" in a blind spot node's details or in the enlarged twin summary map. Real obstacles are stopped by the robot's front camera, so use it only with front camera obstacle detection on |
| "맵 확정" stays at "Sent, waiting" | The twin runner reads commands only when it saves the map (every 2 minutes by default) and only after it has relocalized | Wait. After 3 minutes the screen says why. A confirm is refused if the map changed after the proposal |
| A key does nothing | Typing, a mission drives the device, or no broker | Click an empty area, stop the mission, or check the connection |
| No mission record | Not started from `npm run dev`, or not started | Use `npm run dev` and press "▶ 임무 시작" |
| Screen is tangled | | "↺ 초기화" twice; device connections stay |

## Ports

| Port | Service | Used by |
|------|---------|---------|
| 5174 | Console (Vite dev server) | browsers |
| 8790 | Gateway: mock data, device relays, mission record API | console |
| 8801 | STT service | console |
| 8802 | Generation service | console |
| 8803 | `llama-server` started by the generation service | generation service |

The console also connects out to the robot brokers (1883), the data stream
ports (10001+), the history server (8850) and the other addresses in the
connection manager.

## Security

The console assumes a trusted private network (Tailscale). The gateway binds
to `127.0.0.1` (`MOCK_HOST` changes it) and the screen to localhost; neither
has authentication. Do not expose them to the internet. Device commands are
sent only after approval and start, and only to devices that declare the
command; replay never sends anything. The stop button is not a safety device.

## Gallery

#### Scan evidence

*The action item popup of a scan task: the eight angles of the data stream scan (green: the two angles that found the box),
the heading before and after the turn, and the command log.*

<a href="docs/assets/readme-scan-evidence.jpg"><img src="docs/assets/readme-scan-evidence.jpg" width="66%"></a>

#### All devices, state

*"전체 장치 확인" on the state tab: the state cards and trends of every connected device in one window.*

<a href="docs/assets/readme-all-devices-state.jpg"><img src="docs/assets/readme-all-devices-state.jpg" width="98%"></a>

## License

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

Maintainer: @khw18033 (visualization)

License: MIT. The full license text is in [LICENSE](LICENSE). Model weights
(STT, generation) and llama.cpp are not committed; they are downloaded from
their original distributors and keep their own licenses.
