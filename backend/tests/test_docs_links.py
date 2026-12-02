"""The docs only point at things that exist.

* Every relative Markdown link in the README and the docs resolves to a file or folder, and a `#anchor` on a Markdown
  target matches one of that file's headings (GitHub's slug rules).
* Every repository path and `python -m aerolink.<module>` that the docs name in backticks exists, and so does every
  module file named in `docs/ARCHITECTURE.md`.
"""

import re
import subprocess
from pathlib import Path

import pytest
from conftest import REPO

DOCS = [
    REPO / "README.md",
    *sorted((REPO / "docs").glob("*.md")),
    REPO / "contracts" / "README.md",
    REPO / "backend" / "eval-results" / "README.md",
]
PKG = REPO / "backend" / "src" / "aerolink"

FENCE = re.compile(r"^```.*?^```", re.S | re.M)
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$", re.M)
SPAN = re.compile(r"`([^`\n]+)`")
ROOTS = ("backend/", "web/", "docs/", "scripts/", "contracts/", "airspace/", "caddy/", ".github/", "basemap/")


def _prose(path: Path) -> str:
    """The Markdown without fenced code blocks."""
    return FENCE.sub("", path.read_text())


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"[`*_]", "", heading).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    return {_slug(h) for h in HEADING.findall(_prose(path))}


def _links(path: Path) -> list[str]:
    return LINK.findall(_prose(path))


def _rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_relative_links_resolve(doc: Path):
    missing = []
    for target in _links(doc):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target):  # http:, https:, mailto:
            continue
        file_part, _, anchor = target.partition("#")
        file_part = file_part.split("?")[0]
        dest = doc if not file_part else (doc.parent / file_part).resolve()
        if not dest.exists():
            missing.append(target)
        elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
            missing.append(f"{target} (no such heading in {_rel(dest)})")
    assert not missing, f"{_rel(doc)} links to things that do not exist: {missing}"


def _named_paths(text: str) -> set[str]:
    out = set()
    for span in SPAN.findall(text):
        span = span.strip()
        if span.startswith(ROOTS) and not re.search(r"[\s*<>{}$]|\.\.\.", span):
            out.add(span.rstrip("/"))
    return out


def _git_ignored(path: str) -> bool:
    """A path the repo deliberately leaves out (e.g. ``basemap/``, downloaded by scripts/basemap.sh): docs may name it
    even where it does not exist yet, such as on a fresh CI checkout."""
    # Also try it as a directory: a `dir/` ignore rule only matches a missing path when it ends in "/".
    return any(subprocess.run(["git", "check-ignore", "-q", p], cwd=REPO).returncode == 0 for p in (path, path + "/"))


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_named_repository_paths_exist(doc: Path):
    missing = sorted(p for p in _named_paths(_prose(doc)) if not (REPO / p).exists() and not _git_ignored(p))
    assert not missing, f"{_rel(doc)} names paths that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_python_modules_run_with_dash_m_exist(doc: Path):
    text = doc.read_text()
    missing = []
    for mod in sorted(set(re.findall(r"python -m (aerolink(?:\.\w+)+)", text))):
        rel = Path(*mod.split(".")[1:])
        base = PKG / rel
        if not (base.with_suffix(".py").exists() or (base / "__init__.py").exists()):
            missing.append(mod)
    assert not missing, f"{_rel(doc)} runs modules that do not exist: {missing}"


def test_architecture_names_only_existing_modules():
    """Every `something.py` in ARCHITECTURE.md is a file of the backend package, the backend tests, or the scripts."""
    arch = REPO / "docs" / "ARCHITECTURE.md"
    py_files = [
        p.as_posix()
        for p in (*PKG.rglob("*.py"), *(REPO / "backend" / "tests").rglob("*.py"), *(REPO / "scripts").glob("*.py"))
    ]
    missing = []
    for span in sorted(set(SPAN.findall(_prose(arch)))):
        if span.startswith(ROOTS):  # full paths are checked by test_named_repository_paths_exist
            continue
        if re.fullmatch(r"[\w./-]+\.py", span) and not any(f.endswith("/" + span) for f in py_files):
            missing.append(span)
    assert not missing, f"docs/ARCHITECTURE.md names modules that do not exist: {missing}"
