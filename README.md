# 피지컬팀 MK2 — 로봇 임무 관제 웹 (Robot-FMS)

로봇 · 드론 임무를 **말로 만들고, 사람이 승인해 실행하고, 한 화면에서 따라가며 디버깅하는** 관제 웹이다.
임무는 마일스톤 → 태스크 그래프로 펼쳐지고, 장비 상태 · 명령 · 영상 · 탐지 결과가 그 그래프의 노드에 붙어
**계층과 시간축이 한 화면에** 놓인다.


---

## 할 수 있는 것

| 기능 | 내용 |
|---|---|
| **말로 임무 만들기** | 발화 패널에서 녹음하면 STT(faster-whisper)가 글로 바꾼다. 문장이 대본 라이브러리(`viz-debugger/scenarios/`)에 맞으면 그 대본을, 아니면 로컬 LLM 생성 서비스(`gen-lab/`)가 임무를 만든다. 인식 결과는 고칠 수 있고 원문과 수정본을 둘 다 남긴다 |
| **승인 뒤 실행** | 계획은 제안 카드로 뜨고, 사람이 승인해야 장비로 명령이 나간다. AI 가 만든 임무는 액션 아이템을 걸음으로 실행하고, 값은 승인 칸에서 사람이 채운다 |
| **노드 캔버스** | 마일스톤 목록 → 태스크 그래프. 팔레트의 뷰 노드(장치 · 위험 / 제어 / 지표 / 영상)를 태스크에 이으면 그 태스크의 장비 · 구간이 곧 조회 범위가 된다. 더블클릭으로 그 자리에서 확대한다 |
| **실제 장비** | Go1 · RoboMaster EP 같은 로봇과 드론에 명령을 보내고 상태 · 카메라를 받는다. 끌어 놓은 하드웨어 카드가 그 임무를 모는 로봇이 된다. 비상 정지가 있다 |
| **객체 탐지** | 데이터 스트림(`Data_stream` 브랜치)의 추론 스트림을 영상 위에 그린다. 장치를 45° 씩 돌리며 찾는 **스캔 탐지**, 장비별 탐지 모델 · 실행 위치를 보여 주는 **객체 탐지 상태판**이 있다 |
| **임무 이력 · 다시보기** | 판마다 임무 정의 · 진행 기록 · 탐지 그림이 남고, 같은 화면으로 되감아 본다. 임무 이력 서버(`Backend` 브랜치)에 올려 다른 기기에서도 연다 |
| **연결 관리** | 브로커 · 추론 스트림 · 임무 이력 서버 · 생성 서비스 주소를 화면 상단 `⇄ 연결 관리` 에서 정한다 |
| **한국어 / English** | 화면 글을 두 언어로 바꾼다 |

장비나 다른 서비스가 없어도 화면은 뜬다. 목 게이트웨이가 데이터를 흘리고, 남이 줄 데이터 자리는
「연결 예정」 카드로 무엇을 · 누가 보내야 하는지 보여 준다.

---

## 빠른 시작

**Node.js 22.18 이상**(24 권장)이 필요하다. 게이트웨이가 `.ts` 파일을 그대로 실행하기 때문이다.

```bash
git clone -b Robot-FMS https://github.com/khw18033/hbnu-capstone-physical.git
cd hbnu-capstone-physical/viz-debugger
npm install
npm run dev
```

브라우저로 `http://localhost:5174` 를 연다. `npm run dev` 하나가 넷을 띄운다.

| 포트 | 무엇 | 조건 |
|---|---|---|
| 8790 | 게이트웨이(목 데이터 · 장비 중계 · 임무 기록 창구) | 늘 |
| 5174 | 화면(Vite) | 늘 |
| 8801 | STT 서비스 | `viz-debugger/stt/.venv` 가 있을 때 |
| 8802 | 생성 서비스(gen-lab). 그 안의 `llama-server` 는 8803 | `gen-lab/.venv` 가 있을 때 |

STT · 생성은 파이썬 환경이 없으면 콘솔에 `[stt]` · `[generate]` 한 줄을 남기고 건너뛴다. 화면에서는 그 기능만 꺼지고,
문장을 직접 넣는 길은 열려 있다.

**`npm` 을 못 찾는다고 하면** — 설치 뒤 **터미널을 닫았다 다시 연다**(열려 있던 창은 옛 PATH 를 들고 있다).
`node -v` · `npm -v` 로 확인하고, `node` 만 되면 같은 설치 파일로 복구(Repair)를 한 번 더 돌린다. nvm 을 쓰면 `nvm use 24`.

