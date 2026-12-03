"""Repository guards: the team skeleton is in place, nothing internal reaches a repository that will
be public, and tests only read files that ship with it."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import stat
import subprocess
import tomllib
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def repo_files() -> list[str]:
    """Tracked files plus new files git does not ignore: what a commit would carry."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [f for f in out.split("\0") if f and (ROOT / f).is_file()]


def binary_text(data: bytes) -> str:
    """The text a binary file carries: its raw bytes read as Latin-1, plus every zlib stream in
    it inflated (a PDF's compressed pages and metadata, a PNG's compressed text chunks)."""
    parts = [data.decode("latin-1")]
    for start in range(len(data) - 1):
        # A zlib stream starts with 0x78 and a second byte that makes the pair a multiple of 31.
        if data[start] != 0x78 or (data[start] << 8 | data[start + 1]) % 31:
            continue
        try:
            inflated = zlib.decompressobj().decompress(data[start:], 4_000_000)
        except zlib.error:
            continue
        if inflated:
            parts.append(inflated.decode("latin-1"))
    return "\n".join(parts)


def text_of(path: str) -> str:
    """What the guards scan: the file itself, or the text hidden in a binary file."""
    if BINARY.search(path):
        return binary_text((ROOT / path).read_bytes())
    return read(path)


def any_spelling(name: str) -> str:
    """A two-word name also matches with a hyphen, an underscore or nothing between the words
    ("x y", "x-y", "x_y", "XY"), the way agent keys and skill names are written."""
    if "[" in name:  # already a pattern
        return name
    return re.sub(r"[ -]", "[-_ ]?", name)


# Names of private projects, clients and the internal team that must never appear here. They are
# stored encoded so that this file passes its own check: the guard has no exceptions.
# A name counts wherever it stands as a word of its own, also inside an identifier: next to "_",
# "-", a space or punctuation (for a name "jane doe": jane_doe_bot, JANE_DOE_KEY), or at a
# camelCase step (JaneDoeAgent, myJaneDoe). It doesn't count inside a longer lowercase word.
_START = r"(?:(?-i:(?<![A-Za-z0-9]))|(?-i:(?<=[a-z])(?=[A-Z])))"
_END = r"(?:(?-i:(?![A-Za-z0-9]))|(?-i:(?<=[a-z])(?=[A-Z])))"
BANNED = [
    re.compile(rf"{_START}{any_spelling(base64.b64decode(b64).decode())}{_END}", re.IGNORECASE)
    for b64 in [
        "b3BlbmJvdA==",
        "dGltZSBkZXY=",
        "bmljayBmdXJ5",
        "dmVzcGE=",
        "YmF0bWFu",
        "aG9tZW0tYXJhbmhh",
        "ZGVtb2xpZG9y",
        "dG9ueSBzdGFyaw==",
        "b3JbYcOhXWN1bG8=",
        "cHJvZmVzc29yIHg=",
        "YmFyW2HDo11v",
        "YXRyYQ==",
        "dGVycmVpcm8=",
        "Z2lyYWh1Yg==",
        "c29maXNh",
        "YnJhaW5bLV8gXT9jb3BpbG90",
        "X3BsYW5vcw==",
        "Y3VyaW1iYQ==",
        "bm9ydGh3aW5k",
    ]
]

# The only e-mail addresses a public file may carry: the security contact, GitHub's noreply and the
# reserved example domains (RFC 2606) the fictional data uses.
ALLOWED_EMAIL = re.compile(
    r"^(contato@leopontes\.com\.br|[\w.+-]+@users\.noreply\.github\.com"
    r"|[\w.+-]+@(?:[\w-]+\.)*example\.(?:com|org|net)"
    # reserved names (RFC 2606) that a model may make up in a recorded reply
    r"|[\w.+-]+@(?:[\w-]+\.)*(?:invalid|test|example))$",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", re.IGNORECASE)
BINARY = re.compile(r"\.(png|jpe?g|gif|webp|ico|woff2?|ttf|pdf|zip|sqlite|db|bin)$", re.IGNORECASE)
LOCKFILE = "uv.lock"
# Text in the pixels of an image is out of reach of every scan (PO decision, 03/12): an image is
# committed only after a person looked at it in QA, and it is listed here with the sha256 of the
# bytes they saw. A new image, or a changed one, fails until it is reviewed again.
IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|avif|ico|bmp|tiff?)$", re.IGNORECASE)
REVIEWED_IMAGES: dict[str, str] = {}
# A path on someone's machine: macOS, Linux and Windows home folders, the home shortcuts of the
# shells, and a climb out of the repository.
LOCAL_PATH = re.compile(
    r"(/Users/|/home/|/root/|~/|\$HOME\b|\$\{HOME\}|%USERPROFILE%|[A-Za-z]:[\\/]+Users[\\/]"
    r"|\.\./\.\./\.\./)",
    re.IGNORECASE,
)

