# DS · MK2 연동 되돌리기 v1 (2026-12-04) — ds_link_apply_v1.ps1 로 바꾼 것을 적용 전으로 되돌린다.
#   cmd 에서:
#     powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_rollback_v1.ps1
#     powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\data_stream_fix\launcher\ds_link_rollback_v1.ps1 -DropTables   (쌓인 DS 기록 표까지 지움)
#
# 하는 일 (한 단계가 틀려도 멈추지 않고 다음 단계로 간다 — 끝에 단계마다 OK · 실패를 모아 보여 준다)
#   0 확인       데이터 스트림 런처와 창이 꺼져 있나
#   1 MK2 끄기   엣지 스택 넷을 끈다 (지금 9091 로 떠 있는 Prometheus 포함)
#   2 적재기     DS 기록 적재기 서비스를 끄고 뺀다 (-DropTables 면 표까지 지운다. 없으면 표 · 쌓인 기록은 남긴다)
#   3 DS 런처    깔린 launcher.ps1 에서 끼운 두 줄(Part-Hook "Mk2Start" · "Mk2Stop")을 빼고 부품 parts\15_mk2.ps1 을 지운다
#   4 연결       launcher.local.json 에서 "mk2Ctl" 을 뺀다
#   5 바로가기   이 폴더(data_stream_fix)를 가리키는 「MK2 전체 켜기」 · 「MK2 엣지」 · 「MK2 엣지 상태 확인」 을
#                원본(C:\mk2_edge\launcher\ 의 mk2_all_start_v5 · edge_launcher · edge_status)으로 돌려 놓는다
# 기존 파일(C:\mk2_edge\launcher\ 등)은 적용 때도 안 바꿨으므로 되돌릴 것이 없다 — 원본 런처로 켜면 Prometheus 는 예전처럼 9090 이다.
# 데이터 스트림 저장소(WSL) · 임무 이력 서버 · PostgreSQL · 임무 이력 표 · WSL 을 켜 두는 창은 건드리지 않는다.
# data_stream_fix 폴더는 그대로 남는다(아무도 부르지 않는다). 다시 적용하려면 ds_link_apply_v1.ps1 을 다시 돌린다.
# 화면에 나온 것은 전부 C:\mk2_edge\logs\ds_link\rollback_<시각>\rollback.log 에도 남는다.
param(
  [switch]$DropTables                           # DS 기록 표 아홉 개까지 지운다 (기본은 남김)
)

. (Join-Path $PSScriptRoot 'edge_common.ps1')       # 이 폴더의 판 — 엣지 프로그램을 찾아 끄는 데 쓴다(원본과 같은 실행 파일)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:WSL_UTF8 = '1'
$ErrorActionPreference = 'Continue'

$STAMP    = Get-Date -Format yyMMdd_HHmmss
$LINKLOGS = Join-Path $LOGS 'ds_link'
$WORK     = Join-Path $LINKLOGS ('rollback_{0}' -f $STAMP)
New-Item -ItemType Directory -Force $WORK | Out-Null
$TRANSCRIPT = Join-Path $WORK 'rollback.log'
try { Start-Transcript -Path $TRANSCRIPT | Out-Null } catch { }

$FIX       = Split-Path -Parent $PSScriptRoot                          # C:\mk2_edge\data_stream_fix
$ORIG      = Join-Path $EDGE 'launcher'                                # 원본 런처 자리
$LINK      = Join-Path $PSScriptRoot 'mk2_link_v1.ps1'
$DS_DIR    = Join-Path $env:USERPROFILE 'DataStreamLauncher'
$LOCALJSON = Join-Path $DS_DIR 'launcher.local.json'
$DS_LAUNCH = Join-Path $DS_DIR 'launcher.ps1'
$PART_DST  = Join-Path $DS_DIR 'parts\15_mk2.ps1'
$DESK      = [Environment]::GetFolderPath('Desktop')
$PS_EXE    = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$FIX_WSL   = '/mnt/' + $FIX.Substring(0, 1).ToLower() + ($FIX.Substring(2) -replace '\\', '/')
$UNINSTALL = $FIX_WSL + '/ds_history_laptop/ds_history_uninstall_v1.sh'
# 바로가기 셋 — 원본 대상 · 인자 · 설명 (원본 make_shortcuts.ps1 · make_shortcuts_all_v5.ps1 과 같은 값)
$SHORTCUTS = @(
  @{ Name = 'MK2 전체 켜기.lnk'; File = 'mk2_all_start_v5.ps1'; Pre = '-NoExit -NoProfile -ExecutionPolicy Bypass'
     Desc = 'MK2 전체 - 엣지 스택 + 노트북 서버를 켜고, 상태 창과 상태판 창(1~4)으로 보며 30초마다 자동 저장' },
  @{ Name = 'MK2 엣지.lnk'; File = 'edge_launcher.ps1'; Pre = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden'
     Desc = 'MK2 엣지 - 켜기 · 끄기 · 상태 · 시험' },
  @{ Name = 'MK2 엣지 상태 확인.lnk'; File = 'edge_status.ps1'; Pre = '-NoExit -NoProfile -ExecutionPolicy Bypass'
     Desc = 'MK2 엣지 - 상태 확인(읽기만)' }
)
$results   = [ordered]@{}

