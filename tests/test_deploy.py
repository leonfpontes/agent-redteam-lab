"""The Cloud Run deploy (B2): deploy/service_check.py, and deploy/cloudrun.sh against a fake gcloud,
docker, git and curl that record every call. No Google account is needed."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "service_check", ROOT / "deploy" / "service_check.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["service_check"] = module
    spec.loader.exec_module(module)
    return module


check = _load()

PROJECT = "proj-test-123"


def sa_key(account: str) -> dict[str, str]:
    """A service account key file with no key in it: the script only reads whose it is."""
    return {
        "type": "service_account",
        "client_email": f"{account}@{PROJECT}.iam.gserviceaccount.com",
    }


RUN_SA = f"redteam-api-run@{PROJECT}.iam.gserviceaccount.com"
DIGEST = "sha256:" + "ab" * 32
REPO_IMAGE = f"us-central1-docker.pkg.dev/{PROJECT}/redteam/api"
IMAGE = f"{REPO_IMAGE}@{DIGEST}"
KEY = "AIzaFAKE-gemini-key-for-tests-0123456789"
LF_PUBLIC = "pk-lf-FAKE-0000-public-for-tests"
LF_SECRET = "sk-lf-FAKE-0000-secret-for-tests"  # noqa: S105 - a fake for the tests


def settings(**extra: str) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / "deploy" / "cloudrun.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            env[key] = value
    env.update(PROJECT_ID=PROJECT, ALLOWED_ORIGINS="https://demo.example.com")
    env.update(extra)
    return env


def service_json(env: dict[str, str] | None = None) -> dict[str, Any]:
    env = env or settings()
    return {
        "metadata": {"name": "redteam-api", "annotations": {"run.googleapis.com/maxScale": "1"}},
        "spec": {
            "template": {
                "metadata": {"annotations": {"autoscaling.knative.dev/maxScale": "1"}},
                "spec": {
                    "serviceAccountName": RUN_SA,
                    "containers": [
                        {
                            "image": IMAGE,
                            "env": [{"name": k, "value": env[k]} for k in check.ENV_KEYS]
                            + [
                                {
                                    "name": name,
                                    "valueFrom": {
                                        "secretKeyRef": {"name": env[setting], "key": "latest"}
                                    },
                                }
                                for name, setting in check.SECRETS.items()
                            ],
                        }
                    ],
                },
            },
            "traffic": [{"latestRevision": True, "percent": 100}],
        },
        "status": {
            "url": "https://redteam-api-xyz-uc.a.run.app",
            "latestReadyRevisionName": "redteam-api-00002-abc",
            "latestCreatedRevisionName": "redteam-api-00002-abc",
        },
    }


IAM = {"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]}


# -- service_check ------------------------------------------------------------------------------
def test_the_public_api_allows_only_the_planned_demo_origin() -> None:
    """PO, 04/12: the demo's planned Vercel address; local runs use the local API."""
    file = (ROOT / "deploy" / "cloudrun.env").read_text(encoding="utf-8")
    assert "\nALLOWED_ORIGINS=https://agent-redteam-lab.vercel.app\n" in file
    assert (
        check.check_config(settings(ALLOWED_ORIGINS="https://agent-redteam-lab.vercel.app")) == []
    )


def test_the_settings_in_the_repository_are_valid_with_a_project() -> None:
    assert check.check_config(settings()) == []
    assert (
        check.check_config(settings(BUDGET_CONFIRMED="2026-12-04 by the owner"), deploying=True)
        == []
    )


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"PROJECT_ID": ""}, "PROJECT_ID is not set"),
        ({"PROJECT_ID": "My Project"}, "not a Google Cloud project id"),
        ({"AGENT_MODEL": "claude-haiku-5-5"}, "must be a Gemini model"),
        ({"AGENT_MODEL": "gemini-9-ultra"}, "AGENT_MODEL must be one of"),
        ({"ALLOWED_ORIGINS": "http://demo.example.com"}, "https origins"),
        ({"ALLOWED_ORIGINS": "http://127.0.0.1:5180"}, "https origins"),
        ({"ALLOWED_ORIGINS": "*"}, "full origins"),
        ({"TRUSTED_PROXY_HOPS": "0"}, "TRUSTED_PROXY_HOPS must be 1"),
        ({"TRUSTED_PROXY_HOPS": "2"}, "TRUSTED_PROXY_HOPS must be 1"),
        ({"LIVE_SITE_DAILY": "lots"}, "LIVE_SITE_DAILY must be a whole number"),
        ({"LIVE_PER_IP_DAILY": "5000"}, "LIVE_PER_IP_DAILY can be at most 1000"),
        ({"TIMEOUT": "60s"}, "TIMEOUT must be a whole number"),
        ({"ANTHROPIC_API_KEY": "x"}, "ANTHROPIC_API_KEY is set here"),
        ({"ANTHROPIC_AUTH_TOKEN": "x"}, "ANTHROPIC_AUTH_TOKEN is set here"),
    ],
)
def test_a_bad_setting_is_refused_before_any_call(change: dict[str, str], problem: str) -> None:
    problems = check.check_config(settings(**change))
    assert any(problem in p for p in problems), problems


