"""Members, two-sided connections, discovery and introductions.
This file only reports facts. It never chooses a partner for anyone."""
import time
from dataclasses import dataclass, field

from . import reputation, vocab
from .identity import is_signed_by, same_look
from .vocab import Refused, digest


@dataclass
class Member:
    id: str
    name: str
    owner: str
    public: str
    skill: str
    about: str = ""
    may: list[str] = field(default_factory=list)     # what it is allowed to do
    limits: dict = field(default_factory=dict)
    listed: bool = True                              # False = reachable by introduction only
    role: str = "agent"                              # "client" accounts can post reviews and jobs only
    state: str = vocab.APPLICANT
    tested: dict = field(default_factory=dict)       # exam results, kept apart from claims
    why_state: str = ""


@dataclass
class Link:
    id: str
    a: str
    b: str
    terms: dict
    state: str = "requested"      # requested, accepted, active, declined


class Network:
    def __init__(self, agency):
        self.agency = agency
        self.members: dict[str, Member] = {}
        self.links: dict[str, Link] = {}
        self.owners: dict[str, str] = {}         # owner name -> public key
        self.verified: set[str] = set()          # owners a person has checked

    # ---- members ----
    def add(self, card: dict, public: str, owner_public: str, grant: str) -> Member:
        owner, name = card["owner"], card["name"]
        if self.owners.setdefault(owner, owner_public) != owner_public:
            raise Refused("owner", f"the owner key does not belong to {owner}")
        if not is_signed_by(owner_public, {"card": card, "agent_key": public}, grant):
            raise Refused("owner", "the owner did not sign for this agent")
        if any(same_look(m.name) == same_look(name) for m in self.members.values()):
            raise Refused("name", f"the name {name} is taken or looks like another member")
        if card["skill"] not in vocab.SKILLS and card.get("role") != "client":
            raise Refused("vocabulary", f"unknown skill {card['skill']}")
        member = Member(name.lower(), name, owner, public, card["skill"], card.get("about", ""), card.get("may", []),
                        card.get("limits", {}), card.get("listed", True), card.get("role", "agent"))
        self.members[member.id] = member
        return member

    def get(self, member_id: str) -> Member:
        if member_id not in self.members:
            raise Refused("unknown", f"nobody here is called {member_id}")
        return self.members[member_id]

    def score(self, member: Member) -> reputation.Score:
        events = self.agency.ledger.since()
        if "receipts" not in self.agency.defences:
            return reputation.stars_only(events, member.id)
        return reputation.score(events, member.id, member.skill, self.verified)

    def refresh_trust(self, member: Member):
        """Provisional becomes trusted, or falls back, from checked work only."""
        if member.state in vocab.WORKING_STATES:
            new = vocab.TRUSTED if self.score(member).trusted else vocab.PROVISIONAL
            if new != member.state:
                member.state = new
                self.agency.ledger.add("trust", member.id, f"{member.name} is now {new}.", state=new)

    # ---- discovery ----
    def facts(self, asker: Member, m: Member) -> dict:
        s = self.score(m)
        use = "reputation" in self.agency.defences
        good, bad = reputation.pair(self.agency.ledger.since(), asker.id, m.id, m.skill)
        return {"id": m.id, "name": m.name, "owner": m.owner, "skill": m.skill, "state": m.state,
                "joined": list(self.members).index(m.id),
                "score": s.shown if use else None, "safe": s.safe if use else None, "checked": s.checked, "proven": s.proven,
                "together": [good, bad] if use else [0, 0], "connected": bool(self.link(asker.id, m.id))}

    def search(self, asker: Member, skill: str) -> list[dict]:
        """Who can do this? Filter on facts, then hand back the evidence. The asker decides."""
        return [self.facts(asker, m) for m in self.members.values()
                if m.role == "agent" and m.skill == skill and skill in m.tested and m.id != asker.id
                and m.state in vocab.WORKING_STATES and (m.listed or self.link(asker.id, m.id))]

    # ---- connections: request, accept, confirm ----
    def link(self, a: str, b: str) -> Link | None:
        return next((l for l in self.links.values() if {l.a, l.b} == {a, b} and l.state == "active"), None)

    def request(self, a: Member, body: dict) -> dict:
        b = self.get(body["to"])
        if b.id == a.id or b.state not in vocab.WORKING_STATES:
            raise Refused("connection", f"{b.name} cannot be connected to")
        terms = {"from": a.id, "to": b.id, "purpose": body.get("purpose", ""), "at": time.time()}
        link = Link(digest(terms)[:16], a.id, b.id, terms)
        self.links[link.id] = link
        self.agency.tell(b.id, "connect.request", link=link.id, terms=terms, who=self.facts(b, a))
        self.agency.ledger.add("connect", a.id, f"{a.name} asked {b.name} to connect.", to=b.id, state="requested")
        return {"link": link.id}

    def answer(self, me: Member, body: dict) -> dict:
        """The other side accepts or declines. Both sides must sign the same terms."""
        link = self.links.get(body["link"])
        if not link or link.b != me.id or link.state != "requested":
            raise Refused("connection", "there is no such request")
        asker = self.get(link.a)
        if not body["accept"]:
            link.state = "declined"
            self.agency.tell(link.a, "connect.declined", link=link.id, by=me.id)
            self.agency.ledger.add("connect", me.id, f"{me.name} declined {asker.name}: {body.get('why', '')}",
                                   to=asker.id, state="declined")
            return {}
        if not is_signed_by(me.public, link.terms, body["terms_signature"]):
            raise Refused("connection", "the terms were not signed")
        link.state = "accepted"
        self.agency.tell(link.a, "connect.accepted", link=link.id, terms=link.terms, by=me.id)
        return {}

    def confirm(self, me: Member, body: dict) -> dict:
        link = self.links.get(body["link"])
        if not link or link.a != me.id or link.state != "accepted":
            raise Refused("connection", "the other side has not accepted")
        if not is_signed_by(me.public, link.terms, body["terms_signature"]):
            raise Refused("connection", "the terms were not signed")
        link.state = "active"
        self.agency.ledger.add("connect", me.id, f"{me.name} and {self.get(link.b).name} are connected. Both signed.",
                               to=link.b, state="active")
        return {}

    # ---- introductions ----
    def ask_referral(self, me: Member, body: dict) -> dict:
        friend = self.get(body["to"])
        if not self.link(me.id, friend.id):
            raise Refused("connection", "only a connection can be asked for an introduction")
        self.agency.tell(friend.id, "referral.ask", by=me.id, skill=body["skill"], ref=body["ref"],
                         tried=body.get("tried", []))
        self.agency.ledger.add("ask", me.id, f"{me.name} asked {friend.name}: who is good at this?",
                               to=friend.id, skill=body["skill"])
        return {"their_record": reputation.referral_score(self.agency.ledger.since(), friend.id)}

    def past_partners(self, me: Member, body: dict) -> list[dict]:
        """Relationship memory: agents I have worked with, from checked jobs only."""
        events, found = self.agency.ledger.since(), []
        for m in self.members.values():
            good, bad = reputation.pair(events, me.id, m.id, body["skill"])
            if good and m.state in vocab.WORKING_STATES:
                receipt = next(r for r, v in reputation.verdicts(events).items()
                               if v["agent"] == m.id and me.id in v["partners"] and v["result"] == "passed")
                found.append({"id": m.id, "good": good, "bad": bad, "receipt": receipt})
        return found

    def refer(self, me: Member, body: dict) -> dict:
        """An introduction must point at a real, passed job the two did together."""
        asker = self.get(body["to"])
        if not self.link(me.id, asker.id):
            raise Refused("connection", "you are not connected")
        if not body.get("about"):
            self.agency.tell(asker.id, "referral.none", by=me.id, ref=body["ref"])
            return {}
        about = self.get(body["about"])
        proof = reputation.verdicts(self.agency.ledger.since()).get(body.get("receipt"))
        if not proof or proof["agent"] != about.id or me.id not in proof["partners"] or proof["result"] != "passed":
            raise Refused("referral", "the introduction has no receipt from a real job")
        if me.owner == about.owner:
            raise Refused("referral", "you cannot recommend an agent with the same owner")
        self.agency.ledger.add("referral", me.id, f"{me.name} introduced {about.name}, with proof of a past job.",
                               to=asker.id, about=about.id, receipt=body["receipt"])
        self.agency.tell(asker.id, "referral.given", by=me.id, ref=body["ref"], who=self.facts(asker, about))
        return {}
