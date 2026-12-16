"""Тесты пересчёта Р33: модульные и CLI (только стандартная библиотека)."""

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import m3_r33  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve().parent / "m3_r33.py"

BUILD = "0123456789abcdef0123456789abcdef01234567"
PASSED_CRITERIA = {
    "c1_valid_layouts": True,
    "c2_bot_routes": True,
    "c3_headless_speed": True,
    "c4_save_roundtrip": True,
    "c5_b5": {"designated_sessions": 12, "successful_sessions": 11},
    "c6_host_frame_ms": 16.7,
    "c7_no_hardcoded_strings": True,
    "c7_locale_en_ru_complete": True,
}


def credited_slot(slot, start, initiative, control, **overrides):
    """Слот, у которого всё для зачёта сделано правильно."""
    record = {
        "slot": slot,
        "started_at": start,
        "run1_completed": True,
        "run2_completed": True,
        "personal_initiative": True,
        "run3_requested_by_tester": True,
        "run3_not_solicited": True,
        "run3_not_save_loaded": True,
        "run3_not_sibling": True,
        "ready_confirmed": True,
        "coop_independent": True,
        "requested_by_tester": True,
        "lead_declined_to_solicit": True,
        "initiative_at": initiative,
        "run3_started": True,
        "run3_control_granted": True,
        "run3_control_at": control,
    }
    record.update(overrides)
    return record


def denied_slot(slot, start, **overrides):
    """Слот в знаменателе, который сам третий забег не начал."""
    record = {
        "slot": slot,
        "started_at": start,
        "run1_completed": True,
        "run2_completed": True,
        "personal_initiative": False,
        "reason": "вышел до старта третьего забега",
    }
    record.update(overrides)
    return record


def round_a():
    """Раунд A контрольных примеров: 3/5, проход."""
    return {
        "build_sha": BUILD,
        "frozen_before_start": True,
        "neutral_lead_script": True,
        "criteria_frozen_before_start": True,
        "decisions_recorded_before_count": True,
        "roster": ["slot-1", "slot-2", "slot-3", "slot-4", "slot-5"],
        "technical": {"recorded_before_count": True, "network_loss": False, "network_loss_seconds": 25},
        "criteria": copy.deepcopy(PASSED_CRITERIA),
        "slots": [
            credited_slot("slot-1", "00:00", "41:10", "41:40"),
            credited_slot("slot-2", "00:00", "43:05", "43:20", run3_completed=False,
                          run3_exited_before_end=True),
            credited_slot("slot-3", "00:00", "38:30", "38:50", sibling_transfer_within_run1=True,
                          run1_died_before_end=True),
            denied_slot("slot-4", "00:00", reason="вошёл в лобби slot-3, сам забег не начинал",
                        coop_independent=False, personal_initiative=True,
                        run3_requested_by_tester=True, run3_not_solicited=True,
                        run3_not_save_loaded=True, run3_not_sibling=True, ready_confirmed=True,
                        requested_by_tester=True, lead_declined_to_solicit=True,
                        initiative_at="45:20", run3_started=True, run3_control_granted=True,
                        run3_control_at="45:30"),
            denied_slot("slot-5", "00:00", reason="сказал «мне нужно идти» и вышел"),
        ],
    }


def round_b():
    """Раунд B контрольных примеров: 2/5, провал."""
    return {
        "build_sha": BUILD,
        "frozen_before_start": True,
        "neutral_lead_script": True,
        "criteria_frozen_before_start": True,
        "decisions_recorded_before_count": True,
        "roster": ["slot-1", "slot-2", "slot-3", "slot-4", "slot-5"],
        "technical": {"recorded_before_count": True},
        "criteria": copy.deepcopy(PASSED_CRITERIA),
        "slots": [
            denied_slot("slot-1", "00:00", reason="ответил «да» на предложение ведущего",
                        personal_initiative=True, run3_requested_by_tester=True,
                        run3_not_solicited=False, run3_not_save_loaded=True, run3_not_sibling=True,
                        ready_confirmed=True, coop_independent=True, requested_by_tester=True,
                        lead_declined_to_solicit=False, initiative_at="52:00",
                        run3_started=True, run3_control_granted=True, run3_control_at="52:10"),
            denied_slot("slot-2", "00:00", reason="автопереход после конца забега 2",
                        personal_initiative=True, run3_requested_by_tester=True,
                        run3_not_solicited=True, run3_not_save_loaded=False,
                        run3_not_sibling=True, ready_confirmed=True, coop_independent=True,
                        requested_by_tester=True, lead_declined_to_solicit=True,
                        initiative_at="48:40", run3_started=True, run3_control_granted=True,
                        run3_control_at="48:50"),
            credited_slot("slot-3", "00:00", "50:10", "50:20"),
            credited_slot("slot-4", "00:00", "55:00", "55:15"),
            denied_slot("slot-5", "00:00", reason="сказал «хватит на сегодня»"),
        ],
    }


