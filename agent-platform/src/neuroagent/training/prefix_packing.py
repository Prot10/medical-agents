"""Exact prefix sharing for a GRPO group: one forward over `prompt + completion_1 + ... + completion_G`.

Every completion in a group continues the same prompt, so the prompt's activations are identical
across the group. Packing the group into one sequence with a block-causal mask (a completion
attends to the prompt and to itself, never to a sibling) and prompt-continuing positions gives
per-token log-probabilities identical to separate forwards while processing the prompt once.

The mask is a FlexAttention `BlockMask`: block-sparse, so attention memory stays linear in the
sequence length and sibling blocks are skipped. A dense 4D mask would push PyTorch's SDPA onto the
materialised-scores kernel, which at ~18k packed tokens exhausts an A100-40GB. The model must be
loaded with `attn_implementation="flex_attention"` (`packing_config` reports whether it can be).

Exact for attention-only models (Granite 4.1; Gemma 4 with its per-layer-type masks). Not
applicable to Qwen3.5, whose gated-delta-net layers carry a recurrent state that cannot be forked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import torch
from torch.nn.attention.flex_attention import BlockMask, create_block_mask
from torch.utils.checkpoint import checkpoint

ATTN_IMPLEMENTATION = "flex_attention"


@dataclass
class PackedGroup:
    input_ids: torch.Tensor  # (1, L)
    position_ids: torch.Tensor  # (1, L)
    attention_mask: BlockMask | dict[str, BlockMask]
    completion_slices: list[slice]  # where each completion sits in the packed sequence


def pack_group(
    prompt_ids: list[int],
    completions: list[list[int]],
    *,
    layer_types: list[str] | None = None,
    sliding_window: int | None = None,
    device: torch.device | str = "cpu",
) -> PackedGroup:
    ids = list(prompt_ids)
    segment = [0] * len(prompt_ids)
    position = list(range(len(prompt_ids)))
    slices = []
    for index, completion in enumerate(completions, start=1):
        slices.append(slice(len(ids), len(ids) + len(completion)))
        ids += completion
        segment += [index] * len(completion)
        position += range(len(prompt_ids), len(prompt_ids) + len(completion))
    segment_t = torch.tensor(segment, device=device)
    position_t = torch.tensor(position, device=device)
    length = len(ids)

    def block_causal(batch, head, q, kv):
        """Attend iff key precedes-or-equals query in position and key is in the prompt or the same segment."""
        return (position_t[kv] <= position_t[q]) & ((segment_t[kv] == 0) | (segment_t[kv] == segment_t[q]))

    def block_mask(mask_mod):
        return create_block_mask(mask_mod, B=None, H=None, Q_LEN=length, KV_LEN=length, device=str(device))

    full = block_mask(block_causal)
    if layer_types and "sliding_attention" in layer_types:
        if sliding_window is None:
            raise ValueError("sliding_window is required for models with sliding attention layers")

        def sliding(batch, head, q, kv):
            # transformers' overlay: kv_idx > q_idx - sliding_window, on logical positions.
            return block_causal(batch, head, q, kv) & (position_t[kv] > position_t[q] - sliding_window)

        mask: BlockMask | dict[str, BlockMask] = {"full_attention": full, "sliding_attention": block_mask(sliding)}
    else:
        mask = full
    return PackedGroup(
        input_ids=torch.tensor([ids], device=device),
        position_ids=position_t[None],
        attention_mask=mask,
        completion_slices=slices,
    )


# Backward tiles: BLOCK_M/N set only the forward. On the RTX PRO 6000 (Blackwell, 99 KB shared memory per
# block against the A100's 164 KB) the default backward tile at head dim 256 needs 112 KB and Gemma 4 E4B's
# first step failed (4 Dec 2026). 16x16 backward tiles fit; gradients match SDPA to bf16 rounding (tested on
# the RTX, 5 Dec 2026). Tiling changes speed only, not the attention computed.
_BACKWARD_16 = {"BLOCK_M1": 16, "BLOCK_N1": 16, "BLOCK_M2": 16, "BLOCK_N2": 16}


def _flex_kernel_options(head_dim: int) -> dict | None:
    if head_dim >= 512:
        return {"BLOCK_M": 16, "BLOCK_N": 16, "num_stages": 1, **_BACKWARD_16}
    if head_dim >= 256:
        return {"BLOCK_M": 32, "BLOCK_N": 32, **_BACKWARD_16}
    return None


def packing_config(config) -> dict | None:
    """Mask and kernel settings for the packed forward, or None when the architecture cannot be packed.

    `kernel_options` go to FlexAttention: its default 128×128 tile exceeds an A100's shared memory
    once the head dimension reaches 256, and 32×32 tiles still do at 512 (Gemma 4: 256 on sliding
    layers, 512 on global layers), so the tile shrinks with the widest head.
    """
    config = getattr(config, "get_text_config", lambda: config)()
    layer_types = getattr(config, "layer_types", None)
    if layer_types and any(t not in ("full_attention", "sliding_attention") for t in layer_types):
        return None  # e.g. Qwen3.5's linear_attention layers
    if "head_dim" in (getattr(config, "per_layer_attributes", None) or ()):  # transformers >= 5.16
        head_dim = max(config.per_layer_config[i].head_dim for i in range(config.num_hidden_layers))
    else:
        head_dim = max(getattr(config, "head_dim", 0) or 0, getattr(config, "global_head_dim", 0) or 0)
    return {
        "layer_types": layer_types,
        "sliding_window": getattr(config, "sliding_window", None),
        "kernel_options": _flex_kernel_options(head_dim),
    }


def packed_logits_to_keep(packed: PackedGroup, supervised: list[list[int]]) -> tuple[torch.Tensor, torch.Tensor]:
    """Positions (in the packed sequence) whose logits predict a supervised token, and those targets.

    `supervised[i]` lists indices into completion i whose tokens receive loss; the logit that predicts
    completion token j sits at packed position `start + j - 1` (the prompt's last token for j = 0).
    """
    prompt_end = packed.completion_slices[0].start - 1
    keep, targets = [], []
    for sl, positions in zip(packed.completion_slices, supervised):
        for j in positions:
            keep.append(prompt_end if j == 0 else sl.start + j - 1)
            targets.append(packed.input_ids[0, sl.start + j].item())
    return torch.tensor(keep, device=packed.input_ids.device), torch.tensor(targets, device=packed.input_ids.device)


def group_preserving_shuffle(seq_dict: dict[str, Sequence | None], *, group_size: int) -> dict[str, Sequence | None]:
    """Shuffle a generation batch by whole groups so every micro-batch stays one prompt's completions.

    TRL shuffles the generation batch row by row before splitting it into micro-batches, which
    would mix prompts inside a micro-batch and make the packed forward impossible.
    """
    first = next(v for v in seq_dict.values() if v is not None)
    rows = len(first)
    if rows % group_size:
        raise ValueError(f"generation batch of {rows} rows is not a multiple of the group size {group_size}")
    order = torch.randperm(rows // group_size).repeat_interleave(group_size) * group_size
    order = order + torch.arange(rows) % group_size

    def permute(value):
        if value is None or (isinstance(value, torch.Tensor) and value.ndim == 0):
            return value  # scalars ride along unchanged, as in TRL's shuffle
        if isinstance(value, torch.Tensor):
            return value[order]
        return [value[i] for i in order.tolist()]

    return {key: permute(value) for key, value in seq_dict.items()}


def _base(model):
    return model.get_base_model() if hasattr(model, "get_base_model") else model


def head_logps(
    base, hidden: torch.Tensor, targets: torch.Tensor, *, temperature: float = 1.0, chunk: int = 512,
) -> tuple[torch.Tensor, torch.Tensor]:
    """log p(target) and entropy at the given hidden states, through the model's head in fp32.

    The vocabulary projection, the model's logit post-processing (Granite's `logits_scaling`,
    Gemma's `final_logit_softcapping`), the temperature and the log-softmax run in checkpointed
    chunks of `chunk` positions, so at most chunk × vocabulary logits exist at any time (Gemma 4's
    262k vocabulary would otherwise need several GB for one group's supervised positions), and the
    log-softmax is computed in fp32 rather than in the bf16 of the logits.
    """
    config = base.config.get_text_config()
    scaling = getattr(config, "logits_scaling", None)
    softcap = getattr(config, "final_logit_softcapping", None)

    def head(states, labels):
        logits = base.lm_head(states)
        if scaling:
            logits = logits / scaling
        if softcap:
            logits = torch.tanh(logits / softcap) * softcap
        logits = logits.float() / temperature
        lse = torch.logsumexp(logits, dim=-1)
        logps = logits.gather(-1, labels[:, None])[:, 0] - lse
        with torch.no_grad():
            probs = torch.softmax(logits, dim=-1)
            entropy = lse - (probs * logits).sum(-1)
        return logps, entropy

    logps, entropies = [], []
    for start in range(0, targets.numel(), chunk):
        lp, ent = checkpoint(head, hidden[start : start + chunk], targets[start : start + chunk], use_reentrant=False)
        logps.append(lp)
        entropies.append(ent)
    if not logps:
        empty = hidden.new_zeros(0, dtype=torch.float32)
        return empty, empty
    return torch.cat(logps), torch.cat(entropies)


def row_logps(
    model, ids: torch.Tensor, attention_mask: torch.Tensor, keep: torch.Tensor, targets: torch.Tensor, *,
    temperature: float = 1.0, chunk: int = 512, kernel_options: dict | None = None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """One sequence: the transformer body once, then `head_logps` at positions `keep`."""
    base = _base(model)
    hidden = base.model(
        input_ids=ids[None], attention_mask=attention_mask[None], use_cache=False,
        **({"kernel_options": kernel_options} if kernel_options else {}),
    ).last_hidden_state[0][keep]
    return head_logps(base, hidden, targets, temperature=temperature, chunk=chunk)


def segment_logps(
    model, completion: torch.Tensor, segments: Sequence[tuple[list[int], int, int]], supervised: list[int],
    length: int, *, temperature: float = 1.0, checkpointed: bool = False, chunk: int = 512,
) -> tuple[torch.Tensor, torch.Tensor, int]:
    """Log-probs of a row whose actions were sampled from several prompts (an episode cut into segments).

    `completion_ids[start:end]` continues `context` exactly as the sampler saw it, so each segment is one forward
    over `context + completion[start:end]`, scored at its supervised positions. With `checkpointed`, a segment's
    forward is recomputed in backward, so only one segment's activations are alive at a time (the cost is one
    more forward per segment). Returns log-probs and entropies over `length` completion positions (zeros where
    not supervised) and the number of tokens forwarded.
    """
    device = completion.device
    logps = torch.zeros(length, device=device, dtype=torch.float32)
    entropies = torch.zeros_like(logps)
    tokens = 0
    for context, start, end in segments:
        positions = [j for j in supervised if start <= j < end]
        if not positions:
            continue
        ids = torch.cat([torch.tensor(context, device=device, dtype=completion.dtype), completion[start:end]])
        keep = torch.tensor([len(context) + j - start - 1 for j in positions], device=device)
        targets = completion[positions]
        tokens += ids.numel()

        def forward(ids=ids, keep=keep, targets=targets):
            return row_logps(model, ids, torch.ones_like(ids), keep, targets, temperature=temperature, chunk=chunk)

        values, ent = checkpoint(forward, use_reentrant=False) if checkpointed else forward()
        index = torch.tensor(positions, device=device)
        logps = logps.index_put((index,), values)
        entropies[index] = ent.detach()
    return logps, entropies, tokens


def packed_group_logps(
    model, packed: PackedGroup, keep: torch.Tensor, targets: torch.Tensor, *, temperature: float = 1.0,
    kernel_options: dict | None = None, chunk: int = 512,
) -> tuple[torch.Tensor, torch.Tensor]:
    """A packed group: the transformer body once over `prompt + completions`, then `head_logps`."""
    base = _base(model)
    hidden = base.model(
        input_ids=packed.input_ids, position_ids=packed.position_ids, attention_mask=packed.attention_mask,
        use_cache=False, **({"kernel_options": kernel_options} if kernel_options else {}),
    ).last_hidden_state[0][keep]
    return head_logps(base, hidden, targets, temperature=temperature, chunk=chunk)


PACKED_TOKEN_BUDGET = 16384  # packed tokens per forward; a 40 GB card fits ~20k with the chunked head


def split_by_budget(prompt_len: int, completions: list[list[int]], budget: int = PACKED_TOKEN_BUDGET) -> list[list[int]]:
    """Indices of completions per sub-group so that prompt + completions stays under `budget` tokens.

    A group of eight 2.5k-token completions on an 8.5k prompt is ~28k packed tokens, which the
    backward pass cannot hold; two sub-groups of four cost one extra prompt forward and fit. A single
    completion that exceeds the budget on its own forms its own sub-group.
    """
    groups: list[list[int]] = []
    current: list[int] = []
    size = prompt_len
    for index, completion in enumerate(completions):
        if current and size + len(completion) > budget:
            groups.append(current)
            current, size = [], prompt_len
        current.append(index)
        size += len(completion)
    if current:
        groups.append(current)
    return groups
