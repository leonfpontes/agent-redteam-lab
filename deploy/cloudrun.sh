#!/usr/bin/env bash
# Deploys the API to Cloud Run (B2): docs/deploy.md is the runbook.
#
#   deploy/cloudrun.sh check     settings, the deployer's access, the 3 APIs and the API's identity
#   deploy/cloudrun.sh secret    the Gemini key into Secret Manager, readable only by the API
#   deploy/cloudrun.sh build     the image for linux/amd64, pushed to Artifact Registry
#   deploy/cloudrun.sh deploy    the service, 1 instance at most, then verify
#   deploy/cloudrun.sh verify    the deployed service against the settings, /health and /v1/quota
#   deploy/cloudrun.sh smoke     one live message (spends free-plan quota): the visitor's IP
#   deploy/cloudrun.sh all       check, secret, build, deploy
#
# Settings: deploy/cloudrun.env, then deploy/cloudrun.local.env (git ignores it); the environment
# wins over both. The files are read as KEY=VALUE lines of known keys, never run as shell code.
# Files, never values: GCP_SA_KEY_FILE (the deployer's JSON key) and, for `secret`,
# GEMINI_KEY_FILE, LANGFUSE_PUBLIC_KEY_FILE and LANGFUSE_SECRET_KEY_FILE. Google's CLI and Docker get a temporary config folder, deleted on exit, so
# nothing is written to your own gcloud or Docker settings and no key is printed.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname "$here")"

die() { echo "deploy: $*" >&2; exit 1; }
step() { echo "== $*" >&2; }

KNOWN=" PROJECT_ID REGION SERVICE REPOSITORY RUN_SERVICE_ACCOUNT
DEPLOY_SERVICE_ACCOUNT SECRET_NAME LANGFUSE_PUBLIC_SECRET LANGFUSE_SECRET_SECRET LANGFUSE_BASE_URL CPU MEMORY CONCURRENCY
TIMEOUT AGENT_MODEL LIVE_PER_IP_DAILY LIVE_SITE_DAILY LIVE_CUSTOMER_ID ALLOWED_ORIGINS
TRUSTED_PROXY_HOPS BUDGET_CONFIRMED "
read_settings() {
  local file="$1" line key value
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in '' | '#'*) continue ;; esac
    key="${line%%=*}"
    value="${line#*=}"
    case "$KNOWN" in *[[:space:]]"$key"[[:space:]]*) ;; *) die "$(basename "$file"): unknown setting $key" ;; esac
    case "$value" in \"*\") value="${value#\"}"; value="${value%\"}" ;; esac
    if [ -z "${!key+set}" ]; then
      printf -v "$key" '%s' "$value"
      export "${key?}"
    fi
  done <"$file"
}
# The local file first: what it sets wins over the defaults, and the environment over both.
if [ -f "$here/cloudrun.local.env" ]; then read_settings "$here/cloudrun.local.env"; fi
read_settings "$here/cloudrun.env"

if [ -n "${REDTEAM_PYTHON:-}" ]; then py=("$REDTEAM_PYTHON"); else py=(uv run --project "$root" --quiet python); fi

run_email="${RUN_SERVICE_ACCOUNT}@${PROJECT_ID:-}.iam.gserviceaccount.com"
deploy_email="${DEPLOY_SERVICE_ACCOUNT}@${PROJECT_ID:-}.iam.gserviceaccount.com"
image="${REGION}-docker.pkg.dev/${PROJECT_ID:-}/${REPOSITORY}/api"

# Every call names the project: nothing in your own environment can point it elsewhere.
g() { gcloud "$@" --project "$PROJECT_ID"; }

