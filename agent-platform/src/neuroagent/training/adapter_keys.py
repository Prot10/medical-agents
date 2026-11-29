"""Name LoRA tensors the way the served model names its layers.

``train_sft`` loads Qwen3.5 with ``AutoModelForCausalLM``: the text model alone, whose layers are
``model.layers.N``. vLLM serves the full checkpoint (``Qwen3_5ForConditionalGeneration``), whose
layers are ``model.language_model.layers.N``, the names the GRPO adapters carry. An adapter with the
first names loads without an error. The SFT adapters of 25-26 Nov 2026 had them.

    python -m neuroagent.training.adapter_keys ADAPTER_DIR   # in place: run it on a copy
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
from pathlib import Path

TEXT_ONLY = "base_model.model.model.layers."
SERVED = "base_model.model.model.language_model.layers."
WEIGHTS = "adapter_model.safetensors"


def read_header(path: Path) -> tuple[dict, int]:
    """The safetensors header and the offset where the tensor bytes start."""
    with path.open("rb") as file:
        size = struct.unpack("<Q", file.read(8))[0]
        return json.loads(file.read(size)), 8 + size


def rename_for_serving(adapter: Path) -> int:
    """Give the adapter in this directory the served layer names; returns the count renamed.

    Only the header changes; tensor bytes are copied as they are. Names already served stay, and
    any other layout is refused.
    """
    weights = adapter / WEIGHTS
    header, start = read_header(weights)
    tensors = [key for key in header if key != "__metadata__"]
    unknown = [key for key in tensors if not key.startswith((TEXT_ONLY, SERVED))]
    if not tensors or unknown:
        raise ValueError(f"unexpected LoRA tensor names: {unknown[:3] or 'none found'}")
    renamed = {
        SERVED + key[len(TEXT_ONLY):] if key.startswith(TEXT_ONLY) else key: value
        for key, value in header.items()
    }
    payload = json.dumps(renamed, separators=(",", ":")).encode()
    payload += b" " * (-len(payload) % 8)  # the format aligns the tensor bytes to 8
    rewritten = adapter / (WEIGHTS + ".tmp")
    with weights.open("rb") as src, rewritten.open("wb") as dst:
        dst.write(struct.pack("<Q", len(payload)) + payload)
        src.seek(start)
        shutil.copyfileobj(src, dst, 1 << 22)
    rewritten.replace(weights)
    return sum(key.startswith(TEXT_ONLY) for key in tensors)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("adapter", type=Path)
    print(f"renamed {rename_for_serving(parser.parse_args().adapter)} tensors")


if __name__ == "__main__":
    main()
