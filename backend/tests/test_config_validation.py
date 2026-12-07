"""Tests for pipeline.yaml var schema validation (type/enum/min/max guardrails)."""

from app.services.config_validation import validate_install_variables


def test_legacy_var_no_type_always_valid():
    pipeline_vars = {"NAMESPACE": {"description": "ns", "required": True}}
    assert validate_install_variables(pipeline_vars, {"NAMESPACE": "anything at all"}) == []


def test_required_missing_without_default_errors():
    pipeline_vars = {"API_KEY": {"type": "secret", "required": True}}
    errors = validate_install_variables(pipeline_vars, {})
    assert len(errors) == 1
    assert "API_KEY" in errors[0]


def test_required_missing_with_default_is_ok():
    pipeline_vars = {"REPLICAS": {"type": "number", "required": True, "default": 1}}
    assert validate_install_variables(pipeline_vars, {}) == []


def test_number_below_min_errors():
    pipeline_vars = {"REPLICAS": {"type": "number", "min": 1, "max": 10}}
    errors = validate_install_variables(pipeline_vars, {"REPLICAS": 0})
    assert len(errors) == 1
    assert "REPLICAS" in errors[0]


def test_number_above_max_errors():
    pipeline_vars = {"REPLICAS": {"type": "number", "min": 1, "max": 10}}
    errors = validate_install_variables(pipeline_vars, {"REPLICAS": 11})
    assert len(errors) == 1
    assert "REPLICAS" in errors[0]


def test_number_in_range_is_ok():
    pipeline_vars = {"REPLICAS": {"type": "number", "min": 1, "max": 10}}
    assert validate_install_variables(pipeline_vars, {"REPLICAS": 5}) == []
    # numeric strings from form inputs are coerced, not rejected
    assert validate_install_variables(pipeline_vars, {"REPLICAS": "5"}) == []


def test_number_non_numeric_string_errors():
    pipeline_vars = {"REPLICAS": {"type": "number"}}
    errors = validate_install_variables(pipeline_vars, {"REPLICAS": "abc"})
    assert len(errors) == 1
    assert "REPLICAS" in errors[0]


def test_enum_invalid_option_errors():
    pipeline_vars = {"LOG_LEVEL": {"type": "enum", "options": ["debug", "info"]}}
    errors = validate_install_variables(pipeline_vars, {"LOG_LEVEL": "verbose"})
    assert len(errors) == 1
    assert "LOG_LEVEL" in errors[0]


def test_enum_valid_option_is_ok():
    pipeline_vars = {"LOG_LEVEL": {"type": "enum", "options": ["debug", "info"]}}
    assert validate_install_variables(pipeline_vars, {"LOG_LEVEL": "debug"}) == []


def test_secret_empty_string_errors():
    pipeline_vars = {"API_KEY": {"type": "secret"}}
    errors = validate_install_variables(pipeline_vars, {"API_KEY": "   "})
    assert len(errors) == 1
    assert "API_KEY" in errors[0]


def test_boolean_invalid_string_errors():
    pipeline_vars = {"ENABLE_X": {"type": "boolean"}}
    errors = validate_install_variables(pipeline_vars, {"ENABLE_X": "yes"})
    assert len(errors) == 1
    assert "ENABLE_X" in errors[0]


def test_boolean_valid_values_are_ok():
    pipeline_vars = {"ENABLE_X": {"type": "boolean"}}
    assert validate_install_variables(pipeline_vars, {"ENABLE_X": True}) == []
    assert validate_install_variables(pipeline_vars, {"ENABLE_X": "false"}) == []


def test_optional_missing_var_is_ok():
    pipeline_vars = {"OPTIONAL_THING": {"type": "string", "required": False}}
    assert validate_install_variables(pipeline_vars, {}) == []