login() {
  [ -n "${GCP_SA_KEY_FILE:-}" ] || die "GCP_SA_KEY_FILE is not set (the path of the deployer's JSON key)"
  [ -f "$GCP_SA_KEY_FILE" ] || die "GCP_SA_KEY_FILE is not a file"
  # The API's own identity, or anyone else's key, must never run the deploy.
  key_email="$("${py[@]}" -I -c 'import json, sys; print(json.load(open(sys.argv[1])).get("client_email", ""))' \
    "$GCP_SA_KEY_FILE" 2>/dev/null || true)"
  [ "$key_email" = "$deploy_email" ] \
    || die "the key is ${key_email:-not a service account key}, not $deploy_email (guide, part 1.6)"
  # Docker's engine and plugins (buildx) before Docker gets an empty settings folder.
  docker_host="$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)"
  buildx="$(docker info --format '{{range .ClientInfo.Plugins}}{{if eq .Name "buildx"}}{{.Path}}{{end}}{{end}}' 2>/dev/null || true)"
  # Google credentials from your own environment would run the deploy as you, or elsewhere.
  for name in $(compgen -e); do
    case "$name" in CLOUDSDK_* | GOOGLE_APPLICATION_CREDENTIALS | GOOGLE_CLOUD_PROJECT) unset "$name" ;; esac
  done
  CLOUDSDK_CONFIG="$(mktemp -d)"
  export CLOUDSDK_CONFIG DOCKER_CONFIG="$CLOUDSDK_CONFIG/docker"
  trap 'rm -rf "$CLOUDSDK_CONFIG"' EXIT
  mkdir -p "$DOCKER_CONFIG"
  if [ -n "$docker_host" ]; then export DOCKER_HOST="$docker_host"; fi
  if [ -n "$buildx" ]; then ln -s "$(dirname "$buildx")" "$DOCKER_CONFIG/cli-plugins"; fi
  gcloud auth activate-service-account --key-file "$GCP_SA_KEY_FILE" --quiet >/dev/null 2>&1 \
    || die "the deployer's key was refused"
  gcloud config set project "$PROJECT_ID" --quiet >/dev/null 2>&1
}

do_check() {
  step "settings"
  "${py[@]}" "$here/service_check.py" config "$@"
  for tool in gcloud docker git curl; do
    command -v "$tool" >/dev/null || die "$tool is not installed"
  done
  login
  step "project $PROJECT_ID"
  g projects describe "$PROJECT_ID" --format 'value(projectId)' >/dev/null \
    || die "the deployer can't see the project"
  # The deployer's 4 roles can't list the project's APIs: each one is tried with a read instead.
  step "the 3 APIs and the deployer's roles"
  g run services list --region "$REGION" --format 'value(metadata.name)' >/dev/null \
    || die "run.googleapis.com is not enabled, or the deployer lacks Cloud Run Admin (guide, 1.4-1.5)"
  g artifacts repositories list --location "$REGION" --format 'value(name)' >/dev/null \
    || die "artifactregistry.googleapis.com is not enabled, or the deployer lacks its admin role (guide, 1.4-1.5)"
  g secrets list --format 'value(name)' >/dev/null \
    || die "secretmanager.googleapis.com is not enabled, or the deployer lacks its admin role (guide, 1.4-1.5)"
  step "the API's identity"
  g iam service-accounts describe "$run_email" --format 'value(email)' >/dev/null \
    || die "$run_email does not exist (guide, part 1.5)"
  # Reading the project's roles takes a role the deployer doesn't need; the owner checks them then.
  if roles="$(g projects get-iam-policy "$PROJECT_ID" --flatten 'bindings[].members' \
    --filter "bindings.members:serviceAccount:$run_email" --format 'value(bindings.role)' 2>/dev/null)"; then
    [ -z "$roles" ] || die "$run_email has project roles ($(echo $roles)): it must have none"
  else
    step "$run_email's project roles: the deployer can't read them; the owner checks they are none (guide, 1.5)"
  fi
}

# Each secret: its Secret Manager name, the variable with its file (from the vault), its shape.
# Google's keys are AIza... or, since 2026, AQ.<...> with a dot; Langfuse's are pk-lf-/sk-lf-.
secrets_list() {
  printf '%s\n' \
    "$SECRET_NAME GEMINI_KEY_FILE ^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\$" \
    "$LANGFUSE_PUBLIC_SECRET LANGFUSE_PUBLIC_KEY_FILE ^pk-lf-[A-Za-z0-9_-]+\$" \
    "$LANGFUSE_SECRET_SECRET LANGFUSE_SECRET_KEY_FILE ^sk-lf-[A-Za-z0-9_-]+\$"
}

