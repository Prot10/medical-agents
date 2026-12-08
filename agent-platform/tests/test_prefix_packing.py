"""Packed group forward (FlexAttention block mask) must reproduce per-row SDPA log-probabilities (tiny random models, CPU)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from neuroagent.training.prefix_packing import (  # noqa: E402
    _BACKWARD_16,
    ATTN_IMPLEMENTATION,
    group_preserving_shuffle,
    pack_group,
    packed_group_logps,
    packed_logits_to_keep,
    packing_config,
    row_logps,
    segment_logps,
    split_by_budget,
)


def _tiny(config_cls, **overrides):
    config = config_cls(
        vocab_size=257, hidden_size=64, intermediate_size=128, num_hidden_layers=4, num_attention_heads=4,
        num_key_value_heads=2, max_position_embeddings=512, **overrides,
    )
    torch.manual_seed(0)
    model = transformers.AutoModelForCausalLM.from_config(config).eval()
    return model


def _per_row_logps(model, prompt, completions):
    rows = []
    for completion in completions:
        ids = torch.tensor([prompt + completion])
        with torch.no_grad():
            logits = model(input_ids=ids).logits[0].float()
        start = len(prompt)
        rows.append(torch.log_softmax(logits[start - 1 : start - 1 + len(completion)], -1).gather(-1, ids[0, start:, None])[:, 0])
    return rows


def _packed_logps(model, prompt, completions):
    cfg = packing_config(model.config)
    assert cfg is not None and cfg["kernel_options"] is None  # tiny heads: default tiles
    model.set_attn_implementation(ATTN_IMPLEMENTATION)
    packed = pack_group(prompt, completions, layer_types=cfg["layer_types"], sliding_window=cfg["sliding_window"])
    keep, targets = packed_logits_to_keep(packed, [list(range(len(c))) for c in completions])
    with torch.no_grad():
        logps, entropy = packed_group_logps(model, packed, keep, targets, chunk=5)
    assert entropy.shape == logps.shape and torch.isfinite(entropy).all()
    out, offset = [], 0
    for completion in completions:
        out.append(logps[offset : offset + len(completion)])
        offset += len(completion)
    return out


@pytest.mark.parametrize("model_name", ["granite", "gemma4"])
def test_packed_group_matches_separate_forwards(model_name):
    if model_name == "granite":
        from transformers import GraniteConfig

        model = _tiny(GraniteConfig, logits_scaling=16.0)  # Granite 4.1 divides its logits
    else:
        from transformers import Gemma4TextConfig

        # Three sliding layers then a full one, window smaller than the sequences so it matters.
        model = _tiny(
            Gemma4TextConfig, sliding_window=8, layer_types=["sliding_attention"] * 3 + ["full_attention"],
            head_dim=16, global_head_dim=16, final_logit_softcapping=30.0,  # Gemma 4 soft-caps its logits
        )
    torch.manual_seed(1)
    prompt = torch.randint(3, 250, (20,)).tolist()
    completions = [torch.randint(3, 250, (n,)).tolist() for n in (7, 12, 5)]
    separate = _per_row_logps(model, prompt, completions)
    packed = _packed_logps(model, prompt, completions)
    for a, b in zip(separate, packed):
        assert torch.allclose(a, b, atol=1e-4, rtol=1e-4), (a - b).abs().max()
    # The per-row training path goes through the same chunked fp32 head.
    model.set_attn_implementation("sdpa")
    ids = torch.tensor(prompt + completions[0])
    keep = torch.arange(len(prompt) - 1, len(ids) - 1)
    with torch.no_grad():
        through_head, _ = row_logps(model, ids, torch.ones_like(ids), keep, ids[len(prompt):], chunk=4)
    assert torch.allclose(through_head, separate[0], atol=1e-4, rtol=1e-4)


def test_qwen_style_hybrid_layers_are_not_packable():
    class Cfg:
        layer_types = ["linear_attention", "full_attention"]

    assert packing_config(Cfg()) is None


def test_group_preserving_shuffle_keeps_each_group_contiguous():
    torch.manual_seed(3)
    prompt_ids = torch.tensor([[p] * 2 for p in (0, 0, 0, 1, 1, 1, 2, 2, 2)])
    batch = {"prompt_ids": prompt_ids, "case_id": ["a", "a", "a", "b", "b", "b", "c", "c", "c"], "none": None, "scalar": torch.tensor(7)}
    out = group_preserving_shuffle(batch, group_size=3)
    groups = [out["case_id"][i : i + 3] for i in range(0, 9, 3)]
    assert all(len(set(g)) == 1 for g in groups) and sorted(g[0] for g in groups) == ["a", "b", "c"]
    assert torch.equal(out["prompt_ids"][:, 0], torch.tensor([{"a": 0, "b": 1, "c": 2}[c] for c in out["case_id"]]))
    assert out["none"] is None and out["scalar"].item() == 7
    with pytest.raises(ValueError):
        group_preserving_shuffle(batch, group_size=4)


def test_wide_heads_get_smaller_flex_tiles():
    class Cfg:
        layer_types = ["sliding_attention", "full_attention"]
        sliding_window = 512
        head_dim = 256
        global_head_dim = 512

    assert packing_config(Cfg())["kernel_options"] == {"BLOCK_M": 16, "BLOCK_N": 16, "num_stages": 1, **_BACKWARD_16}
    Cfg.global_head_dim = 256
    assert packing_config(Cfg())["kernel_options"] == {"BLOCK_M": 32, "BLOCK_N": 32, **_BACKWARD_16}

    class PerLayer:
        layer_types = ["sliding_attention", "full_attention"]
        sliding_window = 512
        per_layer_attributes = {"head_dim"}
        num_hidden_layers = 2
        per_layer_config = [SimpleNamespace(head_dim=256), SimpleNamespace(head_dim=512)]

    assert packing_config(PerLayer())["kernel_options"] == {"BLOCK_M": 16, "BLOCK_N": 16, "num_stages": 1, **_BACKWARD_16}


def test_split_by_budget_keeps_sub_groups_under_the_token_budget():
    completions = [[0] * n for n in (3000, 2500, 4000, 1000, 6000, 500)]
    groups = split_by_budget(8500, completions, budget=16000)
    assert [i for g in groups for i in g] == list(range(6))  # every completion once, in order
    for g in groups:
        assert 8500 + sum(len(completions[i]) for i in g) <= 16000 or len(g) == 1
    assert groups == [[0, 1], [2, 3], [4, 5]]
    assert split_by_budget(8500, [[0] * 20000], budget=16000) == [[0]]  # oversize alone


def _hybrid_or_granite():
    """Qwen3.5's text model (gated delta net + attention) when this transformers has it, else Granite."""
    try:
        from transformers import Qwen3_5TextConfig
    except ImportError:
        from transformers import GraniteConfig

        return _tiny(GraniteConfig, logits_scaling=16.0)
    return _tiny(Qwen3_5TextConfig, layer_types=["linear_attention", "linear_attention", "linear_attention", "full_attention"])


