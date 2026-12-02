# 부품 70_builder — 빌더 탭: 소스 → 기능 → 노드 세 열 그래프 (읽기 전용, 2026-11-30)
# 「무엇이 어디서 도는가」를 한 화면에. 고른 것(기능 × 소스)과 배치 결과(단계 → 노드)를 선으로 잇는다.
#   왼쪽  소스 — 아이콘 · 이름 · 영상 상태 (소스 연결 확인 결과 $script:SrcProbe)
#   가운데 기능 — 고른 기능 · 모델 · 단계(서버 / 기기 · 소스) 줄마다 놓인 노드. 공유 · 중복 표지와 묶음 선
#   오른쪽 노드 — 역할 · Ready · 자원 막대(CPU · 메모리 · GPU). 못 놓인 단계는 맨 아래 「못 놓임」 칸으로 빨간 점선
# 노드(또는 기능 · 소스)를 누르면 오른쪽 칸에 요약(자원 · 놓인 작업 · 건너뛴 까닭)이 나온다.
#
# 데이터 — WSL 을 새로 짜지 않는다. 런처가 이미 부르는 결과를 다시 쓴다:
#   1) 「배치 미리보기」와 같은 명령 (cli plan … --json, Show-Plan 의 argv 그대로) — 빌더 탭에 들어올 때 선택이 바뀌었으면
#   2) 배치 단계 「배치 미리보기」 결과 ($script:WgPlan, 부품 50_workgraph 가 담아 둔 것) — 더 새것이면 그것
#   3) 둘 다 없으면 cli places --json ($script:Places) 의 자동 배치(auto_node · auto_why)
#   실행 중이면 계획이 아니라 실제 배치를 그린다 — cli status --json 의 실행 중 단위(units[].node · state · fps).
#   그 칸이 없거나 못 읽으면 계획으로 대신하고 「기준:」 줄에 그렇게 밝힌다 (2026-11-30)
#   노드 자원은 places 의 nodes(alloc · room · gpu)에서, 없으면 plan 의 nodes 에서.
# 그림은 GDI+ 로 PictureBox 의 Bitmap 에 직접 그린다 (새 의존성 없음 · DrawToBitmap 으로 그대로 찍힌다).
#
# 본문이 부르는 자리
#   Part-Hook "BuilderPanel" @($tBuild)   — 탭 안에 칸을 만든다 (데이터는 탭에 들어올 때 읽는다)
#
# 색 — 부품 05_theme 의 공용 $script:Theme 토큰만 쓴다 (값은 그곳 한 곳). Th 는 그 표를 읽는 짧은 이름.
#   상태는 색만으로 말하지 않는다 — 늘 기호(● ✓ ! ✕)와 글을 같이 쓴다.
function Th($k) {
    $v = $script:Theme[$k]
    if ($v -is [System.Drawing.Color]) { return $v }
    return $script:Theme["text"]
}
function Th-Alpha($k, $a) { $c = Th $k; return [System.Drawing.Color]::FromArgb($a, $c.R, $c.G, $c.B) }
# 글꼴 — 본문 9pt, 제목만 굵게 10pt (기존 런처와 같은 맑은 고딕)
$script:UiFont      = New-Object System.Drawing.Font("Malgun Gothic", 9)
$script:UiFontBold  = New-Object System.Drawing.Font("Malgun Gothic", 9, [System.Drawing.FontStyle]::Bold)
$script:UiFontTitle = New-Object System.Drawing.Font("Malgun Gothic", 10, [System.Drawing.FontStyle]::Bold)
$script:UiFontSmall = New-Object System.Drawing.Font("Malgun Gothic", 8)

$Str["bd_tab"]        = @{ ko = "빌더"; en = "Builder" }
$Str["bd_title"]      = @{ ko = "작업 그래프 — 소스 → 기능 → 노드"; en = "Work graph — sources → capabilities → nodes" }
$Str["bd_sum"]        = @{ ko = "소스 {0} · 기능 {1} · 노드 준비됨 {2}/{3} · 놓인 단계 {4} · 못 놓인 단계 {5}";
                           en = "Sources {0} · capabilities {1} · nodes ready {2}/{3} · stages placed {4} · not placed {5}" }
$Str["bd_basis_plan"] = @{ ko = "기준: 배치 계산 {0:HH:mm:ss}"; en = "Based on: plan at {0:HH:mm:ss}" }
$Str["bd_basis_places"] = @{ ko = "기준: 자동 배치 (노드 읽기)"; en = "Based on: auto placement (node read)" }
$Str["bd_basis_live"] = @{ ko = "기준: 실행 중 실제 배치 {0:HH:mm:ss}"; en = "Based on: actual placement while running {0:HH:mm:ss}" }
$Str["bd_basis_live_fb"] = @{ ko = "기준: 배치 계산 {0:HH:mm:ss} — 실행 중 배치를 못 읽어 계획으로 대신";
                              en = "Based on: plan at {0:HH:mm:ss} — running placement unreadable, showing the plan" }
$Str["bd_basis_live_none"] = @{ ko = "기준: 계획 — 실행 중 배치를 못 읽음"; en = "Based on: plan — running placement unreadable" }
$Str["bd_live_starting"] = @{ ko = "시작 중"; en = "starting" }
$Str["bd_refresh"]    = @{ ko = "다시 계산"; en = "Recalculate" }
$Str["bd_refresh_tip"] = @{ ko = "「배치 미리보기」와 같은 계산을 지금 고른 기능 · 소스로 다시 돌립니다 (몇 초)";
                            en = "Runs the same calculation as 'Preview the plan' for the current picks (a few seconds)" }
$Str["bd_busy"]       = @{ ko = "진행 중 — 배치를 계산하고 있습니다"; en = "In progress — calculating the placement" }
$Str["bd_empty"]      = @{ ko = "아직 그릴 것이 없습니다 — 「기능」 단계에서 기능과 소스를 고르면 여기에 그래프가 그려집니다";
                           en = "Nothing to draw yet — pick capabilities and sources in the Capabilities step to fill this graph" }
$Str["bd_nodata"]     = @{ ko = "! 배치 결과를 못 읽었습니다 — 「다시 계산」을 눌러 보세요. 고른 것만 그립니다";
                           en = "! Could not read the placement — press Recalculate. Showing your picks only" }
$Str["bd_col_src"]    = @{ ko = "소스"; en = "Sources" }
$Str["bd_col_fn"]     = @{ ko = "기능"; en = "Capabilities" }
$Str["bd_col_node"]   = @{ ko = "노드"; en = "Nodes" }
$Str["bd_src_live"]   = @{ ko = "● 영상 들어옴"; en = "● Video in" }
$Str["bd_src_ready"]  = @{ ko = "! 연결됨 · 새 장 없음"; en = "! Connected · no new frames" }
$Str["bd_src_down"]   = @{ ko = "✕ 안 닿음"; en = "✕ Unreachable" }
$Str["bd_src_unknown"] = @{ ko = "– 확인 전"; en = "– Not checked" }
$Str["bd_src_unk"]    = @{ ko = "– 상태 모름"; en = "– State unknown" }
$Str["bd_stage_server"] = @{ ko = "서버"; en = "server" }
$Str["bd_stage_device"] = @{ ko = "기기 · {0}"; en = "device · {0}" }
$Str["bd_unplaced"]   = @{ ko = "✕ 못 놓임 ({0})"; en = "✕ Not placed ({0})" }
$Str["bd_unplaced_sub"] = @{ ko = "단계에 마우스를 올리면 까닭"; en = "Hover a stage for the reason" }
$Str["bd_node_ready"] = @{ ko = "● 준비됨"; en = "● Ready" }
$Str["bd_mem"]        = @{ ko = "메모리"; en = "MEM" }
$Str["bd_node_down"]  = @{ ko = "✕ 응답 없음"; en = "✕ Not responding" }
$Str["bd_shared"]     = @{ ko = "● 공유 {0}"; en = "● shared {0}" }
$Str["bd_dup"]        = @{ ko = "! 중복 {0}"; en = "! dup {0}" }
$Str["bd_lg_pick"]    = @{ ko = "고른 소스 → 기능"; en = "picked source → capability" }
$Str["bd_lg_placed"]  = @{ ko = "놓인 단계 → 노드"; en = "placed stage → node" }
$Str["bd_lg_unplaced"] = @{ ko = "못 놓인 단계"; en = "stage not placed" }
$Str["bd_lg_shared"]  = @{ ko = "같은 작업을 함께 씀"; en = "shares the same work" }
$Str["bd_lg_dup"]     = @{ ko = "같은 일을 두 번 함"; en = "same job done twice" }
$Str["bd_detail_empty"] = @{ ko = "노드를 누르면 자원과 놓인 작업이, 기능 · 소스를 누르면 그 요약이 여기에 보입니다";
                             en = "Click a node to see its resources and work here; click a capability or source for its summary" }
$Str["bd_d_res"]      = @{ ko = "자원"; en = "Resources" }
$Str["bd_d_cpu"]      = @{ ko = "CPU {0:n1} / {1:n1} 코어 ({2:n0}%)"; en = "CPU {0:n1} / {1:n1} cores ({2:n0}%)" }
$Str["bd_d_mem"]      = @{ ko = "메모리 {0:n1} / {1:n1} GB ({2:n0}%)"; en = "Memory {0:n1} / {1:n1} GB ({2:n0}%)" }
$Str["bd_d_gpu"]      = @{ ko = "GPU {0:n1} / {1:n1} GB ({2:n0}%)"; en = "GPU {0:n1} / {1:n1} GB ({2:n0}%)" }
$Str["bd_d_gpu_plan"] = @{ ko = "GPU 예정 +{0:n1} GB"; en = "GPU planned +{0:n1} GB" }
$Str["bd_d_nores"]    = @{ ko = "자원을 아직 모름 (노드가 보고하지 않음)"; en = "Resources unknown (node has not reported)" }
$Str["bd_d_tasks"]    = @{ ko = "놓인 작업 ({0})"; en = "Placed work ({0})" }
$Str["bd_d_none"]     = @{ ko = "놓인 작업 없음"; en = "No work placed here" }
$Str["bd_d_gpuu"]     = @{ ko = "GPU {0} ← {1} · {2} MB"; en = "GPU {0} <- {1} · {2} MB" }
$Str["bd_d_skipped"]  = @{ ko = "이 노드를 건너뛴 단계 ({0})"; en = "Stages that skipped this node ({0})" }
$Str["bd_d_stages"]   = @{ ko = "단계 ({0})"; en = "Stages ({0})" }
$Str["bd_d_work"]     = @{ ko = "함께 쓰는 작업"; en = "Shared work" }
$Str["bd_d_dups"]     = @{ ko = "중복"; en = "Duplicates" }
$Str["bd_d_model"]    = @{ ko = "모델 {0}"; en = "Model {0}" }
$Str["bd_d_srcs"]     = @{ ko = "소스 {0}"; en = "Sources {0}" }
$Str["bd_d_fns"]      = @{ ko = "이 소스를 쓰는 기능 ({0})"; en = "Capabilities using this source ({0})" }
$Str["bd_d_at"]       = @{ ko = "→ {0}"; en = "-> {0}" }
$Str["bd_d_why"]      = @{ ko = "까닭: {0}"; en = "Reason: {0}" }
$Str["bd_d_unplaced_list"] = @{ ko = "못 놓인 단계 ({0})"; en = "Stages not placed ({0})" }
# 못 놓인 까닭 코드 → 짧은 말 (모르는 코드는 그대로)
$Str["bd_c_no_sensor"]  = @{ ko = "센서 없음"; en = "no sensor" }
$Str["bd_c_no_node"]    = @{ ko = "자원 부족"; en = "not enough room" }
$Str["bd_c_unknown_bandwidth"] = @{ ko = "대역폭 모름"; en = "bandwidth unknown" }
$Str["bd_c_no_gpu"]     = @{ ko = "GPU 부족"; en = "not enough GPU" }

