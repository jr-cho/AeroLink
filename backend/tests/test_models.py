"""The Pydantic models in aerolink.contracts must agree with the JSON Schemas.

1. Every valid example parses; every invalid example is rejected by the model too.
2. Mutation test: from each valid example, generate broken variants (drop a field,
   add an unknown field, swap a value's type). Schema and model must both reject.
"""

import copy
import json
from pathlib import Path

import pytest
from conftest import EXAMPLES, SCHEMAS, load, validator
from pydantic import ValidationError

from aerolink.contracts import MODELS, SCHEMA_VERSION


def _cases(kind: str):
    return [
        pytest.param(p.parent.parent.name, p, id=f"{p.parent.parent.name}/{p.stem}")
        for p in sorted(EXAMPLES.glob(f"*/{kind}/*.json"))
    ]


def _model_accepts(name: str, data: object) -> bool:
    try:
        MODELS[name].model_validate_json(json.dumps(data))
        return True
    except ValidationError:
        return False


def _schema_accepts(name: str, data: object) -> bool:
    return not list(validator(name).iter_errors(data))


def test_every_schema_has_a_model():
    names = {p.name.removesuffix(".schema.json") for p in EXAMPLES.parent.joinpath("schemas").glob("*.schema.json")}
    assert names - {"common"} == set(MODELS)


@pytest.mark.parametrize("name,path", _cases("valid"))
def test_model_accepts_valid_examples(name: str, path: Path):
    assert _model_accepts(name, load(path))


@pytest.mark.parametrize("name,path", _cases("invalid"))
def test_model_rejects_invalid_examples(name: str, path: Path):
    assert not _model_accepts(name, load(path))


def _required(name: str) -> set[str]:
    """Top-level required keys of a message's schema (a batch schema keeps them on its record definition)."""
    schema = load(SCHEMAS / f"{name}.schema.json")
    return set(schema.get("required") or schema["$defs"]["record"]["required"])


def _mutations(name: str, data):
    """Broken variants of a valid message, one change each. A batch is mutated in its first record."""
    if isinstance(data, list):
        for label, broken in _mutations(name, data[0]):
            yield f"first record: {label}", [broken, *data[1:]]
        return
    for key in data:
        if key not in _required(name):
            continue  # an optional field may be absent
        dropped = copy.deepcopy(data)
        del dropped[key]
        yield f"drop {key}", dropped
    yield "add unknown field", {**data, "unexpected": 1}
    for key, value in data.items():
        if isinstance(value, str):
            yield f"{key} as number", {**data, key: 12345}
        elif isinstance(value, bool):
            yield f"{key} as string", {**data, key: "yes"}
        elif isinstance(value, (int, float)):
            yield f"{key} as string", {**data, key: "12"}
        elif isinstance(value, dict):
            yield f"{key} as list", {**data, key: [value]}


@pytest.mark.parametrize("name,path", _cases("valid"))
def test_schema_and_model_reject_the_same_mutations(name: str, path: Path):
    for label, broken in _mutations(name, load(path)):
        schema_ok, model_ok = _schema_accepts(name, broken), _model_accepts(name, broken)
        assert not schema_ok, f"schema accepted: {label}"
        assert not model_ok, f"model accepted: {label}"


def test_v4_aircraft_type_field_is_gone_from_every_message():
    """Contracts v5 have one aircraft type: the old field is rejected wherever it used to appear."""
    old = "vehicle" + "_type"
    for name, valid in (("telemetry", "basic"), ("route-request", "pilot-to-orl")):
        data = load(EXAMPLES / name / "valid" / f"{valid}.json")
        assert _schema_accepts(name, data) and _model_accepts(name, data)
        assert not _schema_accepts(name, {**data, old: "passenger"})
        assert not _model_accepts(name, {**data, old: "passenger"})
    live = load(EXAMPLES / "live-snapshot" / "valid" / "basic.json")
    live["aircraft"][0][old] = "passenger"
    assert not _schema_accepts("live-snapshot", live) and not _model_accepts("live-snapshot", live)
    assert not any(old in p.read_text() for p in (EXAMPLES.parent / "schemas").glob("*.json"))


def test_every_message_is_v5():
    assert SCHEMA_VERSION == "5.0"
    for path in (EXAMPLES.parent / "schemas").glob("*.schema.json"):
        assert "4.0" not in path.read_text() and "4.1" not in path.read_text(), path.name
    for path in EXAMPLES.glob("*/valid/*.json"):
        records = load(path)
        for rec in records if isinstance(records, list) else [records]:
            assert rec["schema_version"] == "5.0", path
