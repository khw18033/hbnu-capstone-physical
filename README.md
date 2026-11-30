# 피지컬팀 MK2 — 데이터 스트림(Data_stream)

로봇 · 드론 · 360° 카메라 · 카메라 파이에서 **영상과 상태를 받아 Redis 로 흘리고 디스크에 저장**하는 데이터 서버다.
받은 프레임에 **비전 모델**(검출 · 지정 클래스 탐지 · 깊이 · 추적)을 돌리는 추론기와,
여러 기기에 비전 작업을 나눠 놓는 **자원 오케스트레이터 · 런처**도 들어 있다.

```
파이 · 드론 · 360 카메라 ──► server_stream_multi_source.py ──► Redis 스트림(:6380) ──► vision/vision_infer.py
  (MJPEG · 업로드 · MQTT)        소스마다 HTTP 포트(10001~)        camera_stream:<소스>       결과 · 오버레이
                                 └─► stream_data/ 저장              state_stream:<소스>
                                                                                     ▲
                          런처(Windows · 웹) ──► 원하는 상태 ──► 감독자(ds_resources) ┘ 프로세스 띄우기 · 배치
```

---

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `server_stream_multi_source.py` | 데이터 서버 — 소스별 영상 · 상태 받기, Redis 스트림, 저장, `/frame` · `/stream` · `/state` · `/health`, 스캔 탐지 창구 `/scan/*` |
| `scan_desk.py` | 스캔 탐지 창구(장치를 45° 씩 돌리며 판정 · 방위 · 거리) |
| `vision/` | 비전 추론 `vision_infer.py`, 모델 실행기 `runners/`, 탐지 대상 · 근거 `assets/` · `cue_catalog.py`, 모델 목록 `model_registry.yaml`, 설정 `vision_config.yaml` |
| `ds_resources/` | 자원 오케스트레이터 — 배치(`placement.py`) · 감독자(`supervisor.py`) · 작업 그래프 · GPU 실행기 · 웹 런처(`weblauncher/`) · CLI |
| `orchestrator/` | K3s 연동(클러스터 구성 스크립트 · PriorityClass · 실행기) |
| `e2p/` | 360° 파노라마를 원근 사진으로 자르기(`slice360_live.py`) · 각도 고르기 |
| `360camera_work/` | 360 카메라 노트북 → 데이터 서버 업로드 |
| `picam_work/` · `realsense_work/` | 카메라 파이(모듈 카메라 · RealSense) MJPEG 송출기와 systemd 유닛 |
| `tools/` | Windows 런처(`launcher/`), 가중치 받기(`fetch_models.py`), 파이 없이 시험(`replay_source.py`), 소스 추가 · 점검, 실행 · 정지 스크립트 |
| `docker/` · `compose.yaml` · `compose.k3s.yaml` | 컨테이너 이미지와 compose 구성 (`docker/README.md`) |
| `config/` | 기기마다 다른 설정. 견본(`hosts.example.json`)만 저장소에 있다 |
| `requirements/` | 층별 의존성 — `core` · `vision-gpu` · `vision-cpu` · `dev` |

`unidepth_dual_yolo.py` · `unidepth_dual_yolo_config.yaml` 은 데이터 스트림과 무관한 별도 스크립트다.

---

## 실행 환경

- **Linux(WSL2 Ubuntu 포함)에서만 돈다.** 파일 잠금(fcntl) · `/proc` · `setsid` · 셸 스크립트 · `nvidia-smi` 에 기댄다.
  Windows 바로가기는 WSL 을 부르는 얇은 조각이다.
- Python 3.14 에서 `requirements.txt` 전체 설치를 확인했다.
- GPU 비전에는 NVIDIA GPU 와 CUDA 가 필요하다(WSL2 의 CUDA 를 그대로 쓴다). GPU 없이도 데이터 서버 · 저장 · Redis · 웹 런처는 된다.
- 기기들은 같은 Tailscale tailnet 에 있어야 한다.

---

## 설치

### 1. 패키지 · 저장소

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-dev build-essential redis-server curl rsync

