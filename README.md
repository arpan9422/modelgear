# modelgear

A local LLM router. Connect the model providers you use, group their models, and let modelgear send each task to the right group. Hard tasks go to your strong models and small ones to cheap ones. If a model is down or over its limit, the next one answers.

It runs on your computer, uses your own API keys, and has a control page in your browser.

> **Early development.** Routing works and is tested, but savings have not been measured yet, so we make no claims about them.

## Start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run modelgear ui
```

This starts the router and opens its page. The first time, you choose a password; after that the page asks for it. Explanations are behind the **i** buttons: hover over one, tap it, or reach it with the keyboard.

| Page | What you do there |
|---|---|
| Overview | See what goes where and how much free quota is left, check a message without sending it, connect your tools |
| Providers | Add providers and keys |
| Models | Choose the models in each group, their order, and test them |
| Tasks | Send messages about one subject to a group you choose |
| Memory | Read, edit and delete the notes agents saved |
| Requests | See which model answered each request, and why |
| Playground | Chat through the router |

### The password

- It protects the page, not the router: your agents keep using their local key, so they work while you are logged out.
- You stay signed in for 30 days in that browser, or until you press **Log out**. Changing the password signs out your other browsers.
- After 5 wrong tries, the page makes you wait: 30 seconds at first, up to 15 minutes.
- Forgot it? Run `uv run modelgear password` to choose a new one.

Nothing about it leaves your computer. Only a scrambled form is stored, which cannot be turned back into the password.

## Providers

84 are ready to add on the Providers page, where you can search and filter them. Those with free models are marked with a gift icon.

| Kind | Providers |
|---|---|
| Model makers | Anthropic, OpenAI, Google Gemini, DeepSeek, Mistral, xAI, Meta, Moonshot AI, Z.ai, Alibaba Qwen, MiniMax, Xiaomi, StepFun, LongCat, Ant Ling, Cohere, Sarvam AI, Inception, Arcee AI, Poolside, Upstage, Reka, Morph |
| One key for many makers' models | OpenRouter, Vercel AI Gateway, Hugging Face, OpenCode Zen, Kilo, Poe, Requesty, Helicone, LLM Gateway, ZenMux, AIHubMix, AI/ML API, NanoGPT, Eden AI, Cortecs |
| Hosts of open models | Groq, Cerebras, NVIDIA, SambaNova, Together AI, Fireworks, DeepInfra, Nebius, Novita AI, SiliconFlow, Baseten, Friendli, Featherless, Parasail, Chutes, Inference.net, GMI Cloud, io.net, Weights & Biases, ModelScope, Ollama Cloud, Venice, Tinfoil |
| Your cloud account | Amazon Bedrock, Microsoft Azure, Cloudflare, Snowflake Cortex, DigitalOcean, BytePlus ModelArk, Tencent Cloud, Scaleway, OVHcloud, IONOS, Hetzner, Infomaniak, Nscale, Vultr, Crusoe |
| On your computer | Ollama, LM Studio, llama.cpp, vLLM, Jan, Docker Model Runner, LocalAI, KoboldCpp |

Any other service that speaks the OpenAI or Anthropic format works with **Add by address**.

- **Some need one more detail.** Cloudflare asks for your account ID, Azure for your resource name, Snowflake for your account, and Bedrock for its region. Providers with separate international and Chinese accounts ask which one you use, because keys work only where you signed up.
- **The key is tested when you connect.** Some providers show their model list to anyone, so a list alone proves nothing. There modelgear also sends a request with an empty message, which no model can answer, to see whether the key is accepted. If it still cannot tell, it says so.
- **Azure and Snowflake have no usable model list.** Type the name of your deployment or model.

Agents talk to modelgear in the Anthropic format. For providers that use the OpenAI format, modelgear translates messages, tools, images and streams both ways.

Tested with real models so far: OpenRouter, Groq and Ollama. The others are built from their documentation. Their addresses were checked on 23 December 2026 without a working key, so please report problems.

Left out on purpose: services that have closed or are closing (GitHub Models, Hyperbolic, Perplexity's chat API), those that need a short-lived login instead of a key (Google Vertex AI, IBM watsonx, SAP), and coding plans whose rules limit which tools may use them.

## Groups of models

There are always two groups, **heavy** and **light**. Add your own, such as one for coding. The models in a group can come from different providers.

- **First one, then backups:** the first model answers, and the next one takes over if it fails. A failing model is left alone for a while, then tried again.
- **New chats take turns:** each new conversation gets the next model and stays on it, which keeps its prompt cache.

If every model in a group fails, heavy answers.

### Images

Agents send screenshots, for example of a page they are building. Many open models read text only, and refuse a request with an image in it.

- **A model that can see goes first.** A request with an image goes to a model in the chosen group that can see images, marked with an image icon on the Models page. If the group has none, it goes to heavy. modelgear knows from OpenRouter's public model list, Mistral's and Fireworks' own lists, and model names. For a model it cannot tell about, add it to `images.can_see` or `images.cannot_see` in the settings file.
- **Or a small model describes them.** Under **Models → Images**, choose a small model that can see, such as Gemini Flash-Lite or Gemma 4. Then every model can take screenshots: for each one that cannot see, each image is replaced by a description that this model writes, covering the layout, the exact text, colours and anything that looks broken. Only the image changes; the rest of the request is sent as it was.
- Each image is described once, then remembered in memory while modelgear runs, so a screenshot that comes again on later turns costs nothing and keeps the prompt cache. Descriptions are never saved.
- If describing fails, the request still goes, with a note in the image's place saying so. The Requests page shows how many images were described, and by which model.
- A description loses detail. When the exact look matters, a model that can see does better, so put one in the group if you can.

## Watching it work

The Overview page shows modelgear in the middle and your providers around it. While a request runs, the provider answering it lights up in its group's colour, with the model's name, what it is doing (waiting, thinking, writing, calling a tool), the seconds so far and the tokens it has written. Below are the details of the current or last request: time, time to the first words, tokens in and out (cached and thinking ones too), speed, cost, why it went there, and any model that failed first.

The terminal shows the same for every request. Tokens taken from the provider's prompt cache are shown as a share of the input:

```
16:51:06 #8 main -> heavy: groq/openai/gpt-oss-120b  ok in 5.7 s, first words after 1.2 s
         tokens: 97 in, 3,000 out (345 thinking), 674 tokens/s
         why: new task: complex work, looks hard
