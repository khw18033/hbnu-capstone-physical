# 부품 76_vlm — 상황 분석(VLM)
#
# 기능 표에서 「상황 분석(VLM)」(vlm)을 고르고 소스 칸에 체크하면, 실행 때 창 하나를 띄운다.
#   vision/vlm_describe.py 가 고른 소스마다 Redis camera_stream:<소스> 의 최근 장을 Qwen3-VL-2B 에 넣어
#   장면을 글로 적는다. 답은 창에 찍히고 Redis vlm_stream:<소스> 와 stream_data/vlm/<시각>/<소스>.jsonl 에 남는다.
#   GPU 약 4.5 GB 를 쓴다 — 무거운 탐지 기능과 함께 고르면 GPU 가 모자랄 수 있다.
# 질문은 launcher.local.json 의 vlmPrompt(또는 환경변수 DS_VLM_PROMPT)로 바꾼다 — situation · describe · 직접 쓴 글.
# 끄기는 본문의 Stop-Windows (ds_vlm 이름표)가 한다.
#
# 본문이 부르는 자리
#   Part-Hook "VlmStart" @($cfg)   — Start-Vision 둘째 줄

$Str["vlm_win"] = @{ ko = "상황 분석 VLM ({0})"; en = "Scene analysis VLM ({0})" }
$Str["vlm_prompt_win"] = @{ ko = "VLM 질문 입력"; en = "VLM question" }

function Hook-VlmStart($cfg) {
    if (@(Chosen-Functions) -notcontains "vlm") { return }
    $srcs = @(Fn-Sources "vlm")
    if ($srcs.Count -eq 0) { return }
    $ts = Get-Date -Format "yyyyMMdd_HHmmss"
    $a = "vision/vlm_describe.py --sources {0} --redis redis://127.0.0.1:6380/0 --out stream_data/vlm/{1}" -f ($srcs -join " "), $ts
    # 질문: 환경변수 DS_VLM_PROMPT > launcher.local.json 의 vlmPrompt. situation(기본) | describe | 직접 쓴 질문
    $q = Pick-Setting "DS_VLM_PROMPT" "vlmPrompt" { "" }
    if ($q) { $a += " --prompt '" + ([string]$q -replace "'", "") + "'" }
    # 4비트(GPU 약 1.5 GB): 환경변수 DS_VLM_QUANT > launcher.local.json 의 vlmQuant — 트윈 지도와 함께 켤 때
    $qt = Pick-Setting "DS_VLM_QUANT" "vlmQuant" { "" }
    if ($qt -eq "4bit") { $a += " --quant 4bit" }
    Start-WslWindow "ds_vlm" ((L "vlm_win") -f ($srcs -join ", ")) ("$PyWsl $a") "HF_HUB_OFFLINE=1"
    # 질문 입력 창 — 한 줄 치면 다음 장부터 그 질문으로 답한다 (vision/vlm_prompt.py)
    Start-WslWindow "ds_vlm_prompt" (L "vlm_prompt_win") ("$PyWsl vision/vlm_prompt.py --sources " + ($srcs -join " ")) "DS_RUN_STDIN=1"
}
