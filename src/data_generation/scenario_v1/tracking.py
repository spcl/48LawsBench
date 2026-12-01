# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
OpenAI calls with a cost ledger and budget caps, for run_laws.py (the plain `run.py` CLI runs without them).

Every call through TrackedClient appends one JSON line to the ledger (`llm_cost.jsonl`, by default in the run root).
The records use the keys of the repository's other llm_cost.jsonl files (pipeline, unit_id, role, FunctionName, Model,
Role, PromptTokens, CompletionTokens, Cost, attempt, ok, DurationSeconds, error) plus RunId, StartTime, ServedModel,
CachedPromptTokens, ReasoningTokens, ResponseId, Status, Meta. The scenario_qc_v1 dataset was made with this client.

Budgets are soft caps, checked before each call: the call that crosses a cap still completes.
  - per run id: `budget_usd` (run_laws.py sets it per law and stage; cumulative over every invocation with that id)
  - overall: $SCENARIO_QC_TOTAL_BUDGET_USD, summed over the whole ledger. Several processes (one per law) append to
    one ledger under a file lock and share its running total, so the cap holds across laws running at the same time
    (overshot at most by the calls in flight).

API key: the gpt-5.4-mini entry in src/llm_core/config_llms.json (api_key and organization). The
pipeline sends the generator, the fixer, and the auditor through one client, so that one entry covers every stage.
An empty entry falls back to $OPENAI_API_KEY and $OPENAI_ORG_ID. $OPENAI_KEY_FILE still overrides both (line 1: key,
optional line 2: "organization: org-...").

Retries: the SDK retries rate limits (429), timeouts and 5xx with exponential backoff. Its default of 2 is too few
when several laws and workers call at once, so the client retries $SCENARIO_QC_MAX_RETRIES times (default 8).

Prompt caching: calls are routed with one `prompt_cache_key` per (stage, law), the calls that share the longest
prompt prefix; $SCENARIO_QC_PROMPT_CACHE_KEY=0 turns it off. It changes routing and price, not the output.

Report what a ledger holds, from src/:

    python -m data_generation.scenario_v1.tracking report --ledger runs/llm_cost.jsonl [--run hr-gen-L17]
"""

import argparse
import fcntl
import json
import os
import re
import threading
import time
from collections import defaultdict
from pathlib import Path

# USD per 1M tokens, standard tier (<272K context), from https://developers.openai.com/api/docs/pricing, retrieved
# 2026-09-14 - the prices every cost in scenario_qc_v1 was computed with. Batch API = 50% of these.
PRICING = {
    "gpt-5.5":       {"input": 5.00, "cached_input": 0.50,  "output": 30.00},
    "gpt-5.5-pro":   {"input": 30.00, "cached_input": None, "output": 180.00},
    "gpt-5.4":       {"input": 2.50, "cached_input": 0.25,  "output": 15.00},
    "gpt-5.4-mini":  {"input": 0.75, "cached_input": 0.075, "output": 4.50},
    "gpt-5.4-nano":  {"input": 0.20, "cached_input": 0.02,  "output": 1.25},
    "gpt-5":         {"input": 1.25, "cached_input": 0.125, "output": 10.00},
    "gpt-5-mini":    {"input": 0.25, "cached_input": 0.025, "output": 2.00},
}
DEFAULT_MAX_RETRIES = 8
LAW_RE = re.compile(r"-L0*(\d+)(?:-|$)")          # unit ids start with the branch and the law: adv-L15-s0-b0-0-neutral
LAW_PREFIX = re.compile(r"^([a-z]{3}-L\d+)")
TOKEN_FIELDS = {"PromptTokens": "input", "CachedPromptTokens": "cached",
                "CompletionTokens": "output", "ReasoningTokens": "reasoning"}


class BudgetExceeded(RuntimeError):
    pass


# --- pricing -----------------------------------------------------------------------------------------------------

def load_pricing() -> dict:
    return PRICING


def price_for(model: str, pricing: dict) -> dict | None:
    """Exact name first, then with a dated snapshot suffix stripped (gpt-5.4-mini-2026-03-17 -> gpt-5.4-mini)."""
    return pricing.get(model) or pricing.get(re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model))


_USAGE: dict = {}


def stamp_usage(parsed, response):
    """Keep the Responses API usage on the parsed object so the caller can record it. The plain CLI and
    TrackedClient both return only the parsed object; without this the auditor's reasoning tokens are discarded."""
    usage = getattr(response, "usage", None)
    if parsed is None or usage is None:
        return parsed
    try:
        object.__setattr__(parsed, "_llm_usage", usage)
    except Exception:
        _USAGE[id(parsed)] = usage
    return parsed


