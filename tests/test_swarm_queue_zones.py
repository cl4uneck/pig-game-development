import contextlib
import io
import unittest

from tests.test_swarm_queue import C, CFG, L, cand, codes, issue, pr, refused, run, snap, sq  # noqa: I001

lib = sq.lib


BASE = CFG["repos"]["base"]
DEV = CFG["repos"]["development"]
INDEX = "decisions/README.md"
# Индекс, объявленный несливаемым: на нём проверяется исключение append-only индексов.
CFG_INDEX = {**CFG, "zones": {**CFG["zones"], "exclusive_globs": [*CFG["zones"]["exclusive_globs"], INDEX]}}


class TestQueueZones(unittest.TestCase):
    def next_tasks(self, issues, *args, cfg=None, prs=()):
        code, result = run(["next", "--handle", L, *args], snap(issues, prs=prs), cfg)
        self.assertEqual(code, 0)
        return result

    def assert_conflict(self, result, candidate, blocker, candidate_path, active_path):
        row = refused(result, candidate)
        self.assertIn({"code": "file_zone_conflict", "detail": blocker}, row["reasons"])
        self.assertEqual(row["file_zone_conflict"], {
            "issue": blocker, "candidate_path": candidate_path, "active_path": active_path,
        })

    def test_batch_checks_active_and_selected_zones_in_priority_order(self):
        issues = [
            issue(1, "CONFLICT", files=["game/Assets/Scenes/Farm.unity"]),
            issue(2, "PRIORITY", labels=["prio:1"], files=["game/Assets/Scenes/*.unity"]),
            issue(3, "INDEPENDENT", files=["design/guide.md"]),
            issue(4, "CLAIMED", status="status:claimed", files=["Assets/**/*.prefab"]),
            issue(5, "REVIEW", status="status:in-review", files=["ProjectSettings/TagManager.asset"]),
            issue(6, "CLAIMED_CONFLICT", files=["Assets/Pigs/Pig.prefab"]),
            issue(7, "REVIEW_CONFLICT", files=["ProjectSettings/**"]),
            issue(8, "NEXT", files=["docs/guide.md"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "2")
        self.assertEqual(cand(result), [2, 3])
        self.assert_conflict(result, 1, 2, "game/Assets/Scenes/Farm.unity", "game/Assets/Scenes/*.unity")
        self.assert_conflict(result, 6, 4, "Assets/Pigs/Pig.prefab", "Assets/**/*.prefab")
        self.assert_conflict(result, 7, 5, "ProjectSettings/**", "ProjectSettings/TagManager.asset")

    def test_only_selected_tasks_consume_unity_slots(self):
        issues = [
            issue(1, "FIRST", files=["Assets/*.unity"]),
            issue(2, "ZONE_CONFLICT", files=["Assets/First.unity"], unity_editor=True),
            issue(3, "USES_SLOT", files=["Other/First.unity"], unity_editor=True),
            issue(4, "NO_SLOT", files=["Other/Second.unity"], labels=["unity-editor"]),
            issue(5, "NO_EDITOR", files=["tools/build.py"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "4", "--unity-slots-free", "1")
        self.assertEqual(cand(result), [1, 3, 5])
        self.assert_conflict(result, 2, 1, "Assets/First.unity", "Assets/*.unity")
        self.assertNotIn("no_unity_slot", codes(refused(result, 2)))
        self.assertEqual(codes(refused(result, 4)), ["no_unity_slot"])

    def test_legacy_list_for_default_and_one_slot(self):
        issues = [
            issue(1, "FIRST", files=["tools/a.py"], unity_editor=True),
            issue(2, "SECOND", files=["tools/a.py"], unity_editor=True),
        ]
        default = self.next_tasks(issues, "--unity-slots-free", "1")
        explicit = self.next_tasks(issues, "--unity-slots-free", "1", "--parallel-slots", "1")
        self.assertEqual(default, explicit)
        self.assertEqual(cand(explicit), [1, 2])

    def test_batch_respects_max_and_session_cap(self):
        issues = [issue(n, f"T{n}") for n in range(1, 9)]
        self.assertEqual(cand(self.next_tasks(issues, "--parallel-slots", "20")), list(range(1, 7)))
        self.assertEqual(cand(self.next_tasks(issues, "--parallel-slots", "4", "--max", "2")), [1, 2])
        self.assertEqual(cand(self.next_tasks(issues, "--parallel-slots", "4", "--max", "0")), [])

    def test_nonpositive_parallel_slots_rejected(self):
        for slots in ("0", "-1"):
            with self.subTest(slots=slots), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    run(["next", "--handle", L, "--parallel-slots", slots], snap())
                self.assertEqual(error.exception.code, 2)

    def test_append_only_index_allowed_against_active_and_within_batch(self):
        issues = [
            issue(1, "ACTIVE", status="status:in-review", repo=BASE, files=["decisions/a.md", INDEX],
                  index_appends={INDEX: ["ADR-020"]}),
            issue(2, "READY", repo="base", files=["decisions/b.md", r".\decisions\README.md"],
                  index_appends={INDEX: ["ADR-021"]}),
            issue(3, "ALSO_READY", repo="base", files=["decisions/c.md", INDEX],
                  index_appends={INDEX: ["ADR-022"]}),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "2", cfg=CFG_INDEX)
        self.assertEqual(cand(result), [2, 3])
        self.assertNotIn("file_zone_conflict", codes(refused(result, 1)))

    def test_index_edits_and_overlapping_append_keys_block(self):
        for first_keys, second_keys in (
            (None, None),
            ({INDEX: ["ADR-020"]}, None),
            (None, {INDEX: ["ADR-021"]}),
            ({INDEX: ["ADR-020", "ADR-021"]}, {INDEX: [" adr-021 ", "ADR-022"]}),
            ({INDEX: ["ADR-020"]}, {INDEX: "ADR-021"}),
            ({INDEX: ["ADR-020"]}, {INDEX: [" "]}),
        ):
            for active in (True, False):
                with self.subTest(first_keys=first_keys, second_keys=second_keys, active=active):
                    issues = [
                        issue(1, "FIRST", status="status:in-review" if active else "status:ready",
                              repo="base", files=[INDEX, "decisions/a.md"], index_appends=first_keys),
                        issue(2, "SECOND", repo="base", files=[INDEX, "decisions/b.md"],
                              index_appends=second_keys),
                    ]
                    args = () if active else ("--parallel-slots", "2")
                    result = self.next_tasks(issues, *args, cfg=CFG_INDEX)
                    self.assertEqual(cand(result), [] if active else [1])
                    self.assert_conflict(result, 2, 1, INDEX, INDEX)
                    # по умолчанию текстовый индекс несливаемым не считается и не блокирует
                    self.assertEqual(cand(self.next_tasks(issues, *args)), [2] if active else [1, 2])

    def test_broad_zone_is_plan_not_lock(self):
        # Широкая маска не считается несливаемой даже при несливаемом индексе: сцены, префабы
        # и индекс задача обязана перечислять в зоне явно.
        issues = [
            issue(1, "DECISIONS", status="status:claimed", repo="base", files=["decisions/**"]),
            issue(2, "INDEX_ONLY", repo="base", files=[INDEX, "design/other.md"],
                  index_appends={INDEX: ["ADR-021"]}),
            issue(3, "SHARED", repo="base", files=["./decisions/new.md", INDEX]),
            issue(4, "DEVELOPMENT", files=["decisions/new.md"]),
            issue(5, "GLOB", repo="base", files=["decisions/*.md"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "4", cfg=CFG_INDEX)
        self.assertEqual(cand(result), [2, 4, 5])
        # явный несливаемый индекс без `index_appends` всё ещё конфликтует внутри пакета
        self.assert_conflict(result, 3, 2, INDEX, INDEX)

    def test_same_main_file_still_blocks_after_shared_index(self):
        issues = [
            issue(1, "FIRST", repo="base", files=[INDEX, "design/Shared.prefab"],
                  index_appends={INDEX: ["ADR-020"]}),
            issue(2, "SAME_MAIN", repo="base", files=[INDEX, "design/Shared.prefab"],
                  index_appends={INDEX: ["ADR-021"]}),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "2", cfg=CFG_INDEX)
        self.assertEqual(cand(result), [1])
        self.assert_conflict(result, 2, 1, "design/Shared.prefab", "design/Shared.prefab")

    def test_index_setting_is_optional_and_scoped_to_repo(self):
        legacy_cfg = {k: v for k, v in CFG_INDEX.items() if k != "append_only_index_paths"}
        for repo, cfg in (("base", legacy_cfg), ("development", CFG_INDEX)):
            with self.subTest(repo=repo):
                issues = [
                    issue(1, "ACTIVE", status="status:claimed", repo=repo, files=[INDEX],
                          index_appends={INDEX: ["ADR-020"]}),
                    issue(2, "READY", repo=repo, files=[INDEX], index_appends={INDEX: ["ADR-021"]}),
                ]
                result = self.next_tasks(issues, cfg=cfg)
                self.assertEqual(cand(result), [])
                self.assert_conflict(result, 2, 1, INDEX, INDEX)

    def test_custom_index_glob_cannot_exempt_unity_files(self):
        cfg = {**CFG, "append_only_index_paths": {DEV: ["**/README.md", "**"]}}
        for pattern, path in (
            ("Assets/**/*.unity", "Assets/Level.unity"),
            ("Assets/*.prefab", "Assets/Unit.prefab"),
            ("Assets/**/*.asset", "Assets/Settings.asset"),
            ("ProjectSettings/**", r".\ProjectSettings\Settings.txt"),
            ("Unity/ProjectSettings/**", "Unity/ProjectSettings/Settings.txt"),
        ):
            with self.subTest(path=path):
                issues = [
                    issue(1, "ACTIVE", status="status:in-review", files=[pattern, "Assets/**"],
                          index_appends={path.removeprefix(".\\").replace("\\", "/"): ["a"],
                                         "Assets/README.md": ["a"]}),
                    issue(2, "UNITY", files=[path],
                          index_appends={path.removeprefix(".\\").replace("\\", "/"): ["b"]}),
                    issue(3, "INDEX", files=["Assets/README.md"], index_appends={"Assets/README.md": ["b"]}),
                ]
                result = self.next_tasks(issues, "--parallel-slots", "2", cfg=cfg)
                self.assertEqual(cand(result), [3])
                self.assert_conflict(result, 2, 1, path, pattern)

    def test_recursive_glob_with_character_class_blocks_direct_and_nested_scenes(self):
        pattern = "game/Assets/**/[LS]evel.unity"
        direct = "game/Assets/Level.unity"
        nested = "game/Assets/Scenes/Level.unity"
        issues = [
            issue(1, "FIRST", files=[pattern]),
            issue(2, "DIRECT", files=[direct]),
            issue(3, "NESTED", files=[nested]),
            issue(4, "UNRELATED", files=["game/Assets/Other.unity"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "3")
        self.assertEqual(cand(result), [1, 4])
        self.assert_conflict(result, 2, 1, direct, pattern)
        self.assert_conflict(result, 3, 1, nested, pattern)


class TestExclusiveRule(unittest.TestCase):
    """SW-ZONES (14.12.2026): параллельную работу блокируют только несливаемые файлы Unity."""

    def test_pairs(self):
        globs = lib.exclusive_globs(CFG)
        cases = [
            # широкие и текстовые маски — план, не замок
            ("game/**", "game/Assets/Net/**", False), ("tools/**", "tools/checks/unity_gate.py", False),
            ("sim/Sim.Core/**", "sim/Sim.Core/Herd/**", False), ("game/**", "game/Assets/Scenes/Main.unity", False),
            ("game/Assets/Scenes", "game/Assets/Scenes/Main.unity", False), ("tools/a.py", "tools/a.py", False),
            # явные несливаемые файлы и маски, ограниченные ими
            ("game/Assets/Scenes/Main.unity", "game/Assets/Scenes/Main.unity", True),
            ("game/Assets/Scenes/Main.unity", "game/Assets/**/*.unity", True),
            ("game/Assets/Pigs/Pig.prefab", "game/Assets/Pigs/*.prefab", True),
            ("game/ProjectSettings/**", "game/ProjectSettings/TagManager.asset", True),
            ("game/ProjectSettings", "game/ProjectSettings/InputManager.asset", True),
            ("game/Assets/Data/Herd.asset", "**/*.asset", True),
            # разные файлы и разные расширения не пересекаются
            ("game/Assets/Scenes/Main.unity", "game/Assets/Scenes/Farm.unity", False),
            ("**/*.unity", "**/*.prefab", False), ("game/Assets/**/*.unity", "game/Assets/**/*.asset", False),
            # логические замки `ext:` — точное равенство
            ("ext:замок", "ext:замок", True), ("ext:замок", "ext:другой", False), ("ext:замок", "tools/**", False),
        ]
        for a, b, want in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(lib.exclusive_overlap(a, b, globs), want)
                self.assertEqual(lib.exclusive_overlap(b, a, globs), want)

    def test_config_without_zones_uses_defaults(self):
        legacy = {k: v for k, v in CFG.items() if k != "zones"}
        self.assertEqual(lib.exclusive_globs(legacy), list(lib.DEFAULT_EXCLUSIVE_GLOBS))
        self.assertEqual(lib.in_review_grace_minutes(legacy), lib.DEFAULT_IN_REVIEW_GRACE_MINUTES)
        self.assertTrue(lib.zones_conflict(["a/B.unity"], ["a/*.unity"], legacy))
        self.assertFalse(lib.zones_conflict(["game/**"], ["game/Assets/Net/**"], legacy))
        self.assertEqual(CFG["limits"]["queue_min_ready"], 15)

    def test_broad_ready_zone_not_blocked_by_narrow_active(self):
        # Снимок 14.12.2026: `game/**` и `tools/**` у ready-задач против узких зон задач в работе
        issues = [
            issue(1, "NET", status="status:in-review", files=["game/Assets/Net/**"]),
            issue(2, "GATE", status="status:claimed", files=["tools/checks/unity_gate.py"]),
            issue(3, "GAME", files=["game/**"]),
            issue(4, "TOOLS", files=["tools/**"]),
        ]
        result = run(["next", "--handle", L, "--parallel-slots", "4"], snap(issues, prs=[pr(9, C, issue_n=1)]))[1]
        self.assertEqual(cand(result), [3, 4])

    def test_in_review_zone_is_pr_files(self):
        declared = issue(1, "REVIEW", status="status:in-review", files=["game/Assets/Scenes/*.unity"])
        scene = issue(2, "SCENE", files=["game/Assets/Scenes/Main.unity"])
        # PR меняет только текст: объявленная сцена больше не держит зону
        narrow = pr(9, C, issue_n=1, files=["game/Assets/Scripts/Herd.cs"])
        self.assertEqual(cand(run(["next", "--handle", L], snap([declared, scene], prs=[narrow]))[1]), [2])
        # без открытого PR — объявленная зона
        res = run(["next", "--handle", L], snap([declared, scene]))[1]
        self.assertEqual(refused(res, 2)["file_zone_conflict"]["issue"], 1)
        # PR, связанный через `Refs`, меняет сцену вне объявленной зоны: держит её он
        text_zone = issue(3, "TEXT", status="status:in-review", files=["tools/a.py"])
        refs_pr = {**pr(10, C, files=["game/Assets/Scenes/Main.unity"]), "body": f"Refs {CFG['queue_repo']}#3"}
        res = run(["next", "--handle", L], snap([text_zone, scene], prs=[refs_pr]))[1]
        self.assertEqual(refused(res, 2)["file_zone_conflict"],
                         {"issue": 3, "pr": 10, "candidate_path": "game/Assets/Scenes/Main.unity",
                          "active_path": "game/Assets/Scenes/Main.unity"})
        # то же для claimed с открытым PR; в depth — та же активная зона
        claimed = issue(1, "REVIEW", status="status:claimed", files=["game/Assets/Scenes/*.unity"])
        depth = run(["depth"], snap([claimed, scene], prs=[narrow]))[1]
        self.assertEqual(depth["available"], 1)

    def test_pr_in_other_repo_uses_pr_repo(self):
        active = issue(1, "REVIEW", status="status:in-review", files=["tools/a.py"])
        scene = issue(2, "SCENE", files=["game/Assets/Scenes/Main.unity"])
        base_pr = pr(9, C, issue_n=1, repo=BASE, files=["game/Assets/Scenes/Main.unity"])
        self.assertEqual(cand(run(["next", "--handle", L], snap([active, scene], prs=[base_pr]))[1]), [2])

    def test_review_queue_blocks_counts_zone(self):
        active = issue(1, "REVIEW", status="status:in-review", files=["game/Assets/Scenes/*.unity"])
        dependent = issue(2, "DEP", status="status:blocked", deps=["REVIEW"])
        scene = issue(3, "SCENE", files=["game/Assets/Scenes/Main.unity"])
        prefab = issue(4, "PREFAB", files=["game/Assets/Pig.prefab"])
        text = issue(5, "TEXT", files=["game/Assets/Scenes/Readme.md"])
        prs = [pr(9, C, issue_n=1, task_id="REVIEW", files=["game/Assets/Scenes/Main.unity", "tools/a.py"])]
        code, res = run(["review-queue", "--handle", L], snap([active, dependent, scene, prefab, text], prs=prs))
        self.assertEqual(code, 0)
        self.assertEqual(res["prs"][0]["blocks"], 2)  # одна зависимость + одна задача по сцене
        q = sq.Queue(snap([active, scene, prefab, text], prs=prs), CFG)
        self.assertEqual(sq.zone_blocked(q, prs[0]), 1)


if __name__ == "__main__":
    unittest.main()
