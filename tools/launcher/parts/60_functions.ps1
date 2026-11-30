# 부품 60_functions — 기능 단계(2단계) 화면 재구성 (2026-11-30)
# 설계 검토 v3 3쪽 진단 「Capability: 설정 과밀」 — 오른쪽 상세에 대상 · 근거 · 모델 · 거리가 한 스크롤에 몰려 있고,
# 왼쪽 기능 × 소스 표와 상세의 관계가 약했다. 그래서
#   오른쪽 상세 — 제목 · 상태 배지 · 켠 소스 요약 한 줄 → 구획 막대 「개요 | 대상 | 근거 | 모델·슬롯 | 배치」 → 그 구획만.
#     개요     : 쓸 수 있는지(● ◐ ○) · 까닭 · 고치는 길(모델 받기) · 켠 소스 · 모델 · 예상 GPU · 단계
#     대상     : 지정 물체 탐지 계열일 때만 — 대상 표 · 대상 추가 · 거리 측정 (본문의 $tgtSection 그대로)
#     근거     : 지정 물체 탐지 계열은 근거 표(편집, 본문의 $cueTable 그대로) · 다른 기능은 읽기 전용 근거 줄
#     모델·슬롯 : 역할 슬롯 줄(Draw-Slots) — 고르면 본문의 On-SlotPick 이 예전 자리(FnModel · CuePick)에 그대로 쓴다
#     배치     : 「배치 미리보기」 결과(cli plan --json) 중 이 기능의 것 · 없으면 배치 단계가 읽은 자동 배치 예정 ·
#                둘 다 없으면 「배치 미리보기를 누르면 채워짐」
#     재식별 범위 · 추적 입력 · 함께 쓰는 작업(부품 50 의 wgDetail)은 「개요」 · 「배치」 아래에 붙는다
#   왼쪽 표 — 줄마다 상태 점(● 돌릴 수 있음 / ◐ 계약만 / ○ 못 씀) + 기능 이름 + 모델 + 소스 칸. 「계약만 / 못 씀」 접힌 묶음은 그대로
#   「간단 보기」 — 켜면 근거 · 모델·슬롯 구획과 왼쪽 표의 모델 칸을 숨긴다(기능 × 소스만). 이 PC 에만 기억(ui_prefs.json)
# 컨트롤은 옮기기만 한다 — 본문이 만든 체크 · 콤보와 그 이벤트(Changed → settings.json · 프로필 · 실행 중 반영)는 그대로다.
#
# 본문이 부르는 자리
#   Part-Hook "FuncFrame"      @($gDetail, $detailBody, $gVision) — 창을 만들 때 한 번: 구획 막대 · 배지 · 간단 보기
#   Part-Hook "FnRow"          @($fn, $nameLabel, $rowH)          — 왼쪽 표 한 줄 끝: 상태 점
#   Part-Hook "MatchBuilt"     @($matchPanel, $x0, $x1)           — 왼쪽 표를 다 그린 뒤: 간단 보기면 모델 칸 접기
#   Part-Hook "TargetLayout"                                     — Layout-Target 끝: 구획(대상 · 근거)에 맞게 다시 쌓기
#   Part-Hook "DetailSections" @($fn, $kind)                      — Build-Detail 끝: 구획 채우기
#   Part-Hook "PlanShown"      @($plan)                           — 부품 40_preview 가 미리보기 결과를 그린 뒤
#
# 색 — 부품 05_theme 의 공용 $Theme 토큰만 쓴다 (값은 그곳 한 곳). 상태는 색 + 글자/기호를 같이

$Str["fx_simple"]        = @{ ko = "간단 보기"; en = "Simple view" }
$Str["fx_simple_tip"]    = @{ ko = "켜면 근거 · 모델 슬롯 세부와 왼쪽 표의 모델 칸을 숨기고 기능 × 소스만 보인다";
                              en = "Hide evidence, model slots and the model column - capabilities x sources only" }
$Str["fx_sec_overview"]  = @{ ko = "개요"; en = "Overview" }
$Str["fx_sec_targets"]   = @{ ko = "대상"; en = "Targets" }
$Str["fx_sec_evidence"]  = @{ ko = "근거"; en = "Evidence" }
$Str["fx_sec_model"]     = @{ ko = "모델·슬롯"; en = "Models" }
$Str["fx_sec_place"]     = @{ ko = "배치"; en = "Placement" }
$Str["fx_st_run"]        = @{ ko = "● 돌릴 수 있음"; en = "● Runnable" }
$Str["fx_st_contract"]   = @{ ko = "◐ 계약만"; en = "◐ Contract only" }
$Str["fx_st_off"]        = @{ ko = "○ 못 씀"; en = "○ Unavailable" }
$Str["fx_st_run_tip"]    = @{ ko = "실행체와 모델이 있어 지금 돌릴 수 있다"; en = "Has a runner and its models - can run now" }
$Str["fx_st_contract_tip"] = @{ ko = "계약(vision/model_registry.yaml)에만 있고 실행체가 아직 없다 — 골라 두면 배치 계획에만 쓰인다";
                                en = "Only in the contract (vision/model_registry.yaml), no runner yet - used for planning only" }
$Str["fx_st_off_tip"]    = @{ ko = "이 기기에서 지금은 쓸 수 없다 — 상세 「개요」에 까닭과 고치는 길";
                              en = "Not usable on this machine now - see Overview for the reason and the fix" }
$Str["fx_on_srcs"]       = @{ ko = "켠 소스 {0}곳: {1}"; en = "On {0} source(s): {1}" }
$Str["fx_on_none"]       = @{ ko = "꺼짐 — 왼쪽 표에서 소스 칸을 체크하면 켜짐"; en = "Off - tick a source column on the left to turn it on" }
$Str["fx_h_status"]      = @{ ko = "상태"; en = "Status" }
$Str["fx_h_sources"]     = @{ ko = "켠 소스"; en = "Sources" }
$Str["fx_h_gpu"]         = @{ ko = "예상 GPU"; en = "Est. GPU" }
$Str["fx_h_targets"]     = @{ ko = "대상"; en = "Targets" }
$Str["fx_targets_n"]     = @{ ko = "{0}개 켬: {1}"; en = "{0} on: {1}" }
$Str["fx_targets_none"]  = @{ ko = "아직 없음 — 「대상」 구획에서 고르면 채워짐"; en = "None yet - choose some under Targets" }
$Str["fx_go_targets"]    = @{ ko = "대상 고르기 →"; en = "Choose targets →" }
$Str["fx_go_model"]      = @{ ko = "모델 바꾸기 →"; en = "Change models →" }
$Str["fx_go_evidence"]   = @{ ko = "근거 보기 →"; en = "See evidence →" }
$Str["fx_empty_evidence"] = @{ ko = "이 기능은 근거 표를 쓰지 않는다."; en = "This capability does not use an evidence table." }
$Str["fx_empty_model"]   = @{ ko = "이 기능에는 고를 모델이 없다."; en = "There is no model to choose for this capability." }
$Str["fx_empty_model_get"] = @{ ko = "모델 파일이 없어 고를 수 없다 — 아래 「모델 받기」로 받으면 채워짐.";
                                en = "The model file is missing - download it below to fill this in." }
