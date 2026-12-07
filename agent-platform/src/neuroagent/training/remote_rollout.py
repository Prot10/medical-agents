"""GRPO on two GPUs: rollouts on one card, training on another, through a shared EOS directory.

The one-GPU trainer (`train_grpo.py`) plays every rollout on a vLLM engine colocated in the training
process. A 27B model does not fit twice on one card, so for it the two halves run on two machines
(Andrea, 7 Dec 2026): the trainer on the RTX PRO 6000 (ml.cern.ch), the rollout engine on an H100
(HTCondor). The two hosts share nothing but EOS, so they talk through files in one directory, the
mailbox; no network link between them is assumed.

Per optimizer step, synchronously (the trainer waits, so every rollout is sampled with the current
adapter, as on one GPU):

1. the trainer saves its LoRA adapter to ``adapters/sync-NNNN/`` (where the one-GPU run merged it into
   the colocated engine's weights);
2. it writes ``requests/<id>.json``: the case ids of the step in order, a hash of each case, the adapter;
3. the worker loads the adapter as a LoRA of its engine, plays the episodes with the unchanged
   benchmark loop (`run_episodes` + `BatchedEngineClient`, as the colocated run does) and writes
   ``results/<id>.json.gz``: every episode and every turn's tokens and sampler log-probs;
4. the trainer reads them and goes on exactly as after a colocated rollout (`rollout_func`).

The worker's engine is built with the colocated engine's arguments (TRL's `VLLMGeneration` plus our
`EngineLLM`), from ``engine.json`` that the trainer writes; LoRA serving is the only addition.
Writes are atomic (temporary name, then rename). Weights stay on EOS (the mailbox must be under /eos/).

Worker, on the rollout GPU:

    python -m neuroagent.training.remote_rollout --mailbox /eos/.../grpo-27b/mailbox
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import shutil
import signal
import sys
import time
import traceback
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from neuroagent_schemas import ClinicalEpisode, NeuroBenchCase

from .records import TurnRecord

logger = logging.getLogger(__name__)

POLL_SECONDS = 5.0
ENGINE_FILE = "engine.json"


def case_hash(case: NeuroBenchCase) -> str:
    return hashlib.sha256(case.model_dump_json().encode()).hexdigest()


def write_json(path: Path, payload: Any, *, compress: bool = False) -> None:
    """Atomic write: readers on the other host see the whole file or nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    data = json.dumps(payload).encode()
    tmp.write_bytes(gzip.compress(data) if compress else data)
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data)


def encode_episodes(episodes) -> list[dict[str, Any]]:
    return [{"episode": episode.model_dump_json(), "records": [asdict(r) for r in records]} for episode, records in episodes]


def decode_episodes(rows: list[dict[str, Any]]):
    return [
        (ClinicalEpisode.model_validate_json(row["episode"]), [TurnRecord(**record) for record in row["records"]])
        for row in rows
    ]


class Mailbox:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.requests = self.root / "requests"
        self.results = self.root / "results"
        self.adapters = self.root / "adapters"

    def result_path(self, request_id: str) -> Path:
        return self.results / f"{request_id}.json.gz"

    def pending(self) -> list[Path]:
        """Requests without a result, oldest first."""
        if not self.requests.is_dir():
            return []
        found = [p for p in self.requests.glob("*.json") if not self.result_path(p.stem).exists()]
        return sorted(found, key=lambda p: p.name)


# --------------------------------------------------------------------------------------------------
# Trainer side
# --------------------------------------------------------------------------------------------------


