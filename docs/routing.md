# How modelgear chooses

[Back to the README](../README.md)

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

## Groups of models

There are always two groups, **heavy** and **light**. Add your own, such as one for coding. The models in a group can come from different providers.

- **First one, then backups:** the first model answers, and the next one takes over if it fails. A failing model is left alone for a while, then tried again.
- **New chats take turns:** each new conversation gets the next model and stays on it, which keeps its prompt cache.

If every model in a group fails, heavy answers.

## Task groups

Name a subject, give a few example messages, and choose a group of models. New messages with a similar meaning follow them.

In our small test, with English examples on topics that played no part in the setup, about 7 in 10 matching messages were caught and no unrelated ones. A missed message is routed as usual. If one goes to the wrong place, the Tasks page can add it as an example. Languages with their own letters, such as Hindi, are recognised by those letters, not by meaning.

## Learning from your corrections

When a task went to the wrong group, say so: type `/heavy` or `/light` in Claude Code, or use **Should have gone heavy** on the Requests page. From then on, new tasks that mean nearly the same go there too. The reason says "like one you moved to heavy on 22 Dec".

Only the classifier's numbers for the task are kept, never its words, and nothing leaves your computer. The Tasks page lists your corrections, and **Forget** removes one. A correction to light never sends a task that looks hard to undo to light.

## How well does it judge?

On 200 prompts it never saw in training, 100 hard and 100 small:

| | Hard tasks wrongly sent light | Small tasks sent light |
|---|---|---|
| Trained classifier | 1% (true rate probably 0% to 5%) | 72% |
| Simple word rules | 3% | 51% |

Read these with care: an AI model wrote and labelled the prompts, and real ones are messier. On 66 real tasks from long sessions, it called only 3 small ([benchmark](../bench/REPORT.md)). The model knows English only, so prompts in other scripts go to heavy unless you add a task group for them. [training](../training) has the data, the labelling guide and the scripts.

The first start downloads a 35 MB language model ([bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5), MIT) from Hugging Face. Simple word rules stand in until it is ready. To always use those instead, set `classifier: words` under `routing` in the config.

## Prompt caching

Coding agents send the whole conversation again on every turn. Providers that cache prompts process the part they have seen before faster, and many bill it for less: Groq charges half price for cached input. The model still reads everything, so nothing is left out and answers are not reused. modelgear never shortens, summarises or reuses replies; it only helps the provider's cache hit:

- **Each turn starts exactly like the last one.** Earlier messages are passed on unchanged, and requests translated for OpenAI-style providers start the same way every turn.
- **A conversation stays on the model that last answered it,** for an hour after its last turn, even if a model listed above it is available again. It moves only if that model fails.
- **Providers are told which conversation a request belongs to,** where they use that to keep it on the server that holds its cache: OpenRouter, by an `x-session-id`, and OpenAI, by `prompt_cache_key`. Both get a random-looking value that stays the same through the conversation and says nothing about it.
- **Claude's cache is kept alive while you pause.** With an API key, Claude forgets a chat after five minutes, and storing it again costs 25 times more than reading it on current Opus models. While you read or think, modelgear repeats the main conversation's last request every four and a half minutes without asking for an answer, for up to 30 minutes. It does this only on Anthropic's own API and for chats of 20,000 tokens or more. Each time is billed as a cache read, about 5 cents at 250,000 tokens, and is listed on the Requests page. If you end a chat without coming back, up to 6 of these are wasted. The last request is held in memory for this and never saved. Turn it off on the Overview page, or set `keep_warm: 0` under `routing`.
- **You can see it work.** The Overview shows the share of each model's input that came from cache, as do the Requests page and the terminal. When a conversation's cache was not used though it should have been, the reason says why: it moved to another model, an earlier message changed, or the turn came more than 5 minutes after the last one.

```
17:53:33 #3 main -> heavy: openrouter/nvidia/nemotron-3.5-lightning:free  ok in 2.8 s
         tokens: 4,025 in (52% from cache), 107 out (104 thinking), free
         why: same task; kept on nvidia/nemotron-3.5-lightning:free to reuse its cache
```

Providers cache only prompts above a minimum size, often about 1,000 tokens, and do not promise a hit every time.

## Images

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
