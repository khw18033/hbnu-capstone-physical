# 부품 80_tasks — 작업 센터 (2026-11-30). 몇 분 걸리는 일(모델 받기 · 클러스터 붙이기 · 미리보기 · 소스 시험 · 도커 빌드)을
# 따로 띄워 두고 런처를 닫아도 일은 계속된다. 다시 열면 같은 목록이 이어서 보인다.
#
# 화면 (탭 「작업」)
#   제목 → 요약 한 줄(실행 중 · 대기 · 끝남 · 실패) → 목록(상태 점 · 작업 · 시작 · 걸린 시간 · 진행) → 고른 작업의 로그 꼬리
#   단추: 「다시」 「취소」 「끝난 것 지우기」 (같은 크기, 높이 28). 창 위 오른쪽에 실행 중 배지 「● 작업 2」 (누르면 이 탭)
#   상태는 색만으로 말하지 않는다 — ● 실행 중 · … 대기 · ✓ 끝남 · ✕ 실패 · ! 취소됨
#   진행률은 백엔드가 아는 때만 % (그 밖에는 「진행 중」 — 가짜 % 를 만들지 않는다)
#
# 데이터 (백엔드 계약 — ds_resources/tasks.py)
#   python -m ds_resources.tasks list --json [--log <id> --log-tail N] [--out 파일]
#        → [{id, kind, title, title_en, status: queued|running|done|failed|cancelled, progress: null|0~1,
#            created, started, ended, rc, note, log_tail, (log)}]
#   python -m ds_resources.tasks start <kind> --args-b64 <base64 JSON> → {ok, id, title}
#   … cancel <id> · retry <id> · clear · wait <id>
#   읽기는 기다리지 않는다 — wsl.exe 를 숨겨 띄워 profile.json 옆 tasks_snapshot.json 에 쓰게 하고 다음 틱에 읽는다
#   (20_status 와 같은 길). 단추는 바로 답이 필요해 본문의 Invoke-Wsl 로 기다린다.
#
# 다른 부품이 쓰는 것 (공개)
#   Start-DsTask $kind $argsJson   → 작업 id (실패하면 $null, 까닭은 $script:TaskLastError). 시작하면 목록을 곧바로 다시 읽고,
#                                    숨긴 wsl.exe 로 「tasks wait <id>」 를 붙여 둔다 — 런처를 닫아도 WSL 이 작업 도중 잠들지 않게
#   Show-DsTasks [$id]             → 작업 탭으로 가서 그 작업을 고른다
#   (색 토큰은 부품 05_theme 의 $Theme — 이 부품은 만들지 않는다)
#
# 본문이 부르는 자리
#   Part-Hook "TasksPanel" @($부모)  작업 칸을 $부모(TabPage) 안에 꽉 채워 만들고, 배지 · 타이머도 여기서 만든다

# ---------------------------------------------------------------- 색 — 부품 05_theme 의 공용 $Theme 토큰만 쓴다 (값은 그곳 한 곳)

# ---------------------------------------------------------------- 화면 글
$Str["tasks_tab"]        = @{ ko = "작업"; en = "Tasks" }
$Str["tasks_title"]      = @{ ko = "작업 센터"; en = "Task center" }
$Str["tasks_badge"]      = @{ ko = "● 작업 {0}"; en = "● Tasks {0}" }
$Str["tasks_badge_tip"]  = @{ ko = "실행 중인 작업 {0}개 — 누르면 작업 탭으로"; en = "{0} task(s) running — click to open Tasks" }
$Str["tasks_col_state"]  = @{ ko = "상태"; en = "State" }
$Str["tasks_col_title"]  = @{ ko = "작업"; en = "Task" }
$Str["tasks_col_start"]  = @{ ko = "시작"; en = "Started" }
$Str["tasks_col_took"]   = @{ ko = "걸린 시간"; en = "Elapsed" }
$Str["tasks_col_prog"]   = @{ ko = "진행"; en = "Progress" }
$Str["tasks_queued"]     = @{ ko = "… 대기"; en = "… Queued" }
$Str["tasks_running"]    = @{ ko = "● 실행 중"; en = "● Running" }
$Str["tasks_done"]       = @{ ko = "✓ 끝남"; en = "✓ Done" }
$Str["tasks_failed"]     = @{ ko = "✕ 실패"; en = "✕ Failed" }
$Str["tasks_cancelled"]  = @{ ko = "! 취소됨"; en = "! Cancelled" }
$Str["tasks_lost"]       = @{ ko = "✕ 끊김"; en = "✕ Lost" }
$Str["tasks_inprog"]     = @{ ko = "진행 중"; en = "In progress" }
$Str["tasks_retry"]      = @{ ko = "다시"; en = "Retry" }
$Str["tasks_cancel"]     = @{ ko = "취소"; en = "Cancel" }
$Str["tasks_clear"]      = @{ ko = "끝난 것 지우기"; en = "Clear finished" }
$Str["tasks_retry_tip"]  = @{ ko = "같은 종류 · 같은 인자로 새로 시작"; en = "Start again with the same kind and arguments" }
$Str["tasks_cancel_tip"] = @{ ko = "이 작업과 그 자식 프로세스를 모두 끈다"; en = "Stop this task and all of its child processes" }
$Str["tasks_clear_tip"]  = @{ ko = "끝남 · 실패 · 취소됨 기록과 로그를 지운다 (도는 것은 남는다)"; en = "Remove done, failed and cancelled entries and their logs (running ones stay)" }
$Str["tasks_sum"]        = @{ ko = "실행 중 {0} · 대기 {1} · 끝남 {2} · 실패 {3}"; en = "Running {0} · Queued {1} · Done {2} · Failed {3}" }
$Str["tasks_sum_note"]   = @{ ko = "런처를 닫아도 작업은 계속됩니다"; en = "Tasks keep running when the launcher is closed" }
$Str["tasks_empty"]      = @{ ko = "아직 작업이 없습니다.`n모델 받기 · 소스 시험 · 도커 빌드처럼 오래 걸리는 일을 시작하면 여기에 보입니다.";
                              en = "No tasks yet.`nLong jobs such as fetching models, testing a source or building an image show up here." }
