# 부품 15_mk2 — MK2 엣지 연동 (2026-12-04). 「실행」 때 MK2 엣지 스택을 같이 켜고, 「정지」 · 창 닫기 때 같이 끈다.
#
# 무엇을 켜고 끄나 — 엣지 스택 넷: 브로커(Mosquitto 1883) · Collector(OpenTelemetry 4317) · Prometheus · 가용성 판정기(9105).
#   로봇 · 파이를 켤 때만 쓸모가 있어 데이터 스트림을 따라간다.
#   임무 이력 서버 · PostgreSQL(WSL 안)은 켜고 끄지 않는다 — 늘 켜 둔다.
# 켜고 끄는 일은 Backend 의 제어 스크립트(C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1)가 한다. 이 부품은 그것을 부르기만 한다.
#
# 이 기기에서만 켜진다: launcher.local.json 에 "mk2Ctl"(또는 환경변수 DS_MK2_CTL)로 제어 스크립트 경로가 있고 그 파일이 있을 때.
#   { ..., "mk2Ctl": "C:\\mk2_edge\\data_stream_fix\\launcher\\mk2_link_v1.ps1" }
# 이 파일은 Backend 브랜치 data_stream_fix\ds_launcher\parts\ 에 있고, 적용 스크립트(data_stream_fix\launcher\ds_link_apply_v1.ps1)가
#   노트북에 깔린 런처의 parts\ 로 복사한다. 데이터 스트림 저장소에는 넣지 않는다.
#   값이 없는 기기(MK2 엣지를 깔지 않은 기기)에서는 아무 일도 하지 않는다 — 런처는 예전과 똑같이 돈다.
# 화면은 건드리지 않는다 — 컨트롤을 만들지 않고 상태 줄 · 글도 쓰지 않는다. 기록은 제어 스크립트가 C:\mk2_edge\logs\mk2_link\ 에 남긴다.
#
# 본문이 부르는 자리
#   Part-Hook "Mk2Start"   Start-All 에서 데이터 서버 창을 띄우기 바로 앞 — 기다리지 않는다(화면이 멈추지 않게)
#   Part-Hook "Mk2Stop"    Stop-All 에서 창들을 다 끈 바로 뒤 — 끝날 때까지 기다린다(런처를 닫아도 끄기가 끝나게)

function Mk2-Ctl {
    # 제어 스크립트 경로 — 환경변수 DS_MK2_CTL > launcher.local.json 의 mk2Ctl. 없거나 파일이 없으면 $null
    $p = [Environment]::GetEnvironmentVariable("DS_MK2_CTL")
    if (-not $p -and $null -ne $Local -and $Local.mk2Ctl) { $p = [string]$Local.mk2Ctl }
    if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    return $null
}

function Mk2-Run([string]$action, [bool]$wait) {
    $ctl = Mk2-Ctl
    if (-not $ctl) { return $false }
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ('"{0}"' -f $ctl), "-Action", $action)
    try {
        if ($wait) { Start-Process -FilePath "powershell.exe" -ArgumentList $argList -WindowStyle Hidden -Wait }
        else { Start-Process -FilePath "powershell.exe" -ArgumentList $argList -WindowStyle Hidden }
        return $true
    } catch {
        return $false                                   # MK2 를 못 켜도 데이터 스트림은 그대로 돈다
    }
}

function Hook-Mk2Start { [void](Mk2-Run "Start" $false) }
function Hook-Mk2Stop  { [void](Mk2-Run "Stop" $true) }
