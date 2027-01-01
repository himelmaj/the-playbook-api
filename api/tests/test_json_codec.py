import json

import pytest

from app.json_codec import dump_json


def test_compact_utf8_json_round_trip() -> None:
    value = {"text": "café", "values": [1, 2.5, None, True, {"nested": ["x", 3]}]}
    encoded = dump_json(value)
    assert encoded == '{"text":"café","values":[1,2.5,null,true,{"nested":["x",3]}]}'.encode()
    assert json.loads(encoded) == value


def test_sorted_json_is_stable() -> None:
    assert dump_json({"b": 2, "a": 1}, sort_keys=True) == b'{"a":1,"b":2}'


def test_non_finite_numbers_are_rejected() -> None:
    with pytest.raises(ValueError):
        dump_json(float("nan"))
