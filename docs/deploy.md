# Deploying the API to Cloud Run

The public API runs on Cloud Run with **at most 1 instance**, none while idle, and the Gemini key
only in Secret Manager. Everything below is free-tier usage; a US$ 1 budget alert watches it.
`deploy/cloudrun.sh` does every step and checks the result; `deploy/cloudrun.env` holds the
settings, none of them secret.

## What the deploy promises

| Promise | How it holds |
|---|---|
| 1 instance at most | `--max 1` (the service) and `--max-instances 1` (each revision); `verify` reads both back |
| No instance while idle | `--min-instances 0`: an idle API costs nothing, and the first visitor waits for a cold start |
| The Gemini key only in Secret Manager | `--set-secrets GEMINI_API_KEY=gemini-api-key:latest`; `verify` refuses the key as a plain value |
| No local-only key in the cloud | the settings check refuses one in your environment, `verify` refuses one in the service, `serve` refuses to start with one, and a repository test keeps `deploy/` free of it |
| The API's own identity | `redteam-api-run`, with no role but reading that one secret |
| Only committed code | `build` refuses a working tree with changes; the image is tagged with the commit and deployed by digest |
| About 0.5 GB of images at most | a cleanup policy keeps the 3 newest images (about 80 MB each); it runs on Google's schedule, not on each push |
| A limit per visitor | `TRUSTED_PROXY_HOPS=1`: Cloud Run's front end appends the caller's address to `X-Forwarded-For`, after anything the caller wrote; `smoke` proves a message counts on the caller and a forged header reads the same count |
| The deploy runs as the deployer, on this project | Google settings and credentials from your environment (`CLOUDSDK_*`, `GOOGLE_APPLICATION_CREDENTIALS`) are dropped, and every call names `--project` |
| What `verify` refuses | more than 1 instance, any instance while idle, CPU billed while idle, ingress other than `all`, traffic not on the latest ready revision, another identity, an image other than this commit's, any setting or secret the deploy doesn't set, volumes or a changed command, and any grant on the service besides public invoke |

## Before the first deploy

The account owner creates, in this order:

1. A billing account and a **US$ 1 budget alert** on all projects, with every savings option
   unticked (with the trial credits ticked, the alert never fires). The alert only warns; the
   limits above are what keep the spend at zero. This project's account is a **paid** one, with
   no trial credits: anything past a free tier is charged for real. It has an alert of R$ 1 and,
   for each service of the project, a budget of R$ 6 a month with a spending limit that pauses
   the service (checked on 04/12/2026).
2. A project, with the Cloud Run, Artifact Registry, Secret Manager, Cloud Resource Manager and
   IAM APIs on.
3. Two service accounts:
   - `redteam-api-run`, with no role. It is the API's identity.
   - `redteam-deployer`, with Cloud Run Admin, Artifact Registry Administrator, Secret Manager
     Admin and Logs Viewer. It also needs Service Account User on `redteam-api-run`.
4. A JSON key for `redteam-deployer`, kept as a file outside the repository and deleted after the
   publication. The script refuses any other account's key, `redteam-api-run`'s above all: the
   API's identity has no key.
5. The Gemini key, in an AI Studio project **without billing** (with billing, Gemini leaves the
   free plan).

Then write `deploy/cloudrun.local.env`, which git ignores. Both settings files are read as
`KEY=VALUE` lines of known keys, never run as shell code:

```sh
PROJECT_ID=your-project-id
# Who saw the US$ 1 alert in the billing console, and when. The deploy refuses to run without it.
BUDGET_CONFIRMED="2026-12-04, the account owner"
```

`ALLOWED_ORIGINS` is in `deploy/cloudrun.env`: the demo's planned address,
`https://agent-redteam-lab.vercel.app`, and nothing else. Any other origin (a Vercel preview, a
look-alike, a local page) gets no CORS headers. Local runs call the local API, whose
`ALLOWED_ORIGINS` can be `http://127.0.0.1:<port>`; the public one takes https only. If Vercel
gives the demo another address, B4 changes the setting and deploys again before the demo opens
to the public.

