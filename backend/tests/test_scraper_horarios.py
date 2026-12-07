"""Network-free tests for safe schedule ingestion."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest import mock
from pathlib import Path
from types import SimpleNamespace


BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "horarios_sample.html"
sys.path.insert(0, str(SCRIPTS_DIR))

import scraper_horarios as schedule  # noqa: E402


INVENTORY = [
    {
        "id": 101,
        "torneo_id": 2,
        "categoria_id": 1,
        "local_id": 1,
        "visitante_id": 8,
        "fecha_id": 1,
    },
    {
        "id": 102,
        "torneo_id": 2,
        "categoria_id": 2,
        "local_id": 2,
        "visitante_id": 4,
        "fecha_id": 1,
    },
    {
        "id": 103,
        "torneo_id": 2,
        "categoria_id": 3,
        "local_id": 7,
        "visitante_id": 11,
        "fecha_id": 1,
    },
    {
        "id": 104,
        "torneo_id": 2,
        "categoria_id": 5,
        "local_id": 5,
        "visitante_id": 9,
        "fecha_id": 3,
    },
]


def parsed_rows() -> list[schedule.ScheduleRow]:
    html = FIXTURE_PATH.read_text(encoding="utf-8")
    return schedule.calculate_schedule_times(schedule.parse_schedule_html(html))


def fixture_records(values=INVENTORY) -> list[schedule.FixtureRecord]:
    return [schedule.FixtureRecord.from_mapping(item) for item in values]


class FakeQuery:
    def __init__(self, client: "FakeClient") -> None:
        self.client = client
        self.filters: list[tuple[str, object]] = []
        self.operation = "select"
        self.values = None

    def select(self, columns: str) -> "FakeQuery":
        self.client.select_columns = columns
        return self

    def update(self, values: dict[str, object]) -> "FakeQuery":
        self.operation = "update"
        self.values = values
        self.client.update_calls += 1
        return self

    def eq(self, column: str, value: object) -> "FakeQuery":
        self.filters.append((column, value))
        return self

    def is_(self, column: str, value: str) -> "FakeQuery":
        return self.eq(column, None if value == "null" else value)

    def limit(self, value: int) -> "FakeQuery":
        self.client.limit = value
        return self

    def execute(self) -> SimpleNamespace:
        if self.operation == "update":
            if self.client.update_error is not None:
                raise self.client.update_error
            self.client.executed_updates.append((self.values, tuple(self.filters)))
            return SimpleNamespace(data=[{"id": 1}])
        self.client.inventory_filters.append(tuple(self.filters))
        return SimpleNamespace(data=list(self.client.inventory))


class FakeClient:
    def __init__(self, inventory=INVENTORY, update_error: Exception | None = None) -> None:
        self.inventory = inventory
        self.update_error = update_error
        self.update_calls = 0
        self.executed_updates: list[tuple[object, object]] = []
        self.inventory_filters: list[tuple[tuple[str, object], ...]] = []
        self.select_columns = ""
        self.limit = None

    def table(self, name: str) -> FakeQuery:
        if name != "partidos":
            raise AssertionError(f"Unexpected table: {name}")
        return FakeQuery(self)


class ScheduleParsingTests(unittest.TestCase):
    def test_parses_explicit_and_postponed_dates_without_the_ignored_block(self) -> None:
        rows = schedule.parse_schedule_html(FIXTURE_PATH.read_text(encoding="utf-8"))

        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0].date, "2026-04-12")
        self.assertEqual(rows[0].scheduled_time, "13:00")
        self.assertFalse(rows[0].inherited_time)
        self.assertEqual(rows[3].date, "2026-04-20")
        self.assertEqual(rows[3].round_id, 3)
        self.assertEqual(rows[3].category_id, 5)
        self.assertNotIn("SAN MARTIN", [row.local for row in rows])

    def test_calculates_inherited_time_from_previous_category_duration(self) -> None:
        rows = parsed_rows()

        self.assertEqual(rows[0].calculated_time, "13:00")
        self.assertTrue(rows[1].inherited_time)
        self.assertEqual(rows[1].scheduled_time, "13:00")
        self.assertEqual(rows[1].calculated_time, "14:45")
        self.assertEqual(rows[1].venue, "Estadio Central")
        self.assertEqual(rows[2].calculated_time, "17:00")

    def test_missing_schedule_table_is_an_explicit_parse_failure(self) -> None:
        with self.assertRaisesRegex(schedule.ScheduleParseError, "CRONOGRAMA"):
            schedule.parse_schedule_html("<table><tr><td>not a schedule</td></tr></table>")

    def test_parses_current_schedule_table_without_cronograma_title(self) -> None:
        html = """
            <html><head><title>cronograma</title></head><body>
              <table><tr><td>Actualizado al: Martes, 17 Noviembre, 2026</td></tr></table>
              <table>
                <tr><td colspan="6">Miércoles 18 de Noviembre de 2026 (Novena Fecha)</td></tr>
                <tr><td>Division</td><td>Local</td><td></td><td>Visitante</td><td>Hora</td><td>Cancha</td></tr>
                <tr><td>Décima</td><td>San Martin</td><td>vs.</td><td>El Linqueño</td><td>20:15</td><td>San Martin</td></tr>
                <tr><td>Novena</td><td>San Martin</td><td>vs.</td><td>El Linqueño</td></tr>
              </table>
            </body></html>
        """

        rows = schedule.parse_schedule_html(html)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].date, "2026-11-18")
        self.assertEqual(rows[0].round_id, 9)
        self.assertEqual(rows[0].scheduled_time, "20:15")
        self.assertEqual(rows[1].scheduled_time, "20:15")
        self.assertTrue(rows[1].inherited_time)


    def test_parses_nested_schedule_table(self) -> None:
        html = """
            <table>
              <tr><td>wrapper</td></tr>
            </table>
            <table>
              <tr>
                <td>
                  <table>
                    <tr><th colspan="6">CRONOGRAMA OFICIAL</th></tr>
                    <tr><th colspan="6">Sábado 12 de abril de 2026</th></tr>
                    <tr><td>Primera</td><td>Argentino</td><td>vs</td><td>El Linqueño</td><td>13:00</td><td>Estadio Central</td></tr>
                  </table>
                </td>
              </tr>
            </table>
        """
        rows = schedule.parse_schedule_html(html)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].local, "ARGENTINO")
        self.assertEqual(rows[0].visitor, "EL LINQUEÑO")
        self.assertEqual(rows[0].scheduled_time, "13:00")
        self.assertEqual(rows[0].venue, "Estadio Central")

    def test_starts_sunday_block_when_official_heading_omits_de_before_month(self) -> None:
        html = """
            <table>
              <tr><th>CRONOGRAMA OFICIAL</th></tr>
              <tr><th>Sábado 3 de Octubre de 2026</th></tr>
              <tr><td>Primera</td><td>Argentino</td><td>vs.</td><td>Atl Pasteur</td><td>14:00</td><td>Argentino</td></tr>
              <tr><th>Domingo 4 Octubre de 2026</th></tr>
              <tr><td>Primera</td><td>El Linqueño</td><td>vs.</td><td>Villa Francia</td><td>12:30</td><td>El Linqueño</td></tr>
            </table>
        """

        rows = schedule.parse_schedule_html(html)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].date, "2026-10-03")
        self.assertEqual(rows[1].date, "2026-10-04")
        self.assertEqual(rows[1].scheduled_time, "12:30")
        self.assertFalse(rows[1].inherited_time)


class SchedulePlanningTests(unittest.TestCase):
    def test_shared_schedule_keeps_rescheduled_annual_match_out_of_spring_summer(self):
        annual_row = replace(parsed_rows()[0], date="2026-12-10", round_id=None)
        junior_row = parsed_rows()[1]
        regular, junior = [replace(item, tournament_id=3) for item in fixture_records()[:2]]
        regular = replace(regular, date="2026-11-20", estado="jugado")
        annual = replace(regular, id=202, tournament_id=4, date="2026-12-09", estado="programado")
        rows = [annual_row, junior_row]
        inventory = [regular, junior, annual]
        self.assertEqual(schedule.scope_shared_schedule(rows, inventory, 4, "2026-12-07"), [annual_row])
        self.assertEqual(schedule.scope_shared_schedule(rows, inventory, 3, "2026-12-07"), [junior_row])
        with self.assertRaises(schedule.ScheduleParseError):
            schedule.scope_shared_schedule(rows, [replace(regular, estado="programado"), junior, annual], 4, "2026-12-07")

    def test_wrong_round_heading_matches_a_unique_fixture_without_changing_its_round(self) -> None:
        row = replace(parsed_rows()[0], round_id=9)
        fixture = replace(fixture_records()[0], round_id=10)

        plan = schedule.build_update_plan([row], [fixture], 2)

        self.assertTrue(plan.valid)
        self.assertEqual(plan.entries[0].target_id, fixture.id)
        self.assertNotIn("fecha_id", plan.entries[0].values)
        self.assertIn("schedule round 9, fixture round 10", plan.warnings[0])

    def test_wrong_round_heading_blocks_when_the_same_clubs_have_multiple_fixtures(self) -> None:
        row = replace(parsed_rows()[0], round_id=9)
        fixture = replace(fixture_records()[0], round_id=10)
        rematch = replace(fixture, id=999, round_id=11)

        plan = schedule.build_update_plan([row], [fixture, rematch], 2)
        exact_plan = schedule.build_update_plan([replace(row, round_id=11)], [fixture, rematch], 2)

        self.assertFalse(plan.valid)
        self.assertFalse(plan.entries)
        self.assertIn("Ambiguous fixture target", plan.issues[0])
        self.assertTrue(exact_plan.valid)
        self.assertEqual(exact_plan.entries[0].target_id, rematch.id)
        self.assertFalse(exact_plan.warnings)

    def test_suspended_fixture_reopens_only_with_a_new_confirmed_day(self) -> None:
        row = parsed_rows()[0]
        fixture = replace(fixture_records()[0], estado="suspendido", date=row.date)
        same_day = schedule.build_update_plan([row], [fixture], 2, today=row.date)
        no_time = schedule.build_update_plan(
            [replace(row, date="2026-04-25", calculated_time=None)], [fixture], 2, today=row.date
        )
        expired = schedule.build_update_plan([row], [fixture], 2, today="2026-04-13")
        awaiting_date = replace(fixture, estado="A reprogramar", date=None)
        stale = schedule.build_update_plan([row], [awaiting_date], 2, today="2026-04-13")
        confirmed = schedule.build_update_plan(
            [replace(row, date="2026-04-25")], [awaiting_date], 2, today="2026-04-13"
        )

        self.assertEqual(same_day.entries[0].values, {"estado": "suspendido", "hora": None})
        self.assertEqual(no_time.entries[0].values["estado"], "programado")
        self.assertEqual(no_time.entries[0].values["dia"], "2026-04-25")
        self.assertIsNone(no_time.entries[0].values["hora"])
        self.assertEqual(expired.entries[0].values, {"estado": "A reprogramar", "dia": None, "hora": None})
        self.assertEqual(stale.entries[0].values, expired.entries[0].values)
        self.assertEqual(confirmed.entries[0].values["estado"], "programado")
        self.assertEqual(confirmed.entries[0].values["dia"], "2026-04-25")

    def test_unique_matches_produce_a_complete_tournament_scoped_plan(self) -> None:
        plan = schedule.build_update_plan(parsed_rows(), fixture_records(), 2)

        self.assertTrue(plan.valid)
        self.assertEqual([entry.target_id for entry in plan.entries], [101, 102, 103, 104])
        self.assertEqual(plan.entries[1].values["hora"], "14:45")
        self.assertEqual(plan.entries[3].values["dia"], "2026-04-20")

    def test_ambiguous_and_missing_targets_are_blocking(self) -> None:
        rows = parsed_rows()
        duplicate = {**INVENTORY[0], "id": 999, "fecha_id": 8}
        ambiguous = schedule.build_update_plan(
            rows,
            fixture_records([*INVENTORY, duplicate]),
            2,
        )
        missing = schedule.build_update_plan(rows, fixture_records(INVENTORY[1:]), 2)

        self.assertFalse(ambiguous.valid)
        self.assertTrue(any("Ambiguous fixture target" in issue for issue in ambiguous.issues))
        self.assertFalse(missing.valid)
        self.assertTrue(any("Missing fixture target" in issue for issue in missing.issues))

        client = FakeClient()
        with self.assertRaisesRegex(ValueError, "invalid or empty"):
            schedule.execute_update_plan(client, ambiguous)
        self.assertEqual(client.update_calls, 0)

    def test_two_schedule_rows_cannot_claim_the_same_fixture_target(self) -> None:
        html = """
            <table>
              <tr><th>CRONOGRAMA</th></tr>
              <tr><th>Domingo 12 de abril de 2026</th></tr>
              <tr><td>Primera</td><td>Argentino</td><td>vs</td><td>El Linqueño</td><td>13:00</td><td>Central</td></tr>
              <tr><th>Domingo 19 de abril de 2026</th></tr>
              <tr><td>Primera</td><td>Argentino</td><td>vs</td><td>El Linqueño</td><td>14:00</td><td>Central</td></tr>
            </table>
        """
        rows = schedule.calculate_schedule_times(schedule.parse_schedule_html(html))

        plan = schedule.build_update_plan(rows, fixture_records(INVENTORY[:1]), 2)

        self.assertEqual(len(rows), 2)
        self.assertFalse(plan.valid)
        self.assertEqual([entry.target_id for entry in plan.entries], [101])
        self.assertTrue(any("matched more than once" in issue for issue in plan.issues))
        client = FakeClient()
        with self.assertRaisesRegex(ValueError, "invalid or empty"):
            schedule.execute_update_plan(client, plan)
        self.assertEqual(client.update_calls, 0)

    def test_unknown_clubs_and_categories_are_reported(self) -> None:
        row = replace(
            parsed_rows()[0],
            category_raw="Reserva",
            category_key=None,
            category_id=None,
            local="UNKNOWN CLUB",
            local_id=None,
        )

        plan = schedule.build_update_plan([row], fixture_records(), 2)

        self.assertFalse(plan.valid)
        self.assertTrue(any("Unknown category" in issue for issue in plan.issues))
        self.assertTrue(any("Unknown local club" in issue for issue in plan.issues))

    def test_dated_fixture_without_time_is_planned_as_a_definir(self) -> None:
        row = replace(
            parsed_rows()[0],
            scheduled_time=None,
            calculated_time=None,
            inherited_time=False,
        )
        plan = schedule.build_update_plan([row], fixture_records(), 2)

        self.assertTrue(plan.valid)
        self.assertEqual(len(plan.entries), 1)
        self.assertEqual(plan.entries[0].values["dia"], "2026-04-12")
        self.assertIsNone(plan.entries[0].values["hora"])
        self.assertEqual(plan.entries[0].values["estado"], "programado")

        client = FakeClient()
        applied = schedule.execute_update_plan(client, plan)

        self.assertEqual(applied, 1)
        self.assertIsNone(client.executed_updates[0][0]["hora"])
        report = schedule.render_report(schedule.OperationContext(tournament_id=2), plan)
        self.assertIn("A DEFINIR | Primera | ARGENTINO vs EL LINQUEÑO", report)

    def test_undated_non_reprogrammed_fixture_remains_blocking(self) -> None:
        row = replace(
            parsed_rows()[0],
            date=None,
            scheduled_time=None,
            calculated_time=None,
            inherited_time=False,
        )

        plan = schedule.build_update_plan([row], fixture_records(), 2)

        self.assertFalse(plan.valid)
        self.assertTrue(any("Missing date" in issue for issue in plan.issues))

    def test_null_visitor_fixture_is_tolerated_and_not_matched(self) -> None:
        bye = {
            "id": 900,
            "torneo_id": 2,
            "categoria_id": 1,
            "local_id": 10,
            "visitante_id": None,
            "fecha_id": 1,
        }
        records = fixture_records([*INVENTORY, bye])

        plan = schedule.build_update_plan(parsed_rows(), records, 2)

        self.assertTrue(plan.valid)
        self.assertEqual(
            [entry.target_id for entry in plan.entries],
            [101, 102, 103, 104],
        )
        self.assertNotIn(900, [entry.target_id for entry in plan.entries])

    def test_execute_checks_target_scope_and_snapshot(self) -> None:
        plan = schedule.build_update_plan(parsed_rows(), fixture_records(), 2)
        client = FakeClient()

        applied = schedule.execute_update_plan(client, plan)

        self.assertEqual(applied, 4)
        for _, filters in client.executed_updates:
            self.assertIn(("torneo_id", 2), filters)
            self.assertIn(("estado", None), filters)
            self.assertIn(("dia", None), filters)
            self.assertEqual(sum(column == "id" for column, _ in filters), 1)

    def test_inventory_at_or_above_safety_limit_is_rejected(self) -> None:
        for inventory_size in (schedule.INVENTORY_LIMIT, schedule.INVENTORY_LIMIT + 1):
            with self.subTest(inventory_size=inventory_size):
                client = FakeClient(inventory=[INVENTORY[0]] * inventory_size)

                with self.assertRaisesRegex(RuntimeError, "safety limit"):
                    schedule.read_fixture_inventory(client, 2)

                self.assertEqual(client.update_calls, 0)
                self.assertEqual(client.limit, schedule.INVENTORY_LIMIT)


class ScheduleCliSafetyTests(unittest.TestCase):
    def test_dry_run_reads_inventory_without_mutating(self) -> None:
        client = FakeClient()
        output = io.StringIO()

        exit_code = schedule.main(
            ["--torneo-id", "2", "--source", str(FIXTURE_PATH)],
            client_factory=lambda: client,
            stdout=output,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(client.update_calls, 0)
        self.assertEqual(client.inventory_filters, [(('torneo_id', 2),)])
        self.assertEqual(client.limit, schedule.INVENTORY_LIMIT)
        self.assertIn("Dry run only", output.getvalue())

    def test_execute_failure_propagates_and_main_returns_nonzero(self) -> None:
        plan = schedule.build_update_plan(parsed_rows(), fixture_records(), 2)
        direct_client = FakeClient(update_error=RuntimeError("database write failed"))

        with self.assertRaisesRegex(RuntimeError, "database write failed"):
            schedule.execute_update_plan(direct_client, plan)
        self.assertEqual(direct_client.update_calls, 1)
        self.assertEqual(direct_client.executed_updates, [])

        cli_client = FakeClient(update_error=RuntimeError("database write failed"))
        error_output = io.StringIO()
        exit_code = schedule.main(
            ["--torneo-id", "2", "--source", str(FIXTURE_PATH), "--execute"],
            client_factory=lambda: cli_client,
            stderr=error_output,
        )

        self.assertEqual(exit_code, 2)
        self.assertIn("database write failed", error_output.getvalue())
        self.assertEqual(cli_client.executed_updates, [])

    def test_import_and_help_need_no_credentials_or_network(self) -> None:
        environment = os.environ.copy()
        for name in ("SUPABASE_URL", "SUPABASE_KEY", "ACTIVE_TORNEO_ID"):
            environment.pop(name, None)
        import_command = (
            "import sys; sys.path.insert(0, 'backend/scripts'); "
            "import scraper_horarios; print('import-ok')"
        )

        imported = subprocess.run(
            [sys.executable, "-c", import_command],
            cwd=REPO_DIR,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        helped = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "scraper_horarios.py"), "--help"],
            cwd=REPO_DIR,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(imported.stdout.strip(), "import-ok")
        self.assertEqual(helped.returncode, 0, helped.stderr)
        self.assertIn("--torneo-id", helped.stdout)
        self.assertIn("--execute", helped.stdout)

    def test_missing_tournament_scope_fails_without_fallback(self) -> None:
        client_factory = mock.Mock(return_value=FakeClient())
        error_output = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            schedule,
            "load_backend_environment",
            return_value=False,
        ):
            exit_code = schedule.main(
                ["--source", str(FIXTURE_PATH)],
                client_factory=client_factory,
                stderr=error_output,
            )

        self.assertEqual(exit_code, 2)
        self.assertIn("Tournament ID is required", error_output.getvalue())
        client_factory.assert_not_called()


class ScheduleReprogramarTests(unittest.TestCase):
    def test_day_and_time_to_confirm_does_not_inherit_previous_date(self) -> None:
        for pending_title in ("Día y hora a confirmar", "Día y horario a confirmar"):
            with self.subTest(pending_title=pending_title):
                html = f"""
                    <table>
                      <tr><th>CRONOGRAMA</th></tr>
                      <tr><th>Lunes 23 de Noviembre de 2026</th></tr>
                      <tr><td>Primera</td><td>El Linqueño</td><td>vs</td><td>C A Pintense</td><td>19:40</td><td>El Linqueño</td></tr>
                      <tr><th>{pending_title}</th></tr>
                      <tr><td>Décima</td><td>Dep Gral Pinto</td><td>vs</td><td>Caset</td><td></td><td>Dep Gral Pinto</td></tr>
                      <tr><td>Primera</td><td>Dep Gral Pinto</td><td>vs</td><td>Caset</td><td></td><td></td></tr>
                    </table>
                """

                rows = schedule.calculate_schedule_times(schedule.parse_schedule_html(html))
                self.assertEqual(len(rows), 3)
                self.assertEqual(rows[0].date, "2026-11-23")
                self.assertEqual(rows[0].calculated_time, "19:40")
                for row in rows[1:]:
                    self.assertIsNone(row.date)
                    self.assertIsNone(row.calculated_time)
                    self.assertTrue(row.is_reprogramar)

    def test_reprogramar_replaces_yesterdays_entry_until_a_new_day_is_published(self) -> None:
        html = """
            <table>
              <tr><th>CRONOGRAMA</th></tr>
              <tr><th>Jueves 19 de Noviembre de 2026 (Novena Fecha)</th></tr>
              <tr><td>Novena</td><td>C A Pintense</td><td>vs</td><td>Dep Gral Pinto</td><td>19:00</td><td>Dep Gral Pinto</td></tr>
              <tr><th>A reprogramar</th></tr>
              <tr><td>Novena</td><td>C A Pintense</td><td>vs</td><td>Dep Gral Pinto</td><td></td><td>NOVENA FECHA</td></tr>
            </table>
        """

        parsed = schedule.parse_schedule_html(html)
        self.assertEqual([row.round_id for row in parsed], [9, 9])

        rows = schedule.calculate_schedule_times(parsed, today="2026-11-19")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].date, "2026-11-19")
        self.assertEqual(rows[0].calculated_time, "19:00")
        self.assertFalse(rows[0].is_reprogramar)

        pending = schedule.calculate_schedule_times(parsed, today="2026-11-20")
        self.assertEqual(pending, [parsed[1]])
        fixture = schedule.FixtureRecord(638, 3, 4, 4, 7, 9, "programado", "2026-11-19")
        plan = schedule.build_update_plan(pending, [fixture], 3, today="2026-11-20")
        self.assertEqual(plan.entries[0].values, {"estado": "A reprogramar", "dia": None, "hora": None})

        for new_day in ("2026-11-20", "2026-11-21", "2026-11-22"):
            with self.subTest(new_day=new_day):
                new_row = replace(parsed[0], date=new_day, round_id=None)
                upcoming = schedule.calculate_schedule_times([*parsed, new_row], today="2026-11-20")
                self.assertEqual(upcoming, [replace(new_row, calculated_time="19:00")])
                plan = schedule.build_update_plan(upcoming, [fixture], 3, today="2026-11-20")
                self.assertEqual(plan.entries[0].values["dia"], new_day)
                self.assertEqual(plan.entries[0].values["estado"], "programado")

    def test_differentiates_day_end_and_reprogramar_section(self) -> None:
        html = """
            <table>
              <tr><th>CRONOGRAMA</th></tr>
              <tr><th>Jueves 24 de Septiembre de 2026</th></tr>
              <tr><td>Octava</td><td>Argentino</td><td>vs</td><td>C A Pintense</td><td>19:00</td><td>El Linqueño</td></tr>
              <tr><td>Primera</td><td>Argentino</td><td>vs</td><td>C A Pintense</td><td></td><td></td></tr>
              <tr><th>A reprogramar</th></tr>
              <tr><td>Décima</td><td>El Linqueño</td><td>vs</td><td>Atl Pasteur</td><td></td><td>El Linqueño</td></tr>
              <tr><td>Octava</td><td>El Linqueño</td><td>vs</td><td>Atl Pasteur</td><td></td><td></td></tr>
            </table>
        """
        rows = schedule.calculate_schedule_times(schedule.parse_schedule_html(html))
        self.assertEqual(len(rows), 4)

        # Scheduled Thursday matches
        self.assertEqual(rows[0].date, "2026-09-24")
        self.assertEqual(rows[0].calculated_time, "19:00")
        self.assertFalse(rows[0].is_reprogramar)

        self.assertEqual(rows[1].date, "2026-09-24")
        self.assertEqual(rows[1].calculated_time, "20:25")
        self.assertFalse(rows[1].is_reprogramar)

        # Reprogramar matches (day context ended)
        self.assertIsNone(rows[2].date)
        self.assertIsNone(rows[2].calculated_time)
        self.assertTrue(rows[2].is_reprogramar)

        self.assertIsNone(rows[3].date)
        self.assertIsNone(rows[3].calculated_time)
        self.assertTrue(rows[3].is_reprogramar)

        inventory = [
            schedule.FixtureRecord(id=201, tournament_id=3, category_id=3, local_id=1, visitor_id=4, round_id=1),
            schedule.FixtureRecord(id=202, tournament_id=3, category_id=1, local_id=1, visitor_id=4, round_id=1),
            schedule.FixtureRecord(id=203, tournament_id=3, category_id=5, local_id=8, visitor_id=2, round_id=1, estado="suspendido"),
            schedule.FixtureRecord(id=204, tournament_id=3, category_id=3, local_id=8, visitor_id=2, round_id=1, estado="A reprogramar"),
        ]
        plan = schedule.build_update_plan(rows, inventory, 3)
        self.assertTrue(plan.valid)
        self.assertEqual(len(plan.entries), 4)

        # Entry 201: Octava Argentino vs Pintense
        self.assertEqual(plan.entries[0].values["dia"], "2026-09-24")
        self.assertEqual(plan.entries[0].values["hora"], "19:00")
        self.assertEqual(plan.entries[0].values["estado"], "programado")

        # Entry 202: Primera Argentino vs Pintense
        self.assertEqual(plan.entries[1].values["dia"], "2026-09-24")
        self.assertEqual(plan.entries[1].values["hora"], "20:25")
        self.assertEqual(plan.entries[1].values["estado"], "programado")

        # Entry 203: Décima El Linqueño vs Atl Pasteur awaits a new date.
        self.assertIsNone(plan.entries[2].values["dia"])
        self.assertIsNone(plan.entries[2].values["hora"])
        self.assertEqual(plan.entries[2].values["estado"], "A reprogramar")

        # Entry 204: Octava El Linqueño vs Atl Pasteur still awaits a new date.
        self.assertIsNone(plan.entries[3].values["dia"])
        self.assertIsNone(plan.entries[3].values["hora"])
        self.assertEqual(plan.entries[3].values["estado"], "A reprogramar")

        report = schedule.render_report(schedule.OperationContext(tournament_id=3), plan)
        self.assertIn("A REPROGRAMAR | Décima | EL LINQUEÑO vs ATL PASTEUR | El Linqueño (A reprogramar)", report)
        self.assertIn("A REPROGRAMAR | Octava | EL LINQUEÑO vs ATL PASTEUR | El Linqueño (A reprogramar)", report)


if __name__ == "__main__":
    unittest.main()