def round_c():
    """Раунд C контрольных примеров: непригодный из-за падения клиента."""
    data = round_a()
    data["technical"] = {"client_crash": True, "recorded_before_count": True}
    data["slots"][2]["reason"] = "сам начал забег 3 в 36:50 до срыва"
    return data


def protocol(*rounds):
    return {"schema_version": 1, "rounds": list(rounds)}


def recount(*rounds):
    return m3_r33.recount_protocol(protocol(*rounds))["rounds"]


def rows(round_data):
    return {row["slot"]: row for row in round_data["result"]["rows"]}


class FixtureTests(unittest.TestCase):
    """Контрольные примеры #426 воспроизводятся скриптом точно."""

    def test_round_a_is_three_of_five_pass(self):
        (result,) = recount(round_a())
        self.assertEqual(result["result"]["verdict"], "pass")
        self.assertEqual(result["result"]["summary"], "3/5")
        self.assertTrue(result["result"]["eligible"])
        credited = sorted(slot for slot, row in rows(result).items() if row["credited"])
        self.assertEqual(credited, ["slot-1", "slot-2", "slot-3"])

    def test_round_b_is_two_of_five_fail(self):
        (result,) = recount(round_b())
        self.assertEqual(result["result"]["verdict"], "fail")
        self.assertEqual(result["result"]["summary"], "2/5")
        self.assertTrue(result["result"]["eligible"])
        credited = sorted(slot for slot, row in rows(result).items() if row["credited"])
        self.assertEqual(credited, ["slot-3", "slot-4"])
        self.assertEqual(rows(result)["slot-1"]["code"], "initiative.solicited_by_lead")
        self.assertEqual(rows(result)["slot-2"]["code"], "initiative.save_loaded")

    def test_round_c_is_unusable_and_gives_no_verdict(self):
        (result,) = recount(round_c())
        self.assertEqual(result["result"]["verdict"], "unusable")
        self.assertFalse(result["result"]["eligible"])
        self.assertEqual(result["result"]["summary"], "непригоден")
        # Непригодный раунд не даёт ни зачётов, ни нулей: вердикт будет только у повтора.
        self.assertEqual(result["result"]["credited"], 0)
        self.assertEqual(result["result"]["denied"], 0)
        for row in result["result"]["rows"]:
            self.assertFalse(row["credited"])
            self.assertEqual(row["code"], "round_unusable")

    def test_fixture_slot_reasons_are_named(self):
        result = recount(round_a())[0]
        self.assertEqual(rows(result)["slot-4"]["code"], "initiative.coop_shared_start")
        self.assertEqual(rows(result)["slot-5"]["code"], "initiative.not_personal")
        self.assertIn("мне нужно идти", rows(result)["slot-5"]["reason"])

    def test_sibling_transfer_is_noted_but_does_not_block(self):
        result = recount(round_a())[0]
        self.assertTrue(rows(result)["slot-3"]["credited"])
        ignored = m3_r33.build_report(protocol(round_a()))["rounds"][0]["ignored_fields"]
        self.assertEqual(ignored["sibling_transfer_within_run1"]["slots"], ["slot-3"])
        self.assertEqual(ignored["run3_exited_before_end"]["slots"], ["slot-2"])

    def test_third_run_completion_is_irrelevant(self):
        # slot-2 вышел из забега 3 до конца, и это не снимает зачёт.
        data = round_a()
        data["slots"][1]["run3_completed"] = False
        data["slots"][1]["run3_exited_before_end"] = True
        (result,) = recount(data)
        self.assertTrue(rows(result)["slot-2"]["credited"])
        self.assertEqual(result["result"]["verdict"], "pass")


