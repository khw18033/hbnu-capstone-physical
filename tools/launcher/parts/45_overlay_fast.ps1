# 부품 45_overlay_fast — 오버레이 미리보기를 빠르게 (2026-11-30)
# 3단계 「오버레이」에서 체크를 바꾸면 0.3초 뒤 **저장된 결과로 다시 그린다** — 모델을 부르지 않는다.
#   stream_data/<소스>/<실행>/vision/<모델>/results.jsonl 의 한 줄 + 원본 장 → 지금 오버레이 설정으로 그림
#   (tools/preview_apply.py --rerender · 캐시 열쇠 = 결과 줄 해시 + 오버레이 설정 해시)
# 그림 위 배지가 무엇을 보고 있는지 말한다:
#   ● 저장된 결과 · 모델 호출 없음 (실행 #장)        — 파랑(정보)
#   ✓ 실제로 돌려 본 결과 · 모델 호출 1회 (…)        — 초록
#   ✕ 그리지 못했습니다                               — 빨강 (아래 줄에 까닭, 풍선말에 전체)
# 「실제로 돌려 보기」는 그 장에 고른 모델을 실제로 적재해 돌린다(대상 · 임계값 · 프롬프트를 바꾼 효과는 이 길로만 보인다).
# 진행률은 잴 수 없어 「진행 중」만 보인다 (가짜 % 없음).
#
# 상주 워커: tools/preview_apply.py --serve 를 오버레이 단계에 처음 들어올 때 한 번 띄운다 (줄마다 JSON 요청 · 답).
#   import 를 한 번만 내니 다시 그리기가 수십 ms 이고, 「실제로 돌려 보기」도 같은 모델은 두 번째부터 다시 적재하지 않는다.
#   워커가 없거나 죽으면 한 번씩 부르는 CLI(--rerender --json)로 같은 일을 한다 (30초 뒤 다시 띄워 본다). 창을 닫으면 끝낸다.
#
# 본문이 부르는 자리
#   Part-Hook "OverlayTab" @($tOver, $overPic, $overCap, $overPreview)  — 오버레이 탭을 만든 직후 (배지 · 빈 상태 · 버튼 · 진행 표시)
#   Part-Hook "OverShot"                                               — Run-OverShot 첫 줄. 다시 그리기를 보냈으면 $true
#   Part-Hook "OverShown" @($r)                                        — Show-Preview 가 모델을 돌려 그린 뒤 (배지를 「실제로 돌려 본 결과」로)
# 본문이 두는 것: $script:OverLastModel (Mark-Overlay) — 마지막에 고친 모델의 결과를 먼저 그린다

# ---- 색 — 부품 05_theme 의 공용 $script:Theme 토큰만 쓴다 (값은 그곳 한 곳)

$Str["ovf_cached"]   = @{ ko = "● 저장된 결과 · 모델 호출 없음 ({0} #{1})"; en = "● Saved result · no model call ({0} #{1})" }
$Str["ovf_real"]     = @{ ko = "✓ 실제로 돌려 본 결과 · 모델 호출 1회 ({0})"; en = "✓ Live run · 1 model call ({0})" }
$Str["ovf_loaded"]   = @{ ko = "적재 {0:n1}초"; en = "loaded in {0:n1} s" }
$Str["ovf_reused"]   = @{ ko = "적재한 모델 다시 씀"; en = "model already loaded" }
$Str["ovf_fail"]     = @{ ko = "✕ 그리지 못했습니다"; en = "✕ Could not draw" }
$Str["ovf_run"]      = @{ ko = "실제로 돌려 보기"; en = "Run the model" }
$Str["ovf_run_tip"]  = @{ ko = ("지금 보이는 장에 고른 모델을 실제로 적재해 돌립니다 (처음에는 몇 초).`n" +
                                "대상 · 임계값 · 프롬프트를 바꾼 효과는 이 길로만 보입니다 — 저장된 결과는 그대로이기 때문입니다.")
                         en = ("Loads the chosen models and runs them on the frame shown (a few seconds the first time).`n" +
                               "Changes to targets, thresholds or prompts show only here, since the saved results stay as they were.") }