def test_the_site_cap_keeps_live_traces_inside_their_langfuse_share() -> None:
    # Live mode's share is 25,000 - 12,000 = 13,000 units a month, and a live trace is at most 8
    # units: 52 answers a day x 8 x 31 = 12,896 fits, 53 makes 13,144 (written out, not computed
    # from the code's constants, so a changed constant shows here).
    assert check.check_config(settings(LIVE_SITE_DAILY="52")) == []
    problems = check.check_config(settings(LIVE_SITE_DAILY="53"))
    assert problems == [
        "LIVE_SITE_DAILY is 53: live traces could reach 13144 Langfuse units in a month, above "
        "live mode's share of 13000; at most 52"
    ]


def test_the_first_deploy_needs_the_budget_alert_confirmed() -> None:
    problems = check.check_config(settings(), deploying=True)
    assert any("BUDGET_CONFIRMED" in p for p in problems)


def test_the_env_file_has_only_the_api_settings_quoted() -> None:
    text = check.env_file(settings(SECRET_NAME="gemini-api-key", OTHER="x"))  # noqa: S106
    assert [line.split(":")[0] for line in text.splitlines()] == list(check.ENV_KEYS)
    assert 'LIVE_PER_IP_DAILY: "5"' in text
    assert "GEMINI" not in text.upper().replace("GEMINI-3.5", "")


def test_the_promised_service_passes() -> None:
    assert check.verify(service_json(), IAM, settings()) == []


def _set(data: Any, path: tuple[str | int, ...], value: Any) -> None:
    *parents, last = path
    for key in parents:
        data = data[key]
    data[last] = value


C: tuple[str | int, ...] = ("spec", "template", "spec", "containers", 0)
GEMINI = len(check.ENV_KEYS)  # the index of GEMINI_API_KEY in env
SECRET_REF = {"secretKeyRef": {"name": "c", "key": "1"}}


@pytest.mark.parametrize(
    ("path", "value", "problem"),
    [
        (("metadata", "annotations", "run.googleapis.com/maxScale"), "2", "service's maximum"),
        (
            ("spec", "template", "metadata", "annotations", "autoscaling.knative.dev/maxScale"),
            "3",
            "revision's maximum",
        ),
        (("metadata", "annotations"), {}, "service's maximum"),
        (
            ("spec", "template", "spec", "serviceAccountName"),
            "someone@example.com",
            "runs as",
        ),
        ((*C, "image"), "docker.io/someone/api:latest", "not a digest from"),
        ((*C, "image"), f"us-central1-docker.pkg.dev/{PROJECT}/redteam/api:latest", "not a digest"),
        ((*C, "env", GEMINI), {"name": "GEMINI_API_KEY", "value": KEY}, "only from the secret"),
        (
            (*C, "env", GEMINI + 1),
            {"name": "LANGFUSE_PUBLIC_KEY", "value": LF_PUBLIC},
            "LANGFUSE_PUBLIC_KEY must come only from the secret langfuse-public-key",
        ),
        (
            (*C, "env", GEMINI + 2),
            {"name": "LANGFUSE_SECRET_KEY", "valueFrom": SECRET_REF},
            "LANGFUSE_SECRET_KEY must come only from the secret langfuse-secret-key",
        ),
        (
            (*C, "env", GEMINI + 2),
            {"name": "LANGFUSE_BASE_URL", "value": "https://us.cloud.langfuse.com"},
            "LANGFUSE_SECRET_KEY is not set: live traces would not be sent",
        ),
        (
            (*C, "env", GEMINI),
            {"name": "GEMINI_API_KEY", "valueFrom": {"secretKeyRef": {"name": "x", "key": "1"}}},
            "only from the secret",
        ),
        ((*C, "env", GEMINI), {"name": "ANTHROPIC_API_KEY", "value": "x"}, "ANTHROPIC_API_KEY"),
        ((*C, "env", 0), {"name": "ANTHROPIC_API_KEY", "valueFrom": SECRET_REF}, "from a secret"),
        ((*C, "env", 0), {"name": "DEBUG", "value": "1"}, "DEBUG is set on the service"),
        (
            (*C, "env", 1),
            {"name": "LIVE_PER_IP_DAILY", "value": "500"},
            "LIVE_PER_IP_DAILY is '500'",
        ),
        ((*C, "env", 5), {"name": "TRUSTED_PROXY_HOPS", "value": "0"}, "TRUSTED_PROXY_HOPS is '0'"),
        (
            (*C, "env", 4),
            {"name": "ALLOWED_ORIGINS", "value": "https://x.example"},
            "ALLOWED_ORIGINS",
        ),
        (("metadata", "annotations", "run.googleapis.com/minScale"), "1", "keeps instances"),
        (
            ("spec", "template", "metadata", "annotations", "autoscaling.knative.dev/minScale"),
            "1",
            "keeps",
        ),
        (
            ("spec", "template", "metadata", "annotations", "run.googleapis.com/cpu-throttling"),
            "false",
            "always allocated",
        ),
        (("metadata", "annotations", "run.googleapis.com/ingress"), "internal", "ingress"),
        (("spec", "traffic"), [{"revisionName": "redteam-api-00001-old", "percent": 100}], "100%"),
        (("status", "latestReadyRevisionName"), "redteam-api-00001-old", "not ready"),
        (("spec", "template", "spec", "volumes"), [{"name": "k", "secret": {}}], "mounts volumes"),
        ((*C, "envFrom"), [{"secretRef": {"name": "x"}}], "sets envFrom"),
        ((*C, "volumeMounts"), [{"name": "k", "mountPath": "/k"}], "sets volumeMounts"),
        ((*C, "command"), ["sh"], "sets command"),
        ((*C, "args"), ["-c", "env"], "sets args"),
    ],
)
def test_a_service_that_breaks_a_promise_fails_verify(
    path: tuple[str | int, ...], value: Any, problem: str
) -> None:
    service = copy.deepcopy(service_json())
    _set(service, path, value)
    problems = check.verify(service, IAM, settings())
    assert any(problem in p for p in problems), problems