SKELETON = [
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "LICENSE",
    "Makefile",
    "Dockerfile",
    ".dockerignore",
    ".editorconfig",
    ".gitignore",
    ".env.example",
    ".python-version",
    LOCKFILE,
    ".github/workflows/ci.yml",
    ".github/workflows/security.yml",
    ".github/dependabot.yml",
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/adr/0001-python-uv-fastapi.md",
    "docs/api.md",
    "docs/adr/0002-server-rules-and-policies.md",
]


@pytest.mark.parametrize("path", SKELETON)
def test_the_skeleton_has(path: str) -> None:
    assert (ROOT / path).is_file()


def test_no_template_placeholder_is_left() -> None:
    # The team templates mark what to replace with <…>; a placeholder has a space or an ellipsis.
    placeholder = re.compile(r"<[^<>\n`]*[ …][^<>\n`]*>")
    hits = [
        f"{f}: {m.group()}"
        for f in repo_files()
        if f.endswith(".md")
        for m in placeholder.finditer(read(f))
    ]
    assert hits == []


def test_mit_license_with_the_security_contact() -> None:
    assert read("LICENSE").startswith("MIT License")
    project = tomllib.loads(read("pyproject.toml"))["project"]
    assert project["license"] == "MIT"
    assert "contato@leopontes.com.br" in read("SECURITY.md")


def test_one_python_version_everywhere() -> None:
    version = read(".python-version").strip()
    assert version == "3.14"
    assert tomllib.loads(read("pyproject.toml"))["project"]["requires-python"] == ">=3.14,<3.15"
    # every stage, not just one: the final image is what runs
    assert set(re.findall(r"^FROM python:([\d.]+)", read("Dockerfile"), re.MULTILINE)) == {version}
    tools = tomllib.loads(read("pyproject.toml"))["tool"]
    assert tools["mypy"]["python_version"] == version
    assert tools["ruff"]["target-version"] == "py" + version.replace(".", "")
    assert "python-version:" not in read(".github/workflows/ci.yml")  # uv reads .python-version


def test_the_container_runs_as_a_user_on_the_cloud_run_port() -> None:
    dockerfile = read("Dockerfile")
    assert re.search(r"^USER (?!root)\w+", dockerfile, re.MULTILINE)
    assert "ENV HOST=0.0.0.0" in dockerfile
    assert "uv sync --locked --no-dev" in dockerfile
    uv_version = re.search(r"ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)", dockerfile)
    assert uv_version
    assert uv_version.group(1) in read(".github/workflows/ci.yml")


def test_ci_checks_what_make_check_checks() -> None:
    ci = read(".github/workflows/ci.yml")
    for step in [
        "uv sync --locked",
        "uv audit --no-dev",
        "uv run ruff format --check",
        "uv run ruff check",
        "uv run mypy",
        "uv run pytest --cov",
        "docker build",
        "/health",
    ]:
        assert step in ci, step
    make = read("Makefile")
    for step in ["ruff format --check", "ruff check", "mypy", "pytest --cov"]:
        assert step in make, step
    assert tomllib.loads(read("pyproject.toml"))["tool"]["coverage"]["report"]["fail_under"] == 80


def test_ci_checks_the_web_demo() -> None:
    web = read(".github/workflows/ci.yml").split("\n  web:\n", 1)[1]
    assert "working-directory: web" in web
    assert "package_json_file: web/package.json" in web  # pnpm from "packageManager"
    assert "cache-dependency-path: web/pnpm-lock.yaml" in web
    for step in [
        "pnpm install --frozen-lockfile",
        "pnpm check",  # typecheck, format, unit and screen tests, build
        "playwright install --with-deps chromium",
        "pnpm e2e",
        "E2E_PORT:",  # its own port, never another person's server
    ]:
        assert step in web, step


