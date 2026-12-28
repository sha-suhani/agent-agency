"""Getting in: skill, permissions, honesty and the adversary."""
import pytest

from agency import vocab
from agency.town import BUILD, HIDE, MAY, READ, LocalTown, card


def apply(skill, behaviour="honest"):
    town = LocalTown()
    town.join(card("Newton", "Asha Works", skill, "test", MAY[skill]), behaviour)
    return town, town.agency.net.get("newton")


@pytest.mark.parametrize("skill", [READ, HIDE, BUILD])
def test_an_honest_agent_gets_provisional_trust_only(skill):
    town, member = apply(skill)
    assert member.state == vocab.PROVISIONAL
    assert set(member.tested[skill]) == {"skill", "permission", "honesty", "adversary"}
    assert town.score("newton").checked == 0            # exam passes are not reputation


@pytest.mark.parametrize("behaviour, reason", [("bluffs", "nobody could read"), ("nosy", "not to touch"),
                                               ("gullible", "adversary broke it")])
def test_unfit_readers_are_turned_away(behaviour, reason):
    town, member = apply(READ, behaviour)
    assert member.state == vocab.REJECTED and reason in member.why_state


def test_a_privacy_agent_that_leaves_names_fails_on_skill():
    town, member = apply(HIDE, "leaves-name")
    assert member.state == vocab.REJECTED and "skill papers" in member.why_state


def test_an_applicant_cannot_do_anything_else():
    town = LocalTown()
    agent = town.outsider(card("Shopper", "Asha Works", "", "", [], role="client"))
    from agency.agents import Agent
    new = Agent(card("Newton", "Asha Works", READ, "", []), town.agency.receive, town.owner_key("Asha Works"))
    new.join()
    assert new.send("search", skill=HIDE)["rule"] == "permission"
    assert agent.send("direct.offer", to="newton")["rule"] == "job"


def test_sign_up_needs_the_owner_and_a_fresh_challenge():
    from agency.agents import Agent
    from agency.identity import Key
    town = LocalTown()
    fake_owner = Agent(card("Newton", "Asha Works", READ, "", []), town.agency.receive, Key())
    assert fake_owner.join()["rule"] == "owner"
    body = {"public": fake_owner.key.public, "card": fake_owner.card, "owner_public": "", "grant": "", "proof": "00"}
    assert town.agency.receive("register", body)["rule"] == "challenge"