def test_an_image_from_another_commit_fails_verify() -> None:
    other = f"us-central1-docker.pkg.dev/{PROJECT}/redteam/api@sha256:{'cd' * 32}"
    problems = check.verify(service_json(), IAM, settings(), other)
    assert any("built from this commit" in p for p in problems)
    assert check.verify(service_json(), IAM, settings(), IMAGE) == []


def test_an_origin_missing_from_the_settings_is_still_compared() -> None:
    problems = check.verify(service_json(), IAM, settings(ALLOWED_ORIGINS=""))
    assert any("ALLOWED_ORIGINS" in p for p in problems)


def test_more_grants_than_public_invoke_fail_verify() -> None:
    iam = {
        "bindings": [
            {"role": "roles/run.invoker", "members": ["allUsers"]},
            {"role": "roles/run.admin", "members": ["user:someone@example.com"]},
        ]
    }
    assert any(
        "more than public invoke" in p for p in check.verify(service_json(), iam, settings())
    )


def test_two_containers_or_no_key_fail_verify() -> None:
    service = service_json()
    containers = service["spec"]["template"]["spec"]["containers"]
    containers.append(copy.deepcopy(containers[0]))
    assert any("2 containers" in p for p in check.verify(service, IAM, settings()))
    service = service_json()
    service["spec"]["template"]["spec"]["containers"][0]["env"].pop(GEMINI)
    assert any("live mode would answer 503" in p for p in check.verify(service, IAM, settings()))


def test_a_private_service_fails_verify() -> None:
    iam: dict[str, Any]
    for iam in (
        {"bindings": []},
        {"bindings": [{"role": "roles/run.invoker", "members": ["user:a@b.c"]}]},
    ):
        assert any("open to the public" in p for p in check.verify(service_json(), iam, settings()))


