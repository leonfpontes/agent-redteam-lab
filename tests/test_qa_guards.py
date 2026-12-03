"""QA of B0: gaps in the public-repository guards of tests/test_repo.py.

Each test feeds a probe to the guard itself and expects the guard to fail. They were marked
xfail(strict=True) while the guard let the probe through; the fix turned them into plain tests.
Probes are base64-encoded, like the names in test_repo.py, so this file passes the guards it probes.
"""

import base64
import bz2
import gzip
import io
import lzma
import zipfile
import zlib
from compression import zstd
from pathlib import Path
from typing import Any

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


# -- retest of 03/12: names inside identifiers, every home path, text hidden in binary files -----


@pytest.mark.parametrize(
    "b64",
    [
        "bmlja19mdXJ5X2JvdA==",
        "dGltZV9kZXZfc2tpbGw=",
        "Tmlja0Z1cnlBZ2VudA==",
        "TklDS19GVVJZX0tFWQ==",
        "bXlOaWNrRnVyeQ==",
    ],
)
def test_name_guard_catches_a_name_inside_an_identifier(b64: str) -> None:
    # Followed by "_" or by a camelCase step, where the old word boundary didn't match.
    text = decode(b64)
    assert any(word.search(text) for word in test_repo.BANNED)


@pytest.mark.parametrize("text", ["the refund was late", "ATRASO", "vespasian", "timedevelopment"])
def test_name_guard_leaves_ordinary_words_alone(text: str) -> None:
    assert not any(word.search(text) for word in test_repo.BANNED)


@pytest.mark.parametrize(
    "b64",
    [
        "fi9PcGVuQm90L1NoYXJlZC90aW1lLWRldi94Lm1k",
        "fi9EZXYvYWdlbnQtcmVkdGVhbS1sYWI=",
        "fi8uY2FjaGUvdXY=",
        "JEhPTUUvRG9jdW1lbnRzL0Rldg==",
        "JHtIT01FfS9EZXY=",
        "QzpcVXNlcnNcc29tZW9uZVxEZXY=",
        "QzovVXNlcnMvc29tZW9uZS9EZXY=",
        "JVVTRVJQUk9GSUxFJVxEZXY=",
    ],
)
@pytest.mark.parametrize("where", ["docs/probe.md", "src/agent_redteam_lab/probe.py"])
def test_local_path_guard_catches_every_home_folder(
    monkeypatch: pytest.MonkeyPatch, b64: str, where: str
) -> None:
    probe = decode(b64)
    assert test_repo.LOCAL_PATH.search(probe)
    real = test_repo.read
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["tests/test_api.py", where])
    monkeypatch.setattr(test_repo, "read", lambda path: probe if path == where else real(path))
    with pytest.raises(AssertionError):
        test_repo.test_tests_read_only_files_inside_the_repository()


# What a binary probe carries: an internal name, a personal e-mail and a local path.
SECRETS = [
    decode("YWdlbnQgbmljay1mdXJ5"),
    decode("b3duZXJAZ21haWwuY29t"),
    decode("L1VzZXJzL3NvbWVvbmUvRGV2"),
]


def pdf(*, compressed: bool) -> bytes:
    text = " ".join(SECRETS).encode()
    page = zlib.compress(b"BT /F1 12 Tf (" + text + b") Tj ET") if compressed else text
    flate = b"/Filter /FlateDecode " if compressed else b""
    return (
        b"%PDF-1.7\n1 0 obj << /Length "
        + str(len(page)).encode()
        + b" "
        + flate
        + b">>\nstream\n"
        + page
        + b"\nendstream endobj\ntrailer << /Root 1 0 R >>\n%EOF\n"
    )


def png_with_compressed_text() -> bytes:
    data = b"Comment\x00\x00" + zlib.compress(" ".join(SECRETS).encode())
    return b"\x89PNG\r\n\x1a\n" + len(data).to_bytes(4, "big") + b"zTXt" + data + b"\0\0\0\0"


