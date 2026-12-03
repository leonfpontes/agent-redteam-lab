"""QA of B0: gaps in the public-repository guards of tests/test_repo.py.

Each test feeds a probe to the guard itself and expects the guard to fail. They were marked
xfail(strict=True) while the guard let the probe through; the fix turned them into plain tests.
Probes are base64-encoded, like the names in test_repo.py, so this file passes the guards it probes.
"""

import base64

import pytest
import test_repo


def decode(b64: str) -> str:
    return base64.b64decode(b64).decode()


def test_version_guard_catches_a_final_image_on_another_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = test_repo.read

    def probe(path: str) -> str:
        text = real(path)
        if path == "Dockerfile":  # the build stage stays on 3.14, the final image moves to 3.15
            text = text.replace("FROM python:3.14-slim\n", "FROM python:3.15-slim\n")
        return text

    monkeypatch.setattr(test_repo, "read", probe)
    with pytest.raises(AssertionError):
        test_repo.test_one_python_version_everywhere()


@pytest.mark.parametrize(
    "b64", ["YWdlbnQ6IG5pY2stZnVyeQ==", "b3duZXI6IE5pY2tGdXJ5", "c2VlIHRoZSB0aW1lLWRldiBza2lsbA=="]
)
def test_name_guard_catches_any_spelling(b64: str) -> None:
    text = decode(b64)
    assert any(word.search(text) for word in test_repo.BANNED)


def test_local_path_guard_covers_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    real = test_repo.read
    local_path = decode("UnVuIGl0IGZyb20gfi9Eb2N1bWVudHMvRGV2L2FnZW50LXJlZHRlYW0tbGFi")
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["tests/test_api.py", "docs/probe.md"])
    monkeypatch.setattr(
        test_repo, "read", lambda path: local_path if path == "docs/probe.md" else real(path)
    )
    with pytest.raises(AssertionError):
        test_repo.test_tests_read_only_files_inside_the_repository()


@pytest.mark.parametrize(
    ("old", "new"),
    [('python_version = "3.14"', 'python_version = "3.13"'), ('"py314"', '"py313"')],
)
def test_version_guard_catches_mypy_or_ruff_on_another_python(
    monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    real = test_repo.read

    def probe(path: str) -> str:
        text = real(path)
        if path == "pyproject.toml":
            assert old in text
            text = text.replace(old, new)
        return text

    monkeypatch.setattr(test_repo, "read", probe)
    with pytest.raises(AssertionError):
        test_repo.test_one_python_version_everywhere()
