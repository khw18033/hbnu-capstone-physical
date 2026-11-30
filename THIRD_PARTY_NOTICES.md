# Third-party notices

The data stream code is MIT licensed ([LICENSE](LICENSE)). It uses third-party
models, code and Python packages that keep their own licenses. This file lists
them; the license text of each one is at its original distributor.

## What is in this repository

Only one piece of third-party code is committed:

| Path | Origin | License |
|------|--------|---------|
| `extensions/citywalker_nav/citywalker_model.py` | Modified from `ai4ce/citywalker` on Hugging Face (`modeling_citywalker.py`, `configuration_citywalker.py`); original <https://github.com/ai4ce/CityWalker> | Apache-2.0 (copy and changes in [`extensions/citywalker_nav/LICENSE`](extensions/citywalker_nav/LICENSE), [`NOTICE`](extensions/citywalker_nav/NOTICE)) |

No model weights, recordings or vendored repositories are committed
(`.gitignore`). External code such as TwinLiteNet+ (`extensions/*/vendor/`) and
weights (`models/`, `extensions/*/weights/`) are downloaded at install time
from their original distributors, after the installer shows the license and
the user accepts it.

## Models the installer can download

The data stream does not recommend these models and does not guarantee their
performance. The registry (`vision/model_registry.yaml`) and the installer
show each model's license and original distributor. The license of each
download is set by its distributor; check it before use, especially for
copyleft and non-commercial terms.

| Models | License (as stated by the distributor) | Distributor |
|--------|----------------------------------------|-------------|
| YOLOE, YOLO-World, YOLO26 (detect, segment, ReID), BoT-SORT and ByteTrack trackers | AGPL-3.0 (Ultralytics) | <https://github.com/ultralytics/assets> |
| YOLOE-26 text models | AGPL-3.0 (Ultralytics), MobileCLIP2 text encoder under Apple's license | Ultralytics, Apple |
| MobileCLIP S0 (ONNX) | Apple sample code license (apple-amlr) | Hugging Face (Xenova) |
| CLIP ViT-B/32 (ONNX) | MIT (OpenAI CLIP) | Hugging Face |
| Grounding DINO tiny | Apache-2.0 | IDEA-Research on Hugging Face |
| Depth Anything 3 (Metric Large, Small), Depth Anything V2 Small (ONNX) | Apache-2.0 | depth-anything, onnx-community on Hugging Face |
| RF-DETR (detect, segment) | Apache-2.0 | Roboflow |
| Qwen3-VL 2B Instruct | Apache-2.0 | Qwen on Hugging Face |
| LightGlue, SuperPoint | Apache-2.0 (LightGlue); SuperPoint weights under Magic Leap's non-commercial license | ETH-CVG on Hugging Face |
| ALIKED, LightGlue (feature matching for robot localization, experimental) | BSD-3-Clause (ALIKED), Apache-2.0 (LightGlue) | <https://github.com/Shiaoming/ALIKED>, <https://github.com/cvg/LightGlue> |
| UniDepth V2 | CC-BY-NC-4.0 (non-commercial) | lpiccinelli on Hugging Face |
| MoGe-2 aerial (AerialMetric) | see the repository | <https://github.com/kuieless/AerialMetric> |
| TwinLiteNet+ (external feature pack) | MIT (code and weights) | <https://github.com/chequanghuy/TwinLiteNetPlus> |
| CityWalker (external feature pack) | Apache-2.0 (code and weights; DINOv2 backbone Apache-2.0) | ai4ce on Hugging Face |

## Python packages

Packages are installed from PyPI by the files in `requirements/`. Most are
under permissive licenses (BSD, MIT, Apache-2.0), for example PyTorch (BSD),
torchvision (BSD), NumPy (BSD), OpenCV (Apache-2.0), ONNX Runtime (MIT),
transformers (Apache-2.0), redis-py (MIT), paho-mqtt (EPL-2.0 or EDL-1.0),
rerun-sdk (MIT or Apache-2.0).

**Ultralytics (`ultralytics`) is AGPL-3.0.** It is used by the GPU vision
layer (`requirements/vision-gpu.txt`) for YOLO and YOLOE models. The core layer
(`requirements/core.txt`: data server, storage, launcher, orchestrator) does
not install it. If you distribute or offer as a network service a build that
includes the GPU vision layer, check the AGPL-3.0 terms or Ultralytics'
commercial license.