$script:BdPage    = $null       # 빌더 탭
$script:BdUi      = $null       # @{ title; sum; basis; busy; bar; refresh; legend; canvas; pic; detail; dtitle; dbody; tip }
$script:BdPlan    = $null       # 빌더가 쓰는 plan 결과 (cpu_units · refused · work …)
$script:BdAt      = $null       # 그 결과를 받은 때
$script:BdKey     = $null       # 그 결과를 계산한 선택 (Orch-Args)
$script:BdWgSeen  = $null       # 마지막으로 본 $script:WgPlan (배치 미리보기 결과가 새로 오면 그것을 쓴다)
$script:BdErr     = $false      # 마지막 계산을 못 읽었나
$script:BdHits    = @()         # 그림 위 누를 · 풍선말 자리 [@{ r; kind; key; tip }]
$script:BdSel     = $null       # 고른 것 @{ kind; key }
$script:BdTipNow  = ""
$script:BdModel   = $null       # 마지막으로 그린 모형 (자체 시험 · 오른쪽 요약)
$script:BdNoWsl   = $false      # 자체 시험 — WSL 을 부르지 않는다
$script:BdLive    = $null       # 실행 중 실제 배치 — cli status --json 을 고른 단위 [@{ unit; fn; stage; source; node; state; fps; kind }]
$script:BdLiveAt  = $null
$script:BdLiveTried = $false    # 실행 중에 읽어 봤나 (못 읽었으면 「기준:」 줄에 밝힌다)

# ---------------------------------------------------------------- 데이터
function Bd-List($o) { if ($null -eq $o) { return @() }; return @(@($o) | Where-Object { $null -ne $_ }) }   # 부르는 쪽이 @( ) 로 감싼다
function Bd-Has($o, $n) { return ($null -ne $o -and @($o.PSObject.Properties.Name) -contains $n) }
function Bd-Fns {
    # 지금 고른 기능 (소스가 하나라도 붙은 것) — 기능 목록을 아직 못 읽었으면 고른 표에서
    $fl = @($script:FnList)
    if ($fl.Count -eq 0 -and $null -ne $script:FnSrc) { $fl = @($script:FnSrc.Keys | Sort-Object) }
    return @($fl | Where-Object { @(Fn-Sources $_).Count -gt 0 })
}
function Bd-FnName($fn) {
    if (Get-Command Fn-Text2 -ErrorAction SilentlyContinue) { return (Fn-Text2 $fn) }
    return [string]$fn
}
function Bd-FnModel($fn) {
    if (Get-Command Fn-Model -ErrorAction SilentlyContinue) { return [string](Fn-Model $fn) }
    return ""
}
function Bd-Unit($u) {
    # "기능.단계@소스" → @{ fn; stage; source }
    $s = [string]$u
    if ($s.StartsWith("cpu:")) { $s = $s.Substring(4) }
    $src = $null
    $i = $s.IndexOf("@")
    if ($i -ge 0) { $src = $s.Substring($i + 1); $s = $s.Substring(0, $i) }
    $j = $s.LastIndexOf(".")
    if ($j -lt 0) { return @{ fn = $s; stage = ""; source = $src } }
    return @{ fn = $s.Substring(0, $j); stage = $s.Substring($j + 1); source = $src }
}
function Bd-StageText($stage, $src) {
    if ($stage -eq "server") { return (L "bd_stage_server") }
    if ($stage -eq "device") { return ((L "bd_stage_device") -f $src) }
    if ($src) { return ("{0} · {1}" -f $stage, $src) }
    return [string]$stage
}
function Bd-Code($code) {
    if (-not $code) { return "" }
    $k = "bd_c_" + $code
    if ($null -ne $Str[$k]) { return (L $k) }
    return [string]$code
}
function Bd-Role($role) {
    # 역할 이름은 본문의 한 표(Role-Name) — 배치 · 기능 상세와 같은 말
    if (Get-Command Role-Name -ErrorAction SilentlyContinue) { return (Role-Name $role) }
    return [string]$role
}
function Bd-Prop($o, [string[]]$names) {
    # 여러 이름 중 처음 있는 칸 (옛 · 새 status JSON 을 함께 읽는다)
    foreach ($n in $names) { if ((Bd-Has $o $n) -and $null -ne $o.$n -and [string]$o.$n -ne "") { return $o.$n } }
    return $null
}
$BdLiveStates = @("running", "starting", "local", "loaded", "live", "ready", "ok")
function Bd-LiveParse($j) {
    # cli status --json → 실행 중 단위. 새 꼴 {units:[{unit|task, node, state, fps, …}]} · 옛 꼴 {uid: {task, node, status}} 둘 다.
    # 노드 칸이 있는 실행 중 단위가 하나도 없으면 $null (부르는 쪽이 계획으로 대신한다)
    if ($null -eq $j) { return $null }
    $rows = @()
    $src = $(if (Bd-Has $j "units") { $j.units } else { $j })
    if ($src -is [System.Array]) {
        foreach ($u in $src) { if ($null -ne $u) { $rows += , @("", $u) } }
    } elseif ($null -ne $src) {
        foreach ($pp in $src.PSObject.Properties) { if ($pp.Value -is [System.Management.Automation.PSCustomObject]) { $rows += , @($pp.Name, $pp.Value) } }
    }
    # 가장 최근 요청의 단위만 — 끝난 요청의 local 기록이 상태 파일에 남아 같은 단계가 여러 번 그려지던 것을 막는다
    # (2026-11-30 런처 통합 시험에서 「서버 → book」 줄이 반복됨). 요청 칸이 없는 옛 꼴은 그대로 둔다.
    $latestReq = $null; $latestAt = -1.0
    foreach ($rw in $rows) {
        $rq = [string](Bd-Prop $rw[1] @("request_id")); $at = Bd-Prop $rw[1] @("started_at")
        if ($rq -and $null -ne $at -and [double]$at -gt $latestAt) { $latestAt = [double]$at; $latestReq = $rq }
    }
    $out = @()
    foreach ($rw in $rows) {
        $u = $rw[1]
        $node = [string](Bd-Prop $u @("node"))
        $state = [string](Bd-Prop $u @("state", "status"))
        if (-not $node -or ($state -and $BdLiveStates -notcontains $state)) { continue }
        $rq = [string](Bd-Prop $u @("request_id"))
        if ($latestReq -and $rq -and $rq -ne $latestReq) { continue }
        $kind = [string](Bd-Prop $u @("kind"))
        $task = [string](Bd-Prop $u @("task", "unit", "id", "unit_id"))
        if (-not $task) { $task = $rw[0] }
        $p = Bd-Unit $task
        $fn = Bd-Prop $u @("function"); $st = Bd-Prop $u @("stage"); $sr = Bd-Prop $u @("source")
        $fps = Bd-Prop $u @("fps", "proc_fps")
        $out += @{ unit = $task; fn = $(if ($fn) { [string]$fn } else { $p.fn }); stage = $(if ($st) { [string]$st } else { $p.stage })
                   source = $(if ($sr) { [string]$sr } else { $p.source }); node = $node; state = $state; kind = $kind
                   fps = $(if ($null -ne $fps) { [double]$fps } else { $null }) }
    }
    if ($out.Count -eq 0) { return $null }
    return , $out
}
function Bd-LiveRead {
    # 실행 중 — cli status --json 을 기다려 읽는다 (탭에 들어올 때 · 「다시 계산」 때만, 1초 안팎)
    $script:BdLiveTried = $true
    $script:BdLive = $null
    if ($script:BdNoWsl) { return }
    try { $script:BdLive = Bd-LiveParse (From-Json (Invoke-Wsl @($PyWsl, "-m", "ds_resources.cli", "status", "--json"))) } catch { $script:BdLive = $null }
    $script:BdLiveAt = Get-Date
}
function Bd-IsLive { return ([bool]$script:Running -and $null -ne $script:BdLive) }
function Bd-CurrentPlan {
    # 배치 미리보기가 새 결과를 담았으면 그것을 쓴다 (부품 50_workgraph 의 $script:WgPlan — plan 전체가 담겨 있다)
    $wp = $script:WgPlan
    if ($null -ne $wp -and -not [object]::ReferenceEquals($wp, $script:BdWgSeen)) {
        $script:BdWgSeen = $wp
        if (Bd-Has $wp "cpu_units") {
            $script:BdPlan = $wp; $script:BdAt = Get-Date; $script:BdErr = $false
            $script:BdKey = Bd-Key
        }
    }
    return $script:BdPlan
}
function Bd-Key {
    try { return [string](Orch-Args (Current-Config) $PreviewWsl) } catch { return "" }
}
function Bd-Model {
    # 그릴 모형 — @{ sources; fns; nodes; unplaced; basis; plan }
    $plan = Bd-CurrentPlan
    $fns = @(Bd-Fns)
    $live = $(if (Bd-IsLive) { @($script:BdLive) } else { $null })
    if ($null -ne $live) { foreach ($u in $live) { if ($u.kind -ne "gpu" -and $u.fn -and $fns -notcontains $u.fn) { $fns += $u.fn } } }
    $m = @{ sources = @(); fns = @(); nodes = @(); unplaced = @(); placed = 0; plan = $plan
            basis = $(if ($null -ne $live) { "live" } elseif ($null -ne $plan) { "plan" } elseif ($null -ne $script:Places) { "places" } else { "" }) }
    # 소스 — 고른 기능이 쓰는 소스 (켠 순서대로)
    $srcSet = @()
    foreach ($s in @(On-All)) { foreach ($fn in $fns) { if (@(Fn-Sources $fn) -contains $s -and $srcSet -notcontains $s) { $srcSet += $s } } }
    foreach ($s in $srcSet) {
        $pr = $(if ($null -ne $script:SrcProbe) { $script:SrcProbe[$s] } else { $null })
        $m.sources += @{ name = $s; state = $(if ($null -ne $pr) { [string]$pr.state } else { "" }); why = $(if ($null -ne $pr) { [string]$pr.why } else { "" }) }
    }
    # 노드 — places 의 것(자원이 있다), 없으면 plan 의 것
    $nodes = @()
    if ($null -ne $script:Places -and (Bd-Has $script:Places "nodes")) { $nodes = @(Bd-List $script:Places.nodes) }
    elseif ($null -ne $plan) { $nodes = @(Bd-List $plan.nodes) }
    # 단계 — plan 이 있으면 cpu_units · refused, 없으면 places 의 units (auto_node · auto_why)
    $stages = @()
    if ($null -ne $live) {
        # 실행 중 — 실제로 도는 단위만 (GPU 단위는 노드 칸의 GPU 막대가 말한다)
        foreach ($u in $live) {
            if ($u.kind -eq "gpu") { continue }
            $stages += @{ fn = $u.fn; stage = $u.stage; source = $u.source; unit = $u.unit; node = $u.node; why = ""; code = ""
                          by = "live"; state = $u.state; fps = $u.fps }
        }
    } elseif ($null -ne $plan) {
        foreach ($u in (Bd-List $plan.cpu_units)) {
            $p = Bd-Unit $u.task
            $fn = $(if ($u.function) { [string]$u.function } else { $p.fn })
            $stages += @{ fn = $fn; stage = $(if ($u.stage) { [string]$u.stage } else { $p.stage }); source = $p.source; unit = [string]$u.task
                          node = [string]$u.node; why = [string]$u.reason; code = ""; by = [string]$u.placement_by; req = $u.requests }
        }
        foreach ($x in (Bd-List $plan.refused)) {
            if (-not ([string]$x.item).StartsWith("cpu:")) { continue }
            $p = Bd-Unit $x.item
            $stages += @{ fn = $p.fn; stage = $p.stage; source = $p.source; unit = ([string]$x.item).Substring(4); node = ""
                          why = [string]$x.reason; code = [string]$x.code; skipped = $x.skipped }
        }
    } elseif ($null -ne $script:Places) {
        foreach ($u in (Bd-List $script:Places.units)) {
            $p = Bd-Unit $u.unit
            $nd = $(if ($u.node) { [string]$u.node } elseif ($u.auto_node) { [string]$u.auto_node } else { "" })
            $stages += @{ fn = $(if ($u.function) { [string]$u.function } else { $p.fn }); stage = $(if ($u.stage) { [string]$u.stage } else { $p.stage })
                          source = $p.source; unit = [string]$u.unit; node = $nd; why = [string]$u.auto_why; code = [string]$u.auto_code }
        }
    }
    # 기능
    $work = $(if ($null -ne $plan) { @(Bd-List $plan.work | Where-Object { -not $_.internal }) } else { @() })
    $warns = $(if ($null -ne $plan) { @(Bd-List $plan.work_warnings) } else { @() })
    foreach ($fn in $fns) {
        $srcs = @(Fn-Sources $fn)
        if ($null -ne $live) { foreach ($x in $stages) { if ($x.fn -eq $fn -and $x.source -and $srcs -notcontains $x.source) { $srcs += $x.source } } }
        $st = @($stages | Where-Object { $_.fn -eq $fn -and (-not $_.source -or $srcs -contains $_.source) } |
                Sort-Object @{ Expression = { $_.stage -ne "server" } }, @{ Expression = { [string]$_.source } })
        $mine = @($work | Where-Object { @($_.consumers) -contains $fn -and $srcs -contains [string]$_.source })
        $m.fns += @{ key = $fn; name = (Bd-FnName $fn); model = (Bd-FnModel $fn); srcs = $srcs; stages = $st
                     shared = @($mine | Where-Object { $_.shared }); work = $mine
                     dups = @($warns | Where-Object { @($_.functions) -contains $fn }) }
        foreach ($x in $st) { if ($x.node) { $m.placed++ } else { $m.unplaced += $x } }
    }
    # 노드 차례 — Ready 먼저(GPU 서버 맨 위, 놓인 것이 있는 노드), 응답 없는 노드는 아래에 작게
    $used = @{}; foreach ($x in $stages) { if ($x.node) { $used[$x.node] = $true } }
    $m.nodes = @($nodes | Sort-Object @{ Expression = { -not ([bool]$_.ready -and -not [bool]$_.stale) } },
                                      @{ Expression = { $_.role -ne "gpu" } }, @{ Expression = { -not $used[[string]$_.name] } },
                                      @{ Expression = { [string]$_.name } })
    # 노드에 없는 이름으로 놓인 단계 (plan 만 아는 노드) — 그 이름으로 칸을 하나 더 만든다
    foreach ($k in $used.Keys) {
        if (@($m.nodes | Where-Object { [string]$_.name -eq $k }).Count -eq 0) {
            $m.nodes += [pscustomobject]@{ name = $k; role = ""; ready = $true; stale = $false; source = $null }
        }
    }
    $m.stages = $stages
    return $m
}
function Bd-NodeOf($m, $unit) {
    foreach ($x in @($m.stages)) { if ($x.unit -eq $unit -and $x.node) { return $x.node } }
    return ""
}
function Bd-Ready($n) { return ([bool]$n.ready -and -not [bool]$n.stale) }

