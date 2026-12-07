"""Tests for gallery archive sanity checks."""
from __future__ import annotations

import json
import struct
from pathlib import Path

from app.services.gallery_verify import verify_model_directory


def _write_safetensors(path: Path, tensors: dict) -> None:
    header = json.dumps(tensors).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\x00" * 16)


def test_rejects_missing_config(tmp_path: Path):
    report = verify_model_directory(tmp_path)
    assert report["status"] == "rejected"
    assert any("config.json" in e for e in report["errors"])


def test_rejects_config_without_model_type(tmp_path: Path):
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    _write_safetensors(
        tmp_path / "model.safetensors",
        {"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}},
    )
    report = verify_model_directory(tmp_path)
    assert report["status"] == "rejected"
    assert any("model_type" in e or "Hugging Face" in e for e in report["errors"])


def test_rejects_ct2_whisper_style_config(tmp_path: Path):
    (tmp_path / "config.json").write_text(
        json.dumps({"quantization": "float16", "num_heads": 20, "dim_model": 1280}),
        encoding="utf-8",
    )
    _write_safetensors(
        tmp_path / "model.safetensors",
        {"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}},
    )
    report = verify_model_directory(tmp_path)
    assert report["status"] == "rejected"
    assert any("CTranslate2" in e or "whisper" in e.lower() for e in report["errors"])


def test_verification_messages_are_ascii_only(tmp_path: Path):
    """Non-ASCII survives neither the node heredoc nor kubectl logs intact."""
    (tmp_path / "config.json").write_text(
        json.dumps({"quantization": "float16", "num_heads": 20}),
        encoding="utf-8",
    )
    report = verify_model_directory(tmp_path)
    for message in report["errors"] + report["warnings"]:
        assert message.isascii(), f"non-ASCII in verifier message: {message!r}"


def test_sanitize_log_text_strips_replacement_chars():
    from app.services.gallery_verify import sanitize_log_text

    assert sanitize_log_text("Serving \ufffd Deploy model") == "Serving  Deploy model"
    assert sanitize_log_text("line1\nline2") == "line1\nline2"


def test_extract_gallery_import_error_strips_traceback():
    from app.services.gallery_verify import extract_gallery_import_error

    logs = (
        "Traceback (most recent call last):\n"
        '  File "<stdin>", line 277, in <module>\n'
        "ValueError: This archive looks like a CTranslate2 / faster-whisper package\n"
    )
    msg = extract_gallery_import_error(logs)
    assert "CTranslate2" in msg
    assert "Traceback" not in msg


def test_rejects_elf_executable(tmp_path: Path):
    (tmp_path / "config.json").write_text(
        json.dumps({"model_type": "bert", "architectures": ["BertModel"]}),
        encoding="utf-8",
    )
    _write_safetensors(
        tmp_path / "model.safetensors",
        {"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}},
    )
    (tmp_path / "payload.bin").write_bytes(b"\x7fELFnot-a-model")
    report = verify_model_directory(tmp_path)
    assert report["status"] == "rejected"
    assert any("ELF" in e for e in report["errors"])


def test_verified_safetensors_writes_sidecar(tmp_path: Path):
    (tmp_path / "config.json").write_text(
        json.dumps({
            "model_type": "bert",
            "architectures": ["BertModel"],
            "hidden_size": 32,
            "num_hidden_layers": 2,
            "max_position_embeddings": 512,
            "vocab_size": 100,
        }),
        encoding="utf-8",
    )
    (tmp_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    _write_safetensors(
        tmp_path / "model.safetensors",
        {"w": {"dtype": "F16", "shape": [4, 4], "data_offsets": [0, 32]}},
    )
    report = verify_model_directory(tmp_path)
    assert report["status"] == "verified"
    sidecar = tmp_path / ".weaverai-gallery.json"
    assert sidecar.is_file()
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["metadata"]["model_type"] == "bert"


def test_warns_without_tokenizer(tmp_path: Path):
    (tmp_path / "config.json").write_text(
        json.dumps({"model_type": "bert", "architectures": ["BertModel"]}),
        encoding="utf-8",
    )
    _write_safetensors(
        tmp_path / "model.safetensors",
        {"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}},
    )
    report = verify_model_directory(tmp_path)
    assert report["status"] == "verified_with_warnings"
    assert any("tokenizer" in w for w in report["warnings"])


def test_rejects_incomplete_shard_index(tmp_path: Path):
    (tmp_path / "config.json").write_text(
        json.dumps({"model_type": "llama", "architectures": ["LlamaForCausalLM"]}),
        encoding="utf-8",
    )
    (tmp_path / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"a": "model-00001-of-00002.safetensors"}}),
        encoding="utf-8",
    )
    report = verify_model_directory(tmp_path)
    assert report["status"] == "rejected"
    assert any("shard" in e for e in report["errors"])
