"""SFT adapters carry the layer names vLLM serves, and text values decode to the schema's type."""

from __future__ import annotations

import json
import struct

import pytest

from neuroagent.harness.adapters import SUBMIT_TOOL, _decode_text_values
from neuroagent.training.adapter_keys import SERVED, TEXT_ONLY, WEIGHTS, read_header, rename_for_serving


def write_adapter(path, prefix):
    path.mkdir()
    entry = {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}
    header = json.dumps({"__metadata__": {"format": "pt"}, prefix + "0.mlp.up_proj.lora_A.weight": entry}).encode()
    (path / WEIGHTS).write_bytes(struct.pack("<Q", len(header)) + header + b"12345678")
    (path / "adapter_config.json").write_text("{}")


@pytest.mark.parametrize(("prefix", "renamed"), [(TEXT_ONLY, 1), (SERVED, 0)])
def test_names_become_the_served_ones_and_bytes_stay(tmp_path, prefix, renamed):
    adapter = tmp_path / "adapter"
    write_adapter(adapter, prefix)
    assert rename_for_serving(adapter) == renamed
    header, start = read_header(adapter / WEIGHTS)
    assert set(header) == {"__metadata__", SERVED + "0.mlp.up_proj.lora_A.weight"}
    assert (adapter / WEIGHTS).read_bytes()[start:] == b"12345678"
    assert {item.name for item in adapter.iterdir()} == {WEIGHTS, "adapter_config.json"}


def test_an_unknown_layout_is_refused(tmp_path):
    write_adapter(tmp_path / "in", "other.layers.")
    with pytest.raises(ValueError, match="unexpected LoRA tensor names"):
        rename_for_serving(tmp_path / "in")


SCHEMA = {"properties": {"panels": {"type": "array"}, "contrast": {"type": "boolean"}, "note": {"type": "string"}}}


def test_values_written_as_text_are_decoded_to_the_schema_type():
    sent = {"panels": '["CBC", "CRP"]', "contrast": "True", "note": "[1]"}
    assert _decode_text_values(sent, SCHEMA) == {"panels": ["CBC", "CRP"], "contrast": True, "note": "[1]"}
    assert sent["contrast"] == "True"


@pytest.mark.parametrize("sent", [{"panels": "CBC"}, {"panels": "[broken"}, {"panels": "1"}, {"contrast": "yes"}, {"x": "[]"}])
def test_text_of_another_type_is_left_for_validation(sent):
    assert _decode_text_values(sent, SCHEMA) == sent


def test_the_assessment_schema_declares_its_lists():
    properties = SUBMIT_TOOL["function"]["parameters"]["properties"]
    assert {properties[name]["type"] for name in ("differential", "recommendations")} == {"array"}
