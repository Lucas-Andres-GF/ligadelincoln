# -*- coding: utf-8 -*-
"""Tournament-scoped schedule ingestion with a dry-run-first CLI."""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, TextIO
from urllib.parse import urlparse
from urllib.request import urlopen

from operation_common import (
    A_REPROGRAMAR,
    ANNUAL_TOURNAMENT_ID,
    OperationContext,
    add_operation_arguments,
    argentina_today,
    load_backend_environment,
    operation_context_from_args,
    validate_positive_tournament_id,
)


DEFAULT_SOURCE_URL = "https://www.ligaamateurdedeportes.com.ar/horarios.html"
INVENTORY_LIMIT = 1000
SPRING_SUMMER_2026_ID = 3

DURATION_MINUTES = {
    "primera": 105,
    "septima": 95,
    "octava": 85,
    "novena": 75,
    "decima": 65,
}

MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

DATE_PATTERN = re.compile(
    r"(?:lunes|martes|miércoles|miercoles|jueves|viernes|sábado|sabado|domingo)"
    r"\s*,?\s+(\d{1,2})\s+(?:de\s+)?([A-Za-zÁÉÍÓÚáéíóúÑñ]+)\s+de\s+(\d{4})",
    re.IGNORECASE,
)
ROUND_PATTERN = re.compile(r"fecha\s*(\d+)", re.IGNORECASE)
TIME_PATTERN = re.compile(r"(\d{1,2})[:.](\d{2})")
ROUND_WORDS = {
    "primera": 1,
    "segunda": 2,
    "tercera": 3,
    "cuarta": 4,
    "quinta": 5,
    "sexta": 6,
    "septima": 7,
    "octava": 8,
    "novena": 9,
    "decima": 10,
}


class ScheduleParseError(ValueError):
    """Raised when the official schedule structure cannot be interpreted."""


@dataclass(frozen=True)
class ScheduleRow:
    source_row: int
    date: Optional[str]
    round_id: Optional[int]
    category_raw: str
    category_key: Optional[str]
    category_id: Optional[int]
    local: str
    local_id: Optional[int]
    visitor: str
    visitor_id: Optional[int]
    scheduled_time: Optional[str]
    inherited_time: bool
    venue: str
    calculated_time: Optional[str] = None
    is_reprogramar: bool = False


@dataclass(frozen=True)
class FixtureRecord:
    id: int
    tournament_id: int
    category_id: int
    local_id: int
    visitor_id: Optional[int]
    round_id: Optional[int]
    estado: Optional[str] = None
    date: Optional[str] = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "FixtureRecord":
        return cls(
            id=int(value["id"]),
            tournament_id=int(value["torneo_id"]),
            category_id=int(value["categoria_id"]),
            local_id=int(value["local_id"]),
            visitor_id=(
                int(value["visitante_id"])
                if value.get("visitante_id") is not None
                else None
            ),
            round_id=(int(value["fecha_id"]) if value.get("fecha_id") is not None else None),
            estado=str(value["estado"]) if value.get("estado") is not None else None,
            date=str(value["dia"]) if value.get("dia") is not None else None,
        )


@dataclass(frozen=True)
class UpdatePlanEntry:
    target_id: int
    row: ScheduleRow
    values: Mapping[str, Any]
    previous_state: Optional[str]
    previous_date: Optional[str]


@dataclass(frozen=True)
class UpdatePlan:
    tournament_id: int
    entries: tuple[UpdatePlanEntry, ...]
    issues: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return bool(self.entries) and not self.issues


