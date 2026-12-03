# DS · MK2 연동 적용 v1 (2026-12-04) — 데이터 스트림이 돌아가는 노트북에서 돌린다. 다시 돌려도 된다.
#   먼저 C:\mk2_edge 에서 git pull 로 Backend 브랜치를 받아 C:\mk2_edge\data_stream_fix\ 가 생긴 뒤(적용 매뉴얼 2단계) cmd 에서:
#     powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_apply_v1.ps1
#   되돌리기: powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_rollback_v1.ps1
#
# 기존 파일은 고치지 않는다 — Backend 의 기존 폴더 · 파일(C:\mk2_edge\launcher\ 등)도, 데이터 스트림 저장소(WSL)도 그대로다.
# 바꾸는 것은 넷뿐이다.
#   ① 바탕화면 런처가 깔린 자리(%USERPROFILE%\DataStreamLauncher): 부품 parts\15_mk2.ps1 을 넣고, launcher.ps1 의
#      Start-All · Stop-All 에 「Part-Hook "Mk2Start"」 · 「Part-Hook "Mk2Stop"」 두 줄을 끼우고, launcher.local.json 에 "mk2Ctl" 을 적는다.
#      두 줄은 줄 내용으로 자리를 찾아 끼운다(파일을 통째로 바꾸지 않는다). 런처를 다시 깔면(install_desktop.ps1) 빠진다 → 이 스크립트를 다시 돌린다.
#   ② 바탕화면 바로가기: 「MK2 전체 켜기」 → 이 폴더의 mk2_all_start_v6.ps1, 「MK2 엣지」 · 「MK2 엣지 상태 확인」(있으면) → 이 폴더의 판.
#      이 폴더의 판은 Prometheus 를 9091 로 띄우고 9091 에 묻는다(원본은 9090).
#   ③ WSL: DS 기록 적재기 서비스 ds-history 와 DB mk2 의 표 아홉 개(ds_…).
#   ④ 엣지 스택은 적용 때 한 번 끈다 — 다음에 데이터 스트림을 실행하면 이 폴더의 판으로 9091 에 뜬다.
#
# 하는 일 (차례대로 — 한 단계라도 틀리면 거기서 멈추고 까닭을 적는다)
#   0 확인     데이터 스트림 런처가 깔려 있나 · 런처와 데이터 스트림 창이 꺼져 있나 · 이 폴더에 필요한 파일이 다 있나 ·
#              9091 이 비었나 · launcher.ps1 에 두 줄을 끼울 자리가 있나
#   1 기록     지금의 launcher.ps1 · launcher.local.json · 바로가기 셋을 C:\mk2_edge\logs\ds_link\apply_<시각>\ 에 남긴다
#   2 MK2 끄기 엣지 스택 넷을 끈다 (누가 켰든)
#   3 DS 런처  부품을 넣고 두 줄을 끼운다
#   4 연결     launcher.local.json 에 "mk2Ctl" = 이 폴더의 mk2_link_v1.ps1
#   5 바로가기 위 ② 대로
#   6 적재기   DS 기록 적재기를 WSL 에 깔고 켠다 (data_stream_fix\ds_history_laptop\ds_history_install_v1.sh — root 로, 비밀번호 묻지 않음)
#   7 끝       상태를 한 번 보고, 다음에 할 일을 적는다
# 화면에 나온 것은 전부 C:\mk2_edge\logs\ds_link\apply_<시각>\apply.log 에도 남는다.

. (Join-Path $PSScriptRoot 'edge_common.ps1')       # 이 폴더의 판 (Prometheus 9091)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:WSL_UTF8 = '1'
$ErrorActionPreference = 'Continue'

$STAMP    = Get-Date -Format yyMMdd_HHmmss
$LINKLOGS = Join-Path $LOGS 'ds_link'
$WORK     = Join-Path $LINKLOGS ('apply_{0}' -f $STAMP)
New-Item -ItemType Directory -Force $WORK | Out-Null
$TRANSCRIPT = Join-Path $WORK 'apply.log'
try { Start-Transcript -Path $TRANSCRIPT | Out-Null } catch { }

