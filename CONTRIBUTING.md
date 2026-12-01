# Contributing

Thanks for your interest in improving FinWise.

## Development setup

```bash
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -r requirements.txt -r requirements-test.txt
(cd frontend && npm ci)
(cd infra && npm ci)
```

## Before opening a pull request

```bash
python -m pytest -q                  # backend
(cd frontend && npx tsc --noEmit && npm test)
(cd infra && npm run build && npx jest)
```

If you change prompts, tools, retrieval or guardrail configuration, also run the evaluation
scripts against a deployed stack:

```bash
python scripts/evaluate_knowledge_base.py
python scripts/verify_guardrail.py
```

## Conventions

- Each agent is a standalone module that exposes a factory returning a new `Agent`.
- Agent tools use the Strands `@tool` decorator and return user-friendly messages instead of raising.
- Structured outputs use Pydantic models.
- Each module logs through `logging.getLogger(__name__)`; never log prompts, passages or credentials.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:` …).
