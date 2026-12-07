"""gpt-oss-120b's final assessment written as JSON text (Andrea, 7 Dec 2026); every other model is unchanged."""

from __future__ import annotations

import json

import pytest
from neuroagent.harness import ActionDecodeError, MemoryEpisodeStore, NativeToolModelAdapter
from neuroagent.harness.context import SUBMIT_NAME
from neuroagent.llm.client import LLMResponse, LLMToolCall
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


def turn(content: str, *, text_assessment: bool, drop_word_confidence: bool = False):
    adapter = NativeToolModelAdapter(
        Client(content), text_assessment=text_assessment, drop_word_confidence=drop_word_confidence
    )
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


def test_only_gpt_oss_has_the_flags():
    for flag in ("text_assessment", "drop_word_confidence"):
        assert [entry["key"] for entry in AVAILABLE_MODELS if entry.get(flag)] == ["gpt-oss-120b"]


def with_differential(*confidences):
    arguments = assessment().model_dump(exclude={"type"})
    arguments["differential"] = [{"diagnosis": f"d{i}", "confidence": c} for i, c in enumerate(confidences)]
    return arguments


def test_word_confidence_in_the_differential_is_dropped_only_with_the_flag():
    text = json.dumps(with_differential("low", 0.2, "0.1", "moderate"))
    with pytest.raises(ActionDecodeError, match="valid number"):
        turn(text, text_assessment=True)
    result = turn(text, text_assessment=True, drop_word_confidence=True)
    assert [h.diagnosis for h in result.action.differential] == ["d0", "d1", "d2", "d3"]
    assert [h.confidence for h in result.action.differential] == [None, 0.2, 0.1, None]
    assert result.action.confidence == 0.9  # the main confidence is untouched
    assert result.plugin_payload == {"adapter.text_assessment": True, "adapter.dropped_confidence": 2}


def test_word_confidence_is_dropped_in_a_submit_call_too():
    class CallClient(Client):
        def chat(self, messages, *, tools, tool_choice):
            call = LLMToolCall(id="c1", name=SUBMIT_NAME, arguments=with_differential("high"))
            return LLMResponse(content="", tool_calls=[call])

    adapter = NativeToolModelAdapter(CallClient(""), drop_word_confidence=True)
    result = adapter.next_action(case=load_case(), episode=MemoryEpisodeStore().load(), allowed_tools=[])
    assert result.action.differential[0].confidence is None
    assert result.plugin_payload == {"adapter.dropped_confidence": 1}


def test_a_word_main_confidence_is_still_invalid():
    arguments = with_differential(0.1)
    arguments["confidence"] = "high"
    with pytest.raises(ActionDecodeError):
        turn(json.dumps(arguments), text_assessment=True, drop_word_confidence=True)