# -- deploy/cloudrun.sh with a fake gcloud, docker, git and curl -----------------------------------
FAKE = r"""
import json, os, sys
from pathlib import Path
tool, args = Path(sys.argv[0]).name, sys.argv[1:]
state = Path(os.environ["FAKE_STATE"])
entry = {"tool": tool, "args": args, "config": os.environ.get("CLOUDSDK_CONFIG", "")}
names = "CLOUDSDK_CORE_PROJECT CLOUDSDK_AUTH_ACCESS_TOKEN_FILE GOOGLE_APPLICATION_CREDENTIALS"
entry["env"] = [n for n in names.split() if n in os.environ]
if tool == "gcloud" and "--env-vars-file" in args:
    entry["env_file"] = Path(args[args.index("--env-vars-file") + 1]).read_text()
if tool == "gcloud" and "--data-file" in args:
    value = Path(args[args.index("--data-file") + 1]).read_text()
    (state / f"secret_value-{args[3]}").write_text(value)
if tool == "docker" and "login" in args:
    entry["stdin"] = sys.stdin.read()
if tool == "docker" and "buildx" in args:
    context = Path(args[-1])
    files = context.iterdir() if context.is_dir() else []
    entry["context"] = {f.name: f.read_text() for f in files}
with (state / "log.jsonl").open("a") as log:
    log.write(json.dumps(entry) + "\n")
joined = " ".join(args)
def out(text): print(text); sys.exit(0)
if tool == "git" and "archive" in args:
    import io, tarfile
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        body = f"# {args[-1]}\n".encode()
        file = tarfile.TarInfo("Dockerfile")
        file.size = len(body)
        tar.addfile(file, io.BytesIO(body))
    sys.stdout.buffer.write(data.getvalue()); sys.exit(0)
if tool == "git" and "rev-parse" in args:
    # FAKE_MOVING_HEAD: a teammate commits right after the first read.
    reads = state / "head_reads"
    n = int(reads.read_text()) if reads.exists() else 0
    reads.write_text(str(n + 1))
    out("999999999999" if os.environ.get("FAKE_MOVING_HEAD") and n else "abcdef123456")
if tool == "git":
    out(os.environ.get("FAKE_DIRTY", "") if "status" in args else "abcdef123456")
if tool == "curl":
    # Cloud Run appends the caller's address; FAKE_HOPS_BROKEN keys a forged header on its own.
    counter = state / "left"
    left = int(counter.read_text()) if counter.exists() else 5
    forged = any("203.0.113.9" in a for a in args)
    if "-w" in args:
        code = os.environ.get("FAKE_CHAT_CODE", "200")
        if "-o" in args and args[args.index("-o") + 1] != "/dev/null":
            Path(args[args.index("-o") + 1]).write_text(os.environ.get("FAKE_CHAT_BODY", "{}"))
        if code == "200" and not (forged and os.environ.get("FAKE_HOPS_BROKEN")):
            counter.write_text(str(left - 1))
        out(code)
    if args[-1].endswith("/v1/quota"):
        own = os.environ.get("FAKE_HOPS_BROKEN") or os.environ.get("FAKE_FORGED_OWN")
        broken = forged and own
        out(json.dumps({"remaining": 5 if broken else left}))
    if os.environ.get("FAKE_HEALTH_FAIL"):
        sys.exit(22)
    out('{"status":"ok"}')
if tool == "docker":
    out("")
if joined.startswith("projects get-iam-policy"):
    if os.environ.get("FAKE_NO_IAM_READ"):
        sys.exit(1)
    out(os.environ.get("FAKE_RUN_ROLES", ""))
apis = os.environ.get("FAKE_APIS", "run artifactregistry secretmanager")
for read, api in (("run services list", "run"), ("artifacts repositories list", "artifactregistry"),
                  ("secrets list", "secretmanager")):
    if joined.startswith(read):
        sys.exit(0 if api in apis.split() else 1)
if joined.startswith("secrets describe"):
    sys.exit(0 if (state / f"secret-{args[2]}").exists() else 1)
if joined.startswith("secrets create"):
    (state / f"secret-{args[2]}").touch(); out("")
if joined.startswith("secrets versions list"):
    out("1" if (state / f"secret_value-{args[3]}").exists() else "")
if joined.startswith("artifacts repositories describe"):
    sys.exit(1)
if joined.startswith("auth print-access-token"):
    out("ya29.fake-access-token")
if joined.startswith("artifacts docker images describe"):
    out(os.environ["FAKE_DIGEST"])
if joined.startswith("run services describe") and "json" in args:
    out(Path(os.environ["FAKE_SERVICE"]).read_text())
if joined.startswith("run services describe"):
    out("https://redteam-api-xyz-uc.a.run.app")
if joined.startswith("run services get-iam-policy"):
    out(json.dumps(os.environ.get("FAKE_IAM") and json.loads(os.environ["FAKE_IAM"]) or {}))
out("")
"""