class CountingTests(unittest.TestCase):
    def test_zero_of_five_is_fail(self):
        data = round_a()
        for index in range(5):
            data["slots"][index] = denied_slot(f"slot-{index + 1}", "00:00")
        (result,) = recount(data)
        self.assertEqual(result["result"]["summary"], "0/5")
        self.assertEqual(result["result"]["verdict"], "fail")

    def test_one_of_five_is_fail(self):
        data = round_b()
        data["slots"][3] = denied_slot("slot-4", "00:00")
        (result,) = recount(data)
        self.assertEqual(result["result"]["summary"], "1/5")
        self.assertEqual(result["result"]["verdict"], "fail")

    def test_four_of_five_is_pass(self):
        data = round_b()
        data["slots"][0] = credited_slot("slot-1", "00:00", "52:00", "52:10")
        data["slots"][1] = credited_slot("slot-2", "00:00", "48:40", "48:50")
        (result,) = recount(data)
        self.assertEqual(result["result"]["summary"], "4/5")
        self.assertEqual(result["result"]["verdict"], "pass")

    def test_five_of_five_is_pass(self):
        data = round_a()
        data["slots"][3] = credited_slot("slot-4", "00:00", "45:20", "45:30")
        data["slots"][4] = credited_slot("slot-5", "00:00", "47:15", "47:30")
        (result,) = recount(data)
        self.assertEqual(result["result"]["summary"], "5/5")
        self.assertEqual(result["result"]["verdict"], "pass")

    def test_threshold_is_a_count_not_a_fraction_of_known_people(self):
        # Р33 — «≥ 3 из 5»: 2/5 провал при любом числе зачтённых, округления нет.
        data = round_b()
        data["slots"][4] = credited_slot("slot-5", "00:00", "53:30", "53:40")
        (result,) = recount(data)
        self.assertEqual(result["result"]["summary"], "3/5")
        self.assertEqual(result["result"]["verdict"], "pass")
        self.assertEqual(result["result"]["threshold"], 3)
        self.assertEqual(result["result"]["denominator"], 5)

    def test_sixth_tester_is_rejected(self):
        data = round_a()
        data["roster"].append("slot-6")
        data["slots"].append(credited_slot("slot-6", "00:00", "40:00", "40:05"))
        with self.assertRaisesRegex(m3_r33.ProtocolError, "exactly 5"):
            recount(data)

    def test_repeat_round_uses_new_roster_and_new_build(self):
        repeat = round_a()
        repeat["roster"] = ["slot-6", "slot-7", "slot-8", "slot-9", "slot-10"]
        repeat["build_sha"] = "f" * 40
        repeat["slots"] = [credited_slot(name, "00:00", "40:00", "40:10") for name in repeat["roster"]]
        first, second = recount(round_c(), repeat)
        self.assertEqual(first["result"]["verdict"], "unusable")
        self.assertEqual(second["result"]["verdict"], "pass")
        self.assertEqual(second["result"]["summary"], "5/5")
        self.assertEqual({row["slot"] for row in second["result"]["rows"]},
                         {"slot-6", "slot-7", "slot-8", "slot-9", "slot-10"})

    def test_old_roster_in_repeat_round_is_rejected(self):
        # Тестер непригодного раунда в повторный не входит: раунд теряет слот
        # знаменателя и не может дать вердикт 3/5.
        repeat = round_a()
        repeat["slots"][0] = credited_slot("slot-1", "00:00", "40:00", "40:10",
                                           previous_unusable_round=True)
        with self.assertRaisesRegex(m3_r33.ProtocolError, "denominator"):
            recount(repeat)


