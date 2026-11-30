# 부품 65_nav — 이동 실행(nav_drive)은 이동 로봇 소스에만 · 「경로 권고 화면」 단추
#
# 자율주행은 두 기능이다. 경로 권고(nav_suggest)는 카메라만 있으면 된다(이 부품이 손대지 않는다).
# 이동 실행(nav_drive)은 로봇 정의(config/robots.json — 없으면 robots.example.json, 읽기 전용)에서 capabilities 에
# locomotion 이 있는 로봇의 소스에만 고를 수 있다. 다른 소스 칸은 흐리게 하고 풍선말로 까닭을 적는다.
# 실제 이동은 런처가 하지 않는다 — 데이터 서버의 /nav/view 에서 사람이 경로를 보고 토큰으로 승인해야 한다
# (ds_resources/nav.py · docs/로봇_추가_가이드.md).
#
# 본문이 부르는 자리
#   Part-Hook "FnRowNav" @($fn, $matchPanel, $srcs)   — 기능 × 소스 격자 한 줄을 그린 뒤 (Add-FnRow 끝)
#   Part-Hook "NavPanel" @($tStatus)                  — 실행 상태 칸을 만든 뒤: 단추 줄에 「경로 권고 화면」
# 색은 05_theme 의 $Theme 토큰만 쓴다.

$Str["nav_open"]      = @{ ko = "경로 권고 화면"; en = "Path suggestion page" }
$Str["nav_open_tip"]  = @{ ko = "고른 줄(없으면 첫 이동 로봇)의 /nav/view 를 브라우저로 엽니다 — 주행 가능 영역과 권고 명령(보내지 않음)";
                           en = "Opens /nav/view for the selected row (or the first moving robot) — drivable area and suggested moves (not sent)" }
$Str["nav_none_tip"]  = @{ ko = "이동 로봇이 없습니다 — config/robots.json 에 capabilities: locomotion 인 로봇을 정의하세요 (docs/로봇_추가_가이드.md)";
                           en = "No moving robot — define one with capabilities: locomotion in config/robots.json (docs/로봇_추가_가이드.md)" }
$Str["nav_noloco"]    = @{ ko = "{0} 은(는) 이동 로봇이 아닙니다 (locomotion 없음) — 이동 실행은 고를 수 없고 경로 권고만 됩니다";
                           en = "{0} is not a moving robot (no locomotion) — move execution is unavailable; path suggestion only" }
$Str["nav_loco"]      = @{ ko = "{0} → 로봇 {1} · {2} — 권고는 /nav/view 에서 봅니다";
                           en = "{0} → robot {1} · {2} — see the suggestion on /nav/view" }
$Str["nav_armed"]     = @{ ko = "● 무장"; en = "● armed" }
$Str["nav_disarmed"]  = @{ ko = "! 무장 해제(명령 안 보냄)"; en = "! disarmed (no commands)" }
$Str["nav_example"]   = @{ ko = " · 예시 설정(읽기 전용)"; en = " · example config (read-only)" }
$Str["nav_nofn"]      = @{ ko = "켠 소스 중 이동 로봇이 없습니다"; en = "None of the selected sources is a moving robot" }

#: 이동 실행 기능 이름 (레지스트리 functions 키) — 이 이름의 줄에만 이 규칙을 건다
$NavDriveFns = @("nav_drive")
#: 데이터 서버의 기본 포트 (server_stream_multi_source.py SOURCES 와 같다). 더한 소스는 config/sources.json 의 port,
#: 로봇 정의에 port 가 있으면 그것이 이긴다
$NavPorts = @{ "cam360" = 10001; "drone" = 10002; "robot1" = 10003; "ep-001" = 10004; "realsense" = 10005
               "cam360_slice" = 10006; "a2" = 10007; "pi11" = 10008; "pi12" = 10009; "pi13" = 10011; "drone2" = 10012 }
$script:NavBook   = $null          # @{ at; origin; readonly; bySrc = @{소스 → @(로봇…)} }
$script:NavBtn    = $null

