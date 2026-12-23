# Physical-Project-mk2: Data stream

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[한국어](README.ko.md)

[Installing](#installing) • [Quick Start](#quick-start) • [Using the launcher](#using-the-launcher) • [Feature reference](#feature-reference) • [Third-party sources](#third-party-sources) • [Extending](#extending) • [Troubleshooting](#troubleshooting) • [Ports](#ports) • [Security](#security) • [Gallery](#gallery)

[![Data stream](docs/assets/readme-hero.jpg)](docs/assets/readme-hero.jpg)

## Introduction

The data stream is the data part of Physical-Project-mk2. It receives video
and state from robots, drones, 360-degree cameras and Raspberry Pi cameras,
stores them, and runs vision models on the video. Everything it receives is
also published as Redis streams, which the operator console and the other
parts read as they are.

Vision work is not piled onto one machine. A resource orchestrator places
each task by the free resources of the GPU laptop and the Raspberry Pis, by
where the cameras are attached and by temperature. The Pi that owns a camera
runs the light detection first and only the heavy checks go to the GPU. The
Pi-side tasks are started through k3s.

The data stream is a framework. The models and algorithms behind detection,
depth, tracking, path suggestion and the 3D map are all third-party open
source; the data stream did not develop them
([Third-party sources](#third-party-sources)). What the data stream provides
is the frame around them: intake, storage, placement, execution and
extension. The performance of third-party models and features is not
guaranteed. The installer does not recommend models: for each feature it lists
the models that can fill it, with their licenses and original distributors,
and downloads only the models the user accepts, from those distributors.

```
Pis, drones, 360 camera ──► server_stream_multi_source.py ──► Redis streams (:6380) ──► vision (GPU laptop)
  (MJPEG, upload, MQTT)       one HTTP port per source (10001+)   camera_stream:<source>    results, overlays
                              └─► stored in stream_data/          state_stream:<source>         ▲
                                                                                                │
                Launcher (Windows, web) ──► resource orchestrator (ds_resources) ──► k3s ──► Pi device stages
```

## Features

- **Video and state intake.** Video (MJPEG, upload, H.264) and state (MQTT,
  HTTP) from robots, drones, 360 cameras and camera Pis are received per source,
  stored on disk and published as Redis streams. 360 panoramas are also cut into
  perspective views and published separately.
- **Work spread over many devices.** Features are split into device and
  server stages and placed by free resources, camera location and temperature.
  Features that do the same work run it once and share the result. When a
  device goes off, its work moves to another one. Pi-side work runs on k3s.
- **Vision with third-party models.** Object detection, open-vocabulary
  detection (find by name), target verification (several cues, with
  distance), river debris detection, depth estimation, tracking and
  re-identification. Each feature uses third-party models chosen from the
  registry (`vision/model_registry.yaml`).
- **An installer that asks what to install.** The Windows, WSL and Linux
  installers install the base features first, then ask which features and
  models to use, and say what else a feature needs (a GPU, a cluster). Models
  are downloaded from their original distributors after the user accepts the
  license.
- **External feature packs.** Third-party open source is added with one
  manifest, then checked, installed, tested and registered from the launcher.
  The check shows the license kind; which license to accept is the user's
  choice.
- **Path suggestion.** When an external feature pack (TwinLiteNet+,
  CityWalker) finds the drivable floor in a robot's camera image, the area is
  painted and the moves to follow it are written in the robot's common command
  protocol next to the image. Nothing is sent to the robot.
- **Digital twin map.** One fixed camera builds a 3D map of the room, shown
  live in its own window. A RealSense uses its own depth; a 360 camera uses a
  depth model (Depth Anything 3). As an experiment, feature matching (ALIKED,
  LightGlue) aligns a robot's camera images to the map and shows the robot's
  position and path on it; matched robot images also add points to the map.
  The map keeps a background layer and a moving layer: people and robots are
  kept out of the background, things that start to move become moving objects,
  and moved furniture is reported as a change. Blind spots are shown as the
  expected position error, and Wi-Fi signal (RSSI) is shown as link quality.
- **Saved maps and records.** The twin map is saved as a folder and picked up
  again on the next run, even when the camera was moved. Completeness is
  measured on every save and a confirm is proposed, but only a person confirms
  a version. Changes get before and now photos with a short description from a
  vision language model, and people and robots are recorded as anonymous paths
  for later simulation.
- **Load-aware placement.** The resource guard rates server load (CPU, GPU,
  memory, trend over the last minutes) in four levels. When the level rises,
  placement is computed again with tighter server limits so work moves to
  other connected devices.
- **Launchers.** A Windows launcher and a web launcher with views for
  sources, features, overlays, placement, the builder (the whole graph), run
  status, tasks and extensions.

## Repository layout

| Path | Contents |
|------|----------|
| [`server_stream_multi_source.py`](server_stream_multi_source.py) | Data server: video and state per source, Redis streams, storage, `/frame` `/stream` `/state` `/health`, scan desk `/scan/*` |
| [`vision/`](vision/) | Vision inference `vision_infer.py`, model runners `runners/`, model registry `model_registry.yaml`, detection targets and cues `assets/` |
| [`ds_resources/`](ds_resources/) | Resource orchestrator: placement, supervisor, work graph, GPU executor, external feature packs, path suggestion (`nav.py`), digital twin (`twin/`), web launcher (`weblauncher/`), CLI |
| [`orchestrator/`](orchestrator/) | k3s integration: cluster scripts, PriorityClasses, pod executor |
| [`extensions/`](extensions/) | Example external feature packs and a template (`_template/`). Their code and weights are fetched from the original distributors at install time |
| [`install/`](install/) | Installers `install.cmd` (Windows), `install.sh` (Linux, WSL) |
| [`tools/`](tools/) | Windows launcher (`launcher/`), feature and model selection (`setup_select.py`), weight download (`fetch_models.py`), replay from recordings (`replay_source.py`), source add and probe |
| [`e2p/`](e2p/) | Cutting 360-degree panoramas into perspective views |
| [`360camera_work/`](360camera_work/), [`picam_work/`](picam_work/), [`realsense_work/`](realsense_work/) | Camera senders (360 camera upload, camera module and RealSense MJPEG) and systemd units |
| [`docker/`](docker/), `compose.yaml`, `compose.k3s.yaml` | Container images and Compose files |
| [`config/`](config/) | Per-device settings. Only examples (`*.example.*`) are committed |
| [`requirements/`](requirements/) | Layered dependencies: `core`, `vision-cpu`, `vision-gpu`, `twin-viewer`, `dev` |
| [`docs/`](docs/) | Guides (adding a robot, writing a feature pack, the digital twin map, in Korean) and the images in this README |

## Installing

On Windows, get the repository and double-click `install\install.cmd`. It sets
up the repository and environment inside WSL and puts a "데이터 스트림 실행"
(start data stream) shortcut on the desktop.

On Linux or in a WSL shell:

```
git clone -b Data_stream https://github.com/khw18033/hbnu-capstone-physical.git data_stream
cd data_stream
bash install/install.sh --check     # show what would be done, change nothing
bash install/install.sh
```

The installer reads the machine (GPU, Docker, Python, Redis), installs the
base features (data server, storage, launcher), then asks which features and
models to use. It installs only the packages those features need and only the
models the user accepted. The choice is kept in `config/features.json`. A step
that needs sudo prints the one command to run and stops; run it and start the
installer again, and finished steps are skipped.

To install without questions, pass for example
`--features object_detect,targeted_detect --accept-licenses`.
`python tools/setup_select.py --list` only lists the features, models and
licenses that can be chosen.

Raspberry Pi addresses go in `config/hosts.json` (created from the example on
first install). Running device stages on the Pis needs a k3s cluster
([`orchestrator/cluster/`](orchestrator/cluster/)); without one, every task
runs on this machine.

## Dependencies

- Linux (including Ubuntu on WSL2). The code relies on file locks, `/proc`,
  `setsid` and shell scripts; the Windows shortcut only calls into WSL
- Tested with Python 3.14. The installer starts its own Redis on port 6380
- GPU vision: an NVIDIA GPU with CUDA (WSL2's CUDA works as is), tested on a
  6 GB GPU. Without a GPU the data server, storage, launcher and the CPU vision
  pieces still run
- All devices on the same Tailscale network
- Pi device stages: Raspberry Pi 5 or 3 with a k3s agent, and the private
  registry on this machine (:5000)
- Digital twin 3D window (optional): `requirements/twin-viewer.txt` in its own
  venv

The layered requirement files are in `requirements/`. `core.txt` is enough for
the data server without a GPU.

## Quick Start

On Windows, open "데이터 스트림 실행" on the desktop. The top line is the
check result. Choose devices on the sources tab and work on the features tab,
then press "실행" (run).

On Linux or in a WSL shell, use the web launcher or the commands:

```
./venv/bin/python -m ds_resources.weblauncher            # web launcher at http://127.0.0.1:10080/
./venv/bin/python server_stream_multi_source.py --on pi12 realsense   # data server only
./venv/bin/python -m ds_resources.cli plan --sources pi12 realsense --models yoloe   # preview placement only
```

While running, open `http://127.0.0.1:<port>/` for each source's raw video,
results and state ([Ports](#ports)). Video and results are stored under
`stream_data/<source>/<run time>/`.

The commands here use the venv install. If the installer chose Docker, run
the same Python commands inside the core container instead:
`docker compose run --rm core python <command>` (or `docker compose exec core python <command>`
while it is running).

Without devices, a recording you made earlier can be replayed through the whole chain:

```
./venv/bin/python tools/replay_source.py --source pi12 --run latest --fps 5 --loop --as replay-pi12
```

Tests (install the test packages once):

```
./venv/bin/pip install -r requirements/dev.txt
./venv/bin/python -m pytest -m "not vision"   # core only (no GPU, no weights)
./venv/bin/python -m pytest                   # everything; tests that need weights run after they are downloaded
```

## Using the launcher

The launcher is used tab by tab from left to right, then "실행" (run). The
numbers in each picture match the notes below it. The Windows launcher is
[`tools/launcher/launcher.ps1`](tools/launcher/launcher.ps1) with its view
parts in [`tools/launcher/parts/`](tools/launcher/parts/); the web launcher is
[`ds_resources/weblauncher/`](ds_resources/weblauncher/). Both only write the
desired state; the orchestrator ([`ds_resources/cli.py`](ds_resources/cli.py)
`run`) starts and stops the actual work. The UI is in Korean with an English
option at the bottom.

#### 1. Sources: which devices to receive from

<a href="docs/assets/readme-launcher-sources.jpg"><img src="docs/assets/readme-launcher-sources.jpg" width="80%"></a>

1. check line (install and model state, fix with "고치기")
2. tabs
3. source checkboxes, only reachable devices can be chosen
4. 360 camera crop angles
5. robot camera number
6. devices with incoming video
7. recheck links, add a source
8. why a device is unreachable
9. start the 360 camera sender
10. language, previous, next.

Reachability uses the addresses in `config/hosts.json`. A device added with
"소스 추가" (add source) is kept in `config/sources.json`; no code change.

#### 2. Features: what to run

<a href="docs/assets/readme-launcher-functions.jpg"><img src="docs/assets/readme-launcher-functions.jpg" width="80%"></a>

1. vision on, simple view, legend (● runnable, ◐ defined only, ○ not on this PC)
2. test detection (run the current settings on a saved frame), add models
3. feature table: tick a feature, pick its model, tick the sources to run it on
4. extra features such as re-identification and tracking, clear, estimated GPU
5. state of the chosen feature
6. sections (overview, targets, cues, model slots, placement)
7. whether it can run and how to fix it
8. sources, models, estimated GPU, stages
9. shortcuts to sections.

Features and their stages (device and server) are defined under `functions:`
in [`vision/model_registry.yaml`](vision/model_registry.yaml); the launcher
draws from that table.

#### 3. Overlay: what to draw on the video

<a href="docs/assets/readme-launcher-overlay.jpg"><img src="docs/assets/readme-launcher-overlay.jpg" width="80%"></a>

1. items to draw per feature, such as open-vocabulary detection (class, confidence, track id, distance, boxes)
2. items for target detection and when its target cards show
3. preview
4. redrawn from saved results, no model call
5. preview, run for real
6. detections and time.

Overlay changes apply at once while running.

#### 4. Placement: which device runs what

<a href="docs/assets/readme-launcher-placement.jpg"><img src="docs/assets/readme-launcher-placement.jpg" width="80%"></a>

1. resource-aware placement
2. automatic or manual
3. preview placement (computes only)
4. reload nodes
5. mode and summary (GPU units, CPU tasks, refused, degraded, waiting)
6. tasks, requested resources and reasons per device
7. close.

In manual mode each task gets a device and each device a resource limit.

The same computation from the command line:

```
./venv/bin/python -m ds_resources.cli plan --sources pi12 pi13 realsense --models yoloe --functions object_detect
```

The placement rules are in [`ds_resources/placement.py`](ds_resources/placement.py);
the devices and their roles in [`orchestrator/cluster/nodes.json`](orchestrator/cluster/nodes.json).

While running, the resource guard writes the server load level to Redis
(`ds_pressure`: normal, caution, warning, critical). When the level changes,
the run computes the placement again with tighter server limits and moves
only the tasks whose device changed ([`ds_resources/pressure.py`](ds_resources/pressure.py)).
`--no-pressure` turns this off.

#### 5. Run status

<a href="docs/assets/readme-launcher-status.jpg"><img src="docs/assets/readme-launcher-status.jpg" width="80%"></a>

1. orchestrator summary
2. path suggestion page (`/nav/view` in the browser)
3. refresh
4. restart, stop
5. state, input fps, processed fps, model, where it runs and the last reason per source
6. GPU and process ids.

Targets, cues and overlays apply at once; changing sources, features or placement shows "적용 대기" (pending apply).

#### 6. Builder: the whole graph

<a href="docs/assets/readme-launcher-builder.jpg"><img src="docs/assets/readme-launcher-builder.jpg" width="80%"></a>

1. summary (sources, features, ready nodes, placed and unplaced stages)
2. recompute
3. legend (placed stage solid, unplaced stage red dashed, shared work)
4. sources
5. feature cards with the node of each stage
6. a "!" stage could not go to its own device and another node took it
7. nodes
8. details of what was clicked.

#### 7. Extensions and tasks

<a href="docs/assets/readme-launcher-extensions.jpg"><img src="docs/assets/readme-launcher-extensions.jpg" width="80%"></a>

1. add a source
2. add a model
3. add a detection target
4. add an external feature pack
5. steps (input, check, install, test, register)
6. check, install, test, register
7. external features always carry a "no performance guarantee" tag.

The pack check shows the license kind; a pack that is not permissive asks for consent at install. Long jobs such as model downloads and pack installs go to the tasks tab and continue after the launcher is closed.

## Feature reference

Each feature is split into a device stage (the Raspberry Pi with the camera)
and a server stage (the GPU server). All models are third-party open source
([Third-party sources](#third-party-sources)) and can be swapped per feature
in the launcher's model slots. Results go to the Redis stream
`vision_stream:<source>:<model>`, overlay images and
`stream_data/<source>/<run>/vision/<model>/`. Features are defined under
`functions:` in [`vision/model_registry.yaml`](vision/model_registry.yaml).

| Feature | What it does | Device stage | Server stage |
|---------|--------------|--------------|--------------|
| Object detection (`object_detect`, hidden from the launcher list: it overlaps with open-vocabulary detection on the same YOLOE) | Finds common objects fast | YOLO26n NCNN (320 input) pre-filter | Confirms with YOLOE, RF-DETR and others |
| Open-vocabulary detection (`zeroshot_detect`) | Finds untrained objects by name (text) | YOLOE-26n with a fixed vocabulary (CPU) | YOLOE text prompts |
| Target detection (`targeted_detect`) | Finds only the chosen targets, decides from cues whether each is the target, and measures distance | (optional) first candidates | Detector, wider candidates, cue models |
| River debris detection (`river_detect`) | Finds hazardous objects floating in water without training | (optional) | Two-armed detection + cue verdict + distance |
| Segmentation (`segmentation`) | Pixel masks of objects | YOLO26n-seg (CPU) | Segmentation model |
| Depth estimation (`depth_estimate`) | Distance in the image | Relative depth (Depth Anything 3 Small, V2 Small ONNX) | Metric depth (Depth Anything 3 Metric, UniDepth) |
| Tracking (`object_track`) | Adds ids and tracks to detections (no second detection pass) | | ByteTrack, BoT-SORT |
| Re-identification (`reid`) | Links the same object across views | Light embeddings | Similarity and evidence fusion (LightGlue and others) |
| Cue explanation (`grounding_explain`) | Writes the verdict evidence as text | Measurements and features | Target detection cues |
| 360 slicing | Cuts 360 panoramas into perspective views as a separate source (`cam360_slice`) | | [`e2p/`](e2p/) |
| Scan desk (`/scan/*`) | Turns a device 45° at a time and collects verdict, bearing and distance of a target | | [`scan_desk.py`](scan_desk.py) |
| Path suggestion (`nav_suggest`) | Shows the drivable floor and robot moves (not sent) | External feature pack | External feature pack |
| Digital twin map (`digital_twin`) | Builds one 3D map from all chosen fixed cameras in its own window; the other sources on the same row (robots, drones, other cameras) are shown on it with position and path (experimental) | | RealSense depth; Depth Anything 3 for the 360 camera; ALIKED, LightGlue for robot position |
| Scene analysis (`vlm`) | Describes the latest frame of each chosen source in text (people, obstacles, hazards). The launcher opens one window and results go to `vlm_stream:<source>` | | Qwen3-VL-2B ([`vision/vlm_describe.py`](vision/vlm_describe.py)) |

The launcher feature list shows only features that actually run. Motion
control, emergency stop, sensor collection, SLAM, motion forecasting, path
planning, multi-robot assignment and motion execution have placement rules
(where they must run) but no executor yet ("contract only" in the registry).
An executor attached later is placed by the same rules and then appears in
the list. Model download and update live in the launcher model tab and
`tools/fetch_models.py`; per-target training is `vision/train_custom_pe.py`.

#### Target detection and evidence cards

Each target (for example person, door, chair, or one added by the user) gets
a 0 to 100 score from its cues. Targets are defined in
[`vision/assets/targets/`](vision/assets/targets/).

- Scoring cues: detector (find by name), text description (CLIP), feature
  dictionary (CLIP), reference photo (CLIP), shape, color
- Gate cues: overlap with another detector (OVD, Grounding DINO), CLIP color,
  CLIP shape, saturation, hue, aspect ratio, ground position
- Veto: size veto (drops a box whose real size, from the depth model, does
  not fit the target)
- Distance: the depth model (Depth Anything 3 Metric or UniDepth)

Hovering over a detected object shows its evidence card: the score, each
cue's contribution (bar and %), the cue details, the distance and the models
used. Open `http://<this PC>:<port>/vision/view?model=targeted` on the data
server; `&cards=always` keeps every verdict card open. The launcher's overlay
tab setting for cards (off, on hover, always) is the same option.

<a href="docs/assets/readme-cards-targeted.jpg"><img src="docs/assets/readme-cards-targeted.jpg" width="66%"></a>

*Evidence card for a chair scored 58/100 on the robot (Go1) camera: detector 43%, description 60%, features 78%, shape 100%, size veto passed, 4.1 m away.*

#### River debris detection and evidence cards

Finds hazardous floating objects (for example butane canisters and wooden
box mines) in drone or fixed camera video without training.

1. Two arms find candidates: YOLOE with text prompts (target names) and
   prompt-free YOLOE (anything unseen)
2. Candidates that fit decoy prompts better (styrofoam, planks, rocks,
   grass and other look-alikes) are dropped
3. Cues give a score per target: detector, material rules, structure rules,
   reference photo similarity (CLIP prototypes)
4. Distance: UniDepth on the ground, AerialMetric for drones

Cue declarations are in [`vision/assets/hazard_cues.json`](vision/assets/hazard_cues.json);
the cards are drawn by [`vision/hazard_overlay.py`](vision/hazard_overlay.py).
The prototypes for the reference photo cue
(`vision/assets/butane_ref/prototypes.npz`) are built from site photos and
are not in the repository. Without them only that cue is skipped
(how to build them: [`vision/assets/butane_ref/README.md`](vision/assets/butane_ref/README.md)).

<a href="docs/assets/readme-cards-river.jpg"><img src="docs/assets/readme-cards-river.jpg" width="98%"></a>

*Evidence cards of river debris detection (`cards=always`): per-target scores (wooden box mine, butane canister) for each candidate, with detector, material, structure and reference photo cues and distance.*

## Third-party sources

The features of the data stream use the third-party open source below. Models
and code are not committed; they are downloaded from the original distributors
at install time. Licenses are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

| Feature | Third-party source used | Repository |
|---------|-------------------------|------------|
| Object detection, open-vocabulary detection, segmentation, tracking (BoT-SORT, ByteTrack) | YOLO26, YOLOE, YOLO-World (Ultralytics) | <https://github.com/ultralytics/ultralytics> |
| Object detection (optional) | RF-DETR (Roboflow) | <https://github.com/roboflow/rf-detr> |
| Target verification | CLIP (OpenAI), Grounding DINO (IDEA-Research) | <https://github.com/openai/CLIP>, <https://github.com/IDEA-Research/GroundingDINO> |
| Depth estimation, 360 camera map | Depth Anything 3 (ByteDance Seed), UniDepth | <https://github.com/ByteDance-Seed/Depth-Anything-3>, <https://github.com/lpiccinelli-eth/UniDepth> |
| River debris detection (aerial depth) | AerialMetric (MoGe-2) | <https://github.com/kuieless/AerialMetric> |
| Re-identification | LightGlue, SuperPoint (ETH CVG) | <https://github.com/cvg/LightGlue> |
| Scene analysis | Qwen3-VL | <https://github.com/QwenLM/Qwen3-VL> |
| Path suggestion | TwinLiteNet+, CityWalker (external feature packs) | <https://github.com/chequanghuy/TwinLiteNetPlus>, <https://github.com/ai4ce/CityWalker> |
| Robot localization (experimental) | ALIKED, LightGlue | <https://github.com/Shiaoming/ALIKED>, <https://github.com/cvg/LightGlue> |
| RealSense depth | Intel RealSense SDK | <https://github.com/IntelRealSense/librealsense> |
| 3D window | Rerun | <https://github.com/rerun-io/rerun> |
| Placing Pi work | k3s | <https://github.com/k3s-io/k3s> |

## Extending

Most extensions need only a configuration file or the launcher. Where code
or configuration changes, it is here.

#### Adding a device (source)

The launcher's add-source card or [`tools/source_add.py`](tools/source_add.py)
writes `config/sources.json`. The data server adds that file to its default
table and opens the ports ([`server_stream_multi_source.py`](server_stream_multi_source.py)):

```python
SOURCES = {"cam360": 10001, "drone": 10002, "robot1": 10003, "ep-001": 10004,
           "realsense": 10005, "cam360_slice": 10006, "a2": 10007,
           "pi11": 10008, "pi12": 10009, "pi13": 10011,
           "drone2": 10012}
USER_SOURCES = settings.load_user_sources()      # config/sources.json
for _n, _v in USER_SOURCES.items():
    SOURCES.setdefault(_n, int(_v["port"]))
```

#### Adding a moving robot

There is no per-robot code. The generic MQTT adapter
([`ds_resources/robots/mqtt_command.py`](ds_resources/robots/mqtt_command.py))
takes a per-robot configuration. Example in
[`config/robots.example.json`](config/robots.example.json), guide in
[`docs/로봇_추가_가이드.md`](docs/로봇_추가_가이드.md):

```json
"ep-001": {
  "source": "ep-001", "capabilities": ["camera", "locomotion"], "adapter": "mqtt_command",
  "adapter_args": {"protocol": "physical_mk2", "broker": "@ep-001:1883", "robot_id": "ep-001",
    "commands": {"move": {"name": "move_forward", "fields": {"distance_m": "dx", "vx": "speed"}},
                 "turn": {"name": "turn", "fields": {"deg": "-dyaw"}, "min_deg": 5}}},
  "limits": {"max_step_m": 0.5, "max_turn_deg": 30, "max_speed_mps": 0.15},
  "armed": false
}
```

Only robots with `locomotion` in `capabilities` get path suggestion commands.
The message layout (protobuf field numbers and so on) is under `_protocols` in
the same file.

#### Adding a model

Add an entry under `models:` in
[`vision/model_registry.yaml`](vision/model_registry.yaml) and, if no runner
fits, one runner in [`vision/runners/`](vision/runners/) (contract:
[`vision/runners/README.md`](vision/runners/README.md)). With a `source`, the
installer and [`tools/fetch_models.py`](tools/fetch_models.py) download it from
the original distributor:

```yaml
  da3_small_cpu:
    shown: Depth Anything 3 Small (CPU · 상대)
    runner: depth_anything_cpu:DepthAnything3SmallCpuRunner   # vision/runners/depth_anything_cpu.py
    kind: depth
    provides: [depth_relative]
    runs_on: [cpu_arm64, cpu_x86]
    license: Apache-2.0
    mem_mb: 284
```

A detector trained for one target keeps its paths in the target file
(`vision/assets/targets/<target>.json`, `trained.weight` and `trained.fit`).
Add `trained.source` with a `url` and `sha256` for each, pinned to a commit,
and `fetch_models.py` downloads them too. The demo box detector
([`demo_box.json`](vision/assets/targets/demo_box.json)) is fetched this way
from the Box_Detection repository.

#### External feature packs

Copy [`extensions/_template/`](extensions/_template/) to `extensions/<id>/`
and fill in `manifest.yaml` and `adapter.py`. A pack runs in its own venv and
talks only through fixed inputs and outputs (Redis streams)
([`docs/외부_기능_팩_만들기.md`](docs/외부_기능_팩_만들기.md)):

```python
class Adapter:                                   # extensions/_template/adapter.py
    def __init__(self, cfg, pack_dir):
        self.reach = float(cfg.get("reach", 0.45))

    def step(self, frame_bgr, ctx):              # one frame -> one suggestion
        h, w = frame_bgr.shape[:2]
        ...
        return {"waypoints": None, "image_path": path, "confidence": 0.0}

    def close(self):
        pass
```

```
./venv/bin/python -m ds_resources.extensions check extensions/my_pack     # license kind and fields
./venv/bin/python -m ds_resources.extensions install my_pack [--accept-license]
./venv/bin/python -m ds_resources.extensions test my_pack
./venv/bin/python -m ds_resources.extensions register my_pack             # shows on the features tab
```

#### Changing the launcher

The views are split into part files
([`tools/launcher/parts/`](tools/launcher/parts/), loaded in number order) and
the main script calls them at `Part-Hook "name"` points. Colors come only from
the `$Theme` tokens in [`05_theme.ps1`](tools/launcher/parts/05_theme.ps1).
After a change, run the self-test:

```
powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "$env:DS_LAUNCHER_SELFTEST=1; & tools\launcher\launcher.ps1"
```

#### Digital twin map

Pick "디지털 트윈 지도" (digital twin map) on the launcher's features tab and
tick the fixed cameras (`cam360`, `realsense`); running opens one 3D window
that builds a single map. The first fixed camera (`cam360` if chosen) sets the
map frame; the others are placed on that map by feature matching and add
their points to it ([`ds_resources/twin/multi.py`](ds_resources/twin/multi.py)).
If automatic placement does not hold, write the pose (4×4) in
`config/twin_poses.json`. The other sources on the row (robots, drones, other
cameras) are shown on the map with position and path (experimental). Camera
models come from the `camera` entry in `config/robots*.json` (Go1 is a
fisheye, 170° lens unrolled to 120°; RoboMaster EP 95°); without one a 90°
pinhole is assumed. A wrong field of view moves the robot position by more
than a meter, so check it when adding a robot. The launcher
side is [`tools/launcher/parts/75_twin.ps1`](tools/launcher/parts/75_twin.ps1)
and localization is [`ds_resources/twin/localize.py`](ds_resources/twin/localize.py).
The 3D window needs `requirements/twin-viewer.txt` and robot position needs
`requirements/twin-match.txt`, each in its own venv (`.venvs/twin`,
`.venvs/match`). A RealSense map needs the depth sender on pi6
(`realsense_work/rs_capture.py --serve 8092`).

The map also keeps track of what changes over time
([`scene_layers.py`](ds_resources/twin/scene_layers.py),
[`scene_objects.py`](ds_resources/twin/scene_objects.py)). Each pixel of a
fixed camera has a background depth; something closer for long enough joins
the background, unless it is a person or a tracked robot. Blobs on the floor
are tracked as objects with a state (background, staying, moving, mobile
object) and the evidence for it (person detection, robot position, moved by
itself, moved again, seen again). Events such as "moved" or "became mobile"
go to `twin_stream` as kind `objects` and to the "변화 기록" (change log)
panel of the 3D window. `--no-scene-objects` turns this off.

The map is saved while it runs and at the end
([`persist.py`](ds_resources/twin/persist.py),
[`mapstore.py`](ds_resources/twin/mapstore.py)): one folder per map under
`maps/<zone>/<map_id>/` holds the background points, the per pixel background
layers, the scene objects, keyframes, and a 2D occupancy grid in the ROS
map_server format (free space also comes from rays between the camera and the
points it saw). `--resume` loads the latest map, finds the camera again with
keyframe matching and says whether the camera stayed, was moved (the map is
placed again), or is somewhere else (a new map). `--checkpoint-every` sets the
save interval and `--no-save-map` turns saving off.

The working copy (`work/`) is updated by itself, a confirmed version
(`versions/vNNNN`) only by a person
([`mapconfirm.py`](ds_resources/twin/mapconfirm.py)). Every save measures
completeness (blind spots, cells seen by a source, background layer, how
stable the layout is). When the map is stable and complete enough, or stops
getting better, a proposal is written with a picture of what changed since
the last confirmed version and sent as kind `map_proposal`. Confirm or reject
with `python -m ds_resources.twin.mapconfirm confirm --zone <zone> --by <name>`
or from a web page through the Redis stream `twin_map_cmd:<zone>`.
`--resume confirmed` starts from the last confirmed version.

Several saved maps of one zone can be joined into one map offline
([`merge.py`](ds_resources/twin/merge.py)):
`python -m ds_resources.twin.merge --zone <zone> --maps A B C [--base A]`.
Maps are paired by keyframe feature matching (LightGlue, optional) and only
scale, heading and floor position are solved, since every map has its floor
at z=0. Pairs that do not agree both ways are left out. Background points seen
by at least two maps (or by the newest one) are kept, and the occupancy grid
is built again. The result is a new map folder with a proposal, so a person
still confirms it; the input maps are not changed.

Changes such as moved furniture become event cards
([`events.py`](ds_resources/twin/events.py)): a before and now photo pair and
the numbers behind the decision (depth change, distance moved, area) in the
map folder's `events.jsonl`. People get no photo. A worker
([`vision/twin_vlm_notes.py`](vision/twin_vlm_notes.py)) adds a short
description of each pair with Qwen3-VL. It only describes and never decides,
waits when the server load level is high, and sends at most six notes a minute
as kind `event_note`.

People and robots are recorded as paths in the map folder's `tracks/`
([`tracks.py`](ds_resources/twin/tracks.py)). Vision tracking, moving scene
objects and robot positions are joined into one path per person or robot.
Only position and motion are kept, never images; person ids are new on every
run, and person paths are deleted after 30 days while the statistics (where
people stay, where they come and go, walking speed, busy hours) are kept.
`python -m ds_resources.twin.tracks summary --png heat.png` prints them and
draws a heat map. `--no-tracks` turns this off.

Other options of the twin run: `--wifi <device>` reads Wi-Fi signal and shows
link quality and weak zones, `--coverage-every` shows how well each floor cell
is seen (the expected position error), and `--no-robot-points` keeps robot
images for position only.

Each fixed camera is one provider
([`ds_resources/twin/providers/`](ds_resources/twin/providers/)) writing the
same map contract (`twin_stream`)
([`docs/디지털_트윈_지도.md`](docs/디지털_트윈_지도.md)).

## Troubleshooting

| Symptom | Where to look | What to do |
|---------|---------------|------------|
| Check line is orange or red | `./venv/bin/python -m ds_resources.cli preflight --json` | Run `cli fix <id>` with the reported `issues[].id`, or press "고치기" (fix) in the launcher |
| Source greyed out, unreachable | The reasons on the sources tab, `config/hosts.json` | Device power, Tailscale, address. Does `http://<address>:8090/stream/1` open? |
| State "입력 대기" (waiting for input) | `frames` in `http://127.0.0.1:<port>/health` | If 0, check the device sender (`picam_work/`, `realsense_work/`) |
| No vision results | `redis-cli -p 6380 xlen camera_stream:<source>`, `xlen vision_stream:<source>:<model>` | Video but no results: the unit logs in `state/logs/` |
| Placement "GPU 메모리 부족" (GPU memory) | `refused[].reason` in `cli plan ... --json` | Fewer targets or cues, or turn distance off. Measured GPU use is in `state/resource_memory.json` |
| Red dashed line or "!" in the builder | Builder details, per-unit `state` in `cli status --json` | Manual placement on another device, or adjust that device's resource limit |
| Pi tasks do not start | `kubectl get pods -A`, [`orchestrator/cluster/smoke_test.sh`](orchestrator/cluster/smoke_test.sh) | Nodes Ready? Image present in the private registry (:5000)? |
| External feature pack not running | `state/logs/cpu-<feature>.device@<source>-*.log`, Redis `ext_telemetry:<pack>:<source>` | Run one frame with `extensions test <pack>` |
| "라이선스 동의가 필요합니다" (license consent needed) | `licenses` in `extensions check <pack> --json` | Check the terms, then `install --accept-license` or the launcher's consent dialog |
| Twin map "깊이 송출을 켜지 못함" (depth sender failed) | Last line of the twin window, `/tmp/ds_rgbd_serve.log` on the Pi | The runner starts the RealSense depth sender (`realsense_work/rs_capture.py --serve 8092`) over an SSH key. Without a key, start it on the Pi (`DS_PI_USER` sets the user) |
| `--resume` starts a new map ("못 찾음", not found) | Is the camera in the same room? Was the floor found? | Too few keyframe matches (three agreeing fixes are needed). Run longer, or start a new map when the room really changed |
| 3D window does not open | Is there `.venvs/twin/`? | Install `requirements/twin-viewer.txt` separately, or drop `--viewer` to build the map only |
| Launcher seems stuck | `/tmp/ds_launcher/*.pid`, the last lines of each window (data server, orchestrator) | Reopen the launcher; it picks up what is running |

Orchestrator state and per-unit records are in `state/orchestrator_state.json`,
events in the Redis stream `orchestration_stream`. Tests: `./venv/bin/python -m pytest`
(tests that need weights run after the weights are downloaded).

## Ports

| Port | Service | Used by |
|------|---------|---------|
| 10001 to 10012 | Data server, one per source (cam360 10001, drone 10002, robot1 10003, ep-001 10004, realsense 10005, cam360_slice 10006, a2 10007, pi11 10008, pi12 10009, pi13 10011, drone2 10012) | device senders, browsers, operator console |
| 6380 | Redis streams (`camera_stream:*`, `state_stream:*`, results, orchestrator events) | vision, Pi device stages, operator console |
| 10080 | Web launcher | operators |
| 5000 | Private container registry | k3s Pi nodes |
| 9090 | Digital twin web viewer (only with `--web`) | operators |

## Security

The data stream assumes every device is inside a trusted private network
(Tailscale). Redis on 6380 has no password, so it listens only on loopback and
the Tailscale interface. The data server ports have no authentication either.
Do not expose these ports to the internet. The web launcher and the path
suggestion page check the Host header (loopback, this machine's name,
`DS_WEB_ALLOWED_HOSTS`). Path suggestion never sends commands to a robot.

## Gallery

#### Digital twin map

*A room map from one RealSense (left: one frame; right: many frames fused) and the live 3D window (Rerun).*

<a href="docs/assets/readme-twin.jpg"><img src="docs/assets/readme-twin.jpg" width="98%"></a>

<a href="docs/assets/readme-twin-viewer.jpg"><img src="docs/assets/readme-twin-viewer.jpg" width="66%"></a>

*A map from one 360 camera (depth: Depth Anything 3).*

<a href="docs/assets/readme-twin-360.jpg"><img src="docs/assets/readme-twin-360.jpg" width="49%"></a>

*Experimental: a RoboMaster EP's positions and path (dots) and viewing directions (arrows) on the 360 camera map, found by
matching the EP's camera images to the map (ALIKED, LightGlue). Right: the door found in the EP image (yellow box) and the door
direction predicted from the estimated pose (green line). The direction matches; the position is uncertain along the view.*

<a href="docs/assets/readme-twin-robot.jpg"><img src="docs/assets/readme-twin-robot.jpg" width="98%"></a>

*Experiment: several cameras on one map. RealSense is placed on the 360 camera map (5 frames) automatically by
feature matching (LightGlue), and the results of the detection features turned on for both cameras are shown as
names on the map (orange: 360 camera, blue: RealSense). The center of each detection box becomes a ray from that
camera's map pose and is placed at the detection distance, or at the first map point the ray hits.*

<a href="docs/assets/readme-twin-360-realsense.jpg"><img src="docs/assets/readme-twin-360-realsense.jpg" width="49%"></a>
<a href="docs/assets/readme-twin-robots-labels.jpg"><img src="docs/assets/readme-twin-robots-labels.jpg" width="49%"></a>

*Top view around the 360 camera (blue: points added by RealSense; left: per-frame depth, right: temporally fused
depth). The right image above locates stored frames of a robot camera on the same map (PnP held to the
camera height above the floor) and adds its detection names (purple: RoboMaster EP).*

<a href="docs/assets/readme-twin-realsense-top.jpg"><img src="docs/assets/readme-twin-realsense-top.jpg" width="98%"></a>

*Four saved maps of one room (360 camera and RealSense, recorded on different runs) joined into one map
offline: 330,393 background cells remain after keeping only the 15 cm cells seen by at least two maps or by
the newest one. Left: top view, right: oblique view. Grid 1 m.*

<a href="docs/assets/readme-twin-merge-top.jpg"><img src="docs/assets/readme-twin-merge-top.jpg" width="49%"></a>
<a href="docs/assets/readme-twin-merge-oblique.jpg"><img src="docs/assets/readme-twin-merge-oblique.jpg" width="49%"></a>

#### Path suggestion

*The drivable area on a RoboMaster EP camera image (TwinLiteNet+ external feature pack) and the moves written in the common protocol. Nothing is sent.*

<a href="docs/assets/readme-path.jpg"><img src="docs/assets/readme-path.jpg" width="66%"></a>

#### Detection with third-party models

*Left: open-vocabulary detection with Ultralytics YOLOE on RealSense video. Right: a scan finding the chosen target (a fire
extinguisher) from eight directions. The detection models are third-party models.*

<a href="docs/assets/readme-detect.jpg"><img src="docs/assets/readme-detect.jpg" width="49%"></a> <a href="docs/assets/readme-scan.jpg"><img src="docs/assets/readme-scan.jpg" width="49%"></a>

## License

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

Maintainer: @JNY03 (data stream)

License: MIT. The full license text is in [LICENSE](LICENSE). Model weights
and third-party code are not committed; they are downloaded from their
original distributors at install time and keep their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