$FIX       = Split-Path -Parent $PSScriptRoot                          # C:\mk2_edge\data_stream_fix
$LINK      = Join-Path $PSScriptRoot 'mk2_link_v1.ps1'
$PART_SRC  = Join-Path $FIX 'ds_launcher\parts\15_mk2.ps1'
$DS_DIR    = Join-Path $env:USERPROFILE 'DataStreamLauncher'
$LOCALJSON = Join-Path $DS_DIR 'launcher.local.json'
$DS_LAUNCH = Join-Path $DS_DIR 'launcher.ps1'
$PART_DST  = Join-Path $DS_DIR 'parts\15_mk2.ps1'
$DESK      = [Environment]::GetFolderPath('Desktop')
$PS_EXE    = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$FIX_WSL   = '/mnt/' + $FIX.Substring(0, 1).ToLower() + ($FIX.Substring(2) -replace '\\', '/')   # /mnt/c/mk2_edge/data_stream_fix

# 바로가기 셋 — 이름 · 이 폴더의 대상 · 인자 · 설명 · 없을 때 새로 만드나
$SHORTCUTS = @(
  @{ Name = 'MK2 전체 켜기.lnk'; File = 'mk2_all_start_v6.ps1'; Pre = '-NoExit -NoProfile -ExecutionPolicy Bypass'; Create = $true
     Desc = 'MK2 전체 (data_stream_fix 판, Prometheus 9091) - 엣지 스택 + 노트북 서버를 켜고 상태 창 · 상태판으로 보며 30초마다 저장' },
  @{ Name = 'MK2 엣지.lnk'; File = 'edge_launcher.ps1'; Pre = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden'; Create = $false
     Desc = 'MK2 엣지 (data_stream_fix 판, Prometheus 9091) - 켜기 · 끄기 · 상태 · 시험' },
  @{ Name = 'MK2 엣지 상태 확인.lnk'; File = 'edge_status.ps1'; Pre = '-NoExit -NoProfile -ExecutionPolicy Bypass'; Create = $false
     Desc = 'MK2 엣지 (data_stream_fix 판, Prometheus 9091) - 상태 확인(읽기만)' }
)

# launcher.ps1 에 끼우는 두 줄 — 줄 내용(앞뒤 빈칸 무시)이 같은 줄 바로 뒤에 넣는다
$ANCHOR_START = 'Set-Status (L "s_starting") $true'
$ANCHOR_STOP  = 'Stop-Windows (@(Vision-Names) + @("ds_slice", "ds_server", "ds_guard"))'
$HOOK_START   = '    Part-Hook "Mk2Start"                               # MK2 엣지 스택을 같이 켠다 (부품 15_mk2 — launcher.local.json 의 mk2Ctl 이 있을 때만)'
$HOOK_STOP    = '    Part-Hook "Mk2Stop"                                # MK2 엣지 스택을 같이 끈다 (부품 15_mk2) — 임무 이력 서버 · DB 는 그대로'

function Step([string]$Text) { Write-Host ''; Write-Host ('== ' + $Text) -ForegroundColor Cyan }
function Info([string]$Text) { Write-Host ('   ' + $Text) }
function Fail([string]$Text) {
  Write-Host ''
  Write-Host ('!! 멈춤: ' + $Text) -ForegroundColor Red
  Write-Host ('   기록: ' + $TRANSCRIPT)
  Write-Host ('   여기까지 바뀐 것을 되돌리려면: powershell -NoProfile -ExecutionPolicy Bypass -File {0}' -f (Join-Path $PSScriptRoot 'ds_link_rollback_v1.ps1'))
  try { Stop-Transcript | Out-Null } catch { }
  exit 1
}
# 바깥 프로그램을 돌려 줄마다 보여 주고(기록에도 남게) 끝 코드를 돌려준다
function Run-Native([string]$Exe, [string[]]$Argv) {
  $out = & $Exe @Argv 2>&1
  $code = $LASTEXITCODE
  foreach ($l in @($out)) { Write-Host ('   ' + "$l") }
  return $code
}
# 바깥 프로그램의 출력을 글줄로 받는다(화면에는 안 보인다)
function Get-Native([string]$Exe, [string[]]$Argv) {
  $out = & $Exe @Argv 2>&1
  $script:NativeCode = $LASTEXITCODE
  return @($out | ForEach-Object { "$_" })
}
# 줄 목록에서 내용(앞뒤 빈칸 무시)이 $Text 인 줄의 번호들
function Find-Lines([string[]]$Lines, [string]$Text) {
  $hits = @()
  for ($i = 0; $i -lt $Lines.Count; $i++) { if ($Lines[$i].Trim() -eq $Text) { $hits += $i } }
  return , $hits
}

