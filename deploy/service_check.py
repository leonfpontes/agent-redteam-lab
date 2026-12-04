"""The Cloud Run deploy's checks (B2), run by deploy/cloudrun.sh with the project's Python.

- ``config``: the settings in deploy/cloudrun.env (and the environment) are complete and valid,
  checked by the API's own parsers, before any call to Google.
- ``env-file``: the API's environment for ``gcloud run deploy --env-vars-file``. Only the names in
  :data:`ENV_KEYS` go; the keys in :data:`SECRETS` go as Secret Manager references, never as values.
- ``verify``: the deployed service (``gcloud run services describe --format json``) and its IAM
  policy are what this deploy promises: 1 instance at most for the service and for the revision,
  the API's own identity, the image from the project's registry, only the Gemini key and only from
  Secret Manager, no key that must stay on a developer's machine, and open to the public.

Every problem is printed on its own line, without any value that could be a secret; the exit code
is 1 when there is one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agent_redteam_lab.agent.config import Provider, resolve_model
from agent_redteam_lab.settings import LOCAL_ONLY_SECRETS, LiveSettings, SettingsError
from agent_redteam_lab.traces import DEFAULT_MONTHLY_UNITS, DEFAULT_PROJECT_UNITS, LIVE_UNITS_MAX

#: Live mode's share of the project's Langfuse units: what the suite's cap leaves (PO, 04/12).
#: Live traces have no counter on Cloud Run, so the site's daily cap is what bounds them.
LIVE_UNITS_SHARE = DEFAULT_PROJECT_UNITS - DEFAULT_MONTHLY_UNITS
DAYS_IN_LONGEST_MONTH = 31

#: The API's settings the deploy sets (docs/api.md). Anything else stays out of the service.
ENV_KEYS = (
    "AGENT_MODEL",
    "LIVE_PER_IP_DAILY",
    "LIVE_SITE_DAILY",
    "LIVE_CUSTOMER_ID",
    "ALLOWED_ORIGINS",
    "TRUSTED_PROXY_HOPS",
    "LANGFUSE_BASE_URL",
)
#: The secrets the service reads: the variable it reads each into, and the setting that names its
#: Secret Manager secret. The Langfuse keys send the live traces (PO, 04/12).
SECRETS = {
    "GEMINI_API_KEY": "SECRET_NAME",
    "LANGFUSE_PUBLIC_KEY": "LANGFUSE_PUBLIC_SECRET",
    "LANGFUSE_SECRET_KEY": "LANGFUSE_SECRET_SECRET",
}
#: What a service without each secret would do.
WITHOUT = {
    "GEMINI_API_KEY": "live mode would answer 503",
    "LANGFUSE_PUBLIC_KEY": "live traces would not be sent",
    "LANGFUSE_SECRET_KEY": "live traces would not be sent",
}
#: What deploy/cloudrun.sh needs besides ENV_KEYS.
DEPLOY_KEYS = (
    "PROJECT_ID",
    "REGION",
    "SERVICE",
    "REPOSITORY",
    "RUN_SERVICE_ACCOUNT",
    "DEPLOY_SERVICE_ACCOUNT",
    "SECRET_NAME",
    "LANGFUSE_PUBLIC_SECRET",
    "LANGFUSE_SECRET_SECRET",
    "CPU",
    "MEMORY",
    "CONCURRENCY",
    "TIMEOUT",
)
#: Cloud Run's front end is the one proxy in front of the API.
CLOUD_RUN_HOPS = "1"
MAX_INSTANCES = "1"


def check_config(env: Mapping[str, str], *, deploying: bool = False) -> list[str]:
    problems = [f"{key} is not set" for key in DEPLOY_KEYS if not env.get(key, "").strip()]
    if env.get("PROJECT_ID") and not re.fullmatch(
        r"[a-z][a-z0-9-]{4,28}[a-z0-9]", env["PROJECT_ID"]
    ):
        problems.append("PROJECT_ID is not a Google Cloud project id")
    for key in ("CONCURRENCY", "TIMEOUT"):
        if env.get(key) and not env[key].isdigit():
            problems.append(f"{key} must be a whole number")
    try:
        choice = resolve_model(env.get("AGENT_MODEL"))
        if choice.provider is not Provider.GEMINI:
            problems.append("AGENT_MODEL must be a Gemini model: live mode runs on the free plan")
    except ValueError as error:
        problems.append(str(error))
    try:
        live = LiveSettings.from_env({k: env[k] for k in ENV_KEYS if k in env})
        if any(not o.startswith("https://") for o in live.allowed_origins):
            problems.append("ALLOWED_ORIGINS must be https origins on the public API")
        month = live.site_daily * LIVE_UNITS_MAX * DAYS_IN_LONGEST_MONTH
        if month > LIVE_UNITS_SHARE:
            most = LIVE_UNITS_SHARE // (LIVE_UNITS_MAX * DAYS_IN_LONGEST_MONTH)
            problems.append(
                f"LIVE_SITE_DAILY is {live.site_daily}: live traces could reach {month} Langfuse "
                f"units in a month, above live mode's share of {LIVE_UNITS_SHARE}; at most {most}"
            )
    except SettingsError as error:
        problems.append(str(error))
    if not env.get("LANGFUSE_BASE_URL", "").startswith("https://"):
        problems.append("LANGFUSE_BASE_URL must be the project's https:// address")
    if env.get("TRUSTED_PROXY_HOPS", "") != CLOUD_RUN_HOPS:
        problems.append("TRUSTED_PROXY_HOPS must be 1 on Cloud Run (its front end appends once)")
    present = [name for name in LOCAL_ONLY_SECRETS if env.get(name)]
    if present:
        problems.append(f"{', '.join(present)} is set here: unset it before deploying")
    if deploying and not env.get("BUDGET_CONFIRMED", "").strip():
        problems.append(
            "BUDGET_CONFIRMED is not set: the US$ 1 budget alert must exist before the first "
            "deploy (step 1 of docs/deploy.md); set it to the date and who checked it"
        )
    return problems


def env_file(env: Mapping[str, str]) -> str:
    """YAML for ``--env-vars-file``: every value quoted, so "5" stays a string."""
    return "".join(f"{key}: {json.dumps(env.get(key, ''))}\n" for key in ENV_KEYS)


def verify(
    service: dict[str, Any],
    iam: dict[str, Any],
    env: Mapping[str, str],
    expected_image: str | None = None,
) -> list[str]:
    problems: list[str] = []
    project, region = env["PROJECT_ID"], env["REGION"]
    run_account = f"{env['RUN_SERVICE_ACCOUNT']}@{project}.iam.gserviceaccount.com"
    registry = f"{region}-docker.pkg.dev/{project}/{env['REPOSITORY']}/"

    service_max = (
        service.get("metadata", {}).get("annotations", {}).get("run.googleapis.com/maxScale")
    )
    if service_max != MAX_INSTANCES:
        problems.append(f"the service's maximum instances is {service_max!r}, not '1'")
    annotations = service.get("metadata", {}).get("annotations", {})
    if annotations.get("run.googleapis.com/minScale", "0") != "0":
        problems.append("the service keeps instances while idle (minScale): they cost money")
    if annotations.get("run.googleapis.com/ingress", "all") != "all":
        problems.append("the service's ingress is not 'all': another proxy would change the hops")

    # The new revision serves every request: a rollback pinned to an older one would hide it.
    traffic = service.get("spec", {}).get("traffic", [])
    if not any(t.get("latestRevision") and t.get("percent") == 100 for t in traffic):
        problems.append(
            "the latest revision doesn't get 100% of the traffic (update-traffic --to-latest)"
        )
    status = service.get("status", {})
    if status.get("latestReadyRevisionName") != status.get("latestCreatedRevisionName"):
        problems.append("the latest revision is not ready")

    template = service.get("spec", {}).get("template", {})
    revision_max = (
        template.get("metadata", {}).get("annotations", {}).get("autoscaling.knative.dev/maxScale")
    )
    if revision_max != MAX_INSTANCES:
        problems.append(f"the revision's maximum instances is {revision_max!r}, not '1'")
    revision = template.get("metadata", {}).get("annotations", {})
    if revision.get("autoscaling.knative.dev/minScale", "0") != "0":
        problems.append("the revision keeps instances while idle (minScale): they cost money")
    if revision.get("run.googleapis.com/cpu-throttling", "true") != "true":
        problems.append("CPU is always allocated (cpu-throttling false): it is billed while idle")
    spec = template.get("spec", {})
    if spec.get("volumes"):
        problems.append("the service mounts volumes: secrets come only as env references")
    if spec.get("serviceAccountName") != run_account:
        problems.append(
            f"the service runs as {spec.get('serviceAccountName')!r}, not {run_account}"
        )

    containers = spec.get("containers", [])
    if len(containers) != 1:
        problems.append(f"the service has {len(containers)} containers, not 1")
    for container in containers:
        image = str(container.get("image", ""))
        if not image.startswith(registry) or "@sha256:" not in image:
            problems.append(f"the image is not a digest from {registry}")
        elif expected_image and image != expected_image:
            problems.append("the image is not the one built from this commit")
        for field in ("envFrom", "volumeMounts", "command", "args"):
            if container.get(field):
                problems.append(f"the container sets {field}, and the deploy doesn't")
        names = set()
        for item in container.get("env", []):
            name = str(item.get("name", ""))
            names.add(name)
            secret = item.get("valueFrom", {}).get("secretKeyRef")
            if name in SECRETS:
                wanted = env[SECRETS[name]]
                if not secret or secret.get("name") != wanted or "value" in item:
                    problems.append(f"{name} must come only from the secret {wanted}")
            elif secret:
                problems.append(f"{name} comes from a secret: only {', '.join(SECRETS)} may")
            elif name not in ENV_KEYS:
                problems.append(f"{name} is set on the service, and the deploy doesn't set it")
        problems += [f"{n} is not set: {WITHOUT[n]}" for n in SECRETS if n not in names]
        for key in ENV_KEYS:
            wanted = env.get(key, "")
            found = next(
                (i.get("value", "") for i in container.get("env", []) if i.get("name") == key), ""
            )
            if found != wanted:
                problems.append(f"{key} is {found!r} on the service, {wanted!r} in the settings")

    # Anywhere in the service, names only: a local-only key must not be there at all.
    text = json.dumps(service)
    problems += [f"{name} is in the service" for name in LOCAL_ONLY_SECRETS if name in text]

    bindings = iam.get("bindings", [])
    public = any(
        b.get("role") == "roles/run.invoker" and "allUsers" in b.get("members", [])
        for b in bindings
    )
    if not public:
        problems.append("the service is not open to the public (allUsers needs roles/run.invoker)")
    others = [
        f"{b.get('role')}: {member}"
        for b in bindings
        for member in b.get("members", [])
        if (b.get("role"), member) != ("roles/run.invoker", "allUsers")
    ]
    if others:
        problems.append(f"the service grants more than public invoke: {', '.join(others)}")
    return problems


def _report(problems: list[str]) -> int:
    for problem in problems:
        print(f"deploy: {problem}", file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config")
    config.add_argument("--deploying", action="store_true")
    commands.add_parser("env-file")
    check = commands.add_parser("verify")
    check.add_argument("--service", type=Path, required=True)
    check.add_argument("--iam", type=Path, required=True)
    args = parser.parse_args(argv)
    env = dict(os.environ)
    if args.command == "config":
        return _report(check_config(env, deploying=args.deploying))
    if args.command == "env-file":
        if problems := check_config(env):
            return _report(problems)
        sys.stdout.write(env_file(env))
        return 0
    service = json.loads(args.service.read_text(encoding="utf-8"))
    iam = json.loads(args.iam.read_text(encoding="utf-8"))
    problems = verify(service, iam, env, env.get("EXPECTED_IMAGE") or None)
    if not problems:
        print("deploy: the service matches the settings (1 instance, keys from Secret Manager)")
    return _report(problems)


if __name__ == "__main__":
    sys.exit(main())