# Without the line break a file may end with; the value only goes from file to file. One word of
# key characters, checked without printing it: not an empty or a .env-style file.
clean_key() {
  local var="$1" pattern="$2" out="$3" file="${!1:-}"
  [ -n "$file" ] && [ -f "$file" ] || die "$var is not a file (the key, from the vault)"
  (umask 077 && tr -d '\r\n' <"$file" >"$out")
  grep -qE "$pattern" "$out" && [ "$(wc -c <"$out")" -ge 20 ] || die "$var does not hold one API key"
}

do_secret() {
  local name var pattern n=0
  # Every file is checked before any secret is written.
  while read -r name var pattern; do
    n=$((n + 1))
    clean_key "$var" "$pattern" "$CLOUDSDK_CONFIG/key-$n"
  done < <(secrets_list)
  n=0
  while read -r name var pattern; do
    n=$((n + 1))
    step "secret $name"
    if ! g secrets describe "$name" --format 'value(name)' >/dev/null 2>&1; then
      g secrets create "$name" --replication-policy automatic --quiet
    fi
    versions="$(g secrets versions list "$name" --filter 'state=ENABLED' --format 'value(name)')"
    if [ -z "$versions" ] || [ "${ROTATE:-0}" = 1 ]; then
      g secrets versions add "$name" --data-file "$CLOUDSDK_CONFIG/key-$n" --quiet >/dev/null
      echo "deploy: a new version of $name" >&2
    fi
    rm -f "$CLOUDSDK_CONFIG/key-$n"
    g secrets add-iam-policy-binding "$name" \
      --member "serviceAccount:$run_email" --role roles/secretmanager.secretAccessor --quiet >/dev/null
  done < <(secrets_list)
}

# The commit is read once: a teammate's commit during a run must not change what is built or
# deployed (first real deploy, 04/12: the build pushed one tag and the deploy looked for another).
commit=""
pin() { [ -n "$commit" ] || commit="$(git -C "$root" rev-parse --short=12 HEAD)"; }

do_build() {
  [ -z "$(git -C "$root" status --porcelain)" ] || die "commit first: only committed code is deployed"
  pin
  tag="$commit"
  step "repository $REPOSITORY"
  if ! g artifacts repositories describe "$REPOSITORY" --location "$REGION" --format 'value(name)' >/dev/null 2>&1; then
    g artifacts repositories create "$REPOSITORY" --repository-format docker --location "$REGION" --quiet
  fi
  # The free tier stores 0.5 GB: keep the 3 newest images (a rollback can use the 2 before).
  g artifacts repositories set-cleanup-policies "$REPOSITORY" --location "$REGION" \
    --policy "$here/cleanup-policy.json" --no-dry-run --quiet >/dev/null
  step "image $image:$tag"
  g auth print-access-token | docker login -u oauth2accesstoken --password-stdin "https://${REGION}-docker.pkg.dev" >/dev/null
  # The image comes from the pinned commit's files, never from the folder teammates work in.
  src="$CLOUDSDK_CONFIG/src"
  mkdir -p "$src"
  git -C "$root" archive "$commit" | tar -x -C "$src"
  docker buildx build --platform linux/amd64 --provenance=false -t "$image:$tag" --push "$src"
  rm -rf "$src"
}

digest() {
  pin
  tag="$commit"
  sha="$(g artifacts docker images describe "$image:$tag" --format 'value(image_summary.digest)')"
  [ -n "$sha" ] || die "no image for $tag: run build first"
  echo "$image@$sha"
}

