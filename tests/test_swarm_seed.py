import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import swarm_lib as lib  # noqa: E402
import swarm_seed as ss  # noqa: E402
from swarm_fakes import FakeGitHub  # noqa: E402


SCENES = "game/Assets/Scenes/**"
SCENE_MASK = "game/Assets/Scenes/*.unity"
SCENE = "game/Assets/Scenes/Main.unity"


def obj(id_, **kw):
    base = {
        "id": id_, "title": f"Задача {id_}", "type": "task", "milestone": "M1a", "track": "A",
        "repo": "development", "source": "production/roadmap/parallel-plan.md#дорожка-a",
        "depends_on": [], "files": ["sim/x/**"], "unity_editor": False, "role": "gameplay-programmer",
        "size": "M", "for": None, "needs_human": False, "human_reason": None, "priority": 2,
        "startable_now": True, "goal": f"Цель {id_}", "acceptance": [f"критерий {id_}"],
        "evidence": ["лог"], "notes": "",
    }
    base.update(kw)
    return base


def human(id_, **kw):
    base = obj(id_, type="human", **{"for": "O", "needs_human": True, "human_reason": "секрет",
                                      "tried": "Попробовал gh secret set, нет прав", "human_kind": "secret",
                                      "files": [], "role": "researcher", "size": "S"})
    base.update(kw)
    return base


SEED = [
    obj("A0", priority=1),
    obj("A1", depends_on=["A0"], unity_editor=True),
    obj("ЗР-08", type="decision", track=None, milestone="M0", **{"for": "S"}),
    obj("2.12", depends_on=["A1", "H-A0"], track="meta"),
    obj("A5.1", depends_on=["ЗР-08"]),
    human("H-A0"),
]


def make_args(cmd, seed_path, *extra):
    return [cmd, "--seed", str(seed_path), *extra]


class SeedTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.gh = FakeGitHub()
        patcher = mock.patch.object(ss, "_sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg_path = self.write_config({"frozen": False})

    def write_config(self, slicing, name="swarm_config.json"):
        cfg = {**lib.load_config(), "slicing": slicing}
        path = self.dir / name
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return path

    def seed_file(self, objs=None, name="seed.json"):
        path = self.dir / name
        path.write_text(json.dumps(copy.deepcopy(SEED if objs is None else objs), ensure_ascii=False),
                        encoding="utf-8")
        return path

    def run_cmd(self, cmd, seed=None, *extra, gh=None):
        path = seed if isinstance(seed, Path) else self.seed_file(seed)
        extra_list = list(extra)
        cfg_args = ["--config", str(self.cfg_path)]
        if "--config" in extra_list:
            idx = extra_list.index("--config")
            cfg_args = ["--config", extra_list[idx + 1]]
            del extra_list[idx:idx + 2]
        argv = make_args(cmd, path, "--sleep", "0", *extra_list) if cmd == "apply" else make_args(cmd, path, *extra_list)
        return ss.run([*cfg_args, *argv], gh or self.gh)

    def by_id(self, id_):
        for n, i in self.gh.issues.items():
            if i["title"].startswith(f"[{id_}] "):
                return n, i
        raise KeyError(id_)

    def close(self, n, reason="completed"):
        self.gh.issues[n]["state"] = "closed"
        self.gh.issues[n]["state_reason"] = reason


class TestPure(unittest.TestCase):
    def test_title_and_marker_with_cyrillic_and_dots(self):
        for oid in ("ЗР-08", "2.12", "A5.1"):
            o = ss.normalize([obj(oid)])[0]
            self.assertEqual(ss.render_title(o), f"[{oid}] Задача {oid}")
            body = ss.render_body(o, {}, "https://x/")
            self.assertEqual(lib.parse_task_meta(body)["id"], oid)
            self.assertTrue(body.splitlines()[0].startswith("<!-- swarm:task "))
            self.assertEqual(ss.seed_id_of({"title": ss.render_title(o), "body": ""}), oid)

    def test_body_sections_match_template(self):
        o = ss.normalize([obj("A1", depends_on=["A0"], **{"for": "O"})])[0]
        body = ss.render_body(o, {"A0": 7}, "https://github.com/cl4uneck/pig-game-base/blob/main/")
        for head in ("Цель", "Источник", "Зависимости", "Зона файлов", "Критерии приёмки", "Доказательства",
                     "Редактор Unity", "Размер", "Исполнитель", "Заметки"):
            self.assertIn(f"## {head}\n", body)
        self.assertIn("- A0 (#7)", body)
        self.assertIn("- [ ] критерий A1", body)
        self.assertIn("Адресат: O", body)
        self.assertIn("blob/main/production/roadmap/parallel-plan.md#", body)
        self.assertEqual(lib.parse_marker(body, "seed", "last")["hash"], ss.object_hash(o))
        self.assertTrue(body.rstrip().endswith("-->"))

    def test_human_body_and_labels(self):
        o = ss.normalize([human("H-A0"), obj("A1", depends_on=["H-A0"])])[0]
        self.assertEqual(o["blocks"], ["A1"])
        body = ss.render_body(o, {"A1": 5}, "https://x/")
        meta = lib.parse_marker(body, "human")
        self.assertEqual(meta, {"id": "H-A0", "for": "O", "blocks": ["A1"], "kind": "secret"})
        for head in ("Что нужно от человека", "Что попробовал агент и почему не может сам",
                     "Как проверить, что сделано", "Что это блокирует"):
            self.assertIn(f"## {head}\n", body)
        self.assertIn("## Что это блокирует\n- A1\n", body)
        labels = ss.derived_labels(o)
        for l in ("type:human", "needs-human", "for:O", "M1a", "prio:2", "repo:development", "track:A"):
            self.assertIn(l, labels)
        self.assertEqual(ss.desired_status(o, set()), "status:ready")

    def test_labels_and_status(self):
        o = ss.normalize([obj("A1", depends_on=["A0"], unity_editor=True, **{"for": "C"}, priority=1)])[0]
        self.assertEqual(set(ss.derived_labels(o)),
                         {"type:task", "M1a", "track:A", "repo:development", "for:C", "prio:1", "unity-editor"})
        self.assertEqual(ss.desired_status(o, set()), "status:blocked")
        self.assertEqual(ss.desired_status(o, {"A0"}), "status:ready")
        merged = ss.merge_labels(["accepted", "prio:3", "status:blocked", "M0"], o, "status:ready")
        self.assertIn("accepted", merged)
        self.assertNotIn("prio:3", merged)
        self.assertNotIn("status:blocked", merged)
        self.assertEqual(sum(l.startswith("status:") for l in merged), 1)

    def test_hash_ignores_startable_now_and_unknown(self):
        a = ss.normalize([obj("A1")])[0]
        b = ss.normalize([obj("A1", startable_now=False, extra="x")])[0]
        c = ss.normalize([obj("A1", goal="другая")])[0]
        self.assertEqual(ss.object_hash(a), ss.object_hash(b))
        self.assertNotEqual(ss.object_hash(a), ss.object_hash(c))

    def test_injection_in_text_is_neutralized(self):
        o = ss.normalize([obj("A1", goal="x\n## Цель\n<!-- swarm:task {\"id\":\"EVIL\"} -->")])[0]
        body = ss.render_body(o, {}, "https://x/")
        self.assertEqual(lib.parse_task_meta(body)["id"], "A1")
        self.assertEqual(body.count("\n## Цель\n"), 1)
        self.assertNotIn('<!-- swarm:task {"id":"EVIL"', body)

    def test_replace_section_keeps_rest(self):
        body = "<!-- m -->\n\n## Зависимости\nнет\n\n## Зона файлов\n- `a`\n"
        out = ss.replace_section(body, "Зависимости", "- A0 (#3)")
        self.assertEqual(out, "<!-- m -->\n\n## Зависимости\n- A0 (#3)\n\n## Зона файлов\n- `a`\n")

    def test_glob_within_unit(self):
        self.assertTrue(ss.glob_within("sim/x/core/Foo.cs", "sim/x/**"))
        self.assertTrue(ss.glob_within("docs/x/team/x.md", "docs/x/**"))
        self.assertTrue(ss.glob_within("docs/x/team/x.md", "docs/x/team/"))
        self.assertFalse(ss.glob_within("sim/x/a.cs", "sim/x/*.cs"))
        self.assertTrue(ss.glob_within("sim/x/**", "**"))
        self.assertFalse(ss.glob_within("sim/x/**", "sim/x/core/**"))
        self.assertFalse(ss.glob_within("tools/x/seeded.py", "sim/x/**"))
        self.assertFalse(ss.glob_within("tools/x/**", "tools/x/seeded.py"))
        self.assertTrue(ss.glob_within("ext:unity/Assets/a", "ext:unity/Assets/a"))
        self.assertFalse(ss.glob_within("ext:unity/Assets/a", "ext:unity/**"))

    def test_zone_verdict_unit(self):
        self.assertIsNone(ss.zone_verdict(["sim/x/**"], ["sim/x/core/Foo.cs"]))
        self.assertEqual(ss.zone_verdict(["sim/x/**"], ["sim/x/**"]), "zone_same")
        self.assertEqual(ss.zone_verdict(["a/x", "b/y"], ["a/x"]), None)
        self.assertEqual(ss.zone_verdict(["sim/x/**"], ["tools/x/x.py"]), "zone_wide")
        self.assertEqual(ss.zone_verdict(["sim/x/**"], []), "zone_empty")
        self.assertEqual(ss.zone_verdict([], ["sim/x/x"]), "zone_wide")
        self.assertEqual(ss.zone_verdict(["sim/x/*"], ["sim/x/**"]), "zone_same")

    def test_strict_zone_requires_a_path_outside_the_entire_new_zone(self):
        self.assertEqual(ss.zone_verdict(["sim/x/a?"], ["sim/x/ab"]), "zone_wide")
        self.assertEqual(ss.zone_verdict(["tools/x/**"], ["tools/x/*"]), "zone_same")
        self.assertEqual(ss.zone_verdict(["sim/x/**", "sim/x/[ab]*"], ["sim/x/*"]), "zone_same")
        self.assertIsNone(ss.zone_verdict(["sim/x/a*"], ["sim/x/ab"]))


class TestValidate(SeedTestCase):
    def validate(self, objs, *extra):
        code, res = ss.run(make_args("validate", self.seed_file(objs), *extra))
        return code, res

    def test_deps_cannot_be_silently_dropped_alongside_depends_on(self):
        for command in ("validate", "plan", "apply"):
            with self.subTest(command=command):
                code, result = self.run_cmd(command, [obj("A", deps=["NEW"])], "--allow-missing-deps")
                self.assertEqual(code, ss.EXIT_INVALID, result)
                self.assertTrue(any("`deps`" in e and "`depends_on`" in e for e in result["errors"]))
                self.assertEqual(self.gh.calls, [])

    def test_good_seed(self):
        code, res = self.validate(SEED)
        self.assertEqual(code, 0, res)
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["total"], 6)
        self.assertEqual(res["counts"]["human"], 1)

    def test_object_form_accepted(self):
        path = self.dir / "obj.json"
        path.write_text(json.dumps({"schema_version": 1, "generated": "x", "source": "y", "tasks": SEED},
                                   ensure_ascii=False), encoding="utf-8")
        code, res = ss.run(make_args("validate", path))
        self.assertEqual(code, 0, res)

    def test_too_wide_zone_rejected(self):
        # SW-ZONES: `**` и `<каталог>/**` верхнего уровня — не план, а весь репозиторий
        for path in ("tools/**", "game/**", "**", "./sim/", "/docs/**", "tools/**/*"):
            with self.subTest(path=path):
                code, res = self.validate([obj("A1", files=["tools/x/a.py", path])])
                self.assertEqual(code, 1, res)
                self.assertTrue(any("слишком широкая" in e and path in e for e in res["errors"]), res)
        for path in ("tools/swarm/**", "game/Assets/Net/**", "**/*.unity", "ext:замок", "AGENTS.md", "tools/*.py"):
            with self.subTest(path=path):
                code, res = self.validate([obj("A1", files=[path])])
                self.assertEqual(code, 0, res)

    def test_duplicate_id_and_cycle(self):
        code, res = self.validate([obj("A1"), obj("A1")])
        self.assertEqual(code, 1)
        self.assertTrue(any("повторяется" in e for e in res["errors"]))
        code, res = self.validate([obj("A", depends_on=["B"]), obj("B", depends_on=["C"]), obj("C", depends_on=["A"])])
        self.assertEqual(code, 1)
        self.assertTrue(any("цикл" in e for e in res["errors"]))
        code, res = self.validate([obj("A", depends_on=["A"])])
        self.assertEqual(code, 1)

    def test_missing_dep_modes(self):
        objs = [obj("A1", depends_on=["ZZ"])]
        code, res = self.validate(objs)
        self.assertEqual(code, 1)
        code, res = self.validate(objs, "--allow-missing-deps")
        self.assertEqual(code, 0)
        self.assertTrue(res["warnings"])
        snap = self.dir / "snap.json"
        snap.write_text(json.dumps(["ZZ"]), encoding="utf-8")
        code, res = self.validate(objs, "--queue-snapshot", str(snap))
        self.assertEqual(code, 0, res)

    def test_online_deps_use_queue(self):
        self.gh.add_issue(3, title="[ZZ] чужая", body='<!-- swarm:task {"id":"ZZ"} -->', state="closed")
        code, res = ss.run(make_args("validate", self.seed_file([obj("A1", depends_on=["ZZ"])]), "--online"), self.gh)
        self.assertEqual(code, 0, res)

    def test_field_errors(self):
        bad = obj("A1", milestone="M9", size="XL", priority=5, repo="x", type="task", goal="", acceptance=[])
        code, res = self.validate([bad])
        self.assertEqual(code, 1)
        text = "\n".join(res["errors"])
        for needle in ("milestone", "size", "priority", "repo", "goal", "acceptance"):
            self.assertIn(needle, text)

    def test_empty_acceptance_warning_when_notes_say_so(self):
        code, res = self.validate([obj("A1", acceptance=[], notes="Критерии в источнике не заданы")])
        self.assertEqual(code, 0, res)
        self.assertTrue(any("acceptance" in w for w in res["warnings"]))

    def test_human_requires_reason_and_tried(self):
        code, res = self.validate([human("H-1", tried="", human_reason="")])
        self.assertEqual(code, 1)
        text = "\n".join(res["errors"])
        self.assertIn("human_reason", text)
        self.assertIn("tried", text)

    def test_title_length_and_unknown_label(self):
        code, res = self.validate([obj("A1", title="я" * 250)])
        self.assertEqual(code, 1)
        self.assertTrue(any("200" in e for e in res["errors"]))
        with tempfile.TemporaryDirectory() as d:
            labels = Path(d) / "labels.json"
            labels.write_text(json.dumps({"labels": [{"name": "type:task"}]}), encoding="utf-8")
            code, res = ss.run(["--labels", str(labels), "validate", "--seed", str(self.seed_file([obj("A1")]))])
            self.assertEqual(code, 1)
            self.assertTrue(any("swarm_labels.json" in e for e in res["errors"]))

    def test_apply_with_invalid_seed_returns_1(self):
        code, res = self.run_cmd("apply", [obj("A1"), obj("A1")])
        self.assertEqual(code, 1)
        self.assertEqual(self.gh.issues, {})


