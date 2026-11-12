import json
from typing import Any


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)
