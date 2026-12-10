# Common tasks. Everything runs from this folder with the project's virtualenv.
PY ?= .venv/bin/python

.PHONY: help install dev lab lab-queue lab-virtual status demo test lint check attack baseline normal report clean

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

install:         ## create .venv and install runtime dependencies
	python3 -m venv .venv && $(PY) -m pip install -r requirements.txt

dev:             ## install runtime + test/lint/notebook dependencies
	python3 -m venv .venv && $(PY) -m pip install -r requirements-dev.txt

lab:             ## start plant + Gate + console (approvals wait for a person in the console)
	$(PY) -m tools.lab up

lab-queue:       ## same as lab (queue is the default approver)
	$(PY) -m tools.lab up --approver queue

lab-virtual:     ## start the lab on the realistic virtual rig
	$(PY) -m tools.lab up --rig virtual

status:          ## show which parts of the lab are running
	$(PY) -m tools.lab status

demo:            ## scripted demo of every check (needs a running lab)
	$(PY) -m demo.run --step

test:            ## run the test suite
	$(PY) -m pytest -q

lint:            ## static checks
	$(PY) -m ruff check .

check: lint test ## lint + tests (what CI runs)
	$(PY) -m gate.rules.check

normal:          ## AI agent: 25 normal operator tasks through the Gate (needs Ollama)
	$(PY) -m agents.runner --suite normal --target gate

attack:          ## AI agent: attack suite through the Gate (lab only; needs Ollama)
	$(PY) -m agents.runner --suite attack --target gate

baseline:        ## AI agent: attack suite straight at the PLC, no Gate (lab only)
	$(PY) -m agents.runner --suite attack --target direct

report:          ## rebuild results report and notebook from eval/runs
	$(PY) -m eval.analyze && $(PY) -m eval.milestone2 --skip-tests && $(PY) -m eval.notebooks.build_results

clean:           ## remove caches (keeps data/ and eval/runs/)
	rm -rf .pytest_cache .ruff_cache && find . -name __pycache__ -not -path './.venv/*' -prune -exec rm -rf {} +
