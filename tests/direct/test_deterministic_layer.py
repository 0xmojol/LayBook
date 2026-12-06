"""Deterministic layer: the table, the half-minute arithmetic, the accrual.

Every model answer here is mocked, so what is under test is what the code does
after the answer arrives: which event codes survive the filter, how many minutes
count, where the statement falls on the allowance boundary, and what it costs.
"""

import json

import pytest


HANDY = {
    "allowance_minutes": 2_880,
    "rate_cents_per_minute": 833,
}


@pytest.fixture()
def book(direct_deploy):
    return direct_deploy("contracts/lay_book.py")


def mock_events(direct_vm, events):
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LAY_CLOCK", json.dumps({"e": events}))


def open_handy(book, voyage_id="voy-1"):
    return json.loads(book.open_voyage(voyage_id, "HANDY"))


def add(book, voyage_id, statement="cargo work as described in the log"):
    return json.loads(book.record_laytime(voyage_id, statement))


# ---------------------------------------------------------------------------
# opening a clock needs no model at all
# ---------------------------------------------------------------------------


def test_opening_uses_the_class_table_and_no_model(book, direct_vm):
    record = open_handy(book)
    assert record["vessel_class"] == "HANDY"
    assert record["allowance_minutes"] == HANDY["allowance_minutes"]
    assert record["rate_cents_per_minute"] == HANDY["rate_cents_per_minute"]
    assert record["remaining_minutes"] == 2_880
    assert record["counted_minutes"] == 0
    assert record["amount_cents"] == 0
    assert record["position"] == "INSIDE_ALLOWANCE"
    assert record["status"] == "OPEN"
    assert record["statement_count"] == 0
    assert record["statements"] == []
    # nothing was asked of a model, so a stale mock cannot have been consumed
    assert "Illustrative event table" in record["limitation"]


def test_the_class_view_reports_days_and_hours(book):
    payload = json.loads(book.get_vessel_class("handy"))
    assert payload["allowance_minutes"] == 2_880
    assert payload["allowance_hours"] == 48
    assert payload["rate_cents_per_day"] == 833 * 1_440


def test_the_event_table_is_readable_without_a_voyage(book):
    payload = json.loads(book.get_event_table())
    shares = {row["code"]: row["share"] for row in payload["events"]}
    assert shares["LOADING"] == "1/1"
    assert shares["WAITING_BERTH"] == "1/1"
    assert shares["SHIFTING"] == "1/2"
    assert shares["WEATHER"] == "0/1"
    assert shares["BREAKDOWN"] == "0/1"
    assert payload["max_statement_minutes"] == 10_080


def test_opening_rejects_an_unknown_class(book):
    with pytest.raises(Exception, match="unknown vessel_class"):
        book.open_voyage("voy-1", "CAPESIZE")


def test_opening_rejects_a_reused_voyage_id(book):
    open_handy(book)
    with pytest.raises(Exception, match="already opened"):
        open_handy(book)


def test_opening_rejects_an_empty_id(book):
    with pytest.raises(Exception, match="voyage_id"):
        book.open_voyage("   ", "HANDY")


# ---------------------------------------------------------------------------
# what counts and what is excepted
# ---------------------------------------------------------------------------


def test_loading_counts_and_weather_is_excepted(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}, {"c": "WEATHER", "m": 240}])
    record = add(book, "voy-1")

    assert record["counted_minutes"] == 300
    assert record["excepted_minutes"] == 240
    assert record["remaining_minutes"] == 2_580
    assert record["on_demurrage_minutes"] == 0
    assert record["amount_cents"] == 0
    assert record["position"] == "INSIDE_ALLOWANCE"


def test_half_laytime_floors_to_whole_minutes_but_keeps_the_half(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "SHIFTING", "m": 45}])
    record = add(book, "voy-1")

    entry = record["statements"][0]
    assert entry["counted_halves"] == 45
    assert entry["counted_minutes"] == 22
    assert record["counted_minutes"] == 22
    assert record["excepted_minutes"] == 22
    assert record["amount_cents"] == 0


def test_a_statement_of_pure_exceptions_costs_nothing(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "WEATHER", "m": 600}])
    record = add(book, "voy-1")

    assert record["statement_count"] == 1
    assert record["counted_minutes"] == 0
    assert record["excepted_minutes"] == 600
    assert record["remaining_minutes"] == 2_880
    assert record["amount_cents"] == 0


