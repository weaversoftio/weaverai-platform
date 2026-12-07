import os

import pytest

from app.services import pipeline_parser
from app.services.pipeline_parser import parse_pipeline_yaml


@pytest.fixture
def comp(tmp_path):
    (tmp_path / "pipeline.yaml").write_text("app_name: one\nvars: {}\n")
    return tmp_path


def _count_loads(monkeypatch):
    calls = []
    real = pipeline_parser.yaml.safe_load

    def counting(stream):
        calls.append(1)
        return real(stream)

    monkeypatch.setattr(pipeline_parser.yaml, "safe_load", counting)
    return calls


def test_unchanged_file_is_parsed_once(comp, monkeypatch):
    calls = _count_loads(monkeypatch)
    assert parse_pipeline_yaml(comp)["app_name"] == "one"
    assert parse_pipeline_yaml(comp)["app_name"] == "one"
    assert len(calls) == 1


def test_modified_file_is_reparsed(comp):
    assert parse_pipeline_yaml(comp)["app_name"] == "one"
    path = comp / "pipeline.yaml"
    path.write_text("app_name: two\nvars: {}\n")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert parse_pipeline_yaml(comp)["app_name"] == "two"


def test_callers_cannot_mutate_the_cached_copy(comp):
    parse_pipeline_yaml(comp)["app_name"] = "mutated"
    assert parse_pipeline_yaml(comp)["app_name"] == "one"


def test_invalid_file_still_raises_and_is_not_cached(comp):
    (comp / "pipeline.yaml").write_text("")
    with pytest.raises(ValueError):
        parse_pipeline_yaml(comp)
    with pytest.raises(ValueError):
        parse_pipeline_yaml(comp)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_pipeline_yaml(tmp_path)
