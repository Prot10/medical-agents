"""gpt-oss-120b's final assessment written as JSON text (Andrea, 7 Dec 2026); every other model is unchanged."""

from __future__ import annotations

import json

import pytest
from neuroagent.harness import ActionDecodeError, MemoryEpisodeStore, NativeToolModelAdapter
from neuroagent.llm.client import LLMResponse
from neuroagent.model_registry import AVAILABLE_MODELS
from neuroagent_schemas import SubmitAssessment

from test_policy_harness import assessment, load_case

TEXT = json.dumps(assessment().model_dump(exclude={"type"}))


class Client:
    model = "fake/model"

    def __init__(self, content: str) -> None:
        self.content = content

    def chat(self, messages, *, tools, tool_choice):
        return LLMResponse(content=self.content, tool_calls=[])


def turn(content: str, *, text_assessment: bool):
    adapter = NativeToolModelAdapter(Client(content), text_assessment=text_assessment)
    return adapter.next_action(case=load_case(), episode=MemoryEpisodeStore().load(), allowed_tools=[])


def test_json_text_is_the_assessment_only_when_the_model_allows_it():
    result = turn(TEXT, text_assessment=True)
    assert isinstance(result.action, SubmitAssessment)
    assert result.action.primary_diagnosis == "status epilepticus"
    assert result.plugin_payload == {"adapter.text_assessment": True}
    with pytest.raises(ActionDecodeError, match="prose answer is not an action"):
        turn(TEXT, text_assessment=False)


@pytest.mark.parametrize(
    "content",
    [
        "**Primary diagnosis**: status epilepticus",  # prose
        "```json\n" + TEXT + "\n```",  # fenced: not repaired
        json.dumps({"primary_diagnosis": "status epilepticus", "confidence": "high"}),  # schema
        "[]",
    ],
)
def test_nothing_is_repaired(content):
    with pytest.raises(ActionDecodeError):
        turn(content, text_assessment=True)


def test_only_gpt_oss_has_the_flag():
    assert [entry["key"] for entry in AVAILABLE_MODELS if entry.get("text_assessment")] == ["gpt-oss-120b"]
