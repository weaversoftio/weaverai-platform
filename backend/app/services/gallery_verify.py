"""Gallery archive sanity checks: prove an upload is a real model, not junk.

The same logic is inlined into the node import Jobs (they do not have this
package on PYTHONPATH). Keep JOB_VERIFY_SOURCE in sync with the functions below.
"""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

GALLERY_SIDECAR = ".weaverai-gallery.json"
WEIGHT_NAMES = frozenset({
    "pytorch_model.bin",
    "model.bin",
    "model.safetensors",
    "consolidated.safetensors",
})
TOKENIZER_NAMES = (
    "tokenizer.json",
    "tokenizer_config.json",
    "tokenizer.model",
)
REJECT_EXTENSIONS = frozenset({".sh", ".exe", ".so", ".dll", ".bat", ".cmd"})
SKIP_MAGIC_SUFFIXES = (
    ".safetensors",
    ".json",
    ".txt",
    ".md",
    ".py",
    ".jinja",
    ".jinja2",
    ".model",
    ".vocab",
    ".tiktoken",
    ".txt.tiktoken",
)
ELF_MAGIC = b"\x7fELF"
PE_MAGIC = b"MZ"
MAX_SAFETENSORS_HEADER = 100 * 1024 * 1024

_CT2_CONFIG_KEYS = frozenset({
    "alignment_heads",
    "num_heads",
    "num_layers",
    "dim_model",
    "dim_kv",
    "n_vocab",
    "quantization",
    "suppress_ids",
    "suppress_ids_begin",
})


def _has_gguf_weights(root: Path) -> bool:
    return any(p.suffix.lower() == ".gguf" for p in _iter_files(root))


def _config_identity_error(config: Dict[str, Any], root: Path) -> str:
    """Explain why config.json does not satisfy the HF gallery contract."""
    if _CT2_CONFIG_KEYS.intersection(config.keys()):
        return (
            "This archive looks like a CTranslate2 / faster-whisper package, not "
            "Hugging Face weights. Model Gallery only accepts Hugging Face Transformers "
            "checkpoints for vLLM (config.json with model_type and architectures, plus "
            ".safetensors weights). For Whisper, deploy from Serving > Deploy model "
            "and choose the whisper runtime instead of Model Gallery upload."
        )
    if _has_gguf_weights(root):
        return (
            "This archive contains GGUF weights. Model Gallery does not accept GGUF. "
            "Use llama.cpp serving or convert the model to Hugging Face safetensors first."
        )
    return (
        "config.json must include model_type or architectures (standard Hugging Face "
        "Transformers format). Export the model from Hugging Face or fix config.json "
        "so it matches a normal HF checkpoint layout."
    )


def format_verification_errors(errors: List[str]) -> str:
    """Join verifier errors into one customer-facing message."""
    cleaned = [e.strip() for e in errors if e and e.strip()]
    if not cleaned:
        return "Gallery verification failed."
    if len(cleaned) == 1:
        return cleaned[0]
    return "Gallery verification failed:\n" + "\n".join(f"- {e}" for e in cleaned)


def sanitize_log_text(text: str) -> str:
    """Drop unreadable bytes so node-log text never renders as tofu boxes.

    Job output crosses a bash heredoc, kubectl logs, and a lossy decode, so a
    non-UTF-8 locale on the node can turn any non-ASCII character into U+FFFD.
    """
    cleaned = []
    for ch in text or "":
        if ch in "\n\t":
            cleaned.append(ch)
        elif ch == "\ufffd":
            continue
        elif ch.isprintable():
            cleaned.append(ch)
    return "".join(cleaned)


def extract_gallery_import_error(logs: str) -> str:
    """Turn raw import-job logs into a short message for the UI."""
    import re

    text = sanitize_log_text(logs or "").strip()
    if not text:
        return (
            "Import failed on the node. Check the gallery-import job logs in the "
            "inference namespace for details."
        )

    value_err: Optional[str] = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("ValueError:"):
            value_err = stripped.split("ValueError:", 1)[1].strip()
    if value_err:
        return value_err

    match = re.search(r"ValueError:\s*(.+)", text)
    if match:
        return match.group(1).strip()

    skip_prefixes = (
        "Traceback",
        "File ",
        "  File ",
        "During handling",
        "The above exception",
        "raise ",
    )
    for line in reversed([ln.strip() for ln in text.splitlines() if ln.strip()]):
        if any(line.startswith(prefix) for prefix in skip_prefixes):
            continue
        if "Error:" in line and line.endswith("Error"):
            continue
        return line

    return (
        "Import failed on the node. Open the gallery-import job logs in the "
        "inference namespace for details."
    )


