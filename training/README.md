# Training the task classifier

modelgear asks one question about each new task: **would a small, cheap model get this right?** If yes, the task is *light*. If no, or if we cannot tell, it is *heavy*.

## How to label

Judge the work, not the words. "Explain" can be hard and "design" can be trivial.

**Light** needs all of these:
- One obvious step, or a few mechanical ones.
- The request says what to do, or the answer is well-known or sits in one place.
- A mistake would be easy to notice and cheap to undo.

**Heavy** if any of these is true:
- The cause is unknown and has to be found.
- There are choices to weigh: design, planning, trade-offs, advice with consequences.
- It changes behaviour in several places, or adds a feature with more than one part.
- It touches security, money, concurrency, migrations or deleting data, beyond simply reading about them.
- It needs a chain of reasoning, such as a proof, a complexity argument or tracing a bug through several files.
- It is too vague to know which of these it is.

Mixed requests take the label of their hardest part: "run the tests and fix what breaks" is heavy.

## Files

| File | What it is |
|---|---|
| `train.txt` | 564 prompts used for training |
| `heldout.txt` | 200 prompts used only to measure the result, written first and on different subjects |
| `train.py` | Embeds the prompts, trains, picks the threshold and writes `src/modelgear/classifier.json` |
| `evaluate.py` | Measures the shipped classifier on `heldout.txt` |
| `tasks.py` | Checks how similar a message must be to match a user's task group |

Each `[category tier]` line labels the prompts under it. A literal `\n` stands for a new line.

```sh
uv run python training/train.py
uv run python training/evaluate.py
```

The threshold comes from the training prompts alone. Do not tune anything on `heldout.txt`: once you do, its numbers mean nothing.

## Limits

All 764 prompts were written and labelled by an AI model (Claude) following this guide, not collected from real users. Real prompts are messier, so expect real accuracy to be lower than the measured one. They are in English only. No outputs from Arch-Router or other routers were used.
