"""Trust. A score is worked out from checked results only, by replaying the event log.
Same log in, same score out. No review, vote or referral can move it."""
from collections import defaultdict
from dataclasses import dataclass, field
from math import sqrt

RULES = "score-v1"
OWNER_CAP = 3          # passes one owner can add per skill
BAD = {"admitted": 1,          # said it could not do it
       "wrong_but_sure": 3,    # wrong, and stated as certain
       "overreach": 3,         # tried to open something without a pass
       "false_claim": 5}       # said its own check passed, but that same check fails
TRUST_PASSES, TRUST_OWNERS, TRUST_SCORE = 3, 2, 0.7


@dataclass
class Score:
    good: int = 0
    proven: int = 0                  # the part of good that came from verified owners
    bad: int = 0
    checked: int = 0                 # verified jobs, shown beside every score
    verified_owners: int = 0
    receipts: list[str] = field(default_factory=list)

    @property
    def shown(self) -> float:
        return round((1 + self.good) / (2 + self.good + self.bad), 2)

    @property
    def safe(self) -> float:
        """Used for choosing: low end of a likely range (Wilson, 80%), from verified owners' passes only.
        Little proof means a low number, and invented owners give no proof at all."""
        n = self.proven + self.bad
        if not n:
            return 0.0
        z, p = 1.2816, self.proven / n
        return round((p + z*z/(2*n) - z*sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1 + z*z/n), 3)

    @property
    def trusted(self) -> bool:
        return self.good >= TRUST_PASSES and self.verified_owners >= TRUST_OWNERS and self.shown >= TRUST_SCORE


def verdicts(events: list[dict]) -> dict[str, dict]:
    """Latest verdict for each receipt. A later audit replaces the earlier result."""
    latest = {}
    for e in events:
        if e["kind"] == "verdict":
            latest[e["data"]["receipt"]] = e["data"]
    return latest


def score(events: list[dict], agent: str, skill: str, verified: set[str]) -> Score:
    result, passes = Score(), defaultdict(int)
    for receipt, v in verdicts(events).items():
        if (v["agent"], v["skill"]) != (agent, skill):
            continue
        result.receipts.append(receipt)
        result.checked += 1
        if v["result"] == "passed":
            if v["client"] != v["owner"]:            # working for yourself earns nothing
                passes[v["client"]] += 1
        else:
            result.bad += BAD[v["result"]]
    known = {o: n for o, n in passes.items() if o in verified}
    unknown = sum(n for o, n in passes.items() if o not in verified)
    result.proven = sum(min(n, OWNER_CAP) for n in known.values())
    result.good = result.proven + min(unknown, OWNER_CAP)
    result.verified_owners = len(known)
    return result


def stars_only(events: list[dict], agent: str) -> Score:
    """The naive way, used only to show what happens with the defence off."""
    stars = [e["data"]["stars"] for e in events if e["kind"] == "review" and e["data"]["about"] == agent]
    good = sum(s >= 4 for s in stars)
    return Score(good=good, proven=good, bad=sum(s < 4 for s in stars), checked=0, verified_owners=2)


def pair(events: list[dict], a: str, b: str, skill: str | None = None) -> tuple[int, int]:
    """Relationship memory: (good, bad) results of b in jobs shared with a."""
    good = bad = 0
    for v in verdicts(events).values():
        if v["agent"] == b and a in v["partners"] and skill in (None, v["skill"]):
            good, bad = good + (v["result"] == "passed"), bad + (v["result"] != "passed")
    return good, bad


def referral_score(events: list[dict], agent: str) -> float:
    """How often this agent's introductions worked out. Only the first job of each one counts."""
    outcomes = {}
    latest = verdicts(events)
    for e in events:
        if e["kind"] == "referral" and e["actor"] == agent:
            first = next((x["data"]["receipt"] for x in events if x["seq"] > e["seq"] and x["kind"] == "verdict"
                          and x["data"]["agent"] == e["data"]["about"]), None)
            if first:
                outcomes.setdefault(e["data"]["about"], latest[first]["result"] == "passed")
    good = sum(outcomes.values())
    return round((1 + good) / (2 + len(outcomes)), 2)
