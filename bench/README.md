# Benchmark

Four tests of whether modelgear is worth using. [REPORT.md](REPORT.md) has the results.

| Test | Question | Needs |
|---|---|---|
| `live` + `compare` | Does routing keep the answers right? | A Groq key (free), Docker |
| `replay` | What would it have saved on real sessions? | Your Claude Code sessions |
| `failures` | Does work go on when a provider breaks? | Nothing |
| `overhead` | How much delay does it add? | Nothing |

```sh
uv run python -m bench.grade            # check the tasks: every reference answer must pass
uv run python -m bench.live --cap 60    # at most 60 requests to each model, can be continued
uv run python -m bench.compare
uv run python -m bench.replay ~/.claude/projects/YOUR-PROJECT   # --until TIME leaves out later work
uv run python -m bench.failures
uv run python -m bench.overhead         # leave the computer alone while it runs
uv run python -m bench.charts           # draws the README's graphs from the stored results
```

**Fairness rules**

- Tasks were written and labelled small or hard before looking at where modelgear sends them.
- Both models answer every task, so each way of choosing is scored on the same answers.
- Hidden tests decide what is right. How an answer is laid out does not count.
- After a change to the marking, `uv run python -m bench.grade --stored` marks all stored answers again, for both models.
- Do not tune modelgear on these tasks. Once you do, their results mean nothing.

**Safety:** code written by a model runs only in a container without network, without access to your files, and with limits on time and memory. `replay` sends nothing anywhere and saves totals only.
