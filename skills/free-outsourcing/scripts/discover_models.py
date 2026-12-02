#!/usr/bin/env python3
"""Inventory the models this harness can actually run, and classify which are free.

The point is evidence, not vibes: a model is only marked free when its price is
known to be zero (or it runs on a local endpoint). Missing pricing is reported as
unknown, because "no price listed" is not the same as "free".

Usage:
    python3 discover_models.py                  # auto-detect harness, write .free-outsourcing/models.json
    python3 discover_models.py --from-file ids.txt
    python3 discover_models.py --models a/b,c/d --harness generic
    python3 discover_models.py --refresh        # ignore caches and re-fetch pricing
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

MODELS_DEV_URL = "https://models.dev/api.json"
PRICING_TTL = 7 * 24 * 3600
LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"}
ROUTER_IDS = {"free", "auto", "fusion", "pareto-code"}
FREE_TIER_PROVIDERS = {
    "google": "Google AI Studio free tier",
    "groq": "Groq free tier",
    "cerebras": "Cerebras free tier",
    "mistral": "Mistral free tier",
    "github": "GitHub Models free tier",
    "nvidia": "NVIDIA NIM free credits",
}
MODEL_ID_RE = re.compile(r"^([a-z0-9][a-z0-9._-]*)/(\S+)$")


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "free-outsourcing"


def which(cmd):
    return shutil.which(cmd)


def run(cmd, timeout=180):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def load_jsonc(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return {}
    out, i, in_string, quote = [], 0, False, ""
    while i < len(text):
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                in_string = False
            i += 1
            continue
        if ch in "\"'":
            in_string, quote = True, ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = len(text) if end == -1 else end + 2
            continue
        out.append(ch)
        i += 1
    cleaned = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return {}


def opencode_config_paths():
    paths = [
        Path.home() / ".config" / "opencode" / "opencode.jsonc",
        Path.home() / ".config" / "opencode" / "opencode.json",
        Path.cwd() / "opencode.jsonc",
        Path.cwd() / "opencode.json",
        Path.cwd() / ".opencode" / "opencode.jsonc",
        Path.cwd() / ".opencode" / "opencode.json",
    ]
    return [p for p in paths if p.exists()]


def local_providers_from_config():
    """Provider ids whose endpoint is on this machine, so tokens cost nothing."""
    local = {}
    for path in opencode_config_paths():
        cfg = load_jsonc(path)
        for pid, pcfg in (cfg.get("provider") or {}).items():
            opts = (pcfg or {}).get("options") or {}
            base = str(opts.get("baseURL") or opts.get("baseUrl") or "")
            host = re.sub(r"^[a-z]+://", "", base).split("/")[0].split(":")[0].lower()
            if host in LOCAL_HOSTS or pid.lower() in {"ollama", "lmstudio", "llamacpp", "llama.cpp", "vllm"}:
                local[pid] = base or "local"
    return local


def detect_harness():
    if which("opencode"):
        return "opencode"
    if which("claude"):
        return "claude"
    if which("codex"):
        return "codex"
    return "generic"


def opencode_model_ids():
    code, out, err = run(["opencode", "models"])
    if code != 0:
        raise RuntimeError(f"'opencode models' failed: {err.strip() or out.strip()}")
    ids = []
    for line in out.splitlines():
        line = line.strip()
        if not line or " " in line:
            continue
        if MODEL_ID_RE.match(line):
            ids.append(line)
    return ids


def read_ids_file(path):
    ids = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and MODEL_ID_RE.match(line):
            ids.append(line)
    return ids


def fetch_pricing(refresh=False):
    cached = cache_dir() / "models-dev.json"
    fresh = cached.exists() and (time.time() - cached.stat().st_mtime) < PRICING_TTL
    if fresh and not refresh:
        try:
            return json.loads(cached.read_text(encoding="utf-8")), "cache"
        except (OSError, json.JSONDecodeError):
            pass
    try:
        req = urllib.request.Request(MODELS_DEV_URL, headers={"User-Agent": "free-outsourcing-skill"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read()
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(raw)
        return json.loads(raw), "network"
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        if cached.exists():
            try:
                return json.loads(cached.read_text(encoding="utf-8")), "stale-cache"
            except (OSError, json.JSONDecodeError):
                pass
    return {}, "unavailable"


def is_router(model_id, name):
    """A meta-entry that forwards to other models, so its quality is unknowable."""
    tail = model_id.split("/")[-1].split(":")[0].lower()
    return tail in ROUTER_IDS or "router" in (name or "").lower()


def model_meta(pricing, provider, model_id):
    prov = pricing.get(provider) or {}
    for key in (model_id, model_id.split(":")[0]):
        meta = (prov.get("models") or {}).get(key)
        if meta:
            return meta
    return None


def classify(provider, model_id, meta, local_providers):
    """Return free / free_kind / quota_risk / evidence for one model."""
    evidence = []
    free = None
    kind = "unknown"
    quota = "unknown"

    if provider in local_providers:
        free, kind, quota = True, "local", "low"
        evidence.append(f"local endpoint: {local_providers[provider]}")

    if meta is None:
        evidence.append("no entry in models.dev; pricing unknown")
        return free, kind, quota, evidence

    cost = meta.get("cost") or {}
    pin, pout = cost.get("input"), cost.get("output")
    if pin is None or pout is None:
        evidence.append("models.dev entry has no token pricing; treat as unknown, verify with provider")
        return free, kind, quota, evidence

    if pin == 0 and pout == 0:
        free = True
        if provider in local_providers:
            kind = kind or "local"
        elif model_id.endswith(":free") or ":free" in model_id:
            kind, quota = "free_variant", "high"
        else:
            kind, quota = "zero_price", "medium"
        evidence.append(f"models.dev price 0/0 USD per Mtok (checked {datetime.now(timezone.utc):%Y-%m-%d})")
    else:
        free, kind, quota = False, "paid", "n/a"
        evidence.append(f"models.dev price {pin}/{pout} USD per Mtok")

    return free, kind, quota, evidence


def fmt_int(value):
    return "?" if value is None else str(value)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from-file", help="file with one provider/model id per line")
    ap.add_argument("--models", help="comma-separated provider/model ids")
    ap.add_argument("--harness", default="auto", choices=["auto", "opencode", "claude", "codex", "generic"])
    ap.add_argument("--out", default=".free-outsourcing", help="output directory (default: .free-outsourcing)")
    ap.add_argument("--refresh", action="store_true", help="re-fetch models.dev pricing")
    ap.add_argument("--print-json", action="store_true", help="print the full JSON instead of a table")
    args = ap.parse_args()

    harness = detect_harness() if args.harness == "auto" else args.harness
    ids, source = [], None
    errors = []

    if args.models:
        ids, source = [x.strip() for x in args.models.split(",") if x.strip()], "--models"
    elif args.from_file:
        ids, source = read_ids_file(args.from_file), args.from_file
    elif harness == "opencode":
        try:
            ids, source = opencode_model_ids(), "opencode models"
        except RuntimeError as exc:
            errors.append(str(exc))
    else:
        errors.append(
            f"harness '{harness}' does not expose a machine-readable model list here. "
            "Enumerate models per references/harness-recipes.md and rerun with --from-file."
        )

    ids = sorted(set(ids))
    pricing, pricing_source = fetch_pricing(args.refresh)
    local_providers = local_providers_from_config()
    if not ids:
        print("\n".join(errors) or "No models found.", file=sys.stderr)
        return 2

    models = []
    for full_id in ids:
        provider, _, model_id = full_id.partition("/")
        meta = model_meta(pricing, provider, model_id)
        free, kind, quota, evidence = classify(provider, model_id, meta, local_providers)
        limit = (meta or {}).get("limit") or {}
        models.append(
            {
                "id": full_id,
                "provider": provider,
                "model": model_id,
                "name": (meta or {}).get("name") or model_id,
                "router": is_router(model_id, (meta or {}).get("name")),
                "free": free,
                "free_kind": kind,
                "quota_risk": quota,
                "evidence": evidence,
                "cost_usd_per_mtok": (meta or {}).get("cost"),
                "context": limit.get("context"),
                "output_limit": limit.get("output"),
                "tool_call": (meta or {}).get("tool_call"),
                "reasoning": (meta or {}).get("reasoning"),
                "attachment": (meta or {}).get("attachment"),
                "status": (meta or {}).get("status") or "unknown",
                "release_date": (meta or {}).get("release_date"),
            }
        )

    free_models = [m for m in models if m["free"] is True and not m["router"]]
    routers = [m for m in models if m["free"] is True and m["router"]]
    free_tier = [
        m
        for m in models
        if m["free"] is not True
        and m["provider"] in FREE_TIER_PROVIDERS
        and m["free_kind"] != "paid"
    ]
    unknown = [m for m in models if m["free"] is None]
    warnings = list(errors)
    if pricing_source in {"unavailable", "stale-cache"}:
        warnings.append(f"pricing source: {pricing_source}; free classification may be incomplete")
    if unknown:
        warnings.append(f"{len(unknown)} model(s) have unknown pricing - verify before calling them free")
    if routers:
        warnings.append(f"{len(routers)} free router alias(es) excluded from the pool; quality is not predictable")
    if free_models:
        warnings.append("zero price != zero limits: free endpoints are often rate limited; expect 429s")
    if not free_models:
        warnings.append("no free models found on this harness - do not invent any; tell the user")

    payload = {
        "generated_at": now(),
        "harness": harness,
        "source": source,
        "pricing_source": pricing_source,
        "pricing_checked_at": now() if pricing_source == "network" else None,
        "local_providers": local_providers,
        "counts": {
            "total": len(models),
            "free": len(free_models),
            "free_tier_candidates": len(free_tier),
            "unknown": len(unknown),
            "routers": len(routers),
        },
        "models": models,
        "free_tier_candidates": free_tier,
        "warnings": warnings,
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "models.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.print_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"harness: {harness} | models: {len(models)} | free: {len(free_models)} | unknown pricing: {len(unknown)}")
    print(f"written: {out_path}")
    print()
    print(f"{'model':<52} {'kind':<13} {'ctx':>9} {'tools':>5} {'quota':<7}")
    for m in sorted(free_models, key=lambda x: (x["quota_risk"] == "high", x["id"])):
        print(
            f"{m['id']:<52} {m['free_kind']:<13} {fmt_int(m['context']):>9} "
            f"{str(m['tool_call']):>5} {m['quota_risk']:<7}"
        )
    for m in free_tier:
        note = FREE_TIER_PROVIDERS.get(m["provider"], "free tier")
        print(f"{m['id']:<52} {'free_tier':<13} {fmt_int(m['context']):>9} "
              f"{str(m['tool_call']):>5} {'high':<7}  # {note}, verify limits")
    for m in routers:
        print(f"{m['id']:<52} {'router':<13} {fmt_int(m['context']):>9} "
              f"{str(m['tool_call']):>5} {'-':<7}  # forwards to other models; do not rank")
    if unknown:
        print("\nunknown pricing (NOT free until proven):")
        for m in unknown[:15]:
            print(f"  {m['id']}")
        if len(unknown) > 15:
            print(f"  ... and {len(unknown) - 15} more in models.json")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
