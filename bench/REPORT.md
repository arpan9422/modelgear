# Is modelgear worth using?

Measured on 23 and 24 December 2026, on one Windows laptop. [README.md](README.md) says how to repeat it.

| Reason to use it | Verdict | Evidence |
|---|---|---|
| Work goes on when a provider fails | **Yes** | 200 of 200 requests answered with the main provider down; without modelgear, 0 |
| Free allowances add up | **Yes** | 200 of 200 answered when the main one ended after 100; without modelgear, 99 |
| It costs no noticeable time | **Yes**, for one agent | About 25 ms on a new task, 63 ms on a very long chat |
| Hard tasks stay on the strong model | **Yes** | 13 of 13 here, 99 of 100 in the classifier's own test |
| **It saves money** | **Yes, on long sessions with pauses** | 21% on 66 real tasks, calculated. Routing alone: 2% |
| Answers stay as good | **Not shown** | 59% right against 65%. Too few tasks to be sure either way |

**In short:** modelgear is a good safety net, and it now cuts the bill of long Claude sessions by about a fifth. Nearly all of that comes from keeping Claude's prompt cache alive, not from choosing models.

**Correction:** the first version of this report said 1%. It assumed a prompt cache that lasts an hour, which is what a Claude subscription gets. With an API key, which modelgear needs, Claude Code asks for [five minutes](https://code.claude.com/docs/en/prompt-caching). That made the starting bill too low and hid the largest cost.

## 1. Cost on real work

Two real Claude Code sessions on this project, 66 tasks and 852 model calls over two weeks, replayed through the real router. Heavy is Claude Opus, light is Claude Haiku 5.5, at API list prices, with the five-minute cache of an API key.

| | Cost | Saved |
|---|---|---|
| Without modelgear | $128.40 | |
| **modelgear** | **$101.41** | **21.0%** |
| Only keeping the cache alive | $101.26 | 21.1% |
| Only routing | $125.78 | 2.0% |
| An hour-long cache instead (`CLAUDE_CODE_PROMPT_CACHE_TTL=1h`) | $112.07 | 12.7% |

### Keeping the cache alive

Claude forgets a chat five minutes after its last request. The next message then stores all of it again, at 25 times the price of reading it on Opus. That happened 34 times here and cost $43.71, **a third of the bill**. In 26 of the 34 cases the pause was under half an hour.

While the agent is quiet, modelgear now repeats the last request with `max_tokens: 0` every four and a half minutes, for up to 30 minutes. Anthropic [documents this](https://platform.claude.com/docs/en/build-with-claude/prompt-caching): it writes no answer and is billed as a cache read. Here that took 109 extra requests costing $5.40, which is included above. The same model gives the same answers, so quality is not at stake.

| Kept alive for | 10 min | 20 min | **30 min** | 60 min | 120 min |
|---|---|---|---|---|---|
| Saved | 18.6% | 21.9% | **21.1%** | 19.6% | 15.6% |

30 minutes was not the best value here. It is a round number in a flat range, chosen so as not to fit one person's habits.

**It can also cost money.** The longer session saved 22%. The short one, 28 calls without long pauses, cost 9% more ($2.85 against $2.61), because modelgear cannot know that nobody is coming back. That costs up to 6 requests at the end of each chat, about 30 cents for a chat of 250,000 tokens.

### Why routing saves so little here

1. **Moving a long chat is expensive.** Half of the calls carried over 250,000 tokens. A light model has to take all of that in anew, and Haiku charges 5 times more above 100,000 tokens.
2. **The classifier rarely says "small" on real prompts.** It did so for 3 of 66 tasks, against 72% of the small prompts in its own test. Of the 38 tasks done in 5 calls or fewer, it caught 1.
3. **Better judging of short tasks would not help here.** With the cache kept alive, sending every task of up to 5 calls to light would cost $107.67, more than leaving them. Sending every task of up to 20 calls would cost $76.78, 40% less, but no router can know that beforehand, and it assumes Haiku does them as well.

What one task saves by moving to light in the middle of a chat, and then going back:

| Chat so far | 1 call | 3 calls | 5 calls | 10 calls | 20 calls |
|---|---|---|---|---|---|
| 10,000 tokens | 40% | 55% | 58% | 61% | 64% |
| 50,000 | 39% | 61% | 65% | 69% | 71% |
| 100,000 | 38% | 55% | 58% | 60% | 62% |
| 200,000 | costs 2.5x | costs 3% more | 26% | 47% | 57% |
| 300,000 | costs 2.7x | costs 8% more | 23% | 46% | 58% |

Routing pays in short chats. These sessions were long ones.

### What was tried and dropped

- **Compacting earlier.** Compacted chats here still held about 150,000 tokens, so compacting at 250,000 or 300,000 saved 2 to 3% at best, and cost more once files had to be read again. Worked out separately; not part of `bench.replay`.
- **Moving git tasks to light.** It made the bill larger: $106.03.

### What only you can decide

- **Sonnet 5.6 in place of Opus** would have cost $53.46 with the cache kept alive, 58% less, if it needed the same calls. Whether its work is good enough for you was not measured.
- **A new chat for each task** would have cost about $73 to $75, some 42% less. That is the most it could save: it leaves out files a new chat would have to read again. Keeping caches alive does not help there.

## 2. Are the answers still right?

27 tasks, 14 small and 13 hard, each asked twice of both models on Groq. Hidden tests marked the answers.

| Way of choosing | Right | Small tasks | Hard tasks | Cost saved | Sent light |
|---|---|---|---|---|---|
| Always heavy (gpt-oss-120b) | 65% | 100% | 27% | | 0% |
| Always light (gpt-oss-20b) | 56% | 86% | 23% | 57% | 100% |
| **modelgear** | **59%** | **89%** | **27%** | **3%** | **33%** |
| Word rules | 63% | 96% | 27% | 5% | 22% |
| Coin toss, as many light as modelgear | 62% | | | 19% | 33% |
| Perfect hindsight | 67% | 100% | 31% | 52% | 85% |
| Light first, then heavy if the tests fail | 68% | 100% | | costs 24% more | all, 44% twice |

- **modelgear did not beat a coin toss or the simple word rules here.** The gaps are small enough to be chance: its difference from always heavy lies between -15 and 0 points.
- **It judged difficulty well, but difficulty was the wrong question.** No hard task went light. But on 12 of the 13 hard tasks heavy did no better than light, mostly because both failed. There, heavy cost more and gained nothing.
- **Small tasks were 7% of the tokens written**, so moving them saves almost nothing. The same thing showed up in the real sessions.

## 3. When a provider breaks

200 requests each. "Direct" tries 3 times, as the official SDKs do. modelgear has one backup provider.

| What goes wrong | Direct | modelgear |
|---|---|---|
| Nothing | 200 | 200 |
| 3 in 10 requests refused | 194 | 200 |
| Fails for a while | 168 | 200 |
| Down the whole time | 0 | 200 |
| Free allowance ends after 100 | 99 | 200 |
| Key stops working | 0 | 200 |
| 1 in 10 replies cut off halfway | 174 | 174 |

It cannot rescue a reply that breaks off halfway, because the agent has already seen part of it.

## 4. Added delay

| Size of the chat | New task | Same task |
|---|---|---|
| 1,000 tokens | 25 ms | 11 ms |
| 10,000 | 26 ms | 15 ms |
| 50,000 | 34 ms | 23 ms |
| 200,000 | 63 ms | 60 ms |

With 8 requests at the same moment, a typical one took 0.25 s and the slowest 1 in 20 took 0.6 s, because requests are judged one after another.

## Problems found in modelgear

| Problem | Now |
|---|---|
| Claude's cache ran out during short pauses | Fixed: kept alive for 30 minutes |
| No price for Claude Opus 5.6 and Sonnet 5.6, so their tasks never moved to light | Fixed |
| A needless search took two thirds of the deciding time on long chats | Fixed: 132 ms became 63 ms at 200,000 tokens |
| The README's 72% for small tasks does not hold for real prompts | Open. It matters most to people with short chats |
| Your own task groups skip the switch guard, which can cost money in long chats | Open. It is how task groups are meant to work |

## How far to trust this

- **The 21% is calculated, not billed.** Sizes and times of the calls are real; the cache and its prices are simulated. With an hour-long cache the same simulation gives $112.07, against $107.69 for what the calls really used, so it is 4% high.
- **Keeping the cache alive has not been tried on the real Claude API**, for lack of credits. It was tested against a stand-in. If Claude refuses such a request, modelgear stops sending them to that model.
- **One person, one project, two sessions.** People who pause less, or keep chats short, save less from the cache and more from routing.
- **The answers come from small open models, the costs from Claude prices.** How Opus and Haiku compare on these tasks was not measured, for lack of Claude credits.
- **Few tasks.** Differences of under about 15 points in section 2 may be chance.
- **One try, no tools.** Real agents run tests and correct themselves, so both models would do better, above all on hard tasks.
- **An AI model wrote the tasks and the tests.** Each has a reference answer that passes. One task was left out for both models, because its question had two good answers.
- **Changed after seeing answers, the same way for both models:** more layouts are accepted, one demand the task never made was removed, and four timing tests are now run three times.
- **Five of the light model's replies were lost** when the file was overwritten. Their marks come from the run's log. All five were hard tasks that modelgear sends to heavy, so its own result is not affected.