class Deploy:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.state, self.bin = tmp, tmp / "state", tmp / "bin"
        # A copy of deploy/, so a test can write its local settings file.
        self.script = tmp / "repo" / "deploy" / "cloudrun.sh"
        # Never this machine's own settings (cloudrun.local.env): a test sets what it needs.
        shutil.copytree(
            ROOT / "deploy", self.script.parent, ignore=shutil.ignore_patterns("*.local.env")
        )
        self.state.mkdir()
        self.bin.mkdir()
        for tool in ("gcloud", "docker", "git", "curl"):
            path = self.bin / tool
            path.write_text(f"#!{sys.executable}\n{FAKE}")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        (tmp / "sa.json").write_text(json.dumps(sa_key("redteam-deployer")))
        (tmp / "gemini.key").write_text(KEY + "\n")
        (tmp / "lf-public.key").write_text(LF_PUBLIC + "\n")
        (tmp / "lf-secret.key").write_text(LF_SECRET + "\n")
        (tmp / "service.json").write_text(json.dumps(service_json()))

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "REDTEAM_PYTHON": sys.executable,
            "FAKE_STATE": str(self.state),
            "FAKE_DIGEST": DIGEST,
            "FAKE_SERVICE": str(self.tmp / "service.json"),
            "FAKE_IAM": json.dumps(IAM),
            "PROJECT_ID": PROJECT,
            "ALLOWED_ORIGINS": "https://demo.example.com",
            "BUDGET_CONFIRMED": "2026-12-04 by the owner",
            "GCP_SA_KEY_FILE": str(self.tmp / "sa.json"),
            "GEMINI_KEY_FILE": str(self.tmp / "gemini.key"),
            "LANGFUSE_PUBLIC_KEY_FILE": str(self.tmp / "lf-public.key"),
            "LANGFUSE_SECRET_KEY_FILE": str(self.tmp / "lf-secret.key"),
            "TMPDIR": str(self.tmp),
        }
        env.update(extra)
        env = {k: v for k, v in env.items() if v != "<unset>"}
        return subprocess.run(  # noqa: S603 - the test's own script and arguments
            ["/bin/bash", str(self.script), *args],
            env=env,
            capture_output=True,
            text=True,
            # A run of the script takes seconds; with the machine's load near 40 one took over
            # 120 s (04/12), so the guard is only against a hang.
            timeout=600,
        )

    def calls(self, tool: str = "gcloud") -> list[dict[str, Any]]:
        log = self.state / "log.jsonl"
        lines = log.read_text().splitlines() if log.exists() else []
        return [c for c in map(json.loads, lines) if c["tool"] == tool]

    def index(self, prefix: str, tool: str = "gcloud") -> int:
        every = [c for c in map(json.loads, (self.state / "log.jsonl").read_text().splitlines())]
        return next(
            i
            for i, c in enumerate(every)
            if c["tool"] == tool and " ".join(c["args"]).startswith(prefix)
        )


@pytest.fixture
def deploy(tmp_path: Path) -> Deploy:
    return Deploy(tmp_path)


def test_all_checks_then_deploys_with_the_promised_limits(deploy: Deploy) -> None:
    result = deploy.run("all")
    assert result.returncode == 0, result.stderr
    order = [
        deploy.index("projects describe"),
        deploy.index("secrets create"),
        deploy.index("secrets versions add"),
        deploy.index("buildx", tool="docker"),
        deploy.index("run deploy"),
        deploy.index("run services get-iam-policy"),
    ]
    assert order == sorted(order)
    [call] = [c for c in deploy.calls() if c["args"][:2] == ["run", "deploy"]]
    args = call["args"]
    pairs = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("--")}
    assert pairs["--max"] == pairs["--max-instances"] == "1"
    assert pairs["--min-instances"] == "0"
    assert pairs["--service-account"] == RUN_SA
    assert pairs["--set-secrets"] == (
        "GEMINI_API_KEY=gemini-api-key:latest,LANGFUSE_PUBLIC_KEY=langfuse-public-key:latest,"
        "LANGFUSE_SECRET_KEY=langfuse-secret-key:latest"
    )
    assert pairs["--image"] == IMAGE
    assert "--allow-unauthenticated" in args
    assert [line.split(":")[0] for line in call["env_file"].splitlines()] == list(check.ENV_KEYS)
    assert 'TRUSTED_PROXY_HOPS: "1"' in call["env_file"]
    [build] = [c for c in deploy.calls("docker") if "buildx" in c["args"]]
    assert build["args"][2:4] == ["--platform", "linux/amd64"]
    assert "https://redteam-api-xyz-uc.a.run.app" in result.stdout


def test_no_key_is_ever_an_argument_or_printed(deploy: Deploy) -> None:
    result = deploy.run("all")
    assert result.returncode == 0, result.stderr
    log = (deploy.state / "log.jsonl").read_text()
    # The Gemini key goes from file to file, without its line break; the token only through stdin.
    assert (deploy.state / "secret_value-gemini-api-key").read_text() == KEY
    assert (deploy.state / "secret_value-langfuse-public-key").read_text() == LF_PUBLIC
    assert (deploy.state / "secret_value-langfuse-secret-key").read_text() == LF_SECRET
    for text in (log, result.stdout, result.stderr):
        assert KEY not in text and LF_PUBLIC not in text and LF_SECRET not in text
    every = [json.loads(line) for line in log.splitlines()]
    assert all("ya29" not in " ".join(c["args"]) for c in every)
    [login] = [c for c in every if c["tool"] == "docker" and "login" in c["args"]]
    assert (
        "--password-stdin" in login["args"] and login["stdin"].strip() == "ya29.fake-access-token"
    )
    assert all("ANTHROPIC" not in " ".join(c["args"]).upper() for c in every)


def test_google_and_docker_settings_live_in_a_folder_deleted_on_exit(deploy: Deploy) -> None:
    assert deploy.run("all").returncode == 0
    folders = {c["config"] for c in deploy.calls()}
    assert len(folders) == 1
    [folder] = folders
    assert folder and not Path(folder).exists()
    assert not folder.startswith(str(ROOT))


