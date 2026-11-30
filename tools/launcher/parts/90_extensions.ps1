# 부품 90_extensions — 확장 탭: 소스 · 모델 · 대상을 코드 없이 더한다 (2026-11-30)
# 카드 넷. 카드마다 단계 띠(입력 → 검사 → 등록 → 쓸 수 있음)와 결과 칸이 있다. 끝난 단계에 ✓, 실패에 ✕, 주의에 ! .
#   소스 추가  tools/source_add.py — 이름 · 주소 · 카메라 포트 · 경로 → --test(연결 시험) → --save(넣기) → 소스 줄에 생김
#   모델 추가  tools/fetch_models.py — 레지스트리 모델 고르기(--models … --check · 받기) 또는 파일(--slots 로 자리 확인 · --place)
#              → 넣은 뒤 tools/model_check.py 로 실제로 열리는지 / 받은 뒤 --check 로 다시 확인
#   대상 추가  vision/cue_catalog.py — 영문 이름 · 크기 · 색 · 글 단서 → --check-prompt → --save-target
#              (vision/assets/targets/<이름>.json) → 카탈로그 다시 읽기 + --check(임시 프로필)로 이 PC 에서 쓸 수 있나
#   외부 기능 추가  ds_resources/extensions.py — manifest(폴더 · 파일 · 주소) → check(라이선스 코드 · 가중치) →
#              install(작업 센터 ext_install) → test(장 한 장으로 Adapter.step, 작업 센터 ext_test) → register
#              → 기능 단계의 그 capability 선택지에 「외부 · 성능 보장 안 함」 꼬리표와 함께 (2026-11-30)
# 본문의 「소스 추가」 대화 상자 · 「모델 추가」(파일에서 추가) 단추는 그대로 둔다 — 같은 도구를 부르는 다른 입구일 뿐이다.
#
# 오래 걸리는 일(모델 받기 · 파일 넣기 + 적재 시험)은 작업 센터의 Start-DsTask($kind, $argsJson) 이 있으면 그리로 보낸다
# (부품 80_tasks). 없으면 숨긴 wsl 로 돌리고 결과 파일을 1초마다 본다 — 그동안 「진행 중」만 보인다(가짜 % 없음).
# 짧은 검사(연결 시험 · 글 검사 · 자리 확인)는 본문의 Invoke-Wsl 로 기다려 읽는다 (본문 대화 상자와 같다).
#
# 본문이 부르는 자리
#   Part-Hook "ExtPanel" @($tExt)   — 탭 안에 카드 넷을 만든다 (모델 목록은 탭에 처음 들어올 때 읽는다)
# 색은 부품 05_theme 의 $script:Theme (Th) 만, 글꼴은 $script:UiFont* 를 쓴다.

# 색은 부품 05_theme 의 $script:Theme 한 곳 — 여기서 토큰 표를 다시 두지 않는다 (2026-11-30 검토 지적)
if ($null -eq $script:Theme) { $script:Theme = @{} }
if (-not (Get-Command Th -CommandType Function -ErrorAction SilentlyContinue)) {
    function Th($k) {
        $v = $script:Theme[$k]
        if ($v -is [System.Drawing.Color]) { return $v }
        $c = [System.Drawing.ColorTranslator]::FromHtml([string]$v); $script:Theme[$k] = $c; return $c
    }
}
if ($null -eq $script:UiFont) {
    $script:UiFont      = New-Object System.Drawing.Font("Malgun Gothic", 9)
    $script:UiFontBold  = New-Object System.Drawing.Font("Malgun Gothic", 9, [System.Drawing.FontStyle]::Bold)
    $script:UiFontTitle = New-Object System.Drawing.Font("Malgun Gothic", 10, [System.Drawing.FontStyle]::Bold)
    $script:UiFontSmall = New-Object System.Drawing.Font("Malgun Gothic", 8)
}

$Str["ext_tab"]        = @{ ko = "확장"; en = "Extensions" }
$Str["ext_title"]      = @{ ko = "확장 — 코드를 고치지 않고 더하기"; en = "Extensions — add without touching code" }
$Str["ext_sum"]        = @{ ko = "카드마다 입력 → 검사 → 등록 → 쓸 수 있음 순서로 갑니다. 끝난 단계에 ✓, 막힌 단계에 ✕ 와 까닭이 붙습니다";
                            en = "Each card goes Input → Check → Register → Ready. Finished steps get ✓; a blocked step gets ✕ and the reason" }
$Str["ext_st_input"]   = @{ ko = "입력"; en = "Input" }
$Str["ext_st_check"]   = @{ ko = "검사"; en = "Check" }
$Str["ext_st_reg"]     = @{ ko = "등록"; en = "Register" }
$Str["ext_st_ready"]   = @{ ko = "쓸 수 있음"; en = "Ready" }
$Str["ext_busy"]       = @{ ko = "진행 중"; en = "In progress" }
$Str["ext_task_sent"]  = @{ ko = "작업 센터로 보냈습니다 ({0}) — 진행 · 로그는 작업 탭, 끝나면 결과는 여기에도 뜹니다"; en = "Sent to the task center ({0}) — progress and log in the Tasks tab; the result also shows here when done" }
$Str["ext_fail_read"]  = @{ ko = "결과를 읽지 못했습니다: {0}"; en = "Could not read the result: {0}" }
# 소스
$Str["ext_src_title"]  = @{ ko = "소스 추가"; en = "Add a source" }
$Str["ext_src_sub"]    = @{ ko = "새 카메라 기기를 시험해 보고 넣습니다"; en = "Test a new camera, then add it" }
$Str["ext_src_force"]  = @{ ko = "시험 없이 넣기 (기기를 아직 안 켬)"; en = "Add without a test (device not on yet)" }
$Str["ext_src_empty"]  = @{ ko = "이름과 주소를 적고 「연결 시험」을 누르면 결과가 여기에 나옵니다"; en = "Enter a name and address, then press 'Test the link' to see the result here" }
$Str["ext_src_name_bad"] = @{ ko = "이름은 영문 소문자로 시작하고 영문 소문자 · 숫자 · _ · - 만 (2~21자)"; en = "Name: start with a lowercase letter; lowercase, digits, _ or - only (2-21 chars)" }
$Str["ext_src_need_test"] = @{ ko = "먼저 「연결 시험」을 통과해야 넣습니다 — 기기를 아직 안 켰으면 아래 상자를 켜고 넣습니다";
                               en = "Pass 'Test the link' first — if the device is not on yet, tick the box below and add" }
$Str["ext_src_ready"]  = @{ ko = "「소스」 단계에 {0} 이 생겼습니다. 데이터 스트림을 다시 시작하면 영상이 들어옵니다";
                            en = "{0} now appears in the Sources step. Restart the data stream to receive its video" }
# 모델
$Str["ext_mdl_title"]  = @{ ko = "모델 추가"; en = "Add a model" }
$Str["ext_mdl_sub"]    = @{ ko = "레지스트리 모델을 받거나 파일을 넣습니다"; en = "Download a registry model or place a file" }
$Str["ext_mdl_empty"]  = @{ ko = "모델을 고르거나 파일을 찾은 뒤 「검사」를 누르면 결과가 여기에 나옵니다"; en = "Pick a model or find a file, then press Check to see the result here" }
$Str["ext_mdl_model"]  = @{ ko = "모델"; en = "Model" }
$Str["ext_mdl_or"]     = @{ ko = "또는 파일"; en = "or a file" }
$Str["ext_mdl_file"]   = @{ ko = "파일"; en = "File" }
$Str["ext_mdl_browse"] = @{ ko = "찾기…"; en = "Browse…" }
$Str["ext_mdl_get"]    = @{ ko = "받기"; en = "Download" }
$Str["ext_mdl_put"]    = @{ ko = "넣기"; en = "Place" }
$Str["ext_mdl_loading"] = @{ ko = "모델 목록을 읽는 중"; en = "Reading the model list" }
$Str["ext_mdl_nolist"] = @{ ko = "모델 목록을 못 읽었습니다 — 파일로 넣을 수는 있습니다"; en = "Could not read the model list — you can still place a file" }
$Str["ext_mdl_have"]   = @{ ko = "✓ 있음"; en = "✓ present" }
$Str["ext_mdl_miss"]   = @{ ko = "없음"; en = "missing" }
$Str["ext_mdl_manual"] = @{ ko = "직접 놓기"; en = "place by hand" }
$Str["ext_mdl_all_ok"] = @{ ko = "{0}: 파일 {1}개가 모두 있고 맞습니다 — 이미 쓸 수 있습니다"; en = "{0}: all {1} files are present and verified — already usable" }
$Str["ext_mdl_can_get"] = @{ ko = "{0}: 받을 파일 {1}개 — 「받기」로 내려받습니다 (크기에 따라 몇 분)"; en = "{0}: {1} files to download — press Download (may take minutes)" }
$Str["ext_mdl_manual_m"] = @{ ko = "{0}: 직접 놓아야 하는 파일이 있습니다 — 「파일」로 넣습니다`n{1}"; en = "{0}: some files must be placed by hand — use File`n{1}" }
$Str["ext_mdl_slot_ok"] = @{ ko = "레지스트리 자리가 있습니다: {0} — 「넣기」를 누르면 sha256 을 확인하고 넣습니다";
                             en = "Registry slot found: {0} — press Place to verify sha256 and place it" }
$Str["ext_mdl_slot_no"] = @{ ko = "레지스트리에 이 이름의 자리가 없습니다: {0} — 파일 이름을 레지스트리와 맞춥니다";
                             en = "No registry slot with this name: {0} — rename the file to match the registry" }
$Str["ext_mdl_got"]    = @{ ko = "받기가 끝났습니다 — 다시 확인합니다"; en = "Download finished — checking again" }
$Str["ext_mdl_placed"] = @{ ko = "넣었습니다: {0}"; en = "Placed: {0}" }
$Str["ext_mdl_opened"] = @{ ko = "실제로 열립니다 — 다음 실행부터 씁니다"; en = "Opens fine — used from the next run" }
$Str["ext_mdl_notopen"] = @{ ko = "넣었지만 열리지 않는 파일이 있습니다: {0}"; en = "Placed, but some files do not open: {0}" }
$Str["ext_mdl_still"]  = @{ ko = "아직 없는 파일이 있습니다: {0}"; en = "Some files are still missing: {0}" }
# 대상
$Str["ext_tgt_title"]  = @{ ko = "대상 추가"; en = "Add a target" }
$Str["ext_tgt_sub"]    = @{ ko = "찾을 물체를 이름 · 크기 · 색 · 글로 등록합니다"; en = "Register an object by name, size, colour, text" }
$Str["ext_tgt_sub_tip"] = @{ ko = "지정 물체 탐지가 찾을 대상 — vision/assets/targets/<이름>.json 으로 저장됩니다"; en = "A target for targeted detection — saved as vision/assets/targets/<name>.json" }
$Str["ext_tgt_empty"]  = @{ ko = "영문 이름과 글 단서를 적고 「검사」를 누르면 결과가 여기에 나옵니다"; en = "Enter an English name and text cue, then press Check to see the result here" }
$Str["ext_tgt_name"]   = @{ ko = "이름(영문)"; en = "Name" }
$Str["ext_tgt_size"]   = @{ ko = "크기 mm"; en = "Size mm" }
$Str["ext_tgt_size_tip"] = @{ ko = "가로x세로x높이 (mm), 예: 300x300x700 — 비우면 크기 근거를 안 씁니다"; en = "WxDxH in mm, e.g. 300x300x700 — leave empty to skip the size cue" }
$Str["ext_tgt_colour"] = @{ ko = "색"; en = "Colour" }
$Str["ext_tgt_none"]   = @{ ko = "(없음)"; en = "(none)" }
$Str["ext_tgt_prompt"] = @{ ko = "글 단서"; en = "Text cue" }
$Str["ext_tgt_prompt_tip"] = @{ ko = "영어 명사구 한 줄에 하나, 예: an orange traffic cone"; en = "One English noun phrase per line, e.g. an orange traffic cone" }
$Str["ext_tgt_exists"] = @{ ko = "이미 등록된 대상입니다: {0}"; en = "Already registered: {0}" }
$Str["ext_tgt_size_bad"] = @{ ko = "크기는 가로x세로x높이 숫자로 (예: 300x300x700)"; en = "Size must be WxDxH numbers (e.g. 300x300x700)" }
$Str["ext_tgt_ok"]     = @{ ko = "검사 통과 — 이름 {0} · 글 단서 {1}개. 「등록」으로 넣습니다"; en = "Check passed — name {0} · {1} text cues. Press Register" }
$Str["ext_tgt_saved"]  = @{ ko = "등록했습니다: {0}"; en = "Registered: {0}" }
$Str["ext_tgt_usable"] = @{ ko = "이 PC 에서 바로 쓸 수 있습니다 — 근거 {0}"; en = "Usable on this PC now — cues {0}" }
$Str["ext_tgt_notyet"] = @{ ko = "등록은 됐지만 이 PC 에서 아직 못 씁니다: {0}"; en = "Registered, but not usable on this PC yet: {0}" }