```

## Prompt caching

Coding agents send the whole conversation again on every turn. Providers that cache prompts process the part they have seen before faster, and many bill it for less: Groq charges half price for cached input. The model still reads everything, so nothing is left out and answers are not reused. modelgear never shortens, summarises or reuses replies; it only helps the provider's cache hit:

- **Each turn starts exactly like the last one.** Earlier messages are passed on unchanged, and requests translated for OpenAI-style providers start the same way every turn.
- **A conversation stays on the model that last answered it,** for an hour after its last turn, even if a model listed above it is available again. It moves only if that model fails.
- **Providers are told which conversation a request belongs to,** where they use that to keep it on the server that holds its cache: OpenRouter, by an `x-session-id`, and OpenAI, by `prompt_cache_key`. Both get a random-looking value that stays the same through the conversation and says nothing about it.
- **You can see it work.** The Overview shows the share of each model's input that came from cache, as do the Requests page and the terminal. When a conversation's cache was not used though it should have been, the reason says why: it moved to another model, an earlier message changed, or the turn came more than 5 minutes after the last one.

```
17:53:33 #3 main -> heavy: openrouter/nvidia/nemotron-3.5-lightning:free  ok in 2.8 s
         tokens: 4,025 in (52% from cache), 107 out (104 thinking), free
         why: same task; kept on nvidia/nemotron-3.5-lightning:free to reuse its cache