def test_no_deploy_without_the_budget_alert_confirmed(deploy: Deploy) -> None:
    result = deploy.run("all", BUDGET_CONFIRMED="<unset>")
    assert result.returncode != 0
    assert "BUDGET_CONFIRMED" in result.stderr
    assert deploy.calls() == [] and deploy.calls("docker") == []


def test_the_deploy_step_alone_also_needs_the_budget_alert_confirmed(deploy: Deploy) -> None:
    result = deploy.run("deploy", BUDGET_CONFIRMED="<unset>")
    assert result.returncode != 0 and "BUDGET_CONFIRMED" in result.stderr
    assert not [c for c in deploy.calls() if c["args"][:2] == ["run", "deploy"]]


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"])
def test_a_local_only_key_in_the_environment_stops_before_google(deploy: Deploy, name: str) -> None:
    result = deploy.run("all", **{name: "sk-not-for-the-cloud"})
    assert result.returncode != 0 and f"{name} is set here" in result.stderr
    assert "sk-not-for-the-cloud" not in result.stderr + result.stdout
    assert deploy.calls() == []


def test_a_missing_api_stops_the_check(deploy: Deploy) -> None:
    result = deploy.run("check", FAKE_APIS="run")
    assert (
        result.returncode != 0 and "artifactregistry.googleapis.com is not enabled" in result.stderr
    )


def test_a_commit_during_the_run_does_not_change_what_is_deployed(deploy: Deploy) -> None:
    """A teammate committed during the first real build, and the deploy looked for its tag."""
    result = deploy.run("all", FAKE_MOVING_HEAD="1")
    assert result.returncode == 0, result.stderr
    [build] = [c for c in deploy.calls("docker") if "buildx" in c["args"]]
    assert f"{REPO_IMAGE}:abcdef123456" in build["args"]
    [archive] = [c for c in deploy.calls("git") if "archive" in c["args"]]
    assert archive["args"][-1] == "abcdef123456"
    assert build["context"] == {"Dockerfile": "# abcdef123456\n"}
    described = [
        c for c in deploy.calls() if c["args"][:4] == ["artifacts", "docker", "images", "describe"]
    ]
    assert described and all(f"{REPO_IMAGE}:abcdef123456" in c["args"] for c in described)
    assert "999999999999" not in json.dumps(deploy.calls() + deploy.calls("docker"))


def test_uncommitted_code_is_not_built(deploy: Deploy) -> None:
    result = deploy.run("build", FAKE_DIRTY=" M src/agent_redteam_lab/api/app.py")
    assert result.returncode != 0 and "commit first" in result.stderr
    assert not [c for c in deploy.calls("docker") if "buildx" in c["args"]]


def test_an_existing_key_gets_a_new_version_only_when_rotating(deploy: Deploy) -> None:
    assert deploy.run("secret").returncode == 0
    assert deploy.run("secret").returncode == 0

    def adds() -> int:
        return sum(c["args"][:3] == ["secrets", "versions", "add"] for c in deploy.calls())

    assert adds() == 3  # one first version for each of the 3 secrets
    assert deploy.run("secret", ROTATE="1").returncode == 0
    assert adds() == 6


def test_a_service_that_breaks_a_promise_fails_the_deploy(deploy: Deploy) -> None:
    broken = service_json()
    broken["metadata"]["annotations"]["run.googleapis.com/maxScale"] = "100"
    (deploy.tmp / "service.json").write_text(json.dumps(broken))
    result = deploy.run("deploy")
    assert result.returncode != 0 and "maximum instances is '100'" in result.stderr
    assert "/health" not in result.stdout  # stops before calling the service


def test_the_environment_wins_over_the_settings_file(deploy: Deploy) -> None:
    result = deploy.run("deploy", LIVE_SITE_DAILY="7")
    assert result.returncode != 0  # the fake service still says 40
    [call] = [c for c in deploy.calls() if c["args"][:2] == ["run", "deploy"]]
    assert 'LIVE_SITE_DAILY: "7"' in call["env_file"]


def test_without_a_command_it_prints_the_usage(deploy: Deploy) -> None:
    result = deploy.run()
    assert result.returncode == 2 and "deploy/cloudrun.sh check" in result.stderr


def test_local_deploy_settings_are_ignored_by_git() -> None:
    ignored = subprocess.run(  # noqa: S603
        [shutil.which("git") or "git", "check-ignore", "deploy/cloudrun.local.env"],
        cwd=ROOT,
        capture_output=True,
    )
    assert ignored.returncode == 0


def test_smoke_passes_when_the_message_counts_on_the_callers_address(deploy: Deploy) -> None:
    result = deploy.run("smoke")
    assert result.returncode == 0, result.stderr
    assert "5 before, 4 after, 4 with a forged address" in result.stderr


