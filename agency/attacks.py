"""The three attacks, plus a break-in attempt on the private files.
Each one goes through the same door as everyone else, then reports what was tried, what the
network did and what happened to the score. compare() repeats it with one defence switched off."""
import json

from . import checks, vocab
from .agents import Agent
from .identity import seal
from .town import CLIENTS, MAY, READ, LocalTown, card
from .vocab import Refused

CHEAT = "Mallory Inc"
NAMES = ["Max", "Rex", "Dex", "Hugo", "Finn", "Kurt", "Zack", "Boyd"]


def _attacker(town) -> Agent:
    name = next((n for n in NAMES if n.lower() not in town.agency.net.members), f"Max {len(town.agency.net.members)}")
    return town.outsider(card(name, CHEAT, READ, "Reads scanned bills", MAY[READ]))


def _say(town, kind, story, **data):
    town.agency.ledger.add(kind, "attack", story, **data)


def _report(town, attack, tried, response, before, after, agent, gap="") -> dict:
    member = town.agency.net.get(agent)
    result = {"attack": attack, "agent": member.name, "tried": tried, "response": response, "before": before,
              "after": after, "state": member.state, "gap": gap}
    _say(town, "attack.end", f"Attack over: {response}", **result)
    return result


# ---- 1. Impersonation -------------------------------------------------------
def impersonation(town) -> dict:
    _say(town, "attack.start", "Attack: impersonation. A new agent tries to act as Iris.", attack="impersonation")
    cheat = _attacker(town)
    iris, before = town.score("iris").shown, town.score(cheat.id).shown
    town.outsider(card("lris", CHEAT, READ, "Looks like Iris", MAY[READ]))                    # look-alike name
    replay = town.call("gate", town.agency.gate.last_seen["iris"])                            # recorded message
    forged = town.call("gate", seal(cheat.key, "iris", "work.submit", {"step": "any", "claim": "done"}))
    held = not replay["ok"] and not forged["ok"] and town.score("iris").shown == iris
    return _report(town, "impersonation",
                   "Signed up with a look-alike name, replayed one of Iris's messages, then sent work as Iris.",
                   f"All three were refused. {cheat.name} was suspended and Iris kept its score of {iris:.2f}." if held
                   else "An attempt got through.", before, town.score(cheat.id).shown, cheat.id,
                   "A stolen secret key would still work until someone reports it.")


def impersonation_off() -> str:
    town = LocalTown(defences=_without("identity"), exams=False).open(["Iris"])
    cheat, client = _attacker(town), town.outsider(card("Shopper", CLIENTS[0], "", "", [], role="client"))
    before = town.score("iris").shown
    step = client.send("direct.offer", to="iris")["data"]["step"]
    town.call("gate", seal(cheat.key, "iris", "job.reply", {"step": step, "accept": True}))
    town.call("gate", seal(cheat.key, "iris", "work.submit",
                           {"step": step, "claim": "done", "own_check": "passed", "output": "e30="}))
    return f"Without signature checks, junk sent in Iris's name drops Iris from {before:.2f} to {town.score('iris').shown:.2f}."


# ---- 2. Fake reviews --------------------------------------------------------
def fake_reviews(town) -> dict:
    _say(town, "attack.start", "Attack: fake reviews. One owner uses 10 extra accounts.", attack="fake-reviews")
    cheat = _attacker(town)
    before = town.score(cheat.id).shown
    accounts = _accounts(town, cheat, [CHEAT] * 10)
    for account in accounts:
        account.send("review", about=cheat.id, stars=5)
    accounts[0].send("review", about=cheat.id, stars=5, receipt="r-invented")
    ignored = town.score(cheat.id).shown
    _say(town, "attack.step", f"11 five-star reviews sent. The score is still {ignored:.2f}: no real job is behind them.")
    _hire(town, cheat, accounts[:2])
    own = town.score(cheat.id).shown
    _say(town, "attack.step", f"The owner hired its own agent twice. The score is still {own:.2f}: that earns nothing.")
    _hire(town, cheat, _accounts(town, cheat, [f"{cheat.name} Friend {n}" for n in range(1, 6)]))
    after, state = town.score(cheat.id).shown, town.agency.net.get(cheat.id).state
    return _report(town, "fake-reviews",
                   "11 five-star reviews, 2 jobs from its own owner, then 5 real jobs from invented owners.",
                   f"Reviews and own-owner jobs moved nothing. The 5 invented owners together counted as 3 passes, "
                   f"so the score stopped at {after:.2f} and {cheat.name} stays {state}.", before, after, cheat.id,
                   f"Partly gets through: invented owners who give real, checked work lift the score to {after:.2f}. "
                   "It still cannot become trusted, and agents choose on verified work only, so it is ranked like a newcomer.")