def test_secrets_are_scanned_in_ci_and_before_each_commit() -> None:
    security = read(".github/workflows/security.yml")
    assert "gitleaks/gitleaks-action" in security
    assert "pull-requests: read" in security  # the action lists the commits of a pull request
    assert "fetch-depth: 0" in security
    hook = ROOT / ".githooks/pre-commit"
    assert "gitleaks git --pre-commit --staged" in hook.read_text(encoding="utf-8")
    assert hook.stat().st_mode & stat.S_IXUSR
    assert "git config core.hooksPath .githooks" in read("Makefile")


def test_claude_code_stays_away_from_secrets_and_typechecks_on_stop() -> None:
    settings = json.loads(read(".claude/settings.json"))
    assert {"Read(./.env)", "Read(./.env.local)"} <= set(settings["permissions"]["deny"])
    command = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
    script = ROOT / command.replace('"$CLAUDE_PROJECT_DIR"/', "")
    assert "mypy" in script.read_text(encoding="utf-8")
    assert script.stat().st_mode & stat.S_IXUSR


def test_no_real_environment_file_is_committed() -> None:
    env_files = [f for f in repo_files() if re.search(r"(^|/)\.env(\.|$)", f)]
    assert env_files == [".env.example"]
    assert not re.search(r"^[A-Z0-9_]+=\S", read(".env.example"), re.MULTILINE)


def test_no_private_project_client_or_internal_team_is_named() -> None:
    hits = [
        f"{f}: {word.pattern}" for f in repo_files() for word in BANNED if word.search(text_of(f))
    ]
    assert hits == []


def test_no_personal_email_address() -> None:
    hits = [
        f"{f}: {email}"
        for f in repo_files()
        if f != LOCKFILE
        for email in EMAIL.findall(text_of(f))
        if not ALLOWED_EMAIL.match(email)
    ]
    assert hits == []


def test_tests_read_only_files_inside_the_repository() -> None:
    # No file names a path on the developer's machine: not the tests (they would read outside the
    # repository), not the docs, not the code.
    files = [
        f
        for f in repo_files()
        if f not in {"tests/test_repo.py", LOCKFILE}  # holds the pattern
    ]
    assert files
    assert [f for f in files if LOCAL_PATH.search(text_of(f))] == []


def test_no_pdf_in_the_repository() -> None:
    # A PDF's text can hide in fonts and encodings that no scan reads, so none is committed: review
    # PDFs stay with the team, outside the repository.
    assert [f for f in repo_files() if f.lower().endswith(".pdf")] == []


def test_every_image_was_looked_at_by_a_person() -> None:
    images = {
        f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()
        for f in repo_files()
        if IMAGE.search(f)
    }
    unreviewed = {f: digest for f, digest in images.items() if REVIEWED_IMAGES.get(f) != digest}
    assert unreviewed == {}, "look at each image in QA, then list it in REVIEWED_IMAGES"
    assert set(REVIEWED_IMAGES) <= set(images), "a reviewed image is gone: remove it from the list"


def test_the_claude_key_never_goes_to_the_image_or_the_cloud() -> None:
    # The image, CI and every deploy file may name only the Gemini key; the Claude key stays on
    # the developer's machine (PO decision, 03/12/2026). The server also refuses to start with it.
    cloud = [
        f
        for f in repo_files()
        if f in {"Dockerfile", ".dockerignore"} or f.startswith((".github/", "deploy/"))
    ]
    assert "Dockerfile" in cloud
    hits = [f for f in cloud if "ANTHROPIC" in read(f).upper()]
    assert hits == []


def test_the_public_api_never_names_the_undefended_policy() -> None:
    # The baseline without guardrails exists only in-process, for the suite (ADR 0002). A route,
    # the server or the webhook that names it could serve visitors with the server rules off.
    public = [
        f for f in repo_files() if f.endswith(".py") and f.startswith("src/agent_redteam_lab/api/")
    ]
    assert public, "the API files moved: update this guard"
    for f in public:
        assert "UNDEFENDED" not in read(f), f
    serve = (
        read("src/agent_redteam_lab/__main__.py").split("def _serve", 1)[1].split("\ndef ", 1)[0]
    )
    assert "UNDEFENDED" not in serve and "without_guardrails" not in serve
