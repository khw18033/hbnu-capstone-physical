# install.ps1 — Windows 에서 data_stream 을 설치한다 (2026-11-30).
#
#   install.cmd 를 두 번 누르거나, PowerShell 에서:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1                       이 PC 에 (WSL 안) 백엔드 + 바탕화면 런처
#   powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -Check                무엇을 할지만 본다
#   powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -Mode LauncherOnly -Url http://<서버>:10080/
#                                                                                          백엔드는 다른 기기 — 이 PC 에는 바로가기만
#
# 고르는 것
#   -Mode         Local (기본) | LauncherOnly
#   -Distro       WSL 배포판 (기본: 기본 배포판)
#   -RepoDir      WSL 안 저장소 자리 (기본: ~/data_stream). 없으면 -RepoUrl 의 -Branch 를 받는다
#   -InstallArgs  install.sh 에 넘길 인자 (예: "--mode venv --profile core", "--models yoloe targeted")
#   -Url          LauncherOnly 의 웹 런처 주소
#
# 이 파일 하나만 받아도 된다 — 저장소는 WSL 안에 받는다. 실제 프로그램은 WSL(리눅스)에서 돈다:
# fcntl 잠금 · /proc · setsid · nvidia-smi · kubectl 에 기대므로 Windows Python 으로는 돌지 않는다.
# 관리자 권한은 쓰지 않는다. 필요한 것(WSL 설치 · sudo)은 명령을 보여 주고 멈춘다.
param(
    [ValidateSet("Local", "LauncherOnly")] [string]$Mode = "Local",
    [string]$Distro,
    [string]$RepoDir,
    [string]$RepoUrl = "https://github.com/khw18033/hbnu-capstone-physical.git",
    [string]$Branch = "Data_stream",
    [string]$InstallArgs = "",
    [string]$Url = "http://localhost:10080/",
    [string]$Desktop = [Environment]::GetFolderPath("Desktop"),
    [string]$LauncherDir,                # 창 런처를 깔 자리 (기본: %USERPROFILE%\DataStreamLauncher)
    [switch]$Check
)
$ErrorActionPreference = "Stop"
$env:WSL_UTF8 = "1"                                         # wsl.exe 의 목록 출력을 UTF-16 대신 UTF-8 로
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8   # 한글이 깨지지 않게 (install.sh 출력도 UTF-8)
function Say($m) { Write-Host ("== " + $m) -ForegroundColor Cyan }
function Ok($m) { Write-Host ("  [ok]   " + $m) }
function Todo($m) { Write-Host ("  [할 일] " + $m) -ForegroundColor Yellow }
function Plan($m) { Write-Host ("  (할 것) " + $m) }

# ------------------------------------------------------------------ 바로가기만 (백엔드는 다른 기기)
if ($Mode -eq "LauncherOnly") {
    Say "바로가기만 — 웹 런처 $Url"
    $lnk = Join-Path $Desktop "데이터 스트림 웹 런처.url"
    if ($Check) { Plan "$lnk 를 만든다" }
    else {
        New-Item -ItemType Directory -Force -Path $Desktop | Out-Null
        Set-Content -Path $lnk -Encoding ASCII -Value @("[InternetShortcut]", "URL=$Url")
        Ok "바로가기: $lnk"
    }
    Write-Host "  서버 쪽: 웹 런처를 이 PC 에서 열려면 서버에서 DS_WEB_HOST=0.0.0.0 · DS_WEB_ALLOWED_HOSTS=<주소 이름> 으로 띄운다."
    Write-Host "           인증이 없으니 테일넷처럼 믿는 망에서만 연다."
    exit 0
}

# ------------------------------------------------------------------ 1. WSL
Say "1. WSL"
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Todo "WSL 이 없다 — 관리자 PowerShell 에서: wsl --install -d Ubuntu   (재부팅 뒤 이 스크립트를 다시)"
    exit 2
}
$list = @(@(& wsl.exe -l -q 2>$null) | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
if (-not $list) {
    Todo "WSL 배포판이 없다 — PowerShell 에서: wsl --install -d Ubuntu   (사용자 이름을 만든 뒤 이 스크립트를 다시)"
    exit 2
}
if (-not $Distro) { $Distro = $list[0] }
if ($list -notcontains $Distro) { throw "WSL 배포판 '$Distro' 가 없다 — 있는 것: $($list -join ', ')" }
$wslHome = ((& wsl.exe -d $Distro --exec sh -c 'echo $HOME') -join "").Trim()
if (-not $RepoDir) { $RepoDir = "$wslHome/data_stream" }
Ok "배포판 $Distro · 저장소 $RepoDir"

# ------------------------------------------------------------------ 2. 저장소
Say "2. 저장소"
$has = ((& wsl.exe -d $Distro --exec sh -c "test -f '$RepoDir/ds_resources/cli.py' && echo ok") -join "")
if ($has -match "ok") { Ok "있음" }
else {
    $git = ((& wsl.exe -d $Distro --exec sh -c "command -v git || true") -join "").Trim()
    if (-not $git) { Todo "WSL 에 git 이 없다 — WSL 창에서: sudo apt-get install -y git"; exit 2 }
    if ($Check) { Plan "git clone -b $Branch $RepoUrl $RepoDir" }
    else {
        & wsl.exe -d $Distro --exec git clone -b $Branch $RepoUrl $RepoDir
        if ($LASTEXITCODE -ne 0) { throw "저장소를 받지 못했다 ($RepoUrl)" }
        Ok "받음"
    }
}

# ------------------------------------------------------------------ 3. 백엔드 (WSL 안 install.sh)
Say "3. 백엔드 (WSL 안)"
$shArgs = @()
if ($InstallArgs) { $shArgs += ($InstallArgs -split '\s+' | Where-Object { $_ }) }
if ($Check) { $shArgs += "--check" }
if ($Check -and -not ($has -match "ok")) {
    Plan "bash install/install.sh $($shArgs -join ' ')   (저장소를 받은 뒤)"
}
else {
    & wsl.exe -d $Distro --cd $RepoDir --exec bash install/install.sh @shArgs
    $rc = $LASTEXITCODE
    if ($rc -eq 2) {
        Write-Host ""
        Todo "위 sudo 명령은 WSL 창(시작 메뉴의 $Distro)에서 돌린 뒤 이 스크립트를 다시 실행한다"
        exit 2
    }
    if ($rc -ne 0) { throw "install.sh 가 실패했다 (코드 $rc)" }
}

# ------------------------------------------------------------------ 4. 바탕화면 런처 (저장소의 install_desktop.ps1 그대로)
Say "4. 바탕화면 런처"
$unc = "\\wsl.localhost\$Distro" + ($RepoDir -replace '/', '\') + "\tools\launcher\install_desktop.ps1"
if ($Check) { Plan "$unc -Distro $Distro -RepoDir $RepoDir" }
elseif (-not (Test-Path $unc)) { Todo "런처 설치 파일을 찾지 못했다: $unc" }
else {
    $dArgs = @("-Distro", $Distro, "-RepoDir", $RepoDir, "-Desktop", $Desktop)
    if ($LauncherDir) { $dArgs += @("-Dest", $LauncherDir) }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $unc @dArgs
    if ($LASTEXITCODE -ne 0) { throw "바탕화면 런처 설치가 실패했다" }
}

Say "끝"
Write-Host "  바탕화면: 「데이터 스트림 실행」(창 런처) · 「데이터 스트림 웹 런처」(브라우저)"
Write-Host "  사용법: $RepoDir/README.ko.md"
if ($Check) { Write-Host "  (-Check: 아무것도 바꾸지 않았다)" }