class WindowTests(unittest.TestCase):
    def test_window_boundary_at_exactly_ninety_minutes_is_credited(self):
        data = round_a()
        data["slots"][0]["started_at"] = "00:00"
        data["slots"][0]["run3_control_at"] = "90:00"
        (result,) = recount(data)
        self.assertTrue(rows(result)["slot-1"]["credited"])
        self.assertEqual(rows(result)["slot-1"]["window_seconds"], 5400)

    def test_one_second_past_the_window_is_denied(self):
        data = round_a()
        data["slots"][0]["run3_control_at"] = "90:01"
        (result,) = recount(data)
        row = rows(result)["slot-1"]
        self.assertFalse(row["credited"])
        self.assertEqual(row["code"], "window.exceeded")
        self.assertEqual(row["window_seconds"], 5401)
        self.assertEqual(result["result"]["summary"], "2/5")
        self.assertEqual(result["result"]["verdict"], "fail")

    def test_window_starts_at_first_control_not_at_initiative_speech(self):
        # Окно считается от первого получения управления в первом забеге.
        data = round_a()
        data["slots"][0]["started_at"] = "00:00"
        data["slots"][0]["initiative_at"] = "41:10"
        data["slots"][0]["run3_control_at"] = "41:40"
        (result,) = recount(data)
        self.assertEqual(rows(result)["slot-1"]["window_seconds"], 2500)

    def test_started_at_after_control_is_rejected(self):
        data = round_a()
        data["slots"][0]["started_at"] = "50:00"
        data["slots"][0]["initiative_at"] = "41:10"
        data["slots"][0]["run3_control_at"] = "41:40"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "precedes|initiative"):
            recount(data)

    def test_control_before_initiative_is_rejected(self):
        data = round_a()
        data["slots"][0]["initiative_at"] = "41:40"
        data["slots"][0]["run3_control_at"] = "41:10"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "precedes"):
            recount(data)

    def test_pauses_and_technical_delays_count_inside_the_window(self):
        # 90 мин включают паузы: длинная пауза тянет контроль после границы.
        data = round_a()
        data["slots"][0]["initiative_at"] = "89:50"
        data["slots"][0]["run3_control_at"] = "90:00"
        (result,) = recount(data)
        self.assertTrue(rows(result)["slot-1"]["credited"])
        data["slots"][0]["run3_control_at"] = "91:00"
        (result,) = recount(data)
        self.assertFalse(rows(result)["slot-1"]["credited"])

    def test_integer_seconds_and_mmss_are_equivalent(self):
        data = round_a()
        data["slots"][0]["started_at"] = 0
        data["slots"][0]["initiative_at"] = 2470
        data["slots"][0]["run3_control_at"] = 2500
        (result,) = recount(data)
        self.assertEqual(rows(result)["slot-1"]["window_seconds"], 2500)
        self.assertTrue(rows(result)["slot-1"]["credited"])

    def test_hhmmss_is_accepted(self):
        self.assertEqual(m3_r33.parse_time("01:30:00", "t"), 5400)
        self.assertEqual(m3_r33.parse_time("90:00", "t"), 5400)
        with self.assertRaises(m3_r33.ProtocolError):
            m3_r33.parse_time("90", "t")
        with self.assertRaises(m3_r33.ProtocolError):
            m3_r33.parse_time("41:75", "t")
        with self.assertRaises(m3_r33.ProtocolError):
            m3_r33.parse_time(-1, "t")
        with self.assertRaises(m3_r33.ProtocolError):
            m3_r33.parse_time(True, "t")


