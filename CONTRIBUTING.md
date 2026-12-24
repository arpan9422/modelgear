# Contributing to modelgear

Thank you for helping. Bug reports, new providers, benchmark results and code are all welcome.

| You want to | Do this |
|---|---|
| Report a bug | [Open an issue](https://github.com/arpan9422/modelgear/issues/new/choose) with the steps, and what `uv run modelgear explain` shows |
| Report a security problem | Follow [SECURITY.md](SECURITY.md). Never open a public issue for it |
| Fix something small | Send a pull request |
| Add a feature or change how routing works | Open an issue first, so we agree on it before you spend time |
| Share a benchmark | Run `bench.replay` on your own sessions and post the totals in an issue |

Remove API keys, tokens and private code from anything you post.

## Set up

You need [Git](https://git-scm.com), Python 3.11 or later, and [uv](https://docs.astral.sh/uv/getting-started/installation/). Fork the repository, then:

```sh
git clone https://github.com/YOUR-NAME/modelgear
cd modelgear
uv sync
uv run pytest
```

Tests use a mock provider over real sockets, so they need no API key and cost nothing. To try your changes without touching your own settings, set `MODELGEAR_HOME` to an empty folder, and `CLAUDE_CONFIG_DIR` to another before using `attach`.

## Send a change

1. Make a branch for one change.
2. Add a test that fails without your change.
3. Run the checks. GitHub runs them too, on Linux and Windows.

   ```sh
   uv run ruff format .
   uv run ruff check .
   uv run pytest
   ```

4. Update the docs if people will notice the difference.
5. Open a pull request that says what changes for the user, and why.

You may use AI tools. You are still the author: read, understand and test what you send.

## Rules the router must keep

1. For providers that use the Anthropic format, never change `system`, `tools` or earlier messages. The one exception: thinking blocks signed by another provider are left out, because they would be refused.
2. Never buffer a stream.
3. Return errors from Anthropic-format providers unmodified.
4. Forward headers and fields you do not recognise.
5. Never log keys or tokens, and never save prompts or replies.
6. If routing itself fails, the request must still work. When in doubt, choose heavy.
7. Never use a subscription login where its owner forbids it. [docs/plan-subscriptions.md](docs/plan-subscriptions.md) has the terms we found.

The rules for other formats are in `src/modelgear/translate.py`.

## Common changes

**A provider** usually needs only an entry in `src/modelgear/catalog.py`. Link its documentation in the pull request, and say whether you tried it with a real key.

**The control page** lives in [ui](ui) and needs Node 22 or later. Its built copy in `src/modelgear/chat/page` is committed, so nobody else needs Node. Rebuild it after a change, and commit both:

```sh
cd ui
npm ci
npm run build
```

**The classifier** is explained in [training](training). Never train on its test prompts.

**Benchmark claims** need numbers anyone can repeat. Do not tune modelgear on the benchmark's tasks, and report results that got worse as well. [bench/README.md](bench/README.md) has the rules.

## Be kind

Discuss the work, not the person. Harassment and insults are not accepted, and may get you blocked from the project.

## License

By contributing, you agree that your work is licensed under [Apache-2.0](LICENSE), like the rest of modelgear.
