"""Every attack: what was tried, what the network did, what happened to the score, and the same with the defence off."""
import pytest

from agency import attacks, vocab
from agency.town import CLIENTS, HIDE, READ


@pytest.fixture
def busy(town):
    """A town with some honest history."""
    town.run_job(1, 1, CLIENTS[1]), town.run_job(2), town.run_job(3)
    return town


def test_impersonation(busy):
    iris = busy.score("iris").shown
    r = attacks.impersonation(busy)
    assert r["state"] == vocab.SUSPENDED and busy.score("iris").shown == iris
    rules = [e["data"]["rule"] for e in busy.agency.ledger.of("refused")]
    assert "name" in rules and "replay" in rules and busy.agency.ledger.of("impersonation")
    assert busy.run_job(20).status == "done"               # honest agents still work


def test_impersonation_without_signatures_hurts_the_real_agent():
    assert "from 0.50 to 0.14" in attacks.impersonation_off()


def test_fake_reviews(busy):
    r = attacks.fake_reviews(busy)
    steps = [e["story"] for e in busy.agency.ledger.of("attack.step")]
    assert all("still 0.50" in s for s in steps)           # reviews and own-owner jobs moved nothing
    assert r["after"] == 0.8 and r["state"] == vocab.PROVISIONAL
    assert busy.worker(busy.run_job(20), READ) == "iris"   # the trusted agent is still chosen


def test_fake_reviews_win_with_plain_stars():
    assert "0.92 and gets the next job" in attacks.fake_reviews_off()


def test_bad_work_is_caught_and_the_agent_is_replaced(busy):
    r = attacks.bad_work(busy)
    assert r["agent"] == "Vera" and r["after"] < 0.5 < r["before"]
    last = list(busy.agency.board.jobs.values())[-1]
    assert busy.worker(last, HIDE) == "zoe"
    offers = [e["data"]["to"] for e in busy.agency.ledger.of("offer") if e["data"]["job"] == last.id]
    assert "vera" not in offers


def test_bad_work_without_the_defences():
    text = attacks.bad_work_off()
    assert "still readable" in text and "offered to the same agent again" in text


def test_altered_amount_spreads_a_warning_and_is_redone(busy):
    r = attacks.altered_amount(busy)
    warning = busy.agency.ledger.of("warning")[-1]["data"]
    assert warning["culprit"] == "iris" and set(warning["users"]) == {"vera", "bram"}
    job = busy.agency.board.jobs[warning["job"]]
    assert busy.worker(job, READ) == "otto" and job.status == "done" and job.audited
    assert r["after"] < r["before"] and busy.agency.net.get("iris").state == vocab.PROVISIONAL
    assert busy.worker(list(busy.agency.board.jobs.values())[-1], READ) == "otto"


def test_the_builder_cannot_open_originals(busy):
    r = attacks.break_in(busy)
    reasons = [e["data"]["reason"] for e in busy.agency.ledger.of("boundary")]
    assert reasons == ["the pass does not cover this file", "the pass belongs to another agent"]
    assert "encrypted" in r["response"] and "NOT" not in r["response"] and r["state"] == vocab.SUSPENDED


def test_the_builder_can_open_originals_without_the_boundary():
    assert "opens an original" in attacks.break_in_off()


def test_attacks_one_after_another(busy):
    """What a judge does: every attack in the same network, without a restart."""
    attacks.fake_reviews(busy)
    bad = attacks.bad_work(busy)
    assert "Zoe finished that job, and the next job went to Zoe" in bad["response"]
    assert "next job went to Otto" in attacks.altered_amount(busy)["response"]     # not the cheat with 0.80
    assert "suspended" in attacks.break_in(busy)["response"]
    assert busy.agency.ledger.first_broken_row() is None
