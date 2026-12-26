"""Tests for the ``sanitize.py`` helper script of *geneforgelang*.

The module under test is a small standalone script (it reads ``sys.argv[1]``,
rewrites the file in place and prints a confirmation).  Because importing it
would execute it against pytest's own ``sys.argv``, the tests drive the *real*
script through a subprocess and assert on its observable behaviour:

* hyphens between an identifier and a following alphanumeric token become
  underscores (``MT-ND1`` -> ``MT_ND1``),
* hyphens that are not preceded by a letter are left alone,
* the file is rewritten in place, UTF-8 content is preserved,
* the run is idempotent, other files are untouched,
* usage errors (missing argument / missing file) fail loudly.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

# --------------------------------------------------------------------------- #
# Locate the script under test
# --------------------------------------------------------------------------- #
_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parent if _TESTS_DIR.name == "tests" else _TESTS_DIR

_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".tox",
    ".nox",
    "build",
    "dist",
    ".mypy_cache",
    ".pytest_cache",
}


def _find_script() -> Path | None:
    """Return the path of ``sanitize.py`` or ``None`` when it cannot be found."""
    candidates = [
        _REPO_ROOT / "src" / "geneforgelang" / "utils" / "sanitize.py",
        _REPO_ROOT / "geneforgelang" / "utils" / "sanitize.py",
        _REPO_ROOT / "sanitize.py",
        _TESTS_DIR / "sanitize.py",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    for root, dirs, files in os.walk(_REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in _EXCLUDED_DIRS]
        if "sanitize.py" in files:
            return Path(root) / "sanitize.py"
    return None


SCRIPT = _find_script()

pytestmark = pytest.mark.skipif(
    SCRIPT is None, reason="sanitize.py script could not be located"
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Execute the real script with ``sys.executable``."""
    env = dict(os.environ)
    # The script prints non-ASCII characters; force UTF-8 I/O so the assertion
    # on stdout is platform independent.
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd) if cwd is not None else str(_REPO_ROOT),
        env=env,
        timeout=120,
        check=False,
    )


@pytest.fixture
def write_file(tmp_path):
    """Return a factory writing UTF-8 content into ``tmp_path``."""

    def _write(content: str, name: str = "input.gfl") -> Path:
        target = tmp_path / name
        target.write_text(content, encoding="utf-8", newline="\n")
        return target

    return _write


def _sanitize(write_file, content: str, name: str = "input.gfl") -> str:
    """Write ``content``, run the script on it and return the new content."""
    target = write_file(content, name=name)
    result = _run(str(target))
    assert result.returncode == 0, f"script failed:\n{result.stderr}"
    return target.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Core transformation
# --------------------------------------------------------------------------- #
def test_hyphen_between_letters_becomes_underscore(write_file):
    assert _sanitize(write_file, "MT-ND1") == "MT_ND1"


def test_hyphen_before_digits_becomes_underscore(write_file):
    assert _sanitize(write_file, "gene-1") == "gene_1"


def test_lowercase_identifiers_are_sanitized(write_file):
    assert _sanitize(write_file, "mt-nd1") == "mt_nd1"


def test_trailing_underscore_after_hyphen_is_kept(write_file):
    # ``[a-zA-Z0-9]+`` stops before the underscore, only "MT-ND" is replaced.
    assert _sanitize(write_file, "MT-ND_1") == "MT_ND_1"


def test_all_occurrences_are_replaced(write_file):
    assert _sanitize(write_file, "MT-ND1 MT-ND2 MT-ND3") == "MT_ND1 MT_ND2 MT_ND3"


def test_replacement_happens_on_every_line(write_file):
    content = "use MT-ND1;\nuse MT-ND2;\n"
    assert _sanitize(write_file, content) == "use MT_ND1;\nuse MT_ND2;\n"


def test_only_first_pair_of_a_chain_is_replaced(write_file):
    # ``re.sub`` scans non-overlapping matches: after "alpha-beta" the scan
    # resumes at the second hyphen, which is no longer preceded by a letter.
    assert _sanitize(write_file, "alpha-beta-gamma") == "alpha_beta-gamma"