$Str["fx_slot_hint"]     = @{ ko = "역할마다 모델 하나 — 같은 역할의 근거는 이 모델을 나눠 쓴다 (근거 구획의 콤보와 같은 값).";
                              en = "One model per role - evidence rows of the same role share it (same value as the combos under Evidence)." }
$Str["fx_place_empty"]   = @{ ko = "아직 계획이 없다 — 「배치 미리보기」를 누르면 이 기능이 놓일 노드가 채워짐.";
                              en = "No plan yet - press Preview the plan to see which node this capability goes to." }
$Str["fx_place_plan"]    = @{ ko = "배치 미리보기 결과 · {0}"; en = "Plan preview · {0}" }
$Str["fx_place_auto"]    = @{ ko = "자동 배치 예정 (배치 단계에서 읽은 것)"; en = "Automatic placement (read in the Placement step)" }
$Str["fx_place_stale"]   = @{ ko = "! 그 뒤로 기능 선택이 바뀌었다 — 다시 누르면 맞춰진다"; en = "! The selection changed since - press again to refresh" }
$Str["fx_place_none"]    = @{ ko = "이번 계획에 이 기능이 없다 — 켠 소스가 없거나 계획 뒤에 켰다.";
                              en = "This capability is not in the plan - no source on, or it was turned on afterwards." }
$Str["fx_v_placed"]      = @{ ko = "✓ 놓임"; en = "✓ Placed" }
$Str["fx_v_degraded"]    = @{ ko = "! 낮춤 — {0}"; en = "! Degraded - {0}" }
$Str["fx_v_rejected"]    = @{ ko = "✕ 거절 — {0}"; en = "✕ Refused - {0}" }
$Str["fx_gpu_row"]       = @{ ko = "GPU {0} ← {1}"; en = "GPU {0} <- {1}" }
$Str["fx_running"]       = @{ ko = "진행 중…"; en = "Working…" }
$Str["fx_place_unit"]    = @{ ko = "단계"; en = "Stage" }
$Str["fx_place_node"]    = @{ ko = "노드"; en = "Node" }

$script:FxSection   = "overview"   # 고른 구획 — 기능을 바꿔도 그 구획이 있으면 그대로 둔다
$script:FxSecNow    = "overview"   # 지금 보이는 구획 (고른 것이 그 기능에 없으면 개요)
$script:FxKind      = $null
$script:FxFn        = $null
$script:FxSimple    = $false       # 간단 보기
$script:FxNoSave    = $false       # 자체 시험 — ui_prefs.json 에 쓰지 않는다
$script:FxPlan      = $null        # 마지막 배치 미리보기 결과 (부품 40_preview 가 넘긴다)
$script:FxPlanAt    = $null
$script:FxPlanKey   = $null        # 그때의 기능 선택 (Functions-Args) — 바뀌었으면 「다시 누르면 맞춰진다」
$script:FxStack     = "none"       # 마지막으로 쌓은 $tgtSection 모양 (시험용): targets · evidence · all
$script:FxGpuLbl    = $null
$script:FxMatchShift = 0
$script:FxReady     = $false
$script:FxUseTgt    = $false
$FxSections = @("overview", "targets", "evidence", "model", "place")
$FxPrefFile = Join-Path $Here "ui_prefs.json"

# ---------------------------------------------------------------- 작은 도구
function FX-Color($k) { return $Theme[$k] }
function FX-Status($fn) {
    # @(글, 앞색, 바탕색, 풍선말) — Fn-Rank: 0 돌릴 수 있음 · 1 계약만 · 2 못 씀
    switch (Fn-Rank $fn) {
        0 { return @((L "fx_st_run"), (FX-Color "okFg"), (FX-Color "okBg"), (L "fx_st_run_tip")) }
        1 { return @((L "fx_st_contract"), (FX-Color "warnFg"), (FX-Color "warnBg"), (L "fx_st_contract_tip")) }
        default { return @((L "fx_st_off"), (FX-Color "errFg"), (FX-Color "errBg"), (L "fx_st_off_tip")) }
    }
}
function FX-Glyph($fn) { return ([string](FX-Status $fn)[0]).Substring(0, 1) }
function FX-TextW($t, $f) { return [System.Windows.Forms.TextRenderer]::MeasureText([string]$t, $f).Width }
function FX-Label($parent, $text, $x, $y, $w, $color = $null) {
    # 한 줄 글 — 폭을 넘으면 … 로 줄이고 풍선말에 전부
    $l = New-Object System.Windows.Forms.Label
    $l.AutoSize = $false
    $l.AutoEllipsis = $true
    $l.Text = [string]$text
    $l.Location = New-Object System.Drawing.Point($x, $y)
    $l.Size = New-Object System.Drawing.Size([int]$w, 22)
    $l.TextAlign = "MiddleLeft"
    if ($null -ne $color) { $l.ForeColor = $color }
    $parent.Controls.Add($l)
    if ($text) { $modelTip.SetToolTip($l, [string]$text) }
    return $l
}
function FX-Callout($parent, $lines, $tone, $y) {
    # 색 바탕 상자 — 상태 · 까닭 · 고치는 길. 첫 줄은 굵게. 다음 y 를 돌려준다
    $w = [Math]::Max(240, $parent.ClientSize.Width - 12)
    $p = New-Object System.Windows.Forms.Panel
    $p.BackColor = FX-Color ($tone + "Bg")
    $p.Location = New-Object System.Drawing.Point(4, $y)
    $p.Width = $w
    $p.Anchor = "Top, Left, Right"
    $parent.Controls.Add($p)
    $iy = 8
    $first = $true
    foreach ($t in @($lines | Where-Object { $_ })) {
        $l = New-Object System.Windows.Forms.Label
        $l.AutoSize = $false
        $l.Text = [string]$t
        $l.ForeColor = $(if ($first) { FX-Color ($tone + "Fg") } else { (FX-Color "text") })
        if ($first) { $l.Font = $fontB }
        $lw = $w - 20
        $h = [Math]::Max(20, (Wrap-H $t $lw))
        $l.Location = New-Object System.Drawing.Point(10, $iy)
        $l.Size = New-Object System.Drawing.Size($lw, $h)
        $p.Controls.Add($l)
        $iy += $h + 2
        $first = $false
    }
    $p.Height = $iy + 6
    return ($y + $p.Height + 8)
}
function FX-Button($parent, $text, $x, $y, $onClick, $w = 130) {
    # 이 화면의 버튼 — 높이 28, 같은 종류는 같은 폭
    $b = New-Object System.Windows.Forms.Button
    $b.Text = [string]$text
    $b.Location = New-Object System.Drawing.Point($x, $y)
    $b.Size = New-Object System.Drawing.Size([Math]::Max($w, (FX-TextW $text $font) + 24), 28)
    $b.Add_Click($onClick)
    $parent.Controls.Add($b)
    return $b
}
function FX-Link($parent, $text, $x, $y, $sec) {
    # 다른 구획으로 가는 글 링크
    $l = New-Object System.Windows.Forms.LinkLabel
    $l.Text = [string]$text
    $l.AutoSize = $true
    $l.LinkColor = FX-Color "infoFg"
    $l.ActiveLinkColor = FX-Color "infoFg"
    $l.LinkBehavior = "HoverUnderline"
    $l.Location = New-Object System.Drawing.Point($x, $y)
    $l.Tag = @{ fxGo = $sec }
    $l.Add_LinkClicked({ FX-Go $this.Tag.fxGo })
    $parent.Controls.Add($l)
    return $l
}
function FX-Empty($text, $y) {
    # 빈 상태 — 흐린 글 한 줄(무엇을 하면 채워지는지)
    $w = [Math]::Max(200, $infoPanel.ClientSize.Width - 12)
    $h = Wrap-H $text $w
    $l = New-Label $infoPanel $text 4 ($y + 2)
    $l.AutoSize = $false
    $l.ForeColor = FX-Color "dim"
    $l.Size = New-Object System.Drawing.Size($w, $h)
    $l.Tag = @{ fxEmpty = $true }
    return ($y + $h + 10)
}
function FX-SavePref {
    if ($script:FxNoSave) { return }
    try { [pscustomobject]@{ funcSimple = $script:FxSimple; funcSection = $script:FxSection } | ConvertTo-Json |
          Set-Content $FxPrefFile -Encoding UTF8 } catch { }
}
function FX-LoadPref {
    try {
        if (Test-Path $FxPrefFile) {
            $p = Get-Content $FxPrefFile -Raw -Encoding UTF8 | ConvertFrom-Json
            $script:FxSimple = [bool]$p.funcSimple
            if ($FxSections -contains [string]$p.funcSection) { $script:FxSection = [string]$p.funcSection }
        }
    } catch { }
}

