"""
Unit tests for the pre-commit synthetic tag enforcement hook.
Validates Hard Rule #3: synthetic data must always carry the tag.
"""

import tempfile
import textwrap
from pathlib import Path

from infra.hooks.check_synthetic_tag import check_file


def _write_temp(content: str) -> str:
    f = tempfile.NamedTemporaryFile(
        suffix="_producer.py", delete=False, mode="w", encoding="utf-8"
    )
    f.write(textwrap.dedent(content))
    f.close()
    return f.name


def test_file_with_synthetic_tag_passes() -> None:
    path = _write_temp(
        """
        def produce_event():
            payload = {"synthetic": True, "origin": "red_team", "amount": 100}
            kafka.produce(payload)
    """
    )
    assert check_file(path) is True


def test_file_without_synthetic_tag_fails() -> None:
    path = _write_temp(
        """
        def produce_event():
            payload = {"amount": 100}
            kafka.produce(payload)
    """
    )
    assert check_file(path) is False


def test_base_file_is_exempt() -> None:
    f = tempfile.NamedTemporaryFile(
        suffix=".py",
        prefix="base_",
        delete=False,
        mode="w",
        encoding="utf-8",
    )
    f.write("def something(): pass")
    f.close()
    assert check_file(f.name) is True


def test_file_marking_generated_data_as_real_fails() -> None:
    path = _write_temp(
        """
        def build_history():
            return [{"amount": 5, "metadata": {"synthetic": False}}]
    """
    )
    assert check_file(path) is False


def test_pinecone_write_without_tag_fails() -> None:
    path = _write_temp(
        """
        def store(index):
            index.upsert(vectors=[])
    """
    )
    assert check_file(path) is False


def test_repo_files_pass() -> None:
    root = Path(__file__).resolve().parents[2]
    files = [
        *(root / "red_team").rglob("*.py"),
        *(root / "ingestion" / "producers").rglob("*.py"),
    ]
    assert files
    assert [str(f) for f in files if not check_file(str(f))] == []