## Deploy

```sh
export GCP_SA_KEY_FILE=/path/to/redteam-deployer.json   # a file; never paste the key
export GEMINI_KEY_FILE=/path/to/gemini.key
export LANGFUSE_PUBLIC_KEY_FILE=/path/to/langfuse-public.key   # pk-lf-...
export LANGFUSE_SECRET_KEY_FILE=/path/to/langfuse-secret.key   # sk-lf-...
deploy/cloudrun.sh check    # settings, access, the 3 APIs, the API's identity; changes nothing
deploy/cloudrun.sh all      # check, secret, build, deploy, verify
deploy/cloudrun.sh smoke    # one live message (free-plan quota): the limit counts by address
```

Each step also runs alone: `secret`, `build`, `deploy`, `verify`. The script gives Google's CLI and
Docker a temporary settings folder, deleted on exit, so your own `gcloud` and Docker settings are
untouched; the access token goes to Docker through stdin, and each key goes from its file to
Secret Manager without being printed: the Gemini key (`gemini-api-key`) and the two Langfuse keys
(`langfuse-public-key`, `langfuse-secret-key`) that send the live traces, metadata only
(`docs/traces.md`), to `LANGFUSE_BASE_URL=https://us.cloud.langfuse.com`. Every file is checked
before any secret is written, and `verify` refuses a service where any of the three is missing or
comes from anywhere but its secret. `ROTATE=1 deploy/cloudrun.sh secret` adds a new version of
each key; the next instance reads them.

`check` also refuses an API identity with any role in the project. `verify` ends with `GET /health`
and `GET /v1/quota` on the service's URL, and fails if either fails. Give that URL to the
demo's build as `VITE_API_URL`.

## Limits and what they cost

- **Cold start.** With no instance while idle, the first message after a quiet spell waits for the
  container: about 12 s in an emulated amd64 container on a laptop, less on Cloud Run with
  `--cpu-boost`. The demo shows a waiting note, and gives up after 30 s.
- **The daily limits live in memory.** They are right while the instance lives. When Cloud Run
  stops the idle instance or deploys a new revision, the counts start again, so a visitor may get
  more than 5 messages in a day. The money doesn't move: the Gemini key's project has no billing,
  and the free plan refuses calls past its own daily limit (live mode then shows the recorded
  attacks). Keeping the counts would need a store outside the instance (Firestore, for one).
- **One free quota.** The site cap (`LIVE_SITE_DAILY=40`, about 100 model calls) shares the AI
  Studio project's daily quota with any suite run on Gemini. It also bounds the live traces,
  which have no counter on Cloud Run: `check` refuses a `LIVE_SITE_DAILY` above 52, the most
  that keeps them inside live mode's 13,000 Langfuse units a month (docs/traces.md, "Budget").
- **A paused service is down, not broken.** When a budget's spending limit pauses a service, or
  billing is off, Google answers instead of the API. `verify` and `smoke` then stop with "the
  service is down", and the demo shows live mode as offline, not as an agent error.
- **Images.** Each deploy stores one image of about 80 MB in Artifact Registry; the cleanup policy
  keeps the 3 newest, so the repository stays under the 0.5 GB free tier (118 MB with 2 images,
  04/12).
- **Size.** 1 vCPU and 512 MiB; the container uses about 100 MiB idle. 8 requests at a time; the
  free plan's 15 model calls a minute are the tighter limit.

## Roll back or take down

```sh
P="--project your-project-id --region us-central1"
gcloud run revisions list --service redteam-api $P
gcloud run services update-traffic redteam-api $P --to-revisions REVISION=100
# the next deploy needs the traffic back on the latest revision (verify refuses it otherwise)
gcloud run services update-traffic redteam-api $P --to-latest
# take everything down
gcloud run services delete redteam-api $P
gcloud artifacts repositories delete redteam --project your-project-id --location us-central1
gcloud secrets delete gemini-api-key --project your-project-id
```

A rollback can use the images the cleanup policy keeps: the 2 before the current one.

Shutting the project down stops everything in it.
