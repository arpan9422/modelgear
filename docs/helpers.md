# Helpers and project memory

[Back to the README](../README.md)

## Hand a task to Antigravity, Codex or Copilot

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

## Codex and Copilot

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

[docs/plan-subscriptions.md](plan-subscriptions.md) covers which other subscriptions may be used, and how.

## Project memory

Agents forget everything between sessions. modelgear's tool server gives Claude Code, and any agent that can use MCP, three tools for short notes about the project: `recall` reads them, `remember` saves one fact, and `forget` deletes one. Agents are told to read notes before starting and to save only what a later session would need and could not quickly see in the files: a decision and why, a convention, where something lives, a command that works. You can also just say "remember that the tests need Docker".

- **Shared by every agent.** Notes belong to the project (the top of its git folder) and Antigravity, Codex and Copilot get the ones that match their task.
- **Yours to see and change.** The Memory page lists every note, which agent saved it and when, and lets you edit or delete it.
- **Facts, not orders.** Notes are given to agents as information to check against the files, never as instructions.
- **No secrets.** A note that looks like it holds a key, token or password is refused.
- **On this computer.** Notes are kept in modelgear's database and cost nothing: there is no model call to save or find them.

`modelgear attach claude-code` adds the tool server even when no helper is installed.