def _iter_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            files.append(Path(dirpath) / name)
    return files


def _read_safetensors_header(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        with path.open("rb") as fh:
            raw_len = fh.read(8)
            if len(raw_len) < 8:
                return None, f"{path.name}: truncated safetensors header"
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len <= 0 or header_len > MAX_SAFETENSORS_HEADER:
                return None, f"{path.name}: implausible safetensors header length"
            raw = fh.read(header_len)
            if len(raw) < header_len:
                return None, f"{path.name}: truncated safetensors JSON header"
            header = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, struct.error) as exc:
        return None, f"{path.name}: cannot read safetensors header ({exc})"
    if not isinstance(header, dict):
        return None, f"{path.name}: safetensors header is not an object"
    tensors = {k: v for k, v in header.items() if k != "__metadata__"}
    if not tensors:
        return None, f"{path.name}: no tensor entries in safetensors header"
    for name, meta in tensors.items():
        if not isinstance(meta, dict) or "dtype" not in meta or "shape" not in meta:
            return None, f"{path.name}: tensor {name!r} missing dtype/shape"
    return header, None


def _params_from_header(header: Dict[str, Any]) -> int:
    total = 0
    for key, meta in header.items():
        if key == "__metadata__" or not isinstance(meta, dict):
            continue
        shape = meta.get("shape") or []
        n = 1
        try:
            for dim in shape:
                n *= int(dim)
        except (TypeError, ValueError):
            continue
        total += n
    return total


def _looks_executable(path: Path) -> Optional[str]:
    suffix = path.suffix.lower()
    if suffix in REJECT_EXTENSIONS:
        return f"disallowed file type: {path.name}"
    lower = path.name.lower()
    if any(lower.endswith(s) for s in SKIP_MAGIC_SUFFIXES):
        return None
    try:
        with path.open("rb") as fh:
            head = fh.read(4)
    except OSError:
        return None
    if head.startswith(ELF_MAGIC):
        return f"ELF executable rejected: {path.name}"
    if head.startswith(PE_MAGIC):
        return f"PE executable rejected: {path.name}"
    if head.startswith(b"#!"):
        return f"script with shebang rejected: {path.name}"
    return None


def _estimate_params_from_config(config: Dict[str, Any]) -> Optional[int]:
    for key in ("num_parameters", "n_params", "n_parameters"):
        raw = config.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            return int(raw)
    hidden = config.get("hidden_size") or config.get("d_model")
    layers = config.get("num_hidden_layers") or config.get("n_layer") or config.get("num_layers")
    vocab = config.get("vocab_size")
    intermediate = config.get("intermediate_size") or config.get("ffn_dim")
    heads = config.get("num_attention_heads") or config.get("n_head")
    try:
        if hidden and layers and vocab:
            h = int(hidden)
            l = int(layers)
            v = int(vocab)
            i = int(intermediate) if intermediate else 4 * h
            _ = heads
            # Rough transformer parameter count: embeddings + per-layer attn/mlp.
            return v * h + l * (4 * h * h + 2 * h * i)
    except (TypeError, ValueError):
        return None
    return None


