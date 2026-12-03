# Quality rubric

Quality here means "how well this model performs the work I am about to delegate", not "how famous it is" and not "how cheap it is". Benchmarks for the task class are the primary evidence, probes gate access and fill gaps, reputation comes last.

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

Quality is benchmark-first. Score each model out of 100, then map to a tier. Price and quota are **not** part of the score: they only decide eligibility and availability.

### Capability from benchmarks (50 points)

Use the benchmark that measures the work you will delegate, not a generic popularity chart.

| Points | Benchmark evidence |
| --- | --- |
| 50 | Top of the task class: SWE-bench Verified >= 70% (or equivalent top-quartile coding score); best-in-class long-context or general score |
| 40 | Strong: SWE-bench Verified 55-69%, LiveCodeBench / Terminal-Bench clearly above the field, or equivalent |
| 30 | Moderate: SWE-bench Verified 40-54%, or a solid but unremarkable task-class score |
| 20 | Weak: below 40%, or only an adjacent/general benchmark for a specialised task |
| 15 | No task-class benchmark: probes B and C pass, score is heuristic |
| 10 | No benchmark and B or C untested |
| 0 | Probe A fails, which means `excluded`, not a low tier |

A benchmark older than 12 months loses 5 capability points (floor 15): stale evidence is not a top score. A benchmark for a paid namesake does not transfer to a distilled, quantized or `:free` sibling; without a score for the exact variant, fall back to the probe rows.

### Full score

| Dimension | Points | How to award |
| --- | --- | --- |
| Capability | 50 | From the benchmark table above |
| Task fit | 20 | 20 = benchmark/evidence for this exact class (code, review, summarize, long-context); 10 = generalist; 0 = unknown |
| Reliability | 15 | 15 = clean probe run, no rate limits; 8 = passed after retry or one 429; 0 = intermittent or failed |
| Context | 10 | 10 = window comfortably above the largest input; 5 = fits but tight; 0 = too small |
| Speed | 5 | Time each probe. 5 = under 20 s; 3 = 20-60 s; 1 = 60-120 s; 0 = slower. If you did not measure, award 3 and say so |
| Quota | 0 | Not scored. Record `quota_risk` as an availability field: low / medium / high |

Tiers: **S** 85-100, **A** 70-84, **B** 55-69, **C** 40-54, **D** below 40. **excluded** if probe A fails, `tool_call` is false, pricing is unknown, the entry is a router alias, or the model is unreachable.

## Evidence quality

Strong evidence, best first:

1. A task-class benchmark for this exact model or free variant, with metric, date and source link. This is the primary quality input.
2. Your own probe results and recorded pass rate on real tasks. Probe A gates access; B and C supply capability evidence when no benchmark exists; `stats.pass_rate` measures reliability.
3. Provider metadata that constrains quality: parameter count, reasoning support, context window, tool calling. Use as a filter or tie-breaker.
4. Family track record, used only as a tie-breaker.
5. The model's name. This is the weakest signal and often misleading: free variants are frequently distilled, quantized, or served at lower precision than the paid model they are named after. A name is never evidence of a benchmark score.

Write evidence so a future session can audit it: `"SWE-bench Verified 71% (2026-11-20); tool+code probes pass"` is useful. `"good model"` is not, and neither is `"cheap"`: price is not quality.

If there is no web access or no benchmark exists, say so in the evidence field: `"heuristic: probes + metadata; no benchmark"` and cap capability at 15-20. Do not invent benchmark numbers, and do not copy a paid model's score onto its free variant.

## Ranking smells

- Cheap but unbenchmarked: it stays at the heuristic cap (15-20 capability points), never at S. Being free is not a quality argument.
- Benchmark belongs to the paid namesake: do not transfer it; score the free variant from its own benchmark or probes.
- Passes A but fails B twice: fine for search and summaries, exclude from code tasks even if the tier is high.
- First call returns 429 or 402: quota is exhausted right now. Cooldown, do not rank it as available.
- Answers in 2 seconds but ignores half the brief: probe C catches this; keep it for short mechanical tasks only.
- Huge context, weak reasoning: useful for "find the relevant lines in this 500k-token log", not for design decisions.
- Model ID contains `alpha`, `preview`, `experimental` or `deprecated`: still usable, but expect schema drift and outages; never make it the only worker for a critical chunk.

## Example tier list

```text
S  free/strong-coder        88  code, review      SWE-bench 71% (2026-11-20)   low quota
A  free/fast-generalist     76  summarize, search LMArena top-20 (2026-11)       medium quota
A  free/long-context        72  long-context      long-context suite 82% (2026-10) low quota
B  free/small-instruct      60  extract, rewrite  no benchmark, probes pass     low quota
C  free/tiny                44  classify only     probe B failed twice          high quota
X  paid/whatever             -  -                 excluded: not free            -
```

Tier letters are a summary. `order` in `tierlist.json` is the decision.