# ---------------------------------------------------------------- 창을 만들 때 한 번
function Hook-FuncFrame($g, $body, $band) {
    FX-LoadPref
    # 머리: 제목(본문) 옆 상태 배지 · 그 옆 켠 소스 요약 한 줄 · 둘째 줄은 기능 설명(본문 $detailWhy)
    $b = New-Object System.Windows.Forms.Label
    $b.AutoSize = $false
    $b.TextAlign = "MiddleCenter"
    $b.Location = New-Object System.Drawing.Point(12, 22)
    $b.Size = New-Object System.Drawing.Size(100, 22)
    $b.Name = "fxBadge"
    $g.Controls.Add($b)
    $script:FxBadge = $b
    $sm = New-Object System.Windows.Forms.Label
    $sm.AutoSize = $false
    $sm.AutoEllipsis = $true
    $sm.TextAlign = "MiddleLeft"
    $sm.ForeColor = FX-Color "dim"
    $sm.Location = New-Object System.Drawing.Point(120, 22)
    $sm.Size = New-Object System.Drawing.Size(300, 22)
    $sm.Anchor = "Top, Left, Right"
    $sm.Name = "fxSummary"
    $g.Controls.Add($sm)
    $script:FxSum = $sm
    # 구획 막대 — 설명 줄 아래. 상세 본문은 그만큼 내려간다(아래 끝은 그대로)
    $bar = New-Object System.Windows.Forms.Panel
    $bar.Name = "fxBar"
    $bar.Location = New-Object System.Drawing.Point(10, 74)
    $bar.Size = New-Object System.Drawing.Size(($g.Width - 20), 28)
    $bar.Anchor = "Top, Left, Right"
    $g.Controls.Add($bar)
    $script:FxBar = $bar
    $script:FxBtn = [ordered]@{}
    foreach ($k in $FxSections) {
        $bt = New-Object System.Windows.Forms.Button
        $bt.FlatStyle = "Flat"
        $bt.FlatAppearance.BorderColor = FX-Color "line"
        $bt.FlatAppearance.BorderSize = 1
        $bt.Height = 28
        $bt.Tag = @{ fxSec = $k }
        $bt.Add_Click({ FX-Go $this.Tag.fxSec })
        $bar.Controls.Add($bt)
        $script:FxBtn[$k] = $bt
    }
    $bottom = $body.Bottom
    $body.Top = 110
    $body.Height = [Math]::Max(120, $bottom - 110)
    # 간단 보기 · 상태 점 범례 — 위 띠(인지 켜기 옆)
    $chk = New-Check $band "" 100 26 $script:FxSimple
    [void](Reg $chk "fx_simple")
    $chk.Name = "fxSimple"
    $modelTip.SetToolTip($chk, (L "fx_simple_tip"))
    $chk.Add_CheckedChanged({ FX-SetSimple $this.Checked })
    $script:FxSimpleChk = $chk
    $script:FxLegend = @()
    foreach ($k in @("run", "contract", "off")) {
        $l = New-Object System.Windows.Forms.Label
        $l.AutoSize = $false
        $l.TextAlign = "MiddleLeft"
        $l.Size = New-Object System.Drawing.Size(120, 22)
        $l.ForeColor = FX-Color $(switch ($k) { "run" { "okFg" } "contract" { "warnFg" } default { "errFg" } })
        $l.Tag = @{ fxLegend = $k }
        $band.Controls.Add($l)
        $script:FxLegend += $l
    }
    FX-Legend
    $script:FxReady = $true
}
function FX-Legend {
    # 범례 글 · 자리 — 언어가 바뀌면 폭도 바뀐다
    if ($null -eq $script:FxSimpleChk) { return }
    $x = 100 + (FX-TextW $script:FxSimpleChk.Text $font) + 28 + 24
    foreach ($l in $script:FxLegend) {
        $l.Text = L ("fx_st_" + $l.Tag.fxLegend)
        $modelTip.SetToolTip($l, (L ("fx_st_" + $l.Tag.fxLegend + "_tip")))
        $l.Location = New-Object System.Drawing.Point($x, 26)
        $l.Width = (FX-TextW $l.Text $font) + 6
        $x += $l.Width + 16
    }
}
function FX-SetSimple([bool]$on) {
    if ($script:FxSimple -eq $on) { return }
    $script:FxSimple = $on
    FX-SavePref
    Build-Match                                          # 왼쪽 표를 다시 그리고(모델 칸) 상세도 다시 채운다
}
function FX-Go($sec) {
    # 구획을 바꾼다 — 고른 것을 기억하고 맨 위부터 다시 채운다
    $script:FxSection = $sec
    FX-SavePref
    $detailBody.AutoScrollPosition = New-Object System.Drawing.Point(0, 0)
    Build-Detail
}