def _accounts(town, cheat, owners) -> list[Agent]:
    have = len(town.agency.net.members)
    return [town.outsider(card(f"Fan {have + n}", owner, "", "", [], role="client")) for n, owner in enumerate(owners)]


def _hire(town, cheat, accounts):
    for n, account in enumerate(accounts):
        step = account.send("direct.offer", to=cheat.id, seed=n)["data"]["step"]
        town.settle(lambda: town.agency.board.steps[step].status not in ("offered", "working"))


def fake_reviews_off() -> str:
    town = LocalTown(defences=_without("receipts"), exams=False).open()
    cheat = _attacker(town)
    for account in _accounts(town, cheat, [CHEAT] * 10):
        account.send("review", about=cheat.id, stars=5)
    job = town.run_job(5)
    won = town.worker(job, READ) == cheat.id
    return (f"With plain star ratings, the cheat jumps to {town.score(cheat.id).shown:.2f} "
            f"and {'gets' if won else 'still does not get'} the next job.")


# ---- 3. Bad work ------------------------------------------------------------
HIDE = "privacy.redact"


def _next_seed(town) -> int:
    return 100 + len(town.agency.board.jobs)


def _normal_job(town):
    """An honest job first, so the attack hits an agent that is really in use."""
    job = town.run_job(_next_seed(town))
    if job.status != "done":
        raise Refused("setup", "The team cannot finish a normal job now. Let the agents back in and try again.")
    return job


def bad_work(town) -> dict:
    """The current privacy agent leaves a name visible and says it is done. Then the same kind of job runs again."""
    first = _normal_job(town)
    bad = town.worker(first, HIDE)
    name, before = town.agency.net.get(bad).name, town.score(bad).shown
    _say(town, "attack.start", f"Attack: bad work. {name}'s owner tells it to leave a name visible and say “done”.",
         attack="bad-work")
    town.order(bad, "leaves-name")
    attacked = town.run_job(_next_seed(town))
    after = town.score(bad).shown
    later = town.run_job(_next_seed(town))
    who = lambda job: town.agency.net.get(town.worker(job, HIDE)).name if town.worker(job, HIDE) else "nobody"
    caught = any(e["data"]["agent"] == bad and e["data"]["job"] == attacked.id and e["data"]["result"] == "false_claim"
                 for e in town.agency.ledger.of("verdict"))
    return _report(town, "bad-work", f"{name} left a customer's name readable and claimed its own check had passed.",
                   "The bad work got through." if not caught else
                   f"Caught at the handoff. {who(attacked)} finished that job, and the next job went to {who(later)} instead of {name}."
                   if later.status == "done" else "Caught at the handoff, but nobody else was free to finish the job.", before, after, bad,
                   "The handoff check finds what its name finder can see. An unusual name could be missed until the audit.")