class InitiativeTests(unittest.TestCase):
    def assert_denied(self, **overrides):
        data = round_a()
        record = credited_slot("slot-1", "00:00", "41:10", "41:40", **overrides)
        data["slots"][0] = record
        (result,) = recount(data)
        row = rows(result)["slot-1"]
        self.assertFalse(row["credited"])
        self.assertEqual(result["result"]["summary"], "2/5")
        return row

    def test_lead_invitation_is_not_credited(self):
        row = self.assert_denied(run3_not_solicited=False, lead_declined_to_solicit=False,
                                 reason="ответил «да» на вопрос ведущего")
        self.assertEqual(row["code"], "initiative.solicited_by_lead")

    def test_lead_breaking_the_neutral_script_blocks_the_whole_round(self):
        data = round_a()
        data["neutral_lead_script"] = False
        with self.assertRaisesRegex(m3_r33.ProtocolError, "neutral"):
            recount(data)

    def test_auto_transition_and_save_load_are_not_credited(self):
        row = self.assert_denied(run3_not_save_loaded=False, reason="автопереход")
        self.assertEqual(row["code"], "initiative.save_loaded")

    def test_sibling_transfer_is_not_a_third_run(self):
        row = self.assert_denied(run3_not_sibling=False)
        self.assertEqual(row["code"], "initiative.sibling_transfer")

    def test_shared_coop_start_is_not_personal_initiative(self):
        row = self.assert_denied(coop_independent=False)
        self.assertEqual(row["code"], "initiative.coop_shared_start")

    def test_not_ready_in_coop_is_not_credited(self):
        self.assertEqual(self.assert_denied(ready_confirmed=False)["code"],
                         "initiative.not_ready_in_coop")

    def test_no_record_confirmation_is_not_credited(self):
        self.assertEqual(self.assert_denied(requested_by_tester=False)["code"],
                         "initiative.not_confirmed_by_record")

    def test_third_run_without_actual_control_is_not_credited(self):
        for overrides in ({"run3_control_granted": False},
                          {"run3_started": False, "run3_control_granted": False,
                           "run3_control_at": None}):
            with self.subTest(**overrides):
                data = round_a()
                record = dict(data["slots"][0])
                record.update(overrides)
                data["slots"][0] = record
                (result,) = recount(data)
                self.assertFalse(rows(result)["slot-1"]["credited"])

    def test_initiative_before_two_completed_runs_is_rejected(self):
        with self.assertRaisesRegex(m3_r33.ProtocolError, "both first runs"):
            self.assert_denied(run2_completed=False)

    def test_declared_but_unconfirmed_wish_is_zero_and_stays_in_denominator(self):
        data = round_a()
        data["slots"][4] = denied_slot("slot-5", "00:00", reason="сказал, что хочет играть, но вышел")
        data["slots"][4].update(personal_initiative=False, requested_by_tester=False)
        (result,) = recount(data)
        self.assertFalse(rows(result)["slot-5"]["credited"])
        self.assertEqual(result["result"]["denominator"], 5)


class ScopeTests(unittest.TestCase):
    def test_team_member_leaves_the_denominator_and_breaks_the_round(self):
        # Участник команды в выборку не входит: раунд недобирает пятого тестера
        # и вердикта по Р33 не даёт — нужен повторный раунд с новым составом.
        data = round_a()
        data["slots"][4]["role"] = "team"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "denominator"):
            recount(data)

    def test_helper_record_stays_out_of_the_denominator(self):
        data = round_a()
        data["slots"].append(credited_slot("helper", "00:00", "40:00", "40:10", role="team",
                                           in_round=False))
        (result,) = recount(data)
        self.assertEqual(rows(result)["helper"]["code"], "out_of_scope")
        self.assertEqual(result["result"]["summary"], "3/5")

    def test_record_outside_the_round_is_rejected(self):
        data = round_a()
        data["slots"][0]["slot"] = "slot-99"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "not in the fixed roster"):
            recount(data)

    def test_missing_slot_breaks_the_denominator(self):
        data = round_a()
        data["slots"].pop()
        with self.assertRaisesRegex(m3_r33.ProtocolError, "missing records"):
            recount(data)

    def test_duplicate_slot_records_are_rejected(self):
        data = round_a()
        data["slots"].append(copy.deepcopy(data["slots"][0]))
        with self.assertRaisesRegex(m3_r33.ProtocolError, "duplicate slot record"):
            recount(data)

    def test_duplicate_roster_names_are_rejected(self):
        data = round_a()
        data["roster"][4] = "slot-1"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "duplicate testers"):
            recount(data)

    def test_short_roster_is_rejected(self):
        data = round_a()
        data["roster"] = data["roster"][:4]
        with self.assertRaisesRegex(m3_r33.ProtocolError, "exactly 5"):
            recount(data)

    def test_wrong_round_assignment_is_rejected(self):
        data = round_a()
        data["slots"][0]["assigned_slot"] = "slot-2"
        with self.assertRaisesRegex(m3_r33.ProtocolError, "denominator"):
            recount(data)