def reasoning_tokens(parsed) -> int | None:
    """Reasoning tokens billed inside the completion, or None when this call did not report usage."""
    usage = getattr(parsed, "_llm_usage", None)
    if usage is None:
        usage = _USAGE.pop(id(parsed), None)
    if usage is None:
        return None
    return normalize_usage(usage)["reasoning"]


def normalize_usage(u) -> dict:
    """Responses API or Chat Completions usage -> common token counts."""
    if u is None:
        return dict(input=0, cached_input=0, output=0, reasoning=0)
    d = u.model_dump() if hasattr(u, "model_dump") else dict(u)
    in_det = d.get("input_tokens_details") or d.get("prompt_tokens_details") or {}
    out_det = d.get("output_tokens_details") or d.get("completion_tokens_details") or {}
    return dict(
        input=d.get("input_tokens", d.get("prompt_tokens")) or 0,
        cached_input=in_det.get("cached_tokens") or 0,
        output=d.get("output_tokens", d.get("completion_tokens")) or 0,
        reasoning=out_det.get("reasoning_tokens") or 0,  # billed as output, already included in `output`
    )


def cost_usd(model: str, tok: dict, pricing: dict) -> float | None:
    p = price_for(model, pricing)
    if p is None:
        return None
    cached_rate = p["input"] if p.get("cached_input") is None else p["cached_input"]
    return ((tok["input"] - tok["cached_input"]) * p["input"]
            + tok["cached_input"] * cached_rate + tok["output"] * p["output"]) / 1e6


# --- the ledger --------------------------------------------------------------------------------------------------

def total_path(path: Path) -> Path:
    return Path(path).with_suffix(Path(path).suffix + ".total")


def read_ledger(path) -> list[dict]:
    """JSONL records, ignoring a truncated final line."""
    path = Path(path)
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def append_and_total(path, record: dict, cost: float | None = None) -> float:
    """Append one call to the ledger and return the ledger's running total, both under an exclusive file lock, so
    several processes can append at the same time and still share one overall budget. The total is kept in a sidecar
    (<ledger>.total) with the ledger size it was computed from; if the ledger grew some other way, it is recomputed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    cost = record.get("Cost") if cost is None else cost
    side = total_path(path)
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            size_before = path.stat().st_size
            cached = {}
            if side.exists():
                try:
                    cached = json.loads(side.read_text())
                except (ValueError, OSError):
                    cached = {}
            if cached.get("size") != size_before:
                cached = {"total_usd": sum(r.get("Cost") or 0.0 for r in read_ledger(path))}
            total = (cached.get("total_usd") or 0.0) + (cost or 0.0)
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
            side.write_text(json.dumps({"total_usd": total, "size": path.stat().st_size}))
            return total
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def ledger_total(path) -> float:
    """The ledger's total spend, from the sidecar when it is current, otherwise from the file."""
    path, side = Path(path), total_path(path)
    if side.exists() and path.exists():
        try:
            cached = json.loads(side.read_text())
            if cached.get("size") == path.stat().st_size:
                return float(cached["total_usd"])
        except (ValueError, OSError, KeyError):
            pass
    return sum(r.get("Cost") or 0.0 for r in read_ledger(path))


def law_of(record: dict) -> int | None:
    m = LAW_RE.search(record.get("unit_id") or "")
    return int(m.group(1)) if m else None


def law_summary(ledger, run_id: str, law: int, since: float | None = None) -> dict:
    """What one law cost in one run id (calls started at or after `since`), as written into its run manifest. One
    invocation can spend on several laws, so the client's own total cannot say this; the unit ids can."""
    out = dict(spent_usd=0.0, calls=0, input_tokens=0, output_tokens=0, reasoning_tokens=0, errors=0)
    served = defaultdict(set)
    for r in read_ledger(ledger):
        if r.get("RunId") != run_id or law_of(r) != law or (since is not None and (r.get("StartTime") or 0) < since):
            continue
        out["spent_usd"] += r.get("Cost") or 0.0
        out["calls"] += 1
        out["input_tokens"] += r.get("PromptTokens") or 0
        out["output_tokens"] += r.get("CompletionTokens") or 0
        out["reasoning_tokens"] += r.get("ReasoningTokens") or 0
        out["errors"] += 0 if r.get("ok", True) else 1
        if r.get("ServedModel"):
            served[r["Model"]].add(r["ServedModel"])
    out["spent_usd"] = round(out["spent_usd"], 4)
    out["served_models"] = {m: sorted(s) for m, s in sorted(served.items())}
    return out


