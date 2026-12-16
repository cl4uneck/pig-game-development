#!/usr/bin/env python3
"""Check model eligibility for a project role."""

import sys

sys.dont_write_bytecode = True

import argparse
from dataclasses import asdict, dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Optional


@lru_cache(maxsize=None)
def _load_json(filename: str) -> dict:
    path = Path(__file__).resolve().with_name(filename)
    return json.loads(path.read_text(encoding="utf-8"))


def _model_key(name: str) -> str:
    return re.sub(r"[.\s-]+", "-", name.strip().casefold())


@lru_cache(maxsize=1)
def _pricing_aliases() -> dict[str, str]:
    aliases = {}
    for model_id, spec in _load_json("pricing.json")["models"].items():
        for name in (model_id, *spec.get("aliases", [])):
            key = _model_key(name)
            if aliases.setdefault(key, model_id) != model_id:
                raise ValueError(f"Ambiguous model alias in pricing.json: {name!r}")
    return aliases


def canonical_model_id(model: str) -> Optional[str]:
    """Resolve a pricing ID or alias, including provider-qualified names."""
    model = model.strip()
    key = _model_key(model.rsplit("/", 1)[-1])
    aliases = _pricing_aliases()
    if model.casefold().startswith("openrouter/"):
        # OpenRouter's :free suffix selects a route for the same model.
        return aliases.get(key) or aliases.get(key.removesuffix(":free"))
    return aliases.get(key)


@dataclass(frozen=True)
class ModelDecision:
    allowed: bool
    model_id: Optional[str]
    reason: str


def _is_ultra_model(model_id: str, matrix: dict) -> bool:
    pricing = _load_json("pricing.json")
    return model_id in matrix["ultra_models"] or any(
        pattern.casefold() in model_id.casefold()
        for pattern in pricing.get("banned_subagent_patterns", [])
    )


def check_model(role: str, model: str, effort: Optional[str] = None) -> ModelDecision:
    """Apply the role and model policy. Omit effort to check the model alone."""
    matrix = _load_json("model_matrix.json")
    role = role.strip().lower()
    effort = effort.strip().lower() if effort is not None else None
    model_id = canonical_model_id(model)

    if role not in matrix["role_tiers"]:
        return ModelDecision(False, model_id, f"Unknown role {role!r}; see subagents.md")
    if model_id is None:
        return ModelDecision(False, None, f"Unknown model {model!r}; see pricing.json")
    if effort is not None and effort not in matrix["efforts"]:
        return ModelDecision(False, model_id, f"Unknown effort {effort!r}")
    if role == "3d-artist":
        allowed = model.strip().casefold() == "codex/gpt-6.3-astra" and effort == "high"
        return ModelDecision(allowed, model_id, "3d-artist requires codex/gpt-6.3-astra at high")
    if role not in matrix["ultra_allowed_roles"] and _is_ultra_model(model_id, matrix):
        return ModelDecision(False, model_id, f"Ultra model {model_id!r} is forbidden for subagent {role!r}")
    if role != "orchestrator" and effort in matrix["banned_subagent_efforts"]:
        return ModelDecision(False, model_id, f"Effort {effort!r} is forbidden for subagent {role!r}")
    return ModelDecision(True, model_id, f"Model {model_id!r} is allowed for {role!r}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", help="Omit to check model eligibility only")
    parser.add_argument("--json", action="store_true", help="Print the decision as JSON")
    args = parser.parse_args(argv)
    try:
        decision = check_model(args.role, args.model, args.effort)
    except (OSError, ValueError, KeyError) as exc:
        decision = ModelDecision(False, None, f"Cannot load model policy: {exc}")

    if args.json:
        print(json.dumps(asdict(decision), ensure_ascii=False))
    else:
        status = "Allowed" if decision.allowed else "Denied"
        print(f"{status}: {decision.reason}", file=sys.stdout if decision.allowed else sys.stderr)
    return 0 if decision.allowed else 1


if __name__ == "__main__":
    sys.exit(main())