# ---------------------------------------------------------------- 그리기 도구
function Bd-RoundRect($x, $y, $w, $h, $r) {
    $p = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = 2 * $r
    $p.AddArc($x, $y, $d, $d, 180, 90)
    $p.AddArc(($x + $w - $d), $y, $d, $d, 270, 90)
    $p.AddArc(($x + $w - $d), ($y + $h - $d), $d, $d, 0, 90)
    $p.AddArc($x, ($y + $h - $d), $d, $d, 90, 90)
    $p.CloseFigure()
    return $p
}
function Bd-Card($g, $x, $y, $w, $h, $fill, $border, [bool]$dash = $false, [int]$width = 1) {
    $path = Bd-RoundRect $x $y $w $h 6
    $b = New-Object System.Drawing.SolidBrush($fill)
    $g.FillPath($b, $path); $b.Dispose()
    $pen = New-Object System.Drawing.Pen($border, $width)
    if ($dash) { $pen.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dash }
    $g.DrawPath($pen, $path); $pen.Dispose(); $path.Dispose()
}
function Bd-Text($g, $text, $font, $color, $x, $y, $w, [string]$align = "near") {
    # 한 줄 — 넘치면 말줄임(…). 잘렸으면 $true (부르는 쪽이 풍선말에 전체를 싣는다)
    $sf = New-Object System.Drawing.StringFormat
    $sf.Trimming = [System.Drawing.StringTrimming]::EllipsisCharacter
    $sf.FormatFlags = [System.Drawing.StringFormatFlags]::NoWrap
    if ($align -eq "far") { $sf.Alignment = [System.Drawing.StringAlignment]::Far }
    $b = New-Object System.Drawing.SolidBrush($color)
    $h = $font.GetHeight($g) + 2
    $g.DrawString([string]$text, $font, $b, (New-Object System.Drawing.RectangleF([single]$x, [single]$y, [single]$w, [single]$h)), $sf)
    $cut = ($g.MeasureString([string]$text, $font).Width -gt $w)
    $b.Dispose(); $sf.Dispose()
    return $cut
}
function Bd-TextW($g, $text, $font) { return [int]([Math]::Ceiling($g.MeasureString([string]$text, $font).Width)) }
function Bd-Chip($g, $text, $fg, $bg, $xRight, $y) {
    # 오른쪽 끝을 $xRight 에 맞춘 작은 꼬리표. 왼쪽 끝 x 를 돌려준다
    $w = (Bd-TextW $g $text $script:UiFontSmall) + 10
    $x = $xRight - $w
    $path = Bd-RoundRect $x $y $w 16 7
    $b = New-Object System.Drawing.SolidBrush($bg); $g.FillPath($b, $path); $b.Dispose(); $path.Dispose()
    [void](Bd-Text $g $text $script:UiFontSmall $fg ($x + 5) ($y + 1) ($w - 6))
    return $x
}
function Bd-Bar($g, $label, $ratio, $plus, $x, $y, $w, $valueText) {
    # 자원 막대 — 이름 · 막대 · 값. 70% 아래 초록, 90% 아래 주황, 그 위 빨강. $plus 는 예정분(파랑 옅게)
    # 넘침(90% 이상 · 예정분까지 더해 100% 넘음)은 색만이 아니라 값 앞에 「!」 글을 붙이고 빨강으로 (2026-11-30)
    $lw = 40; $vw = 72
    $over = ([double]$ratio -ge 0.9 -or ([double]$ratio + [double]$plus) -gt 1.0)
    if ($over) { $valueText = "! " + $valueText }
    [void](Bd-Text $g $label $script:UiFontSmall (Th "dim") $x ($y - 2) $lw)
    $bx = $x + $lw; $bw = $w - $lw - $vw - 4
    $tb = New-Object System.Drawing.SolidBrush((Th "track")); $g.FillRectangle($tb, $bx, ($y + 2), $bw, 8); $tb.Dispose()
    $r = [Math]::Max(0.0, [Math]::Min(1.0, [double]$ratio))
    $col = $(if ($r -lt 0.7) { Th "okFg" } elseif ($r -lt 0.9) { Th "warnFg" } else { Th "errFg" })
    if ($r -gt 0) { $fb = New-Object System.Drawing.SolidBrush($col); $g.FillRectangle($fb, $bx, ($y + 2), [single]($bw * $r), 8); $fb.Dispose() }
    if ($plus -gt 0) {
        $p2 = [Math]::Min(1.0 - $r, [double]$plus)
        $pb = New-Object System.Drawing.SolidBrush((Th-Alpha "infoFg" 110))
        $g.FillRectangle($pb, [single]($bx + $bw * $r), ($y + 2), [single]($bw * $p2), 8); $pb.Dispose()
    }
    $lp = New-Object System.Drawing.Pen((Th "line")); $g.DrawRectangle($lp, $bx, ($y + 2), $bw, 8); $lp.Dispose()
    [void](Bd-Text $g $valueText $script:UiFontSmall $(if ($over) { Th "errFg" } else { Th "dim" }) ($bx + $bw + 4) ($y - 2) $vw)
}
function Bd-Camera($g, $x, $y, $color) {
    # 소스 아이콘 — 작은 카메라 (몸통 + 렌즈 + 위 혹)
    $pen = New-Object System.Drawing.Pen($color, 1.6)
    $body = Bd-RoundRect $x ($y + 4) 22 14 3
    $g.DrawPath($pen, $body); $body.Dispose()
    $g.DrawRectangle($pen, ($x + 4), ($y + 1), 6, 3)
    $g.DrawEllipse($pen, ($x + 7), ($y + 7), 8, 8)
    $pen.Dispose()
}
function Bd-Edge($g, $x1, $y1, $x2, $y2, $color, $width, [bool]$dash = $false) {
    $pen = New-Object System.Drawing.Pen($color, [single]$width)
    if ($dash) { $pen.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dash }
    $mx = ($x1 + $x2) / 2.0
    $g.DrawBezier($pen, [single]$x1, [single]$y1, [single]$mx, [single]$y1, [single]$mx, [single]$y2, [single]$x2, [single]$y2)
    $pen.Dispose()
    $b = New-Object System.Drawing.SolidBrush($color)
    $g.FillEllipse($b, [single]($x2 - 3), [single]($y2 - 3), 6, 6)
    $b.Dispose()
}
function Bd-Hit($r, $kind, $key, $tip) { $script:BdHits += @{ r = $r; kind = $kind; key = $key; tip = [string]$tip } }