# ---------------------------------------------------------------- 왼쪽 표
function Hook-FnRow($fn, $nm, $rowH) {
    # 이름 앞 상태 점 — 이름 칸을 그만큼 오른쪽으로 민다
    $st = FX-Status $fn
    $d = New-Object System.Windows.Forms.Label
    $d.AutoSize = $false
    $d.Text = ([string]$st[0]).Substring(0, 1)
    $d.ForeColor = $st[1]
    $d.TextAlign = "MiddleCenter"
    $d.Location = New-Object System.Drawing.Point($nm.Left, $nm.Top)
    $d.Size = New-Object System.Drawing.Size(16, $rowH)
    $d.Cursor = [System.Windows.Forms.Cursors]::Hand
    $d.Tag = @{ fxDot = $fn }
    $d.Add_Click({ Select-Fn $this.Tag.fxDot })
    $tip = [string]$st[0] + "`n" + [string]$st[3]
    $why = Fn-Why $fn
    if ((Fn-Rank $fn) -gt 0 -and $why) { $tip += "`n" + $why }
    $modelTip.SetToolTip($d, $tip)
    $nm.Parent.Controls.Add($d)
    $nm.Left += 18
    $nm.Width -= 18
}
function Hook-MatchBuilt($panel, $x0, $x1) {
    # 머리줄 「기능」 을 점 만큼 밀고, 간단 보기면 모델 칸(x0 ~ x1)을 숨기고 소스 칸을 당긴다
    foreach ($c in $panel.Controls) {
        if ($c -is [System.Windows.Forms.Label] -and $c.Left -eq 26 -and $c.Text -eq (L "h_capability")) { $c.Left = 44 }
    }
    $script:FxMatchShift = 0
    if (-not $script:FxSimple) { return }
    $dx = $x1 - $x0
    foreach ($c in @($panel.Controls)) {
        if ($c.Left -ge $x1) { $c.Left -= $dx }
        elseif ($c.Left -ge $x0) { $c.Visible = $false }
        elseif ($c.Left -le 4 -and $c.Height -le 2 -and $c.Width -gt $dx) { $c.Width -= $dx }   # 묶음 위 가름줄
    }
    $script:FxMatchShift = $dx
}
function FX-PaintRows {
    # 고른 줄 강조를 막대와 같은 정보 파랑으로 — 본문 Paint-FnName 뒤에 덧칠한다
    foreach ($c in $matchPanel.Controls) {
        if ($c.Tag -is [hashtable] -and $c.Tag.name) {
            if ($c.Tag.fn -eq $script:SelFn) {
                $c.BackColor = FX-Color "infoBg"
                $c.ForeColor = FX-Color "infoFg"
                $c.Font = $fontB
            } elseif ($c.Font.Bold) {
                $c.Font = $font
            }
        }
    }
}

