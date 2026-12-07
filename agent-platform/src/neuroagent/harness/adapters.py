"""Model adapter that normalizes native tool calling into one typed clinical action."""

from __future__ import annotations

import json
from typing import Any

from neuroagent_schemas import ClinicalAction, SubmitAssessment, ToolAction
from pydantic import ValidationError

from ..llm.client import LLMClient, LLMResponseDecodeError
from .context import SUBMIT_NAME, transcript
from .interfaces import ModelTurn


class ActionDecodeError(ValueError):
    """The provider response cannot be normalized into exactly one allowed action."""


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve local ``$ref`` pointers so the schema can be embedded as a tool definition."""
    definitions = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(definitions[node["$ref"].rsplit("/", 1)[-1]])
            return {key: resolve(value) for key, value in node.items() if key != "$defs"}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(schema)


_SUBMIT_SCHEMA = _inline_refs(SubmitAssessment.model_json_schema())
_SUBMIT_PARAMETERS = {
    **_SUBMIT_SCHEMA,
    "properties": {k: v for k, v in _SUBMIT_SCHEMA["properties"].items() if k != "type"},
    "required": [k for k in _SUBMIT_SCHEMA["required"] if k != "type"],
}
_SUBMIT_PARAMETERS.pop("title", None)

SUBMIT_TOOL = {
    "type": "function",
    "function": {
        "name": SUBMIT_NAME,
        "description": "Finish the encounter with the structured clinical assessment.",
        "parameters": _SUBMIT_PARAMETERS,
    },
}


_JSON_TYPES = {"array": list, "object": dict, "boolean": bool, "integer": int, "number": (int, float)}


def _decode_text_values(arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments with each value written as text decoded to the type its schema asks for.

    Llama 3.3 writes lists and booleans as strings (``"[\\"a\\"]"``, ``"true"``) in most calls. A value
    is decoded only when the schema's single declared type is not string and the text is JSON of
    exactly that type; anything else is left for validation to reject. Same rule for every model.
    """
    decoded = dict(arguments)
    for name, value in arguments.items():
        expected = schema.get("properties", {}).get(name, {}).get("type")
        if not isinstance(value, str) or not isinstance(expected, str) or expected not in _JSON_TYPES:
            continue
        try:
            parsed = json.loads(value.strip().lower() if expected == "boolean" else value)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, _JSON_TYPES[expected]) and (expected == "boolean" or not isinstance(parsed, bool)):
            decoded[name] = parsed
    return decoded


def _usage(response: Any, key: str) -> int:
    return int(response.usage.get(key, 0))