# ---------------------------------------------------------------- 그래프
function Bd-Layout($m, $pw) {
    # 자리만 잰다 (그리기 · 시험이 함께 쓴다). 열마다 위에서부터 세로로 쌓아 겹치지 않는다
    $L = @{ srcX = 12; srcW = 168; fnW = 248; nodeW = 236; top = 36; gap = 10 }
    $L.nodeX = $pw - 12 - $L.nodeW
    $L.fnX = [int](($L.srcX + $L.srcW + $L.nodeX - $L.fnW) / 2) + 6
    $y = $L.top
    $L.src = @{}
    foreach ($s in $m.sources) { $L.src[$s.name] = @{ y = $y; h = 48 }; $y += 48 + $L.gap }
    $L.srcBottom = $y
    $y = $L.top
    $L.fn = @{}
    foreach ($f in $m.fns) {
        $h = 44 + 20 * [Math]::Max(1, @($f.stages).Count) + 6
        $L.fn[$f.key] = @{ y = $y; h = $h }
        $y += $h + $L.gap
    }
    $L.fnBottom = $y
    $y = $L.top
    $L.node = @{}
    foreach ($n in $m.nodes) {
        $h = $(if (Bd-Ready $n) { 46 + 16 * $(if ($null -ne $n.gpu) { 3 } else { 2 }) + 4 } else { 44 })
        $L.node[[string]$n.name] = @{ y = $y; h = $h }
        $y += $h + $L.gap
    }
    if (@($m.unplaced).Count) { $L.none = @{ y = $y + 6; h = 44 }; $y += 50 + $L.gap }
    $L.nodeBottom = $y
    $L.height = [Math]::Max([Math]::Max($L.srcBottom, $L.fnBottom), $L.nodeBottom) + 8
    return $L
}
function Bd-Draw($m, $pw, $ph) {
    # 모형 → Bitmap. 누를 자리($script:BdHits)도 여기서 채운다
    $script:BdHits = @()
    $L = Bd-Layout $m $pw
    $h = [Math]::Max($ph, $L.height)
    $bmp = New-Object System.Drawing.Bitmap([int]$pw, [int]$h)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit
    $g.Clear((Th "paper"))
    # 열 제목
    [void](Bd-Text $g (L "bd_col_src") $script:UiFontBold (Th "dim") $L.srcX 10 $L.srcW)
    [void](Bd-Text $g (L "bd_col_fn") $script:UiFontBold (Th "dim") $L.fnX 10 $L.fnW)
    [void](Bd-Text $g (L "bd_col_node") $script:UiFontBold (Th "dim") $L.nodeX 10 $L.nodeW)
    $lp = New-Object System.Drawing.Pen((Th "line"))
    $g.DrawLine($lp, 8, 30, ($pw - 8), 30); $lp.Dispose()
    $sel = $script:BdSel
    $on = {
        param($kind, $key, $kind2, $key2)
        # 고른 것과 이어진 선인가 — 아무것도 안 골랐으면 모두 진하게
        if ($null -eq $sel) { return $true }
        return (($sel.kind -eq $kind -and $sel.key -eq $key) -or ($sel.kind -eq $kind2 -and $sel.key -eq $key2))
    }
    # ---- 선 (카드 아래에 깔리게 먼저)
    $srcDown = @{}; foreach ($s in $m.sources) { $srcDown[$s.name] = ($s.state -eq "down") }
    foreach ($f in $m.fns) {
        $fy = $L.fn[$f.key].y + 18
        foreach ($s in $f.srcs) {
            if ($null -eq $L.src[$s]) { continue }
            $hi = & $on "src" $s "fn" $f.key
            $c = $(if ($hi) { Th-Alpha "dim" 170 } else { Th-Alpha "dim" 40 })
            Bd-Edge $g ($L.srcX + $L.srcW) ($L.src[$s].y + 24) $L.fnX $fy $c $(if ($hi -and $null -ne $sel) { 2.4 } else { 1.4 }) $srcDown[$s]
        }
        $i = 0
        foreach ($st in $f.stages) {
            $ry = $L.fn[$f.key].y + 44 + 20 * $i + 10
            $i++
            if ($st.node -and $null -ne $L.node[$st.node]) {
                $hi = & $on "node" $st.node "fn" $f.key
                $c = $(if ($hi) { Th "infoFg" } else { Th-Alpha "infoFg" 45 })
                Bd-Edge $g ($L.fnX + $L.fnW) $ry $L.nodeX ($L.node[$st.node].y + 20) $c $(if ($hi -and $null -ne $sel) { 2.6 } else { 1.6 })
            } elseif (-not $st.node -and $null -ne $L.none) {
                $hi = & $on "none" "" "fn" $f.key
                $c = $(if ($hi) { Th "errFg" } else { Th-Alpha "errFg" 50 })
                Bd-Edge $g ($L.fnX + $L.fnW) $ry $L.nodeX ($L.none.y + 22) $c 1.6 $true
            }
        }
    }
    # ---- 공유 · 중복 묶음 선 — 기능 열 왼쪽 골에 세로 막대 (공유 파랑 실선 · 중복 주황 점선)
    $lane = 0
    $groups = @()
    $seenW = @{}
    foreach ($f in $m.fns) {
        foreach ($w in $f.shared) {
            $cons = @(@($w.consumers) | Where-Object { $null -ne $L.fn[$_] })
            $k = "s|" + $w.source + "|" + $w.artifact + "|" + $w.model
            if ($cons.Count -lt 2 -or $seenW[$k]) { continue }
            $seenW[$k] = $true
            $groups += @{ fns = $cons; color = (Th "infoFg"); dash = $false; tip = ("● " + (L "bd_lg_shared")) }
        }
        foreach ($w in $f.dups) {
            $cons = @(@($w.functions) | Where-Object { $null -ne $L.fn[$_] })
            $k = "d|" + $w.source + "|" + $w.artifact
            if ($cons.Count -lt 2 -or $seenW[$k]) { continue }
            $seenW[$k] = $true
            $groups += @{ fns = $cons; color = (Th "warnFg"); dash = $true; tip = ("! " + (L "bd_lg_dup")) }
        }
    }
    foreach ($gr in $groups) {
        $x = $L.fnX - 8 - 6 * ($lane % 4)
        $lane++
        $ys = @($gr.fns | ForEach-Object { $L.fn[$_].y + 34 })
        $y1 = ($ys | Measure-Object -Minimum).Minimum; $y2 = ($ys | Measure-Object -Maximum).Maximum
        $pen = New-Object System.Drawing.Pen($gr.color, 2)
        if ($gr.dash) { $pen.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dash }
        $g.DrawLine($pen, [single]$x, [single]$y1, [single]$x, [single]$y2)
        foreach ($yy in $ys) { $g.DrawLine($pen, [single]$x, [single]$yy, [single]($L.fnX), [single]$yy) }
        $pen.Dispose()
    }
    # ---- 소스 카드
    foreach ($s in $m.sources) {
        $y = $L.src[$s.name].y
        $st = $(switch ($s.state) { "live" { @("okFg", "bd_src_live") } "ready" { @("warnFg", "bd_src_ready") }
                                     "down" { @("errFg", "bd_src_down") } "unknown" { @("dim", "bd_src_unk") } default { @("dim", "bd_src_unknown") } })
        $isSel = ($null -ne $sel -and $sel.kind -eq "src" -and $sel.key -eq $s.name)
        Bd-Card $g $L.srcX $y $L.srcW 48 (Th "card") $(if ($isSel) { Th "infoFg" } else { Th "line" }) $false $(if ($isSel) { 2 } else { 1 })
        $ab = New-Object System.Drawing.SolidBrush((Th $st[0])); $g.FillRectangle($ab, ($L.srcX + 1), ($y + 6), 3, 36); $ab.Dispose()
        Bd-Camera $g ($L.srcX + 12) ($y + 13) (Th $st[0])
        $cut = Bd-Text $g $s.name $script:UiFontBold (Th "text") ($L.srcX + 42) ($y + 6) ($L.srcW - 50)
        [void](Bd-Text $g (L $st[1]) $script:UiFontSmall (Th $st[0]) ($L.srcX + 42) ($y + 26) ($L.srcW - 50))
        $tip = $s.name + "`n" + (L $st[1]) + $(if ($s.why) { "`n" + $s.why } else { "" })
        Bd-Hit (New-Object System.Drawing.Rectangle($L.srcX, $y, $L.srcW, 48)) "src" $s.name $tip
    }
    # ---- 기능 카드
    foreach ($f in $m.fns) {
        $y = $L.fn[$f.key].y; $hh = $L.fn[$f.key].h
        $isSel = ($null -ne $sel -and $sel.kind -eq "fn" -and $sel.key -eq $f.key)
        Bd-Card $g $L.fnX $y $L.fnW $hh (Th "paper") $(if ($isSel) { Th "infoFg" } else { Th "line" }) $false $(if ($isSel) { 2 } else { 1 })
        $hb = New-Object System.Drawing.SolidBrush((Th "infoBg"))
        $g.FillRectangle($hb, ($L.fnX + 1), ($y + 1), ($L.fnW - 1), 40); $hb.Dispose()
        # 꼬리표(공유 · 중복)는 오른쪽 위 — 이름은 그 왼쪽까지
        $xr = $L.fnX + $L.fnW - 6
        $badgeTip = @()
        if (@($f.dups).Count) {
            $xr = (Bd-Chip $g ((L "bd_dup") -f @($f.dups).Count) (Th "warnFg") (Th "warnBg") $xr ($y + 5)) - 4
            foreach ($w in $f.dups) { $badgeTip += ("! " + [string]$w.source + " · " + [string]$w.artifact + " — " + [string]$w.reason) }
        }
        if (@($f.shared).Count) {
            $xr = (Bd-Chip $g ((L "bd_shared") -f @($f.shared).Count) (Th "infoFg") (Th "paper") $xr ($y + 5)) - 4
            foreach ($w in $f.shared) { $badgeTip += ("● " + [string]$w.source + " · " + [string]$w.artifact + "(" + [string]$w.model + ") ← " + ((@($w.consumers) | ForEach-Object { Bd-FnName $_ }) -join ", ")) }
        }
        [void](Bd-Text $g $f.name $script:UiFontBold (Th "text") ($L.fnX + 8) ($y + 5) ($xr - $L.fnX - 10))
        $sub = $(if ($f.model) { (L "bd_d_model") -f $f.model } else { "" })
        $sub += $(if ($sub) { " · " } else { "" }) + ($f.srcs -join ", ")
        [void](Bd-Text $g $sub $script:UiFontSmall (Th "dim") ($L.fnX + 8) ($y + 23) ($L.fnW - 16))
        $tip = @($f.name + "  (" + $f.key + ")", $sub) + $badgeTip
        Bd-Hit (New-Object System.Drawing.Rectangle($L.fnX, $y, $L.fnW, 42)) "fn" $f.key ($tip -join "`n")
        $i = 0
        if (@($f.stages).Count -eq 0) {
            [void](Bd-Text $g ("– " + $(if ($m.basis) { L "bd_d_none" } else { L "bd_unplaced_sub" })) $script:UiFontSmall (Th "dim") ($L.fnX + 10) ($y + 46) ($L.fnW - 20))
        }
        foreach ($st in $f.stages) {
            $ry = $y + 44 + 20 * $i
            $i++
            $lab = Bd-StageText $st.stage $st.source
            if ($st.node) {
                $nn = $st.node
                $nobj = @($m.nodes | Where-Object { [string]$_.name -eq $nn })
                $short = $(if ($nobj.Count -and $nobj[0].source) { "{0} ({1})" -f $nn, $nobj[0].source } else { $nn })
                $starting = ($st.by -eq "live" -and $st.state -eq "starting")
                $fpsT = $(if ($st.by -eq "live" -and $null -ne $st.fps) { "  · {0:n1} fps" -f $st.fps } else { "" })
                $t = $(if ($starting) { "! " } else { "● " }) + $lab + "  → " + $short + $fpsT
                $col = $(if ($starting) { Th "warnFg" } else { Th "okFg" })
                $tipS = $lab + " → " + $short + $fpsT + $(if ($st.by -eq "manual") { "  [manual]" } else { "" }) +
                        $(if ($starting) { "  (" + (L "bd_live_starting") + ")" } else { "" }) + $(if ($st.why) { "`n" + $st.why } else { "" })
            } else {
                $t = "✕ " + $lab + "  — " + $(if ($st.code) { Bd-Code $st.code } else { L "bd_lg_unplaced" })
                $col = Th "errFg"
                $tipS = "✕ " + $lab + "`n" + ((L "bd_d_why") -f $(if ($st.why) { $st.why } else { Bd-Code $st.code }))
            }
            [void](Bd-Text $g $t $script:UiFontSmall $col ($L.fnX + 10) ($ry + 2) ($L.fnW - 20))
            $pb = New-Object System.Drawing.SolidBrush($col)
            $g.FillEllipse($pb, [single]($L.fnX + $L.fnW - 4), [single]($ry + 6), 7, 7); $pb.Dispose()
            Bd-Hit (New-Object System.Drawing.Rectangle(($L.fnX + 4), $ry, ($L.fnW - 8), 20)) "fn" $f.key $tipS
        }
    }
    # ---- 노드 카드
    foreach ($n in $m.nodes) {
        $nm = [string]$n.name
        $y = $L.node[$nm].y; $hh = $L.node[$nm].h
        $ready = Bd-Ready $n
        $isSel = ($null -ne $sel -and $sel.kind -eq "node" -and $sel.key -eq $nm)
        Bd-Card $g $L.nodeX $y $L.nodeW $hh $(if ($ready) { Th "paper" } else { Th "card" }) $(if ($isSel) { Th "infoFg" } else { Th "line" }) $false $(if ($isSel) { 2 } else { 1 })
        $xr = $L.nodeX + $L.nodeW - 6
        if ($n.role) { $xr = (Bd-Chip $g (Bd-Role $n.role) (Th "infoFg") (Th "infoBg") $xr ($y + 6)) - 4 }
        [void](Bd-Text $g $nm $script:UiFontBold $(if ($ready) { Th "text" } else { Th "dim" }) ($L.nodeX + 8) ($y + 5) ($xr - $L.nodeX - 10))
        $line2 = $(if ($ready) { L "bd_node_ready" } else { L "bd_node_down" }) + $(if ($n.source) { "  ·  " + [string]$n.source } else { "" })
        [void](Bd-Text $g $line2 $script:UiFontSmall $(if ($ready) { Th "okFg" } else { Th "errFg" }) ($L.nodeX + 8) ($y + 24) ($L.nodeW - 16))
        $tipN = @($nm, $line2)
        if ($ready) {
            $by = $y + 46
            $bx = $L.nodeX + 8; $bw = $L.nodeW - 16
            if ($null -ne $n.alloc -and $null -ne $n.room) {
                $ac = [double]$n.alloc.cpu_m; $rc = [double]$n.room.cpu_m
                $am = [double]$n.alloc.mem_mb; $rm = [double]$n.room.mem_mb
                $rc1 = $(if ($ac -gt 0) { ($ac - $rc) / $ac } else { 0 }); $rm1 = $(if ($am -gt 0) { ($am - $rm) / $am } else { 0 })
                Bd-Bar $g "CPU" $rc1 0 $bx $by $bw ("{0:n1}/{1:n1}" -f (($ac - $rc) / 1000), ($ac / 1000)); $by += 16
                Bd-Bar $g (L "bd_mem") $rm1 0 $bx $by $bw ("{0:n1}/{1:n1}G" -f (($am - $rm) / 1024), ($am / 1024)); $by += 16
                $tipN += ((L "bd_d_cpu") -f (($ac - $rc) / 1000), ($ac / 1000), (100 * $rc1))
                $tipN += ((L "bd_d_mem") -f (($am - $rm) / 1024), ($am / 1024), (100 * $rm1))
            } else {
                [void](Bd-Text $g (L "bd_d_nores") $script:UiFontSmall (Th "dim") $bx ($by - 2) $bw); $by += 32
                $tipN += (L "bd_d_nores")
            }
            if ($null -ne $n.gpu) {
                $tot = [double]$n.gpu.total_mb; $usd = [double]$n.gpu.used_mb
                $need = 0
                if ($null -ne $m.plan) { foreach ($u in (Bd-List $m.plan.gpu_units)) { if ([string]$u.node -eq $nm) { $need += [double]$u.need_mb } } }
                $r1 = $(if ($tot -gt 0) { $usd / $tot } else { 0 })
                Bd-Bar $g "GPU" $r1 $(if ($tot -gt 0) { $need / $tot } else { 0 }) $bx $by $bw ("{0:n1}/{1:n1}G" -f ($usd / 1024), ($tot / 1024))
                $tipN += ((L "bd_d_gpu") -f ($usd / 1024), ($tot / 1024), (100 * $r1))
                if ($need -gt 0) { $tipN += ((L "bd_d_gpu_plan") -f ($need / 1024)) }
            }
        }
        Bd-Hit (New-Object System.Drawing.Rectangle($L.nodeX, $y, $L.nodeW, $hh)) "node" $nm ($tipN -join "`n")
    }
    if ($null -ne $L.none) {
        $y = $L.none.y
        $isSel = ($null -ne $sel -and $sel.kind -eq "none")
        Bd-Card $g $L.nodeX $y $L.nodeW 44 (Th "errBg") (Th "errFg") (-not $isSel) $(if ($isSel) { 2 } else { 1 })
        [void](Bd-Text $g ((L "bd_unplaced") -f @($m.unplaced).Count) $script:UiFontBold (Th "errFg") ($L.nodeX + 8) ($y + 5) ($L.nodeW - 16))
        [void](Bd-Text $g (L "bd_unplaced_sub") $script:UiFontSmall (Th "errFg") ($L.nodeX + 8) ($y + 24) ($L.nodeW - 16))
        $tip = @($m.unplaced | Select-Object -First 8 | ForEach-Object { "✕ " + (Bd-FnName $_.fn) + " · " + (Bd-StageText $_.stage $_.source) + " — " + $(if ($_.code) { Bd-Code $_.code } else { $_.why }) })
        Bd-Hit (New-Object System.Drawing.Rectangle($L.nodeX, $y, $L.nodeW, 44)) "none" "" ($tip -join "`n")
    }
    $g.Dispose()
    return @{ bmp = $bmp; layout = $L }
}
function Bd-Legend($pic) {
    # 범례 한 줄 — 선 모양 다섯 가지
    $w = [Math]::Max(200, $pic.Width); $h = [Math]::Max(16, $pic.Height)
    $bmp = New-Object System.Drawing.Bitmap([int]$w, [int]$h)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit
    $g.Clear($pic.Parent.BackColor)
    $x = 0
    foreach ($it in @(@("dim", $false, "bd_lg_pick"), @("infoFg", $false, "bd_lg_placed"), @("errFg", $true, "bd_lg_unplaced"),
                      @("infoFg", $false, "bd_lg_shared", "bar"), @("warnFg", $true, "bd_lg_dup", "bar"))) {
        $pen = New-Object System.Drawing.Pen((Th $it[0]), 2)
        if ($it[1]) { $pen.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dash }
        if ($it.Count -gt 3) { $g.DrawLine($pen, ($x + 4), 3, ($x + 4), ($h - 3)); $g.DrawLine($pen, ($x + 4), ($h / 2), ($x + 16), ($h / 2)) }
        else { $g.DrawLine($pen, $x, ($h / 2), ($x + 22), ($h / 2)) }
        $pen.Dispose()
        $t = L $it[2]
        [void](Bd-Text $g $t $script:UiFontSmall (Th "dim") ($x + 28) 1 200)
        $x += 28 + (Bd-TextW $g $t $script:UiFontSmall) + 18
    }
    $g.Dispose()
    if ($null -ne $pic.Image) { $pic.Image.Dispose() }
    $pic.Image = $bmp
}

