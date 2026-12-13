.PHONY: install lint test eval compare promptfoo serve image demo demo-docker

IMAGE ?= canarydesk:local
GIT_SHA ?= dev

install:
	python -m venv .venv && .venv/bin/pip install -e ".[dev]"

lint:
	ruff check . && ruff format --check . && mypy

test:
	pytest

eval:
	canarydesk eval --gate evals/gate.toml --out reports/eval.json --markdown reports/eval.md

compare:
	canarydesk compare-prompts

promptfoo:
	npx --yes promptfoo@0.128.0 eval -c promptfooconfig.yaml --no-cache

serve:
	canarydesk serve

image:
	docker build --build-arg GIT_SHA=$(GIT_SHA) -t $(IMAGE) .

demo:
	canarydesk rollout-demo --out docs/rollout-demo.md

demo-docker: image
	canarydesk rollout-demo --runner docker --image $(IMAGE) --out docs/rollout-demo-docker.md
