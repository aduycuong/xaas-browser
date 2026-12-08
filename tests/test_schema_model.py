import pytest

from xaas_browser.tasks.schema_model import output_model, read_answer


def test_no_schema_no_model():
    assert output_model(None) is None
    assert output_model({}) is None


def test_an_object_schema_is_followed_as_it_is():
    output = output_model({"type": "object", "properties": {"heading": {"type": "string"}, "count": {"type": "integer"}}, "required": ["heading"]})
    assert output is not None
    assert read_answer(output, '{"heading": "Example Domain", "count": 2}') == {"heading": "Example Domain", "count": 2}


def test_a_list_schema_is_wrapped_and_unwrapped():
    output = output_model({"type": "array", "items": {"type": "string"}})
    assert output is not None
    assert read_answer(output, '{"result": ["a", "b"]}') == ["a", "b"]


def test_an_answer_that_is_not_json_is_none():
    output = output_model({"type": "object", "properties": {"heading": {"type": "string"}}, "required": ["heading"]})
    assert read_answer(output, "Example Domain") is None
    assert read_answer(output, None) is None


def test_a_schema_browser_use_cannot_follow_raises():
    with pytest.raises(ValueError):
        output_model({"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}, {"type": "number"}]}}})