# ---------------------------------------------------------------- 오른쪽 요약
function Bd-DLine($text, $color = $null, $bold = $false, $indent = 0) {
    $b = $script:BdUi.dbody
    $w = $b.ClientSize.Width - 20 - $indent
    $l = New-Object System.Windows.Forms.Label
    $l.Text = [string]$text
    $f = $(if ($bold) { $script:UiFontBold } else { $script:UiFont })
    $l.Font = $f
    # 폭을 묶고 높이는 글이 정한다 (줄바꿈 · 잘림 없이)
    $l.MaximumSize = New-Object System.Drawing.Size($w, 0)
    $l.AutoSize = $true
    $l.Location = New-Object System.Drawing.Point((8 + $indent), $script:BdDY)
    if ($null -ne $color) { $l.ForeColor = $color }
    $b.Controls.Add($l)
    $ph = $l.GetPreferredSize((New-Object System.Drawing.Size($w, 0))).Height
    $l.Size = New-Object System.Drawing.Size([Math]::Min($w, $l.Width), $ph)
    $script:BdDY += [Math]::Max(16, $ph) + 2
    return $l
}
function Bd-Detail {
    $ui = $script:BdUi
    if ($null -eq $ui) { return }
    $m = $script:BdModel
    $b = $ui.dbody
    $b.SuspendLayout()
    foreach ($c in @($b.Controls)) { $c.Dispose() }
    $b.Controls.Clear()
    $script:BdDY = 4
    $sel = $script:BdSel
    if ($null -eq $sel -or $null -eq $m) {
        $ui.dtitle.Text = (L "bd_col_node")
        [void](Bd-DLine (L "bd_detail_empty") (Th "dim"))
        $b.ResumeLayout(); return
    }
    if ($sel.kind -eq "node") {
        $n = @($m.nodes | Where-Object { [string]$_.name -eq $sel.key })[0]
        $ui.dtitle.Text = [string]$sel.key
        if ($null -ne $n) {
            $ready = Bd-Ready $n
            [void](Bd-DLine ((Bd-Role $n.role) + $(if ($n.source) { "  ·  " + $n.source } else { "" })) (Th "dim"))
            [void](Bd-DLine $(if ($ready) { L "bd_node_ready" } else { L "bd_node_down" }) $(if ($ready) { Th "okFg" } else { Th "errFg" }))
            $script:BdDY += 6
            [void](Bd-DLine (L "bd_d_res") $null $true)
            if ($null -ne $n.alloc -and $null -ne $n.room) {
                $ac = [double]$n.alloc.cpu_m; $rc = [double]$n.room.cpu_m; $am = [double]$n.alloc.mem_mb; $rm = [double]$n.room.mem_mb
                [void](Bd-DLine ((L "bd_d_cpu") -f (($ac - $rc) / 1000), ($ac / 1000), $(if ($ac) { 100 * ($ac - $rc) / $ac } else { 0 })) $null $false 8)
                [void](Bd-DLine ((L "bd_d_mem") -f (($am - $rm) / 1024), ($am / 1024), $(if ($am) { 100 * ($am - $rm) / $am } else { 0 })) $null $false 8)
            } else { [void](Bd-DLine (L "bd_d_nores") (Th "dim") $false 8) }
            if ($null -ne $n.gpu) {
                $tot = [double]$n.gpu.total_mb; $usd = [double]$n.gpu.used_mb
                [void](Bd-DLine ((L "bd_d_gpu") -f ($usd / 1024), ($tot / 1024), $(if ($tot) { 100 * $usd / $tot } else { 0 })) $null $false 8)
            }
        }
        $script:BdDY += 6
        $mine = @($m.stages | Where-Object { $_.node -eq $sel.key })
        $gpuU = @($(if ($null -ne $m.plan) { @(Bd-List $m.plan.gpu_units | Where-Object { [string]$_.node -eq $sel.key }) }))
        [void](Bd-DLine ((L "bd_d_tasks") -f ($mine.Count + $gpuU.Count)) $null $true)
        if ($mine.Count + $gpuU.Count -eq 0) { [void](Bd-DLine (L "bd_d_none") (Th "dim") $false 8) }
        foreach ($x in $mine) { [void](Bd-DLine ("● " + (Bd-FnName $x.fn) + " · " + (Bd-StageText $x.stage $x.source)) (Th "okFg") $false 8) }
        foreach ($u in $gpuU) { [void](Bd-DLine ("● " + ((L "bd_d_gpuu") -f ((@($u.models)) -join "+"), ((@($u.sources)) -join ", "), $u.need_mb)) (Th "infoFg") $false 8) }
        if ($null -ne $m.plan) {
            $wk = @(Bd-List $m.plan.work | Where-Object { -not $_.internal -and (Bd-NodeOf $m ([string]$_.unit)) -eq $sel.key })
            if ($wk.Count) {
                $script:BdDY += 6
                [void](Bd-DLine (L "bd_d_work") $null $true)
                foreach ($w in $wk) {
                    $t = $(if ($w.shared) { "● " } else { "   " }) + [string]$w.source + " · " + [string]$w.artifact + "(" + [string]$w.model + ") ← " + ((@($w.consumers) | ForEach-Object { Bd-FnName $_ }) -join ", ")
                    [void](Bd-DLine $t $(if ($w.shared) { Th "infoFg" } else { Th "dim" }) $false 8)
                }
            }
            $sk = @($m.stages | Where-Object { -not $_.node -and $null -ne $_.skipped -and (Bd-Has $_.skipped $sel.key) })
            if ($sk.Count) {
                $script:BdDY += 6
                [void](Bd-DLine ((L "bd_d_skipped") -f $sk.Count) $null $true)
                foreach ($x in $sk) { [void](Bd-DLine ("✕ " + (Bd-FnName $x.fn) + " · " + (Bd-StageText $x.stage $x.source) + " — " + (Bd-Code ([string]$x.skipped.($sel.key)))) (Th "errFg") $false 8) }
            }
        }
    } elseif ($sel.kind -eq "fn") {
        $f = @($m.fns | Where-Object { $_.key -eq $sel.key })[0]
        $ui.dtitle.Text = $(if ($null -ne $f) { $f.name } else { $sel.key })
        if ($null -ne $f) {
            if ($f.model) { [void](Bd-DLine ((L "bd_d_model") -f $f.model) (Th "dim")) }
            [void](Bd-DLine ((L "bd_d_srcs") -f ($f.srcs -join ", ")) (Th "dim"))
            $script:BdDY += 6
            [void](Bd-DLine ((L "bd_d_stages") -f @($f.stages).Count) $null $true)
            foreach ($x in $f.stages) {
                if ($x.node) { [void](Bd-DLine ("● " + (Bd-StageText $x.stage $x.source) + "  " + ((L "bd_d_at") -f $x.node)) (Th "okFg") $false 8) }
                else {
                    [void](Bd-DLine ("✕ " + (Bd-StageText $x.stage $x.source)) (Th "errFg") $false 8)
                    [void](Bd-DLine ((L "bd_d_why") -f $(if ($x.why) { $x.why } else { Bd-Code $x.code })) (Th "dim") $false 20)
                }
            }
            if (@($f.work).Count) {
                $script:BdDY += 6
                [void](Bd-DLine (L "bd_d_work") $null $true)
                foreach ($w in $f.work) {
                    $t = $(if ($w.shared) { "● " } else { "   " }) + [string]$w.source + " · " + [string]$w.artifact + "(" + [string]$w.model + ") ← " + ((@($w.consumers) | ForEach-Object { Bd-FnName $_ }) -join ", ")
                    [void](Bd-DLine $t $(if ($w.shared) { Th "infoFg" } else { Th "dim" }) $false 8)
                }
            }
            if (@($f.dups).Count) {
                $script:BdDY += 6
                [void](Bd-DLine (L "bd_d_dups") (Th "warnFg") $true)
                foreach ($w in $f.dups) { [void](Bd-DLine ("! " + [string]$w.source + " · " + [string]$w.artifact + " — " + [string]$w.reason) (Th "warnFg") $false 8) }
            }
        }
    } elseif ($sel.kind -eq "src") {
        $s = @($m.sources | Where-Object { $_.name -eq $sel.key })[0]
        $ui.dtitle.Text = [string]$sel.key
        if ($null -ne $s) {
            $k = $(switch ($s.state) { "live" { "bd_src_live" } "ready" { "bd_src_ready" } "down" { "bd_src_down" } "unknown" { "bd_src_unk" } default { "bd_src_unknown" } })
            $c = $(switch ($s.state) { "live" { Th "okFg" } "ready" { Th "warnFg" } "down" { Th "errFg" } default { Th "dim" } })
            [void](Bd-DLine (L $k) $c)
            if ($s.why) { [void](Bd-DLine $s.why (Th "dim")) }
        }
        $fs = @($m.fns | Where-Object { $_.srcs -contains $sel.key })
        $script:BdDY += 6
        [void](Bd-DLine ((L "bd_d_fns") -f $fs.Count) $null $true)
        foreach ($f in $fs) { [void](Bd-DLine ("● " + $f.name) (Th "infoFg") $false 8) }
    } elseif ($sel.kind -eq "none") {
        $ui.dtitle.Text = ((L "bd_unplaced") -f @($m.unplaced).Count)
        foreach ($x in $m.unplaced) {
            [void](Bd-DLine ("✕ " + (Bd-FnName $x.fn) + " · " + (Bd-StageText $x.stage $x.source)) (Th "errFg") $true)
            [void](Bd-DLine ((L "bd_d_why") -f $(if ($x.why) { $x.why } else { Bd-Code $x.code })) (Th "dim") $false 8)
            $script:BdDY += 4
        }
    }
    $b.ResumeLayout()
}

