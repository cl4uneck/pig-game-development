import contextlib
import io
import unittest

from tests.test_swarm_queue import CFG, L, cand, codes, issue, refused, run, snap


BASE = CFG["repos"]["base"]
DEV = CFG["repos"]["development"]
INDEX = "decisions/README.md"


class TestQueueZones(unittest.TestCase):
    def next_tasks(self, issues, *args, cfg=None):
        code, result = run(["next", "--handle", L, *args], snap(issues), cfg)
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
            issue(1, "CONFLICT", files=["tools/lib.py"]),
            issue(2, "PRIORITY", labels=["prio:1"], files=["tools/**"]),
            issue(3, "INDEPENDENT", files=["design/guide.md"]),
            issue(4, "CLAIMED", status="status:claimed", files=["Assets/**"]),
            issue(5, "REVIEW", status="status:in-review", files=["sim/state.py"]),
            issue(6, "CLAIMED_CONFLICT", files=["Assets/Level.unity"]),
            issue(7, "REVIEW_CONFLICT", files=["sim/state.py"]),
            issue(8, "NEXT", files=["docs/guide.md"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "2")
        self.assertEqual(cand(result), [2, 3])
        self.assert_conflict(result, 1, 2, "tools/lib.py", "tools/**")
        self.assert_conflict(result, 6, 4, "Assets/Level.unity", "Assets/**")
        self.assert_conflict(result, 7, 5, "sim/state.py", "sim/state.py")

    def test_only_selected_tasks_consume_unity_slots(self):
        issues = [
            issue(1, "FIRST", files=["Assets/**"]),
            issue(2, "ZONE_CONFLICT", files=["Assets/First.unity"], unity_editor=True),
            issue(3, "USES_SLOT", files=["Other/First.unity"], unity_editor=True),
            issue(4, "NO_SLOT", files=["Other/Second.unity"], labels=["unity-editor"]),
            issue(5, "NO_EDITOR", files=["tools/build.py"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "4", "--unity-slots-free", "1")
        self.assertEqual(cand(result), [1, 3, 5])
        self.assert_conflict(result, 2, 1, "Assets/First.unity", "Assets/**")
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
        result = self.next_tasks(issues, "--parallel-slots", "2")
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
                    result = self.next_tasks(issues, *args)
                    self.assertEqual(cand(result), [] if active else [1])
                    self.assert_conflict(result, 2, 1, INDEX, INDEX)

    def test_broad_zone_without_append_keys_blocks_index(self):
        issues = [
            issue(1, "DECISIONS", status="status:claimed", repo="base", files=["decisions/**"]),
            issue(2, "INDEX_ONLY", repo="base", files=[INDEX, "design/other.md"],
                  index_appends={INDEX: ["ADR-021"]}),
            issue(3, "SHARED", repo="base", files=["./decisions/new.md", INDEX]),
            issue(4, "DEVELOPMENT", files=["decisions/new.md"]),
            issue(5, "GLOB", repo="base", files=["decisions/*.md"]),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "3")
        self.assertEqual(cand(result), [4])
        self.assert_conflict(result, 2, 1, INDEX, "decisions/**")
        self.assert_conflict(result, 3, 1, "./decisions/new.md", "decisions/**")
        self.assert_conflict(result, 5, 1, "decisions/*.md", "decisions/**")

    def test_same_main_file_still_blocks_after_shared_index(self):
        issues = [
            issue(1, "FIRST", repo="base", files=[INDEX, "design/shared.md"],
                  index_appends={INDEX: ["ADR-020"]}),
            issue(2, "SAME_MAIN", repo="base", files=[INDEX, "design/shared.md"],
                  index_appends={INDEX: ["ADR-021"]}),
        ]
        result = self.next_tasks(issues, "--parallel-slots", "2")
        self.assertEqual(cand(result), [1])
        self.assert_conflict(result, 2, 1, "design/shared.md", "design/shared.md")

    def test_index_setting_is_optional_and_scoped_to_repo(self):
        legacy_cfg = {k: v for k, v in CFG.items() if k != "append_only_index_paths"}
        for repo, cfg in (("base", legacy_cfg), ("development", CFG)):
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
            ("Assets/**", "Assets/Unit.prefab"),
            ("Assets/**", "Assets/Settings.asset"),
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


if __name__ == "__main__":
    unittest.main()
