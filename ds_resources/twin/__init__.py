"""디지털 트윈 지도 — 고정 카메라 1개의 깊이로 바닥 원점(z 위) 복셀 지도를 쌓고 twin_stream 으로 낸다.

geometry   깊이 → 점군, 바닥 평면 RANSAC, map 좌표 (numpy)
core       TwinMap — 복셀 누적, twin/1 delta · snapshot, PLY
providers  장 → 점군 (realsense_depth, mono360_depth …) — 파일 하나로 늘린다
sources    녹화 폴더 · 살아 있는 송출 읽기
runner     python -m ds_resources.twin run …
viewer     python -m ds_resources.twin.viewer — rerun-sdk 3D 창 (선택 의존, requirements/twin-viewer.txt)
render     numpy+opencv 로 지도를 그림으로 (사람이 보는 확인용)

core 는 numpy · opencv · redis 만 쓴다. 문서: docs/디지털_트윈_지도.md
"""