class TechnicalTests(unittest.TestCase):
    def test_client_crash_makes_the_round_unusable(self):
        data = round_a()
        data["technical"]["client_crash"] = True
        with_unusable = recount(data)[0]
        self.assertEqual(with_unusable["result"]["verdict"], "unusable")

    def test_short_reconnect_without_run_loss_is_not_a_failure(self):
        data = round_a()
        data["technical"] = {"network_loss": True, "network_loss_seconds": 25,
                             "recorded_before_count": True}
        (result,) = recount(data)
        self.assertTrue(result["technical_ok"])
        self.assertEqual(result["result"]["verdict"], "pass")

    def test_hang_and_network_loss_boundary_is_strictly_sixty_seconds(self):
        for key in ("hang_seconds", "network_loss_seconds"):
            for seconds, expected in ((60, True), (61, False)):
                with self.subTest(key=key, seconds=seconds):
                    data = round_a()
                    data["technical"] = {key: seconds, "recorded_before_count": True}
                    self.assertEqual(recount(data)[0]["technical_ok"], expected)

    def test_record_recording_loss_makes_the_round_unusable(self):
        data = round_a()
        data["technical"]["recording_lost"] = True
        self.assertEqual(recount(data)[0]["result"]["verdict"], "unusable")

    def test_incident_recorded_after_the_count_is_rejected(self):
        data = round_a()
        data["technical"] = {"client_crash": True, "recorded_before_count": False}
        with self.assertRaisesRegex(m3_r33.ProtocolError, "before the final count"):
            recount(data)


class CriteriaTests(unittest.TestCase):
    def assert_ineligible(self, criteria):
        data = round_a()
        data["criteria"] = criteria
        (result,) = recount(data)
        # Старты могут быть подтверждены, но вердикта Р33 нет без критериев 1–7.
        self.assertEqual(result["result"]["verdict"], "ineligible")
        self.assertFalse(result["result"]["eligible"])
        self.assertIn("критерии", result["result"]["reason"])

    def test_green_criteria_keep_the_pass(self):
        self.assertEqual(recount(round_a())[0]["result"]["verdict"], "pass")

    def test_each_of_criteria_one_to_seven_blocks_the_verdict(self):
        blocking = {
            "c1_valid_layouts": False,
            "c2_bot_routes": False,
            "c3_headless_speed": False,
            "c4_save_roundtrip": False,
            "c5_b5": {"designated_sessions": 12, "successful_sessions": 10},
            "c6_host_frame_ms": 16.8,
            "c7_no_hardcoded_strings": False,
            "c7_locale_en_ru_complete": False,
        }
        for key, value in blocking.items():
            with self.subTest(criterion=key):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria[key] = value
                self.assert_ineligible(criteria)

    def test_criterion_five_requires_n_over_n_below_ten(self):
        for successful, expected in ((9, True), (8, False)):
            with self.subTest(successful=successful):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria["c5_b5"] = {"designated_sessions": 9, "successful_sessions": successful}
                data = round_a()
                data["criteria"] = criteria
                self.assertEqual(recount(data)[0]["criteria_ok"], expected)

    def test_criterion_five_uses_ninety_percent_from_ten_sessions(self):
        for successful, expected in ((9, True), (10, True), (8, False)):
            with self.subTest(successful=successful):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria["c5_b5"] = {"designated_sessions": 10, "successful_sessions": successful}
                data = round_a()
                data["criteria"] = criteria
                self.assertEqual(recount(data)[0]["criteria_ok"], expected)

    def test_frame_budget_boundary_is_exact(self):
        # 16,7 мс — ровно 167/10: 16.7 проходит, чуть больше — нет.
        for value, expected in ((16.7, True), (Fraction(167, 10), True), (Fraction(1671, 100), False),
                                (16.8, False), (Fraction(1, 3), True)):
            with self.subTest(value=str(value)):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria["c6_host_frame_ms"] = value
                data = round_a()
                data["criteria"] = criteria
                self.assertEqual(recount(data)[0]["criteria_ok"], expected)

    def test_float_trap_167_tenths_is_not_broken_by_binary_float(self):
        # Fraction(167,10) > float(16.7): сравнение через float перевернуло бы границу.
        self.assertNotEqual(Fraction(167, 10), Fraction(16.7))
        self.assertLess(Fraction(16.7), Fraction(167, 10))
        criteria = copy.deepcopy(PASSED_CRITERIA)
        criteria["c6_host_frame_ms"] = Fraction(16.7)
        data = round_a()
        data["criteria"] = criteria
        self.assertTrue(recount(data)[0]["criteria_ok"])

    def test_non_numeric_frame_value_is_rejected(self):
        for value in ("16.7", True, None):
            with self.subTest(value=repr(value)):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria["c6_host_frame_ms"] = value
                data = round_a()
                data["criteria"] = criteria
                with self.assertRaisesRegex(m3_r33.ProtocolError, "c6_host_frame_ms"):
                    recount(data)

    def test_boolean_flags_must_be_real_booleans(self):
        for key in ("c1_valid_layouts", "c7_no_hardcoded_strings"):
            with self.subTest(key=key):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria[key] = 1
                data = round_a()
                data["criteria"] = criteria
                with self.assertRaisesRegex(m3_r33.ProtocolError, key):
                    recount(data)

    def test_missing_criterion_is_rejected(self):
        criteria = copy.deepcopy(PASSED_CRITERIA)
        del criteria["c4_save_roundtrip"]
        data = round_a()
        data["criteria"] = criteria
        with self.assertRaisesRegex(m3_r33.ProtocolError, "c4_save_roundtrip"):
            recount(data)


