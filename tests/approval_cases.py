"""Общая таблица случаев одобрения PR.

Одни и те же случаи проверяют `tools/merge.py` (`tests/test_merge.py`, через `decide` на gh-JSON)
и `tools/swarm_queue.py` (`tests/test_swarm_queue_review.py`, через снимок очереди): правила
одобрения у них одни. SHA в таблице символические: HEAD, OTHER, SHORT (префикс HEAD).
"""

AUTHOR = "alice"
AUTHOR_MODEL = "anthropic/claude-sonnet-5-5"
AUTHOR_VENDOR = "anthropic"
NEW = "2026-12-10T10:00:00Z"
OLDER = "2026-12-10T09:00:00Z"


def sha_of(symbol, head, other="b" * 40):
    return {"HEAD": head, "OTHER": other, "SHORT": head[:7]}.get(symbol, symbol)


def marker(sha, verdict="RECOMMEND_MERGE", model="openai/gpt-5.5", vendor="openai"):
    return (f"<!-- agent-review sha={sha} verdict={verdict} "
            f"reviewer_model={model} reviewer_vendor={vendor} -->")


def rv(user="bob", sha="HEAD", commit="HEAD", state="APPROVED", at=NEW, body=None, **mk):
    """Описание ревью; `body` может содержать `{HEAD}`/`{OTHER}`."""
    return {"user": user, "sha": sha, "commit": commit, "state": state, "at": at, "body": body, "mk": mk}


def build(spec, head):
    """Ревью в форме снимка очереди: user/state/commit_id/submitted_at/body."""
    sha = sha_of(spec["sha"], head)
    body = spec["body"]
    body = (body.format(HEAD=head, OTHER=sha_of("OTHER", head)) if body is not None
            else f"RECOMMEND MERGE\n{marker(sha, **spec['mk'])}")
    return {"user": spec["user"], "state": spec["state"], "commit_id": sha_of(spec["commit"], head),
            "submitted_at": spec["at"], "body": body}


def to_gh(review):
    """Ревью из формы снимка в форму `gh pr view --json reviews`."""
    return {"author": {"login": review["user"]}, "state": review["state"], "submittedAt": review["submitted_at"],
            "body": review["body"], "commit": {"oid": review["commit_id"]}}


# (имя, ревью, авторы коммитов, логины с действующим одобрением)
CASES = [
    ("canonical", [rv()], [AUTHOR], ["bob"]),
    ("old commit_id", [rv(commit="OTHER")], [AUTHOR], []),
    ("marker on old sha", [rv(sha="OTHER")], [AUTHOR], []),
    ("short sha prefix", [rv(sha="SHORT")], [AUTHOR], []),
    ("author", [rv("alice")], [AUTHOR], []),
    ("commit author", [rv()], [AUTHOR, "bob"], []),
    ("same model", [rv(model=AUTHOR_MODEL, vendor="anthropic")], [AUTHOR], []),
    ("model prefix differs from vendor", [rv(model="openai/gpt-5.5", vendor="google")], [AUTHOR], []),
    ("no reviewer_model", [rv(body="<!-- agent-review: vendor=codex verdict=approve sha={HEAD} -->")],
     [AUTHOR], []),
    ("return verdict", [rv(verdict="RETURN_FOR_REVISION")], [AUTHOR], []),
    ("quoted marker", [rv(body="> <!-- agent-review sha={HEAD} verdict=RECOMMEND_MERGE reviewer_model=a/b -->")],
     [AUTHOR], []),
    ("space in verdict", [rv(body="<!-- agent-review sha={HEAD} verdict=RECOMMEND MERGE reviewer_model=x/y "
                                 "reviewer_vendor=x -->")], [AUTHOR], ["bob"]),
    ("bare line, no verdict attr", [rv(body="RECOMMEND MERGE\n<!-- agent-review sha={HEAD} "
                                            "reviewer_model=x/y reviewer_vendor=x -->")], [AUTHOR], ["bob"]),
    ("changes_requested later", [rv(at=OLDER), rv(state="CHANGES_REQUESTED", at=NEW)], [AUTHOR], []),
    ("approved after changes_requested", [rv(state="CHANGES_REQUESTED", at=OLDER), rv(at=NEW)], [AUTHOR], ["bob"]),
    ("not a participant", [rv("mallory")], [AUTHOR], []),
    ("bot", [rv("dependabot[bot]")], [AUTHOR], []),
    ("two participants", [rv("bob"), rv("carol", model="google/gemini-3", vendor="google")], [AUTHOR],
     ["bob", "carol"]),
]
