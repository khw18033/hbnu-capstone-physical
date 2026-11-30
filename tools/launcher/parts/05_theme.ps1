# 부품 05_theme — 공용 색 토큰 한 곳 (2026-11-30 통합)
#
# 디자인 지침의 색을 여기 한 번만 정의한다. 부품마다 쓰던 이름(okFg · ok_fg · dim · muted …)을 모두 같은 값으로 둔다.
# 색은 여기 한 곳에만 둔다 — 다른 부품 머리의 같은 표는 지웠다 (2026-11-30 검토). 값을 바꿀 때는 여기만 고친다.
# 부품 90 의 머리 표는 「없을 때만 채움」이라 이 부품이 있으면 아무 일도 하지 않는다.
#   정상 초록 #1E7B34 / #E8F5E9 · 주의 주황 #9A5B00 / #FFF4E0 · 오류 빨강 #B3261E / #FDECEA
#   정보 파랑 #1F5FBF / #E8F0FE · 흐림 회색 #6B6B6B · 선 #D0D0D0
# 상태는 색만으로 말하지 않는다 — 늘 기호(● ✓ ! ✕)와 글을 같이 쓴다.
if ($null -eq $script:Theme) { $script:Theme = @{} }
foreach ($kv in @(
        @("#1E7B34", "okFg", "ok_fg"), @("#E8F5E9", "okBg", "ok_bg"),
        @("#9A5B00", "warnFg", "warn_fg"), @("#FFF4E0", "warnBg", "warn_bg"),
        @("#B3261E", "errFg", "err_fg"), @("#FDECEA", "errBg", "err_bg"),
        @("#1F5FBF", "infoFg", "info_fg"), @("#E8F0FE", "infoBg", "info_bg"),
        @("#6B6B6B", "dim", "muted"), @("#D0D0D0", "line"),
        @("#1F1F1F", "text"), @("#FFFFFF", "paper", "surface"), @("#F7F8FA", "card"), @("#ECEEF1", "track"))) {
    $c = [System.Drawing.ColorTranslator]::FromHtml($kv[0])
    foreach ($name in $kv[1..($kv.Count - 1)]) { $script:Theme[$name] = $c }
}
$Theme = $script:Theme
function Theme-Mix($k, [int]$a) {
    # 같은 색을 옅게 — 바탕(paper) 위에 $a/255 만큼 섞은 불투명한 색. 패널 바탕처럼 반투명을 못 쓰는 자리에도 같은 값이 나온다
    $c = $script:Theme[$k]; $p = $script:Theme["paper"]
    $f = [Math]::Max(0, [Math]::Min(255, $a)) / 255.0
    return [System.Drawing.Color]::FromArgb([int]($p.R + ($c.R - $p.R) * $f), [int]($p.G + ($c.G - $p.G) * $f), [int]($p.B + ($c.B - $p.B) * $f))
}

function PartTest-Theme {
    # 모든 이름이 Color 이고 같은 뜻의 두 이름이 같은 값인지
    $pairs = @(@("okFg", "ok_fg"), @("errFg", "err_fg"), @("warnFg", "warn_fg"), @("infoFg", "info_fg"), @("dim", "muted"))
    $same = @($pairs | Where-Object { $script:Theme[$_[0]].ToArgb() -eq $script:Theme[$_[1]].ToArgb() }).Count
    $allColor = @($script:Theme.Values | Where-Object { -not ($_ -is [System.Drawing.Color]) }).Count -eq 0
    return @{ keys = $script:Theme.Count; aliases_same = $same; all_color = $allColor; pass = ($allColor -and $same -eq $pairs.Count) }
}