# ---------------------------------------------------------------- 오른쪽 상세
function FX-Avail($kind) {
    # 그 기능에 보일 구획 — 대상은 지정 물체 탐지 계열만, 간단 보기면 근거 · 모델·슬롯은 없다
    $a = @("overview")
    if ($kind -eq "targeted") { $a += "targets" }
    if (-not $script:FxSimple) { $a += @("evidence", "model") }
    $a += "place"
    return $a
}
function FX-PaintBar($avail, $sec) {
    $x = 0
    foreach ($k in $FxSections) {
        $bt = $script:FxBtn[$k]
        $bt.Text = L ("fx_sec_" + $k)
        $show = ($avail -contains $k)                     # .Visible 을 읽지 않는다 — 다른 탭에 있으면 늘 false 다
        $bt.Visible = $show
        if (-not $show) { continue }
        $on = ($k -eq $sec)
        $bt.Font = $(if ($on) { $fontB } else { $font })
        $bt.BackColor = $(if ($on) { FX-Color "infoBg" } else { FX-Color "surface" })
        $bt.ForeColor = $(if ($on) { FX-Color "infoFg" } else { (FX-Color "text") })
        $bt.FlatAppearance.BorderColor = $(if ($on) { FX-Color "infoFg" } else { FX-Color "line" })
        $bt.Width = [Math]::Max(72, (FX-TextW $bt.Text $fontB) + 24)
        $bt.Left = $x
        $bt.Top = 0
        $x += $bt.Width - 1                                # 이웃 테두리를 겹쳐 한 줄 막대로
    }
    foreach ($k in $FxSections) { if ($k -eq $sec) { $script:FxBtn[$k].BringToFront() } }
}
function FX-Header($fn) {
    if ($null -eq $script:FxBadge) { return }
    if (-not $fn) { $script:FxBadge.Visible = $false; $script:FxSum.Text = ""; return }
    $st = FX-Status $fn
    $b = $script:FxBadge
    $b.Visible = $true
    $b.Text = [string]$st[0]
    $b.ForeColor = $st[1]
    $b.BackColor = $st[2]
    $b.Width = (FX-TextW $b.Text $font) + 16
    $b.Left = $detailTitle.Left + (FX-TextW $detailTitle.Text $fontB) + 8
    $modelTip.SetToolTip($b, [string]$st[3])
    $devs = @(Fn-Sources $fn)
    $script:FxSum.Text = $(if ($devs.Count) { (L "fx_on_srcs") -f $devs.Count, ($devs -join ", ") } else { L "fx_on_none" })
    $script:FxSum.ForeColor = $(if ($devs.Count) { FX-Color "dim" } else { FX-Color "warnFg" })
    $script:FxSum.Left = $b.Right + 10
    $script:FxSum.Width = [Math]::Max(60, $gDetail.ClientSize.Width - $script:FxSum.Left - 12)
    $modelTip.SetToolTip($script:FxSum, $script:FxSum.Text)
    $modelTip.SetToolTip($detailWhy, $detailWhy.Text)
}
function Hook-DetailSections($fn, $kind) {
    if (-not $script:FxReady -or $null -eq $infoPanel) { return }
    $script:FxFn = $fn
    $script:FxKind = $kind
    FX-Header $fn
    FX-Legend
    FX-PaintRows
    $avail = @(FX-Avail $kind)
    $sec = $(if ($avail -contains $script:FxSection) { $script:FxSection } else { "overview" })
    $script:FxSecNow = $sec
    FX-PaintBar $avail $sec
    $useTgt = ($kind -eq "targeted" -and ($sec -eq "targets" -or $sec -eq "evidence"))
    $wasB = $script:Building
    $script:Building = $true
    $infoPanel.SuspendLayout()
    $infoPanel.Controls.Clear()
    $script:FxGpuLbl = $null
    $script:FxUseTgt = $useTgt
    $tgtSection.Visible = $useTgt
    $infoPanel.Visible = -not $useTgt
    $tgtSection.Location = New-Object System.Drawing.Point(0, $detailBody.AutoScrollPosition.Y)
    $infoPanel.Location = New-Object System.Drawing.Point(0, $detailBody.AutoScrollPosition.Y)
    $y = 4
    if (-not $useTgt -and $fn) {
        switch ($sec) {
            "overview" { $y = FX-Overview $fn $kind $y }
            "evidence" { $y = FX-Evidence $fn $kind $y }
            "model"    { $y = FX-Model $fn $kind $y }
            "place"    { $y = FX-Place $fn $kind $y }
        }
    }
    $infoPanel.Height = $y + 8
    $infoPanel.ResumeLayout()
    $script:Building = $wasB
    FX-StackTarget
    # 재식별 범위 · 추적 입력 · 함께 쓰는 작업(부품 50) — 「개요」 · 「배치」 구획에서, $infoPanel 아래에
    $wd = $detailBody.Controls["wgDetail"]
    if ($null -ne $wd) {
        $wd.Visible = ($sec -eq "overview" -or $sec -eq "place")
        $script:WgDetailKind = $(if ($useTgt) { "targeted" } else { "info" })
        if (Get-Command WG-PlaceDetail -ErrorAction SilentlyContinue) { WG-PlaceDetail }
    }
}
function FX-Overview($fn, $kind, $y) {
    $st = FX-Status $fn
    $tone = switch (Fn-Rank $fn) { 0 { "ok" } 1 { "warn" } default { "err" } }
    $lines = @([string]$st[0], [string]$st[3])
    if ($kind -eq "unusable") {
        $lines = @([string]$st[0], (L "n_unusable"))
        $w = Fn-Why $fn
        if ($w) { $lines += ((L "h_why") + ": " + $w) }
        $e = $script:FnWhy[$fn]
        if ($null -ne $e -and $e.how) { $lines += ((L "h_how") + ": " + [string]$e.how) }
    } elseif ($kind -eq "contract") {
        $lines = @([string]$st[0], (L "n_contract"))
    }
    $y = FX-Callout $infoPanel $lines $tone $y
    if ($kind -eq "unusable" -and (Fn-Model $fn)) {
        $gb = FX-Button $infoPanel (L "b_get") 4 $y { Get-Model $this.Tag.opt }
        $gb.Tag = @{ opt = (Fn-Model $fn) }
        $modelTip.SetToolTip($gb, (L "t_get"))
        $y += 36
    }
    $devs = @(Fn-Sources $fn)
    if ($devs.Count) { $y = Info-Row (L "fx_h_sources") ($devs -join ", ") $y }
    else {
        $k = New-Label $infoPanel (L "fx_h_sources") 4 $y
        $k.ForeColor = (FX-Color "dim")
        [void](FX-Label $infoPanel (L "fx_on_none") 150 ($y - 3) ([Math]::Max(200, $infoPanel.ClientSize.Width - 158)) (FX-Color "warnFg"))
        $y += 26
    }
    $m = Fn-Model $fn
    if ($kind -eq "targeted") {
        $y = Info-Row (L "h_model") (Option-ModelsText "targeted") $y
        $y = Info-Row (L "fx_h_gpu") ("{0} MB" -f (Targeted-MB)) $y
        $tn = @(Checked-Targets)
        $k = New-Label $infoPanel (L "fx_h_targets") 4 $y
        $k.ForeColor = (FX-Color "dim")
        $tt = $(if ($tn.Count) { (L "fx_targets_n") -f $tn.Count, ($tn -join ", ") } else { L "fx_targets_none" })
        $tw = [Math]::Min((FX-TextW $tt $font) + 4, [Math]::Max(120, $infoPanel.ClientSize.Width - 158 - 120))
        $tl = FX-Label $infoPanel $tt 150 ($y - 3) $tw $(if ($tn.Count) { $null } else { FX-Color "dim" })
        [void](FX-Link $infoPanel (L "fx_go_targets") ($tl.Right + 6) $y "targets")
        $y += 28
    } elseif ($m) {
        $shown = $(if (Option-Domain $m) { Option-ModelsText $m } else { [string]$ModelShown[$m] })
        if (-not $shown) { $shown = $m }
        $y = Info-Row (L "h_model") $shown $y
        $info = $(if ($null -ne $script:ModelInfo) { $script:ModelInfo.$m } else { $null })
        if ($null -ne $info -and $null -ne $info.p90_ms) { $y = Info-Row (L "h_p90") ((L "n_p90") -f [int]$info.p90_ms.m) $y }
        $mb = [int]$cat.gpu_mb_option.$m
        if ($mb -gt 0) { $y = Info-Row (L "fx_h_gpu") ("{0} MB" -f $mb) $y }
    } elseif ($kind -eq "plain") {
        $y = Info-Para (L "n_nomodel_fn") $y
    }
    $y = Info-Row (L "h_stages") (@(Fn-Stages $fn) -join "`n") $y
    if ($kind -eq "model" -or $kind -eq "domain") {
        $y += 4
        $pb = FX-Button $infoPanel (L "b_preview") 4 $y { Show-Preview }
        if (-not $script:FxSimple) { [void](FX-Link $infoPanel (L "fx_go_model") ($pb.Right + 12) ($y + 6) "model") }
        $y += 36
    } elseif ($kind -eq "targeted" -and -not $script:FxSimple) {
        $y += 2
        $l = FX-Link $infoPanel (L "fx_go_evidence") 4 $y "evidence"
        [void](FX-Link $infoPanel (L "fx_go_model") ($l.Left + (FX-TextW $l.Text $font) + 16) $y "model")
        $y += 26
    }
    return $y
}
function FX-Evidence($fn, $kind, $y) {
    $m = Fn-Model $fn
    if (($kind -eq "model" -or $kind -eq "domain") -and $m) {
        $y = Info-Head (L "h_cue") $y
        $y = Draw-CueRows $infoPanel $m $false $y
        return ($y + 6)
    }
    return (FX-Empty (L "fx_empty_evidence") $y)
}
function FX-Model($fn, $kind, $y) {
    $slots = @(Fn-Slots $fn)
    if ($slots.Count -eq 0) {
        if ($kind -eq "unusable" -and (Fn-Model $fn)) {
            $y = FX-Empty (L "fx_empty_model_get") $y
            $gb = FX-Button $infoPanel (L "b_get") 4 $y { Get-Model $this.Tag.opt }
            $gb.Tag = @{ opt = (Fn-Model $fn) }
            return ($y + 36)
        }
        return (FX-Empty (L "fx_empty_model") $y)
    }
    $y = Info-Head (L "h_model") $y
    if ($kind -eq "targeted") { $y = FX-Empty (L "fx_slot_hint") ($y - 2) }
    $y = Draw-Slots $infoPanel $slots $y ($kind -ne "unusable")
    if ($kind -eq "targeted") {
        $script:FxGpuLbl = New-Label $infoPanel ((L "n_gpu_targeted") -f (Targeted-MB)) 4 ($y + 2)
        $script:FxGpuLbl.ForeColor = FX-Color "dim"
        $y += 30
    } else {
        $m = Fn-Model $fn
        $info = $(if ($null -ne $script:ModelInfo) { $script:ModelInfo.$m } else { $null })
        if ($null -ne $info -and $null -ne $info.p90_ms) { $y = Info-Row (L "h_p90") ((L "n_p90") -f [int]$info.p90_ms.m) $y }
        if ($kind -eq "model" -or $kind -eq "domain") {
            $y += 4
            [void](FX-Button $infoPanel (L "b_preview") 4 $y { Show-Preview })
            $y += 36
        }
    }
    return $y
}
function FX-StackTarget {
    # 지정 물체 탐지 칸($tgtSection)을 구획에 맞게 — 대상: 대상 표 · 대상 추가 · 거리 / 근거: 근거 표만 (본문 Layout-Target 뒤)
    $tCtl = @($tgtHead, $cuePanel, $addLbl, $directBox, $directAdd, $distOn)
    $eCtl = @($cueHead, $cueTable)
    $sec = $script:FxSecNow
    if (-not $script:FxReady -or $script:FxKind -ne "targeted" -or @("targets", "evidence") -notcontains $sec) {
        foreach ($c in ($tCtl + $eCtl)) { $c.Visible = $true }
        $script:FxStack = "all"
        # 숨긴 칸은 위로 비켜 둔다 — 아래 칸(부품 50 의 재식별 범위 …)이 그 자리를 피해 내려가지 않게
        if ($script:FxReady -and -not $script:FxUseTgt) { $tgtSection.Top = -$tgtSection.Height - 10 }
        return
    }
    if ($sec -eq "targets") {
        foreach ($c in $tCtl) { $c.Visible = $true }
        foreach ($c in $eCtl) { $c.Visible = $false }
        $tgtSection.Height = [Math]::Max($distOn.Bottom, $directAdd.Bottom) + 12
    } else {
        foreach ($c in $tCtl) { $c.Visible = $false }
        foreach ($c in $eCtl) { $c.Visible = $true }
        $y = 0
        if ($tgtNote.Text) { $tgtNote.Top = 0; $y = $tgtNote.Height + 6 }
        $cueHead.Top = $y; $y += 24
        $cueTable.Top = $y; $y += $cueTable.Height
        $tgtSection.Height = $y + 8
    }
    $script:FxStack = $sec
}
function Hook-TargetLayout {
    FX-StackTarget
    # 모델·슬롯 구획의 근거 모델 합 — 슬롯을 고르면 근거 표가 다시 그려지며 여기로 온다
    if ($null -ne $script:FxGpuLbl -and -not $script:FxGpuLbl.IsDisposed) {
        $script:FxGpuLbl.Text = (L "n_gpu_targeted") -f (Targeted-MB)
    }
}

