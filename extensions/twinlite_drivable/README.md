# twinlite_drivable — TwinLiteNet+ 주행 가능 영역 (nav_suggest 의 둘째 Provider)

**경로 권고(nav_suggest)** 기능에 붙는 외부 기능 팩이다. 카메라 한 대만 있으면 되고, 로봇을 움직이지 않는다
(결과는 늘 `advisory: true`). 목적은 **우리 확장 구조의 범용성 입증**이다 — 같은 capability 에 다른 Provider 를,
그리고 GPU 서버가 아닌 **파이 CPU(기기 단계)** 에서 돌린다. 성능은 보장하지 않는다(`warranty: none`).

| | |
|---|---|
| 원본 | [chequanghuy/TwinLiteNetPlus](https://github.com/chequanghuy/TwinLiteNetPlus) @ `90f1b86` |
| 라이선스 | 코드 **MIT** ([LICENSE](https://github.com/chequanghuy/TwinLiteNetPlus/blob/main/LICENSE)) · 가중치 **MIT** (README 「Pre-trained Model」 작성자 배포, 별도 라이선스 없음 → 저장소 MIT) |
| 주의 | 학습 데이터 BDD100K 는 데이터셋 약관이 따로 있다(연구 · 비영리 조건). 가중치 배포 라이선스와 별개지만, 상업 배포 전에는 법무 판단이 필요하다 |
| 모델 | Nano(3.3만 매개변수, 기본) · Small(12만). ONNX 1x3x384x640, onnxruntime CPU 만 |
| 실행 | numpy · onnxruntime · opencv — torch 없음. ds-device-runner 이미지에 이미 다 있다 |
| 출력 | `nav_stream:<소스>` (nav/1) — `image_path`(픽셀) · `drivable_mask_png_b64`(160 px 폭) · `confidence` · `waypoints`(카메라 기하를 줄 때만, 미터) |

## 권고 경로는 어떻게 뽑나 (가정)

주행 가능 마스크의 **아래쪽 가운데**에서 시작해 위로 줄마다 「직전 중심을 품는(없으면 가장 가까운) 주행 가능 구간」의
가운데를 잇는다. 구간이 그림 폭의 6% 보다 좁아지거나 끊기면 멈춘다. 미터 좌표는 `config.camera`
(`height_m` · `pitch_deg` · `hfov_deg`)를 줄 때만 **평평한 바닥 · 왜곡 없음** 가정으로 투영한다.
BDD100K(도로 주행 영상)로 학습한 모델이라 실내 · 보도에서는 틀리기 쉽다. **이동 명령이 아니다.**

## 준비 (한 번)

```bash
# 1) 받은 코드 (import 만 한다 — 내보내기에만 쓴다)
git clone https://github.com/chequanghuy/TwinLiteNetPlus extensions/twinlite_drivable/vendor
git -C extensions/twinlite_drivable/vendor checkout 90f1b8695ae311d5123b05f8534b2e11e42499d2
# 2) 가중치 (.pth) — manifest source.weights 의 url 두 개를 weights/nano.pth · weights/small.pth 로
# 3) ONNX 로 내보내기 — torch 가 있는 Python 으로 (팩 환경에는 torch 가 없다). sha256 과 torch↔onnx 출력 비교를 찍는다
./venv/bin/python extensions/twinlite_drivable/export_onnx.py
```

내보낸 ONNX sha256: nano `7be8e728…a15b` · small `8f76109f…61ed5` (torch 2.x, opset 17 — 같은 판이면 그대로 나온다).

## 돌리기

```bash
# 이 기기에서 (권고만 — Redis 의 camera_stream:<소스> 또는 카메라 MJPEG 을 읽는다)
./venv/bin/python ds_resources/ext_device_runner.py --pack extensions/twinlite_drivable \
    --source pi13 --redis redis://127.0.0.1:6380/15 --fps 2 --camera-url none

# 파이(기기 단계)로: 팩 이미지를 만들어 사설 레지스트리로 (arm64 + amd64). 태그 = 팩 내용 해시
./venv/bin/python -m ds_resources.ext_image build twinlite_drivable --push
# 노드 하나에 일회성 파드로 30초 실측 (db 0 금지, 75 °C 넘으면 멈춤, 끝나면 파드 삭제)
./venv/bin/python -m ds_resources.ext_image bench twinlite_drivable --node pi13 \
    --image <이 기기 테일넷 주소>:5000/ds-ext-twinlite_drivable:<태그> --redis redis://<이 기기 테일넷 주소>:6380/15
```

## 실측 (2026-11-30, 파이 3 Model B — 4코어 · 1 GB, 한도 cpu 1500m · 256 MiB, 카메라 1280x720 MJPEG)

| 노드 | 모델 | fps (목표 5) | 처리 ms p50 / p90 | RSS 최대 | CPU | 온도 시작 → 최고 | 시작까지 |
|---|---|---|---|---|---|---|---|
| pi13 | Nano | **1.73** | 548 / 593 | 126 MB | 138 % | 55.8 → 63.4 °C | Running 4.6 s · 첫 결과 +10 s |
| pi12 | Small | 0.91 | 1057 / 1133 | 142 MB | 143 % | 56.9 → 63.4 °C | Running 5.2 s · 첫 결과 +10 s |

처리 ms 는 JPEG 풀기 + 줄이기 + 추론 + 경로 · PNG 를 합친 것. 이 기기(x86, 2 스레드)에서는 Nano 30~70 ms.
실내 저장 장면에서는 Nano 가 바닥을 더 넓게 잡고, Small 은 거의 잡지 못했다(도로 학습 모델이라 그렇다) — 기본은 Nano.