git clone -b Data_stream https://github.com/khw18033/hbnu-capstone-physical.git ~/data_stream
cd ~/data_stream
```

### 2. 파이썬 가상환경

```bash
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt        # = requirements/vision-gpu.txt (torch CUDA 판 포함, 10분 이상)
```

GPU 비전이 필요 없으면 `requirements/core.txt`(데이터 서버 · 스캔 창구 · 360 슬라이스)나
`requirements/vision-cpu.txt`(CPU 비전 조각)만 깔아도 된다. 시험을 돌리려면 `requirements/dev.txt` 를 더한다.

### 3. 모델 가중치 · 외부 코드

`models/` · `external/` 은 용량 때문에 저장소에 없다. `vision/model_registry.yaml` 에 적힌 출처에서 받고 해시로 검증한다.

```bash
venv/bin/python tools/fetch_models.py --models yoloe river        # 고른 기능에 필요한 것만
venv/bin/python tools/fetch_models.py --all                       # 전부
venv/bin/python tools/fetch_models.py --check --all               # 받지 않고 검증만
```

### 4. 기기 주소

```bash
cp config/hosts.example.json config/hosts.json      # 각 소스의 tailnet 주소를 채운다
```

우선순위는 명령행(`--robot1 <주소>` 등) > 환경변수 `PD_HOST_<소스>` > `config/hosts.json` 순이다.

### 5. Redis (포트 6380)

데이터 서버 · 비전 · 감독자가 쓰는 Redis 는 6380 이다. 다른 기기가 구독하려면 tailnet 주소에도 바인드한다.

```bash
redis-server --port 6380 --bind "127.0.0.1 $(tailscale ip -4 | head -1)" --protected-mode no --save "" --appendonly no
redis-cli -p 6380 ping      # PONG
```

WSL 이 켜질 때 자동으로 띄우려면 위 명령을 사용자 systemd 서비스로 등록한다.
Redis 가 꺼져 있어도 데이터 서버는 멈추지 않지만, 그때는 파일로만 저장하고 비전 live 모드가 돌지 않는다.

---

## 실행

모든 명령은 저장소 루트에서 `source venv/bin/activate` 한 뒤 실행한다.

### 데이터 서버

```bash
python server_stream_multi_source.py                     # 전체 소스
python server_stream_multi_source.py --on drone robot1   # 골라 켜기
```

10초마다 소스별 수신 속도가 찍힌다. 브라우저로 `http://localhost:<포트>/` 를 열면 영상과 비전 결과를 볼 수 있다.

| 포트 | 소스 | 받는 것 |
|---|---|---|
| 10001 | cam360 | 360 노트북 업로드 `/upload_pano` + 상태 `/state` (GPS · 배터리 · 온도) |
| 10002 | drone | 드론 파이 프레임 + MQTT |
| 10003 | robot1 | Go1 파이 MJPEG + MQTT |
| 10004 | ep-001 | RoboMaster EP 파이 H.264 웹소켓 + MQTT |
| 10005 | realsense | RealSense 파이 MJPEG (컬러) |
| 10006 | cam360_slice | `e2p/slice360_live.py` 가 자른 360 원근 사진 |
| 10007 | a2 | Unitree A2 파이 MJPEG + MQTT |
| 10008 · 10009 · 10011 | pi11 · pi12 · pi13 | 모듈 카메라 파이 MJPEG (10010 은 비워 둔다) |
| 10012 | drone2 | 둘째 드론 프레임 + MQTT |
| 10013~ | 더한 소스 | `tools/source_add.py` 로 넣은 소스 |

포트마다 같은 창구를 쓴다.

| 창구 | 내용 |
|---|---|
| `/frame?since=<번호>` | 최신 JPEG + 헤더 `X-State`(상태 JSON) · `X-Frame-N`. `&format=json` 이면 JSON 하나 |
| `/stream` | MJPEG (`<img src>` 에 그대로) |
| `/state` | 최신 상태 JSON |
| `/health` | 서버 상태 |
| Redis | `camera_stream:<소스>` (영상) · `state_stream:<소스>` (상태) |

### 비전 추론

```bash
python vision/vision_infer.py                                         # live · 전체 기기 · yoloe
python vision/vision_infer.py --devices drone --models yoloe unidepth # 기기 · 모델 고르기
python vision/vision_infer.py --models targeted --target person --target chair
python vision/vision_infer.py --list                                  # 기기 · 실행 폴더 · 프레임 수
python vision/vision_infer.py --catalog                               # 고를 수 있는 대상 · 근거
```

- 모델: `yoloe`(검출) · `river`(하천 위험물) · `targeted`(지정 클래스 탐지) · `unidepth` · `moge2_aerial`(깊이).
- 결과 화면: `http://localhost:<포트>/vision/view?model=targeted`
- 탐지 대상은 `vision/assets/targets/<이름>.json` 을 더하면 목록에 뜬다. 목록에 없는 이름은 제로샷으로 찾는다.

