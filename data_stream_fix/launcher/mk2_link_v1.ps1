# MK2 엣지 연동 v1 — 데이터 스트림 런처가 「실행」 · 「정지」 때 부른다 (2026-12-04)
#   켜기: powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1 -Action Start
#   끄기: powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1 -Action Stop
#   상태: powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\mk2_link_v1.ps1 -Action Status   (보기만 한다)
#   데이터 스트림 런처의 부품 parts\15_mk2.ps1 이 launcher.local.json 의 "mk2Ctl" 로 이 파일을 찾아 부른다.
#   같은 폴더의 edge_common.ps1 · run_component.ps1(Prometheus 9091 판)을 쓴다.
#
# 속성에 따라 나눈다
#   데이터 스트림을 따라 켜고 끄는 것 (로봇 · 파이를 켤 때만 쓸모가 있다) — 엣지 스택 넷:
#     브로커(Mosquitto 1883) · Collector(OpenTelemetry 4317) · Prometheus(9091) · 가용성 판정기(9105)
#   늘 켜 두는 것 — WSL 을 켜 두는 창: 임무 이력 서버 · PostgreSQL · DS 기록 적재기가 그 WSL 안에서 돈다.
#     켜기 때 없으면 띄우고, 끄기 때는 그대로 둔다. 임무 이력 서버 · PostgreSQL 자체는 건드리지 않는다.
# 켜는 방법 · 끄는 방법은 「MK2 전체 켜기」(mk2_all_start_v6.ps1) · 「MK2 엣지」 런처와 같다
#   켜기 — 구성요소마다 run_component.ps1 창을 작게(최소화) 띄운다. 이미 떠 있는 것(그 포트가 열려 있음)은 건너뛴다.
#   끄기 — 켠 순서의 반대로 프로그램과 그 창을 강제 종료한다. 누가 켰든(「MK2 전체 켜기」 로 켰어도) 엣지 넷을 끈다.
# 화면에 아무것도 묻지 않는다(데이터 스트림 런처가 숨겨 부른다). 한 일은 C:\mk2_edge\logs\mk2_link\mk2_link_<yyMMdd>.log 에 덧붙인다.
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('Start', 'Stop', 'Status')]
  [string]$Action
)

. (Join-Path $PSScriptRoot 'edge_common.ps1')
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RUN       = Join-Path $PSScriptRoot 'run_component.ps1'
$KEEPALIVE = Join-Path $PSScriptRoot 'mk2_all_start_v6.ps1'   # -WslWindow 로 부르면 「WSL 을 켜 두는 창」 이 된다
# 데이터 스트림을 따라 켜고 끄는 구성요소 — edge_common.ps1 의 이름, 켜는 순서. 바꾸려면 이 줄만 고친다
$LINKED    = @('mosquitto', 'otelcol', 'prometheus', 'availability')
$LINK_LOGS = Join-Path $LOGS 'mk2_link'
New-Item -ItemType Directory -Force $LINK_LOGS | Out-Null
$LOG       = Join-Path $LINK_LOGS ('mk2_link_{0}.log' -f (Get-Date -Format yyMMdd))

function Log([string]$Text) {
  $line = '{0}  {1,-6} {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Action, $Text
  Write-Host $line
  try { Add-Content -LiteralPath $LOG -Value $line -Encoding UTF8 } catch { }
}

# 「WSL 을 켜 두는 창」(mk2_all_start_v5 · v6 의 -WslWindow) — 떠 있는 것
function Get-KeepAliveWindows {
  @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -like '*mk2_all_start*' -and $_.CommandLine -like '*-WslWindow*' })
}

function Show-State {
  $up = 0
  foreach ($k in $LINKED) {
    $c = $COMPONENTS[$k]
    $isUp = Test-Listening $c.Port
    if ($isUp) { $up++ }
    Log ('  {0,-6} :{1,-5} {2}' -f $(if ($isUp) { '떠 있음' } else { '꺼짐' }), $c.Port, $c.Label)
  }
  $ka = @(Get-KeepAliveWindows).Count
  Log ('  WSL 을 켜 두는 창: {0}' -f $(if ($ka -gt 0) { '떠 있음' } else { '없음' }))
  return $up
}

switch ($Action) {
  'Start' {
    Log '== 켜기 (데이터 스트림 실행)'
    # 1 늘 켜 두는 것 — WSL 을 켜 두는 창이 없으면 띄운다(끄기 때는 끄지 않는다)
    if (@(Get-KeepAliveWindows).Count -gt 0) { Log 'WSL 을 켜 두는 창: 이미 떠 있음' }
    elseif (Test-Path -LiteralPath $KEEPALIVE) {
      Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $KEEPALIVE, '-WslWindow') -WindowStyle Minimized
      Log 'WSL 을 켜 두는 창: 켬 (작게)'
    }
    else { Log ('WSL 을 켜 두는 창: {0} 이 없어 띄우지 못함' -f $KEEPALIVE) }
    # 2 엣지 스택 — 켜는 순서대로, 가용성 판정기는 브로커가 열린 뒤
    foreach ($k in $LINKED) {
      $c = $COMPONENTS[$k]
      if (Test-Listening $c.Port) { Log ('{0}: 이미 떠 있음 (:{1})' -f $c.Label, $c.Port); continue }
      if ($k -eq 'availability') {
        $waited = 0
        while (-not (Test-Listening 1883) -and $waited -lt 10000) { Start-Sleep -Milliseconds 500; $waited += 500 }
        if (-not (Test-Listening 1883)) { Log ('{0}: 브로커(1883)가 안 떠 있어 켜지 않았다' -f $c.Label); continue }
      }
      Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $RUN, '-Name', $k) -WindowStyle Minimized
      Log ('{0}: 켬 (:{1}, 창은 작게)' -f $c.Label, $c.Port)
      Start-Sleep -Milliseconds 800
    }
    # 3 다 떴는지 — 최대 20초 기다렸다가 한 번 적는다
    $waited = 0
    while ($waited -lt 20000) {
      $n = @($LINKED | Where-Object { Test-Listening $COMPONENTS[$_].Port }).Count
      if ($n -eq $LINKED.Count) { break }
      Start-Sleep -Milliseconds 1000; $waited += 1000
    }
    $up = Show-State
    Log ('== 켜기 끝: 엣지 스택 떠 있음 {0}/{1}' -f $up, $LINKED.Count)
  }
  'Stop' {
    Log '== 끄기 (데이터 스트림 정지)'
    $rev = @($LINKED)
    [array]::Reverse($rev)
    foreach ($k in $rev) {
      $procs = @(Get-EdgeProcesses $k)
      foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
      foreach ($w in @(Get-ComponentWindows $k)) { Stop-Process -Id $w.ProcessId -Force -ErrorAction SilentlyContinue }
      Log ('{0}: 끔({1})' -f $COMPONENTS[$k].Label, $procs.Count)
    }
    Start-Sleep -Milliseconds 1500
    Log 'WSL 을 켜 두는 창 · 임무 이력 서버 · PostgreSQL · DS 기록 적재기: 그대로 둠'
    $up = Show-State
    Log ('== 끄기 끝: 엣지 스택 떠 있음 {0}/{1}' -f $up, $LINKED.Count)
  }
  'Status' {
    $up = Show-State
    Log ('엣지 스택 떠 있음 {0}/{1} · 기록 {2}' -f $up, $LINKED.Count, $LOG)
  }
}
