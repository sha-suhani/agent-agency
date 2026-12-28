"""Teamwork, discovery, limits, connections, introductions and Stop."""
from agency import vocab
from agency.town import CLIENTS, HIDE, READ, LocalTown, card


def stories(town, kind):
    return [e["story"] for e in town.agency.ledger.of(kind)]


def test_three_agents_finish_one_job(town):
    job = town.run_job(1)
    team = {town.worker(job, READ), town.worker(job, HIDE), town.worker(job, "report.build")}
    assert job.status == "done" and job.audited and len(team) == 3


def test_each_agent_enforces_its_own_limit(town):
    town.run_job(1)
    assert any("Tess passed on the job: 3 bills is over its limit of 1" in s for s in stories(town, "decline"))


def test_a_declined_offer_makes_the_builder_look_elsewhere():
    town = LocalTown(exams=False).open(["Iris", "Nils", "Zoe", "Tess", "Bram"])
    town.run_job(1, 1, CLIENTS[1])                         # Tess, Iris and Zoe work together
    job = town.run_job(2)                                  # Bram only finds Nils, who says no
    assert town.worker(job, HIDE) == "zoe"
    assert "Iris introduced Zoe, with proof of a past job." in stories(town, "referral")


def test_an_owner_can_block_another_owner():
    town = LocalTown(exams=False)
    town.join(card("Iris", "Asha Works", READ, "", [], limits={"blocked_owners": ["Birch Office"]}))
    town.open(["Otto", "Vera", "Bram"])
    job = town.run_job(1)
    assert town.worker(job, READ) == "otto"


def test_nobody_suitable_is_an_honest_failure():
    town = LocalTown(exams=False).open(["Iris", "Bram"])
    job = town.run_job(1)
    assert job.status == "failed" and "nobody suitable" in job.note


def test_skill_is_not_transferable(town):
    """A strong reader cannot be hired for privacy work."""
    job = town.run_job(1)
    job.status = "working"
    reply = town.agents["bram"].send("job.offer", job=job.id, skill=HIDE, to="iris", why="")
    assert reply["rule"] == "skill"
    assert all(f["skill"] == HIDE for f in town.agents["bram"].send("search", skill=HIDE)["data"])


def test_no_offer_without_a_two_sided_connection(town):
    job = town.post(1)
    town.agents["tess"].step(), town.agents["bram"].send("job.bid", job=job.id, take=True, why="")
    assert town.agents["bram"].send("job.offer", job=job.id, skill=READ, to="iris", why="")["rule"] == "connection"
    link = town.agents["bram"].send("connect.request", to="iris")["data"]["link"]
    assert town.agents["bram"].send("connect.confirm", link=link, terms_signature="00")["rule"] == "connection"
    assert not town.agency.net.link("bram", "iris")


def test_unlisted_agents_are_not_in_search(town):
    assert "zoe" not in [f["id"] for f in town.agents["bram"].send("search", skill=HIDE)["data"]]


def test_an_introduction_needs_a_real_receipt(town):
    town.run_job(1)
    reply = town.agents["iris"].send("referral.give", to="bram", ref="x", about="zoe", receipt="r-invented")
    assert reply["rule"] == "referral"


def test_same_log_gives_same_trust(town):
    town.run_job(1, 1, CLIENTS[1]), town.run_job(2), town.run_job(3)
    assert town.agency.net.get("iris").state == vocab.TRUSTED
    from agency import reputation
    again = reputation.score(town.agency.ledger.since(), "iris", READ, town.agency.net.verified)
    assert again == town.score("iris") and again.checked == 3


def test_a_stopped_agent_cannot_act_and_its_late_work_is_refused(town):
    job = town.post(1)
    for name in ("tess", "bram", "bram", "iris", "bram"):
        town.agents[name].step()
    step = next(s for s in town.agency.board.steps.values() if s.worker == "iris")
    given = town.agents["iris"].send("job.reply", step=step.id, accept=True)["data"]
    town.agency.stop("iris")
    assert town.agents["iris"].send("work.submit", step=step.id, claim="done", output="")["rule"] == "stopped"
    assert town.agency.gate.pass_problem("iris", given["pass"], given["files"][0]) == "the pass has ended"
    town.settle()
    assert town.worker(job, READ) == "otto" and job.status == "done"       # the builder replaced it
    town.agency.resume("iris")
    assert town.agents["iris"].send("inbox")["ok"]
    assert town.agents["iris"].send("work.submit", step=step.id, claim="done", output="")["rule"] == "late"


def test_broken_messages_are_refused_not_crashed(town):
    receive = town.agency.receive
    assert receive("gate", {})["ok"] is False
    assert receive("register", {})["ok"] is False
    assert town.agents["iris"].send("work.submit", step="none")["ok"] is False
    assert town.agents["iris"].send("no.such.message")["rule"] == "vocabulary"