$Str["ovf_busy"]     = @{ ko = "진행 중 — 모델 적재 · 추론"; en = "Working — loading and running" }
$Str["ovf_drawing"]  = @{ ko = "다시 그리는 중"; en = "Redrawing" }
# 빈 상태 글 — 한국어 Label 은 글자 단위로 줄을 바꿔 낱말이 갈라진다(「여 / 기에」). 줄은 여기서 직접 나눈다 (2026-11-30)
$Str["ovf_empty"]    = @{ ko = ("저장된 결과가 아직 없습니다.`n" +
                                "소스를 켜고 인지를 한 번 실행하면,`n그 결과로 여기에 바로 그립니다.")
                         en = ("No saved results yet.`n" +
                               "Turn on a source and run perception once;`nthe overlay is drawn here from those results.") }
$Str["ovf_idle"]     = @{ ko = ("아직 그리지 않았습니다.`n" +
                                "오버레이 체크를 바꾸거나 「오버레이 미리보기」를 누르면`n저장된 결과로 여기에 그립니다.")
                         en = ("Nothing drawn yet.`n" +
                               "Change an overlay option or press Overlay preview`nto draw it here from saved results.") }
$Str["ovf_sum"]      = @{ ko = "{0} 검출 {1} · 그린 것 {2} · {3} ms{4}"; en = "{0}: {1} found · {2} drawn · {3} ms{4}" }
$Str["ovf_hit"]      = @{ ko = " · 캐시"; en = " · cached" }
$Str["ovf_sum_tip"]  = @{ ko = "실행 {0}`n장 {1}`n결과 {2}`n그림 {3}"; en = "Run {0}`nFrame {1}`nResults {2}`nImage {3}" }
$Str["ovf_fallback"] = @{ ko = " (워커 없이)"; en = " (without the worker)" }

$script:Ovf = @{
    proc = $null; task = $null; busy = $null; next = @{}; seq = 0; retry = [DateTime]::MinValue
    frame = $null       # 마지막으로 그린 장 {run, frame, model, file} — 다음 다시 그리기가 같은 장을 쓴다
    forPath = $null     # 그때의 $script:PreviewPath (바뀌면 장을 다시 고른다)
    last = $null        # 마지막 답 @(요청, 답) — 한/영을 바꾸면 이것으로 글을 다시 쓴다
    ui = $null; stats = @()
}
$script:OvfOut = "/tmp/ds_preview_rr"
$script:OvfTimer = New-Object System.Windows.Forms.Timer
$script:OvfTimer.Interval = 40
$script:OvfTimer.Add_Tick({ Ovf-Tick })

