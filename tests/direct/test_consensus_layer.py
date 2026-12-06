"""Consensus layer: the model says what happened, the network agrees on the bill.

Agreement is defined on the accrued consequence. A validator refuses any event
code that is not in its own table, re-reads the statement itself, and then
compares how the clock moves: counted halves, excepted halves, the part still
inside the allowance, the part on demurrage, the amount, and the running total.
Two readings that differ in the letter but land on the same numbers are
interchangeable; a reading that relabels an hour or hides an overrun is refused,
even when the stated minutes are identical.
"""

import json

import pytest


HANDY_ALLOWANCE = 2_880
HANDY_RATE = 833

STATEMENT = "loading ran through the morning, rain stopped work after lunch"


@pytest.fixture()
def book(direct_deploy):
    return direct_deploy("contracts/lay_book.py")


def mock_events(direct_vm, events):
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LAY_CLOCK", json.dumps({"e": events}))


def open_handy(book, voyage_id="voy-1"):
    return json.loads(book.open_voyage(voyage_id, "HANDY"))


def add(book, voyage_id="voy-1", statement=STATEMENT):
    return json.loads(book.record_laytime(voyage_id, statement))


def payload(events, voyage="voy-1", statement_seq=1, prior_halves=0):
    return json.dumps(
        {
            "voyage": voyage,
            "statement_seq": statement_seq,
            "prior_halves": prior_halves,
            "events": events,
        }
    )


# ---------------------------------------------------------------------------
# agreement
# ---------------------------------------------------------------------------


def test_validator_agrees_on_the_same_reading(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}, {"c": "WEATHER", "m": 240}])
    record = add(book)
    assert record["counted_minutes"] == 300
    assert record["excepted_minutes"] == 240

    mock_events(direct_vm, [{"c": "LOADING", "m": 300}, {"c": "WEATHER", "m": 240}])
    assert direct_vm.run_validator() is True


def test_validator_agrees_when_the_statement_is_all_exceptions(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "BREAKDOWN", "m": 180}])
    add(book)

    mock_events(direct_vm, [{"c": "BREAKDOWN", "m": 180}])
    assert direct_vm.run_validator() is True


def test_validator_agrees_on_a_statement_that_straddles_the_boundary(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    mock_events(direct_vm, [{"c": "SHIFTING", "m": 45}])
    add(book)

    mock_events(direct_vm, [{"c": "LOADING", "m": 2_570}])
    record = add(book)
    assert record["statements"][2]["inside_minutes"] == 2_557
    assert record["statements"][2]["on_demurrage_minutes"] == 12

    mock_events(direct_vm, [{"c": "LOADING", "m": 2_570}])
    assert direct_vm.run_validator() is True


# ---------------------------------------------------------------------------
# refusal on the answer space
# ---------------------------------------------------------------------------


def test_validator_refuses_a_code_outside_the_table(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    assert direct_vm.run_validator(leader_result=payload([{"code": "STRIKE", "minutes": 300}])) is False


def test_validator_refuses_a_wrong_voyage(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    forged = payload([{"code": "LOADING", "minutes": 300}], voyage="voy-other")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_replay_of_an_earlier_statement(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 200}])
    add(book)

    forged = payload([{"code": "LOADING", "minutes": 200}], statement_seq=1)
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_wrong_starting_clock(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 200}])
    add(book)

    # the second statement started at 600 halves, not at zero
    forged = payload([{"code": "LOADING", "minutes": 200}], statement_seq=2, prior_halves=0)
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_repeated_code(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    forged = payload(
        [{"code": "LOADING", "minutes": 150}, {"code": "LOADING", "minutes": 150}]
    )
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_zero_duration(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    forged = payload([{"code": "LOADING", "minutes": 0}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_non_numeric_duration(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    forged = payload([{"code": "LOADING", "minutes": "three hundred"}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_non_return_leader_result(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)
    assert direct_vm.run_validator(leader_error=RuntimeError("boom")) is False


# ---------------------------------------------------------------------------
# refusal on the consequence
# ---------------------------------------------------------------------------


def test_validator_refuses_relabelling_an_excepted_hour_as_cargo_work(direct_vm, book):
    """Both readings state 240 minutes. One is weather, one is work. The bill differs."""
    open_handy(book)
    mock_events(direct_vm, [{"c": "WEATHER", "m": 240}])
    record = add(book)
    assert record["counted_minutes"] == 0

    mock_events(direct_vm, [{"c": "WEATHER", "m": 240}])
    forged = payload([{"code": "LOADING", "minutes": 240}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_relabelling_into_half_laytime(direct_vm, book):
    """LOADING 200 counts in full, SHIFTING 200 counts at half. Same minutes stated."""
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 200}])
    add(book)

    mock_events(direct_vm, [{"c": "LOADING", "m": 200}])
    forged = payload([{"code": "SHIFTING", "minutes": 200}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_hidden_overrun(direct_vm, book):
    """The validator read three thousand counted minutes; the payload claims fewer."""
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 3_000}])
    record = add(book)
    assert record["amount_cents"] == 120 * HANDY_RATE

    mock_events(direct_vm, [{"c": "LOADING", "m": 3_000}])
    forged = payload([{"code": "LOADING", "minutes": 2_400}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_an_invented_exception(direct_vm, book):
    """The payload splits a counted block into work plus weather to shrink the bill."""
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    add(book)

    mock_events(direct_vm, [{"c": "LOADING", "m": 300}])
    forged = payload([{"code": "LOADING", "minutes": 180}, {"code": "WEATHER", "minutes": 120}])
    assert direct_vm.run_validator(leader_result=forged) is False


def test_validator_refuses_a_dropped_event(direct_vm, book):
    open_handy(book)
    mock_events(direct_vm, [{"c": "LOADING", "m": 300}, {"c": "WAITING_BERTH", "m": 120}])
    add(book)

    mock_events(direct_vm, [{"c": "LOADING", "m": 300}, {"c": "WAITING_BERTH", "m": 120}])
    forged = payload([{"code": "LOADING", "minutes": 300}])
    assert direct_vm.run_validator(leader_result=forged) is False
