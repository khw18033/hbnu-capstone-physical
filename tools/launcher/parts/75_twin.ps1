# 부품 75_twin — 디지털 트윈 지도
#
# 기능 표에서 「디지털 트윈 지도」(digital_twin)를 고르고 소스 칸에 체크하면, 실행 때 **지도 하나**를 짓는 창을 띄운다.
#   고정 카메라   cam360    → 360 깊이 모델(mono360_depth), 데이터 서버의 360 영상(/stream)을 받는다
#                 realsense → RealSense 깊이(realsense_depth), pi6 의 깊이 송출(rs_capture.py --serve, 8092)을 받는다
#                 첫 고정 카메라(cam360 이 있으면 cam360)가 지도 좌표를 정하고, 나머지는 그 지도에 놓아 같은 지도에 더한다
#                 (특징점 매칭으로 자세를 찾고, 안 되면 config/twin_poses.json 으로 준다 — ds_resources/twin/multi.py)
#   나머지 소스   같은 줄에 고른 그 밖의 소스 전부(로봇 · 드론 · 다른 카메라) — 지도 위에 위치 · 지나온 길을 표시(실험)
#                 데이터 서버의 /frame 에서 최근 장을 받는다. 카메라 모델은 config/robots*.json 의 camera 칸(어안 포함)
# --labels: 같이 켠 탐지 기능(물체 · 처음 보는 물체 · 지정 물체 …)의 결과를 지도 위 이름으로 (ds_resources/twin/labels.py)
# 특징점 매칭은 .venvs/match 가 있으면 그 파이썬으로 돈다. 창은 러너가 띄운다(--viewer rerun).
# --frames: 고른 소스마다 데이터 서버의 /frame 주소 — 3D 창이 시야 사각뿔 안에 영상을 띄운다.
# 영상 관제 배치: 환경변수 DS_TWIN_VIDEO=1 또는 launcher.local.json 의 "twinVideo": true 면
#   3D 창에 --video --layout --top --reveal 10 --label-max 6 --label-min-conf 0.4 을 넘긴다 (2D 영상 칸 + 상태판 배치). 꺼져 있으면 예전 창 그대로.
# 상태판(hud) · 바닥 칸(coverage)은 러너 기본값으로 켜지고, 구역 경보는 config/twin_zones.json 이 있으면 켜진다.
# 끄기는 본문의 Stop-Windows (ds_twin 이름표)가 한다.
#
# 본문이 부르는 자리
#   Part-Hook "TwinStart" @($cfg)   — Start-Vision 첫 줄

$Str["twin_win"]   = @{ ko = "디지털 트윈 지도 ({0})"; en = "Digital twin map ({0})" }
$Str["twin_fixed"] = @{ ko = "디지털 트윈 지도에는 고정 카메라(cam360 또는 realsense)가 하나 있어야 합니다"
                        en = "The digital twin map needs a fixed camera (cam360 or realsense)" }

$TwinFixed = [ordered]@{ "cam360" = "mono360_depth"; "realsense" = "realsense_depth" }

