# Harness recipes

The harness decides which models exist and how a worker is launched. Never trust a model ID that the harness does not list: a pricing site can show a model that this machine has no key or endpoint for.

Permission rule: the worker runs under the user's normal approval flow. Do not use auto-approve, bypass or permission-skipping flags to make delegation smoother. If a probe needs a narrow scope, configure a dedicated agent with that scope and let the user review it.

## OpenCode (first-class)

```sh
opencode models                      # every runnable provider/model id
opencode models | grep -i free       # quick look, not a classification
```

The `models` tool returns the same catalogue with pricing, context and status, and is preferable when available because it needs no shell parsing.

Launch a worker with a specific model through the subagent tool:

```text
subagent(agent="general", model="provider/model", prompt="<self-contained brief>")
```

- Use `general` for chunks that edit files or run commands; use `explore` for read-only search and summarization.
- Several independent subagent calls in one turn run in parallel.
- The child has no memory of this conversation. Everything it needs must be in the prompt.
- Variants use `provider/model#variant`, exactly as `opencode models` prints them.
- CLI fallback: `opencode run -m provider/model "<brief>" --agent general`. Keep normal permission prompts on; `--format json` helps when a script consumes the result.
- Never add an auto-approval, sandbox-bypass or permission-skipping flag. A delegated worker gets a narrow task, not a blank cheque. If a task needs fewer prompts, define a dedicated agent whose permissions are limited to the probe or work directory, and show that config to the user.
- If the subagent tool is not available because you are already a subagent, the CLI is the probe path: `opencode run -m provider/model "<probe>" --agent general` from the project root. When the nested session cannot ask for approval, use a permission-limited agent config scoped to `.free-outsourcing/probe/`, or ask the user to run the probe. Verify the result with `cat -A` afterwards instead of trusting the reply.
- Custom providers, including Ollama and LM Studio, are configured in `~/.config/opencode/opencode.json(c)` or the project config. If `baseURL` points at localhost, tokens are free; `discover_models.py` detects this.

## Claude Code

```sh
claude --help
claude -p "<brief>" --model <alias-or-id>
```

- The `Task` tool accepts model aliases (`sonnet`, `opus`, `haiku`) rather than arbitrary IDs. Arbitrary free models work only when a gateway or router (for example a local Anthropic-compatible proxy) maps those aliases onto them.
- Without a router, Claude Code has no free models. Say that, do not pretend the aliases are free.
- With a router, inventory the router's config, not Claude's defaults; the alias-to-model map is the real catalogue.
- Skills live in `.claude/skills/<name>/SKILL.md` and `~/.claude/skills/`.

## Codex CLI

```sh
codex exec --help
codex exec -m <model> "<brief>"
```

- Provider and model definitions live in `~/.codex/config.toml` under `model_providers`. Models from an OpenAI-compatible provider appear there.
- Confirm the flag names with `codex exec --help` on the installed version before scripting them; they change between releases.
- Same rule as everywhere: only IDs the CLI lists are usable.

## Cursor, Windsurf and GUI editors

These generally expose model choice per chat, not a headless worker API. If there is no CLI or API that accepts a model ID, there is nothing to outsource to. Tell the user the harness cannot do it rather than faking a delegation.

## Generic OpenAI-compatible endpoints

Useful for Ollama, LM Studio, llama.cpp, vLLM and hosted free tiers.

```sh
# list what the endpoint serves
curl -s http://localhost:11434/v1/models

# one text-only job
curl -s http://localhost:11434/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"<id>","messages":[{"role":"user","content":"<brief>"}]}'
```

- Local hosts (`localhost`, `127.0.0.1`, `::1`) are free: no per-token billing. They are also the right place for sensitive input.
- A hosted endpoint is only free if its pricing says zero or the user confirms a free quota. A missing price is not free.
- Do not use raw HTTP for file edits unless you implement the whole tool loop yourself; prefer a harness that gives the worker tools and permission boundaries.
- Read keys from environment variables. Never paste a key into a prompt, a brief, or a committed file.

## Building the inventory manually

If the harness has no machine-readable list, collect IDs from its config or `/v1/models` endpoint, write one `provider/model` per line, and run:

```sh
python3 scripts/discover_models.py --from-file model-ids.txt --harness generic
```

The script still joins models.dev pricing and metadata, but it cannot know what the harness will accept. That check is yours: open a session with the model, or send one probe, before ranking it.