class InputValidationTests(unittest.TestCase):
    def test_bool_is_not_an_int_for_schema_version(self):
        for value in (True, 1.0, "1", None):
            with self.subTest(value=repr(value)):
                data = protocol(round_a())
                data["schema_version"] = value
                with self.assertRaisesRegex(m3_r33.ProtocolError, "schema_version"):
                    m3_r33.recount_protocol(data)

    def test_bool_flag_value_one_is_rejected(self):
        data = round_a()
        data["slots"][0]["personal_initiative"] = 1
        with self.assertRaisesRegex(m3_r33.ProtocolError, "personal_initiative"):
            recount(data)

    def test_session_counters_must_be_integers(self):
        for value in (True, 12.0, "12"):
            with self.subTest(value=repr(value)):
                criteria = copy.deepcopy(PASSED_CRITERIA)
                criteria["c5_b5"] = {"designated_sessions": value, "successful_sessions": 11}
                data = round_a()
                data["criteria"] = criteria
                with self.assertRaisesRegex(m3_r33.ProtocolError, "designated_sessions"):
                    recount(data)

    def test_build_sha_must_be_a_full_commit(self):
        for value in ("abc", "", None, 123):
            with self.subTest(value=repr(value)):
                data = round_a()
                data["build_sha"] = value
                with self.assertRaisesRegex(m3_r33.ProtocolError, "build_sha"):
                    recount(data)

    def test_missing_protocol_fields_are_rejected(self):
        for key in ("frozen_before_start", "neutral_lead_script", "criteria_frozen_before_start",
                    "decisions_recorded_before_count"):
            with self.subTest(key=key):
                data = copy.deepcopy(round_a())
                data[key] = False
                with self.assertRaisesRegex(m3_r33.ProtocolError, key):
                    recount(data)

    def test_empty_rounds_are_rejected(self):
        with self.assertRaisesRegex(m3_r33.ProtocolError, "at least one round"):
            m3_r33.recount_protocol({"schema_version": 1, "rounds": []})

    def test_round_index_is_named_in_the_error(self):
        with self.assertRaisesRegex(m3_r33.ProtocolError, r"^rounds/1: "):
            m3_r33.recount_protocol(protocol(round_a(), {"roster": []}))