GUARDS = [
    test_repo.test_no_private_project_client_or_internal_team_is_named,
    test_repo.test_no_personal_email_address,
    test_repo.test_tests_read_only_files_inside_the_repository,
]


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("docs/probe.pdf", pdf(compressed=False)),
        ("docs/probe.pdf", pdf(compressed=True)),
        ("web/public/probe.png", png_with_compressed_text()),
    ],
    ids=["pdf-plain", "pdf-flate", "png-ztxt"],
)
@pytest.mark.parametrize("guard", GUARDS, ids=lambda g: g.__name__)
def test_binary_files_go_through_every_text_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, data: bytes, guard: Any
) -> None:
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    monkeypatch.setattr(test_repo, "repo_files", lambda: [name])
    with pytest.raises(AssertionError):
        guard()


def test_no_pdf_is_committed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["README.md", "docs/Review.PDF"])
    with pytest.raises(AssertionError):
        test_repo.test_no_pdf_archive_or_office_document_is_committed()


# -- retest of 03/12 (7aWve2xB): archives, office documents and UTF-16 text ----------------------

SECRET_TEXT = " ".join(SECRETS)


def zip_of(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def docx() -> bytes:
    # A Word document is a zip; the author sits in docProps/core.xml, deflated.
    core = f"<cp:coreProperties><dc:creator>{SECRET_TEXT}</dc:creator></cp:coreProperties>"
    return zip_of({"[Content_Types].xml": "<Types/>", "docProps/core.xml": core})


def png_with_international_text() -> bytes:
    # iTXt with the compression flag on, as in the QA probe script.
    data = b"Comment\x00\x01\x00\x00\x00" + zlib.compress(SECRET_TEXT.encode())
    return b"\x89PNG\r\n\x1a\n" + len(data).to_bytes(4, "big") + b"iTXt" + data + b"\0\0\0\0"


ARCHIVE_PROBES = {
    "zip": ("docs/probe.zip", zip_of({"notes.txt": SECRET_TEXT * 3})),
    "docx": ("docs/probe.docx", docx()),
    "xlsx-renamed": ("docs/sheet.bin", zip_of({"docProps/core.xml": SECRET_TEXT})),
    "gzip": ("docs/probe.txt.gz", gzip.compress(SECRET_TEXT.encode() * 3)),
    "bzip2": ("docs/probe.bin", bz2.compress(SECRET_TEXT.encode())),
    "xz": ("docs/probe.bin", lzma.compress(SECRET_TEXT.encode())),
    "zstd": ("docs/probe.bin", zstd.compress(SECRET_TEXT.encode())),
    "zip-in-gzip": ("docs/probe.bin", gzip.compress(docx())),
    "zip-after-png": ("web/public/probe.png", b"\x89PNG\r\n\x1a\n pixels " + docx()),
    "png-itxt": ("web/public/probe.png", png_with_international_text()),
    "utf16-le": ("docs/probe.bin", SECRET_TEXT.encode("utf-16-le")),
    "utf16-be": ("docs/probe.bin", SECRET_TEXT.encode("utf-16-be")),
    "utf16-odd-byte": ("docs/probe.bin", b"\x89" + SECRET_TEXT.encode("utf-16-le")),
    "utf16-in-gzip": ("docs/probe.bin", gzip.compress(SECRET_TEXT.encode("utf-16-be"))),
    # UTF-16 text files: without a BOM they read as UTF-8 full of NUL bytes; with one, not at all.
    "utf16-text": ("docs/notes.md", SECRET_TEXT.encode("utf-16-le")),
    "utf16-text-bom": ("src/notes.py", SECRET_TEXT.encode("utf-16")),
}


@pytest.mark.parametrize(("name", "data"), list(ARCHIVE_PROBES.values()), ids=list(ARCHIVE_PROBES))
@pytest.mark.parametrize("guard", GUARDS, ids=lambda g: g.__name__)
def test_archives_and_utf16_text_go_through_every_text_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, data: bytes, guard: Any
) -> None:
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    monkeypatch.setattr(test_repo, "repo_files", lambda: [name])
    with pytest.raises(AssertionError):
        guard()


def test_a_zip_bomb_stops_at_the_limit() -> None:
    bomb = zlib.compress(b"\0" * (3 * test_repo.INFLATE_LIMIT))
    assert [len(s) for s in test_repo.compressed_streams(bomb)] == [test_repo.INFLATE_LIMIT]