# ---------------------------------------------------------------- 칸 · 갱신
function Bd-Render {
    $ui = $script:BdUi
    if ($null -eq $ui) { return }
    $m = Bd-Model
    $script:BdModel = $m
    $ready = @($m.nodes | Where-Object { Bd-Ready $_ }).Count
    $ui.sum.Text = ((L "bd_sum") -f @($m.sources).Count, @($m.fns).Count, $ready, @($m.nodes).Count, $m.placed, @($m.unplaced).Count)
    $ui.sum.ForeColor = $(if (@($m.unplaced).Count) { Th "errFg" } else { Th "dim" })
    $fb = ($m.basis -ne "live" -and [bool]$script:Running -and $script:BdLiveTried)   # 실행 중인데 실제 배치를 못 읽음
    $ui.basis.Text = $(if ($m.basis -eq "live") { (L "bd_basis_live") -f $script:BdLiveAt }
                       elseif ($script:BdErr) { L "bd_nodata" }
                       elseif ($fb -and $m.basis -eq "plan" -and $null -ne $script:BdAt) { (L "bd_basis_live_fb") -f $script:BdAt }
                       elseif ($fb) { L "bd_basis_live_none" }
                       elseif ($m.basis -eq "plan" -and $null -ne $script:BdAt) { (L "bd_basis_plan") -f $script:BdAt }
                       elseif ($m.basis -eq "places") { L "bd_basis_places" } else { "" })
    $ui.basis.ForeColor = $(if ($script:BdErr -or $fb) { Th "warnFg" } elseif ($m.basis -eq "live") { Th "okFg" } else { Th "dim" })
    $ui.tip.SetToolTip($ui.basis, $ui.basis.Text)
    $ui.empty.Visible = (@($m.fns).Count -eq 0)
    $ui.empty.Text = (L "bd_empty")
    $pw = [Math]::Max(600, $ui.canvas.ClientSize.Width - [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth - 2)
    $ph = [Math]::Max(100, $ui.canvas.ClientSize.Height - 2)
    $d = Bd-Draw $m $pw $ph
    if ($null -ne $ui.pic.Image) { $ui.pic.Image.Dispose() }
    $ui.pic.Image = $d.bmp
    $ui.pic.Size = New-Object System.Drawing.Size($d.bmp.Width, $d.bmp.Height)
    $script:BdLayout = $d.layout
    Bd-Legend $ui.legend
    Bd-Detail
}
function Bd-Refresh {
    # 「배치 미리보기」와 같은 명령으로 다시 계산한다 (Show-Plan 의 argv 그대로 + --json). 몇 초 — 진행 표시만(측정 못 하니 % 없이)
    $ui = $script:BdUi
    if ($null -eq $ui) { return }
    $fns = @(Bd-Fns)
    $cfg = Current-Config
    if ($script:Running) {
        # 실행 중 — 실제 배치를 먼저 읽는다. 못 읽었고 계획도 없을 때만 아래 계획 계산으로 대신한다
        $ui.busy.Text = (L "bd_busy"); $ui.busy.Visible = $true; $ui.bar.Visible = $true; $ui.refresh.Enabled = $false
        [System.Windows.Forms.Application]::DoEvents()
        try { Bd-LiveRead } finally { $ui.busy.Visible = $false; $ui.bar.Visible = $false; $ui.refresh.Enabled = $true }
        if ($null -ne $script:BdLive -or $null -ne $script:BdPlan) { Bd-Render; return }
    }
    if ($fns.Count -eq 0 -or @($cfg.onAll).Count -eq 0 -or @(Chosen-Models).Count -eq 0 -or $script:BdNoWsl) { Bd-Render; return }
    $ui.busy.Text = (L "bd_busy"); $ui.busy.Visible = $true; $ui.bar.Visible = $true; $ui.refresh.Enabled = $false
    [System.Windows.Forms.Application]::DoEvents()
    try {
        if ($null -eq $script:Places -and (Get-Command Load-Places -ErrorAction SilentlyContinue)) { Load-Places }
        Write-PreviewProfile
        $argv = @($PyWsl, "-m", "ds_resources.cli", "plan") + ((Orch-Args $cfg $PreviewWsl) -split " " | Where-Object { $_ }) + @("--json")
        $p = From-Json (Invoke-Wsl $argv)
        if ($null -ne $p -and (Bd-Has $p "cpu_units")) {
            $script:BdPlan = $p; $script:BdAt = Get-Date; $script:BdErr = $false
        } else { $script:BdPlan = $null; $script:BdErr = $true }
        $script:BdKey = Bd-Key
    } finally {
        $ui.busy.Visible = $false; $ui.bar.Visible = $false; $ui.refresh.Enabled = $true
    }
    Bd-Render
}
function Bd-Enter {
    # 탭에 들어왔다 — 선택이 그 결과를 낸 때와 다르면 다시 계산, 같으면 그린 것을 새로 칠한다
    [void](Bd-CurrentPlan)
    if ($script:Running) { Bd-Refresh; return }          # 실행 중에는 들어올 때마다 실제 배치를 다시 읽는다
    $script:BdLiveTried = $false
    if ((Bd-Key) -ne $script:BdKey -or ($null -eq $script:BdPlan -and -not $script:BdErr)) { Bd-Refresh } else { Bd-Render }
}
function Bd-HitAt($pt) {
    for ($i = $script:BdHits.Count - 1; $i -ge 0; $i--) { if ($script:BdHits[$i].r.Contains($pt)) { return $script:BdHits[$i] } }
    return $null
}
function Hook-BuilderPanel($page) {
    $script:BdPage = $page
    [void](Reg $page "bd_tab")
    $W = $page.Width; $H = $page.Height
    $page.BackColor = [System.Drawing.SystemColors]::Control
    $ui = @{}
    $ui.tip = New-Object System.Windows.Forms.ToolTip
    $ui.tip.AutoPopDelay = 20000
    $ui.title = New-Object System.Windows.Forms.Label
    $ui.title.Font = $script:UiFontTitle; $ui.title.AutoSize = $false
    $ui.title.Location = New-Object System.Drawing.Point(8, 8); $ui.title.Size = New-Object System.Drawing.Size(560, 20)
    $page.Controls.Add($ui.title); [void](Reg $ui.title "bd_title")
    $ui.sum = New-Object System.Windows.Forms.Label
    $ui.sum.Font = $script:UiFont; $ui.sum.AutoSize = $false; $ui.sum.AutoEllipsis = $true
    $ui.sum.Location = New-Object System.Drawing.Point(8, 32); $ui.sum.Size = New-Object System.Drawing.Size(640, 18)
    $page.Controls.Add($ui.sum)
    $ui.basis = New-Object System.Windows.Forms.Label
    $ui.basis.Font = $script:UiFont; $ui.basis.AutoSize = $false; $ui.basis.AutoEllipsis = $true
    $ui.basis.TextAlign = "MiddleRight"; $ui.basis.Anchor = "Top, Right"
    $ui.basis.Location = New-Object System.Drawing.Point(($W - 8 - 120 - 8 - 380), 32); $ui.basis.Size = New-Object System.Drawing.Size(380, 18)
    $page.Controls.Add($ui.basis)
    $ui.refresh = New-Object System.Windows.Forms.Button
    $ui.refresh.Font = $script:UiFont
    $ui.refresh.Location = New-Object System.Drawing.Point(($W - 8 - 120), 8); $ui.refresh.Size = New-Object System.Drawing.Size(120, 28)
    $ui.refresh.Anchor = "Top, Right"
    [void](Reg $ui.refresh "bd_refresh")
    $ui.tip.SetToolTip($ui.refresh, (L "bd_refresh_tip"))
    $ui.refresh.Add_Click({ Bd-Refresh })
    $page.Controls.Add($ui.refresh)
    $ui.bar = New-Object System.Windows.Forms.ProgressBar
    $ui.bar.Style = "Marquee"; $ui.bar.MarqueeAnimationSpeed = 30; $ui.bar.Visible = $false; $ui.bar.Anchor = "Top, Right"
    $ui.bar.Location = New-Object System.Drawing.Point(($W - 8 - 120 - 8 - 120), 14); $ui.bar.Size = New-Object System.Drawing.Size(120, 14)
    $page.Controls.Add($ui.bar)
    $ui.busy = New-Object System.Windows.Forms.Label
    $ui.busy.Font = $script:UiFont; $ui.busy.ForeColor = (Th "infoFg"); $ui.busy.AutoSize = $false; $ui.busy.Visible = $false
    $ui.busy.TextAlign = "MiddleRight"; $ui.busy.Anchor = "Top, Right"
    $ui.busy.Location = New-Object System.Drawing.Point(($W - 8 - 120 - 8 - 120 - 8 - 260), 11); $ui.busy.Size = New-Object System.Drawing.Size(260, 20)
    $page.Controls.Add($ui.busy)
    $dw = 288
    $ui.legend = New-Object System.Windows.Forms.PictureBox
    $ui.legend.Location = New-Object System.Drawing.Point(8, 56); $ui.legend.Size = New-Object System.Drawing.Size(($W - 16 - $dw - 8), 18)
    $ui.legend.Anchor = "Top, Left, Right"
    $page.Controls.Add($ui.legend)
    $ui.canvas = New-Object System.Windows.Forms.Panel
    $ui.canvas.Location = New-Object System.Drawing.Point(8, 80)
    $ui.canvas.Size = New-Object System.Drawing.Size(($W - 16 - $dw - 8), ($H - 80 - 8))
    $ui.canvas.Anchor = "Top, Bottom, Left, Right"
    $ui.canvas.AutoScroll = $true; $ui.canvas.BorderStyle = "FixedSingle"; $ui.canvas.BackColor = (Th "paper")
    $page.Controls.Add($ui.canvas)
    $ui.pic = New-Object System.Windows.Forms.PictureBox
    $ui.pic.Location = New-Object System.Drawing.Point(0, 0); $ui.pic.SizeMode = "AutoSize"
    $ui.canvas.Controls.Add($ui.pic)
    $ui.empty = New-Object System.Windows.Forms.Label
    $ui.empty.Font = $script:UiFont; $ui.empty.ForeColor = (Th "dim"); $ui.empty.BackColor = (Th "paper")
    $ui.empty.AutoSize = $false; $ui.empty.TextAlign = "MiddleCenter"
    $ui.empty.Location = New-Object System.Drawing.Point(20, 60); $ui.empty.Size = New-Object System.Drawing.Size(($ui.canvas.Width - 60), 60)
    $ui.empty.Anchor = "Top, Left, Right"; $ui.empty.Visible = $false
    $ui.canvas.Controls.Add($ui.empty); $ui.empty.BringToFront()
    # 오른쪽 요약 칸
    $ui.detail = New-Object System.Windows.Forms.Panel
    $ui.detail.Location = New-Object System.Drawing.Point(($W - 8 - $dw), 56); $ui.detail.Size = New-Object System.Drawing.Size($dw, ($H - 56 - 8))
    $ui.detail.Anchor = "Top, Bottom, Right"; $ui.detail.BorderStyle = "FixedSingle"; $ui.detail.BackColor = (Th "paper")
    $page.Controls.Add($ui.detail)
    $ui.dtitle = New-Object System.Windows.Forms.Label
    $ui.dtitle.Font = $script:UiFontTitle; $ui.dtitle.AutoSize = $false; $ui.dtitle.AutoEllipsis = $true
    $ui.dtitle.Location = New-Object System.Drawing.Point(8, 8); $ui.dtitle.Size = New-Object System.Drawing.Size(($dw - 18), 20)
    $ui.detail.Controls.Add($ui.dtitle)
    $sep = New-Object System.Windows.Forms.Label
    $sep.AutoSize = $false; $sep.BackColor = (Th "line"); $sep.Location = New-Object System.Drawing.Point(8, 32); $sep.Size = New-Object System.Drawing.Size(($dw - 18), 1)
    $ui.detail.Controls.Add($sep)
    $ui.dbody = New-Object System.Windows.Forms.Panel
    $ui.dbody.Location = New-Object System.Drawing.Point(0, 38); $ui.dbody.Size = New-Object System.Drawing.Size(($dw - 2), ($ui.detail.Height - 40))
    $ui.dbody.Anchor = "Top, Bottom, Left, Right"; $ui.dbody.AutoScroll = $true
    $ui.detail.Controls.Add($ui.dbody)
    $script:BdUi = $ui
    # 그림 위 — 풍선말은 자리마다, 누르면 오른쪽 요약
    $ui.pic.Add_MouseMove({
        param($s, $e)
        $h = Bd-HitAt $e.Location
        $t = $(if ($null -ne $h) { $h.tip } else { "" })
        if ($t -ne $script:BdTipNow) {
            $script:BdTipNow = $t
            if ($t) { $script:BdUi.tip.Show($t, $script:BdUi.pic, ($e.X + 14), ($e.Y + 18), 15000) } else { $script:BdUi.tip.Hide($script:BdUi.pic) }
        }
        $script:BdUi.pic.Cursor = $(if ($null -ne $h) { [System.Windows.Forms.Cursors]::Hand } else { [System.Windows.Forms.Cursors]::Default })
    })
    $ui.pic.Add_MouseLeave({ $script:BdTipNow = ""; $script:BdUi.tip.Hide($script:BdUi.pic) })
    $ui.pic.Add_MouseClick({
        param($s, $e)
        $h = Bd-HitAt $e.Location
        $script:BdSel = $(if ($null -ne $h) { @{ kind = $h.kind; key = $h.key } } else { $null })
        Bd-Render
    })
    $ui.canvas.Add_Resize({ if ($null -ne $script:BdModel -and $script:BdPage.Visible) { Bd-Render } })
    # 언어를 바꾸면 제목 글이 바뀐다 — 그때 그림도 다시 (본문 Apply-Language 를 고치지 않으려고)
    $ui.title.Add_TextChanged({ if ($null -ne $script:BdModel) { Bd-Render } })
    $tabs.Add_SelectedIndexChanged({ if ($tabs.SelectedTab -eq $script:BdPage) { Bd-Enter } })
    # 실행 중에 빌더 탭을 보고 있으면 15초마다 실제 배치를 다시 읽는다 — 파드가 올라가거나 노드가 빠져 옮겨지는 것을
    # 탭을 다시 열지 않아도 보이게 (2026-12-02). 읽기는 약 1초(cli status)
    if (-not $env:DS_LAUNCHER_SELFTEST) {
        $script:BdTimer = New-Object System.Windows.Forms.Timer
        $script:BdTimer.Interval = 15000
        $script:BdTimer.Add_Tick({
            if ($script:Running -and $tabs.SelectedTab -eq $script:BdPage -and -not $script:Busy) {
                try { Bd-LiveRead; Bd-Render } catch { }
            }
        })
        $script:BdTimer.Start()
    }
    Bd-Detail
}

# ---------------------------------------------------------------- 자체 시험
function Bd-Fake {
    # 가짜 places · plan — 노드 7 (Ready 3), 기능 3, 못 놓인 단계, 공유 · 중복이 다 나오게
    $places = @'
{"nodes":[{"name":"gpu-laptop","role":"gpu","ready":true,"stale":false,"source":"data_stream","alloc":{"cpu_m":20000,"mem_mb":15772},"room":{"cpu_m":18650,"mem_mb":9858},"gpu":{"total_mb":6141,"used_mb":300,"committed":0.0}},
 {"name":"ds5","role":"robot","ready":false,"stale":true,"source":"drone2","alloc":{"cpu_m":4000,"mem_mb":8062},"room":{"cpu_m":1200,"mem_mb":4031}},
 {"name":"pi1","role":"robot","ready":false,"stale":true,"source":"ep-001","alloc":{"cpu_m":4000,"mem_mb":8062},"room":{"cpu_m":1200,"mem_mb":4031}},
 {"name":"pi13","role":"small","ready":true,"stale":false,"source":"pi13","alloc":{"cpu_m":4000,"mem_mb":905},"room":{"cpu_m":2846,"mem_mb":186}},
 {"name":"pi6","role":"sensor","ready":false,"stale":true,"source":"realsense","alloc":{"cpu_m":4000,"mem_mb":8062},"room":{"cpu_m":3200,"mem_mb":6450}},
 {"name":"pi7","role":"robot","ready":true,"stale":false,"source":"robot1","alloc":{"cpu_m":4000,"mem_mb":8062},"room":{"cpu_m":1200,"mem_mb":4031}}],
 "units":[]}
'@
    $plan = @'
{"gpu_units":[{"unit":"gpu:work","node":"gpu-laptop","models":["yoloe","unidepth"],"sources":["pi12","pi13"],"need_mb":2400}],
 "cpu_units":[{"task":"object_detect.server","node":"gpu-laptop","function":"object_detect","stage":"server","placement_by":"auto","requests":{"cpu_m":500,"mem_mb":2048}},
  {"task":"depth_estimate.server","node":"gpu-laptop","function":"depth_estimate","stage":"server","placement_by":"auto"},
  {"task":"targeted_detect.server","node":"gpu-laptop","function":"targeted_detect","stage":"server","placement_by":"auto"},
  {"task":"object_detect.device@pi13","node":"pi13","function":"object_detect","stage":"device","placement_by":"auto"},
  {"task":"object_detect.device@robot1","node":"pi7","function":"object_detect","stage":"device","placement_by":"manual"}],
 "refused":[{"skipped":{"gpu-laptop":"no_sensor","pi13":"no_node","pi7":"unknown_bandwidth"},"item":"cpu:depth_estimate.device@pi12","code":"unknown_bandwidth","reason":"대역폭 아직 모름 — 측정되면 다시 배치할 수 있음"},
  {"skipped":{"gpu-laptop":"no_sensor","pi13":"no_node","pi7":"no_node"},"item":"cpu:object_detect.device@pi12","code":"no_sensor","reason":"그 작업이 필요한 센서를 가진 노드가 없음"}],
 "degraded":[],"waiting":[],
 "work":[{"source":"pi12","node":"w1","artifact":"depth","model":"unidepth","consumers":["depth_estimate","targeted_detect"],"shared":true,"internal":false,"gpu_mb":1500,"unit":"depth_estimate.server"},
  {"source":"pi12","node":"w2","artifact":"detections","model":"yoloe","consumers":["object_detect","targeted_detect"],"shared":true,"internal":false,"gpu_mb":900,"unit":"object_detect.server"},
  {"source":"pi13","node":"w3","artifact":"detections","model":"yoloe","consumers":["object_detect"],"shared":false,"internal":false,"gpu_mb":900,"unit":"object_detect.server"}],
 "work_warnings":[{"source":"pi12","artifact":"depth","models":["unidepth","depth"],"functions":["depth_estimate","targeted_detect"],"save_mb":1300,"code":"dup_kind","reason":"같은 일을 다른 모델로 두 번 함 — 하나로 맞추면 GPU 1300 MB 절약"}],
 "nodes":[]}
'@
    return @{ places = ($places | ConvertFrom-Json); plan = ($plan | ConvertFrom-Json) }
}
function PartTest-Builder {
    $r = [ordered]@{}
    if ($null -eq $script:BdUi) { return "탭 없음" }
    $keep = @{ places = $script:Places; plan = $script:BdPlan; at = $script:BdAt; key = $script:BdKey; wg = $script:WgPlan; wgs = $script:BdWgSeen
               fnSrc = $script:FnSrc.Clone(); fnModel = $script:FnModel.Clone(); probe = $script:SrcProbe; sel = $script:BdSel; checks = @{}; vis = $visOn.Checked }
    foreach ($k in $srcChecks.Keys) { $keep.checks[$k] = $srcChecks[$k].Checked }
    $script:BdNoWsl = $true
    try {
        # 빈 상태 — 고른 기능이 없으면 안내 한 줄
        $script:FnSrc = @{}
        Bd-Render
        $r.empty_shown = [bool]($script:BdModel.fns.Count -eq 0 -and $script:BdUi.empty.Text)
        $fk = Bd-Fake
        $script:Places = $fk.places
        $script:BdPlan = $fk.plan; $script:BdAt = Get-Date; $script:BdErr = $false
        $script:BdWgSeen = $script:WgPlan
        $srcs = @("pi12", "pi13", "robot1")
        foreach ($k in $srcChecks.Keys) { $srcChecks[$k].Checked = ($srcs -contains $k) }
        $visOn.Checked = $true
        $script:FnSrc = @{ object_detect = $srcs; depth_estimate = @("pi12"); targeted_detect = @("pi12") }
        $script:SrcProbe = @{ pi12 = [pscustomobject]@{ state = "live"; why = "" }; pi13 = [pscustomobject]@{ state = "ready"; why = "연결됨" }
                              robot1 = [pscustomobject]@{ state = "down"; why = "응답 없음" } }
        $script:BdSel = $null
        Bd-Render
        $m = $script:BdModel; $L = $script:BdLayout
        $r.sources = @($m.sources | ForEach-Object { "{0}:{1}" -f $_.name, $_.state })
        $r.fns = @($m.fns | ForEach-Object { "{0}:{1}단계·공유{2}·중복{3}" -f $_.key, @($_.stages).Count, @($_.shared).Count, @($_.dups).Count })
        $r.nodes = @($m.nodes | ForEach-Object { "{0}:{1}" -f $_.name, $(if (Bd-Ready $_) { "ready" } else { "down" }) })
        $r.placed = $m.placed
        $r.unplaced = @($m.unplaced | ForEach-Object { $_.unit })
        $r.summary = $script:BdUi.sum.Text
        # 겹침 — 같은 열 카드끼리 세로로 겹치지 않는다 · 그림 폭 안에 든다
        $ov = 0
        foreach ($col in @($L.src, $L.fn, $L.node)) {
            $rows = @($col.Values | Sort-Object { $_.y })
            for ($i = 1; $i -lt $rows.Count; $i++) { if ($rows[$i].y -lt $rows[$i - 1].y + $rows[$i - 1].h) { $ov++ } }
        }
        $r.overlaps = $ov
        $r.inside = (($L.nodeX + $L.nodeW) -le $script:BdUi.pic.Width -and $L.fnX -gt ($L.srcX + $L.srcW) -and ($L.fnX + $L.fnW) -lt $L.nodeX)
        $r.hits = $script:BdHits.Count
        $uh = @($script:BdHits | Where-Object { $_.kind -eq "fn" -and $_.tip -like "✕*" })
        $r.unplaced_tip = $(if ($uh.Count) { ($uh[0].tip -split "`n")[0..1] -join " / " } else { "" })
        # 노드를 누르면 오른쪽 요약
        $nh = @($script:BdHits | Where-Object { $_.kind -eq "node" -and $_.key -eq "gpu-laptop" })[0]
        $c = New-Object System.Drawing.Point(($nh.r.X + 10), ($nh.r.Y + 10))
        $script:BdSel = @{ kind = (Bd-HitAt $c).kind; key = (Bd-HitAt $c).key }
        Bd-Render
        $r.detail_title = $script:BdUi.dtitle.Text
        $r.detail_lines = @($script:BdUi.dbody.Controls | ForEach-Object { $_.Text })
        $r.detail_inside = (@($script:BdUi.dbody.Controls | Where-Object { $_.Right -gt $script:BdUi.dbody.ClientSize.Width }).Count -eq 0)
        if ($env:DS_LAUNCHER_TESTSHOT) {
            $form.StartPosition = "Manual"
            $form.Location = New-Object System.Drawing.Point(-20000, -20000)
            $form.Show()
            $tabs.SelectedTab = $script:BdPage
            Bd-Render
            [System.Windows.Forms.Application]::DoEvents()
            Save-Shot "builder_fake.png"
            $form.Hide()
        }
        # 노드가 많아도 겹치지 않는다 — 20개
        $many = @()
        for ($i = 0; $i -lt 20; $i++) { $many += [pscustomobject]@{ name = "pi$($i + 20)"; role = "small"; ready = ($i % 3 -ne 0); stale = $false; source = $null
                                                                    alloc = [pscustomobject]@{ cpu_m = 4000; mem_mb = 4000 }; room = [pscustomobject]@{ cpu_m = 1000 * ($i % 4); mem_mb = 2000 } } }
        $script:Places = [pscustomobject]@{ nodes = @($fk.places.nodes) + $many; units = @() }
        Bd-Render
        $L2 = $script:BdLayout
        $rows = @($L2.node.Values | Sort-Object { $_.y }); $ov2 = 0
        for ($i = 1; $i -lt $rows.Count; $i++) { if ($rows[$i].y -lt $rows[$i - 1].y + $rows[$i - 1].h) { $ov2++ } }
        $r.many_nodes = $rows.Count
        $r.many_overlaps = $ov2
        $r.many_scroll = ($script:BdUi.pic.Height -gt $script:BdUi.canvas.ClientSize.Height)
        # 실행 중 — 실제 배치(새 꼴 units[] · 옛 꼴 uid 표)를 그리고, 못 읽으면 계획으로 대신하며 「기준:」 줄에 밝힌다
        $script:Places = $fk.places
        $keep.running = $script:Running
        $script:Running = $true
        $newJ = '{"units":[{"unit":"object_detect.server","node":"pi13","state":"running","fps":4.2,"kind":"cpu"},{"unit":"object_detect.device@robot1","node":"pi7","state":"starting","kind":"cpu"},{"unit":"gpu:work","node":"gpu-laptop","state":"loaded","kind":"gpu"},{"unit":"depth_estimate.server","node":"gpu-laptop","state":"stopped","kind":"cpu"}]}' | ConvertFrom-Json
        $script:BdLive = Bd-LiveParse $newJ; $script:BdLiveAt = Get-Date; $script:BdLiveTried = $true
        Bd-Render
        $r.live_basis = $script:BdUi.basis.Text
        $r.live_stages = @($script:BdModel.stages | ForEach-Object { "{0}@{1}:{2}" -f $_.unit, $_.node, $_.state })
        $r.live_fps_tip = @($script:BdHits | Where-Object { $_.tip -like "*fps*" }).Count
        $oldJ = '{"cpu-object_detect.server-ab12cd":{"task":"object_detect.server","kind":"cpu","node":"gpu-laptop","status":"local"}}' | ConvertFrom-Json
        $r.live_legacy = @((Bd-LiveParse $oldJ) | ForEach-Object { "{0}@{1}" -f $_.unit, $_.node })
        $r.live_nonode = ($null -eq (Bd-LiveParse ('{"units":[{"unit":"object_detect.server","state":"running"}]}' | ConvertFrom-Json)))
        $script:BdLive = $null
        Bd-Render
        $r.live_fallback_basis = $script:BdUi.basis.Text
        $script:Running = $keep.running
        $script:BdLiveTried = $false
        $r.roles = @($script:BdModel.nodes | ForEach-Object { Bd-Role $_.role } | Sort-Object -Unique) -join ","
        $r.pass_live = ($r.live_basis -like "기준: 실행 중 실제 배치*" -and $r.live_stages.Count -eq 2 -and $r.live_fps_tip -gt 0 -and
                        @($r.live_legacy).Count -eq 1 -and $r.live_nonode -and $r.live_fallback_basis -like "*계획으로 대신*")
        # 영어
        $script:Lang = "en"; Bd-Render
        $r.summary_en = $script:BdUi.sum.Text
        $script:Lang = "ko"
    } catch {
        $r.error = $_.Exception.Message + " @" + $_.InvocationInfo.ScriptLineNumber
    } finally {
        $script:BdNoWsl = $false
        if ($keep.ContainsKey("running")) { $script:Running = $keep.running }
        $script:BdLive = $null; $script:BdLiveTried = $false
        $script:Places = $keep.places; $script:BdPlan = $keep.plan; $script:BdAt = $keep.at; $script:BdKey = $keep.key
        $script:WgPlan = $keep.wg; $script:BdWgSeen = $keep.wgs
        $script:FnSrc = $keep.fnSrc; $script:FnModel = $keep.fnModel; $script:SrcProbe = $keep.probe; $script:BdSel = $keep.sel
        foreach ($k in $keep.checks.Keys) { $srcChecks[$k].Checked = $keep.checks[$k] }
        $visOn.Checked = $keep.vis
        $script:BdModel = $null
    }
    return $r
}
