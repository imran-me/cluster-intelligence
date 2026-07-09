---
title: EON Cluster Intelligence
emoji: 🧠
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
license: mit
---

# EON - Efficiency & Operations Nexus

EON is a decision layer that sits on top of a GPU cluster. It keeps an eye on every GPU, predicts
which ones are about to fail, spots GPUs that are reserved but sitting idle (which quietly wastes
money), and helps decide where new jobs should run so they don't land on hardware that's about to
die. Every decision it makes comes with a plain-English reason, and anything it actually does is
reversible and written to a log.

I built it for the AI Innovation Hackathon 2026 at Daffodil International University, under the theme
"AI for Cluster Intelligence."

The idea in one line: Kubernetes figures out *where* a container runs. EON figures out what's worth
running, what's about to break, and what's wasting money.

It runs on a laptop with no setup and no internet. The telemetry comes from a built-in simulator, so
the demo behaves the same way every time. If you point it at a real Prometheus + NVIDIA DCGM +
Kubernetes setup, the same code runs against a real cluster instead.

## Running it

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
.venv\Scripts\python.exe -m uvicorn eon.api.server:app --port 8000 --app-dir backend
```

Open http://localhost:8000 and a demo scenario loads on its own. A trained failure model already
ships in `models/`, but you can retrain it any time with `python train_model.py`.

Run the tests with `.venv\Scripts\python.exe -m pytest -q`.

There's also a `Dockerfile` and `docker-compose.yml` if you'd rather run it in a container.

## What it does

The core is one loop that runs every couple of seconds (see `backend/eon/core/loop.py`). Each pass it:

1. reads the latest telemetry for every GPU,
2. runs the failure model over each GPU's recent history,
3. finds GPUs that are reserved but idle and puts a dollar figure on the waste,
4. picks the best node for any pending jobs (avoiding risky hardware),
5. merges all of that into a short, ranked list of incidents,
6. writes a plain-English "why" for each one, and
7. optionally acts on the most urgent ones (only in enact mode).

On top of that core there's a set of higher-level features in `backend/eon/ai/`: idle reclaim, a
green/cost scheduler, a what-if simulator, a negotiation engine for when jobs fight over GPUs, a
decision journal and a small "memory" that reuses past fixes, and a chat ("Ask EON") you can talk to
in plain English. Only the chat ever calls an external model (Claude, if you set a key) - everything
else is plain local logic, so the app works completely offline.

## How the failure prediction works

For each GPU it takes the last ~30 telemetry readings, turns them into 13 features (temperature and
its trend, power, ECC memory errors, XID faults, throttling, utilization, and so on), and feeds them
to a GradientBoosting classifier trained with scikit-learn. On a held-out test set it gets around
0.98 ROC-AUC. A couple of guardrails sit around the model: it won't raise a failure alert without a
real physical symptom to back it up, and a separate anomaly check can only push the risk up, never
down. If the model file is missing for some reason, it falls back to simple rules so the loop keeps
running.

One honest note: the training *labels* are synthetic. I simulated realistic degradation (a GPU heats
up, starts logging ECC errors, throttles, then throws an XID fault) because you can't get a rack of
dying GPUs at a hackathon. The features, the model, and the evaluation are all real, and the same
training code works on real labeled data - see the comments in `train_model.py`.

## Configuration

Everything is set through environment variables (copy `.env.example` to `.env`). Sensible defaults
mean you don't have to touch any of it to run the demo.

| Variable | Default | What it does |
|---|---|---|
| `EON_ADAPTER` | `simulator` | where telemetry comes from: `simulator`, `replay`, or `prometheus` |
| `EON_MODE` | `advisory` | `advisory` (just recommend) or `enact` (actually act) |
| `EON_TICK_SECONDS` | `2` | how often the loop runs |
| `EON_SIM_NODES` / `EON_SIM_GPUS_PER_NODE` | `4` / `8` | size of the simulated cluster |
| `EON_IDLE_UTIL_THRESHOLD` / `EON_IDLE_MINUTES` | `0.05` / `5` | when to call a GPU idle |
| `EON_GPU_PRICE_PER_HOUR` | `2.50` | price used for the cost math (placeholder) |
| `EON_FAILURE_RISK_THRESHOLD` | `0.70` | risk threshold (the trained model overrides this) |
| `EON_API_KEY` / `EON_MODEL` | empty / `claude-opus-4-8` | for Ask EON; leave empty to stay offline |
| `PROMETHEUS_URL` / `KUBECONFIG` | empty | only needed for live mode |

The API key, if you set one, is only read on the server (`backend/eon/config.py`) and never sent to
the browser.

## Running against a real cluster

```
pip install -e .[live]
bash deploy/kind-setup.sh
EON_ADAPTER=prometheus make live
```

In live mode EON reads DCGM metrics from Prometheus, discovers nodes and pods through Kubernetes, and
can take reversible actions like cordoning or draining a node. It's advisory by default, and every
action is written to a SQLite audit log with before/after state.

## A few things worth knowing

- The simulator is seeded, so the demo scenario is the same every run and the numbers move calmly
  instead of randomly. Simulated time runs fast (one tick is about one modeled minute).
- Actions are reversible on purpose - it cordons and migrates, it never deletes anything.
- The prices and wattages in the config are placeholders; a real deployment would plug in its own.
- The UI is plain HTML/CSS/JS with hand-drawn canvas charts. No build step, no CDN, works offline.

## Project layout

```
backend/eon/
  core/       the main loop and cluster state
  adapters/   data sources: simulator, replay, prometheus, kubernetes
  predict/    the failure model, features, anomaly detection
  cost/       idle detection and cost math
  schedule/   job placement
  rank/       turns findings into a ranked incident list
  explain/    the plain-English reasons
  act/        carries out actions, with the audit log
  ai/         the higher-level features (doctor, forecast, green, ask, ...)
  api/        the FastAPI server and routes
train_model.py   trains the failure model -> models/
frontend/        the dashboard (app.js, index.html) and the companion UI
deploy/          Kubernetes and Prometheus config for live mode
tests/           pytest tests
```
# cluster-intelligence
