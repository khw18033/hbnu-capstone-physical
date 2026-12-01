# 360 카메라 — 바탕화면 바로가기 「360 카메라 실행」 을 만든다 (2026-12-01 · v1)
#   누르면: WSL 의 데이터 스트림 저장소에서 360camera_work/stream_to_server.py 를 「360 카메라」 창으로 띄운다.
#   보낼 곳은 이 PC 의 데이터 스트림 360 입구(http://127.0.0.1:10001/upload_pano) 한 곳이다.
#   Ctrl+C 로 끄면 통계를 보여 주고, 아무 키나 누르면 창이 닫힌다.
#   같은 이름의 바로가기가 있으면 다시 적는다. 바로가기를 고칠 때도 속성 창 대신 이 스크립트를 다시 돌린다
#   (명령이 길어서 속성 창의 대상 칸에서 고치면 잘릴 수 있다).
# WSL 배포판 · 데이터 스트림 저장소 자리 (앞의 것이 있으면 그것을 쓴다)
#   1. -Distro · -RepoDir 로 준 값
#   2. 데이터 스트림 바탕화면 설치가 적어 둔 %USERPROFILE%\DataStreamLauncher\launcher.local.json
#   3. 배포판 Ubuntu-26.04, 저장소는 그 배포판 사용자의 ~/data_stream (데이터 스트림 런처의 기본값과 같다)
#   그 저장소에 360camera_work/stream_to_server.py 와 가상환경(venv)이 없으면 만들지 않고 멈춘다.
# 실행: cmd 에서  powershell -NoProfile -ExecutionPolicy Bypass -File C:\mk2_edge\launcher\make_shortcut_360cam_v1.ps1
#       배포판 · 자리를 직접 줄 때는 뒤에  -Distro Ubuntu-26.04 -RepoDir /home/<사용자>/data_stream
param(
    [string]$Distro,
    [string]$RepoDir
)
$ErrorActionPreference = 'Stop'

$wsl  = Join-Path $env:WINDIR 'System32\wsl.exe'
$desk = [Environment]::GetFolderPath('Desktop')
$py   = './venv/bin/python'
$up   = 'http://127.0.0.1:10001/upload_pano'

# 데이터 스트림 런처가 적어 둔 값
$local = Join-Path $env:USERPROFILE 'DataStreamLauncher\launcher.local.json'
if (Test-Path $local) {
    $j = Get-Content $local -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $Distro  -and $j.distro)  { $Distro  = $j.distro }
    if (-not $RepoDir -and $j.repoDir) { $RepoDir = $j.repoDir }
    if ($j.pythonWsl) { $py = $j.pythonWsl }
}
if (-not $Distro) { $Distro = 'Ubuntu-26.04' }
if (-not $RepoDir) {
    $wslHome = ((& $wsl -d $Distro --exec printenv HOME) -join '').Trim()
    if (-not $wslHome.StartsWith('/')) { throw "WSL 배포판 $Distro 를 열지 못했습니다. -Distro <배포판 이름> 으로 알려 주세요 (cmd 에서 wsl -l -v 로 이름 확인)." }
    $RepoDir = $wslHome + '/data_stream'
}

# 바로가기를 만들기 전에 저장소와 가상환경이 있는지 본다
$probe = ((& $wsl -d $Distro --cd $RepoDir --exec sh -c "test -f 360camera_work/stream_to_server.py && test -x $py && echo ok") -join '').Trim()
if ($probe -ne 'ok') { throw "WSL $Distro 의 $RepoDir 에 360camera_work/stream_to_server.py 또는 $py 가 없습니다. 데이터 스트림을 먼저 설치하거나 -RepoDir 로 자리를 알려 주세요." }

$inner = "printf '\033]0;360 카메라\007'; trap : INT; $py 360camera_work/stream_to_server.py --upload $up; echo; read -n1 -rsp '아무 키나 누르면 창이 닫힙니다'"

$ws   = New-Object -ComObject WScript.Shell
$path = Join-Path $desk '360 카메라 실행.lnk'
$lnk = $ws.CreateShortcut($path)
$lnk.TargetPath = $wsl
$lnk.Arguments = "-d $Distro --cd $RepoDir --exec bash -c `"$inner`""
$lnk.IconLocation = "$wsl,0"
$lnk.Description = '360 카메라 → 데이터 스트림(10001) 으로 보낸다'
$lnk.Save()
"만듦: $path"
"  WSL $Distro, 저장소 $RepoDir, 보낼 곳 $up"