### 런처

**웹 런처**는 원하는 상태만 쓰고, 실제로 프로세스를 띄우는 것은 **감독자**다. 둘 다 띄운다.

```bash
python -m ds_resources.supervisor --role all
python -m ds_resources.weblauncher --port 10080        # 브라우저로 http://localhost:10080/
```

웹 런처에는 인증이 없다. 기본은 127.0.0.1 에만 열고, `--host 0.0.0.0` 은 믿는 망(tailnet)에서만 쓴다.
다른 이름으로 열려면 `DS_WEB_ALLOWED_HOSTS` 에 그 호스트 이름을 넣는다.

**Windows 바탕화면 런처**(WSL 을 부르는 WinForms 창)는 PowerShell 에서 설치한다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\launcher\install_desktop.ps1
```

바탕화면에 「데이터 스트림 실행」 · 「데이터 스트림 웹 런처」가 생긴다.
런처에서 소스 → 기능 → 지정 클래스 → 오버레이 → 배치 순서로 고르고 실행한다. 실행 중에 바꾼 것은 1초 뒤 반영된다.
창을 손으로 다루려면 `tools/ds_status.sh`(목록) · `tools/ds_stop.sh <이름>`(정지)를 쓴다.

### 360 카메라 · 슬라이스

```bash
# 360 카메라 Wi-Fi 에 붙은 노트북에서 (requests · opencv-python 필요)
python 360camera_work/stream_to_server.py --upload http://<데이터 서버 주소>:10001/upload_pano

# 데이터 서버 노트북에서 — 파노라마를 정한 방향으로 잘라 10006 으로 낸다
python e2p/sweep_latest.py --v 0 -15 -30          # 각도 고르기 (15° 간격 24장)
python e2p/slice360_live.py --u 150 --v -35       # 실시간 슬라이스
python e2p/slice360_live.py --set 165 -35         # 돌고 있는 것의 각도 바꾸기
```

### 카메라 파이 송출기

모듈 카메라 파이는 `picam_work/`, RealSense 파이는 `realsense_work/` 의 스크립트와 systemd 유닛을 쓴다.
설치와 고장 증상표는 각 폴더의 README 에 있다.

---

## 저장 구조

```
stream_data/<소스>/<실행 시작 YYYYMMDD_HHMMSS>/
├── frames/000000001.jpg …   받은 영상 (JPEG 그대로)
├── frames.jsonl             영상 메타 — 한 장 = 한 줄
├── states.jsonl             상태 — 한 건 = 한 줄
└── vision/<모델>/            비전 결과 (results.jsonl · overlay/ · depth/)
```

실행할 때마다 새 폴더가 생기고, 지우거나 덮어쓰지 않는다. 저장 위치는 `--save` 로 바꾼다.

---

## 파이 없이 시험

녹화본을 지금 시각으로 다시 흘려 살아 있는 소스처럼 만든다.

```bash
# Redis 로만 — 비전 · 오케스트레이터가 진짜 소스 이름의 스트림을 읽는다
python tools/replay_source.py --source pi12 --source robot1 --fps 5 --loop --health

# 진짜 데이터 서버를 지나서 — 녹화를 다시 녹화하지 않게 --save 는 임시 폴더로
python server_stream_multi_source.py --on pi12 robot1 --no-pull --save /tmp/ds_replay --no-resource-record
python tools/replay_source.py --mode upload --source pi12 --source robot1 --fps 5 --loop

# 스캔 탐지 한 판 (로봇 없이)
python tools/scan_smoke.py --target door
```

단위 시험은 `pytest` 로 돌린다(`pytest.ini`).

---

## Docker

`core`(데이터 서버 · 감독자 · 웹 런처) · `vision-gpu` · `vision-cpu` 프로필로 나눠 띄운다.
WSL 안의 docker-ce 를 쓴다(Docker Desktop 은 host 네트워크 제약으로 권하지 않는다). 순서는 [`docker/README.md`](docker/README.md).

---

## 저장소에 없는 것

| 무엇 | 만드는 법 |
|---|---|
| `venv/` | 설치 2단계 |
| `models/` · `external/` | 설치 3단계 (`tools/fetch_models.py`) |
| `config/hosts.json` 등 기기별 설정 | 설치 4단계 (견본 복사) |
| `stream_data/` · 로그 | 실행 중에 생긴다 |
