# Contributing

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format .
```

Rules the proxy must keep:

1. Never change `system`, `tools`, earlier messages or thinking blocks.
2. Never buffer a stream.
3. Return provider errors unmodified.
4. Forward headers and fields you do not recognise.
5. Never log prompts, keys or tokens.

Tests use a mock provider over real sockets, so they need no API key and cost nothing.
