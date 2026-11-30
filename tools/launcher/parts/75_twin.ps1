# 부품 75_twin — 디지털 트윈 지도
#
# 기능 표에서 「디지털 트윈 지도」(digital_twin)를 고르고 소스 칸에 체크하면, 실행 때 **지도 하나**를 짓는 창을 띄운다.
#   고정 카메라   cam360    → 360 깊이 모델(mono360_depth), 데이터 서버의 360 영상(/stream)을 받는다
#                 realsense → RealSense 깊이(realsense_depth), pi6 의 깊이 송출(rs_capture.py --serve, 8092)을 받는다
#                 첫 고정 카메라(cam360 이 있으면 cam360)가 지도 좌표를 정하고, 나머지는 그 지도에 놓아 같은 지도에 더한다
#                 (특징점 매칭으로 자세를 찾고, 안 되면 config/twin_poses.json 으로 준다 — ds_resources/twin/multi.py)
#   나머지 소스   같은 줄에 고른 그 밖의 소스 전부(로봇 · 드론 · 다른 카메라) — 지도 위에 위치 · 지나온 길을 표시(실험)
#                 데이터 서버의 /frame 에서 최근 장을 받는다. 카메라 모델은 config/robots*.json 의 camera 칸(어안 포함)
# 특징점 매칭은 .venvs/match 가 있으면 그 파이썬으로 돈다. 창은 러너가 띄운다(--viewer rerun).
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
    $a = "-m ds_resources.twin run --provider {0} --live --source {1} --source-name {2} --zone twin --viewer rerun --redis redis://127.0.0.1:6380/0 --out stream_data/twin/{3}" -f $TwinFixed[$main], (Twin-Src $main), $main, $ts
    $also = @($fixed | Select-Object -Skip 1 | ForEach-Object { "{0}={1}" -f $TwinFixed[$_], (Twin-Src $_) })
    if ($also.Count) { $a += " --also " + ($also -join " ") }
    $pairs = @($others | Where-Object { $NavPorts.ContainsKey($_) } | ForEach-Object { "{0}=http://127.0.0.1:{1}/frame" -f $_, $NavPorts[$_] })
    if ($pairs.Count) { $a += " --localize " + ($pairs -join " ") }
    $py = $PyWsl
    if (($also.Count -or $pairs.Count) -and (Test-Path (Nav-Win "/.venvs/match/bin/python"))) { $py = "./.venvs/match/bin/python" }
    Start-WslWindow "ds_twin" ((L "twin_win") -f ($fixed -join ", ")) ("$py $a")
}
function Twin-Src($f) {
    # 360 은 데이터 서버의 MJPEG, RealSense 는 소스 이름(config/hosts.json 주소 + 8092 깊이 송출)
    if ($f -eq "cam360") { return ("http://127.0.0.1:{0}/stream" -f $NavPorts["cam360"]) }
    return $f
}