function Step([string]$Text) { Write-Host ''; Write-Host ('== ' + $Text) -ForegroundColor Cyan }
function Info([string]$Text) { Write-Host ('   ' + $Text) }
function Mark([string]$Name, [bool]$Ok, [string]$Why = '') {
  $results[$Name] = $(if ($Ok) { 'OK' } else { '실패 - ' + $Why })
  if (-not $Ok) { Write-Host ('   !! ' + $Why) -ForegroundColor Red }
}
function Run-Native([string]$Exe, [string[]]$Argv) {
  $out = & $Exe @Argv 2>&1
  $code = $LASTEXITCODE
  foreach ($l in @($out)) { Write-Host ('   ' + "$l") }
  return $code
}
function Get-Native([string]$Exe, [string[]]$Argv) {
  $out = & $Exe @Argv 2>&1
  $script:NativeCode = $LASTEXITCODE
  return @($out | ForEach-Object { "$_" })
}

Write-Host ('# DS · MK2 연동 되돌리기 v1 - {0}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Write-Host ('  기록 폴더: {0}' -f $WORK)

# ---------------------------------------------------------------- 0 확인
Step '0 확인 — 데이터 스트림이 꺼져 있나'
$cfg = $null
try { $cfg = Get-Content -LiteralPath $LOCALJSON -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
$Distro  = if ($cfg -and $cfg.distro) { [string]$cfg.distro } else { 'Ubuntu-26.04' }
$RepoDir = if ($cfg -and $cfg.repoDir) { [string]$cfg.repoDir } else { '' }
Info ('데이터 스트림: 배포판 {0} · 저장소 {1}' -f $Distro, $(if ($RepoDir) { $RepoDir } else { '(모름)' }))
$launcherProcs = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*DataStreamLauncher*launcher.ps1*' })
if ($launcherProcs.Count -gt 0) {
  Write-Host ''
  Write-Host '!! 멈춤: 데이터 스트림 런처가 열려 있다 — 실행 중이면 「정지」 한 뒤 런처 창을 닫고 다시 돌린다' -ForegroundColor Red
  try { Stop-Transcript | Out-Null } catch { }
  exit 1
}
if ($RepoDir) {
  $running = @(Get-Native 'wsl.exe' @('-d', $Distro, '--cd', $RepoDir, '--exec', 'tools/ds_status.sh') | Where-Object { $_.Trim() })
  if ($script:NativeCode -eq 0 -and $running.Count -gt 0) {
    Write-Host ''
    Write-Host ('!! 멈춤: 데이터 스트림 창이 돌고 있다 ({0}) — 런처에서 「정지」 한 뒤 다시 돌린다' -f (($running | ForEach-Object { ($_ -split "`t")[0] }) -join ', ')) -ForegroundColor Red
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
  }
}

# ---------------------------------------------------------------- 1 MK2 엣지 스택 끄기
Step '1 MK2 엣지 스택 끄기'
& $LINK -Action Stop
Mark '1 MK2 엣지 스택 끄기' $true

# ---------------------------------------------------------------- 2 DS 기록 적재기
Step ('2 DS 기록 적재기 서비스 끄기 · 빼기{0}' -f $(if ($DropTables) { ' + 표 지우기' } else { ' (표 · 쌓인 기록은 남김)' }))
$argv = @('-d', $Distro, '-u', 'root', '--exec', 'bash', $UNINSTALL)
if ($DropTables) { $argv += '--drop-tables' }
$code = Run-Native 'wsl.exe' $argv
Mark '2 DS 기록 적재기' ($code -eq 0) ('끝 코드 {0}' -f $code)

# ---------------------------------------------------------------- 3 데이터 스트림 런처 (깔린 자리)
Step ('3 데이터 스트림 런처 — {0} 에서 두 줄 빼기 · 부품 지우기' -f $DS_DIR)
try {
  if (Test-Path -LiteralPath $DS_LAUNCH) {
    $text  = [System.IO.File]::ReadAllText($DS_LAUNCH, [System.Text.Encoding]::UTF8)
    $nl    = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $all   = $text -split "`r?`n"
    $keep  = @($all | Where-Object { $_.Trim() -notlike 'Part-Hook "Mk2Start"*' -and $_.Trim() -notlike 'Part-Hook "Mk2Stop"*' })
    $taken = $all.Count - $keep.Count
    if ($taken -gt 0) { [System.IO.File]::WriteAllText($DS_LAUNCH, ($keep -join $nl), (New-Object System.Text.UTF8Encoding($true))) }
    Info ('launcher.ps1: 뺀 줄 {0}개' -f $taken)
  }
  if (Test-Path -LiteralPath $PART_DST) { Remove-Item -LiteralPath $PART_DST -Force; Info ('지움: {0}' -f $PART_DST) }
  $left = 0
  if (Test-Path -LiteralPath $DS_LAUNCH) {
    $left = @([System.IO.File]::ReadAllText($DS_LAUNCH, [System.Text.Encoding]::UTF8) -split "`r?`n" |
        Where-Object { $_.Trim() -like 'Part-Hook "Mk2St*' }).Count
  }
  Mark '3 DS 런처' ($left -eq 0 -and -not (Test-Path -LiteralPath $PART_DST)) ('남은 줄 {0}개 · 부품 남음 {1}' -f $left, (Test-Path -LiteralPath $PART_DST))
}
catch { Mark '3 DS 런처' $false $_.Exception.Message }

# ---------------------------------------------------------------- 4 launcher.local.json
Step '4 launcher.local.json 에서 "mk2Ctl" 빼기'
try {
  if (Test-Path -LiteralPath $LOCALJSON) {
    $c = Get-Content -LiteralPath $LOCALJSON -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($c.PSObject.Properties.Name -contains 'mk2Ctl') {
      $c.PSObject.Properties.Remove('mk2Ctl')
      ($c | ConvertTo-Json) | Set-Content -LiteralPath $LOCALJSON -Encoding UTF8
      Info '"mk2Ctl" 을 뺐다'
    }
    else { Info '"mk2Ctl" 이 이미 없다' }
    $now = Get-Content -LiteralPath $LOCALJSON -Raw -Encoding UTF8 | ConvertFrom-Json
    Mark '4 launcher.local.json' (-not ($now.PSObject.Properties.Name -contains 'mk2Ctl')) '"mk2Ctl" 이 아직 남아 있다'
  }
  else { Mark '4 launcher.local.json' $true }
}
catch { Mark '4 launcher.local.json' $false $_.Exception.Message }

# ---------------------------------------------------------------- 5 바로가기
Step '5 바로가기 — data_stream_fix 를 가리키는 것만 원본으로'
try {
  $ws = New-Object -ComObject WScript.Shell
  $bad = 0
  foreach ($s in $SHORTCUTS) {
    $path = Join-Path $DESK $s.Name
    if (-not (Test-Path -LiteralPath $path)) { Info ('{0}: 없음' -f $s.Name); continue }
    $lnk = $ws.CreateShortcut($path)
    if ($lnk.Arguments -notlike '*data_stream_fix*') { Info ('{0}: 이미 원본' -f $s.Name); continue }
    $target = Join-Path $ORIG $s.File
    if (-not (Test-Path -LiteralPath $target)) { Info ('!! {0} 이 없다' -f $target); $bad++; continue }
    $lnk.TargetPath = $PS_EXE
    $lnk.Arguments = ('{0} -File "{1}"' -f $s.Pre, $target)
    $lnk.WorkingDirectory = $EDGE
    $lnk.Description = $s.Desc
    $lnk.Save()
    Info ('{0} → {1}' -f $s.Name, $target)
  }
  Mark '5 바로가기' ($bad -eq 0) ('원본 파일이 없는 것 {0}개' -f $bad)
}
catch { Mark '5 바로가기' $false $_.Exception.Message }

# ---------------------------------------------------------------- 끝
Write-Host ''
Write-Host '== 결과' -ForegroundColor Cyan
foreach ($k in $results.Keys) { Write-Host ('   {0,-24} {1}' -f $k, $results[$k]) }
Write-Host ''
Write-Host '되돌린 뒤: 데이터 스트림은 MK2 를 켜고 끄지 않는다. MK2 는 예전처럼 바탕화면 「MK2 전체 켜기」(원본 v5 · Prometheus 9090)로 켠다.'
Write-Host '          (데이터 스트림 디지털 트윈 3D 창도 9090 을 쓰므로 둘을 같이 켜면 예전처럼 부딪힐 수 있다)'
Write-Host '          임무 이력 서버 · PostgreSQL 은 그대로 돈다. data_stream_fix 폴더는 남아 있다(아무도 부르지 않는다).'
Write-Host ('다시 적용하려면: powershell -NoProfile -ExecutionPolicy Bypass -File {0}' -f (Join-Path $PSScriptRoot 'ds_link_apply_v1.ps1'))
Write-Host ('기록: {0}' -f $TRANSCRIPT)
try { Stop-Transcript | Out-Null } catch { }
