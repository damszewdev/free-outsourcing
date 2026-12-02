# free-outsourcing

[![skills.sh](https://skills.sh/b/damszewdev/free-outsourcing)](https://skills.sh/damszewdev/free-outsourcing)

An agent skill that turns your paid model into an orchestrator and puts the free models in your harness to work. It inventories what the harness can actually run, separates genuinely free models from paid ones, probes their quality, publishes an ordered tier list, and outsources chunks of work best-first with verification.

> Your paid model plans. Free models type.

## Why

Most harnesses already have free models connected: local Ollama or LM Studio, zero-price endpoints, `:free` variants, free tiers. They sit unused while the expensive model writes boilerplate and summarizes files. This skill makes the free pool explicit and usable, without letting a weak model silently ruin the result.

## Install

```sh
npx skills add damszewdev/free-outsourcing
```

Works with OpenCode out of the box; the recipes cover Claude Code, Codex CLI and generic OpenAI-compatible endpoints. Or copy `skills/free-outsourcing/` into your agent's skills directory.

## Use

Ask in plain language:

- "Which models connected to this harness are free, and how good are they?"
- "Make a tier list of my free models and offload the test writing to them."
- "Save tokens: let the free models do the summaries and search."

The skill then produces, in the project:

| File | What it is |
| --- | --- |
| `.free-outsourcing/models.json` | Every runnable model, with free/paid classification and evidence |
| `.free-outsourcing/tierlist.json` | Tiers plus the flat `order` used for delegation |
| `.free-outsourcing/TIERLIST.md` | The same ranking for humans |
| `.free-outsourcing/runs.jsonl` | Append-only log of outsourced runs |

Example:

```text
S  opencode/deepseek-v4.1-flash-free    code, review      free 0/0    probes pass
A  opencode/big-pickle                  summarize, search free 0/0    probes pass
B  openrouter/google/gemma-4-31b:free   extract, rewrite  :free       quota-limited
X  groq/allam-2-7b                      -                 excluded    no tool calling
```

## How it works

1. **Inventory.** `scripts/discover_models.py` reads the harness catalogue (`opencode models`, or a list you supply), joins it with models.dev pricing and capabilities, detects local endpoints, and classifies each model. Missing pricing is reported as unknown, never as free.
2. **Quality.** Each candidate passes three probe tasks through the harness: a tool loop, a code fix verified by assertions, and a strict JSON contract. Benchmarks are used only as supporting evidence, with a source and a date.
3. **Tier list.** Scores map to S/A/B/C/D, with task-fit tags and quota risk. The flattened `order` is the delegation contract.
4. **Outsource.** The main model splits off verifiable chunks, writes self-contained briefs, dispatches to the best available free model, runs the acceptance checks itself, retries once, then moves down the list. `scripts/record_run.py` tracks pass rates, benches rate-limited models, and flags repeat offenders.

The main model keeps planning, ambiguous decisions, security review and final integration. Free output is a draft, not authority.

## Requirements

- Python 3.9+ for the two scripts (stdlib only).
- Network access to `models.dev` for pricing metadata; results are cached for a week and degrade gracefully offline.
- A harness that can launch a worker with a chosen model. If it cannot, the skill says so instead of faking it.

## Safety

Free endpoints are external services. The skill forbids sending credentials, `.env` contents, private keys or customer data to them, and keeps destructive operations with the main model. Local endpoints are preferred for sensitive material. Free quotas are shared and rate-limited, so probes are cached and cooldowns are respected.

## Repository layout

```text
skills/free-outsourcing/
├── SKILL.md
├── scripts/
│   ├── discover_models.py
│   └── record_run.py
└── references/
    ├── harness-recipes.md
    └── quality-rubric.md
```

## License

MIT
