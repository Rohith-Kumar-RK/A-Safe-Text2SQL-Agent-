import pytest

from app import risk


def test_safe_query_needs_no_approval():
    assert risk.assess("SELECT title FROM film LIMIT 5", attempts=1, cost=50) == []


def test_sensitive_table_flagged():
    reasons = risk.assess("SELECT * FROM staff", attempts=1)
    assert any("sensitive table" in r and "staff" in r for r in reasons)


def test_sensitive_column_flagged():
    assert any("sensitive column" in r for r in risk.assess("SELECT email FROM customer"))


def test_join_key_is_not_sensitive():
    assert risk.assess("SELECT address_id FROM customer") == []


def test_high_cost_flagged_and_unknown_cost_ignored(set_setting):
    set_setting("hitl_max_cost", 1000.0)
    assert any("cost" in r.lower() for r in risk.assess("SELECT title FROM film", cost=5000))
    assert risk.assess("SELECT title FROM film", cost=None) == []
    assert risk.assess("SELECT title FROM film", cost=999) == []


@pytest.mark.parametrize("attempts,flagged", [(1, False), (2, True), (3, True)])
def test_retries_flagged(attempts, flagged):
    reasons = risk.assess("SELECT title FROM film", attempts=attempts)
    assert bool(reasons) is flagged


def test_unparseable_sql_is_flagged():
    assert risk.assess("SELEC nonsense (") == ["SQL could not be analysed"]
