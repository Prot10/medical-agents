"""What the rollout engine returns for one turn; light enough to import without torch or vLLM."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class TurnRecord:
    prompt_text: str
    prompt_ids: list[int]
    token_ids: list[int]
    logprobs: list[float]
    raw_text: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    finish_reason: str