def _drop_word_confidence(arguments: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Remove each differential confidence that is a string Pydantic cannot read as a number."""
    differential = arguments.get("differential")
    if not isinstance(differential, list):
        return arguments, 0
    dropped, kept = 0, []
    for item in differential:
        if isinstance(item, dict) and isinstance(item.get("confidence"), str):
            try:
                float(item["confidence"])
            except ValueError:
                item = {key: value for key, value in item.items() if key != "confidence"}
                dropped += 1
        kept.append(item)
    return {**arguments, "differential": kept}, dropped


def _final_turn(correction: str | None) -> str:
    """Models given full evidence tend to conclude in prose; the final turn must say what to call."""
    instruction = "This is the final turn: call submit_assessment now with the structured assessment."
    return f"{correction} {instruction}" if correction else instruction


def _validate(action: ClinicalAction, allowed: set[str], *, require_assessment: bool) -> None:
    if isinstance(action, ToolAction):
        if require_assessment:
            raise ActionDecodeError("a final assessment is required on this turn")
        if action.tool_name not in allowed:
            raise ActionDecodeError(
                f"tool {action.tool_name!r} does not exist; available tools: {sorted(allowed)}"
            )


class NativeToolModelAdapter:
    adapter_id = "native-tools"

    def __init__(
        self, client: LLMClient, *, text_assessment: bool = False, drop_word_confidence: bool = False
    ) -> None:
        self.client = client
        self.model_id = client.model
        # gpt-oss-120b only (Andrea, 7 Dec 2026): it orders tests with function calls but writes its final
        # assessment as a JSON object in the message text; that text, parsed as is, is its assessment.
        self.text_assessment = text_assessment
        # gpt-oss-120b only (Andrea, 7 Dec 2026): a differential confidence written as a word ("low") is dropped,
        # the hypothesis kept; the field is optional and no score reads it.
        self.drop_word_confidence = drop_word_confidence

    def next_action(
        self,
        *,
        case,
        episode,
        allowed_tools: list[dict[str, Any]],
        require_assessment: bool = False,
        react: bool = False,
        narrative: bool = False,
        free_order: bool = False,
        rules: bool = False,
        correction: str | None = None,
    ) -> ModelTurn:
        # The catalogue is identical on every turn so the rendered transcript chains as prefixes
        # (training sequences depend on it); the final turn is enforced by instruction and validation.
        tools = [*allowed_tools, SUBMIT_TOOL]
        if require_assessment:
            correction = _final_turn(correction)
        # ``auto`` rather than ``required``: vLLM's required-mode grammar suppressed all assistant
        # content (so the ReAct rationale never appeared) and still allowed several calls at once
        # (measured on Qwen3.5-9B, vLLM 0.23). A text-only reply is an invalid action and is
        # retried with a correction like any other decode failure.
        try:
            response = self.client.chat(
                transcript(
                    case,
                    episode,
                    react=react,
                    narrative=narrative,
                    free_order=free_order,
                    rules=rules,
                    correction=correction,
                ),
                tools=tools,
                tool_choice="auto",
            )
        except LLMResponseDecodeError as exc:
            raise ActionDecodeError(str(exc)) from exc
        calls = response.tool_calls
        if not calls and self.text_assessment and response.content:
            return self._text_assessment(response)
        if not calls:
            raise ActionDecodeError(
                "no function call in the response; a prose answer is not an action"
                + (f" (response began: {response.content[:160]!r})" if response.content else "")
            )
        if len(calls) != 1:
            raise ActionDecodeError(f"expected exactly one function call, received {len(calls)}")
        call = calls[0]
        schemas = {item["function"]["name"]: item["function"]["parameters"] for item in tools}
        arguments = _decode_text_values(call.arguments, schemas.get(call.name, {}))
        dropped = 0
        if call.name == SUBMIT_NAME and self.drop_word_confidence:
            arguments, dropped = _drop_word_confidence(arguments)
        try:
            action = (
                SubmitAssessment(**arguments)
                if call.name == SUBMIT_NAME
                else ToolAction(tool_name=call.name, arguments=arguments)
            )
        except ValidationError as exc:
            raise ActionDecodeError(str(exc)) from exc
        _validate(
            action,
            {item["function"]["name"] for item in allowed_tools},
            require_assessment=require_assessment,
        )
        payload = {}
        if dropped:
            payload["adapter.dropped_confidence"] = dropped
        if react and response.content and response.content.strip():
            payload["react.rationale"] = response.content.strip()
        return ModelTurn(
            action=action,
            prompt_tokens=_usage(response, "prompt_tokens"),
            completion_tokens=_usage(response, "completion_tokens"),
            latency_seconds=response.latency_seconds,
            plugin_payload=payload,
        )

    def _text_assessment(self, response: Any) -> ModelTurn:
        """The message text as the assessment: one JSON object with the submit_assessment arguments.

        Nothing is repaired: text that is not such an object, or fails the schema, is an invalid action.
        """
        try:
            arguments = json.loads(response.content.strip())
        except json.JSONDecodeError as exc:
            raise ActionDecodeError(
                "no function call in the response and the text is not a JSON assessment "
                f"(response began: {response.content[:160]!r})"
            ) from exc
        if not isinstance(arguments, dict):
            raise ActionDecodeError("no function call in the response and the text is not a JSON object")
        arguments, dropped = _decode_text_values(arguments, _SUBMIT_PARAMETERS), 0
        if self.drop_word_confidence:
            arguments, dropped = _drop_word_confidence(arguments)
        try:
            action = SubmitAssessment(**arguments)
        except ValidationError as exc:
            raise ActionDecodeError(str(exc)) from exc
        payload: dict[str, Any] = {"adapter.text_assessment": True}
        if dropped:
            payload["adapter.dropped_confidence"] = dropped
        return ModelTurn(
            action=action,
            prompt_tokens=_usage(response, "prompt_tokens"),
            completion_tokens=_usage(response, "completion_tokens"),
            latency_seconds=response.latency_seconds,
            plugin_payload=payload,
        )

    def discuss(self, messages: list[dict[str, Any]], *, max_tokens: int) -> tuple[str, int, int]:
        """One text-only reply (no tool catalogue): a role's contribution in the multi-agent panel.

        Returns the text and its prompt and completion token counts.
        """
        response = self.client.chat(messages, max_tokens=max_tokens)
        return (
            (response.content or "").strip(),
            _usage(response, "prompt_tokens"),
            _usage(response, "completion_tokens"),
        )