class RemoteRollouts:
    """Used by `train_grpo.build_trainer` in place of the colocated engine."""

    def __init__(self, root: str | Path, spec: dict[str, Any], *, poll_seconds: float = POLL_SECONDS) -> None:
        self.box = Mailbox(root)
        self.box.root.mkdir(parents=True, exist_ok=True)
        self.spec = spec
        self.poll_seconds = poll_seconds
        self.adapter: Path | None = None
        self._syncs = len(list(self.box.adapters.glob("sync-*"))) if self.box.adapters.is_dir() else 0
        write_json(self.box.root / ENGINE_FILE, spec)

    def publish_adapter(self, model) -> float:
        """Save the policy's LoRA adapter for the next rollout; returns the seconds it took."""
        started = time.perf_counter()
        target = self.box.adapters / f"sync-{self._syncs:04d}"
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        model.save_pretrained(str(tmp))
        os.replace(tmp, target)
        self._syncs += 1
        self.adapter = target
        return time.perf_counter() - started

    def rollout(self, step: int, cases: list[NeuroBenchCase], *, timeout: float | None = None):
        if self.adapter is None:
            raise RuntimeError("no adapter published before the rollout; sync_weights did not run")
        request_id = f"step-{step:05d}-{uuid.uuid4().hex[:8]}"
        write_json(
            self.box.requests / f"{request_id}.json",
            {
                "id": request_id,
                "step": step,
                "case_ids": [case.case_id for case in cases],
                "case_hashes": {case.case_id: case_hash(case) for case in cases},
                "adapter": str(self.adapter),
                "written": time.time(),
            },
        )
        started = time.perf_counter()
        result_path = self.box.result_path(request_id)
        last_note = started
        while not result_path.exists():
            if timeout is not None and time.perf_counter() - started > timeout:
                raise TimeoutError(f"no rollout result for {request_id} after {timeout:.0f} s")
            if time.perf_counter() - last_note > 600:
                beat = self.box.root / "worker_heartbeat.json"
                logger.warning("waiting for %s; worker heartbeat %s", request_id, read_json(beat) if beat.exists() else "none")
                last_note = time.perf_counter()
            time.sleep(self.poll_seconds)
        result = read_json(result_path)
        if result.get("error"):
            raise RuntimeError(f"rollout worker failed on {request_id}:\n{result['error']}")
        if result["stats"].get("adapter") != str(self.adapter):
            raise RuntimeError(f"rollout {request_id} used adapter {result['stats'].get('adapter')}, not {self.adapter}")
        episodes = decode_episodes(result["episodes"])
        if [episode.events[0].case_id for episode, _ in episodes] != [case.case_id for case in cases]:
            raise RuntimeError(f"rollout result {request_id} does not follow the requested case order")
        stats = {k: v for k, v in result["stats"].items() if k not in ("adapter",)}
        stats["wait_seconds"] = time.perf_counter() - started
        stats["template_kwargs"] = dict(self.spec["request"].get("chat_template_kwargs", {}))
        return episodes, stats


# --------------------------------------------------------------------------------------------------
# Worker side
# --------------------------------------------------------------------------------------------------


def engine_kwargs(spec: dict[str, Any], *, gpu_memory_utilization: float, multimodal: bool) -> dict[str, Any]:
    """The colocated engine's arguments (TRL 1.17 `VLLMGeneration._init_vllm` and our `EngineLLM`), plus LoRA."""
    from ..model_registry import KEY_TO_MODEL

    entry = KEY_TO_MODEL[spec["model_key"]]
    kwargs: dict[str, Any] = {
        "model": entry["hf_model_id"],
        "tensor_parallel_size": 1,
        "gpu_memory_utilization": gpu_memory_utilization,
        "max_model_len": spec["max_model_len"],
        "max_num_seqs": spec["concurrent_episodes"],
        "seed": 0,  # TRL: process_index // tensor_parallel_size, 0 on one GPU
        "max_num_batched_tokens": 16384,  # EngineLLM
        "logprobs_mode": "processed_logprobs",  # TRL: temperature and logit processing reach the IS log-probs
        # The trainer's adapter is applied as a LoRA instead of being merged into the weights (one copy of
        # the 27B on this card, no weight transfer between hosts); the rank is the trainer's LoraConfig.
        "enable_lora": True,
        "max_lora_rank": spec["lora_rank"],
        "max_loras": 1,
    }
    if multimodal:
        kwargs["language_model_only"] = True  # EngineLLM: rollouts are text
    kwargs.update(entry.get("engine_kwargs", {}))
    return kwargs


Player = Callable[[list[NeuroBenchCase], Path, int], tuple[list, dict[str, Any]]]


def handle(box: Mailbox, request_path: Path, cases: dict[str, NeuroBenchCase], play: Player, lora_id: int) -> None:
    request = read_json(request_path)
    result_path = box.result_path(request["id"])
    try:
        missing = [case_id for case_id in request["case_ids"] if case_id not in cases]
        if missing:
            raise KeyError(f"cases unknown to the worker: {missing}")
        changed = [cid for cid, digest in request["case_hashes"].items() if case_hash(cases[cid]) != digest]
        if changed:
            raise ValueError(f"the worker's cases differ from the trainer's: {changed}")
        episodes, stats = play([cases[cid] for cid in request["case_ids"]], Path(request["adapter"]), lora_id)
        stats = {**stats, "adapter": request["adapter"], "lora_id": lora_id}
        write_json(result_path, {"id": request["id"], "episodes": encode_episodes(episodes), "stats": stats}, compress=True)
    except Exception:  # the trainer raises it; the worker keeps serving
        write_json(result_path, {"id": request["id"], "error": traceback.format_exc()}, compress=True)


