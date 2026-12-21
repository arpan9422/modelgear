# modelgear

A local proxy that sends each coding task to the right model, using your own API keys. Hard tasks stay on the model you picked in Claude Code. Small ones go to a cheaper model.

> **Early development.** Routing works and is tested, but savings have not been measured yet, so we make no claims about them.

## How it chooses

| Request | Goes to |
|---|---|
| A new task | Light if it is clearly small, otherwise your model |
| The rest of that task, and short replies such as "yes, go ahead" | The same model |
| Subagents | Light, except planning ones |
| Compaction | The conversation's current model, to reuse its cache |
| Side requests, including auto mode's safety checks | Never changed |

- **Tasks are judged by meaning, on your computer.** A small trained model reads each new task in about 15 ms. Your prompts are not sent anywhere for this. If it is not sure, the task stays on your model.
- **Nothing that is hard to undo goes light**, such as deleting data or touching production.
- **Your commands win.** `/light` or `/heavy` lasts until `/auto`.
- **Switching has to pay.** Changing model loses the prompt cache, so a large conversation moves only if the whole task gets at least 20% cheaper.
- **Requests are not rewritten.** Only the model's name changes. If the light model rejects a request, the original is sent instead.
- **You can check.** `modelgear explain` lists recent requests, where each went and why.

The light model is Claude Haiku 5.5. Change it, or turn routing off, in `~/.modelgear/config.yaml`.

### How well does it judge?

On 200 prompts it never saw in training, 100 hard and 100 small:

| | Hard tasks wrongly sent light | Small tasks sent light |
|---|---|---|
| Trained classifier | 1% (true rate probably 0% to 5%) | 72% |
| Simple word rules | 3% | 51% |

Read these with care: an AI model wrote and labelled the prompts, and real ones are messier. The model knows English only, so prompts in other scripts stay on your model. [training](training) has the data, the labelling guide and the scripts.

The first start downloads a 35 MB language model ([bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5), MIT) from Hugging Face. Simple word rules stand in until it is ready. To always use those instead, set `classifier: words` under `routing` in the config.

## Try it

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/) and Claude Code 2.1.283 or later. Older versions work but are not routed, because they do not say what each request is for.

```sh
uv sync
uv run modelgear keys set anthropic     # asks for your API key without showing it
uv run modelgear start                  # leave this running
uv run modelgear attach claude-code     # in a second terminal
```

`attach` shows its changes first and adds `/heavy`, `/light` and `/auto`. Restart Claude Code and use it as usual. While attached, Claude Code needs modelgear to be running. To undo:

```sh
uv run modelgear detach claude-code
```

## Chat with it

```sh
uv run modelgear chat
```

This opens a chat page in your browser, starting modelgear if needed. It is a small agent with five tools: a calculator, a clock, and listing, reading and writing files in `~/.modelgear/workspace`. Its messages go through the same router as Claude Code's, so you can see which model answered, and why, without attaching anything. Chats are kept only until you close the tab or stop modelgear.

Your own agent can get the same routing. Send these headers with each request:

| Header | Value |
|---|---|
| `x-modelgear-kind` | `main`, `subagent` or `compaction` |
| `x-modelgear-session` | Any ID that stays the same for one conversation |
| `x-modelgear-task` | Any ID that changes with each new user message |
| `x-modelgear-mode` | Optional: `auto`, `light` or `heavy` |

The reply then carries `x-modelgear-tier`, `x-modelgear-model` and `x-modelgear-reason`, URL-encoded. None of these reach the provider.

## Without Claude credits

Any provider that accepts the Anthropic Messages format works. [examples](examples) has ready-made configs: copy one to `~/.modelgear/config.yaml`, then save that provider's key, for example with `modelgear keys set openrouter`. Cost estimates in `modelgear explain` still use Claude prices.

## Before you use it

- **API keys only.** modelgear does not accept Claude Pro or Max logins. If you use a subscription today, requests through modelgear are billed to your API account instead, which may cost you more.
- Prompts and replies are never saved or logged. Token counts, models and reasons are, in `~/.modelgear/modelgear.db`.
- Your provider key stays in the system keychain. Claude Code only sees a local token.
- Your code goes to whichever provider you configure.
- Anthropic does not support routing Claude Code to non-Claude models.
- modelgear is an independent project and is not affiliated with Anthropic.

## Development

```sh
uv run pytest
uv run ruff check .
```

The chat page lives in [ui](ui) and needs Node 22 or later. Its built copy in `src/modelgear/chat/page` is committed, so nobody else needs Node. After changing it, rebuild it:

```sh
cd ui
npm ci
npm run build
```

The page uses [AI Elements](https://github.com/vercel/ai-elements) by Vercel (Apache-2.0), [shadcn/ui](https://ui.shadcn.com) (MIT) and the Schibsted Grotesk font (OFL).

Licensed under [Apache-2.0](LICENSE). To report a vulnerability, see [SECURITY.md](SECURITY.md).
