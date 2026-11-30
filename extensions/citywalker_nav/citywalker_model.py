"""CityWalker 추론 모델 — 순수 torch + transformers.Dinov2Model (네트워크 없이 만든다).

원본: ai4ce/citywalker (Hugging Face, revision 1b5d169e8eabe4b13e681df30bcbc08b20022a0b) 의
modeling_citywalker.py · configuration_citywalker.py — Apache-2.0, (c) ai4ce / NYU.
upstream: https://github.com/ai4ce/CityWalker (Apache-2.0).

바꾼 점 (Apache-2.0 §4(b) 고지):
  - PreTrainedModel · trust_remote_code 를 걷어 내고 nn.Module 로만 둔다 (원격 코드 실행 없이 읽으려고)
  - DINOv2 뼈대를 facebook/dinov2-base 에서 받지 않고 같은 모양의 Dinov2Config 로 비워 만든 뒤
    model.safetensors 의 obs_encoder.* 로 채운다 (가중치는 그 파일에 들어 있다)
  - 학습용 future_images 길은 뺐다. 프레임마다 DINOv2 CLS 를 캐시할 수 있게 encode / decode 를 나눴다
가중치 키 이름은 원본과 같다 — load_state_dict(strict=True) 로 확인한다.
"""
import math

import torch
import torch.nn as nn
import torchvision.transforms.functional as TF
from transformers import Dinov2Config, Dinov2Model

#: facebook/dinov2-base 와 같은 모양 (hidden 768, 12층, patch 14, 위치 임베딩 518 기준)
DINOV2_BASE = dict(hidden_size=768, num_hidden_layers=12, num_attention_heads=12, patch_size=14,
                   image_size=518, mlp_ratio=4, layerscale_value=1.0, layer_norm_eps=1e-6,
                   use_swiglu_ffn=False, hidden_act="gelu", qkv_bias=True)

#: config.json (같은 revision) 값
DEFAULT_CONFIG = dict(context_size=5, crop=(400, 400), resize=(392, 392), cord_num_freqs=6,
                      cord_include_input=True, decoder_num_heads=8, decoder_num_layers=16,
                      decoder_ff_dim_factor=4, len_traj_pred=5, feature_dim=768)


#: 옛 transformers(≤4.x) DINOv2 키 ↔ 새 키(5.x: q_proj · k_proj · v_proj · o_proj)
_ATTN_NAMES = (("attention.attention.query.", "attention.q_proj."),
               ("attention.attention.key.", "attention.k_proj."),
               ("attention.attention.value.", "attention.v_proj."),
               ("attention.output.dense.", "attention.o_proj."))


def _rename(key, want):
    if key in want:
        return key
    for old, new in _ATTN_NAMES:
        for a, b in ((old, new), (new, old)):
            if a in key and key.replace(a, b) in want:
                return key.replace(a, b)
    return key


class PolarEmbedding(nn.Module):
    def __init__(self, num_freqs, include_input):
        super().__init__()
        self.include_input = include_input
        self.register_buffer("freq_bands", 2.0 ** torch.linspace(0, num_freqs - 1, num_freqs))
        self.out_dim = (2 if include_input else 0) + 4 * num_freqs

    def forward(self, coords):
        x, y = coords[..., 0], coords[..., 1]
        r = torch.sqrt(x * x + y * y).unsqueeze(-1)
        theta = torch.atan2(y, x).unsqueeze(-1)
        parts = [r, theta] if self.include_input else []
        fb = self.freq_bands.view(1, 1, -1)
        parts += [torch.sin(theta * fb), torch.cos(theta * fb), torch.sin(r * fb), torch.cos(r * fb)]
        return torch.cat(parts, dim=-1)