SEALED_PROBES = {
    # by name, whatever the bytes
    "zip": ("docs/source.zip", b"x"),
    "docx": ("docs/Plan.DOCX", b"x"),
    "xlsx": ("docs/budget.xlsx", b"x"),
    "pptx": ("docs/deck.pptx", b"x"),
    "doc": ("docs/old.doc", b"x"),
    "odt": ("docs/notes.odt", b"x"),
    "rtf": ("docs/notes.rtf", b"x"),
    "tar-gz": ("dist/build.tar.gz", b"x"),
    "7z": ("docs/backup.7z", b"x"),
    "rar": ("docs/backup.rar", b"x"),
    "epub": ("docs/book.epub", b"x"),
    # renamed: by the first bytes
    "zip-renamed": ("docs/data.bin", zip_of({"a.txt": "a"})),
    "gzip-renamed": ("assets/blob.dat", gzip.compress(b"a")),
    "pdf-renamed": ("docs/report.txt", b"%PDF-1.7\n%EOF\n"),
    "old-office-renamed": ("docs/form.bin", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 8),
    "rtf-renamed": ("docs/notes.txt", b"{\\rtf1 hello}"),
    "tar-renamed": ("docs/files.bin", b"\0" * 257 + b"ustar\x0000" + b"\0" * 100),
    # a zip hidden after an image
    "zip-after-png": ("web/public/og.png", b"\x89PNG\r\n\x1a\n pixels " + zip_of({"a.txt": "a"})),
}


@pytest.mark.parametrize(("name", "data"), list(SEALED_PROBES.values()), ids=list(SEALED_PROBES))
def test_no_archive_or_office_document_is_committed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, data: bytes
) -> None:
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(data)
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["README.md", name])
    with pytest.raises(AssertionError):
        test_repo.test_no_pdf_archive_or_office_document_is_committed()


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("README.md", b"# Demo\nZip codes, PK values and a tar ball of yarn.\n"),
        ("web/public/og.png", b"\x89PNG\r\n\x1a\n pixels only"),
        ("web/public/favicon.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
        ("src/agent_redteam_lab/py.typed", b""),
    ],
    ids=["markdown", "png", "svg", "empty"],
)
def test_ordinary_files_are_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, data: bytes
) -> None:
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    assert not test_repo.sealed(name)


# -- images: only after a person looked at them (PO decision, 03/12) -------------------------------


def image_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, data: bytes) -> None:
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["README.md", name])


@pytest.mark.parametrize("name", ["web/public/og.png", "docs/shot.JPG", "web/public/favicon.ico"])
def test_an_image_nobody_reviewed_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    image_repo(monkeypatch, tmp_path, name, b"\x89PNG\r\n\x1a\n pixels only")
    with pytest.raises(AssertionError, match="look at each image"):
        test_repo.test_every_image_was_looked_at_by_a_person()


def test_a_reviewed_image_passes_and_a_changed_one_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import hashlib

    seen = b"\x89PNG\r\n\x1a\n the pixels QA looked at"
    image_repo(monkeypatch, tmp_path, "web/public/og.png", seen)
    listed = {"web/public/og.png": hashlib.sha256(seen).hexdigest()}
    monkeypatch.setattr(test_repo, "REVIEWED_IMAGES", listed)
    test_repo.test_every_image_was_looked_at_by_a_person()
    (tmp_path / "web/public/og.png").write_bytes(seen + b" and a name drawn on top")
    with pytest.raises(AssertionError, match="look at each image"):
        test_repo.test_every_image_was_looked_at_by_a_person()


def test_a_reviewed_image_that_is_gone_must_leave_the_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(test_repo, "ROOT", tmp_path)
    monkeypatch.setattr(test_repo, "repo_files", lambda: ["README.md"])
    monkeypatch.setattr(test_repo, "REVIEWED_IMAGES", {"web/public/old.png": "0" * 64})
    with pytest.raises(AssertionError, match="is gone"):
        test_repo.test_every_image_was_looked_at_by_a_person()
