"""자원 지킴이 (ds_resources/guard.py) — 가짜 Redis · 이름표로만 시험한다 (실제 Redis · 프로세스는 건드리지 않음)"""
from ds_resources import guard as G


def test_trim_plan():
    assert G.trim_plan(100e6, 300, 150) is None                 # 예산 안
    assert G.trim_plan(400e6, 300, 150) == 112                 # 300 × 150/400
    assert G.trim_plan(4000e6, 300, 150) == G.STREAM_MIN_KEEP  # 하한
    assert G.trim_plan(400e6, 10, 150) is None                  # 이미 적다


class FakeRedis:
    def __init__(self, used, mx, keys):
        self.used, self.mx, self.keys, self.trimmed = used, mx, keys, {}

    def info(self, _):
        return {"used_memory": self.used, "maxmemory": self.mx}

    def scan_iter(self, match, count=None):
        pre = match.rstrip("*")
        return [k.encode() for k in self.keys if k.startswith(pre)]

    def type(self, k):
        return b"stream"

    def memory_usage(self, k, samples=None):
        return self.keys[k.decode()][0]

    def xlen(self, k):
        return self.keys[k.decode()][1]

    def xtrim(self, k, maxlen, approximate=True):
        self.trimmed[k.decode()] = maxlen


def test_redis_step_trims_only_big_streams_and_tightens_when_full():
    r = FakeRedis(1e9, 4e9, {"camera_stream:cam360": (400e6, 300), "vision_stream:a:yoloe": (10e6, 300)})
    done = G.redis_step(r, 150)
    assert [d[0] for d in done] == ["camera_stream:cam360"] and r.trimmed["camera_stream:cam360"] == 112
    r2 = FakeRedis(3.5e9, 4e9, {"camera_stream:cam360": (120e6, 300)})   # 87 % 참 → 예산 75 MB
    G.redis_step(r2, 150)
    assert r2.trimmed["camera_stream:cam360"] == 187


def test_danger_and_shed_order(tmp_path, monkeypatch):
    assert G.danger(1000, 5000) and G.danger(8000, 100) and G.danger(8000, 5000) is None
    assert G.danger(None, None) is None
    monkeypatch.setattr(G, "PID_DIR", tmp_path)
    import os
    me = os.getpid()
    for n in ("ds_twin", "ds_vlm_prompt", "ds_server"):
        (tmp_path / ("%s.pid" % n)).write_text("%d\tx" % me)
    stopped = []
    assert G.shed_one(stop=stopped.append) == "ds_vlm_prompt"          # VLM 먼저
    (tmp_path / "ds_vlm_prompt.pid").unlink()
    assert G.shed_one(stop=stopped.append) == "ds_twin"
    (tmp_path / "ds_twin.pid").unlink()
    assert G.shed_one(stop=stopped.append) is None                      # 데이터 서버는 끄지 않는다


def test_network_checks_vpn_mtu_memory(tmp_path):
    from ds_resources import preflight as P
    mem = tmp_path / "meminfo"
    mem.write_text("MemTotal:       8000000 kB\n")
    run = lambda cmd, timeout=4: '{"BackendState": "Stopped"}'
    mtu = {"tailscale0": 1280, "docker0": 1500, "eth0": 1200}.get
    ids = {i["id"] for i in P._check_network(run=run, mtu=mtu, meminfo=str(mem))}
    assert {"vpn", "mtu_docker", "mtu_eth0", "wsl_memory"} <= ids
    ok = lambda cmd, timeout=4: '{"BackendState": "Running", "Peer": {"a": {"HostName": "pi", "Online": true}}}'
    mem.write_text("MemTotal:       24000000 kB\n")
    ids = {i["id"] for i in P._check_network(run=ok, mtu={"tailscale0": 1280, "docker0": 1230, "eth0": 1500}.get,
                                             meminfo=str(mem))}
    assert not ids & {"vpn", "vpn_peers", "mtu_docker", "mtu_eth0", "wsl_memory"}
