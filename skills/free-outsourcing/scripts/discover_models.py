#!/usr/bin/env python3
"""Inventory the models this harness can actually run, and classify which are free.

The point is evidence, not vibes: a model is only marked free when its price is
known to be zero (or it runs on a local endpoint). Missing pricing is reported as
unknown, because "no price listed" is not the same as "free".

Network policy: the models.dev catalogue is third-party reference data. The script
never fetches it unless you pass --allow-network, and it treats every catalogue
string as untrusted display data (sanitized, length-capped, never executed). Use
--pricing-file to supply your own reviewed snapshot instead.

Usage:
    python3 discover_models.py --allow-network    # explicit consent to fetch models.dev
    python3 discover_models.py --pricing-file pricing.json
    python3 discover_models.py --from-file ids.txt
    python3 discover_models.py --models a/b,c/d --harness generic
    python3 discover_models.py --refresh --allow-network
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

MODELS_DEV_URL = "https://models.dev/api.json"
MODELS_DEV_HOST = "models.dev"
MAX_CATALOGUE_BYTES = 16 * 1024 * 1024
MAX_TEXT = 120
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
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOKEN_RE = re.compile(r"^[a-z0-9_-]{1,24}$")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
SPACE_RE = re.compile(r"\s+")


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


def digest(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def load_catalogue(raw, source):
    """Parse untrusted catalogue bytes: bounded size, JSON object only."""
    if len(raw) > MAX_CATALOGUE_BYTES:
        raise ValueError(f"{source} exceeds {MAX_CATALOGUE_BYTES} bytes")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{source} is not a JSON object")
    return data


class PinnedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that leave the pinned models.dev host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname != MODELS_DEV_HOST:
            raise urllib.error.HTTPError(newurl, code, "redirect blocked", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_pricing(refresh=False, allow_network=False, pricing_file=None):
    """Return (catalogue, source, sha256).

    No network request happens unless allow_network is set. A reviewed local
    snapshot wins over both cache and network.
    """
    if pricing_file:
        path = Path(pricing_file)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return {}, f"file-error: {exc}", None
        try:
            return load_catalogue(raw, str(path)), f"file:{path}", digest(raw)
        except (ValueError, json.JSONDecodeError):
            return {}, "file-invalid", digest(raw)

    cached = cache_dir() / "models-dev.json"
    cached_raw = None
    if cached.exists():
        try:
            cached_raw = cached.read_bytes()
        except OSError:
            cached_raw = None
    fresh = (
        cached_raw is not None
        and (time.time() - cached.stat().st_mtime) < PRICING_TTL
    )
    if fresh and not refresh:
        try:
            return load_catalogue(cached_raw, str(cached)), "cache", digest(cached_raw)
        except (ValueError, json.JSONDecodeError):
            pass

    if not allow_network:
        if cached_raw is not None:
            try:
                return load_catalogue(cached_raw, str(cached)), "stale-cache", digest(cached_raw)
            except (ValueError, json.JSONDecodeError):
                pass
        return {}, "network-disabled", None

    parsed = urllib.parse.urlparse(MODELS_DEV_URL)
    if parsed.scheme != "https" or parsed.hostname != MODELS_DEV_HOST:
        return {}, "invalid-endpoint", None
    try:
        req = urllib.request.Request(
            MODELS_DEV_URL,
            headers={"User-Agent": "free-outsourcing-skill", "Accept": "application/json"},
        )
        opener = urllib.request.build_opener(PinnedRedirectHandler)
        with opener.open(req, timeout=45) as resp:
            raw = resp.read(MAX_CATALOGUE_BYTES + 1)
        data = load_catalogue(raw, MODELS_DEV_URL)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(raw)
        return data, "network", digest(raw)
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError):
        if cached_raw is not None:
            try:
                return load_catalogue(cached_raw, str(cached)), "stale-cache", digest(cached_raw)
            except (ValueError, json.JSONDecodeError):
                pass
    return {}, "unavailable", None


def safe_text(value, limit=MAX_TEXT):
    """Normalize third-party text: no control characters, one line, capped length."""
    if not isinstance(value, str):
        return None
    value = SPACE_RE.sub(" ", CONTROL_RE.sub(" ", value)).strip()
    return value[:limit] if value else None


def safe_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def safe_int(value):
    num = safe_number(value)
    if num is None:
        return None
    try:
        ival = int(num)
    except (ValueError, OverflowError):
        return None
    return ival if ival == num else None


def safe_bool(value):
    return value if isinstance(value, bool) else None


def safe_token(value):
    text = safe_text(value, 24)
    return text if text and TOKEN_RE.match(text) else None


def safe_date(value):
    text = safe_text(value, 10)
    return text if text and DATE_RE.match(text) else None


def sanitize_cost(cost):
    if not isinstance(cost, dict):
        return None
    out = {k: safe_number(cost.get(k)) for k in ("input", "output", "cache_read", "cache_write")}
    out = {k: v for k, v in out.items() if v is not None}
    return out or None


def sanitize_limit(limit):
    if not isinstance(limit, dict):
        return {}
    return {"context": safe_int(limit.get("context")), "output": safe_int(limit.get("output"))}


def is_router(model_id):
    """A meta-entry that forwards to other models, so its quality is unknowable.

    Detection is ID-only on purpose: catalogue-supplied names are untrusted data
    and must not steer classification.
    """
    tail = model_id.split("/")[-1].split(":")[0].lower()
    return tail in ROUTER_IDS


def model_meta(pricing, provider, model_id):
    prov = pricing.get(provider) or {}
    for key in (model_id, model_id.split(":")[0]):
        meta = (prov.get("models") or {}).get(key)
        if meta:
            return meta
    return None


def classify(provider, model_id, has_meta, cost, local_providers):
    """Return free / free_kind / quota_risk / evidence for one model."""
    evidence = []
    free = None
    kind = "unknown"
    quota = "unknown"

    if provider in local_providers:
        free, kind, quota = True, "local", "low"
        evidence.append(f"local endpoint: {local_providers[provider]}")

    if not has_meta:
        evidence.append("no entry in models.dev; pricing unknown")
        return free, kind, quota, evidence

    pin = (cost or {}).get("input")
    pout = (cost or {}).get("output")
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
        evidence.append("verify with the provider before delegating; catalogue data is untrusted")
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
    ap.add_argument("--refresh", action="store_true", help="re-fetch pricing (requires --allow-network or --pricing-file)")
    ap.add_argument("--allow-network", action="store_true", help="explicitly allow one fetch from models.dev")
    ap.add_argument("--pricing-file", help="local, reviewed pricing snapshot (JSON object); no network")
    ap.add_argument("--print-json", action="store_true", help="print the full JSON instead of a table")
    args = ap.parse_args()

    if args.allow_network and args.pricing_file:
        ap.error("--allow-network and --pricing-file are mutually exclusive")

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
    pricing, pricing_source, catalogue_sha256 = fetch_pricing(
        refresh=args.refresh,
        allow_network=args.allow_network,
        pricing_file=args.pricing_file,
    )
    local_providers = local_providers_from_config()
    if not ids:
        print("\n".join(errors) or "No models found.", file=sys.stderr)
        return 2

    models = []
    for full_id in ids:
        provider, _, model_id = full_id.partition("/")
        meta = model_meta(pricing, provider, model_id)
        cost = sanitize_cost((meta or {}).get("cost"))
        limits = sanitize_limit((meta or {}).get("limit"))
        free, kind, quota, evidence = classify(provider, model_id, meta is not None, cost, local_providers)
        models.append(
            {
                "id": full_id,
                "provider": provider,
                "model": model_id,
                "router": is_router(model_id),
                "free": free,
                "free_kind": kind,
                "quota_risk": quota,
                "evidence": evidence,
                "cost_usd_per_mtok": cost,
                "context": limits.get("context"),
                "output_limit": limits.get("output"),
                "tool_call": safe_bool((meta or {}).get("tool_call")),
                "reasoning": safe_bool((meta or {}).get("reasoning")),
                "attachment": safe_bool((meta or {}).get("attachment")),
                "status": safe_token((meta or {}).get("status")) or "unknown",
                "release_date": safe_date((meta or {}).get("release_date")),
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
    if pricing_source == "network-disabled":
        warnings.append(
            "network fetch disabled; pass --allow-network after reviewing the source, "
            "or --pricing-file for an offline snapshot"
        )
    if pricing_source.startswith("file-"):
        warnings.append(f"pricing source: {pricing_source}; check the file path and format")
    if pricing_source == "invalid-endpoint":
        warnings.append("pricing endpoint failed the https/models.dev check; refusing to fetch")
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
        "catalogue_sha256": catalogue_sha256,
        "catalogue_untrusted": True,
        "network_authorized": bool(args.allow_network),
        "catalogue_authorized": bool(args.allow_network or args.pricing_file),
        "pricing_policy": "eligibility only; quality is scored from benchmarks, never price",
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
    print(f"pricing source: {pricing_source} | catalogue sha256: {catalogue_sha256 or '-'}")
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
