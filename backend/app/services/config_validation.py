"""Validate install-time variables against a pipeline.yaml `vars:` schema.

Extends the existing description/default/required/sensitive var shape with an
optional `type` (string|number|boolean|enum|secret), `options` (enum) and
`min`/`max` (number), so bad input (wrong type, out-of-range number, invalid
enum choice) is rejected before pipeline_execution_service ever runs
helm/kubectl. Vars with no declared `type` (or an unrecognized one) are
treated as unconstrained strings — every existing pipeline.yaml stays valid
with zero edits.
"""
from typing import Any, Dict, List

_VALID_TYPES = {"string", "number", "boolean", "enum", "secret"}


def validate_install_variables(
    pipeline_vars: Dict[str, Dict[str, Any]],
    submitted: Dict[str, Any],
) -> List[str]:
    """Return human-readable error strings for every submitted/declared
    variable that violates its pipeline.yaml schema. Empty list = valid.
    """
    errors: List[str] = []

    for var_name, var_def in (pipeline_vars or {}).items():
        if not isinstance(var_def, dict):
            continue
        var_type = var_def.get("type") or "string"
        if var_type not in _VALID_TYPES:
            var_type = "string"

        value = submitted.get(var_name)
        has_value = var_name in submitted and value not in (None, "")

        if var_def.get("required") and not has_value and not var_def.get("default"):
            errors.append(f"'{var_name}' is required")
            continue

        if not has_value:
            continue

        if var_type == "number":
            num = _coerce_number(value)
            if num is None:
                errors.append(f"'{var_name}' must be a number, got {value!r}")
                continue
            min_v, max_v = var_def.get("min"), var_def.get("max")
            if min_v is not None and num < min_v:
                errors.append(f"'{var_name}' must be >= {min_v}, got {num}")
            if max_v is not None and num > max_v:
                errors.append(f"'{var_name}' must be <= {max_v}, got {num}")

        elif var_type == "boolean":
            if isinstance(value, bool):
                pass
            elif isinstance(value, str) and value.lower() in ("true", "false"):
                pass
            else:
                errors.append(f"'{var_name}' must be true/false, got {value!r}")

        elif var_type == "enum":
            options = var_def.get("options") or []
            if value not in options:
                errors.append(f"'{var_name}' must be one of {options}, got {value!r}")

        elif var_type == "secret":
            if not str(value).strip():
                errors.append(f"'{var_name}' must be a non-empty value")

    return errors


def _coerce_number(value: Any):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None
