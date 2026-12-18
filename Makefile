.PHONY: install lint format test verify manifest

install:
	pip install -e ".[dev]"

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

test:
	pytest

verify:
	opsbench verify --manifest MANIFEST.public.sha256

# Only after an intentional change to generated instances; bump the version too.
manifest:
	opsbench manifest --write MANIFEST.public.sha256
