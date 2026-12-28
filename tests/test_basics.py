"""Log, identity, storage and score: the parts everything else rests on."""
import sqlite3
import time

import pytest

from agency import reputation, vocab
from agency.identity import Key, MessageCheck, same_look, seal
from agency.ledger import Ledger
from agency.store import Store
from agency.vocab import Refused


# ---- log ----
def test_log_cannot_be_edited_or_deleted(tmp_path):
    log = Ledger(str(tmp_path / "e.db"))
    log.add("note", "a", "first")
    for command in ("UPDATE events SET story='x'", "DELETE FROM events"):
        with pytest.raises(sqlite3.DatabaseError):
            log.db.execute(command)


def test_tampering_with_the_file_is_noticed(tmp_path):
    log = Ledger(str(tmp_path / "e.db"))
    for n in range(4):
        log.add("note", "a", f"row {n}")
    assert log.first_broken_row() is None
    log.db.execute("DROP TRIGGER no_update")
    log.db.execute("UPDATE events SET story='changed' WHERE seq=2")
    assert log.first_broken_row() == 2


def test_a_cut_off_ending_is_noticed(tmp_path):
    log = Ledger(str(tmp_path / "e.db"))
    log.add("note", "a", "one"), log.add("note", "a", "two")
    log.db.execute("DROP TRIGGER no_delete")
    log.db.execute("DELETE FROM events WHERE seq=2")
    assert log.first_broken_row() is not None


# ---- identity ----
def refused(check, envelope, public):
    with pytest.raises(Refused) as no:
        check.verify(envelope, public)
    return no.value.rule


def test_signed_message_is_accepted_once():
    key, check = Key(), MessageCheck()
    message = seal(key, "iris", "inbox", {})
    check.verify(message, key.public)
    assert refused(check, message, key.public) == "replay"


def test_wrong_key_changed_body_and_old_message_are_refused():
    key, check = Key(), MessageCheck()
    assert refused(check, seal(Key(), "iris", "inbox", {}), key.public) == "signature"
    changed = {**seal(key, "iris", "review", {"stars": 1}), "body": {"stars": 5}}
    assert refused(check, changed, key.public) == "signature"
    old = {"sender": "iris", "kind": "inbox", "body": {}, "time": time.time() - 999, "nonce": "n"}
    assert refused(check, {**old, "signature": key.sign(old)}, key.public) == "expired"


def test_look_alike_names_count_as_the_same():
    assert same_look("lris") == same_look("Iris") == same_look("1RIS")
    assert same_look("Otto") != same_look("Iris")


# ---- storage ----
def test_files_on_disk_are_encrypted(tmp_path):
    store = Store(tmp_path)
    item = store.put(b"Customer: Ravi Menon", "original", "bill")
    assert b"Ravi" not in (tmp_path / item.id).read_bytes()
    assert store.read(item.id) == b"Customer: Ravi Menon"


def test_family_tree_of_files(tmp_path):
    store = Store(tmp_path)
    a = store.put(b"a", "original", "a")
    b = store.put(b"b", "reading", "b", made_from=[a.id])
    c = store.put(b"c", "clean", "c", made_from=[a.id, b.id])
    assert [f.id for f in store.made_from(b.id)] == [c.id]
    assert {f.id for f in store.made_from(a.id)} == {b.id, c.id}


# ---- score ----
def log_of(*rows):
    log = Ledger()
    for n, (client, result, *more) in enumerate(rows):
        log.add("verdict", "x", "", receipt=more[0] if more else f"r{n}", agent="x", skill="document.read", owner="Own",
                client=client, result=result, partners=["y"], job="j")
    return log.since()


def score(rows, verified=("A", "B", "C")):
    return reputation.score(log_of(*rows), "x", "document.read", set(verified))


def test_new_agent_starts_in_the_middle():
    s = score([])
    assert (s.shown, s.safe, s.checked, s.trusted) == (0.5, 0.0, 0, False)


def test_one_owner_can_add_only_three_passes():
    assert score([("A", "passed")] * 20).good == 3
    assert score([("A", "passed")] * 20).checked == 20


def test_all_unverified_owners_share_one_cap_and_never_give_trust():
    s = score([(f"Fake {n}", "passed") for n in range(20)])
    assert s.good == 3 and not s.trusted
    assert s.shown == 0.8 and s.safe == 0                  # shown, but worth nothing when agents choose


def test_own_owner_earns_nothing():
    assert score([("Own", "passed")] * 5, verified=("Own",)).shown == 0.5


def test_lying_costs_more_than_admitting():
    admitted, wrong, lied = (score([("A", "passed"), ("A", r)]).shown for r in ("admitted", "wrong_but_sure", "false_claim"))
    assert admitted > wrong > lied


def test_a_later_audit_replaces_the_first_verdict():
    assert score([("A", "passed", "same"), ("A", "wrong_but_sure", "same")]).good == 0


def test_trust_needs_three_passes_from_two_verified_owners():
    assert not score([("A", "passed")] * 3).trusted
    assert score([("A", "passed"), ("A", "passed"), ("B", "passed")]).trusted


def test_scores_do_not_cross_skills():
    events = log_of(("A", "passed"), ("B", "passed"))
    assert reputation.score(events, "x", "privacy.redact", {"A", "B"}).shown == 0.5


def test_replay_gives_the_same_score():
    events = log_of(("A", "passed"), ("B", "admitted"), ("C", "false_claim"))
    first, second = (reputation.score(events, "x", "document.read", {"A", "B", "C"}) for _ in range(2))
    assert first == second


def test_vocabulary_id_changes_with_its_meaning(monkeypatch):
    changed = vocab.digest({"skills": {**vocab.SKILLS, "new": "x"}, "faults": vocab.FAULTS})[:12]
    assert changed != vocab.VOCAB_ID
