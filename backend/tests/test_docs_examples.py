"""The JSON examples in ``contracts/README.md`` must be real: each one validates against its schema, and is the same
document as the matching file under ``contracts/examples/valid``.
"""

import json
import re

import pytest
from conftest import EXAMPLES, REPO, load, validator

README = REPO / "contracts" / "README.md"

# README heading -> (schema, example file)
SECTIONS = {
    "Telemetry (one record)": ("telemetry", "basic"),
    "Telemetry (batch)": ("telemetry", "batch"),
    "Route request": ("route-request", "pilot-to-orl"),
    "Route response": ("route-response", "ok-two-options"),
    "Route selection": ("route-selection", "pick-recommended"),
    "Flight": ("flight", "landed-with-result"),
    "Traffic": ("traffic", "now-and-predicted"),
    "Live snapshot": ("live-snapshot", "basic"),
    "Pilot snapshot": ("pilot-snapshot", "flying"),
    "Reroute decision": ("reroute-decision", "accept"),
}


def _readme_examples() -> dict[str, object]:
    text = README.read_text()
    found = {}
    for title in SECTIONS:
        m = re.search(rf"### {re.escape(title)}\n\n```json\n(.*?)```", text, re.S)
        assert m, f"no JSON example under '### {title}' in contracts/README.md"
        found[title] = json.loads(m.group(1))
    return found


EXAMPLES_IN_README = _readme_examples()


@pytest.mark.parametrize("title", list(SECTIONS))
def test_readme_example_is_valid_and_matches_the_example_file(title: str):
    schema, name = SECTIONS[title]
    example = EXAMPLES_IN_README[title]
    assert not list(validator(schema).iter_errors(example))
    assert example == load(EXAMPLES / schema / "valid" / f"{name}.json")


def test_readme_shows_every_message():
    schemas = {p.name.removesuffix(".schema.json") for p in (REPO / "contracts" / "schemas").glob("*.schema.json")}
    assert schemas - {"common"} == {schema for schema, _ in SECTIONS.values()}


def test_readme_names_the_current_version():
    assert "# AeroLink contracts v5.0" in README.read_text()
