"""Provider — 한 장(frame) 을 카메라 좌표 점군들로 바꾼다.

계약 (twin 공용):
    class Provider:
        name: str
        def __init__(self, cfg: dict): ...
        def points(self, frame: dict) -> list[tuple[points_cam (N,3) float32 m, colors (N,3) uint8 | None, T_rig_cam (4,4)]]
    frame = {"color_bgr": ndarray|None, "depth_m": ndarray|None, "ts_ms": int, "n": int, "meta": dict}

T_rig_cam 은 그 장(또는 360 의 자른 원근 장)의 카메라 → 고정 카메라 몸체(rig). 바닥 정합은 러너가 rig 기준으로 한다.
선택 속성: default_source (소스 이름 기본값), floor_up_hint (rig 좌표에서 '위' 의 어림, 기본 광학 -y).
"""
import importlib


def load(name, cfg=None):
    """providers/<name>.py 의 Provider 를 만든다 (이름만으로 고른다 — 새 provider 는 파일 하나 추가)."""
    if not name.replace("_", "").isalnum():
        raise ValueError("provider 이름이 이상하다: %r" % name)
    mod = importlib.import_module("%s.%s" % (__name__, name))
    return mod.Provider(cfg or {})
