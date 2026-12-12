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

# --------------------------------------------------------------------------- K4 / K3 / время push
# Решение по PR целиком: класс и набор проваленных проверок среди `GATE_CHECKS`
#   review     — правила ревью (`evaluate_reviews`), в том числе CHANGES_REQUESTED/supersedes;
#   human-gate — K4: `accepted` участника ПОСЛЕ серверного push головы;
#   class      — проблемы класса (смешанный K3).
#   commit-authors — K3: у каждого автора коммита должен быть GitHub-логин.
# Фикстуры символические: HUMAN — участник из humans.txt обеих сторон, AGENT — не участник.
GATE_CHECKS = {"review", "human-gate", "class", "commit-authors"}
HUMAN, AGENT = "dave", "some-agent"
PUSH = "2026-12-10T09:30:00Z"      # серверное время push головы
BEFORE_PUSH = "2026-12-10T09:15:00Z"
AFTER_PUSH = "2026-12-10T09:45:00Z"
SUPERSEDES_BOB = ("RECOMMEND MERGE\n<!-- agent-review sha={HEAD} verdict=RECOMMEND_MERGE "
                  "reviewer_model=google/gemini-3 reviewer_vendor=google supersedes=bob -->")
OLD_CR = dict(state="CHANGES_REQUESTED", commit="OTHER", at=OLDER)


def ev(event, label, actor, at):
    return {"event": event, "label": {"name": label}, "actor": {"login": actor}, "created_at": at}


ACC = [ev("labeled", "accepted", HUMAN, AFTER_PUSH)]


def gate_case(name, want_class, want_fail=(), files=("src/app.py",), labels=(), events=(), issue_gate=False,
              push=PUSH, reviews=None, authors=(AUTHOR,)):
    """`events` — timeline PR; `issue_gate` — `human-gate` когда-либо стояла на issue очереди (marker.issue)."""
    return {"name": name, "class": want_class, "fail": set(want_fail), "files": list(files), "labels": list(labels),
            "events": list(events), "issue_gate": issue_gate, "push": push, "authors": list(authors),
            "reviews": reviews if reviews is not None else [rv()]}


GATE_CASES = [
    gate_case("k1 needs no accepted", "K1"),
    gate_case("k4 label without accepted", "K4", {"human-gate"}, labels=["human-gate"]),
    gate_case("k4 accepted by participant after push", "K4", labels=["human-gate", "accepted"], events=ACC),
    gate_case("k4 accepted before push", "K4", {"human-gate"}, labels=["human-gate", "accepted"],
              events=[ev("labeled", "accepted", HUMAN, BEFORE_PUSH)]),
    gate_case("k4 accepted without push record is stale", "K4", {"human-gate"}, labels=["human-gate", "accepted"],
              events=ACC, push=None),
    gate_case("k4 accepted by non-participant", "K4", {"human-gate"}, labels=["human-gate", "accepted"],
              events=[ev("labeled", "accepted", AGENT, AFTER_PUSH)]),
    gate_case("k4 accepted then unlabeled", "K4", {"human-gate"}, labels=["human-gate", "accepted"],
              events=ACC + [ev("unlabeled", "accepted", HUMAN, "2026-12-10T09:50:00Z")]),
    gate_case("k4 label on pr but accepted label missing", "K4", {"human-gate"}, labels=["human-gate"], events=ACC),
    gate_case("human-gate removed from pr stays k4", "K4", {"human-gate"},
              events=[ev("labeled", "human-gate", HUMAN, "2026-12-10T07:00:00Z"),
                      ev("unlabeled", "human-gate", AUTHOR, "2026-12-10T07:30:00Z")]),
    gate_case("human-gate removed from issue stays k4", "K4", {"human-gate"}, issue_gate=True),
    gate_case("sticky human-gate with fresh accepted passes", "K4", labels=["accepted"], issue_gate=True,
              events=ACC),
    gate_case("k4 still needs review approval", "K4", {"review"}, labels=["human-gate", "accepted"],
              events=ACC, reviews=[]),
    gate_case("k3 one approval", "K3", files=["AGENTS.md"]),
    gate_case("k3 unlinked commit author is refused", "K3", {"commit-authors"}, files=["AGENTS.md"],
              authors=[AUTHOR, ""]),
    gate_case("k1 unlinked commit author is allowed", "K1", authors=[AUTHOR, ""]),
    gate_case("k3 mixed content is refused", "K3", {"class"}, files=["AGENTS.md", "tools/other.py"]),
    gate_case("k3 changes_requested not superseded", "K3", {"review"}, files=["AGENTS.md"],
              reviews=[rv(**OLD_CR), rv("carol", body=SUPERSEDES_BOB)]),
    gate_case("k1 changes_requested on old head before push is superseded", "K1",
              reviews=[rv(**OLD_CR), rv("carol", body=SUPERSEDES_BOB)]),
    gate_case("k1 changes_requested on old head without supersedes", "K1", {"review"},
              reviews=[rv(**OLD_CR), rv("carol", model="google/gemini-3", vendor="google")]),
    gate_case("k1 changes_requested after push is not stale", "K1", {"review"},
              reviews=[rv(state="CHANGES_REQUESTED", commit="OTHER", at=AFTER_PUSH),
                       rv("carol", body=SUPERSEDES_BOB, at="2026-12-10T10:00:00Z")]),
    gate_case("k1 changes_requested on old head, no push record", "K1", {"review"}, push=None,
              reviews=[rv(**OLD_CR), rv("carol", body=SUPERSEDES_BOB)]),
]