### 런처로 띄우기 (Windows)

| 파일 | 하는 일 |
|---|---|
| **`viz-dev.exe`** | 더블클릭 하나로 위 넷을 띄운다. 처음 한 번은 두 `.venv` 와 패키지, `gen-lab/vendor/` 의 llama.cpp(GPU 가 있으면 CUDA 빌드), 비어 있으면 Qwen3 4B 가중치(2.5 GB)까지 받는다. Node.js 는 미리 설치한다 |
| **`gen-lab-server.exe`** | 생성 서비스(8802)만 띄운다. GPU 가 큰 PC 에 생성을 맡길 때 그 PC 에서 연다. GPU 메모리 8 GB 이상이면 Qwen3 8B 를 받고, 그 PC 의 Tailscale 주소를 창에 보여 준다. 관제 PC 는 그 주소를 발화 패널의 「생성 서비스 주소」 칸에 넣는다 |

같은 PC 에서 둘을 함께 켜면 8802 가 겹친다. 런처 소스는 `viz-debugger/scripts/launcher/` 의 `VizDev.cs` · `GenLab.cs` 이고, 고쳤으면 파일 머리의 한 줄로 다시 빌드한다.

---

## STT · 생성 직접 준비하기

런처를 쓰지 않을 때의 절차다. 아래 명령은 cmd 와 PowerShell 양쪽에서 된다(PowerShell 에서는 `curl` 대신 `curl.exe`).

### 먼저 깔 것

