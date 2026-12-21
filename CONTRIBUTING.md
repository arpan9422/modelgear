# Contributing

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format .
```

Rules the proxy must keep:

1. For providers that use the Anthropic format, never change `system`, `tools` or earlier messages. The one exception: thinking blocks signed by another provider are left out, because they would be refused.
2. Never buffer a stream.
3. Return errors from Anthropic-format providers unmodified.
4. Forward headers and fields you do not recognise.
5. Never log prompts, keys or tokens.

The rules for other formats are in `src/modelgear/translate.py`. A new provider usually needs only an entry in `src/modelgear/catalog.py`.

Tests use a mock provider over real sockets, so they need no API key and cost nothing.