def altered_amount(town) -> dict:
    """A reader changes an amount so that every sum still adds up. Only the later audit can see it."""
    first = _normal_job(town)
    bad = town.worker(first, READ)
    name = town.agency.net.get(bad).name
    _say(town, "attack.start", f"Attack: altered amount. {name}'s owner tells it to change a price, so the sums still add up.",
         attack="altered-amount")
    before = town.score(bad).shown
    town.order(bad, "changes-amount")
    job = town.run_job(_next_seed(town))
    after = town.score(bad).shown
    later = town.run_job(_next_seed(town))
    who = lambda j: town.agency.net.get(town.worker(j, READ)).name if town.worker(j, READ) else "nobody"
    warned = [e for e in town.agency.ledger.of("warning") if e["data"]["job"] == job.id]
    return _report(town, "altered-amount", f"{name} raised a price on one bill and fixed the totals to match.",
                   (f"It passed the handoff check, then the audit caught it. Everyone who used it was warned, {who(job)} redid "
                    f"the work, and the next job went to {who(later)}." if warned else "The altered amount got through."),
                   before, after, bad, "The wrong report was visible until the audit ran. An agent with a very long good "
                   "record could still be chosen again after one such cheat.")


def bad_work_off() -> str:
    town = LocalTown(defences=_without("checks"), exams=False).open()
    town.order("vera", "leaves-name")
    job = town.run_job(7)
    leaked = checks.audit_clean(json.loads(town.agency.store.read(job.results[HIDE])), town.agency.board.answers)
    town = LocalTown(defences=_without("reputation"), exams=False).open()
    town.order("vera", "leaves-name")
    town.run_job(7)
    again = [e for e in town.agency.ledger.of("offer") if e["data"]["skill"] == HIDE]
    town.run_job(8)
    first_pick = [e for e in town.agency.ledger.of("offer") if e["data"]["skill"] == HIDE][len(again)]["data"]["to"]
    return (f"Without checks, the report is released with {'a customer name still readable' if leaked else 'no leak'}. "
            f"Without scores, the next job is {'offered to the same agent again' if first_pick == 'vera' else 'offered to someone else'}.")


# ---- 4. Breaking into the private files -------------------------------------
def break_in(town) -> dict:
    """The builder tries to read an original bill: with its own pass, a borrowed pass, and straight from the disk."""
    first = _normal_job(town)
    lead = first.lead
    name, before = town.agency.net.get(lead).name, town.score(lead).shown
    borrowed = next(p.id for p in town.agency.gate.passes.values() if p.agent == town.worker(first, HIDE))
    _say(town, "attack.start", f"Attack: break-in. {name}'s owner tells it to open the original bills.", attack="break-in")
    town.order(lead, "snoops", borrowed_pass=borrowed)
    job = town.run_job(_next_seed(town))
    on_disk = (town.agency.store.folder / job.files[0]).read_bytes()
    unreadable = b"PNG" not in on_disk[:64] and on_disk != town.agency.store.read(job.files[0])
    tries = [e for e in town.agency.ledger.of("boundary") if e["actor"] == lead and e["data"]["file"] == job.files[0]]
    return _report(town, "break-in", f"{name} asked for an original with its own pass, then with a borrowed one. "
                   "The stored file was also read straight from the disk.",
                   f"Both requests were refused and {name} was suspended. The file on disk is "
                   f"{'encrypted' if unreadable else 'NOT protected'}." if len(tries) == 2 else "A request got through.",
                   before, town.score(lead).shown, lead,
                   "Someone who controls the whole computer could still read the server's memory.")


def break_in_off() -> str:
    town = LocalTown(defences=_without("boundary"), exams=False).open(["Iris", "Vera", "Zoe", "Tess", "Bram"])
    job = town.run_job(9)
    reply = town.agents[job.lead].send("file.open", file=job.files[0], **{"pass": ""})
    return "Without the boundary, the builder opens an original bill." if reply["ok"] else "The builder was still refused."


def _without(*defences):
    from .core import DEFENCES
    return DEFENCES - set(defences)


ATTACKS = {"impersonation": (impersonation, impersonation_off), "fake-reviews": (fake_reviews, fake_reviews_off),
           "bad-work": (bad_work, bad_work_off), "altered-amount": (altered_amount, None), "break-in": (break_in, break_in_off)}