class JsonTests(unittest.TestCase):
    def write(self, directory, payload, name="protocol.json"):
        path = Path(directory) / name
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
                        encoding="utf-8")
        return path

    def test_duplicate_json_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write(directory, '{"schema_version": 1, "rounds": [], "rounds": []}')
            with self.assertRaisesRegex(m3_r33.ProtocolError, "duplicate JSON key"):
                m3_r33.load_protocol(path)

    def test_non_finite_numbers_are_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                payload = json.dumps(round_a()).replace("16.7", value)
                path = self.write(directory, payload)
                with self.assertRaisesRegex(m3_r33.ProtocolError, "non-finite"):
                    m3_r33.load_protocol(path)

    def test_json_frame_budget_preserves_decimal_precision(self):
        for value, eligible in (("16.7", True), ("16.700000000000001", False)):
            with self.subTest(value=value):
                payload = json.dumps(round_a()).replace("16.7", value)
                data = m3_r33.load_protocol_text(payload)
                result = recount(data)[0]
                self.assertEqual(result["criteria_ok"], eligible)
                self.assertEqual(result["result"]["verdict"], "pass" if eligible else "ineligible")

    def test_invalid_json_names_position(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write(directory, '{"schema_version": 1,')
            with self.assertRaisesRegex(m3_r33.ProtocolError, r"protocol\.json:1:\d+: invalid JSON"):
                m3_r33.load_protocol(path)

    def test_missing_file_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(m3_r33.ProtocolError):
                m3_r33.load_protocol(Path(directory) / "absent.json")

    def test_comments_are_optional(self):
        payload = "// протокол\n" + json.dumps(round_a())
        with tempfile.TemporaryDirectory() as directory:
            path = self.write(directory, payload)
            with self.assertRaises(m3_r33.ProtocolError):
                m3_r33.load_protocol(path)
            data = m3_r33.load_protocol(path, allow_comments=True)
            self.assertEqual(m3_r33.build_report(data)["rounds"][0]["verdict"], "pass")

    def test_report_is_deterministic(self):
        first = m3_r33.render_report(m3_r33.build_report(protocol(round_a(), round_b(), round_c())))
        second = m3_r33.render_report(
            m3_r33.build_report(m3_r33.load_protocol_text(json.dumps(protocol(round_a(), round_b(), round_c()))))
        )
        self.assertEqual(first, second)
        self.assertEqual(m3_r33.digest(json.loads(first)), m3_r33.digest(json.loads(second)))

    def test_report_summarises_every_round_in_order(self):
        report = m3_r33.build_report(protocol(round_a(), round_b(), round_c()))
        self.assertEqual([item["verdict"] for item in report["rounds"]], ["pass", "fail", "unusable"])
        self.assertEqual([item["index"] for item in report["rounds"]], [0, 1, 2])
        self.assertEqual([item["summary"] for item in report["rounds"]], ["3/5", "2/5", "непригоден"])


class CliTests(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = m3_r33.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_successful_run_prints_summary_and_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.json"
            path.write_text(json.dumps(round_a()), encoding="utf-8")
            code, out, err = self.run_cli(str(path))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("verdict=pass", out)
        self.assertIn("3/5", out)
        self.assertRegex(out, r"sha256=[0-9a-f]{64}\n$")

    def test_json_output_is_valid_and_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "abc.json"
            path.write_text(json.dumps(protocol(round_a(), round_b(), round_c())), encoding="utf-8")
            code, out, _ = self.run_cli(str(path), "--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(len(report["rounds"]), 3)
        self.assertEqual(out, m3_r33.render_report(report))

    def test_rejected_input_returns_one_and_names_the_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text('{"schema_version": 1, "rounds": [{"roster": []}]}', encoding="utf-8")
            code, out, err = self.run_cli(str(path))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("FAIL: rounds/0: "), err)

    def test_error_output_is_a_single_line(self):
        data = round_a()
        data["roster"] = data["roster"][:2]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "short.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            code, _, err = self.run_cli(str(path))
        self.assertEqual(code, 1)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("exactly 5", err)

    def test_missing_file_returns_one(self):
        code, _, err = self.run_cli("no-such-file.json")
        self.assertEqual(code, 1)
        self.assertIn("FAIL:", err)

    def test_subprocess_entry_point_works_standalone(self):
        import subprocess

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.json"
            path.write_text(json.dumps(round_b()), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", str(SCRIPT), str(path), "--json"],
                                  capture_output=True, text=True, timeout=120, check=False)
            bad = subprocess.run([sys.executable, "-B", str(SCRIPT), str(Path(directory) / "none.json")],
                                 capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["rounds"][0]["summary"], "2/5")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("FAIL:", bad.stderr)


if __name__ == "__main__":
    unittest.main()