# ---------------------------------------------------------------- 화면
function Hook-OverlayTab($tab, $pic, $cap, $pickBtn) {
    $pickBtn.Height = 28
    $run = New-Object System.Windows.Forms.Button
    $run.Location = New-Object System.Drawing.Point(($pickBtn.Right + 8), $pickBtn.Top)
    $run.Size = New-Object System.Drawing.Size($pickBtn.Width, 28)
    $run.Anchor = "Bottom, Left"
    [void](Reg $run "ovf_run")
    $run.Add_Click({ Ovf-RunReal })
    $tab.Controls.Add($run)
    $tip = New-Object System.Windows.Forms.ToolTip
    $tip.SetToolTip($run, (L "ovf_run_tip"))
    $bar = New-Object System.Windows.Forms.ProgressBar
    $bar.Style = "Marquee"
    $bar.MarqueeAnimationSpeed = 30
    $bar.Location = New-Object System.Drawing.Point(($run.Right + 8), ($run.Top + 6))
    $bar.Size = New-Object System.Drawing.Size(88, 16)
    $bar.Anchor = "Bottom, Left"
    $bar.Visible = $false
    $tab.Controls.Add($bar)
    $busy = New-Object System.Windows.Forms.Label
    $busy.AutoSize = $false
    $busy.AutoEllipsis = $true
    $busy.Location = New-Object System.Drawing.Point(($bar.Right + 6), ($run.Top + 5))
    $busy.Size = New-Object System.Drawing.Size([Math]::Max(60, $pic.Left - 14 - ($bar.Right + 6)), 20)
    $busy.Anchor = "Bottom, Left"
    $busy.ForeColor = $script:Theme.dim
    $tab.Controls.Add($busy)
    # 배지 — 그림 왼쪽 위. 무엇을 보고 있는지 (색 + 기호 + 글)
    $badge = New-Object System.Windows.Forms.Label
    $badge.AutoSize = $true
    $badge.Padding = New-Object System.Windows.Forms.Padding(6, 3, 6, 3)
    $badge.Location = New-Object System.Drawing.Point(8, 8)
    $badge.BorderStyle = "FixedSingle"
    $badge.Visible = $false
    $pic.Controls.Add($badge)
    # 빈 상태 — 무엇을 하면 채워지는지
    $empty = New-Object System.Windows.Forms.Label
    $empty.AutoSize = $false
    $empty.Dock = "Fill"
    $empty.TextAlign = "MiddleCenter"
    $empty.ForeColor = $script:Theme.dim
    $empty.BackColor = [System.Drawing.Color]::Transparent
    $empty.Padding = New-Object System.Windows.Forms.Padding(16)
    $empty.Text = (L "ovf_idle")          # 처음 — 아직 아무 답도 없을 때의 빈 상태 (그림이 오면 Ovf-Show 가 숨긴다)
    $empty.Visible = ($null -eq $pic.Image)
    $pic.Controls.Add($empty)
    # 본문의 다른 길(Set-OverShot)로 그림이 걸려도 처음 안내는 걷는다
    $pic.Add_Paint({ $u0 = $script:Ovf.ui
        if ($null -ne $this.Image -and $null -ne $u0 -and $u0.empty.Visible -and $u0.empty.Text -eq (L "ovf_idle")) { $u0.empty.Visible = $false } })
    $cap.AutoEllipsis = $true
    $script:Ovf.ui = @{ tab = $tab; pic = $pic; cap = $cap; run = $run; bar = $bar; busy = $busy; badge = $badge
                        empty = $empty; tip = $tip }
    # 처음 들어올 때 한 번 그린다(워커도 그때 띄운다 — 런처 시작을 늦추지 않게). 탭이 다시 보이면 한/영 글을 맞춘다
    $tab.Add_VisibleChanged({
        if (-not $this.Visible) { return }
        Ovf-Refresh
        if ($null -eq $script:Ovf.last -and $null -eq $script:Ovf.busy -and -not $script:Building) { Queue-OverShot }
    })
    $form.Add_FormClosed({ Ovf-Stop })
}
# ---- 체크 상자 격자 — 본문 Build-Overlay 는 줄마다 간격이 달랐다(92 · 130). 한 격자(칸 폭 104 = 8 × 13)에 다시 놓는다.
# 글이 칸보다 길면 두 칸 이상을 쓴다. 줄은 같은 종류(표시 글 · 덧그림)끼리, 넘치면 다음 줄(26)로
$OvfColW = 104
$OvfX0 = 12
function Ovf-Grid($g) {
    $rowsAt = @{}
    $boxes = @($g.Controls | Where-Object { $_ -is [System.Windows.Forms.CheckBox] -and $null -ne $_.Tag -and $_.Tag.kind -in @("label", "flag") })
    $y = 24
    foreach ($kind in @("label", "flag")) {
        $mine = @($boxes | Where-Object { $_.Tag.kind -eq $kind } | Sort-Object Top, Left)
        if ($mine.Count -eq 0) { continue }
        $col = 0
        $maxCol = [Math]::Max(1, [Math]::Floor(($g.Width - $OvfX0 - 8) / $OvfColW))
        foreach ($cb in $mine) {
            $w = $cb.GetPreferredSize([System.Drawing.Size]::Empty).Width
            $span = [Math]::Max(1, [int][Math]::Ceiling(($w + 4) / $OvfColW))
            if ($col -gt 0 -and $col + $span -gt $maxCol) { $col = 0; $y += 26 }
            $cb.Location = New-Object System.Drawing.Point(($OvfX0 + $col * $OvfColW), $y)
            $col += $span
        }
        $y += 30
    }
}
function Hook-OverlayBuilt($panel) {
    foreach ($g in @($panel.Controls | Where-Object { $_ -is [System.Windows.Forms.GroupBox] })) { Ovf-Grid $g }
}
function Ovf-Badge($text, $fg, $bg) {
    $u = $script:Ovf.ui
    if ($null -eq $u) { return }
    if (-not $text) { $u.badge.Visible = $false; return }
    $u.badge.Text = $text
    $u.badge.ForeColor = $fg
    $u.badge.BackColor = $bg
    $u.badge.Visible = $true
    $u.badge.BringToFront()
}
function Ovf-Caption($text, $tipText, $bad = $false) {
    $u = $script:Ovf.ui
    if ($null -eq $u) { return }
    $u.cap.Text = [string]$text
    $u.cap.ForeColor = $(if ($bad) { $script:Theme.err_fg } else { $script:Theme.text })
    $u.tip.SetToolTip($u.cap, $(if ($tipText) { [string]$tipText } else { [string]$text }))
}
function Ovf-Busy($req) {
    # 오래 걸리는 일(실제로 돌려 보기)만 진행 표시 — 다시 그리기는 0.3초를 넘길 때만 글 한 줄
    $u = $script:Ovf.ui
    if ($null -eq $u) { return }
    $real = ($null -ne $req -and $req.op -eq "preview")
    $u.bar.Visible = $real
    $u.run.Enabled = -not $real
    if ($real) { $u.busy.Text = (L "ovf_busy") }
    elseif ($null -eq $req) { $u.busy.Text = "" }
}
function Ovf-Fmt($req, $r) {
    # 답 → (배지 글, 앞 색, 바탕 색, 아래 줄, 풍선말). 한/영을 바꿀 때 다시 부른다
    $T = $script:Theme
    if ($null -eq $r -or -not $r.ok) {
        $why = $(if ($null -eq $r) { "" } else { [string]$r.why })
        return @((L "ovf_fail"), $T.err_fg, $T.err_bg, $why, $why)
    }
    $ms = $(if ($req.rt) { $req.rt } else { [int][double]$r.ms })
    $fb = $(if ($req.once) { L "ovf_fallback" } else { "" })
    if ($req.op -eq "rerender") {
        $hit = $(if ($r.cache -eq "hit") { L "ovf_hit" } else { "" })
        $line = (L "ovf_sum") -f $r.model, $r.n, $r.drawn, $ms, ($hit + $fb)
        $tipT = (L "ovf_sum_tip") -f $r.run, $r.frame, $r.results, $r.overlay
        return @(((L "ovf_cached") -f $r.run_name, $r.frame), $T.info_fg, $T.info_bg, $line, $tipT)
    }
    $sides = $r.sides.a
    $how = $(if (@($sides.shared_load).Count -gt 0 -and [int]$sides.load_ms -eq 0) { L "ovf_reused" }
             else { (L "ovf_loaded") -f ([double]$sides.load_ms / 1000) })
    return @(((L "ovf_real") -f $how), $T.ok_fg, $T.ok_bg, ([string]$r.summary + $fb), ([string]$r.summary + "`n" + [string]$r.overlay))
}
function Ovf-Refresh {
    # 마지막 답을 지금 언어로 다시 쓴다 (그림은 그대로)
    $u = $script:Ovf.ui
    if ($null -ne $u) { $u.tip.SetToolTip($u.run, (L "ovf_run_tip")) }
    $l = $script:Ovf.last
    if ($null -eq $l) {
        if ($null -ne $u -and $u.empty.Visible) { $u.empty.Text = (L "ovf_idle") }
        return
    }
    if ($l[1].empty) {
        $script:Ovf.ui.empty.Text = (L "ovf_empty")
        return
    }
    $f = Ovf-Fmt $l[0] $l[1]
    Ovf-Badge $f[0] $f[1] $f[2]
    Ovf-Caption $f[3] $f[4] ($null -eq $l[1] -or -not $l[1].ok)
}
function Ovf-Show($req, $r) {
    $u = $script:Ovf.ui
    $script:Ovf.last = @($req, $r)
    $script:Ovf.isEmpty = ($null -ne $r -and [bool]$r.empty)
    if ($null -ne $u) {
        Ovf-Busy $null
        $u.empty.Visible = $false
    }
    if ($null -ne $r -and $r.empty) {
        # 빈 상태 — 그림을 비우고 무엇을 하면 채워지는지
        if ($null -ne $u) {
            if ($null -ne $u.pic.Image) { $u.pic.Image.Dispose(); $u.pic.Image = $null }
            $u.empty.Text = (L "ovf_empty")
            $u.empty.Visible = $true
            Ovf-Badge "" $null $null
            Ovf-Caption "" ""
        }
        return
    }
    if ($null -ne $r -and $r.ok -and $r.overlay) {
        Set-OverShot ([string]$r.overlay) ([string]$r.summary)
        if ($req.op -eq "rerender") {
            $script:Ovf.frame = @{ run = [string]$r.run; frame = $r.frame; model = [string]$r.model; file = [string]$r.frame_file }
            $script:Ovf.forPath = $script:PreviewPath
        }
    }
    $f = Ovf-Fmt $req $r
    Ovf-Badge $f[0] $f[1] $f[2]
    Ovf-Caption $f[3] $f[4] ($null -eq $r -or -not $r.ok)
}
function Hook-OverShown($r) {
    # 본문의 「오버레이 미리보기」(그림 고르기 대화 상자 → 모델 적재)가 그린 그림 — 배지도 「실제로 돌려 본 결과」로
    Ovf-Show @{ op = "preview"; payload = @{}; rt = $null } $r
}