# 외부 기능 (ext/1)
$Str["ext_pk_title"]   = @{ ko = "외부 기능 추가"; en = "Add an external pack" }
$Str["ext_pk_sub"]     = @{ ko = "라이선스를 확인하고 고릅니다"; en = "Check the licence, then choose" }
$Str["ext_pk_sub_tip"] = @{ ko = "검사가 코드와 가중치의 라이선스 종류(허용형 · 카피레프트 · 비상업 · 불명)를 보여 줍니다. 허용형(MIT · Apache-2.0 · BSD · ISC · MPL-2.0)이 아니면 설치 때 동의를 묻습니다. 쓸지는 사용자가 정합니다 — docs/외부_기능_팩_만들기.md";
                            en = "Check shows the licence kind of the code and weights (permissive, copyleft, non-commercial, unknown). If it is not permissive (MIT, Apache-2.0, BSD, ISC, MPL-2.0), installing asks for your consent. Whether to use it is your choice" }
$Str["ext_pk_consent"] = @{ ko = "이 팩의 라이선스는 허용형이 아닙니다.`n`n{0}`n`n조건을 확인했고 이 라이선스로 쓰는 데 동의하면 「예」를 누르세요."; en = "This pack's licence is not permissive.`n`n{0}`n`nPress Yes if you have checked the terms and agree to use it under this licence." }
$Str["ext_pk_consent_t"] = @{ ko = "라이선스 동의"; en = "Licence consent" }
$Str["ext_pk_consent_no"] = @{ ko = "라이선스에 동의하지 않아 설치하지 않았습니다"; en = "Not installed: licence not accepted" }
$Str["ext_pk_tag"]     = @{ ko = "! 외부 · 성능 보장 안 함"; en = "! no warranty" }
$Str["ext_pk_tag_tip"] = @{ ko = "외부 오픈소스를 우리 확장 구조로 붙인 것입니다. 성능 · 결과를 보장하지 않습니다 (warranty: none). 「기능」 단계에도 같은 꼬리표가 붙습니다";
                            en = "Open-source code attached through our extension structure. No guarantee of performance or results (warranty: none). The same tag shows in the Capabilities step" }
$Str["ext_pk_empty"]   = @{ ko = "매니페스트 폴더 · 파일 · 주소를 적고 「검사」를 누르면 라이선스와 결과가 여기에 나옵니다";
                            en = "Enter a manifest folder, file or URL, then press Check to see licences and the result here" }
$Str["ext_pk_manifest"] = @{ ko = "매니페스트 (폴더 · 파일 · https 주소 · 팩 id)"; en = "Manifest (folder, file, https URL or pack id)" }
$Str["ext_pk_manifest_tip"] = @{ ko = "extensions/<id>/manifest.yaml 꼴. 틀은 extensions/_template"; en = "Shaped like extensions/<id>/manifest.yaml. Template: extensions/_template" }
$Str["ext_pk_img"]     = @{ ko = "시험 장 (비우면 팩의 시험 장, 없으면 회색 장)"; en = "Test image (empty: the pack's own, else a grey frame)" }
$Str["ext_pk_img_tip"] = @{ ko = "저장된 사진 한 장으로 Adapter.step 을 한 번 돌립니다 — 로봇에는 아무것도 보내지 않습니다";
                            en = "Runs Adapter.step once on a saved picture — nothing is sent to any robot" }
$Str["ext_pk_st_inst"] = @{ ko = "설치"; en = "Install" }
$Str["ext_pk_st_test"] = @{ ko = "시험"; en = "Test" }
$Str["ext_pk_install"] = @{ ko = "설치"; en = "Install" }
$Str["ext_pk_test"]    = @{ ko = "시험"; en = "Test" }
$Str["ext_pk_code"]    = @{ ko = "코드"; en = "Code" }
$Str["ext_pk_weights"] = @{ ko = "가중치"; en = "Weights" }
$Str["ext_pk_lic"]     = @{ ko = "{0} {1} 라이선스 {2} — {3}"; en = "{0} {1} licence {2} — {3}" }
$Str["ext_pk_bad"]     = @{ ko = "등록할 수 없습니다"; en = "Cannot be registered" }
$Str["ext_pk_ok"]      = @{ ko = "{0} ({1}) — 기능 {2} · {3} · {4}"; en = "{0} ({1}) — capability {2} · {3} · {4}" }
$Str["ext_pk_next_inst"] = @{ ko = "검사 통과 — 「설치」로 코드 · 가중치(sha256 확인) · 팩 전용 환경을 만듭니다 (작업 센터)";
                              en = "Check passed — Install fetches code, weights (sha256 checked) and a pack-only environment (task center)" }
$Str["ext_pk_installed"] = @{ ko = "설치했습니다 — 「시험」으로 장 한 장을 돌려 봅니다"; en = "Installed — press Test to run one frame" }
$Str["ext_pk_tested"]  = @{ ko = "시험 통과 — 불러오기 {0} ms · 한 장 {1} ms · 경로 점 {2}개 · 확신 {3}`n장: {4}";
                            en = "Test passed — load {0} ms · one frame {1} ms · {2} path points · confidence {3}`nImage: {4}" }
$Str["ext_pk_registered"] = @{ ko = "등록했습니다 — 「기능」 단계의 {0} 선택지에 「{1} — 외부 · 성능 보장 안 함」으로 보입니다 (다음 배치 보기부터)";
                               en = "Registered — shows in the {0} choices of the Capabilities step as '{1} — external · no performance guarantee' (from the next placement view)" }
$Str["ext_pk_need_check"] = @{ ko = "먼저 「검사」를 통과해야 합니다"; en = "Pass Check first" }
$Str["ext_pk_need_inst"]  = @{ ko = "먼저 「설치」를 마쳐야 합니다"; en = "Finish Install first" }
$Str["ext_pk_need_test"]  = @{ ko = "먼저 「시험」을 통과해야 등록합니다"; en = "Pass Test before registering" }
$Str["ext_pk_fail"]    = @{ ko = "{0} 실패: {1}"; en = "{0} failed: {1}" }
$Str["ext_pk_state"]   = @{ ko = "이미 설치 {0} · 시험 {1} · 등록 {2}"; en = "Already installed {0} · tested {1} · registered {2}" }