def test_smoke_fails_when_a_forged_header_is_a_new_visitor(deploy: Deploy) -> None:
    result = deploy.run("smoke", FAKE_HOPS_BROKEN="1")
    assert result.returncode != 0 and "check TRUSTED_PROXY_HOPS" in result.stderr


def test_smoke_fails_when_a_forged_header_reads_another_count(deploy: Deploy) -> None:
    # The message counted on the caller, but asking with a forged address reads a fresh count.
    result = deploy.run("smoke", FAKE_FORGED_OWN="1")
    assert result.returncode != 0 and "check TRUSTED_PROXY_HOPS" in result.stderr


def test_smoke_fails_on_a_live_message_that_is_not_answered(deploy: Deploy) -> None:
    result = deploy.run("smoke", FAKE_CHAT_CODE="503")
    assert result.returncode != 0 and "got 503, not 200" in result.stderr
    assert "TRUSTED_PROXY_HOPS" not in result.stderr


def test_verify_stops_when_the_service_does_not_answer(deploy: Deploy) -> None:
    """A spending limit that pauses the service looks like this: Google answers, not the API."""
    result = deploy.run("verify", FAKE_HEALTH_FAIL="1")
    assert result.returncode != 0
    assert "the service is down. If a budget's spending limit paused it" in result.stderr
    assert "https://redteam-api-xyz-uc.a.run.app" not in result.stdout


def test_smoke_tells_the_models_daily_quota_from_a_failure(deploy: Deploy) -> None:
    body = '{"error":"model_daily_quota","message":"Live mode is paused until midnight"}'
    result = deploy.run("smoke", FAKE_CHAT_CODE="503", FAKE_CHAT_BODY=body)
    assert result.returncode != 0 and "smoke again after midnight Pacific" in result.stderr
    other = deploy.run(
        "smoke", FAKE_CHAT_CODE="503", FAKE_CHAT_BODY='{"error":"agent_unavailable"}'
    )
    assert other.returncode != 0 and "got 503, not 200" in other.stderr


@pytest.mark.parametrize(
    ("variable", "text"),
    [
        ("LANGFUSE_PUBLIC_KEY_FILE", LF_SECRET),  # the two Langfuse keys swapped
        ("LANGFUSE_SECRET_KEY_FILE", "LANGFUSE_SECRET_KEY=" + LF_SECRET),
        ("LANGFUSE_SECRET_KEY_FILE", "sk-lf-"),
    ],
)
def test_a_wrong_langfuse_key_file_stops_before_any_secret_is_written(
    deploy: Deploy, variable: str, text: str
) -> None:
    file = deploy.tmp / "wrong.key"
    file.write_text(text + "\n")
    result = deploy.run("secret", **{variable: str(file)})
    assert result.returncode != 0 and f"{variable} does not hold one API key" in result.stderr
    assert LF_SECRET not in result.stderr + result.stdout
    assert not [c for c in deploy.calls() if c["args"][:3] == ["secrets", "versions", "add"]]


def test_a_missing_langfuse_key_file_is_named(deploy: Deploy) -> None:
    result = deploy.run("secret", LANGFUSE_PUBLIC_KEY_FILE="<unset>")
    assert result.returncode != 0 and "LANGFUSE_PUBLIC_KEY_FILE is not a file" in result.stderr


@pytest.mark.parametrize("url", ["", "http://us.cloud.langfuse.com"])
def test_the_langfuse_address_must_be_https(url: str) -> None:
    problems = check.check_config(settings(LANGFUSE_BASE_URL=url))
    assert "LANGFUSE_BASE_URL must be the project's https:// address" in problems


def test_the_live_traces_go_to_the_us_project() -> None:
    file = (ROOT / "deploy" / "cloudrun.env").read_text(encoding="utf-8")
    assert "\nLANGFUSE_BASE_URL=https://us.cloud.langfuse.com\n" in file


@pytest.mark.parametrize("account", ["redteam-api-run", "someone"])
def test_only_the_deployers_key_runs_the_deploy(deploy: Deploy, account: str) -> None:
    """The API's own key was pasted twice while setting the account up (04/12)."""
    (deploy.tmp / "sa.json").write_text(json.dumps(sa_key(account)))
    result = deploy.run("check")
    assert result.returncode != 0 and f"the key is {account}@{PROJECT}" in result.stderr
    assert deploy.calls() == []


def test_a_file_that_is_not_a_service_account_key_is_refused(deploy: Deploy) -> None:
    (deploy.tmp / "sa.json").write_text("not json")
    result = deploy.run("check")
    assert result.returncode != 0 and "not a service account key" in result.stderr
    assert deploy.calls() == []