# ---------------------------------------------------------------- 요청
function Ovf-Models {
    # 마지막에 고친 모델 먼저, 그다음 고른 모델 — 검출 모델만 (깊이 지도는 저장하지 않아 다시 그릴 수 없다)
    $want = @()
    if ($script:OverLastModel) { $want += [string]$script:OverLastModel }
    $want += @(Chosen-Models)
    return @($want | Where-Object { @("yoloe", "river", "targeted") -contains $_ } | Select-Object -Unique)
}
function Hook-OverShot {
    # Run-OverShot 대신 — 저장된 결과로 다시 그리기를 보낸다 (모델 호출 없음)
    if (-not (Test-Path (Wsl-Win "/tools/preview_apply.py"))) { return $false }
    Write-PreviewProfile
    $pl = [ordered]@{ op = "rerender"; out = $script:OvfOut; profile = $PreviewWsl; model = @(Ovf-Models) }
    if ($script:PreviewPath) { $pl.run = (To-WslPath $script:PreviewPath) }
    else { $pl.sample = $true; $pl.sources = @((Current-Config).onAll) }   # 표본 장(README 그림) 먼저, 그 모델 결과가 없으면 고른 소스의 최근 결과
    $fr = $script:Ovf.frame
    if ($null -ne $fr -and $script:Ovf.forPath -eq $script:PreviewPath) {
        # 같은 장을 계속 쓴다 — 실행 중이면 결과가 늘어 「가장 많이 잡힌 장」이 바뀌어 그림이 튀지 않게
        $pl.run = $fr.run
        if (@($pl.model).Count -eq 0 -or @($pl.model)[0] -eq $fr.model) { $pl.frame = $fr.frame }
    }
    Ovf-Send @{ op = "rerender"; payload = $pl }
    if ($env:DS_LAUNCHER_SHOT -or $script:OvfSync) { Ovf-Wait 30 }
    return $true
}
function Ovf-RunReal {
    # 「실제로 돌려 보기」 — 지금 그림의 장(없으면 고른 그림)에 고른 모델을 적재해 돌린다
    $img = $null
    if ($null -ne $script:Ovf.frame -and $script:Ovf.frame.file) { $img = $script:Ovf.frame.file }
    elseif ($script:PreviewPath) { $img = (To-WslPath $script:PreviewPath) }
    if (-not $img) {
        $p = Pick-Image
        if (-not $p) { return }
        $img = (To-WslPath $p)
    }
    $ms = @(Chosen-Models)
    if ($ms.Count -eq 0) { $ms = @(Ovf-Models) }
    Write-PreviewProfile
    $pl = [ordered]@{ op = "preview"; image = $img; models = $ms; profile = $PreviewWsl; frames = 1; out = "/tmp/ds_preview_tab" }
    Ovf-Send @{ op = "preview"; payload = $pl }
}
function Ovf-Json($h) {
    # 요청은 ASCII 로만 보낸다 (한글 경로는 \uXXXX) — 창 쪽 파이프 인코딩에 기대지 않는다
    $j = ([pscustomobject]$h) | ConvertTo-Json -Compress -Depth 6
    return [regex]::Replace($j, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
}
function Ovf-Start {
    $o = $script:Ovf
    if ($null -ne $o.proc -and -not $o.proc.HasExited) { return $true }
    if ([DateTime]::Now -lt $o.retry) { return $false }
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = "wsl.exe"
        $psi.Arguments = ('-d {0} --cd "{1}" --exec {2} tools/preview_apply.py --serve --log /tmp/ds_preview_worker.log' -f
                          $Distro, $RepoDir, $PyWsl)
        $psi.UseShellExecute = $false
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.CreateNoWindow = $true
        $psi.StandardOutputEncoding = [System.Text.Encoding]::ASCII
        $o.proc = [System.Diagnostics.Process]::Start($psi)
        $o.task = $o.proc.StandardOutput.ReadLineAsync()
        $o.proc.StandardInput.WriteLine((Ovf-Json @{ id = 0; op = "ping"; warm = $true }))   # import 를 미리
        $o.proc.StandardInput.Flush()
        return $true
    } catch {
        $o.err = "start: " + $_.Exception.Message
        $o.proc = $null
        $o.retry = [DateTime]::Now.AddSeconds(30)
        return $false
    }
}
function Ovf-Stop {
    $o = $script:Ovf
    $p = $o.proc
    $o.proc = $null
    if ($null -eq $p) { return }
    try {
        if (-not $p.HasExited) {
            $p.StandardInput.WriteLine((Ovf-Json @{ id = -1; op = "quit" }))
            $p.StandardInput.Close()
            if (-not $p.WaitForExit(1500)) { $p.Kill() }
        }
    } catch { }
}
function Ovf-Send($req) {
    $o = $script:Ovf
    if ($null -ne $o.busy) {                                          # 하나씩 — 같은 종류는 마지막 것만 남긴다
        $o.next[$req.op] = $req
        if ($req.op -eq "preview") { Ovf-Busy $req }
        return
    }
    $o.seq++
    $req.payload.id = $o.seq
    $req.sw = [System.Diagnostics.Stopwatch]::StartNew()
    Ovf-Busy $req
    if (Ovf-Start) {
        try {
            $o.proc.StandardInput.WriteLine((Ovf-Json $req.payload))
            $o.proc.StandardInput.Flush()
            $o.busy = $req
            $script:OvfTimer.Start()
            return
        } catch { $o.err = "send: " + $_.Exception.Message; Ovf-Dead }
    }
    Ovf-Once $req
}
function Ovf-Once($req) {
    # 워커 없이 한 번 — 같은 도구를 CLI 로 (막히는 동안 창이 멈춘다: 워커가 없을 때만)
    $p = $req.payload
    $argv = @($PyWsl, "tools/preview_apply.py", "--json", "--profile", [string]$p.profile, "--out", [string]$p.out)
    if ($p.op -eq "rerender") {
        $argv += "--rerender"
        if ($p.run) { $argv += @("--run", [string]$p.run) }
        elseif (@($p.sources).Count) { $argv += @("--sources") + @($p.sources) }
        if ($p.sample) { $argv += "--sample" }
        if ($null -ne $p.frame) { $argv += @("--frame", [string]$p.frame) }
        if (@($p.model).Count) { $argv += @("--model") + @($p.model) }
    } else {
        $argv += @("--image", [string]$p.image, "--frames", "1", "--models") + @($p.models)
    }
    $r = From-Json (Invoke-Wsl $argv)
    $req.once = $true
    $req.rt = [int]$req.sw.ElapsedMilliseconds
    Ovf-Done $req $r
}
function Ovf-Dead($why = "") {
    $o = $script:Ovf
    if ($why) { $o.err = $why }
    try { if ($null -ne $o.proc -and -not $o.proc.HasExited) { $o.proc.Kill() } } catch { }
    $o.proc = $null
    $o.retry = [DateTime]::Now.AddSeconds(30)
    $req = $o.busy
    $o.busy = $null
    if ($null -ne $req) { Ovf-Once $req }
}
function Ovf-Done($req, $r) {
    $script:Ovf.stats += , @($req.op, $(if ($req.rt) { $req.rt } else { [int]$req.sw.ElapsedMilliseconds }),
                             $(if ($null -ne $r) { $r.cache } else { $null }), $(if ($null -ne $r) { $r.worker_ms } else { $null }))
    if ($script:Ovf.stats.Count -gt 20) { $script:Ovf.stats = @($script:Ovf.stats[-20..-1]) }
    Ovf-Show $req $r
    $o = $script:Ovf
    foreach ($k in @("preview", "rerender")) {
        if ($o.next.ContainsKey($k)) { $n = $o.next[$k]; $o.next.Remove($k); Ovf-Send $n; return }
    }
}
function Ovf-Tick {
    $o = $script:Ovf
    $req = $o.busy
    if ($null -eq $req) { $script:OvfTimer.Stop(); return }
    if ($req.op -eq "rerender" -and $req.sw.ElapsedMilliseconds -gt 300 -and $null -ne $o.ui) { $o.ui.busy.Text = (L "ovf_drawing") }
    if ($null -ne $o.task -and $o.task.IsCompleted) {
        $line = $null
        try { $line = $o.task.Result } catch { $line = $null; $o.err = "read: " + $_.Exception.Message }
        if ($null -eq $line) { Ovf-Dead "eof"; return }                    # 워커가 끝났다 (표준출력 닫힘)
        $o.task = $o.proc.StandardOutput.ReadLineAsync()
        $r = $null
        try { $r = $line | ConvertFrom-Json } catch { $r = $null }
        if ($null -eq $r -or $r.id -ne $req.payload.id) { return }     # hello · ping · 지난 요청의 답
        $o.busy = $null
        $req.rt = [int]$req.sw.ElapsedMilliseconds
        Ovf-Done $req $r
        return
    }
    $limit = $(if ($req.op -eq "preview") { 300000 } else { 20000 })
    if ($o.proc.HasExited) { Ovf-Dead ("exit " + $o.proc.ExitCode); return }
    if ($req.sw.ElapsedMilliseconds -gt $limit) { Ovf-Dead "timeout" }
}
function Ovf-Wait($sec) {
    # 화면 찍기 · 자체 시험 — 답이 올 때까지 (창은 계속 그린다)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while (($null -ne $script:Ovf.busy -or $script:Ovf.next.Count) -and $sw.Elapsed.TotalSeconds -lt $sec) {
        [System.Windows.Forms.Application]::DoEvents()
        Ovf-Tick
        Start-Sleep -Milliseconds 20
    }
}