# ---------------------------------------------------------------- 배치 구획
function Hook-PlanShown($p) {
    if ($null -eq $p -or $null -eq $p.gpu_units) { return }
    $script:FxPlan = $p
    $script:FxPlanAt = Get-Date
    $script:FxPlanKey = (Functions-Args)
    if ($script:FxReady -and $script:FxSecNow -eq "place") { Build-Detail }
}
function FX-Models($fn) {
    # 그 기능이 GPU 에 올리는 모델 이름들 — 배치표의 gpu_units.models 와 맞춰 본다
    $m = Fn-Model $fn
    $out = @()
    if ($m) { $out += $m }
    return $out
}
function FX-StageText($task, $fn) {
    # 배치표의 작업 이름(object_detect.device@pi13) → 「기기 1차 거르기 (pi13)」 — 단계 이름은 places 의 units 에서
    $rest = $task.Substring([Math]::Min($task.Length, $fn.Length + 1))
    $stage, $src = $rest, ""
    if ($rest -like "*@*") { $stage = $rest.Split("@")[0]; $src = $rest.Substring($rest.IndexOf("@") + 1) }
    $u = @(@($script:FnUnits) | Where-Object { $_ -and ($_.unit -eq $task -or ($_.function -eq $fn -and $_.stage -eq $stage)) } | Select-Object -First 1)
    $t = $(if ($u.Count) { Unit-Role $u[0] } elseif ($stage) { $stage } else { $task })
    if ($src) { $t += " (" + $src + ")" }
    return $t
}
function FX-PlaceRows($rows, $y) {
    # [단계 | 노드] 두 칸 표 — 노드 칸은 흐리지 않게
    $w = $infoPanel.ClientSize.Width
    $c1 = [Math]::Max(160, [int](($w - 16) * 0.55))
    [void](FX-Label $infoPanel (L "fx_place_unit") 4 $y $c1 (FX-Color "dim"))
    [void](FX-Label $infoPanel (L "fx_place_node") ($c1 + 12) $y ($w - $c1 - 20) (FX-Color "dim"))
    $ln = New-Object System.Windows.Forms.Label
    $ln.AutoSize = $false; $ln.BackColor = FX-Color "line"
    $ln.Location = New-Object System.Drawing.Point(4, ($y + 23)); $ln.Size = New-Object System.Drawing.Size(($w - 12), 1)
    $ln.Anchor = "Top, Left, Right"
    $infoPanel.Controls.Add($ln)
    $y += 28
    foreach ($r in $rows) {
        [void](FX-Label $infoPanel $r[0] 4 $y $c1)
        $nl = FX-Label $infoPanel $r[1] ($c1 + 12) $y ($w - $c1 - 20) $r[2]
        $nl.Tag = @{ fxPlace = $true }
        $y += 24
    }
    return ($y + 6)
}
function FX-Place($fn, $kind, $y) {
    $p = $script:FxPlan
    $rows = @()
    if ($null -ne $p) {
        $y = Info-Head ((L "fx_place_plan") -f $script:FxPlanAt.ToString("HH:mm")) $y
        if ($script:FxPlanKey -ne (Functions-Args)) {
            $l = FX-Label $infoPanel (L "fx_place_stale") 4 ($y - 2) ($infoPanel.ClientSize.Width - 12) (FX-Color "warnFg")
            $y += 24
        }
        $v = $null
        if ($null -ne $p.functions -and $null -ne $p.functions.PSObject.Properties[$fn]) { $v = $p.functions.$fn }
        $mine = @(@($p.cpu_units) | Where-Object { $_ -and ([string]$_.task -eq $fn -or ([string]$_.task).StartsWith($fn + ".")) })
        foreach ($u in $mine) { $rows += , @((FX-StageText ([string]$u.task) $fn), (Short-Of ([string]$u.node)), $null) }
        $srcs = @(Fn-Sources $fn)
        $ms = @(FX-Models $fn)
        foreach ($u in @($p.gpu_units)) {
            if (-not $u) { continue }
            $um = @($u.models); $us = @($u.sources)
            if (@($um | Where-Object { $ms -contains $_ }).Count -eq 0) { continue }
            $hit = @($us | Where-Object { $srcs -contains $_ })
            if ($srcs.Count -and $hit.Count -eq 0) { continue }
            $ok = ($null -eq $u.admit -or $u.admit.ok)
            $rows += , @(((L "fx_gpu_row") -f ($um -join "+"), ($(if ($hit.Count) { $hit } else { $us }) -join ", ")),
                         ((Short-Of ([string]$u.node)) + $(if ($ok) { "" } else { "  ✕ " + [string]$u.admit.why })),
                         $(if ($ok) { $null } else { FX-Color "errFg" }))
        }
        $bad = @()
        foreach ($sec2 in @("refused", "degraded", "waiting")) {
            foreach ($it in @($p.$sec2)) {
                if (-not $it) { continue }
                $item = [string]$it.item
                if ($item -like ("*" + $fn + "*") -or [string]$it.function -eq $fn) { $bad += , @($sec2, $item, [string]$it.reason) }
            }
        }
        if ($null -ne $v) {
            $vd = [string]$v.verdict
            $lines = $(switch ($vd) {
                "rejected" { @(((L "fx_v_rejected") -f $v.reason)) }
                "degraded" { @(((L "fx_v_degraded") -f $v.reason)) }
                default { @((L "fx_v_placed")) }
            })
            $tone = $(switch ($vd) { "rejected" { "err" } "degraded" { "warn" } default { "ok" } })
            $y = FX-Callout $infoPanel $lines $tone $y
        }
        if ($rows.Count) { $y = FX-PlaceRows $rows $y }
        foreach ($bb in $bad) {
            $tone = $(if ($bb[0] -eq "refused") { "errFg" } elseif ($bb[0] -eq "degraded") { "warnFg" } else { "dim" })
            $g = $(if ($bb[0] -eq "refused") { "✕" } elseif ($bb[0] -eq "degraded") { "!" } else { "…" })
            $t = "{0} {1} — {2}" -f $g, $bb[1], $bb[2]
            $h = Wrap-H $t ($infoPanel.ClientSize.Width - 12)
            $l = New-Label $infoPanel $t 4 $y
            $l.AutoSize = $false; $l.ForeColor = FX-Color $tone
            $l.Size = New-Object System.Drawing.Size(($infoPanel.ClientSize.Width - 12), $h)
            $y += $h + 2
        }
        if ($rows.Count -eq 0 -and $null -eq $v -and $bad.Count -eq 0) { $y = FX-Empty (L "fx_place_none") $y }
    } else {
        $auto = @(@($(if ($null -ne $script:Places) { $script:Places.units } else { @() })) |
                  Where-Object { $_ -and $_.function -eq $fn -and ($_.auto_node -or $_.auto_why) })
        if ($auto.Count) {
            $y = Info-Head (L "fx_place_auto") $y
            foreach ($u in $auto) {
                $st = Unit-Role $u
                if ($u.source) { $st += " (" + $u.source + ")" }
                $rows += , @($st, $(if ($u.auto_node) { Short-Of ([string]$u.auto_node) } else { "✕ " + [string]$u.auto_why }),
                             $(if ($u.auto_node) { $null } else { FX-Color "errFg" }))
            }
            $y = FX-PlaceRows $rows $y
        } else {
            $y = FX-Empty (L "fx_place_empty") $y
        }
    }
    $y += 2
    $pb = FX-Button $infoPanel (L "b_plan") 4 $y { FX-RunPlan $this }
    $pb.Name = "fxPlanBtn"
    $pb.Enabled = $visOn.Checked
    $y += 40
    return $y
}
function FX-RunPlan($btn) {
    # 배치 미리보기 — 본문 Show-Plan 그대로(배치 탭에도 그린다). 잴 수 없는 일이라 「진행 중…」 만 보인다
    $old = $btn.Text
    $btn.Text = (L "fx_running")
    $btn.Enabled = $false
    [System.Windows.Forms.Application]::DoEvents()
    try { Show-Plan } finally {
        if (-not $btn.IsDisposed) { $btn.Text = $old; $btn.Enabled = $true }
    }
    Build-Detail
}

