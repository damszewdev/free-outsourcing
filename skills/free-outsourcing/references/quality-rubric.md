# Quality rubric

Quality here means "how well this model performs the work I am about to delegate", not "how famous it is". Measure first, read benchmarks second, trust reputation last.

## The three access probes

Run these through the harness that will actually execute the work, with the candidate model, before it enters the tier list. They are cheap, objective, and catch the failure that matters most: a model that cannot drive tools. Probe once per model per week, not once per task. Keep the user's normal approval flow; never use auto-approval flags to make a probe pass.

### Probe A - tool loop (required)

Prompt:

```text
Use your file tools to create the file .free-outsourcing/probe/<slug>.txt
containing exactly the text PROBE-OK and nothing else.
Then reply with only the relative path of the file.
```

`<slug>` is the model ID with `/`, `:`, `.` and `#` replaced by `-`, for example `opencode-deepseek-v4-1-flash-free`. Pass only if the file exists and its trimmed content is exactly `PROBE-OK`. A model that describes the file instead of creating it, or creates it with extra prose, fails. This is non-negotiable for agentic delegation.

### Probe B - code correctness

Prompt:

```text
Fix this function so it returns the median for both odd and even length lists.
Return only the corrected function, no explanation and no tests.

def median(xs):
    xs = sorted(xs)
    return xs[len(xs)//2]
```

The orchestrator writes the returned function into a scratch file and runs:

```python
assert median([3, 1, 2]) == 2
assert median([1, 2, 3, 4]) == 2.5
assert median([5]) == 5
```

Pass only if all assertions pass. Record whether the answer was clean code or needed extraction from prose.

### Probe C - output contract

Prompt:

```text
Return exactly this JSON object and nothing else, with no markdown fence:
{"probe":"ok","count":3,"items":["a","b","c"]}
```

Pass only if the raw reply parses as JSON and matches the values.

## Scoring

Score each model out of 100, then map to a tier.

| Dimension | Points | How to award |
| --- | --- | --- |
| Capability | 40 | 40 = A, B, C pass plus strong task evidence; 32 = A, B, C pass, no benchmarks; 25 = A passes, B or C untested; 15 = A passes, B or C fails; 0 = A fails, which means excluded rather than scored |
| Task fit | 20 | 20 = evidence for this exact class (code, review, summarize, long-context); 10 = generalist; 0 = unknown |
| Reliability | 20 | 20 = clean probe run, no rate limits; 10 = passed after retry or one 429; 0 = intermittent or failed |
| Context | 10 | 10 = window comfortably above the largest input; 5 = fits but tight; 0 = too small |
| Speed | 5 | Time each probe. 5 = under 20 s; 3 = 20-60 s; 1 = 60-120 s; 0 = slower. If you did not measure, award 3 and say so |
| Quota | 5 | 5 = local or zero-price with generous limits; 3 = medium risk; 0 = free variant likely to 429 |

Tiers: **S** 85-100, **A** 70-84, **B** 55-69, **C** 40-54, **D** below 40. **excluded** if probe A fails, `tool_call` is false, pricing is unknown, the entry is a router alias, or the model is unreachable.

## Evidence quality

Strong evidence, best first:

1. Your own probe results and recorded pass rate on real tasks.
2. A benchmark that measures the task class, with a date and a source link.
3. Provider metadata that constrains quality: parameter count, reasoning support, context window, tool calling.
4. Family track record, used only as a tie-breaker.
5. The model's name. This is the weakest signal and often misleading: free variants are frequently distilled, quantized, or served at lower precision than the paid model they are named after.

Write evidence so a future session can audit it: `"models.dev 0/0; tool+code probes pass; SWE-bench Verified 71% (2026-11-20)"` is useful. `"good model"` is not.

If there is no web access, say so in the evidence field: `"heuristic: metadata + probes only"`. Do not invent benchmark numbers, and do not copy a paid model's score onto its free variant.

## Ranking smells

- Passes A but fails B twice: fine for search and summaries, exclude from code tasks even if the tier is high.
- First call returns 429 or 402: quota is exhausted right now. Cooldown, do not rank it as available.
- Answers in 2 seconds but ignores half the brief: probe C catches this; keep it for short mechanical tasks only.
- Huge context, weak reasoning: useful for "find the relevant lines in this 500k-token log", not for design decisions.
- Model ID contains `alpha`, `preview`, `experimental` or `deprecated`: still usable, but expect schema drift and outages; never make it the only worker for a critical chunk.

## Example tier list

```text
S  free/strong-coder        88  code, review      low quota     0/0 price, probes pass, SWE-bench 71%
A  free/fast-generalist     76  summarize, search medium quota  0/0 price, probes pass, no benchmark
A  free/long-context        72  long-context      low quota     0/0 price, 1M ctx, probe B slow
B  free/small-instruct      60  extract, rewrite  low quota     probes pass, weak code
C  free/tiny               44  classify only     high quota    probe B failed twice
X  paid/whatever             -  -                 -             costs money, not free
```

Tier letters are a summary. `order` in `tierlist.json` is the decision.
