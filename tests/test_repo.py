"""Repository guards: the team skeleton is in place, nothing internal reaches a repository that will
be public, and tests only read files that ship with it."""

from __future__ import annotations

import base64
import json
import re
import stat
import subprocess
import tomllib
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


def any_spelling(name: str) -> str:
    """A two-word name also matches with a hyphen, an underscore or nothing between the words
    ("x y", "x-y", "x_y", "XY"), the way agent keys and skill names are written."""
    if "[" in name:  # already a pattern
        return name
    return re.sub(r"[ -]", "[-_ ]?", name)


# Names of private projects, clients and the internal team that must never appear here. They are
# stored encoded so that this file passes its own check: the guard has no exceptions.
BANNED = [
    re.compile(rf"\b{any_spelling(base64.b64decode(b64).decode())}\b", re.IGNORECASE)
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
    r"|[\w.+-]+@(?:[\w-]+\.)*example\.(?:com|org|net))$",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", re.IGNORECASE)
BINARY = re.compile(r"\.(png|jpe?g|gif|webp|ico|woff2?|ttf|pdf|zip|sqlite|db|bin)$", re.IGNORECASE)
LOCKFILE = "uv.lock"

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
        f"{f}: {word.pattern}"
        for f in repo_files()
        if not BINARY.search(f)
        for word in BANNED
        if word.search(read(f))
    ]
    assert hits == []


def test_no_personal_email_address() -> None:
    hits = [
        f"{f}: {email}"
        for f in repo_files()
        if not BINARY.search(f) and f != LOCKFILE
        for email in EMAIL.findall(read(f))
        if not ALLOWED_EMAIL.match(email)
    ]
    assert hits == []


def test_tests_read_only_files_inside_the_repository() -> None:
    # No file names a path on the developer's machine: not the tests (they would read outside the
    # repository), not the docs, not the code.
    outside = re.compile(r"(/Users/|/home/|~/Documents|\.\./\.\./\.\./)")
    files = [
        f
        for f in repo_files()
        if not BINARY.search(f) and f not in {"tests/test_repo.py", LOCKFILE}  # holds the pattern
    ]
    assert files
    assert [f for f in files if outside.search(read(f))] == []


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