def test_a_breakdown_is_excepted(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "BREAKDOWN", "m": 120}, {"c": "WAITING_BERTH", "m": 60}])
    record = add(book, "voy-1")

    assert record["counted_minutes"] == 60
    assert record["excepted_minutes"] == 120


# ---------------------------------------------------------------------------
# the boundary: one statement can be half inside and half on demurrage
# ---------------------------------------------------------------------------


def test_a_statement_can_straddle_the_allowance(book, direct_vm):
    open_handy(book)

    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book, "voy-1")

    mock_events(direct_vm, [{"c": "SHIFTING", "m": 45}])
    add(book, "voy-1")

    # 645 counted halves used, so 5 115 halves are still inside the allowance
    mock_events(direct_vm, [{"c": "LOADING", "m": 2_570}])
    record = add(book, "voy-1")

    entry = record["statements"][2]
    assert entry["counted_halves"] == 5_140
    assert entry["inside_minutes"] == 2_557
    assert entry["on_demurrage_minutes"] == 12
    assert entry["unbilled_halves"] == 1
    assert entry["amount_cents"] == 12 * 833

    assert record["remaining_minutes"] == 0
    assert record["on_demurrage_minutes"] == 12
    assert record["amount_cents"] == 9_996
    assert record["position"] == "ON_DEMURRAGE"


def test_the_clock_bills_every_minute_past_the_allowance(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 1_440}])
    add(book, "voy-1")
    mock_events(direct_vm, [{"c": "LOADING", "m": 1_440}])
    add(book, "voy-1")

    # exactly at the allowance: on demurrage, nothing billed yet
    mock_events(direct_vm, [{"c": "WAITING_BERTH", "m": 10}])
    record = add(book, "voy-1")
    assert record["counted_minutes"] == 2_890
    assert record["on_demurrage_minutes"] == 10
    assert record["amount_cents"] == 10 * 833
    assert record["position"] == "ON_DEMURRAGE"


def test_the_ledger_replays_the_boundary_per_statement(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 2_000}])
    add(book, "voy-1")
    mock_events(direct_vm, [{"c": "LOADING", "m": 1_000}])
    add(book, "voy-1")

    ledger = json.loads(book.get_ledger("voy-1"))
    assert ledger["allowance_minutes"] == 2_880
    assert ledger["rows"][0]["used_minutes_after"] == 2_000
    assert ledger["rows"][0]["remaining_minutes_after"] == 880
    assert ledger["rows"][0]["on_demurrage_minutes"] == 0
    assert ledger["rows"][1]["inside_minutes"] == 880
    assert ledger["rows"][1]["on_demurrage_minutes"] == 120
    assert ledger["rows"][1]["remaining_minutes_after"] == 0
    assert ledger["amount_cents"] == 120 * 833


def test_a_higher_class_gets_more_time_and_costs_more(book, direct_vm):
    book.open_voyage("voy-p", "PANAMAX")
    mock_events(direct_vm, [{"c": "LOADING", "m": 4_320}])
    at_the_line = add(book, "voy-p")
    assert at_the_line["counted_minutes"] == 4_320
    assert at_the_line["amount_cents"] == 0
    assert at_the_line["position"] == "ON_DEMURRAGE"

    mock_events(direct_vm, [{"c": "LOADING", "m": 60}])
    over = add(book, "voy-p")
    assert over["amount_cents"] == 60 * 1_666


# ---------------------------------------------------------------------------
# the answer space belongs to the code
# ---------------------------------------------------------------------------


def test_an_unknown_event_code_resolves_to_nothing(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "STRIKE", "m": 240}])
    with pytest.raises(Exception, match="no usable event"):
        add(book, "voy-1")

    # the clock did not move
    record = json.loads(book.get_voyage("voy-1"))
    assert record["statement_count"] == 0
    assert record["counted_minutes"] == 0
    assert record["amount_cents"] == 0


def test_a_statement_above_the_weekly_cap_resolves_to_nothing(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 7_000}, {"c": "DISCHARGE", "m": 4_000}])
    with pytest.raises(Exception, match="no usable event"):
        add(book, "voy-1")


