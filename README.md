<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo-light.svg" alt="modelgear" width="300">
  </picture>
</p>

<p align="center">
  A local router for coding agents. Hard tasks go to your strong model, small ones to a cheap one,<br>
  and work goes on when a provider fails.
</p>

<p align="center">
  <a href="#see-how-it-works">Video</a> ·
  <a href="#install">Install</a> ·
  <a href="#benchmark">Benchmark</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/page-dark.webp">
  <img src="docs/images/page-light.webp" alt="modelgear's Models page, with a heavy and a light group of models from several providers">
</picture>

<sub>modelgear's own page, with sample numbers.</sub>

modelgear runs on your computer, between your coding agent and your model providers, and uses your own API keys.

- **It picks a model for each task.** A small model on your computer judges the task in about 15 ms. If it is not sure, the task goes to the strong one.
- **It keeps Claude's cache alive while you pause,** so you pay less often to store the same chat again.
- **It has backups.** If a model is down, over its limit or out of free requests, the next one answers.
- **84 providers are ready to add,** many with free models. Any other that speaks the OpenAI or Anthropic format works too.
- **It hands whole tasks to Antigravity, Codex or Copilot** on the plan you already pay for.
- **It explains itself.** You see which model answered, what it cost, and why it was chosen.

### See how it works

<a href="docs/video/modelgear-how-it-works.mp4">
  <img src="docs/images/video-poster.webp" alt="Play the 88-second video: one message goes through modelgear's real pages, from choosing a model to the benchmark result">
</a>

<sub>88 seconds, with music. One message goes through modelgear's real pages: the heavy or light choice, a backup answering when Claude fails, the reason for each request, the cache kept warm through a pause, and the benchmark result.</sub>

> **Early development.** It works and is tested, but it is not on PyPI yet and details will change.

## Install

You need [Git](https://git-scm.com), Python 3.11 or later, and [uv](https://docs.astral.sh/uv/getting-started/installation/).

**1. Get it**

```sh
git clone https://github.com/arpan9422/modelgear
cd modelgear
uv sync
```

**2. Start it**

```sh
uv run modelgear ui
```

This starts the router and opens its page. Choose a password, then add a provider and its key under **Providers**. Leave the terminal open. The first start downloads a 35 MB language model.

No paid key? Groq, OpenRouter and Google Gemini have free models, and Ollama runs them on your computer.

**3. Connect Claude Code** (2.1.283 or later), in a second terminal:

```sh
uv run modelgear attach claude-code
```

It shows its changes before making them. Restart Claude Code and use it as usual. `/heavy` and `/light` choose for you, and `/auto` hands the choice back.

Using [Hermes Agent](https://github.com/NousResearch/hermes-agent)? Run `uv run modelgear attach hermes` instead, then restart Hermes. Any other agent that speaks the Anthropic Messages format can [connect too](docs/usage.md#connect-another-agent).

**Update:** `git pull`, then `uv sync`, then start it again.

**Remove:** `uv run modelgear detach claude-code` undoes step 3. Your settings are in `~/.modelgear`, and provider keys are in your system's keychain; remove those on the Providers page.

## Benchmark

We replayed two weeks of one person's real Claude Code work, 66 tasks and 852 model calls, and priced every call at Claude's API prices.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/cost-dark.svg">
  <img src="docs/images/cost-light.svg" alt="Without modelgear $128.40, only choosing models $125.78, an hour-long cache instead $112.07, modelgear $101.41">
</picture>

**21% less, nearly all of it from keeping Claude's cache alive.** With an API key, Claude forgets a chat after five quiet minutes, and the next message pays to store all of it again. That was a third of the bill. modelgear repeats the last request while you pause, without asking for an answer, for up to 30 minutes:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/kept-alive-dark.svg">
  <img src="docs/images/kept-alive-light.svg" alt="Saved by minutes kept alive: 10 minutes 18.6%, 20 minutes 21.9%, 30 minutes 21.1%, 60 minutes 19.6%, 120 minutes 15.6%">
</picture>

**When a provider breaks, work goes on.** Requests answered out of 200, with one backup provider:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/failures-dark.svg">
  <img src="docs/images/failures-light.svg" alt="Requests answered out of 200 for seven kinds of trouble. With the provider down: 0 without modelgear, 200 with it">
</picture>

| | Result |
|---|---|
| Added delay | 25 ms on a new task, 63 ms in a chat of 200,000 tokens |
| Right answers on 27 test tasks | 59% with modelgear, 65% with the strong model alone. Too few tasks to call it either way |

**Before you rely on this**

- The 21% is calculated, not billed. Keeping the cache alive has only been tested against a stand-in for the Claude API.
- It is one person's work. A short session with no long pauses cost 9% *more*.
- Choosing models saved only 2% here, because moving a very long chat to another model costs more than a small task saves. It pays in short chats.

[bench/REPORT.md](bench/REPORT.md) has every result and its limits, and [bench/README.md](bench/README.md) shows how to run it on your own sessions.

## Before you use it

- **API keys, plus plans whose owner allows it.** modelgear does not accept Claude Pro or Max logins. If you use a Claude subscription today, requests through modelgear are billed to your API account instead, which may cost you more. Antigravity is used only as a helper, as its terms allow.
- **It sends small paid requests by itself** to keep Claude's cache alive, about 5 cents each in a chat of 250,000 tokens. This happens only on Anthropic's own API. Turn it off on the Overview page, or set `keep_warm: 0` under `routing` in the settings file.
- Prompts and replies are never saved. Token counts, timings, models and reasons are, in `~/.modelgear/modelgear.db`. If you tick **Show what was asked and answered** on the Overview page, the last 30 prompts and replies are kept in memory and printed in the terminal, and are gone when modelgear stops.
- Your provider keys stay in the system keychain. Your agents only see a local token.
- Your code goes to whichever providers you put in your groups. With backups from several providers, any of them may receive it. Images also go to the model you chose to describe them. A helper sends the files it reads to its own company.
- Anthropic does not support routing Claude Code to non-Claude models.
- modelgear is an independent project and is not affiliated with Anthropic.

## Documentation

| | |
|---|---|
| [How modelgear chooses](docs/routing.md) | Rules, groups, task groups, corrections, caching, images |
| [Providers](docs/providers.md) | All 84, what some of them need, and free allowances |
| [Helpers and project memory](docs/helpers.md) | Antigravity, Codex and Copilot, and notes that agents share |
| [Everyday use](docs/usage.md) | The password, other agents, the Playground, the settings file |
| [Benchmark](bench/REPORT.md) | Results, limits, and how to repeat them |
| [Security](SECURITY.md) | What is protected, what is not, and how to report a problem |

## Contribute

Bug reports, new providers, benchmark results from your own sessions and code are all welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the setup, the rules the router must keep, and how to send a change.

## License

[Apache-2.0](LICENSE).

The page uses [AI Elements](https://github.com/vercel/ai-elements) by Vercel (Apache-2.0), [shadcn/ui](https://ui.shadcn.com) (MIT), the Schibsted Grotesk font (OFL), and provider logos from [Lobe Icons](https://github.com/lobehub/lobe-icons) (MIT). The logos are trademarks of their owners and only show which service is meant.
