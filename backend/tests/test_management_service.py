"""Tests for management_service's component file read/write helpers.

Covers the write_component_file YAML validation guard added after a stale
admin edit was found to have silently zeroed out a gateway component's
pipeline.yaml on the runtime catalog (see pipeline_parser.parse_pipeline_yaml's
"empty or invalid" check, which write_component_file now guards against
up front instead of only failing later at install/variables time).
"""
import pytest

from app.services import management_service


@pytest.fixture
def gateway_component(catalog_root):
    comp_dir = catalog_root / "gateway" / "testcomp"
    comp_dir.mkdir(parents=True)
    (comp_dir / "pipeline.yaml").write_text("app_name: testcomp\nvars: {}\n")
    (comp_dir / "notes.txt").write_text("hello")
    return comp_dir


def test_write_valid_yaml_succeeds(gateway_component):
    management_service.write_component_file(
        "gateway", "testcomp", "pipeline.yaml", "app_name: testcomp\nvars:\n  FOO: {}\n"
    )
    assert (gateway_component / "pipeline.yaml").read_text() == "app_name: testcomp\nvars:\n  FOO: {}\n"


def test_write_empty_content_rejected(gateway_component):
    original = (gateway_component / "pipeline.yaml").read_text()
    with pytest.raises(ValueError, match="empty or not valid YAML"):
        management_service.write_component_file("gateway", "testcomp", "pipeline.yaml", "")
    assert (gateway_component / "pipeline.yaml").read_text() == original


def test_write_whitespace_only_content_rejected(gateway_component):
    original = (gateway_component / "pipeline.yaml").read_text()
    with pytest.raises(ValueError, match="empty or not valid YAML"):
        management_service.write_component_file("gateway", "testcomp", "pipeline.yaml", "   \n\n  ")
    assert (gateway_component / "pipeline.yaml").read_text() == original


def test_write_invalid_yaml_syntax_rejected(gateway_component):
    original = (gateway_component / "pipeline.yaml").read_text()
    with pytest.raises(ValueError, match="not valid YAML"):
        management_service.write_component_file(
            "gateway", "testcomp", "pipeline.yaml", "app_name: [unclosed\n"
        )
    assert (gateway_component / "pipeline.yaml").read_text() == original


def test_write_non_yaml_file_is_not_validated(gateway_component):
    management_service.write_component_file("gateway", "testcomp", "notes.txt", "")
    assert (gateway_component / "notes.txt").read_text() == ""