$Str["tasks_log"]        = @{ ko = "로그 · {0}"; en = "Log · {0}" }
$Str["tasks_log_none"]   = @{ ko = "로그 — 위에서 작업을 고르면 마지막 줄들이 2초마다 새로 보입니다"; en = "Log — pick a task above to follow its last lines (every 2 s)" }
$Str["tasks_log_empty"]  = @{ ko = "(아직 출력 없음)"; en = "(no output yet)" }
$Str["tasks_err_now"]    = @{ ko = "오류"; en = "Error" }
$Str["tasks_err_old"]    = @{ ko = "해결"; en = "Resolved" }
$Str["tasks_err_sum"]    = @{ ko = "● 지금 오류 {0}건:"; en = "● {0} current error(s):" }
$Str["tasks_err_tip"]    = @{ ko = "오류 (빨강: 지금, 회색: 해결)"; en = "Errors (red: now, grey: resolved)" }
$Str["tasks_rc"]         = @{ ko = "종료 코드 {0}"; en = "exit code {0}" }
$Str["tasks_unread"]     = @{ ko = "작업 목록을 못 읽음 — WSL · venv 를 확인하세요"; en = "Could not read the task list — check WSL and the venv" }
$Str["tasks_reading"]    = @{ ko = "목록을 읽는 중"; en = "Reading the list" }
$Str["tasks_fail_start"] = @{ ko = "작업을 시작하지 못했습니다"; en = "Could not start the task" }
$Str["tasks_s"]          = @{ ko = "{0}초"; en = "{0}s" }
$Str["tasks_ms"]         = @{ ko = "{0}분 {1:00}초"; en = "{0}m {1:00}s" }
$Str["tasks_hm"]         = @{ ko = "{0}시간 {1:00}분"; en = "{0}h {1:00}m" }