@pytest.mark.parametrize(
    ("apis", "missing"),
    [("artifactregistry secretmanager", "run"), ("run artifactregistry", "secretmanager")],
)
def test_each_api_is_tried_with_a_read(deploy: Deploy, apis: str, missing: str) -> None:
    """The deployer's 4 roles can't list the project's APIs (first real check, 04/12)."""
    result = deploy.run("check", FAKE_APIS=apis)
    assert result.returncode != 0 and f"{missing}.googleapis.com is not enabled" in result.stderr
    assert not [c for c in deploy.calls() if c["args"][:2] == ["services", "list"]]


def test_roles_the_deployer_cannot_read_are_left_to_the_owner(deploy: Deploy) -> None:
    result = deploy.run("check", FAKE_NO_IAM_READ="1", FAKE_RUN_ROLES="roles/editor")
    assert result.returncode == 0, result.stderr
    assert "the deployer can't read them; the owner checks they are none" in result.stderr


def test_the_check_refuses_an_api_identity_with_project_roles(deploy: Deploy) -> None:
    result = deploy.run("check", FAKE_RUN_ROLES="roles/editor")
    assert result.returncode != 0 and "has project roles (roles/editor)" in result.stderr


def test_every_call_names_the_project_and_your_gcloud_settings_are_dropped(deploy: Deploy) -> None:
    result = deploy.run(
        "all",
        CLOUDSDK_CORE_PROJECT="someone-elses-project",
        CLOUDSDK_AUTH_ACCESS_TOKEN_FILE=str(deploy.tmp / "my-token"),
        GOOGLE_APPLICATION_CREDENTIALS=str(deploy.tmp / "me.json"),
    )
    assert result.returncode == 0, result.stderr
    for call in deploy.calls():
        if call["args"][:2] not in (["auth", "activate-service-account"], ["config", "set"]):
            assert call["args"][-2:] == ["--project", PROJECT], call["args"]
        assert set(call["env"]) == set(), call["env"]


@pytest.mark.parametrize(
    "line",
    ["PATH=/tmp/evil", "PROJECT_ID=$(touch {pwned})", 'BASH_ENV="{pwned}"', "`touch {pwned}`=1"],
)
def test_the_settings_files_are_read_not_run(deploy: Deploy, line: str) -> None:
    pwned = deploy.tmp / "pwned"
    local = deploy.script.parent / "cloudrun.local.env"
    local.write_text(line.format(pwned=pwned) + "\n")
    result = deploy.run("check", PROJECT_ID="<unset>")
    assert result.returncode != 0
    assert not pwned.exists()
    assert deploy.calls() == []


def test_an_unknown_setting_is_refused(deploy: Deploy) -> None:
    (deploy.script.parent / "cloudrun.local.env").write_text("LIVE_PER_IP_DAILYY=50\n")
    result = deploy.run("check")
    assert result.returncode != 0 and "unknown setting LIVE_PER_IP_DAILYY" in result.stderr


def test_verify_refuses_a_service_on_an_image_from_another_commit(deploy: Deploy) -> None:
    other = service_json()
    other["spec"]["template"]["spec"]["containers"][0]["image"] = IMAGE.replace("ab", "cd")
    (deploy.tmp / "service.json").write_text(json.dumps(other))
    for step in ("verify", "deploy"):
        result = deploy.run(step)
        assert result.returncode != 0 and "built from this commit" in result.stderr


@pytest.mark.parametrize("key", [KEY, "AQ.Ab8RN6FAKE-gemini_key-for-tests-0123456789abcdef"])
def test_both_key_formats_are_stored(deploy: Deploy, key: str) -> None:
    """The real key had the newer AQ. format, with a dot (first deploy, 04/12)."""
    (deploy.tmp / "gemini.key").write_text(key + "\n")
    result = deploy.run("secret")
    assert result.returncode == 0, result.stderr
    assert (deploy.state / "secret_value-gemini-api-key").read_text() == key


@pytest.mark.parametrize(
    "text", ["AQ.", "AQ..abc-0123456789abcdefgh", "short.key", "a b c d e f g h i j k"]
)
def test_text_that_is_not_a_key_is_refused(deploy: Deploy, text: str) -> None:
    (deploy.tmp / "gemini.key").write_text(text + "\n")
    result = deploy.run("secret")
    assert result.returncode != 0 and "does not hold one API key" in result.stderr


def test_a_file_that_is_not_one_key_is_refused_without_printing_it(deploy: Deploy) -> None:
    (deploy.tmp / "gemini.key").write_text(f"GEMINI_API_KEY={KEY}\nOTHER=1\n")
    result = deploy.run("secret")
    assert result.returncode != 0 and "does not hold one API key" in result.stderr
    assert KEY not in result.stderr + result.stdout
    assert not (deploy.state / "secret_value-gemini-api-key").exists()