def serve(box: Mailbox, cases: dict[str, NeuroBenchCase], play: Player, *, poll_seconds: float = POLL_SECONDS,
          stop: Callable[[], bool] = lambda: False) -> None:
    """Answer the newest pending request; older pending ones belong to a trainer that restarted."""
    lora_id = 0
    last_beat = 0.0
    while not stop():
        pending = box.pending()
        for stale in pending[:-1]:
            write_json(box.result_path(stale.stem), {"id": stale.stem, "error": "skipped: a newer request arrived"}, compress=True)
        if pending:
            lora_id += 1
            handle(box, pending[-1], cases, play, lora_id)
            continue
        if time.time() - last_beat > 60:
            write_json(box.root / "worker_heartbeat.json", {"time": time.time(), "host": os.uname().nodename, "served": lora_id})
            last_beat = time.time()
        time.sleep(poll_seconds)


def vllm_player(spec: dict[str, Any], *, gpu_memory_utilization: float, local_dir: Path) -> Player:
    from transformers import AutoConfig, AutoTokenizer
    from vllm import LLM
    from vllm.lora.request import LoRARequest

    from ..model_registry import KEY_TO_MODEL
    from .train_grpo import TOOL_PARSERS, BatchedEngineClient, run_episodes

    entry = KEY_TO_MODEL[spec["model_key"]]
    tokenizer = AutoTokenizer.from_pretrained(entry["hf_model_id"])
    multimodal = getattr(AutoConfig.from_pretrained(entry["hf_model_id"]), "vision_config", None) is not None
    llm = LLM(**engine_kwargs(spec, gpu_memory_utilization=gpu_memory_utilization, multimodal=multimodal))

    def play(batch_cases: list[NeuroBenchCase], adapter: Path, lora_id: int):
        started = time.perf_counter()
        local = local_dir / f"lora-{lora_id}"
        shutil.copytree(adapter, local, dirs_exist_ok=True)  # read once from EOS, then from local disk
        adapter_seconds = time.perf_counter() - started
        client = BatchedEngineClient(
            llm, tokenizer, TOOL_PARSERS[spec["model_key"]], spec["request"],
            max_tokens=spec["max_completion_tokens"], lora_request=LoRARequest(adapter.name, lora_id, str(local)),
        )
        started = time.perf_counter()
        episodes = run_episodes(client, batch_cases, max_turns=spec["max_turns"], max_cost_usd=spec["max_cost_usd"])
        stats = {
            "engine_steps": client.engine_steps, "max_inflight": client.max_inflight,
            "rollout_seconds": time.perf_counter() - started, "adapter_load_seconds": adapter_seconds,
        }
        shutil.rmtree(local_dir / f"lora-{lora_id - 1}", ignore_errors=True)
        return episodes, stats

    return play


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mailbox", required=True, help="the trainer's --rollout-mailbox (on EOS)")
    # vLLM's own default; the card holds nothing else (the colocated run shared it with the policy).
    parser.add_argument("--gpu-memory-utilization", type=float, default=0.9)
    parser.add_argument("--local-dir", type=Path, default=Path(os.environ.get("TMPDIR", "/tmp")) / "grpo-lora")
    args = parser.parse_args()
    # SIGTERM ends the worker through Python's exit path, so vLLM shuts its EngineCore down; a bare SIGTERM
    # killed only this process and left the EngineCore holding the card (7 Dec 2026, 34 GB on the RTX).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from ..datasets import DATASETS, load_dataset
    from .storage import require_eos

    box = Mailbox(require_eos(args.mailbox))
    while not (box.root / ENGINE_FILE).exists():
        logger.info("waiting for the trainer's %s", box.root / ENGINE_FILE)
        time.sleep(30)
    spec = read_json(box.root / ENGINE_FILE)
    _, cases = load_dataset(DATASETS[spec["dataset_version"]].path)
    args.local_dir.mkdir(parents=True, exist_ok=True)
    play = vllm_player(spec, gpu_memory_utilization=args.gpu_memory_utilization, local_dir=args.local_dir)
    logger.info("engine ready for %s; serving %s", spec["model_key"], box.root)
    serve(box, cases, play)


if __name__ == "__main__":
    main()
