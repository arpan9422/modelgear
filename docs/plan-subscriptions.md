# Plan: use the subscriptions people already pay for

Goal: let someone in Claude Code use their Antigravity, ChatGPT, Copilot and similar plans through modelgear, without putting their accounts at risk.

Rules were read on 2026-12-21. They change often, so recheck each one before building its part.

## The main finding

There are two different ways to use a plan, and each company allows different ones.

- **As a model.** modelgear sends Claude Code's requests to the plan, as it does with an API key.
- **As a helper.** Claude Code hands a whole task to the company's own command-line tool. That tool does the work under the user's own login and returns the result.

| Plan | As a model | As a helper | Decision |
|---|---|---|---|
| **Google Antigravity** | **Banned.** The terms forbid using its login in other software, and using the tool as a "raw model proxy" ([terms, section 6](https://antigravity.google/terms)) | **Allowed**, including "calling it as a tool or subagent from another harness" | Helper only |
| **ChatGPT** (Go, Plus, Pro, Business) | **Documented** for open-source apps that run locally, with its own sign-in and no approval step ([OpenAI](https://developers.openai.com/siwc/token-sharing-open-source)) | Possible through `codex exec` | Model first |
| **GitHub Copilot** | No rule found for a proxy like ours. Official routes are named partners and the [Copilot SDK](https://docs.github.com/en/copilot/how-tos/copilot-sdk), which runs its own agent | [Documented](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference) as `copilot -p` | Helper only |
| **xAI Grok** | Works in [named apps](https://x.ai/news/grok-opencode). No way to register a new app was found | Not checked | Wait |
| **Kimi Code, MiniMax** | Uses a plan key. Both list Claude Code. Kimi forbids hiding which tool is calling | Not needed | Add, after reading MiniMax's terms |
| **GLM (Z.ai)** | Uses a plan key, but only in [listed tools](https://docs.z.ai/devpack/tool/others.md). Claude Code is listed, modelgear is not | Not needed | Ask Z.ai first |
| **Alibaba Coding Plan** | Uses a plan key, but custom backends are prohibited | Not needed | Leave out |
| **OpenRouter** | [Browser sign-in](https://openrouter.ai/docs/guides/overview/auth/oauth) that creates a key. Pay as you go, not a plan | Not needed | Add |
| **Claude Pro and Max** | **Banned** for other apps ([Anthropic](https://code.claude.com/docs/en/legal-and-compliance)) | Not needed | Never |

GitHub Models, once a free option, was retired on 30 July 2026.

### Why not just borrow the Antigravity login, as other projects do?

Google suspends Antigravity access for it. In February 2026 a [Google maintainer](https://github.com/google-gemini/gemini-cli/discussions/20632) said those suspensions also blocked Gemini CLI and Code Assist, and that a second violation is permanent. An open-source tool that did this would put every user's account at risk. The same reasoning rules out copying VS Code's identity to reach Copilot.

Google also has a pilot that shares AI Ultra plans with seven listed apps. modelgear is not one of them, and Google says to use only listed apps.

## Stage 1: helpers, starting with Antigravity

**Status, 2026-12-22: Antigravity is built.** Tested with real `agy` 1.5.21: a read-only task answered while its file write and command were refused, an editing task changed a file but its command was refused, and real Claude Code reported the tool server as connected. Not yet tried: a full task typed into Claude Code.

Found while building: Antigravity's `plan` mode is only an instruction to its model, so read-only runs use deny rules passed with `--settings` instead. `agy -p` defaults to `auto` mode, which edits files, so every run sets its mode. A refused command ends Antigravity's whole run without an answer, so stage-sized tasks failed until "Can run commands" was added (off by default, uses `--mode auto`; tested with a real `npm test`).

**What the user gets.** In Claude Code they type `/antigravity find out why the login test fails`, or Claude hands over a task itself. Antigravity does it on the user's own quota and the answer comes back into the conversation.

**How it works**
- `modelgear mcp`: a small server that Claude Code starts in the project folder. It offers one tool, `ask_helper(helper, task, can_edit)`.
- It runs the unmodified official tool, such as `agy -p "<task>" --output-format json`, and returns the answer, time and token count.
- `modelgear attach claude-code` adds the server and the command. `detach` removes both.
- Helpers live in one table, like the provider catalogue: name, command, how to ask, how to read the answer. Antigravity comes first, then `copilot -p` and `codex exec`.
- The Providers page gains **Helpers on this computer**: found or not installed, on or off, a link to install, and a test button.
- The Requests page lists helper tasks with their time and tokens. The task text is not saved.

**Rules the code must keep**
1. Never read, copy or store a helper's login. Sign-in happens only inside the company's own tool.
2. Read-only unless the user turns on editing. Never pass `--dangerously-skip-permissions`.
3. Pass the task as an argument or on standard input, never through a shell, so its text cannot run commands.
4. One task at a time per helper, a time limit, and a stop that ends the tool and everything it started.
5. Never use Antigravity to answer Claude Code's ordinary model requests. That is the banned "raw model proxy".

**Done when**
- A read-only task and an edit task both work from Claude Code on Windows.
- Not installed, not signed in, out of quota, too slow and cancelled each give a clear message.
- A task containing quotes, `&` and new lines arrives unchanged and runs nothing else.

**Check first:** whether `--mode plan` really prevents edits without a person present, and how long Claude Code waits for a tool.

## Stage 2: sign in with ChatGPT

This is the one large plan that can act as a real model inside Claude Code, in any group, with fallback.

**Sign-in**
- The Providers page gets **Continue with ChatGPT**. It opens the browser at OpenAI with PKCE and a random state. The reply comes to `http://127.0.0.1:<port>/auth/callback`, which modelgear already listens on.
- Registration is automatic: the first sign-in returns a client ID for that user. There is no secret to ship.
- Access lasts one hour. The refresh token lasts 30 days and is replaced at each use, so refreshing must happen once at a time and be saved before use.
- Tokens go in the system keychain. Windows limits each entry to about 2.5 KB, so long tokens must be split.

**Requests**
- A new `responses` format next to `anthropic` and `openai`, in its own file, translating both ways.
- OpenAI requires `store: false` and `stream: true`. It rejects fields such as `max_output_tokens` and `temperature`, and wants tools grouped in namespaces. When an agent asks for a complete reply, modelgear collects the stream.
- Reasoning has to be handed back on later turns. The existing in-memory notes can hold it.
- "Plan limit reached" rests the provider and moves to the next model in the group, as error 429 does today.
- The model list comes from the user's account, as plans differ.

**Done when**
- The translation tests pass, including streams split at every byte.
- A task with at least 10 tool calls completes in Claude Code on a real plan.
- An expired token refreshes in the middle of a conversation, and two requests at once refresh only once.
- Reaching the limit falls back to the next model.

**Open question:** OpenAI's pages describe open-source, locally hosted apps, which modelgear is, but do not mention routers. Building and testing it on your own account fits what is written. Ask OpenAI before promoting it.

## Stage 3: easier sign-in and plan keys

- **OpenRouter:** a Connect button instead of copying a key. It reuses stage 2's sign-in code.
- **Kimi Code and MiniMax:** two catalogue entries. Claude Code's own identity already passes through unchanged. The Playground must send its own name.
- **GLM:** only after Z.ai confirms that Claude Code through a local router counts as Claude Code.
- **Google and Microsoft cloud accounts** (Vertex AI and Azure): real single sign-on, meant for this, but billed by use. Add when a company asks.

## Not planned

Pooling or sharing accounts, rotating several logins to get around limits, reading other tools' saved logins, and any use of Claude Pro or Max logins.

## What it changes for users

- Each plan is labelled on its page: *model* or *helper*, whose quota it uses, and a link to that company's rules.
- Helpers and plans send code to those companies. The page says so before the first use.
- The README currently says "API keys only". It becomes: API keys, plus plans whose owner allows it.

## Order and why

1. **Antigravity helper.** It is what was asked for, the tool is already installed here, and it needs no sign-in code.
2. **ChatGPT sign-in.** The largest gain, and the largest piece of work.
3. **Copilot and Codex helpers.** Built; tested only against stand-in programs until someone runs them with the real ones.
4. **OpenRouter button, Kimi and MiniMax.**