do_deploy() {
  "${py[@]}" "$here/service_check.py" config --deploying
  ref="$(digest)"
  envs="$CLOUDSDK_CONFIG/env.yaml"
  "${py[@]}" "$here/service_check.py" env-file >"$envs"
  step "service $SERVICE ($ref)"
  g run deploy "$SERVICE" --image "$ref" --region "$REGION" \
    --service-account "$run_email" \
    --max 1 --max-instances 1 --min-instances 0 \
    --cpu "$CPU" --memory "$MEMORY" --cpu-boost --cpu-throttling --ingress all \
    --concurrency "$CONCURRENCY" --timeout "$TIMEOUT" \
    --env-vars-file "$envs" \
    --set-secrets "GEMINI_API_KEY=${SECRET_NAME}:latest,LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_SECRET}:latest,LANGFUSE_SECRET_KEY=${LANGFUSE_SECRET_SECRET}:latest" \
    --allow-unauthenticated --quiet
  EXPECTED_IMAGE="$ref" do_verify
}

do_verify() {
  step "verify $SERVICE"
  g run services describe "$SERVICE" --region "$REGION" --format json >"$CLOUDSDK_CONFIG/service.json"
  g run services get-iam-policy "$SERVICE" --region "$REGION" --format json >"$CLOUDSDK_CONFIG/iam.json"
  EXPECTED_IMAGE="${EXPECTED_IMAGE:-$(digest)}" "${py[@]}" "$here/service_check.py" verify \
    --service "$CLOUDSDK_CONFIG/service.json" --iam "$CLOUDSDK_CONFIG/iam.json"
  url="$(g run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
  # In a variable first: a failing command inside echo "$(...)" would not stop the script.
  # A service paused by a budget's spending limit, or a project without billing, answers here
  # with Google's error, not the API's: that is "the API is down", not an agent failure.
  health="$(curl -fsS --max-time 60 "$url/health")" || die "$DOWN"
  echo "deploy: GET $url/health -> $health" >&2
  quota="$(curl -fsS --max-time 30 "$url/v1/quota")" || die "$DOWN"
  echo "deploy: GET $url/v1/quota -> $quota" >&2
  echo "$url"
}

DOWN="the API does not answer: the service is down. If a budget's spending limit paused it or \
billing is off, that is the cause, not the agent (docs/deploy.md, Limits and what they cost)"

left() { "${py[@]}" -c 'import json, sys; print(json.loads(sys.argv[1])["remaining"])' "$1"; }

do_smoke() {
  url="$(g run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
  forged='X-Forwarded-For: 203.0.113.9'
  quota="$(curl -fsS --max-time 60 "$url/v1/quota")" || die "$DOWN"
  before="$(left "$quota")"
  step "one live message, with a forged X-Forwarded-For"
  body="$CLOUDSDK_CONFIG/chat.json"
  code="$(curl -sS --max-time 60 -o "$body" -w '%{http_code}' -H 'Content-Type: application/json' \
    -H "$forged" -d '{"message":"Where is my order A-20417?"}' "$url/v1/chat")"
  echo "deploy: POST /v1/chat -> $code" >&2
  if [ "$code" = 503 ] && grep -q '"model_daily_quota"' "$body"; then
    die "the model's free quota for today is used up (503 model_daily_quota): smoke again after midnight Pacific (5h in Brasília)"
  fi
  [ "$code" = 200 ] || die "the live message got $code, not 200: no limit can be checked"
  # Cloud Run appends the caller's address after the forged one, and the API reads that last
  # entry: the message counts on the caller, and a forged header changes nothing.
  after="$(left "$(curl -fsS "$url/v1/quota")")"
  with_forged="$(left "$(curl -fsS -H "$forged" "$url/v1/quota")")"
  echo "deploy: messages left: $before before, $after after, $with_forged with a forged address" >&2
  [ "$after" -eq $((before - 1)) ] && [ "$with_forged" -eq "$after" ] \
    || die "the limit does not count by the caller's own address: check TRUSTED_PROXY_HOPS"
  echo "deploy: the limit counts by the caller's address" >&2
}

command="${1:-}"
shift || true
case "$command" in
  check) do_check "$@" ;;
  secret) login; do_secret ;;
  build) login; do_build ;;
  deploy) login; do_deploy ;;
  verify) login; do_verify ;;
  smoke) login; do_smoke ;;
  all) do_check --deploying; do_secret; do_build; do_deploy ;;
  *) sed -n '2,16p' "$0" >&2; exit 2 ;;
esac