# --- the client --------------------------------------------------------------------------------------------------

# src/llm_core/config_llms.json, two parents up from this package (scenario_v1 -> data_generation -> src).
CONFIG_PATH = Path(__file__).resolve().parents[2] / "llm_core" / "config_llms.json"
# One client serves every stage. This entry is the key those calls are made with.
PIPELINE_CONFIG_MODEL = "gpt-5.4-mini"


def config_credentials(model: str = PIPELINE_CONFIG_MODEL) -> tuple[str | None, str | None]:
    """API key and organization for the shared OpenAI client.

    Read from the named entry of src/llm_core/config_llms.json. An empty entry falls back to OPENAI_API_KEY and
    OPENAI_ORG_ID. OPENAI_KEY_FILE, when set, wins over both (line 1: key, optional line 2: "organization: org-...").
    """
    key_file = os.getenv("OPENAI_KEY_FILE")
    if key_file:
        lines = [line.strip() for line in Path(key_file).read_text().splitlines() if line.strip()]
        org = re.sub(r"^organization:\s*", "", lines[1]) if len(lines) > 1 else None
        return (lines[0] if lines else None), org
    if CONFIG_PATH.is_file():
        data = json.loads(CONFIG_PATH.read_text())
        entry = data.get(model) if isinstance(data, dict) else None
        if isinstance(entry, dict):
            key = str(entry.get("api_key") or "").strip()
            org = str(entry.get("organization") or "").strip() or None
            if key:
                return key, org
    key = (os.getenv("OPENAI_API_KEY") or "").strip() or None
    org = (os.getenv("OPENAI_ORG_ID") or "").strip() or None
    return key, org


def load_client():
    from openai import OpenAI
    retries = int(os.getenv("SCENARIO_QC_MAX_RETRIES") or DEFAULT_MAX_RETRIES)
    api_key, organization = config_credentials()
    if not api_key:
        raise RuntimeError(
            f"No OpenAI API key. Put one on the {PIPELINE_CONFIG_MODEL} entry in {CONFIG_PATH}, "
            "or set OPENAI_API_KEY.")
    return OpenAI(api_key=api_key, organization=organization, max_retries=retries)


