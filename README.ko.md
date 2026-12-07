# Physical-Project-mk2: 데이터 스트림

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md)

[설치](#설치) • [빠른 시작](#빠른-시작) • [런처 사용법](#런처-사용법) • [기능 설명](#기능-설명) • [외부 소스](#사용한-외부-소스) • [기능 확장](#기능-확장) • [문제 해결](#문제-해결) • [포트](#포트) • [보안](#보안) • [갤러리](#갤러리)

[![데이터 스트림](docs/assets/readme-hero.jpg)](docs/assets/readme-hero.jpg)

## 소개

데이터 스트림은 로봇, 드론, 360도 카메라, 카메라 라즈베리파이의 영상과 상태를 받아 저장하고, 그 영상에 비전 모델을 돌리는
Physical-Project-mk2 의 데이터 파트다. 받은 데이터는 Redis 스트림으로 흘려 가시화 콘솔과 다른 파트가 그대로 읽는다.

비전 작업은 한 기기에 몰지 않는다. 자원 오케스트레이터가 GPU 노트북과 라즈베리파이들의 남은 자원, 카메라가 달린 위치,
발열을 보고 작업을 나눠 놓는다. 카메라가 달린 파이가 가벼운 탐지를 먼저 하고, 무거운 판정만 GPU 로 보낸다. 파이 쪽 작업은
k3s 로 띄운다.

데이터 스트림은 프레임워크다. 탐지, 깊이, 추적, 경로 권고, 3D 지도의 모델과 알고리즘은 모두 외부 오픈소스를 가져다 쓴
것이고 데이터 스트림이 만든 것이 아니다([사용한 외부 소스](#사용한-외부-소스)). 데이터 스트림이 만든 것은 받기, 저장, 배치,
실행, 확장의 틀이다. 외부 모델과 기능의 성능은 보장하지 않는다. 설치 파일은 모델을 추천하지 않는다. 기능마다 쓸 수 있는
모델을 라이선스, 원래 배포처와 함께 보여 주고, 사용자가 동의한 모델만 원래 배포처에서 받는다.

```
파이, 드론, 360 카메라 ──► server_stream_multi_source.py ──► Redis 스트림(:6380) ──► 비전(GPU 노트북)
  (MJPEG, 업로드, MQTT)       소스마다 HTTP 포트(10001~)       camera_stream:<소스>       결과, 오버레이
                                └─► stream_data/ 저장             state_stream:<소스>          ▲
                                                                                           │
                  런처(Windows, 웹) ──► 자원 오케스트레이터(ds_resources) ──► k3s ──► 파이 기기 단계
```

## 주요 기능

- **영상과 상태 받기.** 로봇, 드론, 360 카메라, 카메라 파이의 영상(MJPEG, 업로드, H.264)과 상태(MQTT, HTTP)를 소스마다
  받아 디스크에 저장하고 Redis 스트림으로 흘린다. 360 파노라마는 원근 사진으로 잘라 따로 흘린다.
- **여러 기기에 나눠 돌리기.** 기능을 기기 단계와 서버 단계로 나누고, 남은 자원, 카메라 위치, 발열로 배치한다. 같은 일을
  하는 기능은 한 번만 돌리고 결과를 나눠 쓴다. 기기가 꺼지면 그 일을 다른 기기로 옮긴다. 파이 쪽은 k3s 로 띄운다.
- **외부 모델로 하는 비전.** 물체 탐지, 처음 보는 물체 탐지(이름으로 찾기), 지정 대상 판정(근거 여러 개, 거리), 하천
  부유물 탐지, 거리 추정, 추적과 재식별. 각 기능은 모델 목록(`vision/model_registry.yaml`)의 외부 모델을 골라 쓴다.
- **기능과 모델을 고르는 설치.** Windows, WSL, 리눅스 설치 파일이 기본 기능만 먼저 깔고, 쓸 기능과 모델을 묻는다.
  GPU 같은 추가 환경이 필요하면 안내한다. 모델은 라이선스 동의 뒤 원래 배포처에서 받는다.
- **외부 기능 팩.** 외부 오픈소스를 manifest 하나로 더한다. 검사, 설치, 시험, 등록을 런처에서 한다. 검사는 라이선스
  종류를 보여 주고, 어떤 라이선스를 받아들일지는 사용자가 정한다.
- **경로 권고.** 외부 기능 팩(TwinLiteNet+, CityWalker)이 로봇 카메라 영상에서 갈 수 있는 바닥을 찾으면, 그 영역을 칠하고
  따라가는 명령을 로봇의 공통 프로토콜로 적어 보여 준다. 명령은 보내지 않는다.
- **디지털 트윈 지도.** 고정 카메라 하나로 방의 3D 지도를 만들고 새 창에서 실시간으로 보여 준다. RealSense 는 카메라
  깊이를, 360 카메라는 깊이 모델(Depth Anything 3)을 쓴다. 실험 기능으로, 특징점 매칭(ALIKED, LightGlue)으로 로봇 카메라
  영상을 지도에 맞춰 로봇의 위치와 이동 경로를 지도 위에 표시하고, 맞춘 로봇 영상으로 지도 점도 더한다. 지도는 배경 층과
  움직임 층을 따로 둔다. 사람과 로봇은 배경에 넣지 않고, 움직이기 시작한 것은 이동 물체로, 옮겨진 가구는 변화로 알린다.
  사각지대는 예상 위치 오차로, Wi-Fi 신호(RSSI)는 연결 품질로 보여 준다.
- **맵 저장과 기록.** 트윈 지도를 폴더로 저장하고 다음 실행에서 이어 쓴다. 카메라가 옮겨졌어도 다시 찾아 놓는다. 저장할
  때마다 완성도를 재서 확정을 제안하지만, 확정은 사람만 한다. 변화는 전과 지금 사진에 비전 언어 모델의 짧은 설명을 붙여
  남기고, 사람과 로봇의 움직임은 나중의 시뮬레이션을 위해 익명 궤적으로 쌓는다.
- **부하를 보는 배치.** 자원 지킴이가 서버 부하(CPU, GPU, 메모리, 최근 몇 분의 추세)를 네 단계로 매긴다. 단계가 오르면
  서버 한도를 줄여 배치를 다시 계산해, 연결된 다른 기기로 일을 옮긴다.
- **런처.** Windows 런처와 웹 런처. 소스, 기능, 오버레이, 배치, 빌더(전체 연결 그림), 실행 상태, 작업, 확장 화면.

## 저장소 구성

| 경로 | 내용 |
|------|------|
| [`server_stream_multi_source.py`](server_stream_multi_source.py) | 데이터 서버: 소스별 영상과 상태 받기, Redis 스트림, 저장, `/frame` `/stream` `/state` `/health`, 스캔 탐지 창구 `/scan/*` |
| [`vision/`](vision/) | 비전 추론 `vision_infer.py`, 모델 실행기 `runners/`, 모델 목록 `model_registry.yaml`, 탐지 대상과 근거 `assets/` |
| [`ds_resources/`](ds_resources/) | 자원 오케스트레이터: 배치, 감독자, 작업 그래프, GPU 실행기, 외부 기능 팩, 경로 권고(`nav.py`), 디지털 트윈(`twin/`), 웹 런처(`weblauncher/`), CLI |
| [`orchestrator/`](orchestrator/) | k3s 연동: 클러스터 구성 스크립트, PriorityClass, 파드 실행기 |
| [`extensions/`](extensions/) | 외부 기능 팩 예시와 틀(`_template/`). 코드와 가중치는 설치 때 원래 배포처에서 받는다 |
| [`install/`](install/) | 설치 파일 `install.cmd`(Windows), `install.sh`(리눅스, WSL) |
| [`tools/`](tools/) | Windows 런처(`launcher/`), 기능과 모델 고르기(`setup_select.py`), 가중치 받기(`fetch_models.py`), 녹화본으로 시험(`replay_source.py`), 소스 추가와 점검 |
| [`e2p/`](e2p/) | 360도 파노라마를 원근 사진으로 자르기 |
| [`360camera_work/`](360camera_work/), [`picam_work/`](picam_work/), [`realsense_work/`](realsense_work/) | 카메라 송출기(360 카메라 업로드, 모듈 카메라와 RealSense MJPEG)와 systemd 유닛 |
| [`docker/`](docker/), `compose.yaml`, `compose.k3s.yaml` | 컨테이너 이미지와 compose 구성 |
| [`config/`](config/) | 기기마다 다른 설정. 예시(`*.example.*`)만 저장소에 있다 |
| [`requirements/`](requirements/) | 층별 의존성: `core`, `vision-cpu`, `vision-gpu`, `twin-viewer`, `dev` |
| [`docs/`](docs/) | 로봇 추가, 외부 기능 팩 만들기, 디지털 트윈 지도 문서와 이 README 의 그림 |

## 설치

Windows 에서는 저장소를 받은 뒤 `install\install.cmd` 를 더블클릭한다. WSL 안에 저장소와 환경을 만들고 바탕화면에
"데이터 스트림 실행" 바로가기를 만든다.

리눅스와 WSL 창에서는:

```
git clone -b Data_stream https://github.com/khw18033/hbnu-capstone-physical.git data_stream
cd data_stream
bash install/install.sh --check     # 무엇을 할지만 본다
bash install/install.sh
```

설치 파일은 이 기기(GPU, Docker, Python, Redis)를 읽고, 기본 기능(데이터 서버, 저장, 런처)만 먼저 깐 뒤 쓸 기능과 모델을
묻는다. 고른 기능에 필요한 패키지와 동의한 모델만 더 받는다. 고른 내용은 `config/features.json` 에 남는다.
sudo 가 필요한 단계는 명령 한 줄을 보여 주고 멈춘다. 그 명령을 돌린 뒤 다시 실행하면 된 단계는 건너뛴다.

묻지 않고 설치하려면 `--features object_detect,targeted_detect --accept-licenses` 처럼 준다.
`python tools/setup_select.py --list` 는 고를 수 있는 기능, 모델, 라이선스만 보여 준다.

라즈베리파이 주소는 `config/hosts.json` 에 적는다(처음 설치 때 예시에서 만든다). 파이에 기기 단계를 띄우려면
k3s 클러스터가 필요하다([`orchestrator/cluster/`](orchestrator/cluster/)). 클러스터가 없으면 모든 작업이 이 기기에서 돈다.

## 요구 사항

- 리눅스(WSL2 Ubuntu 포함). 파일 잠금, `/proc`, `setsid`, 셸 스크립트에 기댄다. Windows 바로가기는 WSL 을 부르는 얇은 조각이다
- Python 3.14 에서 시험했다. Redis 는 설치 파일이 6380 포트에 따로 띄운다
- GPU 비전: NVIDIA GPU 와 CUDA(WSL2 의 CUDA 그대로). 6 GB GPU 에서 시험했다. GPU 가 없어도 데이터 서버, 저장, 런처,
  CPU 비전 조각은 돈다
- 기기들은 같은 Tailscale 망에 있어야 한다
- 파이 기기 단계: Raspberry Pi 5 또는 3, k3s 에이전트, 이 기기의 사설 레지스트리(:5000)
- 디지털 트윈 3D 창(선택): `requirements/twin-viewer.txt` 를 따로 venv 에 깐다

층별 의존성은 `requirements/` 에 나눠 두었다. GPU 없이 데이터 서버만 쓰려면 `core.txt` 면 된다.

## 빠른 시작

Windows 에서는 바탕화면 "데이터 스트림 실행"을 연다. 맨 위 줄이 점검 결과다. 소스 탭에서 기기를, 기능 탭에서 할 일을
고른 뒤 "실행"을 누른다.

리눅스나 WSL 창에서는 같은 일을 웹 런처나 명령으로 한다:

```
./venv/bin/python -m ds_resources.weblauncher            # 웹 런처 http://127.0.0.1:10080/
./venv/bin/python server_stream_multi_source.py --on pi12 realsense   # 데이터 서버만
./venv/bin/python -m ds_resources.cli plan --sources pi12 realsense --models yoloe   # 배치만 미리 보기
```

실행 중이면 브라우저에서 `http://127.0.0.1:<포트>/` 로 소스마다 원본 영상, 결과, 상태를 본다([포트](#포트)).
받은 영상과 결과는 `stream_data/<소스>/<실행 시각>/` 에 쌓인다.

여기 명령은 venv 설치 기준이다. 설치 파일이 Docker 를 골랐으면 같은 파이썬 명령을 core 컨테이너 안에서 돌린다:
`docker compose run --rm core python <명령>` (떠 있을 때는 `docker compose exec core python <명령>`).

기기가 없으면 앞서 받아 둔 녹화본으로 끝까지 시험할 수 있다:

```
./venv/bin/python tools/replay_source.py --source pi12 --run latest --fps 5 --loop --as replay-pi12
```

시험 (시험 묶음을 한 번 깐다):

```
./venv/bin/pip install -r requirements/dev.txt
./venv/bin/python -m pytest -m "not vision"   # core 만 (GPU, 가중치 없이)
./venv/bin/python -m pytest                   # 전부. 가중치가 필요한 시험은 받은 뒤에 돈다
```

## 런처 사용법

런처는 탭을 왼쪽부터 차례로 고르고 "실행"을 누르는 구조다. 그림의 번호는 아래 설명의 번호다.
Windows 런처는 [`tools/launcher/launcher.ps1`](tools/launcher/launcher.ps1)과 화면 부품
[`tools/launcher/parts/`](tools/launcher/parts/), 웹 런처는 [`ds_resources/weblauncher/`](ds_resources/weblauncher/)에 있다.
두 런처 모두 원하는 상태만 쓰고, 실제로 띄우고 끄는 일은 오케스트레이터([`ds_resources/cli.py`](ds_resources/cli.py) `run`)가 한다.

#### 1. 소스: 어떤 기기의 영상을 받을지

<a href="docs/assets/readme-launcher-sources.jpg"><img src="docs/assets/readme-launcher-sources.jpg" width="80%"></a>

1. 점검 줄(설치와 모델 상태, "고치기"로 바로 해결)
2. 탭
3. 소스 체크. 닿는 기기만 고를 수 있다
4. 360 카메라 잘라 보기 각도
5. 로봇 카메라 번호
6. 영상이 들어오는 기기
7. 연결 재확인, 소스 추가
8. 안 닿는 까닭
9. 360 카메라 송출 켜기
10. 언어, 이전, 다음

닿는지는 `config/hosts.json` 의 주소로 본다. 새 기기는 "소스 추가"로 넣으면 `config/sources.json` 에 남는다(코드 수정 없음).

#### 2. 기능: 무엇을 할지

<a href="docs/assets/readme-launcher-functions.jpg"><img src="docs/assets/readme-launcher-functions.jpg" width="80%"></a>

1. 비전 켜기, 간단 보기, 범례(● 돌릴 수 있음, ◐ 정의만, ○ 못 씀)
2. 탐지 시험(저장된 장에 지금 설정을 돌려 봄), 모델 추가
3. 기능 표. 기능을 체크하고 모델을 고르고 돌릴 소스 칸에 체크한다
4. 재식별, 추적 같은 추가 기능, 선택 지우기, 예상 GPU
5. 고른 기능의 상태
6. 구획(개요, 대상, 근거, 모델 슬롯, 배치)
7. 돌릴 수 있는지와 고치는 길
8. 켠 소스, 모델, 예상 GPU, 단계
9. 구획 바로 가기

기능과 단계(기기 단계, 서버 단계)는 [`vision/model_registry.yaml`](vision/model_registry.yaml) 의 `functions:` 에 정의되어 있고,
런처는 이 표를 읽어 그린다.

#### 3. 오버레이: 영상 위에 무엇을 그릴지

<a href="docs/assets/readme-launcher-overlay.jpg"><img src="docs/assets/readme-launcher-overlay.jpg" width="80%"></a>

1. 처음 보는 물체 탐지(yoloe) 등 기능마다 그릴 항목(클래스명, 신뢰도, 트랙 번호, 거리, 탐지 영역 등)
2. 지정 클래스 탐지의 항목과 대상 카드를 언제 보일지
3. 미리보기
4. 저장된 결과를 다시 그린 것이라 모델을 부르지 않는다
5. 오버레이 미리보기, 실제로 돌려 보기
6. 검출 수와 걸린 시간.

오버레이는 실행 중에도 바로 반영된다.

#### 4. 배치: 어느 기기에서 돌릴지

<a href="docs/assets/readme-launcher-placement.jpg"><img src="docs/assets/readme-launcher-placement.jpg" width="80%"></a>

1. 자원 배분
2. 자동, 수동
3. 배치 미리보기(실행하지 않고 계산만)
4. 노드 다시 읽기
5. 방식과 요약(GPU 단위, CPU 작업, 거절, 낮춤, 대기)
6. 기기별로 놓일 작업, 요청 자원, 까닭
7. 닫기.

수동이면 작업마다 기기를 고르고, 기기마다 "자원 한도"를 정한다.

같은 계산을 명령으로도 볼 수 있다:

```
./venv/bin/python -m ds_resources.cli plan --sources pi12 pi13 realsense --models yoloe --functions object_detect
```

배치 규칙은 [`ds_resources/placement.py`](ds_resources/placement.py), 기기 목록과 역할은
[`orchestrator/cluster/nodes.json`](orchestrator/cluster/nodes.json) 이다.

실행 중에는 자원 지킴이가 서버 부하 단계(정상, 주의, 경고, 위험)를 Redis(`ds_pressure`)에 적는다. 단계가 바뀌면 서버 한도를
줄여 배치를 다시 계산하고, 기기가 바뀐 작업만 옮긴다([`ds_resources/pressure.py`](ds_resources/pressure.py)).
`--no-pressure` 로 끈다.

#### 5. 실행 상태

<a href="docs/assets/readme-launcher-status.jpg"><img src="docs/assets/readme-launcher-status.jpg" width="80%"></a>

1. 오케스트레이터 요약
2. 경로 권고 화면(브라우저로 `/nav/view`)
3. 새로 보기
4. 재시작, 정지
5. 소스별 상태, 입력 fps, 처리 fps, 모델, 실행 위치, 마지막 이유
6. GPU 와 프로세스 번호.

대상, 근거, 오버레이는 실행 중 바로 반영되고, 소스, 기능, 배치를 바꾸면 "적용 대기"가 뜬다.

#### 6. 빌더: 전체 연결을 한눈에

<a href="docs/assets/readme-launcher-builder.jpg"><img src="docs/assets/readme-launcher-builder.jpg" width="80%"></a>

1. 요약(소스, 기능, 준비된 노드, 놓인 단계, 못 놓인 단계)
2. 다시 계산
3. 범례(놓인 단계 실선, 못 놓인 단계 빨간 점선, 함께 쓰는 작업)
4. 소스
5. 기능 카드와 단계별 노드
6. ! 표시는 원래 자리(그 소스의 기기)에 못 놓여 다른 노드가 대신 맡은 단계
7. 노드
8. 누른 것의 상세

#### 7. 확장과 작업

<a href="docs/assets/readme-launcher-extensions.jpg"><img src="docs/assets/readme-launcher-extensions.jpg" width="80%"></a>

1. 소스 추가
2. 모델 추가
3. 지정 탐지 대상 추가
4. 외부 기능 팩 추가
5. 단계(입력, 검사, 설치, 시험, 등록)
6. 검사, 설치, 시험, 등록
7. 외부 기능에는 늘 "성능 보장 안 함" 표시가 붙는다.

외부 기능 팩은 검사에서 라이선스 종류를 보여 주고, 허용형이 아니면 설치할 때 동의를 받는다. 모델 받기, 팩 설치처럼 오래 걸리는 일은 작업 탭에 쌓이고, 런처를 닫아도 계속된다.

## 기능 설명

각 기능은 기기 단계(카메라가 달린 라즈베리파이)와 서버 단계(GPU 서버)로 나뉜다. 모델은 모두 외부 오픈소스이고
([사용한 외부 소스](#사용한-외부-소스)), 기능마다 런처의 모델 슬롯에서 바꿀 수 있다. 결과는 Redis 스트림
`vision_stream:<소스>:<모델>` 과 오버레이 그림, `stream_data/<소스>/<실행>/vision/<모델>/` 에 남는다.
기능 정의는 [`vision/model_registry.yaml`](vision/model_registry.yaml) 의 `functions:` 에 있다.

| 기능 | 하는 일 | 기기 단계 | 서버 단계 |
|------|---------|-----------|-----------|
| 물체 탐지 (`object_detect`, 런처 목록에서는 숨김: 처음 보는 물체 탐지와 같은 YOLOE라 겹침) | 흔한 물체를 빠르게 찾는다 | YOLO26n NCNN (320 입력)으로 1차 거르기 | YOLOE, RF-DETR 등으로 확인 |
| 처음 보는 물체 탐지 (`zeroshot_detect`) | 학습하지 않은 물체를 이름(글)으로 찾는다 | 미리 정한 어휘의 YOLOE-26n (CPU) | YOLOE 텍스트 프롬프트 |
| 지정 물체 탐지 (`targeted_detect`) | 정한 대상만 찾아 근거로 맞는지 판정하고 거리를 잰다 | (선택) 1차 후보 | 탐지기, 후보 넓히기, 근거 모델 |
| 하천 부유물 탐지 (`river_detect`) | 물에 떠내려가는 위험물을 학습 없이 찾는다 | (선택) | 두 갈래 탐지 + 근거 판정 + 거리 |
| 분할 (`segmentation`) | 물체 영역을 픽셀 단위로 나눈다 | YOLO26n-seg (CPU) | 분할 모델 |
| 거리 추정 (`depth_estimate`) | 화면의 거리를 잰다 | 상대 깊이(Depth Anything 3 Small, V2 Small ONNX) | 미터 깊이(Depth Anything 3 Metric, UniDepth) |
| 추적 (`object_track`) | 탐지 결과에 번호와 궤적을 붙인다(탐지를 다시 돌리지 않음) | | ByteTrack, BoT-SORT |
| 재식별 (`reid`) | 다른 장면의 같은 물체를 잇는다 | 경량 임베딩 | 유사도와 증거 융합(LightGlue 등) |
| 근거 설명 (`grounding_explain`) | 판정 근거를 모아 글로 적는다 | 측정값과 특징 | 지정 물체 탐지의 근거 |
| 360 슬라이스 | 360 파노라마를 원근 사진으로 잘라 별도 소스(`cam360_slice`)로 낸다 | | [`e2p/`](e2p/) |
| 스캔 탐지 창구 (`/scan/*`) | 장치를 45° 씩 돌리며 지정 대상의 판정, 방위, 거리를 모은다 | | [`scan_desk.py`](scan_desk.py) |
| 경로 권고 (`nav_suggest`) | 갈 수 있는 바닥과 로봇 명령을 보여 준다(보내지 않음) | 외부 기능 팩 | 외부 기능 팩 |
| 디지털 트윈 지도 (`digital_twin`) | 고른 고정 카메라 전부로 3D 지도 하나를 만들어 새 창에 보여 준다. 같은 줄의 나머지 소스(로봇, 드론, 다른 카메라)는 지도 위에 위치와 지나온 길을 표시(실험) | | RealSense 깊이, 360 카메라는 Depth Anything 3. 로봇 위치는 ALIKED, LightGlue |
| 상황 분석 (`vlm`) | 고른 소스의 최근 장을 글로 적는다(사람, 장애물, 위험 요소). 런처가 창 하나를 띄우고 결과는 `vlm_stream:<소스>` | | Qwen3-VL-2B ([`vision/vlm_describe.py`](vision/vlm_describe.py)) |

런처의 기능 목록에는 실제로 도는 기능만 나온다. 움직임 제어, 긴급정지, 센서 수집, SLAM, 이동 예측, 경로 계획, 다중 로봇 배정,
이동 실행 같은 기능은 배치 규칙(어디서 돌아야 하는지)만 정의되어 있고 실행체는 없다(레지스트리의 "계약만"). 실행체를 붙이면
같은 배치 규칙으로 놓이고 목록에 나온다. 모델 받기와 갱신은 런처의 모델 탭과 `tools/fetch_models.py`, 지정 대상 학습은
`vision/train_custom_pe.py` 가 맡는다.

#### 지정 물체 탐지와 근거 카드

대상(예: person, door, chair, 사용자가 더한 대상)마다 근거를 모아 0~100 점으로 판정한다. 대상 정의는
[`vision/assets/targets/`](vision/assets/targets/)의 JSON 이다.

- 점수 근거: 탐지기(이름으로 찾기), 글 설명(CLIP), 특징 사전(CLIP), 기준 사진(CLIP), 형상, 색상
- 관문 근거: 다른 탐지기와 겹침(OVD, Grounding DINO), CLIP 색, CLIP 모양, 채도, 색상 H, 종횡비, 바닥 위치
- 거부 근거: 크기 거부(거리 모델로 잰 실제 크기가 대상과 맞지 않으면 버림)
- 거리: 거리 모델(Depth Anything 3 Metric 또는 UniDepth)

판정된 물체 위에 마우스를 올리면 근거 카드가 뜬다. 카드에는 점수, 근거마다의 기여(막대와 %), 근거 내용, 거리, 쓴 모델이
나온다. 데이터 서버의 `http://<이 PC>:<포트>/vision/view?model=targeted` 에서 볼 수 있고, `&cards=always` 를 붙이면
모든 판정 카드를 늘 띄운다. 런처 오버레이 탭의 카드(끔, 마우스 올릴 때, 항상)도 같은 설정이다.

<a href="docs/assets/readme-cards-targeted.jpg"><img src="docs/assets/readme-cards-targeted.jpg" width="66%"></a>

*로봇(Go1) 카메라에서 chair 를 58/100 으로 판정한 근거 카드: 탐지기 43%, 글 설명 60%, 특징 78%, 형상 100%, 크기 거부 통과, 거리 4.1 m.*

#### 하천 부유물 탐지와 근거 카드

드론이나 고정 카메라 영상에서 물에 떠내려가는 위험물(예: 부탄가스 캔, 나무 상자 지뢰)을 학습 없이 찾는다.

1. 두 갈래로 후보를 찾는다: YOLOE 텍스트 프롬프트(대상 이름)와 YOLOE 프롬프트 없는 모델(처음 보는 것)
2. 미끼 프롬프트(스티로폼, 나무판, 돌, 풀 등 비슷하게 생긴 것)에 더 맞는 후보는 뺀다
3. 근거로 대상별 점수를 낸다: 탐지기, 재질 규칙, 구조 규칙, 기준 사진 유사도(CLIP 프로토타입)
4. 거리를 잰다: 지상은 UniDepth, 드론(항공)은 AerialMetric

단서 선언은 [`vision/assets/hazard_cues.json`](vision/assets/hazard_cues.json), 근거 카드를 그리는 쪽은
[`vision/hazard_overlay.py`](vision/hazard_overlay.py)다. 기준 사진 유사도에 쓰는 프로토타입
(`vision/assets/butane_ref/prototypes.npz`)은 현장 사진에서 만든 것이라 저장소에 없다. 없으면 그 근거만 빠지고
나머지 근거로 판정한다(만드는 법: [`vision/assets/butane_ref/README.md`](vision/assets/butane_ref/README.md)).

<a href="docs/assets/readme-cards-river.jpg"><img src="docs/assets/readme-cards-river.jpg" width="98%"></a>

*하천 부유물 탐지의 근거 카드(`cards=always`): 후보마다 대상별 점수(나무 상자 지뢰, 부탄가스 캔)와 탐지기, 재질, 구조, 기준 사진 근거, 거리.*

## 사용한 외부 소스

데이터 스트림의 기능은 아래 외부 오픈소스를 사용한다. 모델과 코드는 저장소에 넣지 않고 설치 때 원래 배포처에서 받는다.
라이선스는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

| 기능 | 사용한 외부 소스 | 저장소 |
|------|------------------|--------|
| 물체 탐지, 처음 보는 물체 탐지, 분할, 추적(BoT-SORT, ByteTrack) | YOLO26, YOLOE, YOLO-World (Ultralytics) | <https://github.com/ultralytics/ultralytics> |
| 물체 탐지(선택) | RF-DETR (Roboflow) | <https://github.com/roboflow/rf-detr> |
| 지정 대상 판정 | CLIP (OpenAI), Grounding DINO (IDEA-Research) | <https://github.com/openai/CLIP>, <https://github.com/IDEA-Research/GroundingDINO> |
| 거리 추정, 360 카메라 지도 | Depth Anything 3 (ByteDance Seed), UniDepth | <https://github.com/ByteDance-Seed/Depth-Anything-3>, <https://github.com/lpiccinelli-eth/UniDepth> |
| 하천 부유물 탐지(항공 깊이) | AerialMetric (MoGe-2) | <https://github.com/kuieless/AerialMetric> |
| 재식별 | LightGlue, SuperPoint (ETH CVG) | <https://github.com/cvg/LightGlue> |
| 상황 분석 | Qwen3-VL | <https://github.com/QwenLM/Qwen3-VL> |
| 경로 권고 | TwinLiteNet+, CityWalker (외부 기능 팩) | <https://github.com/chequanghuy/TwinLiteNetPlus>, <https://github.com/ai4ce/CityWalker> |
| 로봇 위치 특정(실험) | ALIKED, LightGlue | <https://github.com/Shiaoming/ALIKED>, <https://github.com/cvg/LightGlue> |
| RealSense 깊이 | Intel RealSense SDK | <https://github.com/IntelRealSense/librealsense> |
| 3D 창 | Rerun | <https://github.com/rerun-io/rerun> |
| 파이 작업 배치 | k3s | <https://github.com/k3s-io/k3s> |

## 기능 확장

코드를 고치지 않고 설정 파일이나 런처로 더하는 것이 기본이다. 고쳐야 할 곳은 아래와 같다.

#### 기기(소스) 더하기

런처 확장 탭의 소스 추가나 [`tools/source_add.py`](tools/source_add.py)가 `config/sources.json` 에 적는다. 데이터 서버는 기본 소스표에
이 파일을 더해 포트를 연다([`server_stream_multi_source.py`](server_stream_multi_source.py)):

```python
SOURCES = {"cam360": 10001, "drone": 10002, "robot1": 10003, "ep-001": 10004,
           "realsense": 10005, "cam360_slice": 10006, "a2": 10007,
           "pi11": 10008, "pi12": 10009, "pi13": 10011,
           "drone2": 10012}
USER_SOURCES = settings.load_user_sources()      # config/sources.json
for _n, _v in USER_SOURCES.items():
    SOURCES.setdefault(_n, int(_v["port"]))
```

#### 이동 로봇 더하기

로봇마다 코드를 쓰지 않는다. 범용 MQTT 어댑터([`ds_resources/robots/mqtt_command.py`](ds_resources/robots/mqtt_command.py))에
로봇별 설정을 준다. 예시는 [`config/robots.example.json`](config/robots.example.json), 설명은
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

`capabilities` 의 `locomotion` 이 있는 로봇만 경로 권고 명령의 대상이 된다. 명령 메시지 틀(protobuf 필드 번호 등)은 같은 파일의
`_protocols` 에 있다.

#### 모델 더하기

[`vision/model_registry.yaml`](vision/model_registry.yaml) 의 `models:` 에 항목 하나를 쓰고, 실행기가 없으면
[`vision/runners/`](vision/runners/)에 하나 더한다(계약: [`vision/runners/README.md`](vision/runners/README.md)).
받을 곳(`source`)을 적으면 설치 파일과 [`tools/fetch_models.py`](tools/fetch_models.py)가 원래 배포처에서 받는다:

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

#### 외부 기능 팩

[`extensions/_template/`](extensions/_template/)을 `extensions/<id>/` 로 복사해 `manifest.yaml` 과 `adapter.py` 를 채운다.
팩은 자기 venv 에서 따로 돌고 정해진 입출력(Redis 스트림)으로만 이야기한다([`docs/외부_기능_팩_만들기.md`](docs/외부_기능_팩_만들기.md)):

```python
class Adapter:                                   # extensions/_template/adapter.py
    def __init__(self, cfg, pack_dir):
        self.reach = float(cfg.get("reach", 0.45))

    def step(self, frame_bgr, ctx):              # 한 장 → 권고 결과
        h, w = frame_bgr.shape[:2]
        ...
        return {"waypoints": None, "image_path": path, "confidence": 0.0}

    def close(self):
        pass
```

```
./venv/bin/python -m ds_resources.extensions check extensions/my_pack     # 라이선스 종류와 칸 검사
./venv/bin/python -m ds_resources.extensions install my_pack [--accept-license]
./venv/bin/python -m ds_resources.extensions test my_pack
./venv/bin/python -m ds_resources.extensions register my_pack             # 기능 탭에 보인다
```

#### 런처 화면 고치기

화면은 부품 파일([`tools/launcher/parts/`](tools/launcher/parts/), 번호순으로 읽힘)로 나뉘고, 본문은 `Part-Hook "이름"` 자리에서
부품을 부른다. 색은 [`05_theme.ps1`](tools/launcher/parts/05_theme.ps1)의 `$Theme` 토큰만 쓴다. 화면을 바꾼 뒤에는 자체 시험으로
확인한다:

```
powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "$env:DS_LAUNCHER_SELFTEST=1; & tools\launcher\launcher.ps1"
```

#### 디지털 트윈 지도

런처 기능 탭에서 "디지털 트윈 지도"를 고르고 고정 카메라(`cam360`, `realsense`) 칸에 체크하면, 실행 때 지도 하나를 짓는 3D 창이
뜬다. 첫 고정 카메라(`cam360` 이 있으면 `cam360`)가 지도 좌표를 정하고, 나머지 고정 카메라는 특징점 매칭으로 그 지도에 놓아 같은
지도에 더한다([`ds_resources/twin/multi.py`](ds_resources/twin/multi.py)). 자동으로 맞지 않으면 `config/twin_poses.json` 에
자세(4×4)를 적는다. 같은 줄의 나머지 소스(로봇, 드론, 다른 카메라)는 지도 위에 위치와 지나온 길을 표시한다(실험). 카메라 모델은
`config/robots*.json` 의 `camera` 칸이고(Go1 은 어안 170° 를 120° 로 펼침, RoboMaster EP 는 95°), 없으면 화각 90° 원근으로
본다. 화각이 틀리면 로봇 위치가 1 m 넘게 어긋나므로 로봇을 더할 때 확인한다. 런처 쪽은
[`tools/launcher/parts/75_twin.ps1`](tools/launcher/parts/75_twin.ps1), 위치 특정은
[`ds_resources/twin/localize.py`](ds_resources/twin/localize.py)다. 3D 창은 `requirements/twin-viewer.txt`, 로봇 위치는
`requirements/twin-match.txt` 를 따로 깐다(`.venvs/twin`, `.venvs/match`). RealSense 지도는 pi6 에서 깊이 송출
(`realsense_work/rs_capture.py --serve 8092`)이 돌아야 한다.

지도는 시간에 따른 변화도 따라간다([`scene_layers.py`](ds_resources/twin/scene_layers.py),
[`scene_objects.py`](ds_resources/twin/scene_objects.py)). 고정 카메라의 화소마다 배경 깊이를 두고, 더 가까운 것이 오래
머물면 배경이 된다. 다만 사람이나 위치를 아는 로봇은 배경이 되지 않는다. 바닥 위 덩어리는 물체로 따라가며 상태(배경, 머묾,
이동 중, 이동 물체)와 근거(사람 탐지, 로봇 위치, 혼자 이동, 반복 이동, 다시 봄)를 붙인다. "옮겨짐", "이동 물체로" 같은 사건은
`twin_stream` 의 kind `objects` 와 3D 창의 "변화 기록" 칸에 나온다. `--no-scene-objects` 로 끈다.

지도는 실행 중에, 그리고 끝날 때 저장된다([`persist.py`](ds_resources/twin/persist.py),
[`mapstore.py`](ds_resources/twin/mapstore.py)). 맵마다 `maps/<zone>/<map_id>/` 폴더 하나에 배경 점, 화소별 배경 층, 장면
물체, 키프레임, ROS map_server 형식의 2D 이동 지도가 들어간다(빈 곳은 카메라와 본 점 사이의 광선으로도 채운다). `--resume`
은 가장 최근 맵을 불러 키프레임 매칭으로 카메라를 다시 찾고, 카메라가 그대로인지, 옮겨졌는지(지도를 다시 놓음), 다른 곳인지(새
맵)를 알린다. `--checkpoint-every` 는 저장 간격, `--no-save-map` 은 저장을 끈다.

작업본(`work/`)은 저절로 갱신되고, 확정 판(`versions/vNNNN`)은 사람만 만든다([`mapconfirm.py`](ds_resources/twin/mapconfirm.py)).
저장할 때마다 완성도(사각지대, 소스가 본 칸, 배경 층, 배치 안정성)를 잰다. 지도가 안정되고 충분히 채워지면, 또는 더
나아지지 않으면 마지막 확정 판과 달라진 곳 그림과 함께 제안을 쓰고 kind `map_proposal` 로 알린다. 확정과 거절은
`python -m ds_resources.twin.mapconfirm confirm --zone <zone> --by <이름>` 또는 웹 페이지에서 Redis 스트림
`twin_map_cmd:<zone>` 으로 한다. `--resume confirmed` 는 마지막 확정 판에서 시작한다.

옮겨진 가구 같은 변화는 사건 카드가 된다([`events.py`](ds_resources/twin/events.py)). 전과 지금 사진 한 쌍과 판단의 근거
숫자(깊이 차, 이동 거리, 면적)를 맵 폴더의 `events.jsonl` 에 남긴다. 사람은 사진을 남기지 않는다. 작업자
([`vision/twin_vlm_notes.py`](vision/twin_vlm_notes.py))가 Qwen3-VL 로 사진 쌍마다 짧은 설명을 붙인다. 설명만 하고 판정은 하지
않으며, 서버 부하 단계가 높으면 미루고, kind `event_note` 는 1분에 6건까지만 낸다.

사람과 로봇은 맵 폴더의 `tracks/` 에 궤적으로 쌓인다([`tracks.py`](ds_resources/twin/tracks.py)). 비전 추적, 움직이는 장면
물체, 로봇 위치를 사람이나 로봇마다 궤적 하나로 잇는다. 위치와 움직임만 남기고 영상은 남기지 않는다. 사람 번호는 실행마다
새로 매기고, 사람 궤적은 30일 뒤 지우며, 통계(머무는 곳, 드나드는 곳, 걷는 속도, 붐비는 시간)는 남긴다.
`python -m ds_resources.twin.tracks summary --png heat.png` 로 요약과 열지도를 본다. `--no-tracks` 로 끈다.

트윈 실행의 다른 선택: `--wifi <기기>` 는 Wi-Fi 신호를 읽어 연결 품질과 약한 구역을, `--coverage-every` 는 바닥 칸마다 얼마나
잘 보이는지(예상 위치 오차)를 보여 준다. `--no-robot-points` 는 로봇 영상을 위치에만 쓴다.

고정 카메라마다 Provider 하나([`ds_resources/twin/providers/`](ds_resources/twin/providers/))가 같은 지도 계약(`twin_stream`)을
쓴다([`docs/디지털_트윈_지도.md`](docs/디지털_트윈_지도.md)).

## 문제 해결

| 보이는 것 | 볼 곳 | 할 일 |
|-----------|-------|-------|
| 점검 줄이 주황이나 빨강 | `./venv/bin/python -m ds_resources.cli preflight --json` | 나온 `issues[].id` 로 `cli fix <id>` 를 돌리거나 런처의 "고치기" |
| 소스가 흐림, "안 닿음" | 소스 탭의 "안 닿는 이유", `config/hosts.json` | 기기 전원, Tailscale, 주소. 기기의 `http://<주소>:8090/stream/1` 이 열리는지 |
| 상태가 "입력 대기" | `http://127.0.0.1:<포트>/health` 의 `frames` | 0 이면 기기 송출 프로그램(`picam_work/`, `realsense_work/`)을 확인 |
| 비전 결과가 안 나옴 | `redis-cli -p 6380 xlen camera_stream:<소스>`, `xlen vision_stream:<소스>:<모델>` | 영상은 있는데 결과가 없으면 `state/logs/` 의 단위 로그 |
| 배치 "GPU 메모리 부족" | `cli plan ... --json` 의 `refused[].reason` | 대상, 근거를 줄이거나 거리 측정을 끈다. GPU 실측은 `state/resource_memory.json` |
| 빌더에 빨간 점선이나 ! | 빌더 상세, `cli status --json` 의 단위별 `state` | 수동 배치로 다른 기기, 또는 그 기기의 자원 한도 조정 |
| 파이 작업이 안 뜸 | `kubectl get pods -A`, [`orchestrator/cluster/smoke_test.sh`](orchestrator/cluster/smoke_test.sh) | 노드가 Ready 인지, 사설 레지스트리(:5000)에 이미지가 있는지 |
| 외부 기능 팩이 안 돔 | `state/logs/cpu-<기능>.device@<소스>-*.log`, Redis `ext_telemetry:<팩>:<소스>` | `extensions test <팩>` 으로 한 장만 돌려 본다 |
| "라이선스 동의가 필요합니다" | `extensions check <팩> --json` 의 `licenses` | 조건을 확인한 뒤 `install --accept-license` 또는 런처 동의 창 |
| 트윈 지도 "깊이 송출을 켜지 못함" | 트윈 창의 마지막 줄, 파이의 `/tmp/ds_rgbd_serve.log` | RealSense 깊이 송출(`realsense_work/rs_capture.py --serve 8092`)은 러너가 SSH 키로 켠다. 키가 없으면 파이에서 직접 켠다 (`DS_PI_USER` 로 사용자 변경) |
| `--resume` 이 새 맵으로 시작("못 찾음") | 카메라가 같은 방에 있는지, 바닥을 찾았는지 | 키프레임 매칭이 모자람(서로 맞는 답 3개가 필요). 더 오래 돌리거나, 방이 정말 바뀌었으면 새 맵으로 |
| 3D 창이 안 뜸 | `.venvs/twin/` 이 있는지 | `requirements/twin-viewer.txt` 를 따로 깐다. 창 없이 `--viewer` 를 빼고 지도만 |
| 런처가 멈춘 것 같음 | `/tmp/ds_launcher/*.pid`, 각 창(데이터 서버, 오케스트레이터)의 마지막 줄 | 런처를 다시 열면 실행 중인 것을 이어받는다 |

오케스트레이터 상태와 단위별 기록은 `state/orchestrator_state.json`, 사건은 Redis 스트림 `orchestration_stream` 에 남는다.
시험은 `./venv/bin/python -m pytest` (가중치가 필요한 시험은 받은 뒤에 돈다).

## 포트

| 포트 | 서비스 | 쓰는 쪽 |
|------|--------|---------|
| 10001 ~ 10012 | 데이터 서버, 소스마다 하나(cam360 10001, drone 10002, robot1 10003, ep-001 10004, realsense 10005, cam360_slice 10006, a2 10007, pi11 10008, pi12 10009, pi13 10011, drone2 10012) | 기기 송출, 브라우저, 가시화 |
| 6380 | Redis 스트림(`camera_stream:*`, `state_stream:*`, 결과, 오케스트레이터 사건) | 비전, 파이 기기 단계, 가시화 |
| 10080 | 웹 런처 | 운영자 |
| 5000 | 사설 컨테이너 레지스트리 | k3s 파이 노드 |
| 9090 | 디지털 트윈 웹 뷰어(`--web` 일 때만) | 운영자 |

## 보안

데이터 스트림은 모든 기기가 믿을 수 있는 사설망(Tailscale) 안에 있다고 가정한다. Redis(6380)는 비밀번호가 없어서
루프백과 Tailscale 쪽에만 연다. 데이터 서버 포트도 인증이 없다. 이 포트들을 인터넷에 열지 않는다.
웹 런처와 경로 권고 화면은 Host 헤더를 검사한다(루프백, 이 기기 이름, `DS_WEB_ALLOWED_HOSTS`).
경로 권고는 로봇에 명령을 보내지 않는다.

## 갤러리

#### 디지털 트윈 지도

*RealSense 한 대로 만든 방 지도(왼쪽: 한 장, 오른쪽: 여러 장을 합친 지도)와 실시간 3D 창(Rerun).*

<a href="docs/assets/readme-twin.jpg"><img src="docs/assets/readme-twin.jpg" width="98%"></a>

<a href="docs/assets/readme-twin-viewer.jpg"><img src="docs/assets/readme-twin-viewer.jpg" width="66%"></a>

*360 카메라 한 대로 만든 지도(깊이: Depth Anything 3).*

<a href="docs/assets/readme-twin-360.jpg"><img src="docs/assets/readme-twin-360.jpg" width="49%"></a>

*실험: 360 카메라 지도 위 RoboMaster EP 의 위치와 이동 경로(점)와 시선(화살표). EP 카메라 영상을 지도에 특징점 매칭(ALIKED,
LightGlue)으로 맞췄다. 오른쪽은 EP 영상에서 찾은 문(노란 상자)과 추정한 자세로 예측한 문 방향(초록 선). 방향은 맞지만
위치는 앞뒤로 불확실하다.*

<a href="docs/assets/readme-twin-robot.jpg"><img src="docs/assets/readme-twin-robot.jpg" width="98%"></a>

*실험: 여러 카메라를 한 지도에. 360 카메라 지도(5장)에 RealSense 를 특징점 매칭(LightGlue)으로 자동으로 놓고, 두 카메라에서 켠
탐지 기능의 결과를 지도 위 이름으로 표시했다(주황: 360 카메라, 파랑: RealSense). 탐지 상자 중심을 그 카메라의 지도 자세로
광선으로 바꾸고, 거리가 있으면 그 거리, 없으면 광선에 닿는 지도 점에 놓는다.*

<a href="docs/assets/readme-twin-360-realsense.jpg"><img src="docs/assets/readme-twin-360-realsense.jpg" width="49%"></a>
<a href="docs/assets/readme-twin-robots-labels.jpg"><img src="docs/assets/readme-twin-robots-labels.jpg" width="49%"></a>

*위에서 본 360 카메라 주변(파랑: RealSense 가 더한 점, 왼쪽: 장마다의 깊이, 오른쪽: 시간 융합한 깊이). 오른쪽 그림은 로봇
카메라의 저장된 장을 같은 지도에서 위치 특정하고(바닥 위 카메라 높이로 묶은 PnP) 그 탐지 이름을 올린 것이다(보라: RoboMaster EP).*

<a href="docs/assets/readme-twin-realsense-top.jpg"><img src="docs/assets/readme-twin-realsense-top.jpg" width="98%"></a>

#### 경로 권고

*RoboMaster EP 카메라 영상 위 주행 가능 영역(TwinLiteNet+ 외부 기능 팩)과 공통 프로토콜로 옮긴 명령. 명령은 보내지 않는다.*

<a href="docs/assets/readme-path.jpg"><img src="docs/assets/readme-path.jpg" width="66%"></a>

#### 외부 모델로 한 탐지

*왼쪽: Ultralytics YOLOE 로 한 처음 보는 물체 탐지(RealSense 영상). 오른쪽: 지정 대상(소화기)을 8방향에서 찾은 스캔.
탐지 모델은 외부 모델이다.*

<a href="docs/assets/readme-detect.jpg"><img src="docs/assets/readme-detect.jpg" width="49%"></a> <a href="docs/assets/readme-scan.jpg"><img src="docs/assets/readme-scan.jpg" width="49%"></a>

## 라이선스

Copyright (c) 2026 Sysailab, Hanbat National University, and Physical-Project-mk2 contributors

메인테이너: @JNY03 (데이터 스트림)

라이선스: MIT. 전문은 [LICENSE](LICENSE). 모델 가중치와 외부 코드는 저장소에 넣지 않고 설치 때 원래 배포처에서 받으며,
각자의 라이선스를 따른다. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