```

Providers cache only prompts above a minimum size, often about 1,000 tokens, and do not promise a hit every time.

## How it chooses

| Request | Goes to |
|---|---|
| A new task that matches one of your task groups | The models you chose for it |
| Any other new task | Light if it is clearly small, otherwise heavy |
| The rest of that task, and short replies such as "yes, go ahead" | The same model |
| Subagents | Light, except planning ones |
| Compaction | The conversation's current model, to reuse its cache |
| Claude Code's side requests, including auto mode's safety checks | Heavy |

- **Tasks are judged by meaning, on your computer.** A small trained model reads each new task in about 15 ms. Your prompts are not sent anywhere for this. If it is not sure, the task goes to heavy.
- **Nothing that is hard to undo goes light**, such as deleting data or touching production.
- **Your commands win.** `/light` or `/heavy` lasts until `/auto`.
- **Switching has to pay.** Changing model loses the prompt cache, so a large conversation moves to light only if the whole task gets at least 20% cheaper. Your own task groups skip this check.

### Free allowances

Free models come with limits: Groq gives each model a number of requests a day and tokens a minute, OpenRouter's free models 50 requests a day (20 a minute), Gemini's free tier a daily quota. modelgear keeps count of each, from the limits providers send with every reply and, for OpenRouter, from its key page. A request that would not fit, such as one larger than a model's tokens-a-minute limit or one sent after the day's requests are used up, goes straight to the next model in the group instead of waiting for a refusal. The reason says so: "passed over groq/openai/gpt-oss-120b: its 1,000 requests are used up". 
**Free quota** on the Overview page shows each allowance as a bar, with how much is left, when it is full again, which model answers next in each group, and which are being skipped. OpenRouter's free models share one allowance, so they share one bar. Providers that do not say how much is left, such as Gemini, show as available until they refuse.

The counts are modelgear's best guess between replies. If a provider refuses anyway, its refusal is passed on as usual and the next model is tried.

### Learning from your corrections

When a task went to the wrong group, say so: type `/heavy` or `/light` in Claude Code, or use **Should have gone heavy** on the Requests page. From then on, new tasks that mean nearly the same go there too. The reason says "like one you moved to heavy on 22 Dec".

Only the classifier's numbers for the task are kept, never its words, and nothing leaves your computer. The Tasks page lists your corrections, and **Forget** removes one. A correction to light never sends a task that looks hard to undo to light.

### Task groups

Name a subject, give a few example messages, and choose a group of models. New messages with a similar meaning follow them.

In our small test, with English examples on topics that played no part in the setup, about 7 in 10 matching messages were caught and no unrelated ones. A missed message is routed as usual. If one goes to the wrong place, the Tasks page can add it as an example. Languages with their own letters, such as Hindi, are recognised by those letters, not by meaning.

### How well does it judge?

On 200 prompts it never saw in training, 100 hard and 100 small:

| | Hard tasks wrongly sent light | Small tasks sent light |
|---|---|---|
| Trained classifier | 1% (true rate probably 0% to 5%) | 72% |
| Simple word rules | 3% | 51% |

Read these with care: an AI model wrote and labelled the prompts, and real ones are messier. The model knows English only, so prompts in other scripts go to heavy unless you add a task group for them. [training](training) has the data, the labelling guide and the scripts.

The first start downloads a 35 MB language model ([bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5), MIT) from Hugging Face. Simple word rules stand in until it is ready. To always use those instead, set `classifier: words` under `routing` in the config.

## Connect Claude Code

Needs Claude Code 2.1.283 or later. Older versions work but are not routed, because they do not say what each request is for.

```sh
uv run modelgear start                  # leave this running, or use the terminal from `modelgear ui`
uv run modelgear attach claude-code     # in a second terminal
```

`attach` shows its changes first and adds `/heavy`, `/light` and `/auto`. Restart Claude Code and use it as usual. While attached, Claude Code needs modelgear to be running. To undo:

```sh
uv run modelgear detach claude-code
```

At first, heavy is whichever Claude model you pick in Claude Code, and light is Claude Haiku 5.5. You can change both on the Models page.

## Helpers: hand a task to Antigravity, Codex or Copilot

If you pay for Google Antigravity, ChatGPT (Codex) or GitHub Copilot, Claude Code can hand it a whole task, which then runs on that plan:

```text
/antigravity find out why the login test fails
```

Install [Antigravity's command-line tool](https://antigravity.google/docs/cli/) and run `agy` once to sign in. `modelgear attach claude-code` then adds the `/antigravity` command and a small tool server, through `claude mcp`. Claude can also hand Antigravity a task on its own; Claude Code asks you first, unless you typed `/antigravity`.

- **It is a helper, not a model.** Antigravity works on the task with its own models and tools, then sends back its answer. Claude Code still needs a model of its own for the conversation.
- **Read-only unless you allow more.** By default it may read the project but not change files or run commands. Under Providers, in Helpers, you can let it change files, and then also run commands. Without commands, a task that needs a build or test stops without an answer, because Antigravity gives up on a whole task when an action is refused. With commands, it uses Antigravity's auto mode: commands run in its sandbox (the project and temporary folders, no internet), its own checks allow only safe ones outside it, and risky ones are still refused. modelgear never turns on its option to approve everything.
- **Your login stays with Google.** modelgear starts the official `agy` program and never reads, copies or stores its sign-in. Google's [terms](https://antigravity.google/terms) allow calling Antigravity "as a tool or subagent from another harness", but forbid using its login or models any other way, and suspend accounts that do. So modelgear will never offer Antigravity as a model.
- **You see how it worked.** While it runs, Claude Code shows each step ("Antigravity is running `npm test`"). With its answer comes a record: what it said along the way, every file it read, every command with the end of its output, anything refused, and a diff of each file changed during the run. Antigravity does not share its thinking, only how many tokens it used for it. In a git project the diffs are exact: modelgear records the folder before the run in a temporary git index, leaving your own staging area alone. Elsewhere it copies a file when an edit is announced, which can be too late to show the change.
- It stops a task after 20 minutes, or the time you set, and when Claude Code cancels the call. The Providers page shows when tasks ran and how many tokens they used. modelgear saves neither the task nor the record; Claude Code keeps them in its own conversation.

### Codex and Copilot

They work the same way: install the official program, sign in once, and `modelgear attach claude-code` adds `/codex` and `/copilot`.

| | Codex (OpenAI) | Copilot (GitHub) |
|---|---|---|
| Install | [Codex CLI](https://developers.openai.com/codex/cli) | [Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli) |
| Sign in | `codex login` | run `copilot` and type `/login` |
| Read-only | its `read-only` sandbox | only reading is allowed; writing, commands, web and GitHub are denied |
| Change files | its `workspace-write` sandbox, which can run commands inside the project but not reach the internet | writing allowed |
| Run commands | always inside its sandbox | allowed only if you turn it on, and then with **no sandbox**: they run as you |
| How it worked | each command with its output, each changed file, and its token use | the diff of each changed file; Copilot's step-by-step output is not documented, so only its answer is shown |

Copilot receives the task as a command-line argument, so very long tasks are refused. On Windows, modelgear starts both programs' npm launchers through Node directly, never through a shell.

Codex works unattended: it never asks for approval to leave its sandbox, because nobody is there to answer. What the sandbox blocks is reported back to it, and it carries on without that step. On Windows, the first task that may change files in a project can spend several minutes setting up Codex's sandbox. If Codex says a model is not supported on your plan, delete the `model` line in `~/.codex/config.toml` and it uses your plan's current default.

Codex's smaller models often stop with work left, or say they are done when they are not. So modelgear asks Codex to list what remains, and has it go on in the same session until nothing does. After changes to files, Codex also checks its work against your task, item by item, until a check changes nothing. It stops at your time limit, after 15 turns, or after 3 turns in a row that got nowhere, and the task is then reported as unfinished with what is left. This uses more of your Codex plan. It finds missing parts well, but Codex checking itself can still miss mistakes, so review the result. Under Providers, **Thinking** sets how long Codex thinks.

Both are new here: Codex has been tried for real on Windows with tasks of up to one file with 18 parts, Copilot only read-only.

[docs/plan-subscriptions.md](docs/plan-subscriptions.md) covers which other subscriptions may be used, and how.

## Project memory

Agents forget everything between sessions. modelgear's tool server gives Claude Code, and any agent that can use MCP, three tools for short notes about the project: `recall` reads them, `remember` saves one fact, and `forget` deletes one. Agents are told to read notes before starting and to save only what a later session would need and could not quickly see in the files: a decision and why, a convention, where something lives, a command that works. You can also just say "remember that the tests need Docker".

- **Shared by every agent.** Notes belong to the project (the top of its git folder) and Antigravity, Codex and Copilot get the ones that match their task.
- **Yours to see and change.** The Memory page lists every note, which agent saved it and when, and lets you edit or delete it.
- **Facts, not orders.** Notes are given to agents as information to check against the files, never as instructions.
- **No secrets.** A note that looks like it holds a key, token or password is refused.
- **On this computer.** Notes are kept in modelgear's database and cost nothing: there is no model call to save or find them.

`modelgear attach claude-code` adds the tool server even when no helper is installed.

## Connect another agent

Any agent that speaks the Anthropic Messages format can use modelgear. Give it the address and local key shown on the Overview page. OpenAI-format agents are not supported yet.

Conversations are recognised by how they begin. For better routing, an agent can send these headers:

| Header | Value |
|---|---|
| `x-modelgear-kind` | `main`, `subagent` or `compaction` |
| `x-modelgear-session` | Any ID that stays the same for one conversation |
| `x-modelgear-task` | Any ID that changes with each new user message |
| `x-modelgear-mode` | Optional: `auto`, `light` or `heavy` |
| `x-modelgear-target` | Optional: one exact model, as `provider/model` |

The reply then carries `x-modelgear-tier`, `x-modelgear-provider`, `x-modelgear-model` and `x-modelgear-reason`, URL-encoded. None of these reach the provider.

## The Playground

A small agent with five tools: a calculator, a clock, and listing, reading and writing files in `~/.modelgear/workspace`. Its messages go through the same router as everything else, so you can see which model answered, and why, before attaching anything. Chats are kept only until you close the tab or stop modelgear.

## Settings file

The page saves its changes to `~/.modelgear/config.yaml`, and keeps your last hand-written version next to it as `config.yaml.bak`. You can also edit the file yourself and restart. [examples](examples) has a free setup to copy. Cost figures in `modelgear explain` still use Claude prices, whichever model answers.

## Before you use it

- **API keys, plus plans whose owner allows it.** modelgear does not accept Claude Pro or Max logins. If you use a Claude subscription today, requests through modelgear are billed to your API account instead, which may cost you more. Antigravity is used only as a helper, as its terms allow.
- Prompts and replies are never saved. Token counts, timings, models and reasons are, in `~/.modelgear/modelgear.db`. If you tick **Show what was asked and answered** on the Overview page, the last 30 prompts and replies are kept in memory and printed in the terminal, and are gone when modelgear stops.
- Your provider keys stay in the system keychain. Your agents only see a local token.
- Your code goes to whichever providers you put in your groups. With backups from several providers, any of them may receive it. Images also go to the model you chose to describe them. A helper sends the files it reads to its own company.
- Anthropic does not support routing Claude Code to non-Claude models.
- modelgear is an independent project and is not affiliated with Anthropic.

## Development

```sh
uv run pytest
uv run ruff check .
```

The control page lives in [ui](ui) and needs Node 22 or later. Its built copy in `src/modelgear/chat/page` is committed, so nobody else needs Node. After changing it, rebuild it:

```sh
cd ui
npm ci
npm run build
```

The page uses [AI Elements](https://github.com/vercel/ai-elements) by Vercel (Apache-2.0), [shadcn/ui](https://ui.shadcn.com) (MIT) the Schibsted Grotesk font (OFL), and provider logos from [Lobe Icons](https://github.com/lobehub/lobe-icons) (MIT). The logos are trademarks of their owners and only show which service is meant.

Licensed under [Apache-2.0](LICENSE). To report a vulnerability, see [SECURITY.md](SECURITY.md).
