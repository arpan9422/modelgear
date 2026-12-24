# Everyday use

[Back to the README](../README.md)

## The password

- It protects the page, not the router: your agents keep using their local key, so they work while you are logged out.
- You stay signed in for 30 days in that browser, or until you press **Log out**. Changing the password signs out your other browsers.
- After 5 wrong tries, the page makes you wait: 30 seconds at first, up to 15 minutes.
- Forgot it? Run `uv run modelgear password` to choose a new one.

Nothing about it leaves your computer. Only a scrambled form is stored, which cannot be turned back into the password.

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

The page saves its changes to `~/.modelgear/config.yaml`, and keeps your last hand-written version next to it as `config.yaml.bak`. You can also edit the file yourself and restart. [examples](../examples) has a free setup to copy. Cost figures in `modelgear explain` still use Claude prices, whichever model answers.