def verify_model_directory(root: Path) -> Dict[str, Any]:
    """Run sanity checks on an extracted model directory.

    Returns a report dict written as ``.weaverai-gallery.json``. Status is
    ``verified``, ``verified_with_warnings``, or ``rejected``.
    """
    errors: List[str] = []
    warnings: List[str] = []
    metadata: Dict[str, Any] = {
        "model_type": None,
        "architectures": [],
        "hidden_size": None,
        "num_hidden_layers": None,
        "max_position_embeddings": None,
        "torch_dtype": None,
        "weight_bytes": 0,
        "estimated_params": None,
    }

    config_path = root / "config.json"
    config: Dict[str, Any] = {}
    parsed_ok = False
    if not config_path.is_file():
        errors.append(
            "Archive is missing config.json at the model root (or in a single "
            "top-level folder). Pack the model so config.json sits beside the weight "
            "files, e.g. tar czf my-model.tar.gz -C /path/to/model ."
        )
    else:
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                errors.append("config.json is not a JSON object")
            else:
                config = loaded
                parsed_ok = True
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"config.json is not valid JSON: {exc}")
        if parsed_ok and not (config.get("model_type") or config.get("architectures")):
            errors.append(_config_identity_error(config, root))
        if parsed_ok:
            metadata["model_type"] = config.get("model_type")
            arch = config.get("architectures") or []
            if isinstance(arch, str):
                arch = [arch]
            if isinstance(arch, list):
                metadata["architectures"] = [str(a) for a in arch]
            for key in ("hidden_size", "num_hidden_layers", "max_position_embeddings"):
                raw = config.get(key)
                if isinstance(raw, (int, float)):
                    metadata[key] = int(raw)
            dtype = config.get("torch_dtype") or config.get("dtype")
            if dtype is not None:
                metadata["torch_dtype"] = str(dtype)
            metadata["estimated_params"] = _estimate_params_from_config(config)

    files = _iter_files(root) if root.is_dir() else []
    weight_files: List[str] = []
    safetensors_files: List[Path] = []
    bin_files: List[Path] = []
    weight_bytes = 0
    for path in files:
        try:
            weight_bytes += path.stat().st_size
        except OSError:
            pass
        name = path.name
        if name.endswith(".safetensors") or name in WEIGHT_NAMES:
            weight_files.append(str(path.relative_to(root)).replace("\\", "/"))
            if name.endswith(".safetensors"):
                safetensors_files.append(path)
            elif name.endswith(".bin"):
                bin_files.append(path)
        magic_err = _looks_executable(path)
        if magic_err:
            errors.append(magic_err)

    metadata["weight_bytes"] = weight_bytes
    if not weight_files:
        errors.append(
            "Archive is missing readable model weights (.safetensors or model.bin). "
            "Gallery imports require Hugging Face weight files at the model root."
        )

    tensor_params = 0
    readable_safetensors = 0
    for path in safetensors_files:
        header, err = _read_safetensors_header(path)
        if err:
            errors.append(err)
            continue
        readable_safetensors += 1
        if header:
            tensor_params += _params_from_header(header)
    if safetensors_files and readable_safetensors == 0:
        errors.append("could not read any safetensors weight headers")
    if tensor_params > 0 and not metadata["estimated_params"]:
        metadata["estimated_params"] = tensor_params

    index_path = root / "model.safetensors.index.json"
    if index_path.is_file():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            weight_map = (index.get("weight_map") or {}) if isinstance(index, dict) else {}
            missing: List[str] = []
            for shard in sorted(set(weight_map.values()) if isinstance(weight_map, dict) else []):
                shard_path = root / str(shard)
                if not shard_path.is_file():
                    missing.append(str(shard))
                else:
                    try:
                        if shard_path.stat().st_size <= 0:
                            missing.append(str(shard))
                    except OSError:
                        missing.append(str(shard))
            if missing:
                errors.append("missing safetensors shards: " + ", ".join(missing[:8]))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"model.safetensors.index.json is not valid JSON: {exc}")

    if bin_files and not safetensors_files:
        warnings.append("weights are .bin only; prefer safetensors")
    if not any((root / name).is_file() for name in TOKENIZER_NAMES):
        warnings.append(
            "missing tokenizer files (tokenizer.json / tokenizer_config.json / tokenizer.model)"
        )

    if errors:
        status = "rejected"
    elif warnings:
        status = "verified_with_warnings"
    else:
        status = "verified"

    report: Dict[str, Any] = {
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "metadata": metadata,
        "weight_files": sorted(weight_files),
        "has_config": config_path.is_file(),
        "has_weights": bool(weight_files),
    }
    try:
        (root / GALLERY_SIDECAR).write_text(
            json.dumps(report, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    except OSError:
        warnings.append("could not write verification sidecar")
        if status == "verified":
            report["status"] = "verified_with_warnings"
            report["warnings"] = warnings
    return report


def load_gallery_sidecar(root: Path) -> Optional[Dict[str, Any]]:
    path = root / GALLERY_SIDECAR
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


# Inlined into import Jobs. Must stay stdlib-only.
JOB_VERIFY_SOURCE = r'''
GALLERY_SIDECAR = ".weaverai-gallery.json"
WEIGHT_NAMES = {"pytorch_model.bin", "model.bin", "model.safetensors", "consolidated.safetensors"}
TOKENIZER_NAMES = ("tokenizer.json", "tokenizer_config.json", "tokenizer.model")
REJECT_EXTENSIONS = {".sh", ".exe", ".so", ".dll", ".bat", ".cmd"}
SKIP_MAGIC_SUFFIXES = (".safetensors", ".json", ".txt", ".md", ".py", ".jinja", ".jinja2", ".model", ".vocab", ".tiktoken")
ELF_MAGIC = b"\x7fELF"
PE_MAGIC = b"MZ"
MAX_SAFETENSORS_HEADER = 100 * 1024 * 1024
_CT2_CONFIG_KEYS = {"alignment_heads", "num_heads", "num_layers", "dim_model", "dim_kv", "n_vocab", "quantization", "suppress_ids", "suppress_ids_begin"}

def _has_gguf_weights(root):
    return any(p.suffix.lower() == ".gguf" for p in _iter_files(root))

def _config_identity_error(config, root):
    if _CT2_CONFIG_KEYS.intersection(config.keys()):
        return (
            "This archive looks like a CTranslate2 / faster-whisper package, not "
            "Hugging Face weights. Model Gallery only accepts Hugging Face Transformers "
            "checkpoints for vLLM (config.json with model_type and architectures, plus "
            ".safetensors weights). For Whisper, deploy from Serving > Deploy model "
            "and choose the whisper runtime instead of Model Gallery upload."
        )
    if _has_gguf_weights(root):
        return (
            "This archive contains GGUF weights. Model Gallery does not accept GGUF. "
            "Use llama.cpp serving or convert the model to Hugging Face safetensors first."
        )
    return (
        "config.json must include model_type or architectures (standard Hugging Face "
        "Transformers format). Export the model from Hugging Face or fix config.json "
        "so it matches a normal HF checkpoint layout."
    )

def format_verification_errors(errors):
    cleaned = [e.strip() for e in errors if e and str(e).strip()]
    if not cleaned:
        return "Gallery verification failed."
    if len(cleaned) == 1:
        return cleaned[0]
    return "Gallery verification failed:\n" + "\n".join(f"- {e}" for e in cleaned)

def _iter_files(root):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            files.append(Path(dirpath) / name)
    return files

def _read_safetensors_header(path):
    try:
        with path.open("rb") as fh:
            raw_len = fh.read(8)
            if len(raw_len) < 8:
                return None, f"{path.name}: truncated safetensors header"
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len <= 0 or header_len > MAX_SAFETENSORS_HEADER:
                return None, f"{path.name}: implausible safetensors header length"
            raw = fh.read(header_len)
            if len(raw) < header_len:
                return None, f"{path.name}: truncated safetensors JSON header"
            header = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return None, f"{path.name}: cannot read safetensors header ({exc})"
    if not isinstance(header, dict):
        return None, f"{path.name}: safetensors header is not an object"
    tensors = {k: v for k, v in header.items() if k != "__metadata__"}
    if not tensors:
        return None, f"{path.name}: no tensor entries in safetensors header"
    for name, meta in tensors.items():
        if not isinstance(meta, dict) or "dtype" not in meta or "shape" not in meta:
            return None, f"{path.name}: tensor {name!r} missing dtype/shape"
    return header, None

def _params_from_header(header):
    total = 0
    for key, meta in header.items():
        if key == "__metadata__" or not isinstance(meta, dict):
            continue
        shape = meta.get("shape") or []
        n = 1
        try:
            for dim in shape:
                n *= int(dim)
        except (TypeError, ValueError):
            continue
        total += n
    return total

def _looks_executable(path):
    suffix = path.suffix.lower()
    if suffix in REJECT_EXTENSIONS:
        return f"disallowed file type: {path.name}"
    lower = path.name.lower()
    if any(lower.endswith(s) for s in SKIP_MAGIC_SUFFIXES):
        return None
    try:
        with path.open("rb") as fh:
            head = fh.read(4)
    except OSError:
        return None
    if head.startswith(ELF_MAGIC):
        return f"ELF executable rejected: {path.name}"
    if head.startswith(PE_MAGIC):
        return f"PE executable rejected: {path.name}"
    if head.startswith(b"#!"):
        return f"script with shebang rejected: {path.name}"
    return None

def _estimate_params_from_config(config):
    for key in ("num_parameters", "n_params", "n_parameters"):
        raw = config.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            return int(raw)
    hidden = config.get("hidden_size") or config.get("d_model")
    layers = config.get("num_hidden_layers") or config.get("n_layer") or config.get("num_layers")
    vocab = config.get("vocab_size")
    intermediate = config.get("intermediate_size") or config.get("ffn_dim")
    try:
        if hidden and layers and vocab:
            h = int(hidden); l = int(layers); v = int(vocab)
            i = int(intermediate) if intermediate else 4 * h
            return v * h + l * (4 * h * h + 2 * h * i)
    except (TypeError, ValueError):
        return None
    return None

def verify_model_directory(root):
    errors, warnings = [], []
    metadata = {
        "model_type": None, "architectures": [], "hidden_size": None,
        "num_hidden_layers": None, "max_position_embeddings": None,
        "torch_dtype": None, "weight_bytes": 0, "estimated_params": None,
    }
    config_path = root / "config.json"
    config = {}
    parsed_ok = False
    if not config_path.is_file():
        errors.append(
            "Archive is missing config.json at the model root (or in a single "
            "top-level folder). Pack the model so config.json sits beside the weight "
            "files, e.g. tar czf my-model.tar.gz -C /path/to/model ."
        )
    else:
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                errors.append("config.json is not a JSON object")
            else:
                config = loaded
                parsed_ok = True
        except Exception as exc:
            errors.append(f"config.json is not valid JSON: {exc}")
        if parsed_ok and not (config.get("model_type") or config.get("architectures")):
            errors.append(_config_identity_error(config, root))
        if parsed_ok:
            metadata["model_type"] = config.get("model_type")
            arch = config.get("architectures") or []
            if isinstance(arch, str):
                arch = [arch]
            if isinstance(arch, list):
                metadata["architectures"] = [str(a) for a in arch]
            for key in ("hidden_size", "num_hidden_layers", "max_position_embeddings"):
                raw = config.get(key)
                if isinstance(raw, (int, float)):
                    metadata[key] = int(raw)
            dtype = config.get("torch_dtype") or config.get("dtype")
            if dtype is not None:
                metadata["torch_dtype"] = str(dtype)
            metadata["estimated_params"] = _estimate_params_from_config(config)
    files = _iter_files(root) if root.is_dir() else []
    weight_files, safetensors_files, bin_files = [], [], []
    weight_bytes = 0
    for path in files:
        try:
            weight_bytes += path.stat().st_size
        except OSError:
            pass
        name = path.name
        if name.endswith(".safetensors") or name in WEIGHT_NAMES:
            weight_files.append(str(path.relative_to(root)).replace("\\", "/"))
            if name.endswith(".safetensors"):
                safetensors_files.append(path)
            elif name.endswith(".bin"):
                bin_files.append(path)
        magic_err = _looks_executable(path)
        if magic_err:
            errors.append(magic_err)
    metadata["weight_bytes"] = weight_bytes
    if not weight_files:
        errors.append(
            "Archive is missing readable model weights (.safetensors or model.bin). "
            "Gallery imports require Hugging Face weight files at the model root."
        )
    tensor_params = 0
    readable = 0
    for path in safetensors_files:
        header, err = _read_safetensors_header(path)
        if err:
            errors.append(err)
            continue
        readable += 1
        if header:
            tensor_params += _params_from_header(header)
    if safetensors_files and readable == 0:
        errors.append("could not read any safetensors weight headers")
    if tensor_params > 0 and not metadata["estimated_params"]:
        metadata["estimated_params"] = tensor_params
    index_path = root / "model.safetensors.index.json"
    if index_path.is_file():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            weight_map = (index.get("weight_map") or {}) if isinstance(index, dict) else {}
            missing = []
            for shard in sorted(set(weight_map.values()) if isinstance(weight_map, dict) else []):
                shard_path = root / str(shard)
                if not shard_path.is_file() or shard_path.stat().st_size <= 0:
                    missing.append(str(shard))
            if missing:
                errors.append("missing safetensors shards: " + ", ".join(missing[:8]))
        except Exception as exc:
            errors.append(f"model.safetensors.index.json is not valid JSON: {exc}")
    if bin_files and not safetensors_files:
        warnings.append("weights are .bin only; prefer safetensors")
    if not any((root / name).is_file() for name in TOKENIZER_NAMES):
        warnings.append("missing tokenizer files (tokenizer.json / tokenizer_config.json / tokenizer.model)")
    if errors:
        status = "rejected"
    elif warnings:
        status = "verified_with_warnings"
    else:
        status = "verified"
    report = {
        "status": status, "errors": errors, "warnings": warnings,
        "metadata": metadata, "weight_files": sorted(weight_files),
        "has_config": config_path.is_file(), "has_weights": bool(weight_files),
    }
    try:
        (root / GALLERY_SIDECAR).write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        pass
    return report
'''