Write-Host ('# DS · MK2 연동 적용 v1 - {0}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Write-Host ('  이 폴더: {0} · 기록 폴더: {1}' -f $FIX, $WORK)

# ---------------------------------------------------------------- 0 확인
Step '0 확인'
if (-not (Test-Path -LiteralPath $LOCALJSON) -or -not (Test-Path -LiteralPath $DS_LAUNCH)) {
  Fail ('데이터 스트림 런처가 이 기기에 깔려 있지 않다 ({0} 없음)' -f $DS_DIR)
}
try { $cfg = Get-Content -LiteralPath $LOCALJSON -Raw -Encoding UTF8 | ConvertFrom-Json } catch { Fail ('{0} 을 읽지 못했다: {1}' -f $LOCALJSON, $_.Exception.Message) }
$Distro  = if ($cfg.distro) { [string]$cfg.distro } else { 'Ubuntu-26.04' }
$RepoDir = [string]$cfg.repoDir
if (-not $RepoDir) { Fail ('{0} 에 repoDir(WSL 안 데이터 스트림 저장소 자리)이 없다' -f $LOCALJSON) }
Info ('데이터 스트림: 배포판 {0} · 저장소 {1} (저장소는 건드리지 않는다)' -f $Distro, $RepoDir)

$launcherProcs = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*DataStreamLauncher*launcher.ps1*' })
if ($launcherProcs.Count -gt 0) { Fail '데이터 스트림 런처가 열려 있다 — 실행 중이면 「정지」 한 뒤 런처 창을 닫고 다시 돌린다' }
$probe = Get-Native 'wsl.exe' @('-d', $Distro, '--cd', $RepoDir, '--exec', 'sh', '-c', 'test -f ds_resources/cli.py && echo ok')
if (($probe -join '') -notmatch 'ok') { Fail ('WSL {0} 의 {1} 에 데이터 스트림 저장소가 없다' -f $Distro, $RepoDir) }
$running = @(Get-Native 'wsl.exe' @('-d', $Distro, '--cd', $RepoDir, '--exec', 'tools/ds_status.sh') | Where-Object { $_.Trim() })
if ($running.Count -gt 0) { Fail ('데이터 스트림 창이 돌고 있다 ({0}) — 런처에서 「정지」 한 뒤 다시 돌린다' -f (($running | ForEach-Object { ($_ -split "`t")[0] }) -join ', ')) }

$need = @($LINK, $PART_SRC, (Join-Path $FIX 'ds_history_laptop\ds_history_install_v1.sh')) + @($SHORTCUTS | ForEach-Object { Join-Path $PSScriptRoot $_.File })
foreach ($f in $need) {
  if (-not (Test-Path -LiteralPath $f)) { Fail ('{0} 이 없다 — C:\mk2_edge 에서 git pull 로 Backend 브랜치를 받았는지 본다' -f $f) }
}
Info ('이 폴더의 파일: 다 있음 · Prometheus 포트 {0}' -f $PROM_PORT)

foreach ($procId in @(Get-ListenPids $PROM_PORT)) {
  $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
  if ($p -and $p.ProcessName -ne 'prometheus') { Fail ('포트 {0} 을 다른 프로그램({1}, pid {2})이 쓰고 있다 — 이 폴더 edge_common.ps1 의 $PROM_PORT 를 빈 번호로 바꾼다' -f $PROM_PORT, $p.ProcessName, $procId) }
}
Info ('포트 {0}: 비어 있음(또는 이미 우리 Prometheus)' -f $PROM_PORT)

$text  = [System.IO.File]::ReadAllText($DS_LAUNCH, [System.Text.Encoding]::UTF8)
$nl    = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = [System.Collections.Generic.List[string]]::new()
foreach ($l in ($text -split "`r?`n")) { $lines.Add($l) }
$hasStart = (Find-Lines $lines.ToArray() $HOOK_START.Trim()).Count
$hasStop  = (Find-Lines $lines.ToArray() $HOOK_STOP.Trim()).Count
$aStart   = Find-Lines $lines.ToArray() $ANCHOR_START
$aStop    = Find-Lines $lines.ToArray() $ANCHOR_STOP
if ($hasStart -eq 0 -and $aStart.Count -ne 1) { Fail ('launcher.ps1 에서 「{0}」 줄을 하나로 찾지 못했다({1}개) — 런처가 바뀐 것이니 Claude 에게 알린다' -f $ANCHOR_START, $aStart.Count) }
if ($hasStop -eq 0 -and $aStop.Count -ne 1) { Fail ('launcher.ps1 에서 「{0}」 줄을 하나로 찾지 못했다({1}개) — 런처가 바뀐 것이니 Claude 에게 알린다' -f $ANCHOR_STOP, $aStop.Count) }
Info ('런처 두 줄: 이미 있음 시작 {0} · 정지 {1} (0 이면 이번에 끼운다)' -f $hasStart, $hasStop)

$WslUser = ([string](Get-Native 'wsl.exe' @('-d', $Distro, '--exec', 'whoami') | Select-Object -First 1)).Trim()
if (-not $WslUser) { Fail ('WSL {0} 의 기본 사용자를 못 읽었다' -f $Distro) }
Info ('WSL 사용자: {0}' -f $WslUser)

# ---------------------------------------------------------------- 1 기록
Step '1 되돌릴 때 쓸 기록'
Copy-Item -LiteralPath $DS_LAUNCH -Destination (Join-Path $WORK 'launcher.ps1') -Force
Copy-Item -LiteralPath $LOCALJSON -Destination (Join-Path $WORK 'launcher.local.json') -Force
foreach ($s in $SHORTCUTS) {
  $lnk = Join-Path $DESK $s.Name
  if (Test-Path -LiteralPath $lnk) { Copy-Item -LiteralPath $lnk -Destination (Join-Path $WORK $s.Name) -Force }
}
$record = [ordered]@{
  time     = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
  fix_dir  = $FIX
  distro   = $Distro
  repo_dir = $RepoDir
  wsl_user = $WslUser
}
($record | ConvertTo-Json) | Set-Content -LiteralPath (Join-Path $WORK 'apply_record.json') -Encoding UTF8
Info ('기록: {0}' -f $WORK)

# ---------------------------------------------------------------- 2 MK2 엣지 스택 끄기
Step '2 MK2 엣지 스택 끄기 (다음에 데이터 스트림을 실행하면 이 폴더의 판으로 9091 에 뜬다)'
& $LINK -Action Stop

# ---------------------------------------------------------------- 3 데이터 스트림 런처 (깔린 자리만)
Step ('3 데이터 스트림 런처 — {0} 에 부품을 넣고 두 줄을 끼운다' -f $DS_DIR)
New-Item -ItemType Directory -Force (Split-Path $PART_DST) | Out-Null
Copy-Item -LiteralPath $PART_SRC -Destination $PART_DST -Force
Info ('부품: {0}' -f $PART_DST)
if ($hasStart -eq 0 -or $hasStop -eq 0) {
  # 뒤쪽(줄 번호가 큰 것)부터 끼워야 앞쪽 번호가 밀리지 않는다
  $ins = @()
  if ($hasStart -eq 0) { $ins += [pscustomobject]@{ At = $aStart[0]; Line = $HOOK_START } }
  if ($hasStop -eq 0)  { $ins += [pscustomobject]@{ At = $aStop[0];  Line = $HOOK_STOP } }
  foreach ($x in ($ins | Sort-Object At -Descending)) { $lines.Insert($x.At + 1, $x.Line) }
  try {
    [System.IO.File]::WriteAllText($DS_LAUNCH, ($lines -join $nl), (New-Object System.Text.UTF8Encoding($true)))
  }
  catch { Fail ('{0} 를 쓰지 못했다: {1}' -f $DS_LAUNCH, $_.Exception.Message) }
}
$check = [System.IO.File]::ReadAllText($DS_LAUNCH, [System.Text.Encoding]::UTF8) -split "`r?`n"
$n1 = (Find-Lines $check $HOOK_START.Trim()).Count
$n2 = (Find-Lines $check $HOOK_STOP.Trim()).Count
if ($n1 -ne 1 -or $n2 -ne 1) { Fail ('launcher.ps1 의 두 줄이 맞지 않다 (시작 {0}개 · 정지 {1}개, 둘 다 1 이어야 한다)' -f $n1, $n2) }
Info 'launcher.ps1: 두 줄 있음 (시작 1 · 정지 1)'

# ---------------------------------------------------------------- 4 연결 (mk2Ctl)
Step '4 연결 — launcher.local.json 에 "mk2Ctl"'
try {
  $cfg = Get-Content -LiteralPath $LOCALJSON -Raw -Encoding UTF8 | ConvertFrom-Json
  $cfg | Add-Member -NotePropertyName 'mk2Ctl' -NotePropertyValue $LINK -Force
  ($cfg | ConvertTo-Json) | Set-Content -LiteralPath $LOCALJSON -Encoding UTF8
}
catch { Fail ('{0} 에 mk2Ctl 을 적지 못했다: {1}' -f $LOCALJSON, $_.Exception.Message) }
Info ('"mk2Ctl": "{0}"' -f $LINK)

# ---------------------------------------------------------------- 5 바로가기
Step '5 바로가기 — 이 폴더의 판(Prometheus 9091)으로'
$ws = New-Object -ComObject WScript.Shell
foreach ($s in $SHORTCUTS) {
  $path = Join-Path $DESK $s.Name
  if (-not (Test-Path -LiteralPath $path) -and -not $s.Create) { Info ('{0}: 없어서 그대로 둠' -f $s.Name); continue }
  $lnk = $ws.CreateShortcut($path)
  $lnk.TargetPath = $PS_EXE
  $lnk.Arguments = ('{0} -File "{1}"' -f $s.Pre, (Join-Path $PSScriptRoot $s.File))
  $lnk.WorkingDirectory = $EDGE
  $lnk.Description = $s.Desc
  $lnk.Save()
  Info ('{0} → {1}' -f $s.Name, (Join-Path $PSScriptRoot $s.File))
}

# ---------------------------------------------------------------- 6 DS 기록 적재기
Step '6 DS 기록 적재기 — WSL 에 깔고 켠다 (몇십 초 걸린다)'
$sh = $FIX_WSL + '/ds_history_laptop/ds_history_install_v1.sh'
if ((Run-Native 'wsl.exe' @('-d', $Distro, '-u', 'root', '--exec', 'bash', $sh, $WslUser, $RepoDir)) -ne 0) { Fail 'DS 기록 적재기 설치 실패 — 위 줄의 「!!」 를 본다' }

# ---------------------------------------------------------------- 7 끝
Step '7 끝 — 지금 상태 (데이터 스트림을 켜기 전이라 엣지 스택은 꺼져 있는 것이 맞다)'
& $LINK -Action Status
Write-Host ''
Write-Host '적용 끝. 다음:' -ForegroundColor Green
Write-Host '  1) 바탕화면 「데이터 스트림 실행」 → 평소처럼 고르고 「실행」 → 20초쯤 뒤 아래로 확인:'
Write-Host ('     powershell -NoProfile -ExecutionPolicy Bypass -File {0} -Action Status' -f $LINK)
Write-Host ('  2) Prometheus 화면: {0}' -f $PROM_URL)
Write-Host ('  3) DS 기록: wsl -d {0} -u postgres -- psql -X -d mk2 -f {1}/ds_history_laptop/ds_history_check_v1.sql' -f $Distro, $FIX_WSL)
Write-Host '  데이터 스트림 런처를 다시 깔면(install_desktop.ps1) 부품 · 두 줄이 빠진다 → 이 스크립트를 다시 돌린다.'
Write-Host ('  되돌리기: powershell -NoProfile -ExecutionPolicy Bypass -File {0}' -f (Join-Path $PSScriptRoot 'ds_link_rollback_v1.ps1'))
Write-Host ('  기록: {0}' -f $TRANSCRIPT)
try { Stop-Transcript | Out-Null } catch { }