class _PositionalEncoding(nn.Module):
    def __init__(self, d_model, max_seq_len):
        super().__init__()
        pe = torch.zeros(max_seq_len, d_model)
        pos = torch.arange(0, max_seq_len, dtype=torch.float).unsqueeze(1)
        div = torch.exp(torch.arange(0, d_model, 2).float() * (-math.log(10000.0) / d_model))
        pe[:, 0::2] = torch.sin(pos * div)
        pe[:, 1::2] = torch.cos(pos * div)
        self.register_buffer("pos_enc", pe.unsqueeze(0))

    def forward(self, x):
        return x + self.pos_enc[:, : x.size(1), :]


class _FeatPredictor(nn.Module):
    def __init__(self, embed_dim, seq_len, nhead, num_layers, ff_dim_factor):
        super().__init__()
        self.positional_encoding = _PositionalEncoding(embed_dim, max_seq_len=seq_len)
        layer = nn.TransformerEncoderLayer(d_model=embed_dim, nhead=nhead,
                                           dim_feedforward=ff_dim_factor * embed_dim,
                                           activation="gelu", batch_first=True, norm_first=True)
        self.sa_layer = layer
        self.sa_decoder = nn.TransformerEncoder(layer, num_layers=num_layers, enable_nested_tensor=False)

    def forward(self, x):
        return self.sa_decoder(self.positional_encoding(x))


class CityWalker(nn.Module):
    """입력 좌표·출력 경로점은 모델 좌표계: [0] = 오른쪽, [1] = 앞, 단위 = step_scale (한 걸음 길이)."""

    def __init__(self, cfg=None):
        super().__init__()
        c = dict(DEFAULT_CONFIG, **(cfg or {}))
        self.c = c
        self.register_buffer("mean", torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1))
        self.register_buffer("std", torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1))
        self.obs_encoder = Dinov2Model(Dinov2Config(**DINOV2_BASE))
        d = c["feature_dim"]
        T = c["context_size"]
        self.cord_embedding = PolarEmbedding(c["cord_num_freqs"], c["cord_include_input"])
        self.compress_goal_enc = nn.Linear(self.cord_embedding.out_dim * (T + 1), d)
        self.predictor = _FeatPredictor(d, T + 1, c["decoder_num_heads"], c["decoder_num_layers"],
                                        c["decoder_ff_dim_factor"])
        self.predictor_mlp = nn.Sequential(
            nn.Linear((T + 1) * d, 256), nn.ReLU(), nn.Linear(256, 128), nn.ReLU(),
            nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 32))
        self.wp_predictor = nn.Linear(32, c["len_traj_pred"] * 2)
        self.arrive_predictor = nn.Linear(32, 1)

    def load_weights(self, path):
        from safetensors.torch import load_file
        sd = load_file(path)
        want = set(self.state_dict().keys())
        if not set(sd) <= want:   # transformers 판마다 DINOv2 주의(attention) 키 이름이 다르다 — 양쪽으로 맞춘다
            sd = {_rename(k, want): v for k, v in sd.items()}
        self.load_state_dict(sd, strict=True)

    @torch.no_grad()
    def encode(self, images):
        """images (N,3,H,W) [0,1] → DINOv2 CLS (N, 768). 프레임마다 한 번 — 결과를 캐시해 둔다."""
        x = (images - self.mean) / self.std
        x = TF.center_crop(x, list(self.c["crop"]))
        x = TF.resize(x, list(self.c["resize"]), antialias=True)
        return self.obs_encoder(pixel_values=x).last_hidden_state[:, 0]

    @torch.no_grad()
    def decode(self, obs_enc, coords):
        """obs_enc (B,T,768), coords (B,T+1,2) → (waypoints (B,L,2) 누적, arrive_logits (B,1))."""
        B = obs_enc.shape[0]
        cord = self.compress_goal_enc(self.cord_embedding(coords).reshape(B, -1)).view(B, 1, -1)
        feats = self.predictor(torch.cat([obs_enc, cord], dim=1))
        out = self.predictor_mlp(feats.reshape(B, -1))
        wp = torch.cumsum(self.wp_predictor(out).view(B, self.c["len_traj_pred"], 2), dim=1)
        return wp, self.arrive_predictor(out).view(B, 1)
