"""로봇 위치 특정 (실험) — 고정 카메라로 만든 지도 위에 로봇 카메라 장을 특징점 매칭으로 맞춰 위치와 방향을 낸다.

흐름
  1) 지도 쪽 키프레임: 고정 카메라의 최근 장(색 · 깊이 · 내부 행렬 · rig 기준 자세)에서 특징점을 뽑고, 깊이로 3D 로 올려
     지도 좌표(T_map_rig · T_rig_cam)에 둔다. 360 은 자른 원근 장들(provider._views), RealSense 는 깊이를 컬러에 맞춘 한 장.
  2) 로봇 장: 데이터 서버 /frame 에서 최근 장을 받아 특징점을 뽑고, 키프레임마다 짝을 짓는다(ALIKED + LightGlue).
  3) 짝이 많은 키프레임 몇 장의 2D ↔ 3D 로 PnP → 로봇 카메라의 지도 자세 → 위치(x, y, z)와 방향(yaw).
  4) twin_stream 에 kind "robot_pose" 로 낸다 (add-only — 지도 메시지는 그대로). 뷰어가 점 · 화살표 · 지나온 길로 그린다.

대상은 어느 소스든 된다(로봇 · 드론 · 다른 카메라). 카메라 모델은 config/robots*.json 의 camera 칸:
  {"hfov_deg": 67}                                   원근 (없으면 90°)
  {"model": "fisheye", "fov_deg": 190, "center": "auto", "out_fov_deg": 100}
                                                      등거리 어안 — 원(영상의 밝은 원)을 찾아 원근 장으로 펴서 맞춘다 (Go1)
고정 카메라 자세 찾기도 같은 길을 쓴다(solve) — 지도를 하나로 합칠 때 둘째 고정 카메라를 첫 지도에 놓는다.

한계 (실험): 카메라 내부 행렬은 가정값이다. 깊이 모델로 만든
360 지도는 축척 · 바닥이 흔들려 위치는 시선 방향으로 불확실하다. 방향은 대체로 맞는다. 성능을 보장하지 않는다.

의존: 특징점 매칭(lightglue, 선택). 없으면 MatchUnavailable 을 알리고 위치 특정만 끈다(지도는 그대로).
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from ds_resources.twin import geometry
from ds_resources.twin import register as rg

REPO = Path(__file__).resolve().parents[2]
DEFAULT_HFOV = 90.0


def robot_camera(name, cfg_dir=None):
    """config/robots.json (없으면 robots.example.json) 의 그 소스 camera 칸 → {model, hfov_deg, …}"""
    d = Path(cfg_dir) if cfg_dir else REPO / "config"
    for f in ("robots.json", "robots.example.json"):
        p = d / f
        if not p.is_file():
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for key, r in doc.items():
            if key.startswith("_") or not isinstance(r, dict):
                continue
            if (key == name or r.get("source") == name) and r.get("camera"):
                cam = dict(r["camera"])
                cam.setdefault("model", "pinhole")
                cam["hfov_deg"] = float(cam.get("hfov_deg") or DEFAULT_HFOV)
                return cam
    return {"model": "pinhole", "hfov_deg": DEFAULT_HFOV}


def fisheye_circle(bgr, thresh=40):
    """어안 영상의 밝은 원 → (중심, 반지름)"""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    cnts, _ = cv2.findContours((g > thresh).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        h, w = g.shape
        return (w / 2.0, h / 2.0), min(w, h) / 2.0
    (cx, cy), r = cv2.minEnclosingCircle(max(cnts, key=cv2.contourArea))
    return (float(cx), float(cy)), float(r)


class CameraPrep:
    """소스 영상 → (원근 장, K). 어안은 처음 장에서 원을 찾아 펴는 표를 만든다"""

    def __init__(self, cam, max_width=640):
        self.cam, self.max_width, self.maps = cam, max_width, None

    def __call__(self, bgr):
        if self.cam.get("model") == "fisheye":
            if self.maps is None:
                c = self.cam.get("center")
                center, rad = fisheye_circle(bgr)
                if isinstance(c, (list, tuple)):
                    center = (float(c[0]), float(c[1]))
                f_fish = rad / math.radians(float(self.cam.get("fov_deg", 190.0)) / 2.0)
                self.maps = rg.fisheye_maps(None, f_fish, center, out_wh=(512, 512),
                                            fov_out_deg=float(self.cam.get("out_fov_deg", 100.0)))
            mx, my, K = self.maps
            return cv2.remap(bgr, mx, my, cv2.INTER_LINEAR), K
        h, w = bgr.shape[:2]
        if w > self.max_width:
            s = self.max_width / float(w)
            bgr = cv2.resize(bgr, (self.max_width, int(round(h * s))))
            h, w = bgr.shape[:2]
        return bgr, k_from_hfov(self.cam["hfov_deg"], w, h)


def k_from_hfov(hfov_deg, w, h):
    fx = (w / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
    return np.array([[fx, 0, w / 2.0], [0, fx, h / 2.0], [0, 0, 1]], np.float64)


def views_of(prov, frame):
    """provider 의 최근 장 → [(bgr, depth_m, K, T_rig_cam)] (지도 쪽 키프레임 재료)"""
    out = []
    if getattr(prov, "_views", None):                     # 360: 자른 원근 장들
        for v in prov._views:
            T = np.eye(4)
            T[:3, :3] = v["R"]
            out.append((v["img"], v["depth"], v["K"], T))
        return out
    calib = getattr(prov, "calib", None)
    color, depth = frame.get("color_bgr"), frame.get("depth_m")
    if calib and color is not None and depth is not None:   # RealSense: 깊이를 컬러에 맞춘다
        h, w = color.shape[:2]
        dc = rg.aligned_depth_to_color(np.asarray(depth, np.float32), calib, (w, h))
        K = rg.color_K(calib, w, h)
        T_cd = np.asarray(getattr(prov, "T_color_depth", np.eye(4)), np.float64)
        out.append((color, dc, K, np.linalg.inv(T_cd)))      # rig = 깊이 카메라 → 컬러 카메라 점을 rig 로
    return out


FRAME_STALE_S = 10.0    # 데이터 서버 /frame 의 장이 이보다 오래되면 쓰지 않는다


class StaleFrame(ValueError):
    """소스가 꺼져 데이터 서버가 마지막 장만 계속 돌려준다"""


def frame_age_s(meta_header, now=None):
    """X-Frame-Meta 헤더(JSON) → 장의 나이(초) 또는 None"""
    try:
        ts = json.loads(meta_header or "{}").get("ts_ms")
        return None if ts is None else (time.time() if now is None else now) - float(ts) / 1000.0
    except (ValueError, TypeError, AttributeError):
        return None


def fetch_jpeg(url, timeout=3.0, max_age_s=FRAME_STALE_S):
    """최근 장 → bgr. 소스가 꺼지면 데이터 서버는 마지막 장을 계속 주므로, 장 시각(X-Frame-Meta)이 max_age_s 보다
    오래되면 StaleFrame — 꺼진 로봇의 옛 장으로 위치를 계속 「찾던」 일을 막는다 (2026-12-02)"""
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 — 이 기기 데이터 서버 주소만 준다
        age = frame_age_s(r.headers.get("X-Frame-Meta"))
        if max_age_s and age is not None and age > max_age_s:
            raise StaleFrame("영상 끊김 (마지막 장 %d초 전)" % age)
        data = r.read()
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("그림이 아님: %s" % url)
    return img


def fetch_frame(url, timeout=3.0, max_age_s=FRAME_STALE_S):
    """최근 장 → (bgr, 로봇 상태 dict 또는 None). 상태는 데이터 서버 /frame 의 X-State (로봇 주행 기록 position 등)"""
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 — 이 기기 데이터 서버 주소만 준다
        age = frame_age_s(r.headers.get("X-Frame-Meta"))
        if max_age_s and age is not None and age > max_age_s:
            raise StaleFrame("영상 끊김 (마지막 장 %d초 전)" % age)
        try:
            state = json.loads(r.headers.get("X-State") or "null")
        except ValueError:
            state = None
        data = r.read()
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("그림이 아님: %s" % url)
    return img, state


# ---- 주행 기록(오도메트리)으로 따라가기 (2026-12-02) — 한 번 잘 맞으면 매칭을 덜 한다
GOOD_INLIERS = 40       # 이만큼 맞으면 기준(앵커)으로 삼는다
REMATCH_S = 30.0        # 기준을 잡은 뒤 이 시간이 지나면 다시 맞춰 본다
REMATCH_M = 2.0         # 기준에서 이만큼 움직이면 다시 맞춰 본다 (주행 기록 오차가 쌓인다)
JUMP_M = 1.5            # 한 번에 이만큼 튀면 주행 기록이 다시 시작된 것 — 기준을 버린다
RETRY_S = 5.0           # 다시 맞추기가 실패하면 이만큼 뒤에 또


def odom_of(state):
    """로봇 상태 → (x, y, heading 라디안) 또는 None"""
    p = (state or {}).get("position") if isinstance(state, dict) else None
    if not isinstance(p, dict) or p.get("x") is None or p.get("y") is None:
        return None
    try:
        return float(p["x"]), float(p["y"]), math.radians(float(p.get("heading_deg") or 0.0))
    except (TypeError, ValueError):
        return None


def odom_predict(anchor, odom):
    """기준(지도 자세 · 주행 기록)과 지금 주행 기록 → 지금 지도 (x, y, yaw 라디안). sign 은 주행 기록 손잡이(±1)"""
    mx, my, myaw = anchor["map"]
    ox, oy, oyaw = anchor["odom"]
    sg = anchor.get("sign", 1.0)
    dx, dy = odom[0] - ox, sg * (odom[1] - oy)
    rot = myaw - sg * oyaw
    c, s_ = math.cos(rot), math.sin(rot)
    return mx + c * dx - s_ * dy, my + s_ * dx + c * dy, myaw + sg * (odom[2] - oyaw)


def yaw_of(T_map_cam):
    """카메라 광축(z)을 지도 바닥면에 내린 방향 (도, x 축에서 반시계)"""
    f = T_map_cam[:3, :3] @ np.array([0.0, 0.0, 1.0])
    return math.degrees(math.atan2(f[1], f[0]))


class RobotLocalizer:
    """로봇마다 최근 장을 지도에 맞춘다. matcher 는 extract · keypoints · match_idx 를 가진 것(시험에서 바꿔 끼운다)."""

    def __init__(self, robots, publish, log=print, matcher=None, every_s=1.0, top_k=3, min_inliers=20,
                 fetch=fetch_frame, cfg_dir=None, max_width=640):
        self.robots = dict(robots)                         # 이름 → /frame 주소
        self.publish, self.log = publish, log
        self.M = matcher
        self.every_s, self.top_k, self.min_inliers = every_s, top_k, min_inliers
        self.fetch, self.max_width = fetch, max_width
        self.cams = {n: robot_camera(n, cfg_dir) for n in self.robots}
        self.preps = {n: CameraPrep(self.cams[n], max_width) for n in self.robots}
        self.kfs = []
        self.trails = {n: deque(maxlen=300) for n in self.robots}
        self.pose_t = {}                                   # 이름 → 마지막 자세 시각 (장면 물체가 로봇 자리를 안다)
        self.last_T = {}
        self.anchor = {}                                   # 이름 → {map (x, y, yaw), odom (x, y, yaw), z, R, t, sign}
        self.last_odom = {}
        self.next_match = {}
        self.captures = deque(maxlen=8)                    # 잘 맞은 장 (이름, 원근 장, K, T, 시각) — 러너가 지도 점으로 (robot_points)
        self.last_capture = {}
        self.capture_every_s = 5.0
        self.lock = threading.Lock()
        # 특징점 모델(GPU)은 한 번에 한 스레드만 — 로봇 위치 스레드와 지도 키프레임(본 스레드)이 같은 모델을 동시에 돌리다
        # CUDA error: unknown error 로 러너가 통째로 죽었다 (2026-12-02)
        self.mlock = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.stats = {n: {"tries": 0, "ok": 0, "last_why": ""} for n in self.robots}

    def _matcher(self):
        if self.M is None:
            self.M = rg.Matcher("aliked", max_keypoints=1024)   # MatchUnavailable 이면 부르는 쪽이 끈다
        return self.M

    def set_keyframes(self, views, T_map_rig=None):
        """views = views_of(...) 와 T_map_rig — 또는 [(views, T_map_rig), …] (지도를 이루는 고정 카메라 여럿)"""
        groups = [(views, T_map_rig)] if T_map_rig is not None else list(views)
        kfs = []
        with self.mlock:
            M = self._matcher()
            for vs, T_map_rig in groups:
                kfs += self._kf(M, vs, T_map_rig)
        with self.lock:
            self.kfs = kfs
        return len(kfs)

    def _kf(self, M, views, T_map_rig):
        kfs = []
        for bgr, depth, K, T_rig_cam in views:
            f = M.extract(bgr)
            P, ok = rg.lift(M.keypoints(f), depth, K, None, max_rel_spread=0.08, dmin=0.2, dmax=12.0)
            if ok.sum() < self.min_inliers:
                continue
            kfs.append({"f": f, "P": geometry.transform(np.asarray(T_map_rig) @ np.asarray(T_rig_cam), P), "ok": ok})
        return kfs

    def solve(self, bgr, K, height_m=None):
        """원근 장과 K → pnp 결과 dict (ok · T_map_cam · n_inliers …) 또는 까닭 글.
        height_m(바닥 로봇 카메라 높이)가 있으면 바닥 제약 PnP(register.pnp_planar_multi — 높이 고정 · roll 0,
        x · y · yaw · pitch 만)로 다시 맞춘다. 6 자유도 해는 먼 벽만 보일 때 높이와 앞뒤가 같이 미끄러진다"""
        with self.lock:
            kfs = list(self.kfs)
        if not kfs:
            return "지도 키프레임 없음"
        scored = []
        with self.mlock:
            M = self._matcher()
            fr = M.extract(bgr)
            kp = M.keypoints(fr)
            for kf in kfs:
                m, sc = M.match_idx(fr, kf["f"])
                if len(m) == 0:
                    continue
                good = kf["ok"][m[:, 1]]
                scored.append((int(good.sum()), kp[m[good, 0]], kf["P"][m[good, 1]]))
        scored.sort(key=lambda t: -t[0])
        use = [s for s in scored[:self.top_k] if s[0] >= 8]
        if not use:
            return "짝이 모자람"
        p2 = np.concatenate([u[1] for u in use])
        p3 = np.concatenate([u[2] for u in use])
        res = rg.pnp(p3, p2, K, min_inliers=self.min_inliers)
        if not res["ok"]:
            return "PnP 실패 (인라이어 %d)" % res["n_inliers"]
        if height_m:
            rp = rg.pnp_planar_multi(p3, p2, K, res["T_map_cam"], float(height_m), min_inliers=self.min_inliers)
            if rp.get("ok"):
                rp["free6dof_xyz"] = [round(float(v), 3) for v in res["T_map_cam"][:3, 3]]
                rp["planar"] = True
                return rp
            return "바닥 제약 PnP 실패 (인라이어 %d)" % rp.get("n_inliers", 0)
        return res

    def locate(self, name, bgr):
        """→ 자세 dict 또는 None (까닭은 stats)"""
        st = self.stats[name]
        st["tries"] += 1
        img, K = self.preps[name](bgr) if hasattr(bgr, "dtype") else (bgr, k_from_hfov(self.cams[name]["hfov_deg"], *bgr.shape[1::-1]))
        res = self.solve(img, K, self.cams[name].get("height_m"))
        if isinstance(res, str):
            st["last_why"] = res
            return None
        T = res["T_map_cam"]
        self.last_T[name] = T                            # 지도 위 탐지 이름(labels)이 쓴다
        self.pose_t[name] = time.time()
        xyz = [round(float(v), 3) for v in T[:3, 3]]
        st["ok"] += 1
        st["last_why"] = ""
        self.trails[name].append(xyz)
        return {"xyz": xyz, "yaw_deg": round(yaw_of(T), 2), "inliers": res["n_inliers"],
                "reproj_px": res["reproj_median_px"], "_T": T, "_img": img, "_K": K}

    def _set_anchor(self, name, T, odom, now):
        """잘 맞은 자세 T 와 그때 주행 기록으로 기준을 잡는다. 앞 기준이 있으면 주행 기록 손잡이(±1)를 맞춰 본다"""
        mx, my = float(T[0, 3]), float(T[1, 3])
        myaw = math.radians(yaw_of(T))
        prev = self.anchor.get(name)
        sign = prev.get("sign", 1.0) if prev else 1.0
        if prev and math.hypot(odom[0] - prev["odom"][0], odom[1] - prev["odom"][1]) > 0.5:
            errs = {}
            for sg in (1.0, -1.0):                         # 어느 손잡이가 새 매칭 자리를 더 잘 맞히나
                px, py, _ = odom_predict(dict(prev, sign=sg), odom)
                errs[sg] = math.hypot(px - mx, py - my)
            sign = min(errs, key=errs.get)
        self.anchor[name] = {"map": (mx, my, myaw), "odom": odom, "z": float(T[2, 3]), "R": np.asarray(T)[:3, :3].copy(),
                             "t": now, "sign": sign}
        self.stats[name]["anchored"] = True

    def _odom_pose(self, name, odom):
        """기준 + 주행 기록 → 자세 dict (매칭 없이)"""
        a = self.anchor[name]
        x, y, yaw = odom_predict(a, odom)
        dyaw = yaw - a["map"][2]
        Rz = np.array([[math.cos(dyaw), -math.sin(dyaw), 0], [math.sin(dyaw), math.cos(dyaw), 0], [0, 0, 1]])
        T = np.eye(4)
        T[:3, :3] = Rz @ a["R"]
        T[:3, 3] = [x, y, a["z"]]
        self.last_T[name] = T
        self.pose_t[name] = time.time()
        xyz = [round(x, 3), round(y, 3), round(a["z"], 3)]
        self.trails[name].append(xyz)
        self.stats[name]["odom"] = self.stats[name].get("odom", 0) + 1
        return {"xyz": xyz, "yaw_deg": round(math.degrees(yaw), 2), "inliers": None, "via": "odom"}

    def step(self, now=None):
        now = time.time() if now is None else now
        for name, url in self.robots.items():
            try:
                got = self.fetch(url)
            except StaleFrame as e:
                self.stats[name]["last_why"] = str(e)
                continue
            except Exception as e:  # noqa: BLE001 — 그 로봇 영상이 아직 없을 수 있다
                self.stats[name]["last_why"] = "영상 없음 (%s)" % type(e).__name__
                continue
            bgr, state = got if isinstance(got, tuple) else (got, None)
            odom = odom_of(state)
            a = self.anchor.get(name)
            prev = self.last_odom.get(name)
            if odom is not None:
                self.last_odom[name] = odom
            if a is not None and odom is not None and prev is not None and \
                    math.hypot(odom[0] - prev[0], odom[1] - prev[1]) > JUMP_M:
                self.anchor.pop(name, None)                # 주행 기록이 다시 시작됨 — 기준을 버리고 다시 맞춘다
                a = None
                self.log("%s: 주행 기록이 튀어 기준을 버림 — 다시 특징점 매칭" % name)
            due = a is None or odom is None or now - a["t"] >= REMATCH_S or \
                math.hypot(odom[0] - a["odom"][0], odom[1] - a["odom"][1]) >= REMATCH_M
            if due and now < self.next_match.get(name, 0.0) and a is not None and odom is not None:
                due = False                                # 다시 맞추기가 막 실패했다 — 조금 쉬었다
            pose = None
            if due:
                pose = self.locate(name, bgr)
                if pose:
                    T = pose.pop("_T")
                    img_c, K_c = pose.pop("_img", None), pose.pop("_K", None)
                    if img_c is not None and (pose.get("inliers") or 0) >= GOOD_INLIERS and \
                            now - self.last_capture.get(name, -1e18) >= self.capture_every_s:
                        self.captures.append((name, img_c, K_c, T, now))   # 지도 점 재료 (본 스레드가 깊이를 돌린다)
                        self.last_capture[name] = now
                    if odom is not None and (pose.get("inliers") or 0) >= GOOD_INLIERS:
                        self._set_anchor(name, T, odom, now)
                    elif a is not None:
                        a["t"] = now                       # 맞긴 했지만 기준으로 삼기엔 약함 — 기준은 그대로, 시계만
                else:
                    self.next_match[name] = now + RETRY_S
            if pose is None and self.anchor.get(name) is not None and odom is not None:
                pose = self._odom_pose(name, odom)         # 매칭 없이 주행 기록으로 (GPU 를 쓰지 않는다)
            if pose:
                self.publish({"kind": "robot_pose", "schema": "twin/1", "source": name,
                              "ts_ms": int(time.time() * 1000), "pose": pose,
                              "trail": list(self.trails[name])[-60:], "experimental": True})

    def _loop(self):
        while not self.stop.is_set():
            t0 = time.time()
            try:
                self.step()
            except rg.MatchUnavailable as e:
                self.log("로봇 위치 특정을 끈다 — %s" % e)
                return
            except Exception as e:  # noqa: BLE001 — 한 번 실패로 지도까지 멈추지 않게
                self.log("로봇 위치 특정 오류: %s" % e)
            self.stop.wait(max(0.0, self.every_s - (time.time() - t0)))

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