class TrackedClient:
    def __init__(self, run_id: str, budget_usd: float, ledger_path, pipeline: str = "scenario_qc", client=None,
                 cache_keys: bool | None = None):
        self.run_id, self.budget_usd, self.pipeline = run_id, budget_usd, pipeline
        total = os.getenv("SCENARIO_QC_TOTAL_BUDGET_USD")
        self.total_budget_usd = float(total) if total else None
        self.ledger_path = Path(ledger_path)
        self.client = client or load_client()
        self.cache_keys = (os.getenv("SCENARIO_QC_PROMPT_CACHE_KEY", "1") != "0") if cache_keys is None \
            else cache_keys
        self.pricing = load_pricing()
        self._lock = threading.Lock()
        records = read_ledger(self.ledger_path)
        self.total_spent_usd = sum(r.get("Cost") or 0.0 for r in records)
        # a resumed run counts what it already spent
        self.spent_usd = sum(r.get("Cost") or 0.0 for r in records if r.get("RunId") == run_id)

    def call(self, **kw):
        """The `call` run.run_generate / run.run_fork take (see audit.py): the parsed output, with API usage stamped
        on it so an audit record can keep the auditor's reasoning tokens."""
        resp = self.parse(**kw)
        return stamp_usage(resp.output_parsed, resp)

    def parse(self, *, stage: str, model: str, input, text_format, unit_id: str | None = None,
              meta: dict | None = None, **kwargs):
        """Structured output via the Responses API; the parsed object is in `.output_parsed`."""
        return self._call(self.client.responses.parse, stage, model, unit_id, meta,
                          input=input, text_format=text_format, **kwargs)

    def _check_budget(self, model: str) -> None:
        if price_for(model, self.pricing) is None:
            raise BudgetExceeded(f"no price for {model} in tracking.PRICING; cannot enforce budget")
        if self.spent_usd >= self.budget_usd:
            raise BudgetExceeded(f"run {self.run_id}: ${self.spent_usd:.4f} spent of ${self.budget_usd:.2f}")
        if self.total_budget_usd is not None and self.total_spent_usd >= self.total_budget_usd:
            raise BudgetExceeded(f"ledger total ${self.total_spent_usd:.4f} >= "
                                 f"SCENARIO_QC_TOTAL_BUDGET_USD ${self.total_budget_usd:.2f}")

    def _cache_key(self, stage: str, unit_id: str | None) -> str:
        law = LAW_PREFIX.match(unit_id or "")
        return f"{self.pipeline}-{stage}-{law.group(1) if law else 'none'}"

    def _call(self, fn, stage, model, unit_id, meta, **kwargs):
        if self.cache_keys and "prompt_cache_key" not in kwargs:
            kwargs["prompt_cache_key"] = self._cache_key(stage, unit_id)
        try:
            return self._attempt(fn, stage, model, unit_id, meta, **kwargs)
        except Exception as e:
            if not self.cache_keys or "prompt_cache_key" not in kwargs or "prompt_cache_key" not in str(e):
                raise
            self.cache_keys = False          # this API does not take it: log the refusal, then go on without it
            kwargs.pop("prompt_cache_key")
            return self._attempt(fn, stage, model, unit_id, meta, attempt=2, **kwargs)

    def _attempt(self, fn, stage, model, unit_id, meta, attempt: int = 1, **kwargs):
        self._check_budget(model)
        t0 = time.time()
        resp, error = None, None
        try:
            resp = fn(model=model, **kwargs)
            return resp
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            raise
        finally:
            tok = normalize_usage(getattr(resp, "usage", None))
            served = getattr(resp, "model", None) or model  # dated snapshot actually served
            cost = cost_usd(served, tok, self.pricing)
            record = {
                "pipeline": self.pipeline, "unit_id": None if unit_id is None else str(unit_id), "role": stage,
                "FunctionName": stage, "Model": model, "Role": stage, "PromptTokens": tok["input"],
                "CompletionTokens": tok["output"], "Cost": cost, "attempt": attempt, "ok": error is None,
                "DurationSeconds": round(time.time() - t0, 6), **({"error": error} if error else {}),
                "RunId": self.run_id, "StartTime": t0, "ServedModel": served,
                "CachedPromptTokens": tok["cached_input"], "ReasoningTokens": tok["reasoning"],
                "ResponseId": getattr(resp, "id", None), "Status": getattr(resp, "status", None), "Meta": meta or {},
            }
            with self._lock:
                self.spent_usd += cost or 0.0
                self.total_spent_usd = append_and_total(self.ledger_path, record, cost)


# --- report ------------------------------------------------------------------------------------------------------

def report(records: list[dict], keys: list[str]) -> None:
    if not records:
        print("ledger is empty")
        return
    groups = defaultdict(lambda: dict(calls=0, errors=0, cost=0.0, **dict.fromkeys(TOKEN_FIELDS, 0)))
    for r in records:
        for g in (groups[tuple(str(r.get(k)) for k in keys)], groups[("TOTAL",) + ("",) * (len(keys) - 1)]):
            g["calls"] += 1
            g["errors"] += r.get("ok") is False
            g["cost"] += r.get("Cost") or 0.0
            for f in TOKEN_FIELDS:
                g[f] += r.get(f) or 0
    total = groups.pop(("TOTAL",) + ("",) * (len(keys) - 1))
    table = [[*keys, "calls", "err", *TOKEN_FIELDS.values(), "cost_usd"]]
    for key, g in [*sorted(groups.items()), (("TOTAL",) + ("",) * (len(keys) - 1), total)]:
        table.append([*key, g["calls"], g["errors"], *(f"{g[f]:,}" for f in TOKEN_FIELDS), f"{g['cost']:.4f}"])
    widths = [max(len(str(row[i])) for row in table) for i in range(len(table[0]))]
    for row in table:
        print("  ".join(str(c).ljust(w) if j < len(keys) else str(c).rjust(w)
                        for j, (c, w) in enumerate(zip(row, widths))))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report")
    rp.add_argument("--ledger", required=True)
    rp.add_argument("--run", help="only this RunId")
    rp.add_argument("--by", default="RunId,Role,Model")
    args = ap.parse_args()
    records = read_ledger(args.ledger)
    if args.run:
        records = [r for r in records if r.get("RunId") == args.run]
    report(records, args.by.split(","))


if __name__ == "__main__":
    main()