| 무엇 | 왜 | 확인 |
|---|---|---|
| **Python 3.10 이상, 64비트** | 두 서비스 다 FastAPI 다 | `py -0p` |
| **Microsoft Visual C++ 재배포 패키지 (2015–2022, x64)** — [받기](https://aka.ms/vs/17/release/vc_redist.x64.exe) | STT 엔진(CTranslate2)이 이 DLL 을 쓴다 | 아래 STT 확인 한 줄 |
| NVIDIA 드라이버 *(있으면)* | 없으면 STT 는 CPU 로, 생성은 CPU 빌드로 돈다 | `nvidia-smi` |

### STT

```bat
cd viz-debugger\stt
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -c "import service; print(service.engines.load_errors())"
```

마지막 줄이 `[]` 를 찍어야 엔진이 붙은 것이다. 폴더 이름은 정확히 `viz-debugger\stt\.venv` 여야 한다.
첫 인식 때 모델(`large-v3-turbo`, 1.5 GB 안팎)을 받으므로, 시연 전에 인터넷이 되는 곳에서 한 번 녹음해 둔다.
자세한 것은 [`viz-debugger/stt/README.md`](viz-debugger/stt/README.md).

### 생성

```bat
cd gen-lab
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

이것만 하면 **스텁**(연결만 되고 답은 모델이 낸 것이 아님)으로 뜬다. 실제 모델은 `llama-server` 와 가중치를
`gen-lab\vendor\` · `gen-lab\models\` 에 받아야 한다. GPU 가 있으면 [`gen-lab/README.md`](gen-lab/README.md) 의 CUDA 절차를,
없으면 CPU 빌드를 받는다(`gen-lab\` 에서):

```bat
mkdir vendor\llama.cpp
mkdir models
curl.exe -L -o vendor\llama.zip https://github.com/ggml-org/llama.cpp/releases/download/b10825/llama-b10825-bin-win-cpu-x64.zip
tar -xf vendor\llama.zip -C vendor\llama.cpp
curl.exe -L -o models\Qwen3-4B-Q4_K_M.gguf https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf
vendor\llama.cpp\llama-server.exe --version
```

떴는지는 `http://127.0.0.1:8802/generate/health` 로 본다. `engine` 이 `llama.cpp` 이고 `binary_present: true` 면 된다.
모델은 첫 생성 요청 때 올라가므로 첫 건은 오래 걸린다. 생성만 따로 띄우려면 `viz-debugger\` 에서 `npm run dev:generate`.

### 막혔을 때

| 보이는 것 | 원인 | 대처 |
|---|---|---|
| `POST /stt/transcribe` **503** · 「등록된 STT 엔진이 없다」 | 서비스는 떴는데 엔진을 못 불렀다 | 위 `load_errors()` 한 줄로 사유를 본다 |
| `No module named 'faster_whisper'` | `.venv` 없이 PATH 의 python 으로 떴거나 설치가 중간에 실패했다 | `viz-debugger\stt\.venv` 를 만들고 설치 출력 끝을 읽는다 |
| `DLL load failed while importing …` | Visual C++ 재배포 패키지가 없다 | 설치 → 터미널을 다시 열고 `npm run dev` |
| `No matching distribution found for ctranslate2` | 32비트이거나 너무 새 파이썬이다 | 64비트 3.10 으로 `.venv` 를 다시 만든다 |
| 첫 인식이 **500** 이고 HuggingFace · connection 이 보인다 | 모델을 못 받았다 | 인터넷이 되는 곳에서 한 번 녹음한다 |
| 생성 「서비스가 떠 있지 않습니다 (…:8802)」 | `gen-lab\.venv` 가 없다 | 위 절차로 만들고 `npm run dev` → F5 |
| `[generate] 종료(코드 1)` | 8802 를 다른 프로세스가 쓰고 있다 | 따로 띄운 gen-lab 창을 닫는다 |
| `llama-server 가 뜨지 못하고 종료했습니다` | 대개 VRAM 부족 | 4B 로 바꾸거나 같은 창에서 `GEN_LAB_NGL=20` 을 주고 다시 |
| `failed to load model` 인데 파일은 있다 | 경로의 한글 | 가중치를 영문 경로로 옮기고 `GEN_LAB_MODEL_DIR` 지정 |
| 포트 8803 을 다른 `llama-server` 가 잡고 있다 | 앞선 실행의 남은 프로세스 | cmd `taskkill /IM llama-server.exe /F` · PowerShell `Get-Process llama-server \| Stop-Process` |

화면의 발화 패널은 닿지 않은 서비스를 3초마다 다시 확인하므로, 서비스를 나중에 띄워도 다시 붙는다.

---

## 다른 브랜치와 잇기

| 브랜치 | 이 웹이 받는 것 | 화면에서 |
|---|---|---|
| `Hardware` | 로봇 노드의 상태 · 명령 응답(MQTT), 카메라 영상 | 연결 관리의 브로커 · 카메라 주소 |
| `Data_stream` | 영상 · 객체 탐지 추론 스트림(소스별 포트 10001~), 스캔 탐지 창구 `/scan/*`, 탐지 모델 배치 | 연결 관리의 「객체 탐지 추론 스트림」 |
| `Backend` | 임무 이력 서버(:8850) — 판 저장 · 목록 · 다시보기 | 연결 관리의 임무 이력 서버 주소 |

임무 이력 서버가 없으면 기록은 이 PC 의 `mission-history/`(저장소 루트, git 에 안 올라감)에 판마다 쌓인다.
다른 기기에서 쌓인 기록은 `npm run history:push` 로 서버에 올리고, `npm run history:check` 로 서버가 규약대로 답하는지 본다.
서버 없이 시험하려면 `npm run history:mock`, 스캔 탐지 창구 없이 시험하려면 `npm run scan:mock` 을 띄운다.

---

## 폴더

| 폴더 | 무엇이 있나 |
|---|---|
| [`viz-debugger/`](viz-debugger/) | **관제 웹 본체.** 화면(`src/`) · 게이트웨이(`gateway/`) · 대본(`scenarios/`) · 검사와 도구(`scripts/`) · STT 서비스(`stt/`) · 드론 쪽 코드(`drone/`) |
| [`web-dashboard/`](web-dashboard/) | 데이터 레이어와 목 게이트웨이의 기준선. 관제 웹이 목 게이트웨이와 장비 목록(`mock-gateway/registry.json`)을 여기서 읽는다 |
| [`gen-lab/`](gen-lab/) | 발화에서 임무 객체를 만드는 생성 서비스(llama.cpp) · 채점용 정답 세트(`goldset/`) |
| [`stt-lab/`](stt-lab/) | STT 엔진 · 모델을 같은 오디오로 비교하는 실험 하네스 |
| [`contracts/`](contracts/) | 파트 간 JSON 스키마와 예제, 검증 스크립트 |
| [`places/`](places/) · [`equipment/`](equipment/) | 장소 계약(좌표와 의미) · 장비 목록 |
| `door_example/` | 문 · 받침대 탐지 예시 판(화면의 예시 자료) |

---

## 검사

```bash
cd viz-debugger
npm run typecheck
npm run build
npm run verify:scenario        # 그 밖의 verify:* 는 package.json 에 있다
```

`verify:*` 검사는 화면 · 게이트웨이 · 명령 경로 · 임무 기록 · 탐지 · 다국어 등을 하나씩 잡고, 대부분 검사를 무력화한
사본이 실패로 잡히는지(음성 대조군)까지 확인한다. 자세한 것은 [`viz-debugger/README.md`](viz-debugger/README.md).