function Hook-TwinStart($cfg) {
    if (@(Chosen-Functions) -notcontains "digital_twin") { return }
    $srcs = @(Fn-Sources "digital_twin")
    $fixed = @($TwinFixed.Keys | Where-Object { $srcs -contains $_ })          # cam360 먼저 — 지도 좌표를 정한다
    $others = @($srcs | Where-Object { -not $TwinFixed.Contains($_) })
    if ($fixed.Count -eq 0) { Set-Status (L "twin_fixed"); return }
    $ts = Get-Date -Format "yyyyMMdd_HHmmss"
    $main = $fixed[0]
    $a = "-m ds_resources.twin run --provider {0} --live --source {1} --source-name {2} --zone twin --viewer rerun --redis redis://127.0.0.1:6380/0 --out stream_data/twin/{3} --labels" -f $TwinFixed[$main], (Twin-Src $main), $main, $ts
    $also = @($fixed | Select-Object -Skip 1 | ForEach-Object { "{0}={1}" -f $TwinFixed[$_], (Twin-Src $_) })
    if ($also.Count) { $a += " --also " + ($also -join " ") }
    $pairs = @($others | Where-Object { $NavPorts.ContainsKey($_) } | ForEach-Object { "{0}=http://127.0.0.1:{1}/frame" -f $_, $NavPorts[$_] })
    if ($pairs.Count) { $a += " --localize " + ($pairs -join " ") }
    $frames = @($srcs | Where-Object { $NavPorts.ContainsKey($_) } | ForEach-Object { "{0}=http://127.0.0.1:{1}/frame" -f $_, $NavPorts[$_] })
    if ($frames.Count) { $a += " --frames " + ($frames -join " ") }
    $va = ""
    if (Twin-Video) {
        # 3D 창 인자: 환경변수 DS_TWIN_VIEWER_ARGS > launcher.local.json 의 twinViewerArgs > 기본(영상 모드 · 관제 배치 · 위에서 본 지도 · 차례로 켜기)
        $va = [string](Pick-Setting "DS_TWIN_VIEWER_ARGS" "twinViewerArgs" { "--video --layout --top --reveal 10 --label-max 6 --label-min-conf 0.4" })
    }
    if (Twin-Web) { $va = ($va + " --web").Trim() }    # 기본: Windows 브라우저로 (GPU 로 그려 빠르고 커서가 사라지지 않는다)
    if ($va) { $a += " --viewer-args='" + ($va -replace "'", "") + "'" }      # bash -c "…" 안이라 작은따옴표
    # Wi-Fi 신호(RSSI): 고른 소스 기기마다 연결 정보와 신호를 지도에 (주소가 config/hosts.json 에 있는 기기만, SSH 키로 읽기만)
    $a += " --wifi " + ($srcs -join " ")
    $py = $PyWsl
    if (($also.Count -or $pairs.Count) -and (Test-Path (Nav-Win "/.venvs/match/bin/python"))) { $py = "./.venvs/match/bin/python" }
    Start-WslWindow "ds_twin" ((L "twin_win") -f ($fixed -join ", ")) ("$py $a")
    if (Twin-Web -and -not $env:DS_LAUNCHER_SELFTEST) {
        [void](Invoke-Wsl @("rm", "-f", "/tmp/ds_launcher/twin_web_url"))   # 지난 실행의 주소를 쓰지 않게
        Twin-OpenWeb
    }
}
function Twin-Web {
    # 3D 창을 어디에 띄우나: 환경변수 DS_TWIN_VIEWER > launcher.local.json 의 twinViewer — "web"(기본, Windows 브라우저) | "window"(WSLg 창)
    # WSLg 창은 소프트웨어 렌더러라 느리고 마우스 커서가 사라진다 (2026-12-02 실측)
    $v = [string](Pick-Setting "DS_TWIN_VIEWER" "twinViewer" { "web" })
    return ($v -ne "window")
}
function Twin-OpenWeb {
    # 브라우저는 3D 창이 뜬 뒤에 연다 — 러너가 바닥을 맞추고 3D 창을 띄우기까지 몇 초 걸린다
    $t = New-Object System.Windows.Forms.Timer
    $t.Interval = 12000
    $t.Add_Tick({
        param($s, $e)
        $s.Stop(); $s.Dispose()
        # 3D 창이 실제로 연 주소(포트가 막혀 다음 포트로 갔을 수 있다) — 없으면 기본 주소
        $u = ""
        try { $u = [string](Invoke-Wsl @("cat", "/tmp/ds_launcher/twin_web_url")) } catch { }
        if ($u -notmatch '^http://localhost:\d+/\?url=') { $u = $TwinWebUrl }
        Start-Process $u.Trim()
    })
    $t.Start()
}
$TwinWebUrl = "http://localhost:9090/?url=rerun%2Bhttp://127.0.0.1:9877/proxy"
function Twin-Video {
    # 환경변수 DS_TWIN_VIDEO > launcher.local.json 의 twinVideo (본문 Pick-Setting 과 같은 차례). 기본 끔
    $v = Pick-Setting "DS_TWIN_VIDEO" "twinVideo" { "" }
    return ([string]$v -match '^(1|true|yes|on)$')
}
function Twin-Src($f) {
    # 360 은 데이터 서버의 MJPEG, RealSense 는 소스 이름(config/hosts.json 주소 + 8092 깊이 송출)
    if ($f -eq "cam360") { return ("http://127.0.0.1:{0}/stream" -f $NavPorts["cam360"]) }
    return $f
}
