from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from pathlib import Path

from ..storage import read_json
from . import distribution, group, numeric, overlay, ratio, seconds, select, total

SUCCESS = {"success", "succeeded", "accepted", "completed", "done", "passed"}
FAILED = {"failed", "failure", "error", "technical_error", "rejected", "returned", "cancelled"}
TOKEN_KEYS = "input output cached_input cache_write reasoning total".split()


def _usage(run, pricing, simulate):
    raw = run.get("tokens", run.get("usage", {}))
    if numeric(raw):
        raw = {"total": raw}
    if not isinstance(raw, dict):
        raw = {}
    data = {k: raw.get(k, raw.get(k+"_tokens", run.get(k+"_tokens", run.get(k)))) for k in TOKEN_KEYS}
    inp, cached = data["input"], data["cached_input"]
    separate = raw.get("input_excludes_cached", run.get("input_excludes_cached"))
    uncached = None
    if numeric(inp) and numeric(cached):
        uncached = inp if separate or cached > inp else inp-cached
    if data["total"] is None:
        data["total"] = total([inp, data["output"],
                               cached if separate or (numeric(cached) and numeric(inp) and cached > inp) else 0,
                               data["cache_write"] if raw.get("input_excludes_cache_write") else 0,
                               data["reasoning"] if raw.get("output_excludes_reasoning") else 0])
    version = pricing.get("pricing_version", pricing.get("updated_at"))
    original = run.get("pricing_version")
    price = run.get("estimated_api_cost_usd", run.get("api_equivalent_cost_usd", run.get("cost_usd")))
    model = str(run.get("model", "")).split("/")[-1]
    rates = next((v for k, v in pricing.get("models", {}).items()
                  if model == k or model in v.get("aliases", [])), None)
    # Never substitute today's tariff for unversioned or differently priced history.
    if simulate or (price is None and version and original == version):
        price = None
        if rates and uncached is not None and numeric(data["output"]):
            units = dict(input=uncached, cached_input=cached, output=data["output"])
            if raw.get("input_excludes_cache_write"):
                units["cache_write"] = data["cache_write"]
            if raw.get("output_excludes_reasoning"):
                units["output"] = total([units["output"], data["reasoning"]])
            if all(numeric(v) and numeric(rates.get(k)) for k, v in units.items()):
                price = sum(v*rates[k] for k, v in units.items()) / 1_000_000
    data["availability"] = {k: ("not_applicable" if raw.get("accuracy") in ("n/a","not_applicable")
                                 else "unavailable" if v is None else raw.get("accuracy") or "exact")
                            for k,v in data.items()}
    data.update(non_cached_input=uncached, pricing_version=version if simulate else original,
                recorded_pricing_version=original, api_equivalent=price,
                actual_cost=run.get("actual_cost_usd", run.get("actual_cost")),
                requests=run.get("request_count", 1 if run.get("request_id") else None))
    return data


def _stats(runs):
    finished = [r for r in runs if r.get("status") in SUCCESS | FAILED]
    tasks = [rs for key, rs in group(finished, "task_key").items() if key]
    accepted = [rs for rs in tasks if any(r.get("accepted") or r.get("accepted_at")
                                          or r["status"] == "accepted" for r in rs)]
    reviewed = [rs for rs in tasks if any("review_round" in r or "first_review_accepted" in r
                                         or "returned" in r for r in rs)]
    def attempts(rs):
        known = [r["attempt"] for r in rs if numeric(r.get("attempt"))]
        return max([len({r.get("attempt_id", r.get("attempt", r["run_id"])) for r in rs}), *known])
    def rate(rows, predicate):
        return ratio(sum(bool(predicate(r)) for r in rows), len(rows))
    def flagged(key):
        return rate([r for r in finished if key in r], lambda r: r[key])
    pairs = [(a, b) for rs in tasks for a, b in zip(rs, rs[1:])]
    changes = [a["provider"] != b["provider"] for a, b in pairs if a.get("provider") and b.get("provider")]
    switched = [a["model"] != b["model"] or a["provider"] != b["provider"] for a, b in pairs
                if all(r.get("model") and r.get("provider") for r in (a, b))]
    costs = [r for rs in accepted for r in rs]
    times = [seconds(rs[0].get("started_at"), next((r["accepted_at"] for r in rs if r.get("accepted_at")), None))
             for rs in accepted]
    free = [rs for rs in accepted if all("human_intervention" in r for r in rs)]
    errors = [r for r in finished if "technical_error" in r or r["status"] in SUCCESS | {"technical_error"}]
    failures = rate([r for r in finished if "provider_failure" in r or r["status"] in SUCCESS],
                    lambda r: r.get("provider_failure"))
    return dict(runs=len(runs), sample_size=len(finished), low_sample_warning=len(finished)<5,
                success_rate=rate(finished, lambda r: r["status"] in SUCCESS),
                first_attempt=ratio(sum(attempts(rs)==1 for rs in accepted), len(tasks)),
                first_review=rate(reviewed, lambda rs: any(r.get("first_review_accepted") or
                                  (r.get("review_round")==1 and r.get("review_state")=="approved") for r in rs)),
                attempts=ratio(sum(map(attempts, tasks)), len(tasks)), accepted_results=len(accepted),
                returns=rate(reviewed, lambda rs: any(r.get("returned") or r["status"]=="returned" for r in rs)),
                escalations=flagged("escalated"), technical_errors=rate(errors, lambda r:
                    r.get("technical_error") or r["status"]=="technical_error"),
                acceptance_time=distribution(times),
                autonomous=sum(not any(r["human_intervention"] for r in rs) for rs in free) if free else None,
                cost_per_result=ratio(total(r["api_equivalent"] for r in costs), len(accepted)),
                tokens_per_result=ratio(total(r["total"] for r in costs), len(accepted)),
                provider_switches=sum(changes) if changes else None, switch_rate=ratio(sum(switched), len(switched)),
                reliability=1-failures if failures is not None else None)