# ---------------------------------------------------------------- 상태
$script:TasksUi       = $null       # @{root; list; empty; title; summary; logHead; logBar; logBox; retry; cancel; clear; host; badge}
$script:TasksRows     = @()         # 마지막으로 읽은 목록
$script:TasksSel      = $null       # 고른 작업 id
$script:TasksTimer    = $null
$script:TasksProc     = $null       # 숨겨 띄운 list (끝나기를 기다리지 않는다)
$script:TasksProcAt   = $null
$script:TasksTicks    = 0
$script:TasksSeen     = [datetime]::MinValue
$script:TasksLang     = $null       # 마지막으로 그린 언어 — 바뀌면 글을 다시 쓴다
$script:TasksLangHook = $false
$script:TasksOk       = $true       # 마지막 읽기가 됐나
$script:TaskLastError = ""
$TasksCols = @(@("tasks_col_state", 112), @("tasks_col_title", 0), @("tasks_col_start", 118), @("tasks_col_took", 104), @("tasks_col_prog", 96))
# 스냅숏 파일은 profile.json 옆 (20_status 의 run_status.json 과 같은 자리 · 같은 거꾸로 만들기)
$TasksFileWsl = ($ProfileWsl -replace "[^/]*$", "") + "tasks_snapshot.json"
$TasksFile    = $(if ($TasksFileWsl -match "^/mnt/([a-zA-Z])/(.*)$") { $Matches[1].ToUpper() + ":\" + ($Matches[2] -replace "/", "\") }
                  else { "\\wsl.localhost\" + $Distro + ($TasksFileWsl -replace "/", "\") })
$TasksFastEvery = 2                  # 작업 탭을 보거나 도는 작업이 있을 때 — 2초마다
$TasksSlowEvery = 10                 # 그 밖에는 배지만 — 10초마다

# ---------------------------------------------------------------- 읽기
function Tasks-Parse($txt) {
    # 배열 JSON — 앞뒤에 로그 줄이 붙어도 첫 [ 부터 마지막 ] 까지. 못 읽으면 $null
    if (-not $txt) { return $null }
    $s = [string]$txt
    $i = $s.IndexOf("[")
    $j = $s.LastIndexOf("]")
    if ($i -lt 0 -or $j -le $i) { return $null }
    try { $p = ($s.Substring($i, $j - $i + 1) | ConvertFrom-Json) } catch { return $null }
    $rows = @()
    foreach ($o in $p) { if ($null -ne $o) { $rows += $o } }
    return , $rows
}
function Tasks-ListArgv([bool]$toFile) {
    $a = @($PyWsl, "-m", "ds_resources.tasks", "list", "--json")
    if ($script:TasksSel) { $a += @("--log", [string]$script:TasksSel, "--log-tail", "60") }
    if ($toFile) { $a += @("--out", $TasksFileWsl) }
    return $a
}
function Tasks-ReadNow {
    # 기다려 읽는다 (처음 · 단추 뒤) — 못 읽으면 $null. 그 전에 숨겨 띄운 것이 남긴(더 옛) 파일은 읽지 않게 표시해 둔다
    $rows = Tasks-Parse (Invoke-Wsl (Tasks-ListArgv $false))
    $script:TasksSeen = Get-Date
    return , $rows
}
function Tasks-Launch {
    if ($null -ne $script:TasksProc -and -not $script:TasksProc.HasExited) {
        if (((Get-Date) - $script:TasksProcAt).TotalSeconds -lt 15) { return }
        try { $script:TasksProc.Kill() } catch { }
    }
    $argv = (@("-d", $Distro, "--cd", "`"$RepoDir`"", "--exec") + @(Tasks-ListArgv $true | ForEach-Object { "`"$_`"" })) -join " "
    try {
        $script:TasksProc = Start-Process -FilePath "wsl.exe" -ArgumentList $argv -WindowStyle Hidden -PassThru
        $script:TasksProcAt = Get-Date
    } catch { $script:TasksProc = $null }
}
function Tasks-Collect {
    if (-not (Test-Path $TasksFile)) { return }
    $t = (Get-Item $TasksFile).LastWriteTime
    if ($t -le $script:TasksSeen) { return }
    $script:TasksSeen = $t
    try { $rows = Tasks-Parse ([System.IO.File]::ReadAllText($TasksFile, [System.Text.Encoding]::UTF8)) } catch { $rows = $null }
    if ($null -ne $rows) { Tasks-Render $rows }
}

# ---------------------------------------------------------------- 글 만들기
function Tasks-When($iso) {
    if (-not $iso) { return $null }
    try { return [DateTimeOffset]::Parse([string]$iso, [System.Globalization.CultureInfo]::InvariantCulture) } catch { return $null }
}
function Tasks-Span([double]$sec) {
    if ($sec -lt 0) { $sec = 0 }
    $s = [int][Math]::Floor($sec)
    if ($s -lt 60) { return ((L "tasks_s") -f $s) }
    if ($s -lt 3600) { return ((L "tasks_ms") -f [int][Math]::Floor($s / 60), ($s % 60)) }
    return ((L "tasks_hm") -f [int][Math]::Floor($s / 3600), [int][Math]::Floor(($s % 3600) / 60))
}
function Tasks-Took($x) {
    $a = Tasks-When $x.started
    if ($null -eq $a) { return "—" }
    $b = Tasks-When $x.ended
    if ($null -eq $b) { if ($x.status -in @("queued", "running")) { $b = [DateTimeOffset]::Now } else { return "—" } }
    return (Tasks-Span ($b - $a).TotalSeconds)
}
function Tasks-StartText($x) {
    $a = Tasks-When $(if ($x.started) { $x.started } else { $x.created })
    if ($null -eq $a) { return "—" }
    $l = $a.ToLocalTime()
    if ($l.Date -eq [DateTimeOffset]::Now.Date) { return $l.ToString("HH:mm:ss") }
    return $l.ToString("MM-dd HH:mm")
}
function Tasks-StateKey($x) {
    if ($x.status -eq "failed" -and $x.note -eq "lost") { return "tasks_lost" }
    switch ([string]$x.status) {
        "queued" { return "tasks_queued" } "running" { return "tasks_running" } "done" { return "tasks_done" }
        "failed" { return "tasks_failed" } "cancelled" { return "tasks_cancelled" }
    }
    return $null
}
function Tasks-StateText($x) { $k = Tasks-StateKey $x; if ($k) { return (L $k) }; return [string]$x.status }
function Tasks-StateColors($st) {
    # → @(글자색, 바탕색)
    switch ([string]$st) {
        "running"   { return @($Theme.info_fg, $Theme.info_bg) }
        "queued"    { return @($Theme.muted, $Theme.paper) }
        "done"      { return @($Theme.ok_fg, $Theme.ok_bg) }
        "failed"    { return @($Theme.err_fg, $Theme.err_bg) }
        "cancelled" { return @($Theme.warn_fg, $Theme.warn_bg) }
    }
    return @($Theme.text, $Theme.paper)
}
function Tasks-ProgText($x) {
    if ($x.status -in @("queued", "running")) {
        if ($null -ne $x.progress) { return ("{0:0}%" -f ([double]$x.progress * 100)) }
        return (L "tasks_inprog")
    }
    if ($x.status -eq "done") { return "100%" }
    if ($null -ne $x.rc -and $x.status -eq "failed") { return ((L "tasks_rc") -f $x.rc) }
    return "—"
}
function Tasks-Title($x) {
    if ($script:Lang -eq "en" -and $x.title_en) { return [string]$x.title_en }
    if ($x.title) { return [string]$x.title }
    return [string]$x.kind
}
function Tasks-Active { return @($script:TasksRows | Where-Object { $_.status -in @("queued", "running") }).Count }

# ---------------------------------------------------------------- 그리기
function Tasks-Texts {
    # 언어가 바뀌면: 탭 이름 · 열 머리 · 빈 상태 · 단추 풍선말 (단추 글은 Reg 가 바꾼다)
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    for ($i = 0; $i -lt $TasksCols.Count -and $i -lt $ui.list.Columns.Count; $i++) { $ui.list.Columns[$i].Text = (L $TasksCols[$i][0]) }
    if ($ui.host -is [System.Windows.Forms.TabPage]) { $ui.host.Text = (L "tasks_tab") }
    $ui.title.Text = (L "tasks_title")
    $ui.empty.Text = (L "tasks_empty")
    $ui.tip.SetToolTip($ui.retry, (L "tasks_retry_tip"))
    $ui.tip.SetToolTip($ui.cancel, (L "tasks_cancel_tip"))
    $ui.tip.SetToolTip($ui.clear, (L "tasks_clear_tip"))
    $script:TasksLang = $script:Lang
}
function Tasks-FitColumns {
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    $fixed = 0
    for ($i = 0; $i -lt $ui.list.Columns.Count; $i++) { if ($i -ne 1) { $fixed += $ui.list.Columns[$i].Width } }
    $ui.list.Columns[1].Width = [Math]::Max(160, $ui.list.ClientSize.Width - $fixed - 4)
}
function Tasks-Render($rows) {
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    if ($script:TasksLang -ne $script:Lang) { Tasks-Texts }
    if ($null -eq $rows) {
        $script:TasksOk = $false
        $ui.summary.Text = (L "tasks_unread")
        $ui.summary.ForeColor = $Theme.err_fg
        Tasks-Badge
        return
    }
    $script:TasksOk = $true
    $script:TasksRows = @($rows)
    $sel = $script:TasksSel
    if (-not $sel -or -not @($script:TasksRows | Where-Object { [string]$_.id -eq $sel }).Count) {
        # 고른 것이 없거나 지워졌으면 — 도는 것 중 맨 위, 없으면 맨 위 (아래 칸이 비어 있지 않게)
        $first = @($script:TasksRows | Where-Object { $_.status -in @("running", "queued") }) + @($script:TasksRows)
        $sel = $(if ($first.Count) { [string]$first[0].id } else { $null })
        $script:TasksSel = $sel
    }
    $top =$(if ($ui.list.TopItem) { $ui.list.TopItem.Index } else { 0 })
    $ui.list.BeginUpdate()
    $ui.list.Items.Clear()
    foreach ($x in $script:TasksRows) {
        $it = New-Object System.Windows.Forms.ListViewItem((Tasks-StateText $x))
        $it.UseItemStyleForSubItems = $false
        $it.Tag = [string]$x.id
        $c = Tasks-StateColors $x.status
        $it.ForeColor = $c[0]
        $it.BackColor = $c[1]
        [void]$it.SubItems.Add((Tasks-Title $x))
        [void]$it.SubItems.Add((Tasks-StartText $x))
        [void]$it.SubItems.Add((Tasks-Took $x))
        $pg = $it.SubItems.Add((Tasks-ProgText $x))
        if ($x.status -eq "failed") { $pg.ForeColor = $Theme.err_fg }
        elseif ($x.status -in @("queued", "running", "cancelled", "done")) { $pg.ForeColor = $Theme.muted }
        # 실행 창 로그의 오류 — 지금 오류는 빨강 「오류」, 지나간(해결된) 오류만 있으면 회색 「해결」 (2026-12-02)
        $est = $(if ($null -ne $x.PSObject.Properties["error_state"]) { [string]$x.error_state } else { "" })
        if ($est -eq "current") {
            $it.Text = $it.Text + " · " + (L "tasks_err_now")
            $it.ForeColor = $Theme.err_fg; $it.BackColor = $Theme.err_bg
            $it.SubItems[1].ForeColor = $Theme.err_fg
        } elseif ($est -eq "resolved") {
            $it.Text = $it.Text + " · " + (L "tasks_err_old")
        }
        $tail = [string]$x.log_tail
        $etip = ""
        if ($null -ne $x.PSObject.Properties["errors"] -and @($x.errors).Count) {
            $etip = "`n" + (L "tasks_err_tip") + "`n" + ((@($x.errors) | ForEach-Object {
                "[" + $(if ($_.state -eq "current") { L "tasks_err_now" } else { L "tasks_err_old" }) + "] " + [string]$_.text }) -join "`n")
        }
        $it.ToolTipText = (Tasks-Title $x) + $etip + $(if ($tail) { "`n" + $tail } else { "" })
        [void]$ui.list.Items.Add($it)
        if ($sel -and [string]$x.id -eq $sel) { $it.Selected = $true; $it.Focused = $true }
    }
    $ui.list.EndUpdate()
    if ($top -gt 0 -and $top -lt $ui.list.Items.Count) { try { $ui.list.TopItem = $ui.list.Items[$top] } catch { } }
    $n = $script:TasksRows.Count
    # 빈 상태 — 목록을 숨기고 안내를 앞에 (목록 위에 겹쳐만 두면 ListView 가 안내를 덮어 안 보였다, 2026-11-30 검토)
    $ui.empty.Visible = ($n -eq 0)
    $ui.list.Visible = ($n -gt 0)
    if ($n -eq 0) { $ui.empty.BringToFront() } else { $ui.list.BringToFront() }
    $cnt = @{}
    foreach ($s in @("running", "queued", "done", "failed")) { $cnt[$s] = @($script:TasksRows | Where-Object { $_.status -eq $s }).Count }
    if ($n -eq 0) {
        $ui.summary.Text = (L "tasks_sum_note")
    } else {
        $ui.summary.Text = ((L "tasks_sum") -f $cnt["running"], $cnt["queued"], $cnt["done"], $cnt["failed"]) + "   ·   " + (L "tasks_sum_note")
    }
    $ui.summary.ForeColor = $Theme.muted
    # 지금 오류 요약 — 실행 창 로그에서 찾은 것(기기 끊김 · 노드 빠짐 · 예외 …). 있으면 요약 줄을 빨강으로 (2026-12-02)
    $now = @()
    foreach ($x in $script:TasksRows) {
        if ($null -eq $x.PSObject.Properties["errors"]) { continue }
        foreach ($e in @($x.errors)) { if ($e.state -eq "current") { $now += ([string]$e.text -replace '^\[[^\]]*\]\s*', '' -replace '^\d\d:\d\d:\d\d\s+', '') } }
    }
    if ($now.Count) {
        $short = @($now | Select-Object -First 3 | ForEach-Object { if ($_.Length -gt 60) { $_.Substring(0, 60) + "…" } else { $_ } })
        $ui.summary.Text = ((L "tasks_err_sum") -f $now.Count) + "  " + ($short -join "  |  ")
        $ui.summary.ForeColor = $Theme.err_fg
        $ui.tip.SetToolTip($ui.summary, ($now -join "`n"))
    }
    $ui.clear.Enabled = (@($script:TasksRows | Where-Object { $_.status -in @("done", "failed", "cancelled") }).Count -gt 0)
    Tasks-ShowLog
    Tasks-Badge
}
function Tasks-Selected {
    if (-not $script:TasksSel) { return $null }
    return ($script:TasksRows | Where-Object { [string]$_.id -eq $script:TasksSel } | Select-Object -First 1)
}
function Tasks-ShowLog {
    # 아래 칸 — 고른 작업의 머리줄(제목 · 상태) · 진행 막대 · 로그 꼬리. 바뀐 때만 글을 바꾼다(읽던 자리를 흔들지 않게)
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    $x = Tasks-Selected
    if ($null -eq $x) {
        $ui.logHead.Text = (L "tasks_log_none")
        $ui.logHead.ForeColor = $Theme.muted
        $ui.logBar.Visible = $false
        if ($ui.logBox.Text) { $ui.logBox.Text = "" }
        $ui.retry.Enabled = $false
        $ui.cancel.Enabled = $false
        return
    }
    $ui.logHead.Text = ((L "tasks_log") -f (Tasks-Title $x)) + "   " + (Tasks-StateText $x)
    $ui.logHead.ForeColor = (Tasks-StateColors $x.status)[0]
    $ui.tip.SetToolTip($ui.logHead, (Tasks-Title $x) + "`n" + [string]$x.id)
    $active = ($x.status -in @("queued", "running"))
    $ui.cancel.Enabled = $active
    $ui.retry.Enabled = (-not $active)
    # 진행 막대 — 아는 % 면 그 값, 모르면 흐르는 막대(값을 지어내지 않는다), 끝났으면 숨긴다
    if ($active) {
        $ui.logBar.Visible = $true
        if ($null -ne $x.progress) {
            $ui.logBar.Style = "Continuous"
            $ui.logBar.Value = [int][Math]::Round([double]$x.progress * 100)
        } else {
            $ui.logBar.Style = "Marquee"
        }
    } else { $ui.logBar.Visible = $false }
    $log = $(if ($null -ne $x.PSObject.Properties["log"]) { [string]$x.log } else { [string]$x.log_tail })
    if (-not $log) { $log = (L "tasks_log_empty") }
    $log = ($log -replace "`r?`n", "`r`n")
    $marks = $(if ($null -ne $x.PSObject.Properties["log_marks"]) { @($x.log_marks) } else { @() })
    $key = $log + "|" + ((@($marks) | ForEach-Object { "{0}{1}" -f $_.line, $_.state }) -join ",")
    if ($script:TasksLogKey -ne $key) {
        $script:TasksLogKey = $key
        $ui.logBox.Text = $log
        foreach ($mk in $marks) {                       # 오류 줄 칠하기 — 지금 오류 빨강 굵게, 해결된 오류 회색
            $i = [int]$mk.line
            if ($i -lt 0 -or $i -ge $ui.logBox.Lines.Count) { continue }
            $st = $ui.logBox.GetFirstCharIndexFromLine($i)
            if ($st -lt 0) { continue }
            $ui.logBox.Select($st, $ui.logBox.Lines[$i].Length)
            if ($mk.state -eq "current") {
                $ui.logBox.SelectionColor = $Theme.err_fg
                $ui.logBox.SelectionFont = New-Object System.Drawing.Font("Consolas", 9, [System.Drawing.FontStyle]::Bold)
            } else {
                $ui.logBox.SelectionColor = [System.Drawing.Color]::Gray
            }
        }
        $ui.logBox.SelectionStart = $ui.logBox.TextLength
        $ui.logBox.SelectionLength = 0
        $ui.logBox.ScrollToCaret()
    }
}
function Tasks-TickTimes {
    # 1초마다 도는 작업의 「걸린 시간」 만 고친다 (다시 읽지 않고)
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    foreach ($it in $ui.list.Items) {
        $x = $script:TasksRows | Where-Object { [string]$_.id -eq [string]$it.Tag } | Select-Object -First 1
        if ($null -ne $x -and $x.status -eq "running") { $it.SubItems[3].Text = (Tasks-Took $x) }
    }
}

# ---------------------------------------------------------------- 배지 (창 위 오른쪽, 탭 줄 높이)
function Tasks-Badge {
    $ui = $script:TasksUi
    if ($null -eq $ui -or $null -eq $ui.badge) { return }
    $n = Tasks-Active
    $b = $ui.badge
    if ($ui.host -is [System.Windows.Forms.TabPage]) {
        $t = $(if ($n -gt 0) { "{0} {1}" -f (L "tasks_tab"), $n } else { (L "tasks_tab") })
        if ($ui.host.Text -ne $t) { $ui.host.Text = $t }
    }
    if ($n -le 0) { $b.Visible = $false; return }
    $b.Text = ((L "tasks_badge") -f $n)
    $ui.tip.SetToolTip($b, ((L "tasks_badge_tip") -f $n))
    $w = [System.Windows.Forms.TextRenderer]::MeasureText($b.Text, $b.Font).Width + 16
    $b.Size = New-Object System.Drawing.Size($w, 22)
    $b.Location = New-Object System.Drawing.Point(($tabs.Right - $w - 2), ($tabs.Top + 1))
    $b.Visible = $true
    $b.BringToFront()
}

# ---------------------------------------------------------------- 단추
function Tasks-Do([string[]]$cmd) {
    # 기다려 부른다 (취소는 프로세스 묶음이 꺼질 때까지 몇 초) — 끝나면 바로 다시 읽는다
    $form.Cursor = [System.Windows.Forms.Cursors]::WaitCursor
    try {
        $out = Invoke-Wsl (@($PyWsl, "-m", "ds_resources.tasks") + $cmd)
        Tasks-Render (Tasks-ReadNow)
    } finally { $form.Cursor = [System.Windows.Forms.Cursors]::Default }
    return (From-Json $out)
}
function Tasks-OnRetry {
    $x = Tasks-Selected
    if ($null -eq $x) { return }
    $r = Tasks-Do @("retry", [string]$x.id)
    if ($null -ne $r -and $r.ok -and $r.id) {
        Tasks-KeepAwake ([string]$r.id)
        $script:TasksSel = [string]$r.id
        Tasks-Render (Tasks-ReadNow)
    }
}
function Tasks-OnCancel {
    $x = Tasks-Selected
    if ($null -eq $x) { return }
    $script:TasksUi.cancel.Enabled = $false
    [void](Tasks-Do @("cancel", [string]$x.id))
}
function Tasks-OnClear {
    $x = Tasks-Selected
    if ($null -ne $x -and $x.status -in @("done", "failed", "cancelled")) { $script:TasksSel = $null }
    [void](Tasks-Do @("clear"))
}
function Tasks-KeepAwake([string]$id) {
    # 숨긴 wsl.exe 로 「tasks wait <id>」 — 런처를 닫아도 이 프로세스는 남아 WSL 을 깨워 둔다. 작업이 끝나면 함께 끝난다
    $argv = (@("-d", $Distro, "--cd", "`"$RepoDir`"", "--exec") + @(@($PyWsl, "-m", "ds_resources.tasks", "wait", $id) | ForEach-Object { "`"$_`"" })) -join " "
    try { [void](Start-Process -FilePath "wsl.exe" -ArgumentList $argv -WindowStyle Hidden -PassThru) } catch { }
}

# ---------------------------------------------------------------- 공개 — 다른 부품이 작업을 시작한다
function Start-DsTask([string]$kind, [string]$argsJson = "{}") {
    # → 작업 id (실패하면 $null · $script:TaskLastError 에 까닭). 인자 JSON 은 base64 로 넘긴다 (명령줄 따옴표 걱정 없이)
    $script:TaskLastError = ""
    if (-not $argsJson) { $argsJson = "{}" }
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($argsJson))
    $out = Invoke-Wsl @($PyWsl, "-m", "ds_resources.tasks", "start", $kind, "--args-b64", $b64)
    $r = From-Json $out
    if ($null -eq $r -or -not $r.ok -or -not $r.id) {
        $script:TaskLastError = $(if ($null -ne $r -and $r.error) { [string]$r.error } else { (L "tasks_fail_start") + ": " + [string]$out })
        return $null
    }
    $id = [string]$r.id
    Tasks-KeepAwake $id
    if ($null -ne $script:TasksUi) {
        $script:TasksSel = $id
        Tasks-Render (Tasks-ReadNow)
    }
    return $id
}
function Show-DsTasks([string]$id = "") {
    $ui = $script:TasksUi
    if ($null -eq $ui) { return }
    if ($id) { $script:TasksSel = $id }
    if ($ui.host -is [System.Windows.Forms.TabPage] -and $tabs.TabPages.Contains($ui.host)) { $tabs.SelectedTab = $ui.host }
    Tasks-Render (Tasks-ReadNow)
}

# ---------------------------------------------------------------- 칸 만들기
function New-TasksButton($key, $w) {
    $b = Reg (New-Object System.Windows.Forms.Button) $key
    $b.Size = New-Object System.Drawing.Size($w, 28)
    $b.Margin = New-Object System.Windows.Forms.Padding(8, 0, 0, 0)
    $b.Enabled = $false
    return $b
}
function Hook-TasksPanel($parent, [bool]$readNow = $true) {
    # $parent 안을 꽉 채운다: 위 = 제목 · 요약 · 단추 / 가운데 = 목록 (빈 상태 한 줄) / 아래 = 고른 작업의 로그
    $tip = New-Object System.Windows.Forms.ToolTip
    $root = New-Object System.Windows.Forms.Panel
    $root.Dock = "Fill"
    $root.Padding = New-Object System.Windows.Forms.Padding(8, 8, 8, 8)

    # 위 — 제목(굵게 10) · 요약 한 줄(흐림) · 오른쪽 단추 셋(같은 크기 · 높이 28)
    $head = New-Object System.Windows.Forms.Panel
    $head.Dock = "Top"
    $head.Height = 52
    $title = New-Object System.Windows.Forms.Label
    $title.AutoSize = $true
    $title.Font = New-Object System.Drawing.Font($form.Font.FontFamily, 10, [System.Drawing.FontStyle]::Bold)
    $title.Location = New-Object System.Drawing.Point(0, 2)
    $head.Controls.Add($title)
    $summary = New-Object System.Windows.Forms.Label
    $summary.AutoSize = $false
    $summary.AutoEllipsis = $true
    $summary.ForeColor = $Theme.muted
    $summary.Location = New-Object System.Drawing.Point(0, 26)
    $summary.Size = New-Object System.Drawing.Size(600, 20)
    $summary.Anchor = "Top, Left, Right"
    $summary.Text = (L "tasks_reading")
    $head.Controls.Add($summary)
    $btns = New-Object System.Windows.Forms.FlowLayoutPanel
    $btns.FlowDirection = "RightToLeft"
    $btns.WrapContents = $false
    $btns.Dock = "Right"
    $btns.Width = 3 * 136
    $btns.Padding = New-Object System.Windows.Forms.Padding(0, 12, 0, 0)
    $clear = New-TasksButton "tasks_clear" 128
    $cancel = New-TasksButton "tasks_cancel" 128
    $retry = New-TasksButton "tasks_retry" 128
    foreach ($b in @($clear, $cancel, $retry)) { [void]$btns.Controls.Add($b) }
    $head.Controls.Add($btns)
    $summary.Width = [Math]::Max(200, $head.Width - $btns.Width - 8)

    # 가운데 · 아래 — 나눔 상자 (위: 목록 · 아래: 로그). 경계는 끌어 옮길 수 있다
    $split = New-Object System.Windows.Forms.SplitContainer
    $split.Dock = "Fill"
    $split.Orientation = "Horizontal"
    $split.SplitterWidth = 8
    $split.Panel1MinSize = 80
    $split.Panel2MinSize = 80

    $list = New-Object System.Windows.Forms.ListView
    $list.View = "Details"
    $list.FullRowSelect = $true
    $list.MultiSelect = $false
    $list.HideSelection = $false
    $list.HeaderStyle = "Nonclickable"
    $list.ShowItemToolTips = $true
    $list.BorderStyle = "FixedSingle"
    $list.Dock = "Fill"
    foreach ($c in $TasksCols) { [void]$list.Columns.Add((L $c[0]), $(if ($c[1] -gt 0) { $c[1] } else { 400 })) }
    $empty = New-Object System.Windows.Forms.Label
    $empty.AutoSize = $false
    $empty.Dock = "Fill"
    $empty.TextAlign = "MiddleCenter"
    $empty.ForeColor = $Theme.muted
    $empty.BackColor = $Theme.paper
    $empty.BorderStyle = "FixedSingle"
    $empty.Visible = $false
    $split.Panel1.Controls.Add($empty)
    $split.Panel1.Controls.Add($list)
    $empty.BringToFront()

    $logHead = New-Object System.Windows.Forms.Label
    $logHead.AutoSize = $false
    $logHead.AutoEllipsis = $true
    $logHead.Dock = "Top"
    $logHead.Height = 24
    $logHead.TextAlign = "MiddleLeft"
    $logBar = New-Object System.Windows.Forms.ProgressBar
    $logBar.Dock = "Top"
    $logBar.Height = 6
    $logBar.Minimum = 0
    $logBar.Maximum = 100
    $logBar.MarqueeAnimationSpeed = 40
    $logBar.Visible = $false
    $logBox = New-Object System.Windows.Forms.RichTextBox   # 오류 줄을 색으로 (지금 빨강, 해결 회색)
    $logBox.Multiline = $true
    $logBox.ReadOnly = $true
    $logBox.WordWrap = $false
    $logBox.ScrollBars = "Both"
    $logBox.BackColor = $Theme.paper
    $logBox.Font = New-Object System.Drawing.Font("Consolas", 9)
    $logBox.Dock = "Fill"
    $split.Panel2.Controls.Add($logBox)
    $split.Panel2.Controls.Add($logBar)
    $split.Panel2.Controls.Add($logHead)
    $logBox.BringToFront()

    $root.Controls.Add($split)
    $root.Controls.Add($head)
    $split.BringToFront()                 # 채우는 것은 마지막에 자리를 잡아야 위 줄을 덮지 않는다
    $parent.Controls.Add($root)
    try { $split.SplitterDistance = [Math]::Max(120, [int]($split.Height * 0.55)) } catch { }

    # 배지 — 창 위 오른쪽(탭 줄 높이). 실행 중인 것이 있을 때만 보인다
    $badge = $null
    if ($null -ne $form -and $null -ne $tabs -and $parent -is [System.Windows.Forms.TabPage] -and $tabs.TabPages.Contains($parent)) {
        $badge = New-Object System.Windows.Forms.Label
        $badge.AutoSize = $false
        $badge.TextAlign = "MiddleCenter"
        $badge.ForeColor = $Theme.info_fg
        $badge.BackColor = $Theme.info_bg
        $badge.BorderStyle = "FixedSingle"
        $badge.Font = New-Object System.Drawing.Font($form.Font.FontFamily, 9, [System.Drawing.FontStyle]::Bold)
        $badge.Cursor = [System.Windows.Forms.Cursors]::Hand
        $badge.Anchor = "Top, Right"
        $badge.Visible = $false
        $form.Controls.Add($badge)
        $badge.BringToFront()
        $badge.Add_Click({ Show-DsTasks })
        $tabs.Add_LocationChanged({ Tasks-Badge })
        # 창을 띄우기 전에는 탭 쪽이 탭 크기를 따라 고치지 않는다 — 시작 점검 배너가 탭을 줄이면 이 탭 안도 같이 줄인다
        $tabs.Add_SizeChanged({
            $ui = $script:TasksUi
            if ($null -ne $ui -and -not $tabs.IsHandleCreated -and $ui.host -is [System.Windows.Forms.TabPage]) {
                $ui.host.Size = New-Object System.Drawing.Size(($tabs.Width - 8), ($tabs.Height - 28))
            }
        })
        $parent.Size = New-Object System.Drawing.Size(($tabs.Width - 8), ($tabs.Height - 28))
        $tabs.Add_SelectedIndexChanged({ Tasks-OnTabShown })
    }

    $list.Add_SelectedIndexChanged({
        $ui = $script:TasksUi
        if ($ui.list.SelectedItems.Count -gt 0) { $script:TasksSel = [string]$ui.list.SelectedItems[0].Tag; Tasks-ShowLog; $script:TasksTicks = -1 }
    })
    $list.Add_Resize({ Tasks-FitColumns })
    $retry.Add_Click({ Tasks-OnRetry })
    $cancel.Add_Click({ Tasks-OnCancel })
    $clear.Add_Click({ Tasks-OnClear })

    $script:TasksUi = @{ root = $root; list = $list; empty = $empty; title = $title; summary = $summary; logHead = $logHead
                         logBar = $logBar; logBox = $logBox; retry = $retry; cancel = $cancel; clear = $clear; host = $parent
                         badge = $badge; tip = $tip; split = $split }
    Tasks-Texts
    Tasks-FitColumns
    Tasks-ShowLog
    if ($readNow) {
        # 다시 열면 이어서 보인다 — 처음 한 번은 기다려 읽는다. 맨 위 작업을 골랐으면 그 긴 로그까지 한 번 더
        Tasks-Render (Tasks-ReadNow)
        if ($script:TasksSel) { Tasks-Render (Tasks-ReadNow) }
    }

    if ($null -eq $script:TasksTimer -and $null -ne $badge) {
        $script:TasksTimer = New-Object System.Windows.Forms.Timer
        $script:TasksTimer.Interval = 1000
        $script:TasksTimer.Add_Tick({ Hook-TasksTick })
        $script:TasksTimer.Start()
    }
}
function Tasks-Visible {
    $ui = $script:TasksUi
    return ($null -ne $ui -and $ui.host -is [System.Windows.Forms.TabPage] -and $tabs.SelectedTab -eq $ui.host)
}
function Tasks-OnTabShown {
    # 작업 탭에 들어오면 — 글(언어) 을 맞추고 다음 틱에 바로 읽는다
    if (-not (Tasks-Visible)) { return }
    if ($script:TasksLang -ne $script:Lang) { Tasks-Render $script:TasksRows }
    $script:TasksTicks = -1
}
function Hook-TasksTick {
    # 1초마다: 숨겨 띄운 것이 남긴 파일을 읽는다 · 걸린 시간을 고친다 · 2초(보는 중 · 도는 것 있음) 또는 10초마다 새로 띄운다
    if ($null -eq $script:TasksUi) { return }
    if (-not $script:TasksLangHook -and $null -ne (Get-Variable -Name langBox -Scope Script -ErrorAction SilentlyContinue)) {
        $script:TasksLangHook = $true
        $langBox.Add_SelectedIndexChanged({ if ($null -ne $script:TasksUi) { Tasks-Render $script:TasksRows } })
    }
    Tasks-Collect
    Tasks-TickTimes
    $script:TasksTicks++
    $every = $(if ((Tasks-Visible) -or (Tasks-Active) -gt 0) { $TasksFastEvery } else { $TasksSlowEvery })
    if ($script:TasksTicks % $every -ne 0) { return }
    Tasks-Launch
}

# ---------------------------------------------------------------- 자체 시험
function PartTest-Tasks {
    # python 목록이 읽히는지(읽기만 — 작업을 시작하거나 지우지 않는다) · 칸이 창 없이 만들어져 가짜 줄 다섯 개를 그리는지
    $r = [ordered]@{}
    $real = Tasks-ReadNow
    $r.parsed = ($null -ne $real)
    $r.rows_real = $(if ($null -ne $real) { @($real).Count } else { -1 })
    $kinds = Invoke-Wsl @($PyWsl, "-m", "ds_resources.tasks", "kinds", "--json")
    $r.kinds = @((Tasks-Parse $kinds) | ForEach-Object { $_.kind }) -join ","
    $r.start_fn = ($null -ne (Get-Command Start-DsTask -CommandType Function -ErrorAction SilentlyContinue))
    $saved = @{ ui = $script:TasksUi; rows = $script:TasksRows; sel = $script:TasksSel }
    $nTexts = $script:Texts.Count
    $box = New-Object System.Windows.Forms.TabPage
    $box.Size = New-Object System.Drawing.Size(1156, 544)   # 1196x679 창의 탭 안 크기
    Hook-TasksPanel $box $false
    $ui = $script:TasksUi
    $now = [DateTimeOffset]::Now
    $iso = { param($m) $now.AddMinutes(-$m).ToString("yyyy-MM-ddTHH:mm:sszzz") }
    $fake = @(
        [pscustomobject]@{ id = "t1"; kind = "fetch_models"; title = "모델 받기 · yoloe river"; title_en = "Fetch models · yoloe river"; status = "running"
                           progress = $null; created = (& $iso 3); started = (& $iso 3); ended = $null; rc = $null; note = ""; log_tail = "받는 중 yoloe-11s-seg.pt" },
        [pscustomobject]@{ id = "t2"; kind = "docker_build"; title = "도커 빌드 · core"; title_en = "Docker build · core"; status = "running"
                           progress = 0.42; created = (& $iso 2); started = (& $iso 2); ended = $null; rc = $null; note = ""; log_tail = "#7 [4/9] RUN pip install"
                           log = "#5 [2/9] COPY requirements`n#6 [3/9] RUN apt-get`n#7 [4/9] RUN pip install" },
        [pscustomobject]@{ id = "t3"; kind = "source_test"; title = "소스 시험 · 100.64.0.12"; title_en = "Source test · 100.64.0.12"; status = "done"
                           progress = $null; created = (& $iso 30); started = (& $iso 30); ended = (& $iso 29); rc = 0; note = ""; log_tail = "ok" },
        [pscustomobject]@{ id = "t4"; kind = "cluster_join"; title = "클러스터 붙이기 · pi7 pi10"; title_en = "Join cluster · pi7 pi10"; status = "failed"
                           progress = $null; created = (& $iso 90); started = (& $iso 90); ended = (& $iso 85); rc = 1; note = ""; log_tail = "pi10: sudo 비밀번호 필요" },
        [pscustomobject]@{ id = "t5"; kind = "preview_test"; title = "미리보기 · yoloe"; title_en = "Preview · yoloe"; status = "cancelled"
                           progress = $null; created = (& $iso 200); started = (& $iso 200); ended = (& $iso 199); rc = -15; note = ""; log_tail = "" })
    $script:TasksSel = "t2"
    Tasks-Render $fake
    $r.columns = @($ui.list.Columns | ForEach-Object { $_.Text }) -join " | "
    $r.rows = @($ui.list.Items | ForEach-Object { @($_.SubItems | ForEach-Object { $_.Text }) -join " | " })
    $r.summary = $ui.summary.Text
    $r.log_head = $ui.logHead.Text
    $r.log_lines = @($ui.logBox.Lines).Count
    $r.bar = [string]$ui.logBar.Style + " " + $ui.logBar.Value
    $r.buttons = @($ui.retry.Text, $ui.cancel.Text, $ui.clear.Text) -join " | "
    $r.button_sizes = @(@($ui.retry, $ui.cancel, $ui.clear) | ForEach-Object { "{0}x{1}" -f $_.Width, $_.Height } | Sort-Object -Unique) -join ","
    $r.enabled = "retry={0} cancel={1} clear={2}" -f $ui.retry.Enabled, $ui.cancel.Enabled, $ui.clear.Enabled
    $script:TasksSel = "t3"
    Tasks-ShowLog
    $r.enabled_done = "retry={0} cancel={1}" -f $ui.retry.Enabled, $ui.cancel.Enabled
    $r.active = Tasks-Active
    $r.span = @((Tasks-Span 5), (Tasks-Span 185), (Tasks-Span 7380)) -join " · "
    Tasks-Render @()
    # 안내가 실제로 보이는가 — 자기 Visible · 목록은 숨김 · 같은 칸에서 맨 앞(Z 순서 0)
    $r.empty_shown = ($ui.empty.Visible -and -not $ui.list.Visible -and $ui.empty.Parent.Controls.GetChildIndex($ui.empty) -eq 0)
    Tasks-Render $fake
    $r.empty_hidden_with_rows = (-not $ui.empty.Visible -and $ui.list.Visible)
    Tasks-Render @()
    $r.empty_text = $ui.empty.Text -replace "`n", " / "
    # 화면 안에 들어가는가 (1196x679 창의 탭 안)
    $over = @()
    foreach ($c in @(All-Ctls $ui.root)) {
        $x0 = 0; $y0 = 0; $q = $c
        while ($null -ne $q -and $q -ne $box) { $x0 += $q.Left; $y0 += $q.Top; $q = $q.Parent }
        if (($x0 + $c.Width) -gt $box.Width -or ($y0 + $c.Height) -gt $box.Height) { $over += ("{0} {1}x{2}" -f $c.GetType().Name, ($x0 + $c.Width), ($y0 + $c.Height)) }
    }
    $r.off_screen = $over
    $r.tab = $box.Text
    $r.file_wsl = $TasksFileWsl
    $r.file_win = $TasksFile
    $box.Dispose()
    if ($script:Texts.Count -gt $nTexts) { $script:Texts.RemoveRange($nTexts, $script:Texts.Count - $nTexts) }
    $script:TasksUi = $saved.ui; $script:TasksRows = $saved.rows; $script:TasksSel = $saved.sel
    return [pscustomobject]$r
}