class _ScheduleTableParser(HTMLParser):
    """Table extractor that preserves nested tables, sufficient for the official schedule markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._stack: list[dict[str, Any]] = []

    def _frame(self) -> Optional[dict[str, Any]]:
        return self._stack[-1] if self._stack else None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        del attrs
        tag = tag.lower()
        if tag == "table":
            self._stack.append({"rows": [], "row": None, "cell": None})
            return
        frame = self._frame()
        if frame is None:
            return
        if tag == "tr":
            frame["row"] = []
        elif tag in {"td", "th"} and frame["row"] is not None:
            frame["cell"] = []
        elif tag == "br" and frame["cell"] is not None:
            frame["cell"].append(" ")

    def handle_data(self, data: str) -> None:
        frame = self._frame()
        if frame is not None and frame["cell"] is not None:
            frame["cell"].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        frame = self._frame()
        if frame is None:
            return
        if tag in {"td", "th"} and frame["cell"] is not None:
            text = " ".join("".join(frame["cell"]).split())
            if frame["row"] is not None:
                frame["row"].append(text)
            frame["cell"] = None
        elif tag == "tr":
            if frame["row"]:
                frame["rows"].append(frame["row"])
            frame["row"] = None
            frame["cell"] = None
        elif tag == "table":
            finished = self._stack.pop()
            if finished["rows"]:
                self.tables.append(finished["rows"])


def _identity_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    alphanumeric = re.sub(r"[^A-Za-z0-9]+", " ", without_accents)
    return " ".join(alphanumeric.upper().split())


def _identity_indexes() -> tuple[dict[str, int], dict[str, tuple[str, int]]]:
    # Importing config is intentionally deferred until parsing needs identities.
    # This keeps module import and --help independent from credentials and DB clients.
    from config import CATEGORIAS, MAPEO_CLUBES

    clubs: dict[str, int] = {}
    for source_name, club_id in MAPEO_CLUBES.items():
        key = _identity_text(source_name)
        existing = clubs.get(key)
        if existing is not None and existing != club_id:
            raise RuntimeError(f"Conflicting authoritative club identity for {source_name!r}")
        clubs[key] = club_id

    categories = {
        _identity_text(source_name): (source_name, category_id)
        for source_name, category_id in CATEGORIAS.items()
    }
    return clubs, categories


def normalize_team_name(name: str) -> str:
    return " ".join(name.strip().upper().split())


def resolve_club_id(name: str) -> Optional[int]:
    clubs, _ = _identity_indexes()
    return clubs.get(_identity_text(name))


def resolve_category(category: str) -> tuple[Optional[str], Optional[int]]:
    _, categories = _identity_indexes()
    normalized = _identity_text(category)
    resolved = categories.get(normalized)
    if resolved is None:
        return None, None
    return resolved


def _parse_date(match: re.Match[str]) -> str:
    day, raw_month, year = match.groups()
    month = MONTHS.get(_identity_text(raw_month).lower())
    if month is None:
        raise ScheduleParseError(f"Unknown Spanish month: {raw_month}")
    return f"{int(year):04d}-{month:02d}-{int(day):02d}"


def _parse_time(value: str) -> Optional[str]:
    match = TIME_PATTERN.fullmatch(value.strip())
    if match is None:
        return None
    hour, minute = (int(part) for part in match.groups())
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _parse_round_id(value: str) -> Optional[int]:
    numeric = ROUND_PATTERN.search(value)
    if numeric is not None:
        return int(numeric.group(1))
    normalized = _identity_text(value).lower()
    return next(
        (round_id for word, round_id in ROUND_WORDS.items() if f"{word} fecha" in normalized),
        None,
    )


def _schedule_table_score(rows: list[list[str]]) -> int:
    """Identify the official schedule by its schema, not by an editorial title."""
    has_header = False
    fixture_rows = 0
    date_rows = 0
    for cells in rows:
        normalized_cells = [_identity_text(cell) for cell in cells]
        normalized_row = " ".join(normalized_cells)
        if all(label in normalized_row for label in ("DIVISION", "LOCAL", "VISITANTE", "HORA", "CANCHA")):
            has_header = True
        if len(cells) >= 4 and normalized_cells[2] == "VS":
            fixture_rows += 1
        if DATE_PATTERN.search(" ".join(cells)) is not None:
            date_rows += 1
    if not has_header or fixture_rows == 0:
        return 0
    return fixture_rows * 10 + date_rows


def _select_schedule_table(tables: Sequence[list[list[str]]]) -> Optional[list[list[str]]]:
    titled = next(
        (rows for rows in tables if "CRONOGRAMA" in _identity_text(" ".join(sum(rows, [])))),
        None,
    )
    if titled is not None:
        return titled

    scored = [(_schedule_table_score(rows), rows) for rows in tables]
    score, table = max(scored, key=lambda item: item[0], default=(0, None))
    return table if score > 0 else None


def parse_schedule_html(html: str) -> list[ScheduleRow]:
    """Parse fixture-like rows from the official schedule table."""
    parser = _ScheduleTableParser()
    parser.feed(html)
    table = _select_schedule_table(parser.tables)
    if table is None:
        raise ScheduleParseError(
            "Schedule table containing CRONOGRAMA or the official schedule headers was not found"
        )

    rows: list[ScheduleRow] = []
    current_date: Optional[str] = None
    current_round: Optional[int] = None
    last_time: Optional[str] = None
    last_venue = ""
    ignore_postponed_block = False
    is_reprogramar_block = False

    for source_row, cells in enumerate(table, start=1):
        text = " ".join(cells)
        normalized_text = _identity_text(text).lower()
        date_match = DATE_PATTERN.search(text)
        if date_match is not None:
            current_date = _parse_date(date_match)
            is_postponed = "postergado" in normalized_text
            current_round = _parse_round_id(text)
            ignore_postponed_block = is_postponed and current_round is None
            is_reprogramar_block = False
            last_time = None
            last_venue = ""
            continue

        if "postergado" in normalized_text and len(cells) < 3:
            ignore_postponed_block = True
            is_reprogramar_block = False
            current_date = None
            current_round = None
            last_time = None
            last_venue = ""
            continue

        pending_schedule_terms = (
            "reprogramar",
            "a definir",
            "dia y hora a confirmar",
            "dia y horario a confirmar",
        )
        if any(term in normalized_text for term in pending_schedule_terms) and len(cells) < 4:
            is_reprogramar_block = True
            ignore_postponed_block = False
            current_date = None
            current_round = None
            last_time = None
            last_venue = ""
            continue

        if ignore_postponed_block or len(cells) < 4:
            continue
        if len(cells) < 3 or cells[2].strip().lower() not in {"vs", "vs."}:
            continue

        local = normalize_team_name(cells[1])
        visitor = normalize_team_name(cells[3])
        if not local or not visitor:
            continue

        category_raw = cells[0].strip()
        category_key, category_id = resolve_category(category_raw)
        explicit_time = _parse_time(cells[4].replace(".", ":")) if len(cells) >= 5 else None
        inherited_time = explicit_time is None and last_time is not None and not is_reprogramar_block
        scheduled_time = explicit_time or (last_time if not is_reprogramar_block else None)
        if explicit_time is not None and not is_reprogramar_block:
            last_time = explicit_time
        if len(cells) >= 6 and cells[5].strip():
            last_venue = cells[5].strip()

        row_round = current_round
        if is_reprogramar_block and row_round is None:
            row_round = _parse_round_id(last_venue)

        rows.append(
            ScheduleRow(
                source_row=source_row,
                date=current_date,
                round_id=row_round,
                category_raw=category_raw,
                category_key=category_key,
                category_id=category_id,
                local=local,
                local_id=resolve_club_id(local),
                visitor=visitor,
                visitor_id=resolve_club_id(visitor),
                scheduled_time=scheduled_time,
                inherited_time=inherited_time,
                venue=last_venue,
                is_reprogramar=is_reprogramar_block,
            )
        )

    return rows


def _add_minutes(value: str, minutes: int) -> str:
    hour, minute = (int(part) for part in value.split(":"))
    total = hour * 60 + minute + minutes
    return f"{total // 60:02d}:{total % 60:02d}"


def calculate_schedule_times(
    rows: Iterable[ScheduleRow], *, today: Optional[str] = None
) -> list[ScheduleRow]:
    """Deduplicate source rows and calculate inherited kickoff times per date/venue."""
    today = today or argentina_today()
    source_rows = list(rows)
    unique: list[ScheduleRow] = []
    seen: set[tuple[Any, ...]] = set()
    for row in source_rows:
        key = (
            row.date,
            row.round_id,
            row.category_raw,
            row.local,
            row.visitor,
        )
        if key not in seen:
            seen.add(key)
            unique.append(row)

    groups: dict[tuple[Optional[str], str], list[ScheduleRow]] = {}
    for row in unique:
        groups.setdefault((row.date, row.venue), []).append(row)

    calculated: list[ScheduleRow] = []
    for group in groups.values():
        current_time: Optional[str] = None
        previous_category: Optional[str] = None
        for row in group:
            if row.is_reprogramar:
                calculated.append(replace(row, calculated_time=None))
                continue
            if row.inherited_time and current_time is not None:
                duration = DURATION_MINUTES.get(previous_category or "", 80)
                current_time = _add_minutes(current_time, duration)
            else:
                current_time = row.scheduled_time
            calculated.append(replace(row, calculated_time=current_time))
            previous_category = row.category_key
    return prefer_current_schedule_rows(calculated, today)


def prefer_current_schedule_rows(rows: list[ScheduleRow], today: str) -> list[ScheduleRow]:
    """Resolve dated and undated copies of the same match in the chronogram."""
    rounds_by_match: dict[tuple[Any, ...], set[int]] = {}
    for row in rows:
        matchup = (row.category_id, row.local_id, row.visitor_id)
        if None not in matchup and row.round_id is not None:
            rounds_by_match.setdefault(matchup, set()).add(row.round_id)

    def fixture_key(row: ScheduleRow) -> tuple[Any, ...]:
        matchup = (row.category_id, row.local_id, row.visitor_id)
        rounds = rounds_by_match.get(matchup, set())
        inferred_round = next(iter(rounds)) if len(rounds) == 1 else None
        return (*matchup, row.round_id or inferred_round)

    pending = {fixture_key(row) for row in rows if row.is_reprogramar}
    upcoming = {fixture_key(row) for row in rows if row.date and row.date >= today}
    return [
        row for row in rows
        if not (
            (row.is_reprogramar and fixture_key(row) in upcoming)
            or (row.date and row.date < today and fixture_key(row) in pending)
        )
    ]


def fetch_schedule_html(source: str = DEFAULT_SOURCE_URL, timeout: float = 30.0) -> str:
    """Read schedule HTML from a local recovery file or an HTTP(S) source."""
    local_path = Path(source)
    if local_path.is_file():
        return local_path.read_text(encoding="utf-8")

    parsed = urlparse(source)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Schedule source is not a readable file or HTTP(S) URL: {source}")

    with urlopen(source, timeout=timeout) as response:  # noqa: S310 - operator-selected URL
        encoding = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(encoding)


def read_fixture_inventory(client: Any, tournament_id: int) -> list[FixtureRecord]:
    """Read one bounded, tournament-scoped fixture inventory."""
    tournament_id = validate_positive_tournament_id(tournament_id)
    response = (
        client.table("partidos")
        .select("id,torneo_id,categoria_id,local_id,visitante_id,fecha_id,estado,dia")
        .eq("torneo_id", tournament_id)
        .limit(INVENTORY_LIMIT)
        .execute()
    )
    data = response.data or []
    if len(data) >= INVENTORY_LIMIT:
        raise RuntimeError(
            f"Fixture inventory reached the safety limit of {INVENTORY_LIMIT}; refusing a partial plan"
        )
    return [FixtureRecord.from_mapping(item) for item in data]


def _row_label(row: ScheduleRow) -> str:
    return f"row {row.source_row}: {row.category_raw} | {row.local} vs {row.visitor}"


def build_update_plan(
    rows: Iterable[ScheduleRow],
    fixtures: Iterable[FixtureRecord],
    tournament_id: int,
    *,
    today: Optional[str] = None,
) -> UpdatePlan:
    """Match every schedule row to exactly one fixture before any mutation."""
    tournament_id = validate_positive_tournament_id(tournament_id)
    today = today or argentina_today()
    schedule_rows = list(rows)
    scoped_fixtures = [item for item in fixtures if item.tournament_id == tournament_id]
    entries: list[UpdatePlanEntry] = []
    issues: list[str] = []
    warnings: list[str] = []
    claimed_targets: set[int] = set()

    if not schedule_rows:
        issues.append("No schedule rows were parsed")

    for row in schedule_rows:
        label = _row_label(row)
        row_issues: list[str] = []
        if row.category_id is None:
            row_issues.append(f"Unknown category at {label}")
        if row.local_id is None:
            row_issues.append(f"Unknown local club at {label}")
        if row.visitor_id is None:
            row_issues.append(f"Unknown visiting club at {label}")
        if not row.is_reprogramar:
            if row.date is None:
                row_issues.append(f"Missing date at {label}")
            # The official schedule sometimes publishes a dated fixture before
            # confirming its kickoff time.  Keep that fixture actionable and
            # write a null time so the UI can present it as "A DEFINIR".
        if row_issues:
            issues.extend(row_issues)
            continue

        candidates = [
            fixture
            for fixture in scoped_fixtures
            if fixture.category_id == row.category_id
            and fixture.local_id == row.local_id
            and fixture.visitor_id == row.visitor_id
        ]
        matches = [
            fixture for fixture in candidates
            if row.round_id is None or fixture.round_id == row.round_id
        ] or candidates
        if not matches:
            issues.append(f"Missing fixture target for {label}")
            continue
        if len(matches) > 1:
            issues.append(f"Ambiguous fixture target ({len(matches)} matches) for {label}")
            continue

        target = matches[0]
        if target.id in claimed_targets:
            issues.append(f"Fixture target {target.id} was matched more than once ({label})")
            continue
        claimed_targets.add(target.id)
        if row.round_id is not None and row.round_id != target.round_id:
            fixture_round = target.round_id if target.round_id is not None else "unspecified"
            warnings.append(
                f"Round mismatch for {label}: schedule round {row.round_id}, "
                f"fixture round {fixture_round}; using unique target {target.id}"
            )
        next_status = target.estado if target.estado == "jugado" else "programado"
        values = {
            "dia": row.date,
            "hora": row.calculated_time,
            "cancha": row.venue or None,
            "estado": next_status,
        }
        confirmed_new_slot = bool(row.date and row.date >= today and row.date != target.date)
        if target.estado == "jugado" and row.is_reprogramar:
            values = {"estado": "jugado"}
        elif target.estado == "suspendido" and not confirmed_new_slot and target.date and target.date >= today:
            values = {"estado": "suspendido", "hora": None}
        elif target.estado != "jugado" and (
            row.is_reprogramar
            or (target.estado in {"suspendido", A_REPROGRAMAR} and not confirmed_new_slot)
        ):
            values = {"estado": A_REPROGRAMAR, "dia": None, "hora": None}
        entries.append(
            UpdatePlanEntry(
                target_id=target.id,
                row=row,
                values=values,
                previous_state=target.estado,
                previous_date=target.date,
            )
        )

    return UpdatePlan(
        tournament_id=tournament_id,
        entries=tuple(entries),
        issues=tuple(issues),
        warnings=tuple(warnings),
    )


def render_report(context: OperationContext, plan: UpdatePlan) -> str:
    """Render a deterministic preview suitable for operators and tests."""
    lines = [
        f"Schedule operation: mode={context.mode} tournament_id={context.tournament_id}",
        f"Planned updates: {len(plan.entries)}",
    ]
    for entry in plan.entries:
        row = entry.row
        time_display = (
            f"{row.date} {row.calculated_time}"
            if row.date and row.calculated_time
            else "A DEFINIR"
        )
        status_suffix = " (A reprogramar)" if row.is_reprogramar else ""
        if entry.values["estado"] == "suspendido":
            time_display = "SUSPENDIDO"
        elif entry.values["estado"] == A_REPROGRAMAR:
            time_display = "A REPROGRAMAR"
        elif entry.values["estado"] == "jugado" and row.is_reprogramar:
            time_display = "JUGADO"
        lines.append(
            f"  TARGET {entry.target_id}: {time_display} | "
            f"{row.category_raw} | {row.local} vs {row.visitor} | {row.venue or '-'}{status_suffix}"
        )
    lines.extend(f"  WARNING: {warning}" for warning in plan.warnings)
    if plan.issues:
        lines.append(f"Blocking issues: {len(plan.issues)}")
        lines.extend(f"  ERROR: {issue}" for issue in plan.issues)
    else:
        lines.append("Blocking issues: 0")
    return "\n".join(lines)


def execute_update_plan(client: Any, plan: UpdatePlan) -> int:
    """Apply only prevalidated target IDs, retaining defensive tournament scope."""
    if not plan.valid:
        raise ValueError("Refusing to execute an invalid or empty schedule plan")

    applied = 0
    for entry in plan.entries:
        query = (
            client.table("partidos")
            .update(dict(entry.values))
            .eq("id", entry.target_id)
            .eq("torneo_id", plan.tournament_id)
        )
        for column, value in (("estado", entry.previous_state), ("dia", entry.previous_date)):
            query = query.is_(column, "null") if value is None else query.eq(column, value)
        applied += len(query.execute().data or [])
    return applied


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Preview or apply tournament-scoped schedule updates.",
    )
    add_operation_arguments(parser)
    parser.add_argument(
        "--source",
        default=DEFAULT_SOURCE_URL,
        help="Official schedule URL or a local HTML recovery file.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP source timeout in seconds (default: 30).",
    )
    return parser


def _database_client() -> Any:
    from config import supabase

    return supabase


def scope_shared_schedule(
    rows: Sequence[ScheduleRow],
    fixtures: Sequence[FixtureRecord],
    tournament_id: int,
    today: str,
) -> list[ScheduleRow]:
    """Identify the tournament of each row in the shared official bulletin."""
    fixtures_by_match: dict[tuple[Optional[int], Optional[int], Optional[int]], list[FixtureRecord]] = {}
    for fixture in fixtures:
        if fixture.visitor_id is not None:
            key = (fixture.category_id, fixture.local_id, fixture.visitor_id)
            fixtures_by_match.setdefault(key, []).append(fixture)

    scoped_rows = []
    for row in rows:
        candidates = fixtures_by_match.get((row.category_id, row.local_id, row.visitor_id), [])
        tournaments = {fixture.tournament_id for fixture in candidates}
        if len(tournaments) > 1:
            same_day = {item.tournament_id for item in candidates if row.date and item.date == row.date}
            same_round = {
                item.tournament_id for item in candidates if row.round_id is not None and item.round_id == row.round_id
            }
            pending = {item.tournament_id for item in candidates if item.estado != "jugado"}
            if len(same_day) == 1:
                tournaments = same_day
            elif len(same_round) == 1:
                tournaments = same_round
            elif (row.date is None or row.date >= today) and len(pending) == 1:
                tournaments = pending
        if len(tournaments) != 1:
            raise ScheduleParseError(f"No se pudo identificar un único torneo para {_row_label(row)}.")
        if tournament_id in tournaments:
            scoped_rows.append(row)
    return scoped_rows


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    client_factory: Optional[Callable[[], Any]] = None,
    fetcher: Optional[Callable[[str, float], str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    """Run the schedule operation and return a process-compatible exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    output = stdout or sys.stdout
    error_output = stderr or sys.stderr

    try:
        load_backend_environment()
        context = operation_context_from_args(args)
        html = (fetcher or fetch_schedule_html)(args.source, args.timeout)
        parsed_rows = parse_schedule_html(html)
        client = (client_factory or _database_client)()
        inventory = read_fixture_inventory(client, context.tournament_id)
        today = argentina_today()
        shared_tournaments = (SPRING_SUMMER_2026_ID, ANNUAL_TOURNAMENT_ID)
        if context.tournament_id in shared_tournaments and parsed_rows:
            other_tournament = next(item for item in shared_tournaments if item != context.tournament_id)
            other_inventory = read_fixture_inventory(client, other_tournament)
            parsed_rows = scope_shared_schedule(parsed_rows, inventory + other_inventory, context.tournament_id, today)
            if not parsed_rows:
                print(f"El cronograma no tiene partidos para el torneo {context.tournament_id}.", file=output)
                return 0
        calculated_rows = calculate_schedule_times(parsed_rows, today=today)
        plan = build_update_plan(calculated_rows, inventory, context.tournament_id, today=today)
        print(render_report(context, plan), file=output)
        if not plan.valid:
            return 1
        if context.execute:
            applied = execute_update_plan(client, plan)
            print(f"Applied updates: {applied}", file=output)
        else:
            print("Dry run only; no database mutations were attempted.", file=output)
        return 0
    except Exception as exc:
        print(f"Schedule operation failed: {exc}", file=error_output)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
