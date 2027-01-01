import json
from typing import Any


def dump_json(value: Any, *, sort_keys: bool = False) -> bytes:
    """Encode compact, UTF-8 JSON using the Python standard library."""
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=sort_keys, allow_nan=False
    ).encode("utf-8")