class TestApply(SeedTestCase):
    def test_plan_writes_nothing(self):
        code, res = self.run_cmd("plan")
        self.assertEqual(code, 0, res)
        self.assertEqual(len(res["created"]), 6)
        self.assertEqual(self.gh.issues, {})
        self.assertFalse([c for c in self.gh.calls if c[0] != "GET"])

    def test_first_apply_creates_all_with_labels_and_status(self):
        code, res = self.run_cmd("apply")
        self.assertEqual(code, 0, res)
        self.assertEqual(len(res["created"]), 6)
        self.assertEqual((res["ready"], res["blocked"], res["human"]), (2, 3, 1))
        n, a0 = self.by_id("A0")
        self.assertIn("status:ready", a0["labels"])
        _, a1 = self.by_id("A1")
        self.assertIn("status:blocked", a1["labels"])
        self.assertIn("unity-editor", a1["labels"])
        _, zr = self.by_id("ЗР-08")
        for l in ("type:decision", "M0", "for:S", "prio:2", "repo:development", "status:ready"):
            self.assertIn(l, zr["labels"])
        self.assertNotIn("track:None", zr["labels"])
        self.assertFalse([l for l in zr["labels"] if l.startswith("track:")])
        _, h = self.by_id("H-A0")
        for l in ("needs-human", "type:human", "status:ready", "for:O"):
            self.assertIn(l, h["labels"])
        self.assertIn("## Что попробовал агент и почему не может сам\nПопробовал", h["body"])
        for _, i in self.gh.issues.items():
            self.assertEqual(sum(l.startswith("status:") for l in i["labels"]), 1, i["title"])

    def test_dependencies_numbered_in_creation_order(self):
        self.run_cmd("apply")
        a0n, _ = self.by_id("A0")
        a1n, a1 = self.by_id("A1")
        hn, _ = self.by_id("H-A0")
        self.assertIn(f"- A0 (#{a0n})", a1["body"])
        _, t = self.by_id("2.12")
        self.assertIn(f"- A1 (#{a1n})", t["body"])
        self.assertIn(f"- H-A0 (#{hn})", t["body"])
        _, h = self.by_id("H-A0")
        self.assertIn("## Что это блокирует\n- 2.12\n", h["body"])

    def test_second_apply_is_noop(self):
        self.run_cmd("apply")
        snapshot = copy.deepcopy(self.gh.issues)
        posts = [c for c in self.gh.calls if c[0] in ("POST", "PATCH")]
        code, res = self.run_cmd("apply")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["created"], [])
        self.assertEqual(res["updated"], [])
        self.assertEqual(res["unchanged"], 6)
        self.assertEqual(self.gh.issues, snapshot)
        self.assertEqual([c for c in self.gh.calls if c[0] in ("POST", "PATCH")], posts)

    def test_changed_object_updates_unclaimed_only(self):
        self.run_cmd("apply")
        changed = copy.deepcopy(SEED)
        changed[0]["goal"] = "Новая цель"
        changed[0]["priority"] = 3
        code, res = self.run_cmd("apply", changed)
        self.assertEqual([u["id"] for u in res["updated"]], ["A0"])
        self.assertEqual(res["updated"][0]["reason"], "seed")
        _, a0 = self.by_id("A0")
        self.assertIn("Новая цель", a0["body"])
        self.assertIn("prio:3", a0["labels"])
        self.assertNotIn("prio:2", a0["labels"])
        self.assertNotIn("prio:1", a0["labels"])

    def test_foreign_labels_preserved_on_update(self):
        self.run_cmd("apply")
        n, _ = self.by_id("A0")
        self.gh.issues[n]["labels"].append("accepted")
        changed = copy.deepcopy(SEED)
        changed[0]["title"] = "Новое имя"
        self.run_cmd("apply", changed)
        self.assertIn("accepted", self.gh.issues[n]["labels"])
        self.assertEqual(self.gh.issues[n]["title"], "[A0] Новое имя")

    def test_claimed_in_review_closed_untouched(self):
        self.run_cmd("apply")
        a0, _ = self.by_id("A0")
        a1, _ = self.by_id("A1")
        zr, _ = self.by_id("ЗР-08")
        self.gh.issues[a0]["labels"] = [l for l in self.gh.issues[a0]["labels"] if l != "status:ready"] + ["status:claimed"]
        self.gh.issues[a1]["labels"] = [l for l in self.gh.issues[a1]["labels"] if l != "status:blocked"] + ["status:in-review"]
        self.close(zr)
        before = copy.deepcopy(self.gh.issues)
        changed = [dict(o, goal=o["goal"] + " (изм.)") for o in SEED]
        code, res = self.run_cmd("apply", changed)
        self.assertEqual(code, 0, res)
        skipped = {s["id"]: s["reason"] for s in res["skipped"]}
        self.assertIn("status:claimed", skipped["A0"])
        self.assertIn("status:in-review", skipped["A1"])
        self.assertIn("закрыт", skipped["ЗР-08"])
        for n in (a0, a1, zr):
            self.assertEqual(self.gh.issues[n], before[n])

    def test_claim_ref_protects_issue(self):
        self.run_cmd("apply")
        a0, _ = self.by_id("A0")
        sha = self.gh.refs["refs/heads/main"]
        self.gh.refs[f"refs/heads/claim/{a0}"] = sha
        changed = copy.deepcopy(SEED)
        changed[0]["goal"] = "другое"
        code, res = self.run_cmd("apply", changed)
        self.assertTrue(any(s["id"] == "A0" and "клейм" in s["reason"] for s in res["skipped"]))
        self.assertNotIn("другое", self.gh.issues[a0]["body"])

    def test_tombstone_does_not_protect_issue(self):
        """Надгробие `released` — это отсутствие клейма: seed может обновить issue."""
        self.run_cmd("apply")
        a0, _ = self.by_id("A0")
        tree = self.gh.commits[self.gh.refs["refs/heads/main"]]["tree"]["sha"]
        tomb = self.gh._make_commit(lib.render_claim_message({"issue": a0, "holder": "x", "kind": "released"}), tree, [])
        self.gh.refs[f"refs/heads/claim/{a0}"] = tomb
        self.assertEqual(ss.read_claims(self.gh, self.gh.repo), set())
        live = self.gh._make_commit(lib.render_claim_message({"issue": a0, "holder": "x", "kind": "claim"}), tree, [])
        self.gh.refs[f"refs/heads/claim/{a0}"] = live
        self.assertEqual(ss.read_claims(self.gh, self.gh.repo), {a0})

    def test_session_log_flag_beats_env(self):
        log, env_log = self.dir / "a.json", self.dir / "env.json"
        log.write_text("{}", encoding="utf-8")
        env_log.write_text("{}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"PIG_SESSION_LOG": str(env_log)}):
            code, res = self.run_cmd("apply", None, "--session-log", str(log))
        self.assertEqual(code, 0, res)
        data = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 2)
        self.assertTrue(data["swarm_events"])
        self.assertNotIn("swarm_events", json.loads(env_log.read_text(encoding="utf-8")))

    def test_manual_issue_without_seed_marker_skipped(self):
        self.gh.add_issue(1, title="[A0] ручная", body='<!-- swarm:task {"id":"A0"} -->\n## Цель\nруками',
                          labels=["status:ready"])
        code, res = self.run_cmd("apply", [obj("A0")])
        self.assertEqual(res["created"], [])
        self.assertIn("swarm:seed", res["skipped"][0]["reason"])
        self.assertIn("руками", self.gh.issues[1]["body"])

    def test_race_does_not_duplicate(self):
        orig = self.gh.cli
        state = {"hit": False}

        def racing(*args, **kw):
            if args[:2] == ("issue", "list") and not state["hit"]:
                state["hit"] = True
                self.gh.add_issue(50, title="[A0] Задача A0", body='<!-- swarm:task {"id":"A0"} -->',
                                  labels=["status:ready"])
            return orig(*args, **kw)

        with mock.patch.object(self.gh, "cli", racing):
            code, res = self.run_cmd("apply", [obj("A0"), obj("A1", depends_on=["A0"])])
        self.assertEqual(code, 0, res)
        titles = [i["title"] for i in self.gh.issues.values()]
        self.assertEqual(titles.count("[A0] Задача A0"), 1)
        self.assertEqual([s["id"] for s in res["skipped"]], ["A0"])
        self.assertIn("гонка", res["skipped"][0]["reason"])
        _, a1 = self.by_id("A1")
        self.assertIn("- A0 (#50)", a1["body"])

    def test_race_check_uses_title_search(self):
        self.run_cmd("apply", [obj("ЗР-08")])
        searches = [c for c in self.gh.cli_calls if c[:2] == ("issue", "list")]
        self.assertEqual(len(searches), 1)
        self.assertIn('"[ЗР-08]" in:title', searches[0])
        self.assertIn("all", searches[0])

    def test_unblock_after_dependency_closed(self):
        self.run_cmd("apply")
        a0, _ = self.by_id("A0")
        a1, a1i = self.by_id("A1")
        self.assertIn("status:blocked", a1i["labels"])
        self.close(a0)
        code, res = self.run_cmd("apply")
        self.assertEqual(code, 0, res)
        self.assertEqual([u["id"] for u in res["updated"]], ["A1"])
        self.assertEqual(res["updated"][0]["reason"], "status")
        self.assertIn("status:ready", self.gh.issues[a1]["labels"])
        self.assertNotIn("status:blocked", self.gh.issues[a1]["labels"])
        # закрыт не как completed — зависимость не выполнена
        a2, _ = self.by_id("A5.1")
        zr, _ = self.by_id("ЗР-08")
        self.close(zr, "not_planned")
        self.run_cmd("apply")
        self.assertIn("status:blocked", self.gh.issues[a2]["labels"])

    def test_limit_and_resume(self):
        code, res = self.run_cmd("apply", None, "--limit", "2")
        self.assertEqual(len(res["created"]), 2)
        self.assertEqual(res["deferred"], 4)
        self.assertEqual(len(self.gh.issues), 2)
        code, res = self.run_cmd("apply", None, "--limit", "3")
        self.assertEqual(len(res["created"]), 3)
        code, res = self.run_cmd("apply")
        self.assertEqual(len(self.gh.issues), 6)
        code, res = self.run_cmd("apply")
        self.assertEqual((res["created"], res["updated"], res["unchanged"]), ([], [], 6))
        titles = [i["title"] for i in self.gh.issues.values()]
        self.assertEqual(len(titles), len(set(titles)))

    def test_late_dep_link_fixed_by_second_pass(self):
        # зависимость создана позже зависимого (например, --only), номер подставится при следующем запуске
        self.run_cmd("apply", None, "--only", "2.12", "--allow-missing-deps")
        n, t = self.by_id("2.12")
        self.assertNotIn("(#", t["body"].split("## Зависимости")[1].split("##")[0])
        self.run_cmd("apply")
        a1n, _ = self.by_id("A1")
        self.assertIn(f"- A1 (#{a1n})", self.gh.issues[n]["body"])

    def test_only(self):
        code, res = self.run_cmd("apply", None, "--only", "A0,H-A0")
        self.assertEqual(sorted(c["id"] for c in res["created"]), ["A0", "H-A0"])
        code, res = self.run_cmd("plan", None, "--only", "NOPE")
        self.assertEqual(code, 1)

    def test_missing_dep_blocked_with_flag(self):
        objs = [obj("A1", depends_on=["QQ"])]
        code, res = self.run_cmd("apply", objs)
        self.assertEqual(code, 1)
        self.assertEqual(self.gh.issues, {})
        code, res = self.run_cmd("apply", objs, "--allow-missing-deps")
        self.assertEqual(code, 0, res)
        _, a1 = self.by_id("A1")
        self.assertIn("status:blocked", a1["labels"])
        self.assertTrue(res["warnings"])

    def test_pagination_reads_all_issues(self):
        self.gh.page_size = 2
        self.run_cmd("apply")
        self.assertEqual(len(self.gh.issues), 6)
        code, res = self.run_cmd("apply")
        self.assertEqual((res["created"], res["unchanged"]), ([], 6))
        self.assertEqual(len(self.gh.issues), 6)

    def test_closed_issue_found_by_index_no_duplicate(self):
        self.run_cmd("apply")
        for n in list(self.gh.issues):
            self.close(n)
        code, res = self.run_cmd("apply")
        self.assertEqual(res["created"], [])
        self.assertEqual(len(res["skipped"]), 6)

    def test_secondary_rate_limit_retries(self):
        real_api = self.gh.api
        state = {"n": 0}

        def limited(method, path, fields=None, paginate=False):
            if method == "POST" and path.endswith("/issues") and state["n"] < 2:
                state["n"] += 1
                return 403, {"message": "You have exceeded a secondary rate limit"}, {"retry-after": "7"}
            return real_api(method, path, fields, paginate)

        waits = []
        with mock.patch.object(self.gh, "api", limited), mock.patch.object(ss, "_sleep", waits.append):
            code, res = ss.run(["--config", str(self.cfg_path),
                                *make_args("apply", self.seed_file([obj("A0")]), "--sleep", "1.5")], self.gh)
        self.assertEqual(code, 0, res)
        self.assertEqual(res["retries"], 2)
        self.assertEqual(len(self.gh.issues), 1)
        self.assertEqual(waits[:2], [7.0, 7.0])
        self.assertGreaterEqual(waits[-1], 1.5)

    def test_write_failure_gives_exit_2_with_partial(self):
        self.gh.fail("POST", r"/issues$", 500)
        code, res = self.run_cmd("apply")
        self.assertEqual(code, 2)
        self.assertFalse(res["ok"])
        self.assertTrue(res["errors"])

    def test_read_failure_gives_exit_2(self):
        self.gh.fail("GET", r"/issues$", 500)
        code, res = self.run_cmd("plan")
        self.assertEqual(code, 2)

    def test_slice_events_written(self):
        log = self.dir / "session.json"
        log.write_text(json.dumps({"swarm_events": []}), encoding="utf-8")
        with mock.patch.dict(os.environ, {lib.SESSION_LOG_ENV: str(log)}):
            self.run_cmd("apply", [obj("A0"), obj("A1", depends_on=["A0"])])
        events = json.loads(log.read_text(encoding="utf-8"))["swarm_events"]
        slices = [e for e in events if e["type"] == "slice"]
        self.assertEqual(len(slices), 3)
        self.assertEqual(slices[0]["details"], {"id": "A0", "status": "status:ready"})
        self.assertEqual(slices[-1]["details"]["created"], 2)

    def test_tool_defaults_to_plan_when_flags_only(self):
        code, res = ss.run(["--seed", str(self.seed_file())], self.gh)
        self.assertEqual(code, 0)
        self.assertEqual(res["mode"], "plan")