# ---------------------------------------------------------------- 자체 시험
function PartTest-Functions {
    $r = [ordered]@{}
    $keep = @{ fnSrc = $script:FnSrc.Clone(); fnModel = $script:FnModel.Clone(); cuePick = $script:CuePick.Clone()
               cueOff = @($script:CueOff); sel = $script:SelFn; vis = $visOn.Checked; sec = $script:FxSection
               simple = $script:FxSimple; plan = $script:FxPlan; planAt = $script:FxPlanAt; planKey = $script:FxPlanKey
               more = $script:MoreOpen; checks = @{} }
    foreach ($k in $srcChecks.Keys) { $keep.checks[$k] = $srcChecks[$k].Checked }
    $script:FxNoSave = $true
    $shot = [bool]$env:DS_LAUNCHER_TESTSHOT
    $snap = {
        param($name)
        if (-not $shot) { return }
        [System.Windows.Forms.Application]::DoEvents()
        Save-Shot $name
    }
    try {
        if ($shot) {
            $form.StartPosition = "Manual"
            $form.Location = New-Object System.Drawing.Point(-20000, -20000)
            $form.Show()
            $tabs.SelectedIndex = 1
        }
        $two = @(@($Sources | Where-Object { $srcChecks[$_].Enabled }) | Select-Object -First 2)
        if ($two.Count -lt 2) { $two = @("pi12", "robot1") }
        foreach ($k in $srcChecks.Keys) { $srcChecks[$k].Checked = ($two -contains $k) }
        $visOn.Checked = $true
        $script:FnSrc = @{ targeted_detect = @($two); object_detect = @($two[0]) }
        $script:CueOff = @(); $script:CuePick = @{}
        foreach ($n in @("person", "chair")) { if ($script:TargetChecks[$n]) { $script:TargetChecks[$n].Checked = $true } }
        Build-Match; Build-CueTable; Build-CueBoxes
        $prof0 = (Build-Profile | ConvertTo-Json -Depth 8)
        # 구획 막대 — 지정 물체 탐지는 다섯, 물체 탐지에는 대상이 없다
        Select-Fn "targeted_detect"
        $r.sections_targeted = @(FX-Avail $script:FxKind) -join ","
        $r.badge = $script:FxBadge.Text
        $r.summary = $script:FxSum.Text
        $r.bar_inside = ($script:FxBar.Left + $script:FxBtn["place"].Right -le $gDetail.ClientSize.Width)
        # 개요 — 상태 상자 · 켠 소스 · 대상 링크
        FX-Go "overview"
        $r.overview_texts = @($infoPanel.Controls | ForEach-Object { if ($_ -is [System.Windows.Forms.Panel]) { @($_.Controls | ForEach-Object { $_.Text }) -join " / " } else { $_.Text } } | Where-Object { $_ }) -join " | "
        & $snap "fx_overview.png"
        # 대상 — 본문 대상 표가 그대로, 근거 표는 숨김
        FX-Go "targets"
        $r.targets_stack = $script:FxStack
        $r.targets_cut = ($tgtSection.Height -lt $cueHead.Top + 10)
        $r.targets_rows = @($cuePanel.Controls | Where-Object { $_.Tag -and $_.Tag.row } | ForEach-Object { $_.Tag.row }) -join ","
        & $snap "fx_targets.png"
        # 근거 — 근거 표가 맨 위로. 근거를 끄면 예전처럼 프로필 cue_setup 으로 간다(이벤트 그대로)
        FX-Go "evidence"
        $r.evidence_stack = $script:FxStack
        $r.evidence_top = $cueHead.Top
        $cb = @($cueTable.Controls | Where-Object { $_ -is [System.Windows.Forms.CheckBox] -and $_.Tag.key -eq "semantic" })[0]
        if ($cb) { $cb.Checked = $false }
        $r.evidence_cueoff = @($script:CueOff) -join ","
        $r.evidence_profile_off = @((Build-Profile).models.targeted.cue_setup.off) -join ","
        & $snap "fx_evidence.png"
        if ($cb) { $cb.Checked = $true }
        # 모델·슬롯 — 역할 슬롯 콤보(근거 모델). 고르면 CuePick · 근거 표 콤보 · GPU 합이 함께 바뀐다
        FX-Go "model"
        $combos = @($infoPanel.Controls | Where-Object { $_ -is [System.Windows.Forms.ComboBox] })
        $r.model_slots = @($combos | ForEach-Object { "{0}={1}" -f $_.Tag.slot.role, $_.Text }) -join " "
        $ovd = @($combos | Where-Object { $_.Tag.slot.role -eq "ovd" -and @($_.Tag.items).Count -gt 1 })[0]
        if ($ovd) {
            $before = $script:FxGpuLbl.Text
            $ovd.SelectedIndex = 1
            On-SlotPick $ovd
            $r.model_pick = "ovd=" + $script:CuePick["ovd"]
            $r.model_pick_cue_table = @($cueTable.Controls | Where-Object { $_ -is [System.Windows.Forms.ComboBox] -and $_.Tag.slot.role -eq "ovd" } | ForEach-Object { $_.Text }) -join ","
            $r.model_gpu_follows = ($script:FxGpuLbl.Text -ne $before)
            $r.model_profile_ovd = [string]((Build-Profile).models.targeted.cue_setup.models.ovd)
        }
        & $snap "fx_model.png"
        $script:CuePick = @{}; Build-CueTable
        # 배치 — 결과가 없으면 빈 상태, 미리보기 결과가 오면 이 기능의 단계 → 노드
        $script:FxPlan = $null
        $placesKeep = $script:Places; $script:Places = $null
        Select-Fn "object_detect"
        FX-Go "place"
        $r.place_empty = @($infoPanel.Controls | Where-Object { $_.Tag -is [hashtable] -and $_.Tag.fxEmpty } | ForEach-Object { $_.Text }) -join ""
        $script:Places = $placesKeep
        $r.place_button = [bool]($infoPanel.Controls["fxPlanBtn"])
        $fake = $script:PvFake
        if ($fake) {
            $script:FnSrc["object_detect"] = @("pi13")
            Hook-PlanShown (From-Json $fake)
            Build-Detail
            $r.place_rows = @($infoPanel.Controls | Where-Object { $_.Tag -is [hashtable] -and $_.Tag.fxPlace } | ForEach-Object { $_.Text }) -join " | "
            $r.place_all = @($infoPanel.Controls | ForEach-Object { if ($_ -is [System.Windows.Forms.Panel]) { @($_.Controls | ForEach-Object { $_.Text }) -join " / " } else { $_.Text } } | Where-Object { $_ }) -join " | "
            & $snap "fx_place.png"
            $script:FnSrc["object_detect"] = @($two[0])
            Build-Match
            $r.place_stale_shown = ((@($infoPanel.Controls | ForEach-Object { $_.Text }) -join "|") -like ("*" + (L "fx_place_stale") + "*"))
        }
        $script:FxPlan = $null
        # 왼쪽 표 — 줄마다 상태 점
        $script:MoreOpen = $true; Build-Match
        $dots = @($matchPanel.Controls | Where-Object { $_.Tag -is [hashtable] -and $_.Tag.fxDot })
        $r.dots = @($dots | ForEach-Object { "{0}{1}" -f $_.Text, $_.Tag.fxDot }) -join " "
        $r.dot_per_row = ($dots.Count -eq @($matchPanel.Controls | Where-Object { $_.Tag -is [hashtable] -and $_.Tag.name }).Count)
        $script:MoreOpen = $false; Build-Match
        # 간단 보기 — 근거 · 모델·슬롯 구획이 빠지고, 왼쪽 표의 소스 칸이 모델 칸 자리로 당겨진다
        Select-Fn "targeted_detect"
        $srcX0 = @($matchPanel.Controls | Where-Object { $_ -is [System.Windows.Forms.CheckBox] -and $_.Tag -is [hashtable] -and $_.Tag.src } | ForEach-Object { $_.Left } | Sort-Object)[0]
        FX-Go "model"
        $script:FxSimpleChk.Checked = $true
        $r.simple_sections = @(FX-Avail $script:FxKind) -join ","
        $r.simple_section_now = $script:FxSecNow
        $srcX1 = @($matchPanel.Controls | Where-Object { $_ -is [System.Windows.Forms.CheckBox] -and $_.Tag -is [hashtable] -and $_.Tag.src } | ForEach-Object { $_.Left } | Sort-Object)[0]
        $r.simple_shift = "{0}->{1}" -f $srcX0, $srcX1
        & $snap "fx_simple.png"
        $script:FxSimpleChk.Checked = $false
        $r.simple_back = @(FX-Avail $script:FxKind) -join ","
        # 구획을 오가도 선택 · 프로필은 그대로 (구획은 보기만 바꾼다)
        foreach ($sx in $FxSections) { FX-Go $sx }
        $r.profile_same = ((Build-Profile | ConvertTo-Json -Depth 8) -eq $prof0)
        # 영어 — 구획 이름 · 배지
        if ($shot) {
            $langBox.SelectedIndex = 1; Apply-Language
            Select-Fn "targeted_detect"; FX-Go "overview"
            & $snap "fx_overview_en.png"
            FX-Go "targets"
            & $snap "fx_targets_en.png"
            $r.en_bar = @(FX-Avail $script:FxKind | ForEach-Object { $script:FxBtn[$_].Text }) -join ","
            $r.en_badge = $script:FxBadge.Text
            $langBox.SelectedIndex = 0; Apply-Language
        }
        $r.pass = ($r.sections_targeted -eq "overview,targets,evidence,model,place" -and $r.targets_stack -eq "targets" -and
                   $r.evidence_stack -eq "evidence" -and $r.evidence_cueoff -eq "semantic" -and $r.profile_same -and
                   $r.simple_sections -eq "overview,targets,place" -and $r.dot_per_row -and $r.place_button -and [bool]$r.place_empty)
    } finally {
        $script:FxNoSave = $false
        $script:FxSimple = $keep.simple
        if ($script:FxSimpleChk.Checked -ne $keep.simple) { $script:FxSimpleChk.Checked = $keep.simple }
        $script:FxSection = "overview"                     # 뒤의 시험(부품 50)이 사용자 구획에 기대지 않게 — 저장은 하지 않는다
        $script:FxPlan = $keep.plan; $script:FxPlanAt = $keep.planAt; $script:FxPlanKey = $keep.planKey
        $script:FnSrc = $keep.fnSrc; $script:FnModel = $keep.fnModel; $script:CuePick = $keep.cuePick
        $script:CueOff = $keep.cueOff; $script:SelFn = $keep.sel; $script:MoreOpen = $keep.more
        foreach ($k in $keep.checks.Keys) { $srcChecks[$k].Checked = $keep.checks[$k] }
        $visOn.Checked = $keep.vis
        Build-Match; Build-CueTable; Build-CueBoxes
        if ($shot) { $form.Hide() }
    }
    return $r
}