function Nav-Win($rel) {
    # 저장소 안 자리 → Windows 가 읽는 경로 (본문 Wsl-Win 과 같은 셈 — 그것은 이 부품의 훅보다 늦게 정의된다)
    return "\\wsl.localhost\" + $Distro + (($RepoDir + $rel) -replace "/", "\")
}
function Nav-ReadJson($win) {
    try { return (Get-Content $win -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}
function Nav-Book([object]$raw = $null, [string]$origin = "") {
    # 로봇 정의를 읽는다 — 파일이 바뀌지 않았으면 전에 읽은 것. $raw 를 주면 그것으로(자체 시험)
    if ($null -eq $raw) {
        $local = Nav-Win "/config/robots.json"
        $example = Nav-Win "/config/robots.example.json"
        $f = $(if (Test-Path $local) { $local } elseif (Test-Path $example) { $example } else { $null })
        if ($null -eq $f) { return @{ at = $null; origin = "none"; readonly = $true; bySrc = @{} } }
        $at = (Get-Item $f).LastWriteTime
        if ($null -ne $script:NavBook -and $script:NavBook.path -eq $f -and $script:NavBook.at -eq $at) { return $script:NavBook }
        $raw = Nav-ReadJson $f
        $origin = $(if ($f -eq $local) { "local" } else { "example" })
    } else { $f = $null; $at = $null }
    $by = @{}
    if ($null -ne $raw) {
        foreach ($p in $raw.PSObject.Properties) {
            if ($p.Name.StartsWith("_")) { continue }
            $r = $p.Value
            if ($null -eq $r -or -not $r.source) { continue }
            $caps = @($r.capabilities | ForEach-Object { [string]$_ })
            $loco = ($caps -contains "locomotion")
            $armed = ([bool]$r.armed) -and $loco -and [bool]$r.adapter -and ($origin -ne "example")
            $port = $(if ($r.port) { [int]$r.port } else { $null })
            $e = @{ robot = $p.Name; source = [string]$r.source; caps = $caps; locomotion = $loco; armed = $armed; port = $port }
            if (-not $by.ContainsKey($e.source)) { $by[$e.source] = @() }
            $by[$e.source] += $e
        }
    }
    $book = @{ path = $f; at = $at; origin = $origin; readonly = ($origin -eq "example" -or $origin -eq "none"); bySrc = $by }
    if ($null -ne $f) { $script:NavBook = $book }
    return $book
}
function Nav-Robot($src, $book = $null) {
    # 그 소스의 이동 로봇(첫째) — 없으면 $null
    if ($null -eq $book) { $book = Nav-Book }
    foreach ($e in @($book.bySrc[$src])) { if ($null -ne $e -and $e.locomotion) { return $e } }
    return $null
}
function Nav-Port($src, $book = $null) {
    $e = Nav-Robot $src $book
    if ($null -ne $e -and $e.port) { return $e.port }
    if ($NavPorts.ContainsKey($src)) { return $NavPorts[$src] }
    $us = Nav-ReadJson (Nav-Win "/config/sources.json")
    if ($null -ne $us -and $us.$src -and $us.$src.port) { return [int]$us.$src.port }
    return $null
}
function Nav-Url($src, $book = $null) {
    $p = Nav-Port $src $book
    if (-not $p) { return $null }
    $lang = $(if ($script:Lang -eq "en") { "en" } else { "ko" })
    return ("http://localhost:{0}/nav/view?lang={1}" -f $p, $lang)
}
function Nav-RobotText($e, $book) {
    $t = $(if ($e.armed) { L "nav_armed" } else { L "nav_disarmed" })
    if ($book.readonly) { $t += (L "nav_example") }
    return $t
}

function Hook-FnRowNav($fn, $panel, $srcs, $book = $null) {
    # 이동 실행 줄: 이동 로봇이 아닌 소스 칸을 흐리게 · 끄고, 고른 소스 목록에서도 뺀다 (그리는 중이라 이벤트는 안 돈다)
    if ($NavDriveFns -notcontains $fn) { return }
    if ($null -eq $book) { $book = Nav-Book }
    $tip = Get-Variable -Name modelTip -Scope Script -ValueOnly -ErrorAction SilentlyContinue
    $anyLoco = $false
    foreach ($c in @($panel.Controls)) {
        if ($null -eq $c.Tag -or -not ($c.Tag -is [hashtable]) -or $c.Tag.fn -ne $fn -or -not $c.Tag.src) { continue }
        $s = [string]$c.Tag.src
        $e = Nav-Robot $s $book
        if ($null -eq $e) {
            $c.Checked = $false
            $c.Enabled = $false
            $c.BackColor = (Th "track")
            if ($tip) { $tip.SetToolTip($c, ((L "nav_noloco") -f $s)) }
        } else {
            $anyLoco = $true
            if ($tip) { $tip.SetToolTip($c, ((L "nav_loco") -f $s, $e.robot, (Nav-RobotText $e $book))) }
        }
    }
    $now = $script:FnSrc[$fn]
    if ($null -ne $now) { $script:FnSrc[$fn] = @(@($now) | Where-Object { $null -ne (Nav-Robot $_ $book) }) }
    if (-not $anyLoco) {
        foreach ($c in @($panel.Controls)) {
            if ($c -is [System.Windows.Forms.CheckBox] -and $c.Tag -is [hashtable] -and $c.Tag.fn -eq $fn -and -not $c.Tag.src) {
                $c.Checked = $false
                $c.Enabled = $false
                if ($tip) { $tip.SetToolTip($c, (L "nav_nofn")) }
            }
        }
    }
}

function Nav-PickSource {
    # 실행 상태 표에서 고른 줄의 소스가 이동 로봇이면 그것, 아니면 정의된 첫 이동 로봇의 소스
    $book = Nav-Book
    $ui = $script:StatusUi
    if ($null -ne $ui -and $ui.list.SelectedItems.Count -gt 0) {
        $s = [string]$ui.list.SelectedItems[0].Text
        if ($null -ne (Nav-Robot $s $book)) { return $s }
    }
    foreach ($k in @($book.bySrc.Keys | Sort-Object)) { if ($null -ne (Nav-Robot $k $book)) { return $k } }
    return $null
}
function Nav-SyncButton {
    $b = $script:NavBtn
    if ($null -eq $b) { return }
    $src = Nav-PickSource
    $b.Enabled = ($null -ne $src)
    $tip = Get-Variable -Name modelTip -Scope Script -ValueOnly -ErrorAction SilentlyContinue
    if ($tip) { $tip.SetToolTip($b, $(if ($src) { (L "nav_open_tip") + "`n" + (Nav-Url $src) } else { L "nav_none_tip" })) }
}
function Hook-NavPanel($parent) {
    # 실행 상태 칸의 단추 줄(정지 · 재시작 · 새로 보기)에 하나 더한다
    $ui = $script:StatusUi
    if ($null -eq $ui -or $null -eq $ui.stop) { return }
    $b = Reg (New-Object System.Windows.Forms.Button) "nav_open"
    $b.AutoSize = $true
    $b.Height = 28
    $b.ForeColor = (Th "infoFg")
    $b.Add_Click({
        $src = Nav-PickSource
        if ($null -eq $src) { return }
        $u = Nav-Url $src
        if ($u) { try { Start-Process $u } catch { } }
    })
    $ui.stop.Parent.Controls.Add($b)
    $ui.stop.Parent.Width += 140
    $ui.list.Add_SelectedIndexChanged({ Nav-SyncButton })
    $script:NavBtn = $b
    Nav-SyncButton
}

function PartTest-Nav {
    # 창 없이: 가짜 로봇 정의로 포트 · 고르기 · 격자 줄 흐리기 · 단추를 본다
    $r = [ordered]@{}
    $raw = '{"_note":"x","go1":{"source":"robot1","capabilities":["camera","locomotion"],"adapter":"mqtt_command","armed":true},' +
           '"cam":{"source":"pi11","capabilities":["camera"]},' +
           '"ep":{"source":"ep-001","capabilities":["camera","locomotion"],"adapter":null,"armed":true,"port":10104}}' | ConvertFrom-Json
    $book = Nav-Book $raw "local"
    $r.robot1 = (Nav-Robot "robot1" $book).robot
    $r.pi11_none = ($null -eq (Nav-Robot "pi11" $book))
    $r.armed_go1 = (Nav-Robot "robot1" $book).armed
    $r.armed_ep_noadapter = (Nav-Robot "ep-001" $book).armed
    $r.port_robot1 = Nav-Port "robot1" $book
    $r.port_ep_override = Nav-Port "ep-001" $book
    $ex = Nav-Book $raw "example"
    $r.example_disarmed = (-not (Nav-Robot "robot1" $ex).armed) -and $ex.readonly
    # 격자 한 줄 흉내 — 소스 셋, nav_drive 와 다른 기능
    $panel = New-Object System.Windows.Forms.Panel
    $pick = New-Object System.Windows.Forms.CheckBox; $pick.Tag = @{ fn = "nav_drive" }; $panel.Controls.Add($pick)
    $cells = @{}
    foreach ($s in @("robot1", "pi11", "ep-001")) {
        $c = New-Object System.Windows.Forms.CheckBox; $c.Tag = @{ fn = "nav_drive"; src = $s }; $c.Checked = $true
        $panel.Controls.Add($c); $cells[$s] = $c
    }
    $other = New-Object System.Windows.Forms.CheckBox; $other.Tag = @{ fn = "object_detect"; src = "pi11" }; $other.Checked = $true
    $panel.Controls.Add($other)
    $keep = $script:FnSrc["nav_drive"]
    $script:FnSrc["nav_drive"] = @("robot1", "pi11", "ep-001")
    Hook-FnRowNav "nav_drive" $panel @("robot1", "pi11", "ep-001") $book
    Hook-FnRowNav "object_detect" $panel @("pi11") $book
    $r.cell_robot1 = "{0}/{1}" -f $cells["robot1"].Enabled, $cells["robot1"].Checked
    $r.cell_pi11 = "{0}/{1}" -f $cells["pi11"].Enabled, $cells["pi11"].Checked
    $r.other_fn_untouched = ($other.Enabled -and $other.Checked)
    $r.fnsrc_after = (@($script:FnSrc["nav_drive"]) -join ",")
    $r.pick_enabled = $pick.Enabled
    $script:FnSrc["nav_drive"] = $keep
    $panel.Dispose()
    $r.tip_noloco = ((L "nav_noloco") -f "pi11")
    $r.button = (L "nav_open")
    $r.button_made = ($null -ne $script:NavBtn)
    $r.real_book = (Nav-Book).origin
    $r.pass = ($r.robot1 -eq "go1" -and $r.pi11_none -and $r.armed_go1 -and -not $r.armed_ep_noadapter -and
               $r.port_robot1 -eq 10003 -and $r.port_ep_override -eq 10104 -and $r.example_disarmed -and
               $r.cell_robot1 -eq "True/True" -and $r.cell_pi11 -eq "False/False" -and $r.other_fn_untouched -and
               $r.fnsrc_after -eq "robot1,ep-001")
    return [pscustomobject]$r
}
