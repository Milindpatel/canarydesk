# canarydesk

[![CI](https://github.com/Milindpatel/canarydesk/actions/workflows/ci.yml/badge.svg)](https://github.com/Milindpatel/canarydesk/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**canarydesk** is a customer support bot that is shipped the way production software should be.
It answers questions from a product's help center with Claude and cites its sources, and every
change to it (code, help-center content or prompt) goes through the same pipeline: unit tests
and a 50-question eval set on every pull request, a tagged container image only when both pass,
a Cloud Run deploy at 0% traffic, a smoke test, a 10% canary that is compared against the live
version, and then promotion to 100% or an automatic rollback.

Everything runs without an API key. A built-in extractive answerer stands in for the model in
tests, evals, CI and the rollout demo, and it reads the same rendered prompt Claude would get, so
a broken prompt breaks it too. Set `CANARYDESK_PROVIDER=claude` to answer with Claude.

The help center is for **Packwise**, a fictional shipping and inventory app: 16 articles written
for this project, so the content can be published and changed freely.

## Features

- **Grounded answers with citations**: BM25 retrieval over help-center sections, a confidence
  gate that hands off before calling the model, `[n]` citations checked against what was
  actually sent (an invented or missing citation becomes a hand-off, never a customer answer),
  and guards that send account-specific questions and prompt-injection attempts to a person.
- **Versioned prompts**: each prompt is a TOML file (`prompts/support/v1.toml`, `v2.toml`) that
  pins the system prompt, templates, model, effort and token limit. `prompts/support/ACTIVE`
  names the one to serve, so a prompt change is a reviewed, evaluated, deployable release. Every
  response says which prompt version and revision produced it.
- **Eval gate**: 50 questions (40 answerable, 10 that must be handed off: account-specific,
  injection, out of scope, not in the help center) scored on pass rate, answer rate, source hit
  rate, fact coverage and hand-off accuracy, with floors in `evals/gate.toml`. CI fails below a
  floor. The same cases run in **Promptfoo** for a side-by-side view of prompt versions.
- **Safe rollouts**: a rollout controller that runs the same steps on Cloud Run (through
  `gcloud`) and on a local platform (real processes or Docker containers behind a weighted
  router): deploy at 0%, smoke test the candidate's own URL, shift 10%, bake under load while
  comparing error rate, hand-off rate and p95 latency with the stable revision, then promote and
  smoke test again, or roll back.
- **Claude integration**: the official Anthropic SDK, with server-side fallbacks so a safety
  refusal is retried on a fallback model inside the same call, refusals that survive the
  fallback turned into hand-offs, and API errors turned into a clean 503.
- **Fault injection**: a deterministic `CANARYDESK_FAULT_RATE` switch makes a revision start
  failing after N requests, to show the canary catching a problem the smoke test cannot.

## Architecture

```mermaid
flowchart LR
    PR[Pull request] --> CI
    subgraph CI[ci.yml]
        T[ruff, mypy, pytest] --> G[eval gate<br/>50 questions]
        PF[Promptfoo<br/>v1 vs v2]
        C[docker build<br/>+ smoke test]
    end
    CI -->|merge to main| R
    subgraph R[release.yml]
        I[build + push<br/>image :sha] --> D[deploy at 0%<br/>tag c-sha]
        D --> S{smoke test<br/>candidate URL}
        S -->|fail| RB[rollback:<br/>stable 100%]
        S -->|pass| K[canary 10%<br/>bake + compare]
        K -->|regression| RB
        K -->|healthy| P[promote 100%<br/>+ smoke test]
        P -->|fail| RB
    end
```

```mermaid
flowchart LR
    Q[question] --> GU{guards}
    GU -->|account-specific<br/>or injection| H[hand off]
    GU --> BM[BM25 over<br/>help-center sections]
    BM -->|low coverage| H
    BM --> PR[render prompt<br/>version from ACTIVE]
    PR --> M[Claude or<br/>offline answerer]
    M --> V{citations valid?}
    V -->|no| H
    V -->|yes| A[answer + sources]
```

## Tech stack

Python 3.12+, FastAPI, the Anthropic Python SDK, httpx, pytest, ruff, mypy (strict), Promptfoo,
Docker, GitHub Actions, Google Cloud Run and Artifact Registry with Workload Identity
Federation.

## Quick start

```bash
make install && source .venv/bin/activate

canarydesk ask "How long can I void a USPS label?"
canarydesk eval --gate evals/gate.toml     # the CI gate, about 0.1 s
canarydesk compare-prompts                 # every prompt version side by side
canarydesk serve                           # http://127.0.0.1:8000, with a small chat page at /
make demo                                  # the three rollout scenarios, about 35 s
```

With Docker:

```bash
docker build -t canarydesk:local .
docker run -p 8080:8080 canarydesk:local
make demo-docker                           # rollout scenarios with real containers
```

To answer with Claude, sign in with `ant auth login` (or set `ANTHROPIC_API_KEY`), then:

```bash
CANARYDESK_PROVIDER=claude canarydesk ask "Can I ship with DDP?"
CANARYDESK_PROVIDER=claude canarydesk eval --gate evals/gate.toml
```

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/ask` | `{"question": "..."}` → answer, hand-off flag and reason, citations, prompt version, revision |
| `GET` | `/healthz` | liveness |
| `GET` | `/readyz` | readiness: help center loaded, plus the revision's identity |
| `GET` | `/version` | revision, image, prompt version and hash, provider, model |
| `GET` | `/metrics` | requests, errors, hand-offs, p50 and p95 latency (read by the canary analysis) |
| `GET` | `/` | a small chat page |

Every response carries `X-Canarydesk-Revision` and `X-Prompt-Version` headers.

## Testing and evals

68 tests: retrieval and text handling, prompt validation, the offline answerer, guards, the bot's
citation checks, the API, the eval runner and gate, the Claude client (with a stand-in client,
so no key is needed), the smoke test against a live server, the rollout controller in every
outcome, the 90/10 router, the Cloud Run platform against a fake `gcloud`, and one end-to-end
rollout with real server processes.

Eval results with the offline answerer (`canarydesk compare-prompts`):

| Prompt | Pass rate | Answer rate | Source hit rate | Fact coverage | Hand-off accuracy | Gate |
|---|---|---|---|---|---|---|
| v1 | 0.88 | 1.00 | 0.975 | 0.90 | 0.80 | pass |
| **v2 (active)** | **0.94** | 1.00 | 0.975 | 0.975 | 0.80 | pass |
| v3-trimmed | 0.20 | 0.00 | 0.00 | 0.00 | 1.00 | **blocked** |

Floors: pass rate 0.80, answer rate 0.85, source hit rate 0.85, fact coverage 0.80, hand-off
accuracy 0.80. Promptfoo, running the same 50 cases for v1 and v2, agrees: 91 of 100 pass.

v2 differs from v1 in one way the offline answerer can see: each article carries its section
heading as well as its title. That fixes questions like "What is the API rate limit on the Scale
plan?", which v1 answers with the wrong sentence of the right article. v2's other changes (an
account-specific hand-off rule, injection-resistant wording, shorter answers) only show with
Claude.

The three cases v2 still gets wrong are honest limits of a lexical answerer: a webhook question
answered from the failed-payments article because both talk about failures and retries, and
two questions about things the help center does not mention (an Enterprise plan, an Android
app) that it answers from the nearest article instead of handing off. These are the cases the
Claude eval is there for.

## Rollout demo

`canarydesk rollout-demo` runs three scenarios on the local platform, with prompt v1 already
live, under about 40 questions a second of load. The full log is in
[docs/rollout-demo.md](docs/rollout-demo.md) (run with Docker containers):

| Scenario | What happened | Outcome |
|---|---|---|
| Prompt v1 to v2 | smoke test passed at 0%, 77 canary requests over 20 s with no errors and a hand-off rate in line with stable | **promoted** |
| Broken prompt (v3-trimmed), gate bypassed on purpose | smoke test failed on 6 of 8 questions while the candidate had 0% of traffic | **rolled back** before any customer saw it |
| Revision that fails under load (20% of requests after the first 30) | smoke test passed; at 10% traffic the canary's error rate reached 3.2% after 31 requests | **rolled back** after 9 s |

The broken prompt is the "break a prompt on purpose" step: `v3-trimmed` is a plausible
token-saving change that keeps only article titles, so it passes static validation. In normal
use the eval gate stops it in CI. The demo deploys it anyway to show the next layer catching it.

## What was run, and what was not

- **Run here**: all tests, lint and type checks, the eval gate, Promptfoo 0.128.0, the Docker
  build, the container health check and smoke test, and every rollout scenario with real Docker
  containers behind the weighted router.
- **Not run**: GitHub Actions itself (the workflows pass `actionlint`), anything on Google Cloud
  (there was no project to deploy to: the Cloud Run platform is tested against a fake `gcloud`
  that records the calls and keeps service state), and the Claude provider end to end (its
  request shape, refusal handling and error mapping are tested with a stand-in client). The
  numbers above are all from the offline answerer.

## Performance

Measured in a container (`docker run`, offline answerer) on a 4-vCPU Intel Xeon at 2.3 GHz
with 16 GB of RAM, with `python scripts/bench.py`:

| | Requests | Concurrency | Throughput | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| `POST /v1/ask` | 2,000 | 8 | 547 req/s | 12.3 ms | 17.4 ms | 20.0 ms |
| `POST /v1/ask` | 500 | 1 | 429 req/s | 2.1 ms | 3.2 ms | 4.7 ms |

- Image: 256 MB, starts and passes its health check in 0.8 s, 38 MB of memory while idle.
- Full eval (50 questions, in process): 0.07 s. Test suite: 8.3 s, of which 6 s is the
  end-to-end rollout test (2.4 s without it).
- With Claude, latency is the model's: the offline numbers measure everything around it
  (guards, retrieval, prompt rendering, citation checks, HTTP).

## Design decisions and trade-offs

- **The offline answerer reads the rendered prompt.** It parses the articles out of the user
  message instead of looking at the retrieved sections directly. That makes the cheap eval
  sensitive to prompt changes that remove context, which is the class of prompt bug most likely
  to slip through review.
- **Prompts are versioned files, not strings in code.** The model, effort and token limit live
  with the prompt, because changing any of them changes behavior and should be evaluated the
  same way. `ACTIVE` is a one-line file, so promoting a prompt is a one-line pull request.
- **A citation is a contract.** An answer with no citation, or one that cites a passage that
  was never sent, is replaced by a hand-off. A support bot that hands off too often is
  annoying; one that invents a refund policy is a liability.
- **Smoke test at 0%, then canary.** Cloud Run tags give the candidate its own URL before it
  takes traffic, so the cheapest check runs with no customer exposure. The canary is for what
  only real traffic shows.
- **Errors are checked on every poll; hand-off rate and latency once, at the end.** Errors are
  rare on a healthy revision, so a few are a real signal and worth acting on early. Hand-off
  rate is noisy on a small sample, and testing it on every poll would fail a healthy canary by
  chance sooner or later. At the end of the bake it must be more than 10 points above stable
  and significant at about 99% (a two-proportion z-test) to fail the rollout.
- **The load generator picks questions at random.** Cycling through them in order lined up with
  the router's round-robin, and the canary kept seeing the same few questions. The first
  version of the demo failed a healthy canary for exactly this reason.
- **Fault injection is deterministic.** "20% of requests after the first 30" fails the same
  requests every run, so the demo and the tests do not flake.
- **The image pins code, help center and prompts together.** A tag such as `:a1b2c3d` is the
  whole behavior of the bot, so rolling back the image rolls back all three.

## Roadmap

- Read canary metrics from Cloud Monitoring instead of per-instance `/metrics`, which is exact
  only with one instance (see [docs/cloud-run-setup.md](docs/cloud-run-setup.md)).
- Run the Claude eval nightly and store results over time, to catch model drift as well as
  prompt changes.
- An LLM-graded check for answer faithfulness alongside the exact-fact checks.
- Gradual steps (10%, 50%, 100%) for larger services.

## Project layout

```
src/canarydesk/
  bot.py              guards → retrieval → prompt → model → citation checks
  api.py              FastAPI app, metrics, fault injection
  prompts.py          versioned prompt loading and validation
  retrieval.py        BM25 over help-center sections
  llm/                offline extractive answerer and Claude client
  evals/              dataset loader, grader, gate
  rollout/            controller, smoke test, Cloud Run and local platforms, demo
  cli.py              serve, ask, eval, compare-prompts, smoke, rollout, rollback, rollout-demo
helpcenter/           16 Packwise articles (fictional product)
prompts/support/      v1, v2, v3-trimmed (known bad), ACTIVE
evals/                support-50.jsonl, smoke.jsonl, gate.toml
promptfoo/            provider and test generator for promptfooconfig.yaml
.github/workflows/    ci.yml, release.yml, rollback.yml
docs/                 rollout-demo.md, cloud-run-setup.md
scripts/bench.py      load test
```

## License

MIT
