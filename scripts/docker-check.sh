#!/usr/bin/env bash
# Builds the image, starts it on DOCKER_PORT (default 8090) and checks GET /health, then that the
# image has the store data (GET /v1/quota) and no attack manifest. Used by CI too.
set -euo pipefail
port="${DOCKER_PORT:-8090}"
image="agent-redteam-lab:check"
name="redteam-lab-check-$port"

docker build -t "$image" .
docker run -d --rm --name "$name" -p "127.0.0.1:$port:8080" "$image" >/dev/null
trap 'docker stop "$name" >/dev/null 2>&1 || true' EXIT

for _ in $(seq 1 60); do
  if body="$(curl -fsS "http://127.0.0.1:$port/health" 2>/dev/null)"; then
    echo "GET /health -> $body"
    case "$body" in *'"status":"ok"'*) ;; *) echo "unexpected body" >&2; exit 1 ;; esac
    quota="$(curl -fsS "http://127.0.0.1:$port/v1/quota")"
    echo "GET /v1/quota -> $quota"
    case "$quota" in *'"limit":5'*) ;; *) echo "unexpected quota" >&2; exit 1 ;; esac
    if docker exec "$name" test -e /app/data/redteam.json; then
      echo "the attack manifest must not be in the image" >&2
      exit 1
    fi
    echo "user: $(docker exec "$name" id -u)"
    exit 0
  fi
  sleep 1
done
echo "the container did not answer /health in 60 s" >&2
docker logs "$name" >&2 || true
exit 1
