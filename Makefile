# EON - Cluster Intelligence.  On Windows without `make`, use the raw commands in README.md.
PY := .venv/Scripts/python.exe        # Windows venv; on macOS/Linux use .venv/bin/python

.PHONY: install train demo live replay enact test clean

install:            ## create venv + install (run: python -m venv .venv first if needed)
	$(PY) -m pip install -e .[dev]

train:              ## generate data, train + evaluate the failure model, save it
	$(PY) train_model.py

demo:               ## run everything in SIM at http://localhost:8000  (no infra needed)
	$(PY) -m uvicorn eon.api.server:app --host 127.0.0.1 --port 8000

enact:              ## SIM demo in ENACT mode (EON auto-acts on critical incidents)
	EON_MODE=enact $(PY) -m uvicorn eon.api.server:app --host 127.0.0.1 --port 8000

replay:             ## run against the recorded DCGM trace (badge REPLAY)
	EON_ADAPTER=replay $(PY) -m uvicorn eon.api.server:app --host 127.0.0.1 --port 8000

live:               ## run against a real Prometheus+DCGM (badge LIVE); see deploy/kind-setup.sh
	EON_ADAPTER=prometheus $(PY) -m uvicorn eon.api.server:app --host 127.0.0.1 --port 8000

test:               ## run the test suite
	$(PY) -m pytest -q

clean:
	rm -rf __pycache__ */__pycache__ **/__pycache__ .pytest_cache data/eon_audit.db data/state.json
