"""Two-GPU GRPO: the mailbox between the trainer and the rollout worker (no GPU, no vLLM)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from neuroagent.harness import ClinicalPolicyLoop, ModelTurn
from neuroagent.training import remote_rollout as rr
from neuroagent.training.records import TurnRecord
from neuroagent_schemas import ToolAction

from test_policy_harness import FakeModel, assessment, context, load_case

SPEC = {
    "model_key": "qwen3.5-27b", "dataset_version": "x", "request": {"temperature": 0.7, "chat_template_kwargs": {"enable_thinking": False}},
    "concurrent_episodes": 16, "max_completion_tokens": 4096, "max_turns": 12, "max_cost_usd": None,
    "max_model_len": 32768, "lora_rank": 16,
}


def played(case):
    loop = ClinicalPolicyLoop()
    model = FakeModel([ModelTurn(action=ToolAction(tool_name="analyze_eeg")), ModelTurn(action=assessment())])
    episode = loop.run(context(loop, model))
    record = TurnRecord(
        prompt_text="p", prompt_ids=[1, 2], token_ids=[3, 4], logprobs=[-0.5, -0.25], raw_text="r",
        messages=[{"role": "user", "content": "x"}], tools=[], finish_reason="stop",
    )
    return episode, [record]


class FakePolicy:
    def save_pretrained(self, path):
        Path(path).mkdir(parents=True)
        Path(path, "adapter_config.json").write_text("{}")
        Path(path, "adapter_model.safetensors").write_bytes(b"w")


def start_worker(box_root, cases, play):
    done = threading.Event()
    thread = threading.Thread(
        target=rr.serve, args=(rr.Mailbox(box_root), cases, play), kwargs={"poll_seconds": 0.01, "stop": done.is_set},
        daemon=True,
    )
    thread.start()
    return done, thread


def test_episodes_and_records_survive_the_round_trip():
    episode, records = played(load_case())
    [(back, back_records)] = rr.decode_episodes(rr.encode_episodes([(episode, records)]))
    assert back.model_dump_json() == episode.model_dump_json()
    assert back_records == records


def test_a_step_goes_through_the_mailbox_in_case_order(tmp_path):
    case = load_case()
    seen = {}

    def play(batch, adapter, lora_id):
        seen.update(adapter=adapter, lora_id=lora_id, files=sorted(p.name for p in adapter.iterdir()))
        return [played(c) for c in batch], {"engine_steps": 3, "max_inflight": 2, "rollout_seconds": 1.0, "adapter_load_seconds": 0.1}

    remote = rr.RemoteRollouts(tmp_path, SPEC, poll_seconds=0.01)
    assert rr.read_json(tmp_path / rr.ENGINE_FILE) == SPEC
    done, thread = start_worker(tmp_path, {case.case_id: case}, play)
    try:
        remote.publish_adapter(FakePolicy())
        episodes, stats = remote.rollout(7, [case, case], timeout=10)
    finally:
        done.set()
        thread.join(5)
    assert [e.events[0].case_id for e, _ in episodes] == [case.case_id] * 2
    assert seen["adapter"] == tmp_path / "adapters" / "sync-0000"
    assert seen["files"] == ["adapter_config.json", "adapter_model.safetensors"]
    assert stats["engine_steps"] == 3 and stats["wait_seconds"] >= 0
    assert stats["template_kwargs"] == {"enable_thinking": False}
    assert not list(tmp_path.rglob("*.tmp"))  # every write was atomic


def test_the_worker_refuses_cases_that_differ_from_the_trainers(tmp_path):
    case = load_case()
    worker_case = case.model_copy(update={"metadata": {**case.metadata, "edited": True}})
    assert rr.case_hash(worker_case) != rr.case_hash(case)
    remote = rr.RemoteRollouts(tmp_path, SPEC, poll_seconds=0.01)
    remote.publish_adapter(FakePolicy())
    done, thread = start_worker(tmp_path, {case.case_id: worker_case}, lambda *a: pytest.fail("must not play"))
    try:
        with pytest.raises(RuntimeError, match="differ from the trainer"):
            remote.rollout(0, [case], timeout=10)
    finally:
        done.set()
        thread.join(5)


def test_a_request_left_by_a_restarted_trainer_is_skipped(tmp_path):
    box = rr.Mailbox(tmp_path)
    rr.write_json(box.requests / "step-00001-old.json", {"id": "step-00001-old"})
    rr.write_json(box.requests / "step-00002-new.json", {"id": "step-00002-new"})
    handled = []

    def fake_handle(box_, path, cases, play, lora_id):
        handled.append(path.stem)
        rr.write_json(box_.result_path(path.stem), {"id": path.stem, "episodes": [], "stats": {}}, compress=True)

    original = rr.handle
    rr.handle = fake_handle
    try:
        calls = iter([False, True])
        rr.serve(box, {}, None, poll_seconds=0.01, stop=lambda: next(calls))
    finally:
        rr.handle = original
    assert handled == ["step-00002-new"]
    assert "skipped" in rr.read_json(box.result_path("step-00001-old"))["error"]


def test_engine_arguments_are_the_colocated_engines_plus_lora():
    kwargs = rr.engine_kwargs(SPEC, gpu_memory_utilization=0.9, multimodal=True)
    assert kwargs == {
        "model": "Qwen/Qwen3.5-27B", "tensor_parallel_size": 1, "gpu_memory_utilization": 0.9, "max_model_len": 32768,
        "max_num_seqs": 16, "seed": 0, "max_num_batched_tokens": 16384, "logprobs_mode": "processed_logprobs",
        "enable_lora": True, "max_lora_rank": 16, "max_loras": 1, "language_model_only": True,
        "enable_prefix_caching": True,
    }