# ---------------------------------------------------------------- 자체 시험
function PartTest-OverlayFast {
    # WSL 없이: 가짜 답으로 배지 · 아래 줄 · 빈 상태 · 실패를 그려 본다. 컨트롤이 탭 밖으로 나가지 않는지도.
    # DS_OVF_LIVE=1 이면 워커를 띄워 실제 왕복 시간을 잰다 (처음 · 설정 바꿈 · 같은 설정 = 캐시)
    $u = $script:Ovf.ui
    if ($null -eq $u) { return "탭 훅이 불리지 않음" }
    $res = [ordered]@{}
    $fake = '{"ok":true,"source":"cached","model":"yoloe","run":"/x/ep-001/20261130_125542","run_name":"20261130_125542",' +
            '"frame":695,"n":15,"drawn":5,"ms":12.0,"cache":"miss","overlay":"/nowhere.jpg","results":"/x/results.jsonl","summary":"s"}'
    $req = @{ op = "rerender"; payload = @{ id = 1 }; sw = [System.Diagnostics.Stopwatch]::StartNew(); rt = 41 }
    Ovf-Show $req ($fake | ConvertFrom-Json)
    $res.badge_cached = $u.badge.Text
    $res.badge_is_info = ($u.badge.ForeColor.ToArgb() -eq $script:Theme.info_fg.ToArgb())
    $res.caption = $u.cap.Text
    Ovf-Show $req ('{"ok":false,"why":"그 장(#9)의 결과가 없습니다"}' | ConvertFrom-Json)
    $res.badge_fail = $u.badge.Text
    $res.caption_fail = $u.cap.Text
    Ovf-Show $req ('{"ok":false,"empty":true,"why":"저장된 결과가 없습니다"}' | ConvertFrom-Json)
    $res.empty_shown = [bool]$script:Ovf.isEmpty
    if ($env:DS_LAUNCHER_TESTSHOT) {
        # 빈 상태 · 실제로 돌려 보는 중 — 탭을 그림으로 (창은 띄우지 않는다)
        $form.Show()
        $tabs.SelectedTab = $u.tab
        $shot = {
            param($name)
            [System.Windows.Forms.Application]::DoEvents()
            $bmp = New-Object System.Drawing.Bitmap $form.Width, $form.Height
            $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle 0, 0, $form.Width, $form.Height))
            $f = Join-Path $env:DS_LAUNCHER_TESTSHOT $name
            $bmp.Save($f, [System.Drawing.Imaging.ImageFormat]::Png)
            $bmp.Dispose()
            return $f
        }
        $u.empty.Visible = $true
        $res.shot_empty = & $shot "overlay_fast_empty.png"
        $u.empty.Visible = $false
        Ovf-Busy @{ op = "preview" }
        $u.bar.Visible = $true
        $res.shot_busy = & $shot "overlay_fast_busy.png"
        Ovf-Busy $null
        $form.Hide()
    }
    $res.empty_text = $u.empty.Text
    # 빈 상태 글이 줄마다 칸 폭 안에 든다 (Label 이 스스로 줄을 바꾸면 낱말이 갈라진다)
    $iw = [Math]::Max(200, $u.pic.Width) - $u.empty.Padding.Horizontal - 8
    $fits = $true
    foreach ($k in @("ovf_idle", "ovf_empty")) {
        foreach ($lng in @("ko", "en")) {
            foreach ($ln in ([string]$Str[$k][$lng] -split "`n")) {
                if ([System.Windows.Forms.TextRenderer]::MeasureText($ln, $u.empty.Font).Width -gt $iw) { $fits = $false; $res.empty_too_long = $ln }
            }
        }
    }
    $res.empty_lines_fit = $fits
    # 체크 상자 — 모두 같은 격자(12 + 104·k)에 놓였나
    if (Get-Command Build-Overlay -ErrorAction SilentlyContinue) {
        $xs = @(All-Ctls $overPanel | Where-Object { $_ -is [System.Windows.Forms.CheckBox] -and $null -ne $_.Tag -and $_.Tag.kind -in @("label", "flag") } | ForEach-Object { $_.Left })
        $res.grid_boxes = $xs.Count
        $res.grid_ok = (@($xs | Where-Object { (($_ - $OvfX0) % $OvfColW) -ne 0 }).Count -eq 0)
    }
    $res.badge_hidden_when_empty = (-not $u.badge.Visible)
    $preq = @{ op = "preview"; payload = @{ id = 2 }; sw = [System.Diagnostics.Stopwatch]::StartNew(); rt = 3100 }
    Ovf-Show $preq ('{"ok":true,"overlay":"/nowhere.jpg","summary":"yoloe 검출 7개, 61 ms, 1장","sides":{"a":{"load_ms":2900,"shared_load":[]}}}' | ConvertFrom-Json)
    $res.badge_real = $u.badge.Text
    Ovf-Show $preq ('{"ok":true,"overlay":"/nowhere.jpg","summary":"s","sides":{"a":{"load_ms":0,"shared_load":["yoloe"]}}}' | ConvertFrom-Json)
    $res.badge_reused = $u.badge.Text
    $res.button_heights = @($u.tab.Controls | Where-Object { $_ -is [System.Windows.Forms.Button] } | ForEach-Object { $_.Height } | Select-Object -Unique)
    # 새 컨트롤은 본문의 「오버레이 미리보기」 버튼과 같은 줄 · 같은 아래 끝, 그림(오른쪽 칸)과 겹치지 않는다
    $pick = @($u.tab.Controls | Where-Object { $_ -is [System.Windows.Forms.Button] -and $_ -ne $u.run })[0]
    $res.same_row = (@(@($u.run, $u.bar, $u.busy) | Where-Object { $_.Bottom -gt $pick.Bottom -or $_.Top -lt $pick.Top }).Count -eq 0)
    $res.no_overlap = ($u.busy.Right -le $u.pic.Left)
    $script:Ovf.last = $null
    if ($env:DS_OVF_LIVE) {
        $script:OvfSync = $true
        $keepPath = $script:PreviewPath
        if ($env:DS_SHOT_IMAGE) { $script:PreviewPath = $env:DS_SHOT_IMAGE }
        $live = @()
        $had = ($script:Overlay.ContainsKey("yoloe") -and $script:Overlay["yoloe"].ContainsKey("count"))
        $was = $(if ($had) { $script:Overlay["yoloe"]["count"] } else { $null })
        foreach ($i in 1..5) {
            # 1 = 처음(워커 띄움 · import) · 2 = 오버레이를 바꿈(새 설정) · 3 = 같은 설정(캐시) · 4 = 또 바꿈 · 5 = 되돌림(캐시)
            if ($i -eq 2 -or $i -eq 4 -or $i -eq 5) { Mark-Overlay "yoloe" "count" (-not [bool](Overlay-Value "yoloe" "count")) }
            Hook-OverShot | Out-Null
            $s = $script:Ovf.stats[-1]
            $l = $script:Ovf.last
            $live += ("{0} {1} ms (워커 {2} ms, {3}) {4}" -f $s[0], $s[1], $s[3], $s[2], $(if ($l -and -not $l[1].ok) { [string]$l[1].why } else { "" }))
        }
        $res.live = $live
        $res.live_badge = $u.badge.Text
        $res.live_caption = $u.cap.Text
        $res.live_err = $script:Ovf.err
        if ($had) { $script:Overlay["yoloe"]["count"] = $was } else { [void]$script:Overlay["yoloe"].Remove("count") }
        $script:OvfSync = $false
        $script:PreviewPath = $keepPath
        Ovf-Stop
    }
    return $res
}