def test_segments_score_each_action_on_the_prompt_it_was_sampled_from():
    """An episode whose second turn was sampled from a re-rendered history: its tokens are scored on that prompt."""
    model = _hybrid_or_granite()
    model.set_attn_implementation("sdpa")
    torch.manual_seed(2)
    prompt1 = torch.randint(3, 250, (15,)).tolist()
    turn1 = torch.randint(3, 250, (6,)).tolist()
    env = torch.randint(3, 250, (4,)).tolist()
    turn2 = torch.randint(3, 250, (5,)).tolist()
    turn3 = torch.randint(3, 250, (3,)).tolist()
    # The sampler's second prompt re-renders turn 1 (different tokens), then the third continues it.
    prompt2 = prompt1 + torch.randint(3, 250, (6,)).tolist() + env
    prompt3 = prompt2 + turn2 + env
    completion = turn1 + turn2 + env + turn3
    supervised = [j for j in range(len(completion)) if not (len(turn1) + len(turn2) <= j < len(turn1) + len(turn2) + len(env))]
    segments = [(prompt1, 0, len(turn1)), (prompt2, len(turn1), len(completion))]
    expected = _per_row_logps(model, prompt1, [turn1]) + _per_row_logps(model, prompt2, [turn2]) + _per_row_logps(model, prompt3, [turn3])
    expected = torch.cat(expected)
    padded = torch.tensor(completion + [0, 0])  # the trainer's rows are right-padded
    with torch.no_grad():
        logps, entropies, tokens = segment_logps(model, padded, segments, supervised, len(padded), chunk=4)
    assert tokens == len(prompt1) + len(turn1) + len(prompt2) + len(completion) - len(turn1)
    assert torch.allclose(logps[supervised], expected, atol=1e-4, rtol=1e-4), (logps[supervised] - expected).abs().max()
    unsupervised = [j for j in range(len(padded)) if j not in supervised]
    assert (logps[unsupervised] == 0).all() and torch.isfinite(entropies).all()


def test_checkpointed_segments_give_the_same_gradient():
    model = _hybrid_or_granite()  # eval mode: no dropout, so both paths compute the same function
    model.set_attn_implementation("sdpa")
    torch.manual_seed(4)
    prompt1, prompt2 = torch.randint(3, 250, (12,)).tolist(), torch.randint(3, 250, (16,)).tolist()
    completion = torch.randint(3, 250, (9,))
    segments = [(prompt1, 0, 4), (prompt2, 4, 9)]
    grads = []
    for checkpointed in (False, True):
        model.zero_grad()
        logps, _, _ = segment_logps(model, completion, segments, list(range(9)), 9, checkpointed=checkpointed)
        logps.sum().backward()
        grads.append(torch.cat([p.grad.flatten() for p in model.parameters() if p.grad is not None]))
    assert torch.allclose(grads[0], grads[1], atol=1e-5, rtol=1e-4)