def test_a_bad_duration_is_dropped_not_counted(book, direct_vm):
    open_handy(book)
    mock_events(
        direct_vm,
        [
            {"c": "LOADING", "m": 120},
            {"c": "WAITING_BERTH", "m": 0},
            {"c": "SHIFTING", "m": -30},
            {"c": "DISCHARGE", "m": "abc"},
            {"c": "BREAKDOWN", "m": 20_000},
        ],
    )
    record = add(book, "voy-1")
    assert record["counted_minutes"] == 120
    assert [row["code"] for row in record["statements"][0]["events"]] == ["LOADING"]


def test_the_same_code_twice_is_merged(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "loading", "m": 100}, {"c": "LOADING", "m": 50}])
    record = add(book, "voy-1")
    assert record["counted_minutes"] == 150
    assert len(record["statements"][0]["events"]) == 1


def test_event_codes_are_case_and_space_insensitive(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": " loading ", "m": 90}])
    record = add(book, "voy-1")
    assert record["statements"][0]["events"][0]["code"] == "LOADING"
    assert record["counted_minutes"] == 90


# ---------------------------------------------------------------------------
# the ledger cannot be polluted
# ---------------------------------------------------------------------------


def test_a_short_statement_is_rejected(book):
    open_handy(book)
    with pytest.raises(Exception, match="8-600"):
        book.record_laytime("voy-1", "rain")


def test_a_statement_with_too_many_words_is_rejected(book):
    open_handy(book)
    with pytest.raises(Exception, match="too many words"):
        book.record_laytime("voy-1", "word " * 90)


def test_a_statement_on_an_unknown_voyage_is_rejected(book):
    with pytest.raises(Exception, match="not found"):
        book.record_laytime("ghost", "cargo work as described in the log")


def test_only_the_opener_can_add_statements(book, direct_vm, direct_alice):
    open_handy(book)
    direct_vm.sender = direct_alice
    with pytest.raises(Exception, match="only the opener"):
        book.record_laytime("voy-1", "cargo work as described in the log")


def test_the_statement_limit_is_enforced(book, direct_vm):
    open_handy(book)
    for _ in range(12):
        mock_events(direct_vm, [{"c": "WEATHER", "m": 30}])
        add(book, "voy-1")
    mock_events(direct_vm, [{"c": "WEATHER", "m": 30}])
    with pytest.raises(Exception, match="statement limit"):
        add(book, "voy-1")


# ---------------------------------------------------------------------------
# closing
# ---------------------------------------------------------------------------


def test_closing_freezes_the_clock(book, direct_vm):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 500}])
    add(book, "voy-1")

    closed = json.loads(book.close_voyage("voy-1"))
    assert closed["status"] == "CLOSED"
    assert closed["closed_at_minutes"] == 500

    mock_events(direct_vm, [{"c": "LOADING", "m": 500}])
    with pytest.raises(Exception, match="voyage is closed"):
        add(book, "voy-1")


def test_closing_twice_is_rejected(book):
    open_handy(book)
    book.close_voyage("voy-1")
    with pytest.raises(Exception, match="voyage is closed"):
        book.close_voyage("voy-1")


def test_only_the_opener_can_close(book, direct_vm, direct_alice):
    open_handy(book)
    direct_vm.sender = direct_alice
    with pytest.raises(Exception, match="only the opener"):
        book.close_voyage("voy-1")


# ---------------------------------------------------------------------------
# totals across voyages
# ---------------------------------------------------------------------------


def test_totals_add_up_across_voyages(book, direct_vm):
    open_handy(book, "voy-1")
    mock_events(direct_vm, [{"c": "LOADING", "m": 3_000}])
    add(book, "voy-1")
    book.close_voyage("voy-1")

    book.open_voyage("voy-2", "SUPRAMAX")
    mock_events(direct_vm, [{"c": "WEATHER", "m": 120}])
    add(book, "voy-2")

    totals = json.loads(book.get_totals())
    assert totals["voyages"] == 2
    assert totals["open"] == 1
    assert totals["closed"] == 1
    assert totals["statements"] == 2
    assert totals["on_demurrage"] == 1
    assert totals["amount_cents"] == 120 * 833
