from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from .types import Predicate, State


def deep_copy_state(state: State) -> State:
    return copy.deepcopy(state)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def state_hash(state: State) -> str:
    return hashlib.sha256(canonical_json(state).encode("utf-8")).hexdigest()


def has_keys(*keys: str) -> Predicate:
    required = set(keys)
    return lambda s: required.issubset(s.keys())


def always_true(_: State) -> bool:
    return True


def make_setter(name: str, key: str, value: Any):
    from .core import Node

    def fn(s: State) -> State:
        s[key] = value
        return s

    return Node(
        name=name,
        input_keys=set(),
        output_keys={key},
        cin=always_true,
        fn=fn,
        cout=has_keys(key),
    )


def make_increment(name: str, key: str, delta: int):
    from .core import Node

    def fn(s: State) -> State:
        s[key] = s.get(key, 0) + delta
        return s

    return Node(
        name=name,
        input_keys=set(),
        output_keys={key},
        cin=always_true,
        fn=fn,
        cout=has_keys(key),
    )