def test_hyphen_inside_string_literal_is_replaced(write_file):
    assert _sanitize(write_file, 'x = "MT-ND1"\n') == 'x = "MT_ND1"\n'


def test_hyphen_inside_comment_is_replaced(write_file):
    assert _sanitize(write_file, "# MT-ND1 region\n") == "# MT_ND1 region\n"


# --------------------------------------------------------------------------- #
# Non-matching edge cases (must stay untouched)
# --------------------------------------------------------------------------- #
def test_hyphen_after_digit_is_untouched(write_file):
    assert _sanitize(write_file, "ND1-ND2") == "ND1-ND2"


def test_numeric_dates_are_untouched(write_file):
    assert _sanitize(write_file, "2024-01-01") == "2024-01-01"


def test_leading_hyphen_is_untouched(write_file):
    assert _sanitize(write_file, "-MT-ND1") == "-MT_ND1"


def test_trailing_hyphen_is_untouched(write_file):
    assert _sanitize(write_file, "MT-") == "MT-"


def test_double_hyphen_is_untouched(write_file):
    assert _sanitize(write_file, "MT--ND1") == "MT--ND1"


def test_hyphen_followed_by_punctuation_is_untouched(write_file):
    assert _sanitize(write_file, "MT-!") == "MT-!"


def test_content_without_hyphens_is_unchanged(write_file):
    content = "program demo:\n  x = 1\n"
    assert _sanitize(write_file, content) == content


def test_whitespace_and_indentation_are_preserved(write_file):
    content = "  MT-ND1\n\tgene-2\n\n"
    assert _sanitize(write_file, content) == "  MT_ND1\n\tgene_2\n\n"


def test_utf8_content_is_preserved(write_file):
    assert _sanitize(write_file, "MT-ND1 café niño\n") == "MT_ND1 café niño\n"


# --------------------------------------------------------------------------- #
# Script-level behaviour
# --------------------------------------------------------------------------- #
def test_success_exit_code_and_clean_stderr(write_file):
    target = write_file("MT-ND1")
    result = _run(str(target))
    assert result.returncode == 0
    assert result.stderr == ""


def test_prints_confirmation_message(write_file):
    target = write_file("MT-ND1")
    result = _run(str(target))
    assert "Identificadores sanitizados" in result.stdout
    assert "✅" in result.stdout


def test_run_is_idempotent(write_file):
    target = write_file("MT-ND1 and MT-ND2")
    assert _run(str(target)).returncode == 0
    first = target.read_text(encoding="utf-8")
    assert first == "MT_ND1 and MT_ND2"

    second = _run(str(target))
    assert second.returncode == 0
    assert target.read_text(encoding="utf-8") == first


def test_empty_file_is_handled_gracefully(write_file):
    target = write_file("")
    result = _run(str(target))
    assert result.returncode == 0
    assert target.read_text(encoding="utf-8") == ""


def test_other_files_are_not_modified(write_file, tmp_path):
    target = write_file("MT-ND1", name="a.gfl")
    other = write_file("keep-MT-ND1", name="b.gfl")

    result = _run(str(target))
    assert result.returncode == 0
    assert target.read_text(encoding="utf-8") == "MT_ND1"
    assert other.read_text(encoding="utf-8") == "keep-MT-ND1"


def test_no_extra_files_are_created(write_file, tmp_path):
    target = write_file("MT-ND1")
    assert _run(str(target)).returncode == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["input.gfl"]


def test_relative_path_argument_is_supported(write_file, tmp_path):
    write_file("MT-ND1", name="rel.gfl")
    result = _run("rel.gfl", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "rel.gfl").read_text(encoding="utf-8") == "MT_ND1"


def test_missing_argument_fails_with_index_error(tmp_path):
    result = _run()
    assert result.returncode != 0
    assert "IndexError" in result.stderr


def test_missing_input_file_fails_with_file_not_found(tmp_path):
    result = _run(str(tmp_path / "does_not_exist.gfl"))
    assert result.returncode != 0
    assert "FileNotFoundError" in result.stderr


def test_script_is_executable_as_a_plain_python_file():
    assert SCRIPT.suffix == ".py"
    source = SCRIPT.read_text(encoding="utf-8")
    assert "sys.argv[1]" in source
    assert "re.sub" in source
