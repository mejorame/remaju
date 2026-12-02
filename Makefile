.PHONY: help download sample process trace run test clean install build test-container web-build dev solver-image solver solver-vertex

ADC_FILE ?= $(HOME)/.config/gcloud/application_default_credentials.json
GOOGLE_CLOUD_LOCATION ?= global

help:
	@echo "build/install: build collector and web images"
	@echo "test: run collector and web tests without network"
	@echo "dev/run: start the static explorer on localhost:5173"
	@echo "web-build: build the static explorer"
	@echo "sample/download: run a non-publishable live source sample"
	@echo "process RUN=var/private/runs/<id>: post-process a cached run (no paid services)"
	@echo "trace [GH_RUN=<actions run id>]: download the latest (or given) refresh run trace artifact"
	@echo "solver-image: build the isolated CAPTCHA solver image (manual, not CI)"
	@echo "solver ARGS=\"--confirm\": run the CAPTCHA solver proof of concept"
	@echo "solver-vertex GOOGLE_CLOUD_PROJECT=<id> [ADC_FILE=<path>]: run it with Vertex AI ADC"

build:
	docker compose build

test-container:
	docker compose build collector
	docker run --rm --network none remaju-collector:dev pytest -q src/collector/tests

download:
	docker compose run --rm collector python src/collector/main.py collect --mode sample

sample: download

process:
	docker compose run --rm collector python src/collector/main.py process --run-dir $(RUN)

trace:
	@id="$(GH_RUN)"; [ -n "$$id" ] || id=$$(gh run list -R mejorame/remaju -w refresh.yml -s completed -L 1 --json databaseId -q '.[0].databaseId'); \
	mkdir -p var/private/runs && cd var/private/runs && rm -rf trace-* && \
	gh run download -R mejorame/remaju "$$id" -p 'trace-*' && \
	for d in trace-*; do rm -rf "$${d#trace-}" && mv "$$d" "$${d#trace-}" && echo "Actions run $$id -> var/private/runs/$${d#trace-}"; done

run:
	docker compose up web

dev: run

web-build:
	docker compose run --rm --no-deps web npm run build

test:
	docker compose build
	docker run --rm --network none remaju-collector:dev pytest -q src/collector/tests
	docker run --rm --network none remaju-web:dev npm run test
	docker run --rm --network none remaju-web:dev npm run build

install:
	docker compose build

solver-image:
	docker build -f src/solver/Dockerfile -t remaju-solver:dev .

solver: solver-image
	docker run --rm --env-file .env -v "$(CURDIR)/var:/app/var" remaju-solver:dev $(if $(ARGS),$(ARGS),--confirm)

solver-vertex: solver-image
	@test -n "$(GOOGLE_CLOUD_PROJECT)" || { echo "Set GOOGLE_CLOUD_PROJECT=<project>"; exit 1; }
	@test -f "$(ADC_FILE)" || { echo "Run gcloud auth application-default login or set ADC_FILE=<path>"; exit 1; }
	docker run --rm --env-file .env \
		-e GOOGLE_APPLICATION_CREDENTIALS=/adc.json \
		-e GOOGLE_CLOUD_PROJECT="$(GOOGLE_CLOUD_PROJECT)" \
		-e GOOGLE_CLOUD_LOCATION="$(GOOGLE_CLOUD_LOCATION)" \
		-v "$(ADC_FILE):/adc.json:ro" \
		-v "$(CURDIR)/var:/app/var" \
		remaju-solver:dev $(if $(ARGS),$(ARGS),--confirm --auth vertex)

clean:
	@echo "Data and caches are preserved."