class TestActiveZones(SeedTestCase):
    """Зона задачи в claimed/in-review может только сужаться, и только без новых конфликтов."""

    def set_status(self, n, status):
        labels = [l for l in self.gh.issues[n]["labels"] if not l.startswith("status:")]
        self.gh.issues[n]["labels"] = labels + [status]

    def test_active_zone_refuses_literal_expansion_and_equivalent_glob(self):
        seed = [obj("A0", files=["sim/x/a?"]), obj("A1", files=["tools/x/**"])]
        self.run_cmd("apply", seed)
        for n in self.gh.issues:
            self.set_status(n, "status:claimed")
        before = copy.deepcopy(self.gh.issues)
        proposed = [obj("A0", files=["sim/x/ab"]), obj("A1", files=["tools/x/*"])]
        code, res = self.run_cmd("apply", proposed, "--narrow-active", "A0,A1")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        self.assertEqual(self.gh.issues, before)

    def test_duplicate_task_id_keeps_active_zone_of_second_issue(self):
        self.run_cmd("apply", [obj("A0", files=[SCENES]), obj("A1", files=["docs/x/**"])])
        n, _ = self.by_id("A0")
        self.set_status(n, "status:claimed")
        duplicate = ss.normalize([obj("A1", files=[SCENE_MASK])])[0]
        self.gh.add_issue(99, ss.render_title(duplicate), ss.render_body(duplicate, {}, "https://x/"),
                          labels=["status:in-review"])
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                code, res = self.run_cmd(cmd, [obj("A0", files=[SCENE])], "--narrow-active", "A0")
                self.assertEqual((code, res["zone_updated"]), (0, []))
                self.assertIn("активной задачей #99", res["skipped"][0]["reason"])

    def test_apply_builds_patch_from_fresh_body_with_checked_criterion(self):
        self.run_cmd("apply", [obj("A0")])
        n, issue = self.by_id("A0")
        self.set_status(n, "status:claimed")
        self.gh.hook("GET", r"/git/matching-refs/", lambda gh: issue.update(
            body=issue["body"].replace("- [ ] критерий A0", "- [x] критерий A0")))
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/**"])], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        self.assertIn("- [x] критерий A0", issue["body"])

    def test_rate_limit_retry_revalidates_current_zone(self):
        self.run_cmd("apply", [obj("A0")])
        n, issue = self.by_id("A0")
        self.set_status(n, "status:claimed")
        actual = issue["body"].replace("sim/x/**", "sim/x/core/**").replace("- [ ]", "- [x]")
        real_api = self.gh.api
        attempts = []

        def limited(method, path, fields=None, paginate=False):
            if method == "PATCH" and path.endswith(f"/issues/{n}"):
                attempts.append(fields)
                if len(attempts) == 1:
                    issue["body"] = actual
                    return 429, {"message": "rate limit"}, {"retry-after": "0"}
            return real_api(method, path, fields, paginate)

        with mock.patch.object(self.gh, "api", limited):
            code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/ui/**"])], "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"], res["retries"]), (0, [], 1))
        self.assertIn("не уже текущей", res["skipped"][0]["reason"])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(issue["body"], actual)

    def test_apply_rechecks_conflict_and_issue_state(self):
        self.run_cmd("apply", [obj("A0", files=[SCENES]), obj("A1", files=[SCENE_MASK])])
        n, issue = self.by_id("A0")
        other, _ = self.by_id("A1")
        self.set_status(n, "status:claimed")
        seed = [obj("A0", files=[SCENE])]
        before = issue["body"]
        self.gh.hook("GET", r"/git/matching-refs/", lambda gh: self.set_status(other, "status:claimed"))
        code, res = self.run_cmd("apply", seed, "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        self.assertIn(f"активной задачей #{other}", res["skipped"][0]["reason"])
        self.set_status(other, "status:ready")
        self.gh.hook("GET", r"/git/matching-refs/", lambda gh: self.close(n))
        code, res = self.run_cmd("apply", seed, "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        self.assertEqual(issue["body"], before)

    def test_ready_issue_claimed_after_snapshot_keeps_holder_progress(self):
        self.run_cmd("apply", [obj("A0")])
        n, issue = self.by_id("A0")
        actual = issue["body"].replace("- [ ]", "- [x]")

        def take_claim(gh):
            self.set_status(n, "status:claimed")
            issue["body"] = actual

        self.gh.hook("GET", r"/git/matching-refs/", take_claim)
        code, res = self.run_cmd("apply", [obj("A0", goal="новая цель")])
        self.assertEqual((code, res["updated"]), (0, []))
        self.assertEqual(issue["body"], actual)

    def test_zone_update_changes_only_real_markers_and_path_list(self):
        self.run_cmd("apply", [obj("A0")])
        n, issue = self.by_id("A0")
        self.set_status(n, "status:claimed")
        body = issue["body"]
        old_seed = body.strip().splitlines()[-1]
        example = f"```md\n{old_seed}\n```"
        body = (" " + body).replace("- `sim/x/**`\n", "- `sim/x/**`\n\nПояснение держателя.\n")
        body = body.replace("- [ ] критерий A0", f"- [x] критерий A0\n\n{example}")
        issue["body"] = body.replace("\n", "\r\n")
        proposed = ss.normalize([obj("A0", files=["sim/x/core/Foo.cs"])])[0]
        expected = body.replace(ss.task_marker(ss.normalize([obj("A0")])[0]), ss.task_marker(proposed), 1)
        expected = expected.replace("- `sim/x/**`", "- `sim/x/core/Foo.cs`", 1)
        expected = expected[:expected.rindex(old_seed)] + lib.render_marker(
            "seed", {"hash": ss.object_hash(proposed)}) + "\n"
        code, res = self.run_cmd("apply", [proposed], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        self.assertEqual(issue["body"], expected.replace("\n", "\r\n"))
        self.assertEqual(lib.parse_task_meta(issue["body"])["files"], proposed["files"])

    def test_zone_update_does_not_report_success_for_unchanged_marker_in_response(self):
        self.run_cmd("apply", [obj("A0")])
        n, issue = self.by_id("A0")
        self.set_status(n, "status:claimed")
        real_api = self.gh.api

        def ignore_patch(method, path, fields=None, paginate=False):
            if method == "PATCH" and path.endswith(f"/issues/{n}"):
                return 200, copy.deepcopy(issue), {}
            return real_api(method, path, fields, paginate)

        with mock.patch.object(self.gh, "api", ignore_patch):
            code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/**"])], "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (2, []))
        self.assertEqual(lib.parse_task_meta(issue["body"])["files"], ["sim/x/**"])

    def test_target_repo_uses_label_when_task_marker_omits_repo(self):
        seed = [obj("A0", repo="base"), obj("A1", files=["sim/x/core/**"])]
        self.run_cmd("apply", seed)
        n, issue = self.by_id("A0")
        other, _ = self.by_id("A1")
        self.set_status(n, "status:claimed")
        self.set_status(other, "status:claimed")
        issue["body"] = issue["body"].replace('"repo":"base",', "", 1)
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                code, res = self.run_cmd(cmd, [obj("A0", repo="base", files=["sim/x/core/Foo.cs"])], "--narrow-active", "A0")
                self.assertEqual(code, 0, res)
                self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])

    def test_batch_narrows_both_zones_after_first_update_releases_overlap(self):
        self.run_cmd("apply", [obj("A0"), obj("A1", files=["sim/x/core/**"])])
        for n in self.gh.issues:
            self.set_status(n, "status:claimed")
        proposed = [obj("A0", files=["sim/x/ui/**"]), obj("A1", files=["sim/x/core/Foo.cs"])]
        code, res = self.run_cmd("apply", proposed, "--narrow-active", "A0,A1")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0", "A1"])
        for task in proposed:
            _, issue = self.by_id(task["id"])
            self.assertEqual(lib.parse_task_meta(issue["body"])["files"], task["files"])

    def test_claimed_zone_is_narrowed_and_hash_kept(self):
        self.run_cmd("apply", [obj("A0", files=["sim/x/**"])])
        n, _ = self.by_id("A0")
        self.set_status(n, "status:claimed")
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/Foo.cs"])], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        self.assertEqual(res["skipped"], [])
        body = self.gh.issues[n]["body"]
        self.assertEqual(lib.parse_task_meta(body)["files"], ["sim/x/core/Foo.cs"])
        self.assertIn("## Зона файлов\n- `sim/x/core/Foo.cs`\n", body)
        self.assertEqual(lib.parse_marker(body, "seed", "last")["hash"],
                         ss.object_hash(ss.normalize([obj("A0", files=["sim/x/core/Foo.cs"])])[0]))
        # повторный apply: зона уже сужена — обычный пропуск, тело не меняется
        before = body
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/Foo.cs"])], "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        self.assertIn("status:claimed", res["skipped"][0]["reason"])
        self.assertEqual(self.gh.issues[n]["body"], before)

    def test_narrowing_keeps_claimant_edits_and_leaves_stale_hash(self):
        self.run_cmd("apply", [obj("A0", files=["tools/x/**"], goal="прежняя цель")])
        n, _ = self.by_id("A0")
        self.set_status(n, "status:claimed")
        self.gh.issues[n]["body"] = ss.replace_section(self.gh.issues[n]["body"], "Заметки",
                                                      "прогресс держателя клейма")
        code, res = self.run_cmd("apply", [obj("A0", files=["tools/x/swarm_seed.py"], goal="новая цель")], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        body = self.gh.issues[n]["body"]
        self.assertEqual(lib.parse_task_meta(body)["files"], ["tools/x/swarm_seed.py"])
        self.assertIn("прогресс держателя клейма", body)
        self.assertNotIn("новая цель", body)  # цель активной задачи seed не переписывает
        self.assertIn("прежняя цель", body)
        # прочие расхождения с seed остались: хэш снимка не подделываем — следующая нарезка увидит дрейф
        self.assertNotEqual(lib.parse_marker(body, "seed", "last")["hash"],
                            ss.object_hash(ss.normalize([obj("A0", files=["tools/x/swarm_seed.py"],
                                                               goal="новая цель")])[0]))

    def test_zone_widening_on_active_task_refused(self):
        self.run_cmd("apply", [obj("A0", files=["sim/x/core/**"])])
        n, _ = self.by_id("A0")
        self.set_status(n, "status:in-review")
        before = copy.deepcopy(self.gh.issues[n])
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/**"])], "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        self.assertIn("не уже текущей", res["skipped"][0]["reason"])
        self.assertEqual(self.gh.issues[n], before)

    def test_zone_narrow_refused_when_conflicts_with_active_task(self):
        seed = [obj("A0", files=[SCENES]), obj("A1", files=[SCENE_MASK])]
        self.run_cmd("apply", seed)
        a0, _ = self.by_id("A0")
        a1, _ = self.by_id("A1")
        self.set_status(a0, "status:claimed")
        self.set_status(a1, "status:in-review")
        before = copy.deepcopy(self.gh.issues[a0])
        code, res = self.run_cmd("apply", [obj("A0", files=[SCENE]), seed[1]], "--narrow-active", "A0")
        self.assertEqual((code, res["zone_updated"]), (0, []))
        reason = next(s["reason"] for s in res["skipped"] if s["id"] == "A0")
        self.assertIn(f"пересекается с активной задачей #{a1}", reason)
        self.assertEqual(self.gh.issues[a0], before)

    def test_zone_narrow_allowed_when_only_text_files_overlap(self):
        # SW-ZONES: пересечение текстовых путей не замок — сужение разрешено
        seed = [obj("A0", files=["sim/x/**"]), obj("A1", files=["sim/x/core/**"])]
        self.run_cmd("apply", seed)
        a0, _ = self.by_id("A0")
        a1, _ = self.by_id("A1")
        self.set_status(a0, "status:claimed")
        self.set_status(a1, "status:in-review")
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/Foo.cs"]), seed[1]], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])

    def test_zone_narrow_allowed_when_disjoint_from_active(self):
        seed = [obj("A0", files=["sim/x/**"]), obj("A1", files=["sim/x/core/**"])]
        self.run_cmd("apply", seed)
        a0, _ = self.by_id("A0")
        a1, _ = self.by_id("A1")
        self.set_status(a0, "status:claimed")
        self.set_status(a1, "status:in-review")
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/ui/**"]), seed[1]], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        self.assertEqual(lib.parse_task_meta(self.gh.issues[a0]["body"])["files"], ["sim/x/ui/**"])

    def test_zone_in_other_repo_is_not_a_conflict(self):
        seed = [obj("A0", files=["sim/x/**"]), obj("A1", files=["sim/x/core/**"], repo="base")]
        self.run_cmd("apply", seed)
        a0, _ = self.by_id("A0")
        a1, _ = self.by_id("A1")
        self.set_status(a0, "status:claimed")
        self.set_status(a1, "status:in-review")
        code, res = self.run_cmd("apply", [obj("A0", files=["sim/x/core/Foo.cs"]), seed[1]], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])

    def test_plan_does_not_write_zone(self):
        self.run_cmd("apply", [obj("A0", files=["sim/x/**"])])
        n, _ = self.by_id("A0")
        self.set_status(n, "status:claimed")
        before = copy.deepcopy(self.gh.issues[n])
        code, res = self.run_cmd("plan", [obj("A0", files=["sim/x/core/Foo.cs"])], "--narrow-active", "A0")
        self.assertEqual(code, 0, res)
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
        self.assertEqual(self.gh.issues[n], before)

    def test_active_zone_requires_explicit_id_for_plan_and_apply(self):
        self.run_cmd("apply", [obj("A0"), obj("A1", files=["tools/x/**"])])
        for n in self.gh.issues:
            self.set_status(n, "status:claimed")
        proposed = [obj("A0", files=["sim/x/ui/**"]), obj("A1", files=["tools/x/core/**"])]
        before = copy.deepcopy(self.gh.issues)
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                code, res = self.run_cmd(cmd, proposed)
                self.assertEqual((code, res["zone_updated"]), (0, []))
                self.assertTrue(all("зона расходится с seed, нужен --narrow-active" in s["reason"]
                                    for s in res["skipped"]))
                self.assertEqual(self.gh.issues, before)
                code, res = self.run_cmd(cmd, proposed, "--narrow-active", "A0")
                self.assertEqual(code, 0, res)
                self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0"])
                self.assertEqual([s["id"] for s in res["skipped"]], ["A1"])

    def test_unchanged_seed_preserves_holder_expansion_even_with_flag(self):
        seed = [obj("A0", files=["sim/x/core/**"])]
        self.run_cmd("apply", seed)
        n, issue = self.by_id("A0")
        self.set_status(n, "status:claimed")
        issue["body"] = issue["body"].replace("sim/x/core/**", "sim/x/**")
        before = copy.deepcopy(issue)
        self.assertEqual(ss.parse_marker(issue["body"], "seed", "last")["hash"],
                         ss.object_hash(ss.normalize(seed)[0]))
        for cmd in ("plan", "apply"):
            for flags in ((), ("--narrow-active", "A0")):
                with self.subTest(cmd=cmd, flags=flags):
                    code, res = self.run_cmd(cmd, seed, *flags)
                    self.assertEqual((code, res["zone_updated"]), (0, []))
                    self.assertEqual(issue, before)
                    if flags:
                        self.assertIn("seed не менялся", res["skipped"][0]["reason"])

    def test_narrow_active_accepts_comma_lists_and_repeated_flags(self):
        self.run_cmd("apply", [obj(f"A{i}", files=[f"part{i}/x/**"]) for i in range(3)])
        for n in self.gh.issues:
            self.set_status(n, "status:claimed")
        proposed = [obj(f"A{i}", files=[f"part{i}/x/core/**"]) for i in range(3)]
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                code, res = self.run_cmd(cmd, proposed, "--narrow-active", " A0, A1 ",
                                         "--narrow-active", "A2,A0")
                self.assertEqual(code, 0, res)
                self.assertEqual([z["id"] for z in res["zone_updated"]], ["A0", "A1", "A2"])

    def test_narrow_active_rejects_empty_or_unknown_ids(self):
        for cmd in ("plan", "apply"):
            for value in ("", "A0,", ",A0", "A0,,A1", "NOPE"):
                with self.subTest(cmd=cmd, value=value):
                    code, res = self.run_cmd(cmd, [obj("A0")], "--narrow-active", value)
                    self.assertEqual(code, 1, res)
                    self.assertIn("--narrow-active", res["errors"][0])
                    self.assertEqual(self.gh.issues, {})


class TestExport(SeedTestCase):
    def test_export_roundtrip_validates_and_matches(self):
        self.run_cmd("apply")
        out = self.dir / "export.json"
        code, res = ss.run(["export", "--out", str(out)], self.gh)
        self.assertEqual(code, 0, res)
        self.assertEqual(res["count"], 6)
        code, res = ss.run(make_args("validate", out))
        self.assertEqual(code, 0, res)
        exported = {o["id"]: o for o in json.loads(out.read_text(encoding="utf-8"))["tasks"]}
        original = {o["id"]: o for o in ss.normalize(copy.deepcopy(SEED))}
        for oid, o in original.items():
            e = exported[oid]
            for key in ("title", "type", "milestone", "track", "repo", "source", "depends_on", "files",
                        "unity_editor", "role", "size", "for", "priority", "goal", "acceptance", "evidence"):
                if o["type"] == "human" and key in ("depends_on", "files", "role", "size"):
                    continue
                self.assertEqual(e[key], o[key], f"{oid}.{key}")
        h = exported["H-A0"]
        self.assertEqual(h["tried"], SEED[-1]["tried"])
        self.assertEqual(h["human_reason"], "секрет")
        self.assertEqual(h["blocks"], ["2.12"])
        # экспорт, поданный в apply, ничего не меняет у человека-задачи с теми же полями
        self.assertEqual(ss.object_hash(ss.normalize([exported["A1"]])[0]), ss.object_hash(original["A1"]))

    def test_export_includes_closed(self):
        self.run_cmd("apply", [obj("A0")])
        n, _ = self.by_id("A0")
        self.close(n)
        out = self.dir / "e.json"
        ss.run(["export", "--out", str(out)], self.gh)
        t = json.loads(out.read_text(encoding="utf-8"))["tasks"]
        self.assertEqual(t[0]["issue_state"], "closed")


class TestSlicingFreeze(SeedTestCase):
    def setUp(self):
        super().setUp()
        self.frozen_cfg = self.write_config({"frozen": True, "reason": "заморозка нарезки"}, "frozen.json")

    def test_apply_blocks_new_tasks_before_first_post(self):
        code, res = self.run_cmd("apply", [obj("A0")], "--config", str(self.frozen_cfg))
        self.assertEqual(code, ss.EXIT_INVALID, res)
        self.assertEqual(res["created"], [])
        self.assertEqual(self.gh.issues, {})
        self.assertFalse([c for c in self.gh.calls if c[0] != "GET"])
        self.assertIn("slicing_frozen", res["errors"][0])
        self.assertIn("--allow-while-frozen", res["errors"][0])

    def test_apply_allow_while_frozen_creates_tasks(self):
        code, res = self.run_cmd("apply", [obj("A0")], "--config", str(self.frozen_cfg), "--allow-while-frozen")
        self.assertEqual(code, 0, res)
        self.assertEqual([c["id"] for c in res["created"]], ["A0"])

    def test_apply_updates_existing_and_narrow_active_without_flag(self):
        self.run_cmd("apply", [obj("A0"), obj("A1", files=["sim/x/**"])])
        a1, _ = self.by_id("A1")
        self.gh.issues[a1]["labels"] = [l for l in self.gh.issues[a1]["labels"] if l != "status:ready"] + ["status:claimed"]
        proposed = [obj("A0", goal="Обновлённая цель"), obj("A1", files=["sim/x/core/Foo.cs"])]
        code, res = self.run_cmd("apply", proposed, "--config", str(self.frozen_cfg), "--narrow-active", "A1")
        self.assertEqual(code, 0, res)
        self.assertEqual([u["id"] for u in res["updated"]], ["A0"])
        self.assertEqual([z["id"] for z in res["zone_updated"]], ["A1"])

    def test_limit_zero_mixed_seed_updates_existing_without_freeze_block(self):
        self.run_cmd("apply", [obj("A0"), obj("A1", files=["sim/x/**"])])
        a1, _ = self.by_id("A1")
        self.gh.issues[a1]["labels"] = [l for l in self.gh.issues[a1]["labels"] if l != "status:ready"] + ["status:claimed"]
        proposed = [obj("A0", goal="Обновлённая цель"), obj("A1", files=["sim/x/core/Foo.cs"]), obj("A2")]
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                self.gh.calls.clear()
                code, res = self.run_cmd(cmd, proposed, "--config", str(self.frozen_cfg),
                                         "--limit", "0", "--narrow-active", "A1")
                self.assertEqual(code, 0, res)
                self.assertEqual(res["created"], [])
                self.assertEqual(res["deferred"], 1)
                self.assertFalse(any("slicing_frozen" in w for w in res["warnings"]), res["warnings"])
                self.assertFalse([c for c in self.gh.calls if c[0] == "POST"])
                self.assertEqual([u["id"] for u in res["updated"]], ["A0"])
                self.assertEqual([z["id"] for z in res["zone_updated"]], ["A1"])
        with self.assertRaises(KeyError):
            self.by_id("A2")
        self.assertIn("Обновлённая цель", self.gh.issues[self.by_id("A0")[0]]["body"])

    def test_positive_limit_with_new_task_still_blocks_before_post(self):
        self.run_cmd("apply", [obj("A0")])
        self.gh.calls.clear()
        code, res = self.run_cmd("apply", [obj("A0", goal="Обновлённая цель"), obj("A2")],
                                 "--config", str(self.frozen_cfg), "--limit", "1")
        self.assertEqual(code, ss.EXIT_INVALID, res)
        self.assertIn("slicing_frozen", res["errors"][0])
        self.assertFalse([c for c in self.gh.calls if c[0] != "GET"])

    def test_plan_when_frozen_returns_status_and_warning_only_for_new_tasks(self):
        code, res = self.run_cmd("plan", [obj("A0")], "--config", str(self.frozen_cfg))
        self.assertEqual(code, 0, res)
        self.assertTrue(res["slicing_frozen"])
        self.assertEqual(res["slicing_frozen_reason"], "заморозка нарезки")
        self.assertTrue(any("slicing_frozen" in w for w in res["warnings"]), res["warnings"])
        self.assertFalse([c for c in self.gh.calls if c[0] != "GET"])

        self.run_cmd("apply", [obj("A0")])
        code, res = self.run_cmd("plan", [obj("A0")], "--config", str(self.frozen_cfg))
        self.assertEqual(code, 0, res)
        self.assertTrue(res["slicing_frozen"])
        self.assertFalse(any("slicing_frozen" in w for w in res["warnings"]), res["warnings"])

    def test_invalid_slicing_config_returns_exit_invalid(self):
        bad_cfg = self.write_config({"frozen": "yes"}, "bad.json")
        for cmd in ("plan", "apply"):
            with self.subTest(cmd=cmd):
                code, res = self.run_cmd(cmd, [obj("A0")], "--config", str(bad_cfg))
                self.assertEqual(code, ss.EXIT_INVALID, res)
                self.assertTrue(res["errors"])


if __name__ == "__main__":
    unittest.main()