$script:ExtPage  = $null
$script:ExtCards = @{}          # src · mdl · tgt → @{ id; panel; steps(4); strip; res; resLbl; bar; busy; job; … }
$script:ExtTimer = $null
$script:ExtModels = $null       # fetch_models --all --check 결과를 모델마다 묶은 것 [@{ key; state; n }]
$script:ExtX     = 96           # 입력 칸이 시작하는 x (이름표 12 ~ 88)
$script:ExtFake  = $null        # 자체 시험 — Invoke-Wsl 대신 부를 것 (scriptblock: argv → 글)
$ExtDirWsl = ($ProfileWsl -replace "[^/]*$", "")
function Ext-WinPath($wsl) {
    if ($wsl -match "^/mnt/([a-zA-Z])/(.*)$") { return ($Matches[1].ToUpper() + ":\" + ($Matches[2] -replace "/", "\")) }
    return ("\\wsl.localhost\" + $Distro + ($wsl -replace "/", "\"))
}
function Ext-Call([string[]]$argv) {
    if ($null -ne $script:ExtFake) { return [string](& $script:ExtFake $argv) }
    return (Invoke-Wsl $argv)
}

# ---------------------------------------------------------------- 카드 공통
function Ext-StepNames($card = $null) {
    if ($null -ne $card -and $card.stepKeys) { return @($card.stepKeys | ForEach-Object { L $_ }) }
    return @((L "ext_st_input"), (L "ext_st_check"), (L "ext_st_reg"), (L "ext_st_ready"))
}
function Ext-DrawSteps($card) {
    # 단계 띠 — 동그라미 넷과 잇는 선. 상태: todo · active · busy · ok · fail · warn (색과 함께 ✓ ! ✕ 기호)
    $pic = $card.strip
    $w = [Math]::Max(100, $pic.Width); $h = [Math]::Max(30, $pic.Height)
    $bmp = New-Object System.Drawing.Bitmap([int]$w, [int]$h)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit
    $g.Clear((Th "paper"))
    $names = @(Ext-StepNames $card)
    $n = $names.Count; $r = 10
    $m = $(if ($n -gt 4) { $r + 18 } else { $r + 30 })   # 다섯 단계(외부 기능)는 가장자리를 줄여 이름이 잘리지 않게
    $xs = @(0..($n - 1) | ForEach-Object { [int]($m + $_ * (($w - 2 * $m) / ($n - 1))) })
    $lw = [single][Math]::Min(88, [Math]::Max(40, ($xs[1] - $xs[0]) - 2))
    for ($i = 0; $i -lt $n - 1; $i++) {
        $done = @("ok", "warn") -contains $card.steps[$i]
        $pen = New-Object System.Drawing.Pen($(if ($done) { Th "okFg" } else { Th "line" }), 2)
        $g.DrawLine($pen, ($xs[$i] + $r + 2), ($r + 2), ($xs[$i + 1] - $r - 2), ($r + 2)); $pen.Dispose()
    }
    $sfC = New-Object System.Drawing.StringFormat
    $sfC.Alignment = [System.Drawing.StringAlignment]::Center; $sfC.LineAlignment = [System.Drawing.StringAlignment]::Center
    for ($i = 0; $i -lt $n; $i++) {
        $st = $card.steps[$i]
        $spec = $(switch ($st) {
            "ok"     { @((Th "okFg"), (Th "okFg"), [System.Drawing.Color]::White, "✓") }
            "fail"   { @((Th "errFg"), (Th "errFg"), [System.Drawing.Color]::White, "✕") }
            "warn"   { @((Th "warnFg"), (Th "warnFg"), [System.Drawing.Color]::White, "!") }
            "busy"   { @((Th "infoBg"), (Th "infoFg"), (Th "infoFg"), "…") }
            "active" { @((Th "infoBg"), (Th "infoFg"), (Th "infoFg"), [string]($i + 1)) }
            default  { @((Th "paper"), (Th "line"), (Th "dim"), [string]($i + 1)) } })
        $x = $xs[$i]
        $fb = New-Object System.Drawing.SolidBrush($spec[0]); $g.FillEllipse($fb, ($x - $r), 2, (2 * $r), (2 * $r)); $fb.Dispose()
        $pen = New-Object System.Drawing.Pen($spec[1], 1.6); $g.DrawEllipse($pen, ($x - $r), 2, (2 * $r), (2 * $r)); $pen.Dispose()
        $tb = New-Object System.Drawing.SolidBrush($spec[2])
        $g.DrawString($spec[3], $script:UiFontBold, $tb, (New-Object System.Drawing.RectangleF([single]($x - $r), 2, [single](2 * $r), [single](2 * $r))), $sfC); $tb.Dispose()
        $lc = $(switch ($st) { "ok" { Th "okFg" } "fail" { Th "errFg" } "warn" { Th "warnFg" } "active" { Th "infoFg" } "busy" { Th "infoFg" } default { Th "dim" } })
        $lb = New-Object System.Drawing.SolidBrush($lc)
        $g.DrawString($names[$i], $script:UiFontSmall, $lb, (New-Object System.Drawing.RectangleF([single]($x - $lw / 2), [single](2 * $r + 4), $lw, 16)), $sfC); $lb.Dispose()
    }
    $sfC.Dispose(); $g.Dispose()
    if ($null -ne $pic.Image) { $pic.Image.Dispose() }
    $pic.Image = $bmp
}
function Ext-Steps($card, [string[]]$st) { $card.steps = @($st); Ext-DrawSteps $card }
function Ext-Result($card, $level, $text) {
    # 결과 칸 — 단계 색 · 기호와 같은 뜻. 빈 칸에는 「무엇을 하면 채워지는지」 한 줄
    $sym = @{ ok = "✓ "; warn = "! "; err = "✕ "; info = "● "; none = "" }[$level]
    $fg = @{ ok = "okFg"; warn = "warnFg"; err = "errFg"; info = "infoFg"; none = "dim" }[$level]
    $bg = @{ ok = "okBg"; warn = "warnBg"; err = "errBg"; info = "infoBg"; none = "card" }[$level]
    $card.res.BackColor = (Th $bg)
    $card.resLbl.ForeColor = (Th $fg)
    $card.resLbl.Text = $sym + [string]$text
    $card.tip.SetToolTip($card.resLbl, $card.resLbl.Text)
    $card.level = $level
}
function Ext-Empty($card) { Ext-Result $card "none" (L $card.emptyKey) }
function Ext-Busy($card, [bool]$on) {
    $card.bar.Visible = $on; $card.busy.Visible = $on
    $card.busy.Text = (L "ext_busy")
    foreach ($b in $card.buttons) { $b.Enabled = -not $on }
    [System.Windows.Forms.Application]::DoEvents()
}
function Ext-Ctl($card, $ctl, $x, $y, $w, $h) {
    $ctl.Location = New-Object System.Drawing.Point($x, $y)
    $ctl.Size = New-Object System.Drawing.Size($w, $h)
    $ctl.Font = $script:UiFont
    $card.panel.Controls.Add($ctl)
    return $ctl
}
function Ext-Label($card, $key, $y) {
    $l = New-Object System.Windows.Forms.Label
    $l.AutoSize = $false; $l.AutoEllipsis = $true; $l.TextAlign = "MiddleLeft"; $l.ForeColor = (Th "text")
    [void](Ext-Ctl $card $l 12 $y ($script:ExtX - 16) 24)
    [void](Reg $l $key)
    return $l
}
function Ext-Box($card, $y, $text = "", $w = 0) {
    $b = New-Object System.Windows.Forms.TextBox
    $b.Text = $text
    if ($w -le 0) { $w = $card.panel.Width - $script:ExtX - 12 }
    [void](Ext-Ctl $card $b $script:ExtX $y $w 24)
    $b.Add_TextChanged({ Ext-InputChanged $this.Parent.Tag })
    return $b
}
function Ext-Button($card, $key, $x, $y) {
    $b = New-Object System.Windows.Forms.Button
    [void](Ext-Ctl $card $b $x $y 110 28)
    [void](Reg $b $key)
    $card.buttons += $b
    return $b
}
function New-ExtCard($parent, $id, $titleKey, $subKey, $emptyKey, $x, $y, $w, $h, [string[]]$stepKeys = $null) {
    $p = New-Object System.Windows.Forms.Panel
    $p.Location = New-Object System.Drawing.Point($x, $y)
    $p.Size = New-Object System.Drawing.Size($w, $h)
    $p.BackColor = (Th "paper"); $p.BorderStyle = "FixedSingle"
    $p.Anchor = "Top, Bottom, Left"                       # 시작 점검 배너가 탭을 줄이면 카드도 함께 준다 (결과 칸이 준다)
    $p.Tag = $id
    $parent.Controls.Add($p)
    $card = @{ id = $id; panel = $p; steps = @("active", "todo", "todo", "todo"); buttons = @(); job = $null; emptyKey = $emptyKey; level = "none"
               tip = (New-Object System.Windows.Forms.ToolTip); stepKeys = $stepKeys }
    if ($stepKeys) { $card.steps = @(@("active") + @(1..($stepKeys.Count - 1) | ForEach-Object { "todo" })) }
    $card.tip.AutoPopDelay = 20000
    $t = New-Object System.Windows.Forms.Label
    $t.AutoSize = $false
    $t.AutoEllipsis = $true
    [void](Ext-Ctl $card $t 12 10 ($w - 24) 20); $t.Font = $script:UiFontTitle
    [void](Reg $t $titleKey)
    $card.title = $t
    $s = New-Object System.Windows.Forms.Label
    $s.AutoSize = $false; $s.AutoEllipsis = $true
    [void](Ext-Ctl $card $s 12 32 ($w - 24) 18)
    [void](Reg $s $subKey)
    $s.ForeColor = (Th "dim")                             # 부제는 흐림 회색 — 제목(검정 굵게) → 부제(회색) 계층 (검토 지적: 소스 카드)
    $card.sub = $s
    $card.tip.SetToolTip($s, $(if ($null -ne $Str[$subKey + "_tip"]) { L ($subKey + "_tip") } else { L $subKey }))
    $sp = New-Object System.Windows.Forms.PictureBox
    [void](Ext-Ctl $card $sp 12 56 ($w - 24) 40)
    $card.strip = $sp
    # 진행 표시 — 측정할 수 없는 일이라 「진행 중」만 (Marquee)
    $bar = New-Object System.Windows.Forms.ProgressBar
    $bar.Style = "Marquee"; $bar.MarqueeAnimationSpeed = 30; $bar.Visible = $false
    [void](Ext-Ctl $card $bar 12 302 100 14)
    $card.bar = $bar
    $bl = New-Object System.Windows.Forms.Label
    $bl.AutoSize = $false; $bl.ForeColor = (Th "infoFg"); $bl.Visible = $false; $bl.TextAlign = "MiddleLeft"
    [void](Ext-Ctl $card $bl 120 298 ($w - 132) 22)
    $card.busy = $bl
    # 결과 칸
    $res = New-Object System.Windows.Forms.Panel
    [void](Ext-Ctl $card $res 12 328 ($w - 24) ($h - 328 - 12))
    $res.Anchor = "Top, Bottom, Left, Right"
    $rl = New-Object System.Windows.Forms.Label
    $rl.AutoSize = $false; $rl.AutoEllipsis = $true
    $rl.Location = New-Object System.Drawing.Point(8, 8); $rl.Size = New-Object System.Drawing.Size(($res.Width - 16), ($res.Height - 16))
    $rl.Font = $script:UiFont
    $rl.Anchor = "Top, Bottom, Left, Right"
    $res.Controls.Add($rl)
    $card.res = $res; $card.resLbl = $rl
    $script:ExtCards[$id] = $card
    Ext-Empty $card
    Ext-DrawSteps $card
    return $card
}

# ---------------------------------------------------------------- 오래 걸리는 일
function Ext-Q($t) { return ("'" + ([string]$t -replace "'", "'\''") + "'") }
function Ext-Run($card, $kind, [string[]]$argv, $argsObj, [scriptblock]$done) {
    # 작업 센터가 있으면 그리로(진행 · 취소 · 기록은 거기서). 없으면 숨긴 wsl + 결과 파일 — 창은 멈추지 않는다
    $st = Get-Command Start-DsTask -CommandType Function -ErrorAction SilentlyContinue
    if ($st) {
        # 작업 센터로 보내고, 끝나면 그 로그로 같은 $done 을 부른다 (Ext-Tick 이 $script:TasksRows 를 본다)
        $json = ($argsObj | ConvertTo-Json -Compress -Depth 6)
        $tid = $null
        # 외부 기능 종류(ext_*)는 tasks.py 표에 없다 — extensions 가 tasks.register 로 더한 뒤 시작한다 (Ext-PkStartTask)
        try { $tid = $(if ($kind -like "ext_*") { Ext-PkStartTask $kind $json } else { & $st $kind $json }) } catch { $tid = $null }
        if ($tid) {
            $card.job = @{ task = [string]$tid; done = $done; started = Get-Date }
            Ext-Busy $card $true
            Ext-Result $card "info" ((L "ext_task_sent") -f $kind)
            if ($null -ne $script:ExtTimer) { $script:ExtTimer.Start() }
            return
        }
        # 작업 센터가 받지 않으면(까닭은 $script:TaskLastError) 아래 대신 길로 — 일은 그대로 한다
    }
    $outW = $ExtDirWsl + "ext_" + $card.id + ".out"
    $rcW = $outW + ".rc"
    $out = Ext-WinPath $outW; $rc = Ext-WinPath $rcW
    foreach ($f in @($out, $rc)) { if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue } }
    $cmd = (($argv | ForEach-Object { Ext-Q $_ }) -join " ") + " > " + (Ext-Q $outW) + " 2>/dev/null; echo `$? > " + (Ext-Q $rcW)
    try {
        Start-Process -FilePath "wsl.exe" -ArgumentList ("-d $Distro --cd `"$RepoDir`" --exec sh -c `"$cmd`"") -WindowStyle Hidden | Out-Null
    } catch {
        Ext-Result $card "err" ((L "ext_fail_read") -f $_.Exception.Message); return
    }
    $card.job = @{ out = $out; rc = $rc; done = $done; started = Get-Date }
    Ext-Busy $card $true
    if ($null -ne $script:ExtTimer) { $script:ExtTimer.Start() }
}
function Ext-Tick {
    $any = $false
    foreach ($card in @($script:ExtCards.Values)) {
        $j = $card.job
        if ($null -eq $j) { continue }
        $any = $true
        if ($j.task) {
            # 작업 센터 길: 목록에서 그 작업이 끝났는지 보고, 끝났으면 로그를 읽어 같은 $done 으로
            $row = @($script:TasksRows | Where-Object { $_.id -eq $j.task }) | Select-Object -First 1
            if ($null -eq $row -or $row.status -notin @("done", "failed", "cancelled")) { continue }
            $txt = ""; $code = $(if ($null -ne $row.rc) { [int]$row.rc } else { -1 })
            try { $txt = [string](Ext-Call @($PyWsl, "-m", "ds_resources.tasks", "log", $j.task, "--tail", "400")) } catch { }
            $card.job = $null
            Ext-Busy $card $false
            try { & $j.done $card $txt $code } catch { Ext-Result $card "err" ((L "ext_fail_read") -f $_.Exception.Message) }
            continue
        }
        if (-not (Test-Path $j.rc)) { continue }
        Start-Sleep -Milliseconds 100
        $txt = ""; $code = -1
        try { $txt = Get-Content $j.out -Raw -Encoding UTF8 } catch { }
        try { $code = [int]((Get-Content $j.rc -Raw).Trim()) } catch { }
        $card.job = $null
        Ext-Busy $card $false
        try { & $j.done $card $txt $code } catch { Ext-Result $card "err" ((L "ext_fail_read") -f $_.Exception.Message) }
    }
    if (-not $any -and $null -ne $script:ExtTimer) { $script:ExtTimer.Stop() }
}

# ---------------------------------------------------------------- 입력이 바뀌면 그 뒤 단계는 다시
function Ext-InputChanged($id) {
    $card = $script:ExtCards[$id]
    if ($null -eq $card -or $script:ExtBuilding) { return }
    $ok = $(switch ($id) {
        "src" { [bool]($card.name.Text.Trim() -and $card.host.Text.Trim()) }
        "mdl" { [bool]($card.combo.SelectedIndex -ge 0 -or $card.file.Text.Trim()) }
        "tgt" { [bool]$card.name.Text.Trim() }
        "pk"  { [bool]$card.src.Text.Trim() } })
    if ($id -eq "pk") {
        $card.pid = $null
        Ext-Steps $card @($(if ($ok) { "ok" } else { "active" }), $(if ($ok) { "active" } else { "todo" }), "todo", "todo", "todo")
        if ($card.level -ne "none") { Ext-Empty $card }
        return
    }
    Ext-Steps $card @($(if ($ok) { "ok" } else { "active" }), $(if ($ok) { "active" } else { "todo" }), "todo", "todo")
    if ($card.level -ne "none") { Ext-Empty $card }
    if ($id -eq "mdl") { $card.go.Text = $(if ($card.file.Text.Trim()) { L "ext_mdl_put" } else { L "ext_mdl_get" }) }
}

# ---------------------------------------------------------------- 소스
function Ext-SrcArgs($card) {
    $a = @($PyWsl, "tools/source_add.py", "--host", $card.host.Text.Trim())
    if ($card.cport.Text.Trim()) { $a += @("--cam-port", $card.cport.Text.Trim()) }
    if ($card.path.Text.Trim()) { $a += @("--path", $card.path.Text.Trim()) }
    return $a
}
function Ext-SrcTest {
    $c = $script:ExtCards["src"]
    $nm = $c.name.Text.Trim()
    if (-not $nm -or -not $c.host.Text.Trim()) { Ext-Steps $c @("fail", "todo", "todo", "todo"); Ext-Result $c "err" ((L "m_src_bad") -f (L "l_src_host")); return }
    if ($nm -cnotmatch '^[a-z][a-z0-9_\-]{1,20}$') { Ext-Steps $c @("fail", "todo", "todo", "todo"); Ext-Result $c "err" (L "ext_src_name_bad"); return }
    Ext-Steps $c @("ok", "busy", "todo", "todo"); Ext-Busy $c $true
    $raw = Ext-Call ((Ext-SrcArgs $c) + @("--test", "--json"))
    Ext-Busy $c $false
    $r = From-Json $raw
    if ($null -eq $r) { Ext-Steps $c @("ok", "fail", "todo", "todo"); Ext-Result $c "err" ((L "ext_fail_read") -f $raw); return }
    $t2 = $(if ($null -ne $r.test) { $r.test } else { $r })
    if ($t2.ok) {
        $c.tested = $true
        Ext-Steps $c @("ok", "ok", "active", "todo")
        Ext-Result $c "ok" ((L "m_src_ok") -f $t2.width, $t2.height, $t2.jpeg, $t2.ms)
    } else {
        $c.tested = $false
        Ext-Steps $c @("ok", "fail", "todo", "todo")
        Ext-Result $c "err" ((L "m_src_bad") -f $(if ($t2.why) { $t2.why } else { $r.why }))
    }
}
function Ext-SrcSave {
    $c = $script:ExtCards["src"]
    $nm = $c.name.Text.Trim()
    if (-not $nm -or -not $c.host.Text.Trim()) { Ext-Result $c "err" ((L "m_src_bad") -f (L "l_src_name")); return }
    if ($c.steps[1] -ne "ok" -and -not $c.force.Checked) { Ext-Result $c "warn" (L "ext_src_need_test"); return }
    Ext-Steps $c @("ok", $c.steps[1], "busy", "todo"); Ext-Busy $c $true
    $a = (Ext-SrcArgs $c) + @("--save", "--name", $nm, "--json")
    if ($c.force.Checked) { $a += "--force" }
    $raw = Ext-Call $a
    Ext-Busy $c $false
    $r = From-Json $raw
    $chk = $(if ($c.steps[1] -eq "ok") { "ok" } else { "warn" })
    if ($null -eq $r -or -not $r.ok) {
        Ext-Steps $c @("ok", $chk, "fail", "todo")
        Ext-Result $c "err" $(if ($null -eq $r) { (L "ext_fail_read") -f $raw } else { (L "m_src_bad") -f $(if ($r.why) { $r.why } elseif ($r.test.why) { $r.test.why } else { $r.error }) })
        return
    }
    # 쓸 수 있음 — 본문 「소스 추가」 대화 상자와 같은 뒤처리: 소스 줄에 붙이고 켠 뒤 연결을 다시 본다
    $name = [string]$r.source.name
    New-SourceCheck $name
    if ($srcChecks.ContainsKey($name)) { $srcChecks[$name].Checked = $true }
    if ($null -eq $script:ExtFake -and (Get-Command Load-Sources -ErrorAction SilentlyContinue)) { Load-Sources }
    $here = $srcChecks.ContainsKey($name)
    Ext-Steps $c @("ok", $chk, "ok", $(if ($here) { "ok" } else { "warn" }))
    Ext-Result $c $(if ($here) { "ok" } else { "warn" }) (((L "m_src_saved") -f $name, $r.source.port) + "`n" + ((L "ext_src_ready") -f $name))
}

# ---------------------------------------------------------------- 모델
function Ext-LoadModels {
    # 레지스트리 모델과 파일 상태 — 탭에 처음 들어올 때 한 번 (넣거나 받은 뒤 다시)
    $c = $script:ExtCards["mdl"]
    if ($null -eq $c) { return }
    $c.busy.Text = (L "ext_mdl_loading"); $c.busy.Visible = $true; $c.bar.Visible = $true
    [System.Windows.Forms.Application]::DoEvents()
    $r = From-Json (Ext-Call @($PyWsl, "tools/fetch_models.py", "--all", "--check", "--json"))
    $c.busy.Visible = $false; $c.bar.Visible = $false
    $by = [ordered]@{}
    foreach ($it in @($(if ($null -ne $r) { $r.items } else { @() }))) {
        if ($null -eq $it -or -not $it.model) { continue }
        $k = [string]$it.model
        if ($null -eq $by[$k]) { $by[$k] = @{ key = $k; n = 0; ok = 0; manual = 0 } }
        $by[$k].n++
        if ($it.status -eq "ok" -or $it.status -eq "info") { $by[$k].ok++ } elseif ($it.status -eq "manual") { $by[$k].manual++ }
    }
    $script:ExtModels = @($by.Values | Sort-Object { $_.key })
    $keep = [string]$c.combo.SelectedItem
    $script:ExtBuilding = $true
    $c.combo.Items.Clear()
    $c.keys = @()
    foreach ($m in $script:ExtModels) {
        $st = $(if ($m.ok -eq $m.n) { L "ext_mdl_have" } elseif ($m.manual) { L "ext_mdl_manual" } else { L "ext_mdl_miss" })
        [void]$c.combo.Items.Add(("{0}  —  {1}" -f $m.key, $st)); $c.keys += $m.key
    }
    if ($keep) { $i = $c.combo.Items.IndexOf($keep); if ($i -ge 0) { $c.combo.SelectedIndex = $i } }
    $script:ExtBuilding = $false
    if ($null -eq $r) { Ext-Result $c "warn" (L "ext_mdl_nolist") }
}
function Ext-MdlKey($c) { if ($c.combo.SelectedIndex -lt 0) { return "" }; return [string]$c.keys[$c.combo.SelectedIndex] }
function Ext-MdlFiles($c) { return @($c.file.Text -split "\s*;\s*" | Where-Object { $_ }) }
function Ext-MdlCheckKey($c, $key) {
    # fetch_models --models <키> --check --json → (단계 2 상태, 결과 수준, 글)
    $r = From-Json (Ext-Call @($PyWsl, "tools/fetch_models.py", "--models", $key, "--check", "--json"))
    if ($null -eq $r) { return @("fail", "err", ((L "ext_fail_read") -f $key)) }
    $items = @($r.items | Where-Object { $_ })
    $bad = @($items | Where-Object { $_.status -ne "ok" -and $_.status -ne "info" })
    $man = @($bad | Where-Object { $_.status -eq "manual" })
    if ($bad.Count -eq 0) { return @("ready", "ok", ((L "ext_mdl_all_ok") -f $key, $items.Count)) }
    if ($man.Count) { return @("warn", "warn", ((L "ext_mdl_manual_m") -f $key, (($man | ForEach-Object { Split-Path -Leaf $_.path }) -join ", "))) }
    return @("ok", "info", ((L "ext_mdl_can_get") -f $key, $bad.Count))
}
function Ext-MdlCheck {
    $c = $script:ExtCards["mdl"]
    $files = @(Ext-MdlFiles $c)
    $key = Ext-MdlKey $c
    if ($files.Count -eq 0 -and -not $key) { Ext-Steps $c @("fail", "todo", "todo", "todo"); Ext-Result $c "err" (L "ext_mdl_empty"); return }
    Ext-Steps $c @("ok", "busy", "todo", "todo"); Ext-Busy $c $true
    if ($files.Count) {
        # 파일 — 레지스트리가 바라는 이름 · 자리인가 (sha256 은 넣을 때 fetch_models 가 본다)
        $slots = From-Json ("{""s"":" + (Ext-Call @($PyWsl, "tools/fetch_models.py", "--slots", "--json")) + "}")
        Ext-Busy $c $false
        $names = @{}
        foreach ($s in @($(if ($null -ne $slots) { $slots.s } else { @() }))) { if ($s.name) { $names[[string]$s.name] = [string]$s.model } }
        $hit = @(); $miss = @()
        foreach ($f in $files) { $leaf = Split-Path -Leaf $f; if ($names.ContainsKey($leaf)) { $hit += ("{0} → {1}" -f $leaf, $names[$leaf]) } else { $miss += $leaf } }
        if ($miss.Count) { Ext-Steps $c @("ok", "fail", "todo", "todo"); Ext-Result $c "err" ((L "ext_mdl_slot_no") -f ($miss -join ", ")); return }
        Ext-Steps $c @("ok", "ok", "active", "todo"); Ext-Result $c "ok" ((L "ext_mdl_slot_ok") -f ($hit -join ", "))
        return
    }
    $v = Ext-MdlCheckKey $c $key
    Ext-Busy $c $false
    switch ($v[0]) {
        "ready" { Ext-Steps $c @("ok", "ok", "ok", "ok") }
        "ok"    { Ext-Steps $c @("ok", "ok", "active", "todo") }
        "warn"  { Ext-Steps $c @("ok", "warn", "todo", "todo") }
        default { Ext-Steps $c @("ok", "fail", "todo", "todo") }
    }
    Ext-Result $c $v[1] $v[2]
}
function Ext-MdlGo {
    # 받기(레지스트리) 또는 넣기(파일) — 둘 다 오래 걸릴 수 있다
    $c = $script:ExtCards["mdl"]
    if ($c.steps[1] -ne "ok") { Ext-MdlCheck; if ($c.steps[1] -ne "ok") { return } }
    $files = @(Ext-MdlFiles $c)
    Ext-Steps $c @("ok", "ok", "busy", "todo")
    if ($files.Count) {
        $wsl = @($files | ForEach-Object { To-WslPath $_ })
        Ext-Run $c "place_model" (@($PyWsl, "tools/fetch_models.py", "--place") + $wsl + @("--json")) @{ files = $wsl } {
            param($card, $txt, $code)
            $r = From-Json $txt
            if ($null -eq $r) { Ext-Steps $card @("ok", "ok", "fail", "todo"); Ext-Result $card "err" ((L "ext_fail_read") -f $txt); return }
            $placed = @($r.placed | Where-Object { $_ })
            if ($placed.Count -eq 0) {
                $why = @(@($r.skipped) + @($r.errors) | Where-Object { $_ } | ForEach-Object { "{0}: {1}" -f $(if ($_.path) { Split-Path -Leaf $_.path } else { $_.file }), $_.why })
                Ext-Steps $card @("ok", "ok", "fail", "todo"); Ext-Result $card "err" ($why -join "`n"); return
            }
            Ext-Steps $card @("ok", "ok", "ok", "busy")
            Ext-Result $card "info" ((L "ext_mdl_placed") -f (($placed | ForEach-Object { $_.model } | Sort-Object -Unique) -join ", "))
            $keys = @($placed | ForEach-Object { $_.model } | Sort-Object -Unique)
            Ext-Run $card "model_check" (@($PyWsl, "tools/model_check.py", "--json", "--models") + $keys) @{ models = $keys } {
                param($card2, $txt2, $code2)
                $cc = From-Json $txt2
                if ($null -ne $cc -and $cc.ok) { Ext-Steps $card2 @("ok", "ok", "ok", "ok"); Ext-Result $card2 "ok" (L "ext_mdl_opened") }
                else {
                    $bad = @($(if ($null -ne $cc) { $cc.files | Where-Object { -not $_.ok } | ForEach-Object { "{0} ({1})" -f $_.file, $_.why } } else { $txt2 }))
                    Ext-Steps $card2 @("ok", "ok", "ok", "fail"); Ext-Result $card2 "err" ((L "ext_mdl_notopen") -f ($bad -join ", "))
                }
                Ext-LoadModels
                if (Get-Command Reload-Catalog -ErrorAction SilentlyContinue) { Reload-Catalog }
            }
        }
        return
    }
    $key = Ext-MdlKey $c
    Ext-Run $c "fetch_models" @($PyWsl, "tools/fetch_models.py", "--models", $key) @{ models = @($key) } {
        param($card, $txt, $code)
        $k = Ext-MdlKey $card
        $v = Ext-MdlCheckKey $card $k
        if ($v[0] -eq "ready") { Ext-Steps $card @("ok", "ok", "ok", "ok"); Ext-Result $card "ok" $v[2] }
        else { Ext-Steps $card @("ok", "ok", $(if ($code -eq 0) { "ok" } else { "fail" }), "fail"); Ext-Result $card "err" ((L "ext_mdl_still") -f $v[2]) }
        Ext-LoadModels
        if (Get-Command Reload-Catalog -ErrorAction SilentlyContinue) { Reload-Catalog }
    }
}

# ---------------------------------------------------------------- 대상
function Ext-TgtPrompts($c) { return @($c.prompt.Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
function Ext-TgtName($c) { return $c.name.Text.Trim().ToLower() }
function Ext-TgtCheck {
    $c = $script:ExtCards["tgt"]
    $n = Ext-TgtName $c
    if ($n -notmatch '^[a-z][a-z0-9 _\-]{0,40}$') { Ext-Steps $c @("fail", "todo", "todo", "todo"); Ext-Result $c "err" (L "m_name_en"); return $false }
    $sz = $c.size.Text.Trim()
    if ($sz -and $sz -notmatch '^\d+(\.\d+)?x\d+(\.\d+)?x\d+(\.\d+)?$') { Ext-Steps $c @("fail", "todo", "todo", "todo"); Ext-Result $c "err" (L "ext_tgt_size_bad"); return $false }
    if (@($cat.targets | Where-Object { $_.name -eq $n }).Count) { Ext-Steps $c @("ok", "fail", "todo", "todo"); Ext-Result $c "err" ((L "ext_tgt_exists") -f $n); return $false }
    $pr = @(Ext-TgtPrompts $c)
    if ($pr.Count) {
        Ext-Steps $c @("ok", "busy", "todo", "todo"); Ext-Busy $c $true
        $argv = @($PyWsl, "vision/cue_catalog.py", "--check-prompt")
        foreach ($l in $pr) { $argv += @("--prompt", $l) }
        $raw = Ext-Call $argv
        Ext-Busy $c $false
        $r = From-Json $raw
        if ($null -eq $r) { Ext-Steps $c @("ok", "fail", "todo", "todo"); Ext-Result $c "err" ((L "ext_fail_read") -f $raw); return $false }
        if (-not $r.ok) { Ext-Steps $c @("ok", "fail", "todo", "todo"); Ext-Result $c "err" ([string]$r.error); return $false }
    }
    Ext-Steps $c @("ok", "ok", "active", "todo")
    Ext-Result $c "ok" ((L "ext_tgt_ok") -f $n, $pr.Count)
    return $true
}
function Ext-TgtSave {
    $c = $script:ExtCards["tgt"]
    if ($c.steps[1] -ne "ok") { if (-not (Ext-TgtCheck)) { return } }
    $n = Ext-TgtName $c
    $argv = @($PyWsl, "vision/cue_catalog.py", "--save-target", $n)
    if ($c.size.Text.Trim()) { $argv += @("--size", $c.size.Text.Trim()) }
    if ($c.colour.SelectedIndex -gt 0) { $argv += @("--colours", [string]$c.colour.SelectedItem) }
    foreach ($l in (Ext-TgtPrompts $c)) { $argv += @("--prompt", $l) }
    Ext-Steps $c @("ok", "ok", "busy", "todo"); Ext-Busy $c $true
    $raw = Ext-Call $argv
    $r = From-Json $raw
    if ($null -eq $r -or -not $r.ok) {
        Ext-Busy $c $false
        Ext-Steps $c @("ok", "ok", "fail", "todo")
        Ext-Result $c "err" $(if ($null -eq $r) { (L "ext_fail_read") -f $raw } else { [string]$r.error })
        return
    }
    Ext-Steps $c @("ok", "ok", "ok", "busy")
    # 쓸 수 있음 — 카탈로그를 다시 읽고(대상 목록에 들어오게), 그 대상 하나만 든 임시 프로필로 cue_catalog --check
    if ($null -eq $script:ExtFake -and (Get-Command Reload-Catalog -ErrorAction SilentlyContinue)) { Reload-Catalog }
    $pf = Join-Path $Here "ext_target_check.json"
    $prof = @{ models = @{ targeted = @{ targets = @($n) } } } | ConvertTo-Json -Depth 5
    [System.IO.File]::WriteAllText($pf, $prof, (New-Object System.Text.UTF8Encoding($false)))
    $raw2 = Ext-Call @($PyWsl, "vision/cue_catalog.py", "--check", (To-WslPath $pf))
    Remove-Item $pf -Force -ErrorAction SilentlyContinue
    Ext-Busy $c $false
    $r2 = From-Json $raw2
    $saved = (L "ext_tgt_saved") -f $(if ($r.file) { [string]$r.file } else { $n })
    if ($null -ne $r2 -and $r2.ok) {
        $cues = @($(if ($null -ne $r2.targets -and $null -ne $r2.targets.$n) { $r2.targets.$n.PSObject.Properties.Name } else { @() }))
        Ext-Steps $c @("ok", "ok", "ok", "ok")
        Ext-Result $c "ok" ($saved + "`n" + ((L "ext_tgt_usable") -f ($cues -join ", ")))
    } else {
        Ext-Steps $c @("ok", "ok", "ok", "warn")
        Ext-Result $c "warn" ($saved + "`n" + ((L "ext_tgt_notyet") -f $(if ($null -ne $r2) { [string]$r2.error } else { $raw2 })))
    }
}

# ---------------------------------------------------------------- 외부 기능 (ext/1)
# 단계 띠 다섯: 입력 · 검사 · 설치 · 시험 · 등록. 등록이 끝나면 「쓸 수 있음」 — 기능 단계 선택지에 꼬리표와 함께 뜬다
function Ext-PkSrc($c) {
    $t = $c.src.Text.Trim()
    if ($t -match '^[A-Za-z]:\\' -or $t -match '^\\\\') { return (To-WslPath $t) }
    return $t
}
function Ext-LastJson($txt) {
    # 작업 로그(「$ 명령」 · 진행 줄 · pip 출력 …)의 마지막 JSON 한 줄
    $lines = @([string]$txt -split "`r?`n")
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        $l = $lines[$i].Trim()
        if ($l.StartsWith("{") -and $l.EndsWith("}")) { try { return ($l | ConvertFrom-Json) } catch { } }
    }
    return (From-Json $txt)
}
function Ext-PkStartTask([string]$kind, [string]$json) {
    # 작업 센터로 — tasks.py 표에 없는 종류라 extensions 의 task-start 가 tasks.register 뒤 tasks.start 를 부른다
    $script:TaskLastError = ""
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($json))
    $r = From-Json (Ext-Call @($PyWsl, "-m", "ds_resources.extensions", "task-start", $kind, "--args-b64", $b64))
    if ($null -eq $r -or -not $r.ok -or -not $r.id) {
        $script:TaskLastError = $(if ($null -ne $r -and $r.error) { [string]$r.error } else { "task-start" })
        return $null
    }
    $id = [string]$r.id
    if ($null -eq $script:ExtFake) {
        if (Get-Command Tasks-KeepAwake -ErrorAction SilentlyContinue) { Tasks-KeepAwake $id }
        if ($null -ne $script:TasksUi -and (Get-Command Tasks-Render -ErrorAction SilentlyContinue)) { $script:TasksSel = $id; Tasks-Render (Tasks-ReadNow) }
    }
    return $id
}
function Ext-PkLicLines($r) {
    $out = @()
    foreach ($k in @("code", "weights")) {
        $v = $r.licenses.$k
        if ($null -eq $v) { continue }
        $why = [string]$v.why; $sp = [string]$v.spdx
        if ($sp -and $why.StartsWith($sp + " — ")) { $why = $why.Substring($sp.Length + 3) }   # 까닭 앞의 SPDX 를 두 번 쓰지 않는다
        $out += ((L "ext_pk_lic") -f $(if ($v.ok) { "✓" } else { "!" }), (L ("ext_pk_" + $k)), $(if ($sp) { $sp } else { "—" }), $why)
    }
    return $out
}
function Ext-PkSteps($c, $r) {
    # 검사 결과의 설치 · 시험 · 등록 상태로 띠를 맞춘다
    $i = [bool]$r.installed; $t = [bool]$r.tested; $g = [bool]$r.registered
    Ext-Steps $c @("ok", "ok", $(if ($i) { "ok" } else { "active" }), $(if ($t) { "ok" } elseif ($i) { "active" } else { "todo" }),
                   $(if ($g) { "ok" } elseif ($t) { "active" } else { "todo" }))
}
function Ext-PkCheck {
    $c = $script:ExtCards["pk"]
    $src = Ext-PkSrc $c
    if (-not $src) { Ext-Steps $c @("fail", "todo", "todo", "todo", "todo"); Ext-Result $c "err" (L "ext_pk_empty"); return $false }
    Ext-Steps $c @("ok", "busy", "todo", "todo", "todo"); Ext-Busy $c $true
    $raw = Ext-Call @($PyWsl, "-m", "ds_resources.extensions", "check", $src, "--json")
    Ext-Busy $c $false
    $r = From-Json $raw
    if ($null -eq $r) { Ext-Steps $c @("ok", "fail", "todo", "todo", "todo"); Ext-Result $c "err" ((L "ext_fail_read") -f $raw); return $false }
    $lic = @(Ext-PkLicLines $r)
    if (-not $r.ok) {
        $c.pid = $null
        Ext-Steps $c @("ok", "fail", "todo", "todo", "todo")
        # 라이선스 까닭은 위 줄에 이미 있다 — errors 의 같은 까닭은 빼고 나머지만
        $whys = @("code", "weights" | ForEach-Object { $v = $r.licenses.$_; if ($null -ne $v -and -not $v.ok) { [string]$v.why } } | Where-Object { $_ })
        $errs = @($r.errors | Where-Object { $e = [string]$_; $_ -and -not ($whys | Where-Object { $e.EndsWith($_) }) } | ForEach-Object { "✕ " + $_ })
        Ext-Result $c "err" (((@((L "ext_pk_bad")) + $lic + $errs) | Select-Object -Unique) -join "`n")
        return $false
    }
    $c.pid = [string]$r.id
    $c.consent = [bool]$r.license_consent; $c.licLines = $lic
    $nm = $(if ($null -ne $r.name) { if ($script:Lang -eq "en" -and $r.name.en) { [string]$r.name.en } else { [string]$r.name.ko } } else { $c.pid })
    $c.pname = $nm; $c.cap = [string]$r.capability
    $head = (L "ext_pk_ok") -f $nm, $c.pid, $r.capability, $r.stage, ((@($r.runs_on) -join ", "))
    $warn = @($r.warnings | Where-Object { $_ -and -not ([string]$_).Contains("라이선스:") } | ForEach-Object { "! " + $_ })   # 라이선스는 위 줄에 이미 있다
    if ($c.consent) { $warn = @($warn) + @("! " + (L "ext_pk_sub_tip")) }
    Ext-PkSteps $c $r
    $next = $(if ($r.installed) { (L "ext_pk_state") -f "✓", $(if ($r.tested) { "✓" } else { "—" }), $(if ($r.registered) { "✓" } else { "—" }) } else { L "ext_pk_next_inst" })
    Ext-Result $c $(if ($warn.Count) { "warn" } else { "ok" }) ((@($head) + $lic + $warn + @($next)) -join "`n")
    return $true
}
function Ext-PkInstall {
    $c = $script:ExtCards["pk"]
    if ($c.steps[1] -ne "ok") { if (-not (Ext-PkCheck)) { return } }
    $src = Ext-PkSrc $c
    $argv = @($PyWsl, "-m", "ds_resources.extensions", "install", $src, "--json"); $targs = @{ src = $src; id = $c.pid }
    if ($c.consent) {
        # 라이선스는 사용자의 선택 — 막지 않고 조건을 보여 준 뒤 동의를 받는다
        $ans = $(if ($null -ne $script:ExtFake) { "Yes" } else {
            [System.Windows.Forms.MessageBox]::Show(((L "ext_pk_consent") -f ((@($c.licLines) -join "`n"))), (L "ext_pk_consent_t"),
                                                    [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning) })
        if ([string]$ans -ne "Yes") { Ext-Result $c "warn" (L "ext_pk_consent_no"); return }
        $argv += "--accept-license"; $targs.accept_license = $true
    }
    Ext-Steps $c @("ok", "ok", "busy", "todo", "todo")
    Ext-Run $c "ext_install" $argv $targs {
        param($card, $txt, $code)
        $r = Ext-LastJson $txt
        if ($null -ne $r -and $r.ok) { Ext-Steps $card @("ok", "ok", "ok", "active", "todo"); Ext-Result $card "ok" (L "ext_pk_installed"); return }
        $why = $(if ($null -ne $r -and $r.error) { [string]$r.error } else { (@([string]$txt -split "`r?`n") | Select-Object -Last 3) -join " " })
        Ext-Steps $card @("ok", "ok", "fail", "todo", "todo"); Ext-Result $card "err" ((L "ext_pk_fail") -f (L "ext_pk_st_inst"), $why)
    }
}
function Ext-PkImageChanged {
    # 시험 장만 바꿨으면 검사 · 설치는 그대로 — 시험부터 다시
    $c = $script:ExtCards["pk"]
    if ($null -eq $c -or $script:ExtBuilding) { return }
    if ($c.steps[2] -eq "ok") { Ext-Steps $c @("ok", "ok", "ok", "active", "todo") }
}
function Ext-PkTest {
    $c = $script:ExtCards["pk"]
    if (-not $c.pid -or $c.steps[1] -ne "ok") { Ext-Result $c "warn" (L "ext_pk_need_check"); return }
    if ($c.steps[2] -ne "ok") { Ext-Result $c "warn" (L "ext_pk_need_inst"); return }
    $argv = @($PyWsl, "-m", "ds_resources.extensions", "test", $c.pid, "--json")
    $a = @{ id = $c.pid }
    $img = $c.img.Text.Trim()
    if ($img) { $w = To-WslPath $img; $argv += @("--image", $w); $a.image = $w }
    Ext-Steps $c @("ok", "ok", "ok", "busy", "todo")
    Ext-Run $c "ext_test" $argv $a {
        param($card, $txt, $code)
        $r = Ext-LastJson $txt
        if ($null -ne $r -and $r.ok) {
            Ext-Steps $card @("ok", "ok", "ok", "ok", "active")
            $np = $(if ($null -ne $r.n_waypoints) { $r.n_waypoints } else { $r.n_image_path })
            Ext-Result $card "ok" ((L "ext_pk_tested") -f $r.load_ms, $r.ms, $np, $r.confidence, $r.image)
            return
        }
        $why = $(if ($null -ne $r -and $r.error) { [string]$r.error } else { (@([string]$txt -split "`r?`n") | Select-Object -Last 3) -join " " })
        Ext-Steps $card @("ok", "ok", "ok", "fail", "todo"); Ext-Result $card "err" ((L "ext_pk_fail") -f (L "ext_pk_st_test"), $why)
    }
}
function Ext-PkRegister {
    $c = $script:ExtCards["pk"]
    if ($c.steps[3] -ne "ok") { Ext-Result $c "warn" $(if ($c.steps[2] -ne "ok") { L "ext_pk_need_inst" } else { L "ext_pk_need_test" }); return }
    Ext-Steps $c @("ok", "ok", "ok", "ok", "busy"); Ext-Busy $c $true
    $raw = Ext-Call @($PyWsl, "-m", "ds_resources.extensions", "register", $c.pid, "--json")
    Ext-Busy $c $false
    $r = From-Json $raw
    if ($null -eq $r -or -not $r.ok) {
        Ext-Steps $c @("ok", "ok", "ok", "ok", "fail")
        Ext-Result $c "err" ((L "ext_pk_fail") -f (L "ext_st_reg"), $(if ($null -ne $r) { [string]$r.error } else { $raw }))
        return
    }
    Ext-Steps $c @("ok", "ok", "ok", "ok", "ok")
    Ext-Result $c "ok" ((L "ext_pk_registered") -f $r.capability, $c.pname)
}

# ---------------------------------------------------------------- 탭
function Ext-Enter {
    if ($null -eq $script:ExtModels) { Ext-LoadModels }
    foreach ($c in @($script:ExtCards.Values)) { Ext-DrawSteps $c }
}
function Hook-ExtPanel($page) {
    $script:ExtPage = $page
    [void](Reg $page "ext_tab")
    $W = $page.Width; $H = $page.Height
    $t = New-Object System.Windows.Forms.Label
    $t.AutoSize = $false; $t.Font = $script:UiFontTitle
    $t.Location = New-Object System.Drawing.Point(8, 8); $t.Size = New-Object System.Drawing.Size(($W - 16), 20)
    $page.Controls.Add($t); [void](Reg $t "ext_title")
    $s = New-Object System.Windows.Forms.Label
    $s.AutoSize = $false; $s.AutoEllipsis = $true; $s.Font = $script:UiFont; $s.ForeColor = (Th "dim")
    $s.Location = New-Object System.Drawing.Point(8, 32); $s.Size = New-Object System.Drawing.Size(($W - 16), 18)
    $page.Controls.Add($s); [void](Reg $s "ext_sum")
    # 카드 넷 — 같은 폭, 사이 12 · 가장자리 8. 입력 칸은 이름표(12~) 뒤 $X 에서 시작, 단추는 왼쪽 아래 두 줄
    $gap = 12; $cw = [int](($W - 16 - 3 * $gap) / 4); $ch = $H - 60 - 8
    $X = $script:ExtX
    $script:ExtBuilding = $true
    # 소스
    $c = New-ExtCard $page "src" "ext_src_title" "ext_src_sub" "ext_src_empty" 8 60 $cw $ch
    [void](Ext-Label $c "l_src_name" 104); $c.name = Ext-Box $c 104
    [void](Ext-Label $c "l_src_host" 136); $c.host = Ext-Box $c 136
    [void](Ext-Label $c "l_src_cam" 168); $c.cport = Ext-Box $c 168 "8090" 80
    [void](Ext-Label $c "l_src_path" 200); $c.path = Ext-Box $c 200 "/stream/1"
    $c.tip.SetToolTip($c.name, (L "ext_src_name_bad"))
    $f = New-Object System.Windows.Forms.CheckBox
    $f.AutoSize = $false; $f.AutoEllipsis = $true
    [void](Ext-Ctl $c $f $X 232 ($cw - $X - 12) 24); [void](Reg $f "ext_src_force")
    $c.tip.SetToolTip($f, (L "l_src_force"))
    $c.force = $f
    $b1 = Ext-Button $c "b_src_test" 12 264; $b1.Add_Click({ Ext-SrcTest })
    $b2 = Ext-Button $c "b_src_save" 130 264; $b2.Add_Click({ Ext-SrcSave })
    # 모델
    $c = New-ExtCard $page "mdl" "ext_mdl_title" "ext_mdl_sub" "ext_mdl_empty" (8 + $cw + $gap) 60 $cw $ch
    [void](Ext-Label $c "ext_mdl_model" 104)
    $cb = New-Object System.Windows.Forms.ComboBox
    $cb.DropDownStyle = "DropDownList"; $cb.DropDownWidth = 300
    [void](Ext-Ctl $c $cb $X 104 ($cw - $X - 12) 24)
    $cb.Add_SelectedIndexChanged({ if ($this.SelectedIndex -ge 0 -and -not $script:ExtBuilding) { $script:ExtCards["mdl"].file.Text = "" }; Ext-InputChanged "mdl" })
    $c.combo = $cb; $c.keys = @()
    $or = New-Object System.Windows.Forms.Label
    $or.AutoSize = $false; $or.ForeColor = (Th "dim"); $or.TextAlign = "MiddleLeft"
    [void](Ext-Ctl $c $or $X 136 ($cw - $X - 12) 24); [void](Reg $or "ext_mdl_or")
    [void](Ext-Label $c "ext_mdl_file" 168)
    $c.file = Ext-Box $c 168 "" ($cw - $X - 12 - 80)
    $c.file.ReadOnly = $true
    $br = New-Object System.Windows.Forms.Button
    [void](Ext-Ctl $c $br ($cw - 12 - 72) 166 72 28); [void](Reg $br "ext_mdl_browse")
    $br.Add_Click({
        $fd = New-Object System.Windows.Forms.OpenFileDialog
        $fd.Multiselect = $true
        $fd.Filter = "weights|*.pt;*.pth;*.onnx;*.json;*.zip;*.bin;*.param;*.safetensors|all|*.*"
        if ($fd.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $mc = $script:ExtCards["mdl"]
        $script:ExtBuilding = $true; $mc.combo.SelectedIndex = -1; $script:ExtBuilding = $false
        $mc.file.Text = ($fd.FileNames -join "; ")
        $mc.tip.SetToolTip($mc.file, ($fd.FileNames -join "`n"))
    })
    $c.buttons += $br
    $b1 = Ext-Button $c "ext_st_check" 12 264; $b1.Add_Click({ Ext-MdlCheck })
    $c.go = Ext-Button $c "ext_mdl_get" 130 264; $c.go.Add_Click({ Ext-MdlGo })
    # 대상
    $c = New-ExtCard $page "tgt" "ext_tgt_title" "ext_tgt_sub" "ext_tgt_empty" (8 + 2 * ($cw + $gap)) 60 $cw $ch
    [void](Ext-Label $c "ext_tgt_name" 104); $c.name = Ext-Box $c 104
    $c.tip.SetToolTip($c.name, (L "m_name_en"))
    [void](Ext-Label $c "ext_tgt_size" 136); $c.size = Ext-Box $c 136 "" 140
    $c.tip.SetToolTip($c.size, (L "ext_tgt_size_tip"))
    [void](Ext-Label $c "ext_tgt_colour" 168)
    $co = New-Object System.Windows.Forms.ComboBox
    $co.DropDownStyle = "DropDownList"
    [void](Ext-Ctl $c $co $X 168 140 24)
    [void]$co.Items.Add((L "ext_tgt_none"))
    foreach ($cx in @($cat.colours)) { if ($cx) { [void]$co.Items.Add([string]$cx) } }
    $co.SelectedIndex = 0
    $co.Add_SelectedIndexChanged({ Ext-InputChanged "tgt" })
    $c.colour = $co
    [void](Ext-Label $c "ext_tgt_prompt" 200)
    $pb = New-Object System.Windows.Forms.TextBox
    $pb.Multiline = $true; $pb.ScrollBars = "Vertical"; $pb.AcceptsReturn = $true
    [void](Ext-Ctl $c $pb $X 200 ($cw - $X - 12) 56)
    $pb.Add_TextChanged({ Ext-InputChanged "tgt" })
    $c.tip.SetToolTip($pb, (L "ext_tgt_prompt_tip"))
    $c.prompt = $pb
    $b1 = Ext-Button $c "ext_st_check" 12 264; $b1.Add_Click({ [void](Ext-TgtCheck) })
    $b2 = Ext-Button $c "ext_st_reg" 130 264; $b2.Add_Click({ Ext-TgtSave })
    # 외부 기능 (ext/1)
    $c = New-ExtCard $page "pk" "ext_pk_title" "ext_pk_sub" "ext_pk_empty" (8 + 3 * ($cw + $gap)) 60 $cw $ch `
        @("ext_st_input", "ext_st_check", "ext_pk_st_inst", "ext_pk_st_test", "ext_st_reg")
    # 꼬리표 — 이 카드로 붙인 것은 모두 외부 · 성능 보장 안 함 (주의 색 + ! 기호 + 글)
    # 꼬리표는 말 길이만큼(언어가 바뀌면 다시) 오른쪽에 붙이고, 제목은 남은 폭 — 잘리면 말줄임 + 풍선말
    $c.tip.SetToolTip($c.title, (L "ext_pk_title"))
    $tg = New-Object System.Windows.Forms.Label
    $tg.AutoSize = $false; $tg.AutoEllipsis = $true; $tg.TextAlign = "MiddleRight"; $tg.Font = $script:UiFontSmall
    [void](Ext-Ctl $c $tg ($cw - 12 - 128) 10 128 20)
    $tg.Add_TextChanged({
        $pc = $script:ExtCards["pk"]; if ($null -eq $pc -or $null -eq $pc.title) { return }
        $pw = $pc.panel.Width - 24
        $tw = [Math]::Min([int]($pw * 0.6), 4 + [System.Windows.Forms.TextRenderer]::MeasureText($this.Text, $this.Font).Width)
        $this.Width = $tw; $this.Left = $pc.panel.Width - 12 - $tw
        $pc.title.Width = $pw - $tw
    })
    $tg.ForeColor = (Th "warnFg")
    $c.tag = $tg
    [void](Reg $tg "ext_pk_tag")
    $c.tip.SetToolTip($tg, (L "ext_pk_tag_tip"))
    $l = New-Object System.Windows.Forms.Label
    $l.AutoSize = $false; $l.AutoEllipsis = $true; $l.TextAlign = "MiddleLeft"; $l.ForeColor = (Th "text")
    [void](Ext-Ctl $c $l 12 104 ($cw - 24) 20); [void](Reg $l "ext_pk_manifest")
    $c.src = Ext-Box $c 128 "" ($cw - 24 - 80)
    $c.src.Left = 12
    $c.tip.SetToolTip($c.src, (L "ext_pk_manifest_tip"))
    $br = New-Object System.Windows.Forms.Button
    [void](Ext-Ctl $c $br ($cw - 12 - 72) 126 72 28); [void](Reg $br "ext_mdl_browse")
    $br.Add_Click({
        $fd = New-Object System.Windows.Forms.OpenFileDialog
        $fd.Filter = "manifest|manifest.yaml;*.yaml;*.yml|all|*.*"
        if ($fd.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $script:ExtCards["pk"].src.Text = $fd.FileName
    })
    $c.buttons += $br
    $l2 = New-Object System.Windows.Forms.Label
    $l2.AutoSize = $false; $l2.AutoEllipsis = $true; $l2.TextAlign = "MiddleLeft"; $l2.ForeColor = (Th "text")
    [void](Ext-Ctl $c $l2 12 160 ($cw - 24) 20); [void](Reg $l2 "ext_pk_img")
    $ib = New-Object System.Windows.Forms.TextBox
    [void](Ext-Ctl $c $ib 12 184 ($cw - 24 - 80) 24)
    $ib.Add_TextChanged({ Ext-PkImageChanged })
    $c.tip.SetToolTip($ib, (L "ext_pk_img_tip"))
    $c.img = $ib
    $br2 = New-Object System.Windows.Forms.Button
    [void](Ext-Ctl $c $br2 ($cw - 12 - 72) 182 72 28); [void](Reg $br2 "ext_mdl_browse")
    $br2.Add_Click({
        $fd = New-Object System.Windows.Forms.OpenFileDialog
        $fd.Filter = "image|*.jpg;*.jpeg;*.png;*.bmp|all|*.*"
        if ($fd.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $script:ExtCards["pk"].img.Text = $fd.FileName
    })
    $c.buttons += $br2
    $b1 = Ext-Button $c "ext_st_check" 12 224; $b1.Add_Click({ [void](Ext-PkCheck) })
    $b2 = Ext-Button $c "ext_pk_install" 130 224; $b2.Add_Click({ Ext-PkInstall })
    $b3 = Ext-Button $c "ext_pk_test" 12 260; $b3.Add_Click({ Ext-PkTest })
    $b4 = Ext-Button $c "ext_st_reg" 130 260; $b4.Add_Click({ Ext-PkRegister })
    $script:ExtBuilding = $false
    # 언어를 바꾸면 제목 글이 바뀐다 — 그때 단계 띠 · 빈 결과 글도 다시
    $t.Add_TextChanged({
        foreach ($cc in @($script:ExtCards.Values)) {
            Ext-DrawSteps $cc
            if ($cc.level -eq "none") { Ext-Empty $cc }
            if ($cc.id -eq "mdl") { $cc.go.Text = $(if ($cc.file.Text.Trim()) { L "ext_mdl_put" } else { L "ext_mdl_get" }) }
        }
    })
    $script:ExtTimer = New-Object System.Windows.Forms.Timer
    $script:ExtTimer.Interval = 1000
    $script:ExtTimer.Add_Tick({ Ext-Tick })
    $tabs.Add_SelectedIndexChanged({ if ($tabs.SelectedTab -eq $script:ExtPage) { Ext-Enter } })
}

# ---------------------------------------------------------------- 자체 시험
function PartTest-Extensions {
    # WSL 을 부르지 않는다 — 도구 답을 흉내 내 단계 띠가 차례대로 바뀌는지, 컨트롤이 카드 · 탭 안에 드는지 본다
    $r = [ordered]@{}
    if ($script:ExtCards.Count -lt 4) { return "카드 없음" }
    $keepRows = $script:TasksRows
    $keepCheck = @{}; foreach ($k in $srcChecks.Keys) { $keepCheck[$k] = $srcChecks[$k].Checked }
    $keepSources = @($script:Sources)
    try {
        # 컨트롤이 카드 안에 · 카드가 탭 안에
        $out = @()
        foreach ($c in @($script:ExtCards.Values)) {
            $p = $c.panel
            if ($p.Right -gt $script:ExtPage.Width -or $p.Bottom -gt $script:ExtPage.Height) { $out += ("card " + $c.id) }
            foreach ($x in $p.Controls) { if ($x.Right -gt $p.ClientSize.Width -or $x.Bottom -gt $p.ClientSize.Height) { $out += ("{0}/{1} {2}x{3}" -f $c.id, $x.GetType().Name, $x.Right, $x.Bottom) } }
        }
        $r.off_card = $out
        $r.buttons_28 = (@($script:ExtCards.Values | ForEach-Object { $_.buttons } | Where-Object { $_.Height -ne 28 }).Count -eq 0)
        $r.empty_texts = @($script:ExtCards.Values | Sort-Object { $_.id } | ForEach-Object { "{0}: {1}" -f $_.id, $_.resLbl.Text })
        # 소스 — 이름 틀림 → 1단계 ✕, 시험 통과 → ✓✓, 넣기 → ✓✓✓✓
        $c = $script:ExtCards["src"]
        $script:ExtFake = {
            param($argv)
            $a = @($argv) -join " "
            if ($a -like "*--test*") { return '{"ok": true, "width": 640, "height": 480, "jpeg": 31337, "ms": 42}' }
            if ($a -like "*--save*") { return '{"ok": true, "source": {"name": "pi15", "port": 10013}}' }
            return ""
        }
        $c.name.Text = "Pi 15"; $c.host.Text = "100.64.0.15"
        Ext-SrcTest
        $r.src_bad_name = ($c.steps -join ",") + " | " + $c.resLbl.Text
        $c.name.Text = "pi15"
        $r.src_input = ($c.steps -join ",")
        Ext-SrcSave
        $r.src_save_untested = ($c.steps -join ",") + " | " + $c.level
        Ext-SrcTest
        $r.src_test = ($c.steps -join ",") + " | " + $c.resLbl.Text
        Ext-SrcSave
        $r.src_save = ($c.steps -join ",") + " | " + $c.resLbl.Text
        $r.src_in_list = $srcChecks.ContainsKey("pi15")
        # 대상 — 있는 이름 → 검사 ✕, 새 이름 → 검사 ✓ · 등록 ✓ · 이 PC 에서 아직 못 씀 !
        $c = $script:ExtCards["tgt"]
        $script:ExtFake = {
            param($argv)
            $a = @($argv) -join " "
            if ($a -like "*--check-prompt*") { return '{"ok": true, "prompts": ["an orange traffic cone"]}' }
            if ($a -like "*--save-target*") { return '{"ok": true, "file": "vision/assets/targets/traffic cone.json", "name": "traffic cone"}' }
            if ($a -like "*--check *") { return '{"ok": false, "error": "대상 traffic cone 에는 탐지기 이름(class) 근거가 있어야 한다"}' }
            return ""
        }
        $c.name.Text = "chair"
        [void](Ext-TgtCheck)
        $r.tgt_exists = ($c.steps -join ",") + " | " + $c.resLbl.Text
        $c.name.Text = "traffic cone"; $c.size.Text = "300x300x700"; $c.prompt.Text = "an orange traffic cone"
        [void](Ext-TgtCheck)
        $r.tgt_check = ($c.steps -join ",") + " | " + $c.resLbl.Text
        Ext-TgtSave
        $r.tgt_save = ($c.steps -join ",") + " | " + $c.level
        $r.tgt_tmp_removed = -not (Test-Path (Join-Path $Here "ext_target_check.json"))
        # 모델 — 목록 · 없는 모델 검사 → 받을 수 있음, 있는 모델 → 바로 쓸 수 있음, 모르는 파일 → 자리 없음
        $c = $script:ExtCards["mdl"]
        $script:ExtFake = {
            param($argv)
            $a = @($argv) -join " "
            if ($a -like "*--all --check*") { return '{"ok": false, "items": [{"model": "clip", "status": "ok", "path": "/m/a.onnx"}, {"model": "yoloe_pf_l", "status": "missing", "path": "/m/yoloe-11l-seg-pf.pt"}, {"model": "yolo26n_ncnn", "status": "manual", "path": "/m/x.param"}]}' }
            if ($a -like "*--models yoloe_pf_l --check*") { return '{"ok": false, "items": [{"model": "yoloe_pf_l", "status": "missing", "path": "/m/yoloe-11l-seg-pf.pt"}]}' }
            if ($a -like "*--models clip --check*") { return '{"ok": true, "items": [{"model": "clip", "status": "ok", "path": "/m/a.onnx"}, {"model": "clip", "status": "ok", "path": "/m/b.onnx"}]}' }
            if ($a -like "*--slots*") { return '[{"model": "clip", "name": "vision_model_quantized.onnx"}]' }
            return ""
        }
        $script:ExtModels = $null
        Ext-Enter
        $r.mdl_items = @($c.combo.Items)
        $c.combo.SelectedIndex = [Array]::IndexOf(@($c.keys), "yoloe_pf_l")
        Ext-MdlCheck
        $r.mdl_missing = ($c.steps -join ",") + " | " + $c.resLbl.Text
        $c.combo.SelectedIndex = [Array]::IndexOf(@($c.keys), "clip")
        Ext-MdlCheck
        $r.mdl_have = ($c.steps -join ",") + " | " + $c.level
        $script:ExtBuilding = $true; $c.combo.SelectedIndex = -1; $script:ExtBuilding = $false
        $c.file.Text = "C:\w\vision_model_quantized.onnx; C:\w\mystery.pt"
        Ext-MdlCheck
        $r.mdl_file_bad = ($c.steps -join ",") + " | " + $c.resLbl.Text
        $c.file.Text = "C:\w\vision_model_quantized.onnx"
        Ext-MdlCheck
        $r.mdl_file_ok = ($c.steps -join ",") + " | " + $c.go.Text
        $r.task_center = [bool](Get-Command Start-DsTask -CommandType Function -ErrorAction SilentlyContinue)
        # 디자인 — 부제는 흐림 회색, 꼬리표는 주의 색, 외부 카드 띠는 다섯 단계
        $r.sub_dim = (@($script:ExtCards.Values | Where-Object { $_.sub.ForeColor.ToArgb() -ne (Th "dim").ToArgb() }).Count -eq 0)
        $r.pk_tag = ("{0} | warn={1}" -f $script:ExtCards["pk"].tag.Text, ($script:ExtCards["pk"].tag.ForeColor.ToArgb() -eq (Th "warnFg").ToArgb()))
        $r.pk_steps_n = @($script:ExtCards["pk"].steps).Count
        # 외부 기능 — NC 가중치 → 검사 ✕ 와 까닭, 허용 팩 → 검사 ✓ → 설치(작업 센터) → 시험 → 등록 ✓ (WSL 을 부르지 않는다)
        $c = $script:ExtCards["pk"]
        $script:ExtFake = {
            param($argv)
            $a = @($argv) -join " "
            if ($a -like "*extensions check*nc_pack*") { return '{"ok": false, "id": "nc_pack", "errors": ["가중치 라이선스: CC-BY-NC-4.0 — 비상업(NC) 라이선스는 허용 안 함"], "licenses": {"code": {"spdx": "MIT", "ok": true, "why": "허용"}, "weights": {"spdx": "CC-BY-NC-4.0", "ok": false, "why": "CC-BY-NC-4.0 — 비상업(NC) 라이선스는 허용 안 함"}}}' }
            if ($a -like "*extensions check*") { return '{"ok": true, "id": "twinlite", "name": {"ko": "주행 가능 영역", "en": "Drivable area"}, "capability": "nav_suggest", "stage": "server", "runs_on": ["gpu", "cpu_x86"], "warnings": [], "licenses": {"code": {"spdx": "MIT", "ok": true, "why": "허용"}, "weights": {"spdx": "MIT", "ok": true, "why": "허용"}}, "installed": false, "tested": false, "registered": false}' }
            if ($a -like "*task-start ext_install*") { return '{"ok": true, "id": "tfake-inst"}' }
            if ($a -like "*task-start ext_test*") { return '{"ok": true, "id": "tfake-test"}' }
            if ($a -like "*tasks log tfake-inst*") { return ("$ python -m ds_resources.extensions install`n@@progress 4/4`n" + '{"ok": true, "id": "twinlite"}') }
            if ($a -like "*tasks log tfake-test*") { return '{"ok": true, "id": "twinlite", "load_ms": 812.5, "ms": 41.2, "n_waypoints": null, "n_image_path": 12, "confidence": 0.62, "image": "synthetic"}' }
            if ($a -like "*extensions register*") { return '{"ok": true, "id": "twinlite", "capability": "nav_suggest"}' }
            return ""
        }
        $c.src.Text = "C:\packs\nc_pack\manifest.yaml"
        [void](Ext-PkCheck)
        $r.pk_nc = ($c.steps -join ",") + " | " + $c.level + " | " + $c.resLbl.Text
        $c.src.Text = "https://example.org/twinlite/manifest.yaml"
        [void](Ext-PkCheck)
        $r.pk_check = ($c.steps -join ",") + " | " + $c.resLbl.Text
        Ext-PkTest
        $r.pk_test_early = $c.level + " | " + $c.resLbl.Text
        if ($r.task_center) {
            Ext-PkInstall
            $r.pk_install_sent = [string]$c.job.task + " | " + ($c.steps -join ",")
            $script:TasksRows = @([pscustomobject]@{ id = "tfake-inst"; status = "done"; rc = 0 })
            Ext-Tick
            $r.pk_install = ($c.steps -join ",") + " | " + $c.resLbl.Text
            Ext-PkTest
            $script:TasksRows = @([pscustomobject]@{ id = "tfake-test"; status = "done"; rc = 0 })
            Ext-Tick
            $r.pk_test = ($c.steps -join ",") + " | " + $c.resLbl.Text
            Ext-PkRegister
            $r.pk_register = ($c.steps -join ",") + " | " + $c.resLbl.Text
        }
        if ($env:DS_LAUNCHER_TESTSHOT) {
            $form.StartPosition = "Manual"
            $form.Location = New-Object System.Drawing.Point(-20000, -20000)
            $form.Show()
            $tabs.SelectedTab = $script:ExtPage
            [System.Windows.Forms.Application]::DoEvents()
            Save-Shot "extensions_flow.png"
            if ($script:Lang -ne "en") {
                $keepLang = $script:Lang; $script:Lang = "en"
                foreach ($x in $script:Texts) { try { $x.ctl.Text = (L $x.key) } catch { } }
                [System.Windows.Forms.Application]::DoEvents()
                Save-Shot "extensions_flow_en.png"
                $script:Lang = $keepLang
                foreach ($x in $script:Texts) { try { $x.ctl.Text = (L $x.key) } catch { } }
            }
            $form.Hide()
        }
    } catch {
        $r.error = $_.Exception.Message + " @" + $_.InvocationInfo.ScriptLineNumber
    } finally {
        $script:ExtFake = $null
        $script:ExtModels = $null
        $script:TasksRows = $keepRows
        # 시험이 더한 소스 줄은 되돌린다 (화면만 — 파일에는 쓰지 않았다)
        if ($srcChecks.ContainsKey("pi15")) {
            $gStream.Controls.Remove($srcChecks["pi15"]); $srcChecks.Remove("pi15")
            $script:Sources = $keepSources
        }
        foreach ($k in $keepCheck.Keys) { if ($srcChecks.ContainsKey($k)) { $srcChecks[$k].Checked = $keepCheck[$k] } }
        foreach ($c in @($script:ExtCards.Values)) {
            $script:ExtBuilding = $true
            foreach ($x in $c.panel.Controls) { if ($x -is [System.Windows.Forms.TextBox]) { $x.Text = "" } }
            if ($c.id -eq "src") { $c.cport.Text = "8090"; $c.path.Text = "/stream/1"; $c.force.Checked = $false }
            if ($c.id -eq "tgt") { $c.colour.SelectedIndex = 0 }
            if ($c.id -eq "mdl") { $c.combo.Items.Clear(); $c.keys = @() }
            if ($c.id -eq "pk") { $c.pid = $null }
            $c.job = $null
            $script:ExtBuilding = $false
            Ext-Steps $c @(@("active") + @(1..(@($c.steps).Count - 1) | ForEach-Object { "todo" })); Ext-Empty $c
        }
    }
    return $r
}