def compute_agents_costs(events, pricing_path=None, *, reprice_simulation=False):
    pricing = read_json(pricing_path or Path(__file__).resolve().parents[2]/"pricing.json", {})
    runs = []
    # A session hook and its file projection can arrive with different task metadata.
    indexed = {}
    for event in select(events, "agent_run"):
        scope = ("session", event["session_id"]) if event.get("session_id") else ("task", event.get("task_key"))
        identity = (event.get("repository_id"), scope, event.get("run_id"))
        indexed.setdefault(identity, []).append(event)
    for (_, _, run_id), rows in indexed.items():
        if run_id is None:
            continue
        run = overlay(rows)
        run.update(_usage(run, pricing, reprice_simulation))
        runs.append(run)
    runs.sort(key=lambda r: r.get("started_at") or r.get("occurred_at", ""))
    agents = _stats(runs)
    for name, fields in dict(by_model="model", by_role="agent_role", by_provider="provider",
                             specialization="model agent_role task_type complexity",
                             reasoning="model effort task_type complexity").items():
        agents[name] = [dict(**dict(zip(fields.split(), key if isinstance(key, tuple) else (key,))), **_stats(rs))
                        for key, rs in group(runs, *fields.split()).items()]
    for r in runs:
        if r.get("defect_id") and r.get("link_status") != "confirmed":
            r.pop("defect_id")
    agents["ledger"] = runs
    failed = [r for r in runs if r.get("status") in FAILED]
    keys = TOKEN_KEYS + ["requests", "api_equivalent", "actual_cost"]
    costs = {k: total(r[k] for r in runs) for k in keys}
    if runs and all(r.get("request_id") for r in runs):
        costs["requests"] = len({(r.get("provider"), r["request_id"]) for r in runs})
    quotas = select(events, "quota_snapshot")
    limits = [e for e in events if e.get("action") in ("rate_limit", "quota_exhausted") or e.get("rate_limited")]
    exhausted = [e for e in limits if e.get("action")=="quota_exhausted"]
    if not exhausted:
        for records in group(quotas, "provider", "window", "contributor").values():
            for before, after in zip(records, records[1:]):
                if numeric(before.get("remaining")) and before["remaining"]>0 and after.get("remaining")==0:
                    exhausted.append(after)
    costs.update(wasted_tokens=total(r["total"] for r in failed), wasted_cost=total(r["actual_cost"] for r in failed),
                 wasted_api_equivalent=total(r["api_equivalent"] for r in failed),
                 provider_switches=agents["provider_switches"],
                 exhaustions=len(exhausted) if limits or len(quotas)>1 else None,
                 rate_limits=sum(e.get("action")=="rate_limit" or bool(e.get("rate_limited")) for e in limits)
                 if limits or quotas else None,
                 recovery_wait=distribution(seconds(e.get("limited_at", e.get("occurred_at")), e.get("restored_at"))
                                            for e in limits))
    for k in ("used", "remaining"):
        costs["quota_"+k] = [ratio(q.get(k), q.get("limit")) for q in quotas]
    costs["completeness"] = {k: "unavailable" if v is None or v == [] or
                             (isinstance(v, dict) and not v.get("sample_size")) else
                             "estimated" if "api_equivalent" in k else "exact" for k, v in costs.items()}
    for k in TOKEN_KEYS:
        flags = {r["availability"][k] for r in runs}
        if flags == {"not_applicable"}:
            costs["completeness"][k] = "not_applicable"
        elif "estimated" in flags and costs[k] is not None:
            costs["completeness"][k] = "estimated"
    for r in runs:
        r.setdefault("billing_type", r.get("billing_mode", r.get("usage_type", "unknown")))
    costs.update(quota_snapshots=quotas, reprice_simulation=reprice_simulation,
                 pricing_versions=sorted({str(r["pricing_version"]) for r in runs if r["pricing_version"]}),
                 by_billing={str(k): {f: total(r[f] for r in rs) for f in keys}
                             for k, rs in group(runs, "billing_type").items()})
    costs["by_pricing_version"] = {str(k) if k is not None else "unavailable":
                                   dict(sample_size=len(rs), api_equivalent=total(r["api_equivalent"] for r in rs))
                                   for k,rs in group(runs, "pricing_version").items()}
    return agents, costs

