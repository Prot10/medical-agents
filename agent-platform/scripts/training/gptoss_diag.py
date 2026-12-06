"""gpt-oss-120b format diagnosis (Andrea, 5 Dec 2026): why the untrained run completes no episode, and which of three
documented ways of serving it lets the model act in the harness. Diagnostic only, never a paper row.

Variants, all through the unchanged benchmark, profile and retry budget (``max_invalid_actions``), on validation cases:
  none       Chat Completions as every other model (what the smoke run of 3 Dec did).
  reasoning  Chat Completions, with the chain of thought of every tool-calling turn passed back as the ``reasoning``
             field of that assistant message until the final answer. OpenAI, "How to handle the raw chain of thought
             in gpt-oss" (Chat Completions follow the OpenRouter convention, field ``reasoning``) and "OpenAI harmony
             response format" (pass the previous CoT back after a tool call); vLLM 0.32 reads that field
             (entrypoints/openai/parser/harmony_utils.py::parse_chat_input_to_harmony_message).
  responses  vLLM's Responses API, where the harmony output is parsed natively (no chat tool-call parser): every
             request is stateless (store false); reasoning items of tool-calling turns are sent back, as above.
Every request and raw response is appended to OUTPUT/raw.jsonl.

Usage: python gptoss_diag.py VARIANT OUTPUT --cases ID ... [--seed 0] [--concurrency 10] [--base-url URL --model NAME]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

from openai.types.chat import ChatCompletion

from neuroagent.llm import client as C

LOCK = threading.Lock()
REASONING: dict[str, str] = {}


def _calls_key(calls: list[dict[str, Any]]) -> str:
    def args(a):
        try:
            return json.loads(a) if isinstance(a, str) else a
        except json.JSONDecodeError:
            return a

    return json.dumps([(c["function"]["name"], args(c["function"]["arguments"])) for c in calls], sort_keys=True)


def _turn_key(messages: list[dict[str, Any]], assistant_index: int, calls: list[dict[str, Any]]) -> str:
    """Episode (first user message), position among assistant turns, and the calls: one tool-calling turn."""
    first_user = next((str(m.get("content")) for m in messages if m.get("role") == "user"), "")
    h = hashlib.sha1(first_user.encode()).hexdigest()
    return f"{h}|{assistant_index}|{_calls_key(calls)}"


def _remember(messages, calls, reasoning) -> None:
    if calls and reasoning:
        n = sum(1 for m in messages if m.get("role") == "assistant")
        with LOCK:
            REASONING[_turn_key(messages, n, calls)] = reasoning


def _recall(messages, index, message) -> str | None:
    return REASONING.get(_turn_key(messages, index, message["tool_calls"])) if message.get("tool_calls") else None


def _after_last_final(messages) -> int:
    """Index after the last assistant message without tool calls: reasoning before it is dropped (harmony rule)."""
    last = -1
    for i, m in enumerate(messages):
        if m.get("role") == "assistant" and not m.get("tool_calls"):
            last = i
    return last + 1


def chat_with_reasoning(create, kw):
    messages, out, injected, k = kw["messages"], [], 0, 0
    start = _after_last_final(messages)
    for i, m in enumerate(messages):
        if m.get("role") == "assistant":
            r = _recall(messages, k, m) if i >= start else None
            if r:
                m = {**m, "reasoning": r}
                injected += 1
            k += 1
        out.append(m)
    response = create(**{**kw, "messages": out})
    d = response.choices[0].message.model_dump()
    _remember(messages, d.get("tool_calls"), d.get("reasoning") or d.get("reasoning_content"))
    return response, injected


def via_responses(client, kw):
    """One Chat Completions request as a stateless Responses request; the answer mapped back to a ChatCompletion."""
    messages, items, k, injected = kw["messages"], [], 0, 0
    start = _after_last_final(messages)
    for i, m in enumerate(messages):
        role = m.get("role")
        if role == "assistant":
            if m.get("tool_calls"):
                r = _recall(messages, k, m) if i >= start else None
                if r:
                    items.append({"type": "reasoning", "id": f"rs_{i}", "summary": [],
                                  "content": [{"type": "reasoning_text", "text": r}]})
                    injected += 1
                for c in m["tool_calls"]:
                    items.append({"type": "function_call", "call_id": c["id"], "name": c["function"]["name"],
                                  "arguments": c["function"]["arguments"]})
            if m.get("content"):
                items.append({"type": "message", "role": "assistant", "content": m["content"]})
            k += 1
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": str(m["content"])})
        else:
            items.append({"type": "message", "role": role, "content": m["content"]})
    tools = [{"type": "function", "name": t["function"]["name"], "description": t["function"].get("description", ""),
              "parameters": t["function"].get("parameters", {})} for t in kw.get("tools", [])]
    extra = dict(kw.get("extra_body") or {})
    effort = extra.pop("reasoning_effort", None)
    body = {"model": kw["model"], "input": items, "tools": tools, "tool_choice": kw.get("tool_choice", "auto"),
            "store": False, "max_output_tokens": kw.get("max_tokens"), "temperature": kw.get("temperature"),
            "top_p": kw.get("top_p"), **({"reasoning": {"effort": effort}} if effort else {}), **extra}
    raw = client.post("/responses", body=body, cast_to=object)
    content, calls, reasoning = [], [], []
    for item in raw.get("output", []):
        if item["type"] == "message":
            content += [c.get("text", "") for c in item.get("content", [])]
        elif item["type"] == "function_call":
            calls.append({"id": item["call_id"], "type": "function",
                          "function": {"name": item["name"], "arguments": item["arguments"]}})
        elif item["type"] == "reasoning":
            reasoning += [c.get("text", "") for c in item.get("content") or []]
    _remember(messages, calls, "\n".join(reasoning))
    usage = raw.get("usage") or {}
    response = ChatCompletion.model_validate({
        "id": raw.get("id", "resp"), "object": "chat.completion", "created": int(time.time()), "model": kw["model"],
        "choices": [{"index": 0, "finish_reason": "tool_calls" if calls else "stop",
                     "message": {"role": "assistant", "content": "".join(content) or None, "tool_calls": calls or None}}],
        "usage": {"prompt_tokens": usage.get("input_tokens", 0), "completion_tokens": usage.get("output_tokens", 0),
                  "total_tokens": usage.get("total_tokens", 0)}})
    return response, injected, raw


def install(variant: str, log: Path, base_url: str | None, model: str | None, api_key: str | None) -> None:
    orig_init = C.LLMClient.__init__

    def init(self, **kwargs):
        if base_url:
            kwargs.update(base_url=base_url, api_key=api_key or "not-needed", model=model or kwargs["model"])
        orig_init(self, **kwargs)
        create = self.client.chat.completions.create

        def logged(**kw):
            raw, error = None, None
            try:
                if variant == "none":
                    response, injected = create(**kw), 0
                elif variant == "reasoning":
                    response, injected = chat_with_reasoning(create, kw)
                else:
                    response, injected, raw = via_responses(self.client, kw)
            except Exception as exc:  # logged, then raised to the harness as before
                error = repr(exc)[:2000]
                raise
            finally:
                rec = {"variant": variant, "n_msgs": len(kw["messages"]), "last": str(kw["messages"][-1].get("content"))[:400],
                       "error": error}
                if error is None:
                    rec.update(injected=injected, finish=response.choices[0].finish_reason,
                               message=response.choices[0].message.model_dump(), raw=raw)
                with LOCK, log.open("a") as f:
                    f.write(json.dumps(rec, default=str) + "\n")
            return response

        self.client.chat.completions.create = logged

    C.LLMClient.__init__ = init


def summarize(dirs: list[Path]) -> None:
    """Per variant: completion, why actions were rejected, how runs ended, server errors (from raw.jsonl)."""
    import collections  # noqa: PLC0415
    import re  # noqa: PLC0415

    report = {}
    for d in dirs:
        rejected, ends, done, total = collections.Counter(), collections.Counter(), 0, 0
        for f in sorted((d / "run").rglob("episodes/*.json")):
            total += 1
            for x in json.loads(f.read_text()).get("events", []):
                if x["type"] == "action.rejected":
                    r = x.get("reason", "")
                    if "no function call" in r:
                        rejected["text answer, no tool call"] += 1
                    elif "validation error" in r:
                        for loc, msg in re.findall(r"\n(\S+)\n  (.*?) \[type", r):
                            rejected["schema: " + re.sub(r"\.\d+\.", ".N.", loc) + " -> " + msg[:60]] += 1
                    else:
                        rejected["other: " + r[:100]] += 1
                if x["type"] in ("run.failed", "run.completed"):
                    done += x["type"] == "run.completed"
                    ends[x["type"] + " " + str(x.get("reason") or "") + " " + str(x.get("message", ""))[:100]] += 1
        raw = [json.loads(line) for line in (d / "raw.jsonl").open()] if (d / "raw.jsonl").exists() else []
        errors = collections.Counter(re.sub(r"\s+", " ", r["error"])[:160] for r in raw if r.get("error"))
        report[d.name] = {"episodes": total, "completed": done, "requests": len(raw),
                          "reasoning_passed_back": sum(r.get("injected") or 0 for r in raw),
                          "rejected": rejected.most_common(), "ends": ends.most_common(), "server_errors": errors.most_common()}
    print(json.dumps(report, indent=1))


def main() -> None:
    import sys  # noqa: PLC0415

    if sys.argv[1:2] == ["summary"]:
        summarize([Path(x) for x in sys.argv[2:]])
        return
    p = argparse.ArgumentParser()
    p.add_argument("variant", choices=["none", "reasoning", "responses"])
    p.add_argument("output", type=Path)
    p.add_argument("--cases", nargs="+", required=True)
    p.add_argument("--seed", default="0")
    p.add_argument("--concurrency", default="10")
    p.add_argument("--profile", default="policy-gpt-oss-120b")
    p.add_argument("--base-url")
    p.add_argument("--model")
    p.add_argument("--api-key-file")
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    key = Path(a.api_key_file).expanduser().read_text().strip() if a.api_key_file else None
    install(a.variant, a.output / "raw.jsonl", a.base_url, a.model, key)
    from neuroagent.evaluation import benchmark  # noqa: PLC0415

    benchmark.main(["--profile", a.profile, "--cases", *a.cases, "--seed", a.seed, "--concurrency", a.concurrency,
                    "--allow-draft-policies", "--output", str(a.output / "run")])


if __name__ == "__main__":
    main()
