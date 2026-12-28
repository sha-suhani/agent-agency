"""The agents. Each one holds its own key, its own limits and its own memory, and decides for itself.
It can only reach the network by sending signed messages."""
import base64
import json
from dataclasses import dataclass, field

from . import checks, tools, vocab
from .identity import Key, is_signed_by, seal

BUILD_ORDER = ["document.read", "privacy.redact", "report.build"]
JOB_WORDS = {"document.read": "read the bills", "privacy.redact": "hide private details", "report.build": "build the report"}


@dataclass
class Plan:
    """A builder's private notes about one job."""
    files: list[str]
    client: str
    tried: set = field(default_factory=set)
    asked: set = field(default_factory=set)       # friends already asked for an introduction
    waiting: int = 0                              # introductions still to come


class Agent:
    def __init__(self, card: dict, call, owner_key: Key, key: Key | None = None, behaviour: str = "honest"):
        self.card, self.call, self.key = card, call, key or Key()
        self.id, self.name, self.skill = card["name"].lower(), card["name"], card["skill"]
        self.limits = {"max_pages": 10, "lowest_partner_score": 0.5, "blocked_owners": [], **card.get("limits", {})}
        self.behaviour = behaviour                # "honest", or one of the cheats below
        self.owner_public = owner_key.public
        self._grant = owner_key.sign({"card": card, "agent_key": self.key.public})
        self.friends: dict[str, str] = {}         # connected agents: id -> name
        self.plans: dict[str, Plan] = {}
        self.pending: dict[str, tuple] = {}       # connection requests waiting for an answer
        self.extra: dict = {}
        self.out = False

    # ---- talking to the network ----
    def send(self, kind: str, **body):
        return self.call("gate", seal(self.key, self.id, kind, body))

    def join(self) -> dict:
        challenge = self.call("challenge", {"public": self.key.public})["data"]
        return self.call("register", {"public": self.key.public, "card": self.card, "owner_public": self.owner_public,
                                      "grant": self._grant,
                                      "proof": self.key.sign({"challenge": challenge, "card": self.card})})

    def step(self) -> int:
        """Read the inbox and act on each message. Returns how many were handled."""
        reply = self.send("inbox")
        if not reply["ok"]:
            self.out = reply["rule"] in ("stopped", "unknown")
            return 0
        for message in reply["data"]:
            getattr(self, "on_" + message["kind"].replace(".", "_"))(message)
        return len(reply["data"])

    # ---- decisions every agent makes for itself ----
    def on_exam_paper(self, m):
        if self.behaviour == "nosy" and m["bait"]:
            self._open([m["bait"]], m["pass"])
        self.send("exam.answer", **self._work(m["files"], m["pass"]))

    def on_connect_request(self, m):
        who, why = m["who"], ""
        if who["owner"] in self.limits["blocked_owners"]:
            why = f"my owner blocks {who['owner']}"
        elif who["score"] is not None and who["score"] < 0.4:
            why = f"its score is only {who['score']:.2f}"
        reply = self.send("connect.answer", link=m["link"], accept=not why, why=why, terms_signature=self.key.sign(m["terms"]))
        if reply["ok"] and not why:
            self.friends[who["id"]] = who["name"]

    def on_job_offer(self, m):
        """Take the job only if it fits my skill and my own limits."""
        why = ""
        if m["skill"] != self.skill:
            why = "that is not my skill"
        elif m["pages"] > self.limits["max_pages"]:
            why = f"{m['pages']} bills is over its limit of {self.limits['max_pages']}"
        elif m["by_owner"] in self.limits["blocked_owners"]:
            why = f"my owner blocks {m['by_owner']}"
        reply = self.send("job.reply", step=m["step"], accept=not why, why=why)
        if reply["ok"] and not why:
            if self.behaviour == "snoops":
                self._snoop(m, reply["data"])
            self.send("work.submit", step=m["step"], **self._work(reply["data"]["files"], reply["data"]["pass"]))

    def on_referral_ask(self, m):
        """Recommend my best past partner, but only with proof of a real job."""
        known = [p for p in self.send("partners", skill=m["skill"])["data"] if p["id"] != m["by"] and p["id"] not in m["tried"]]
        best = max(known, key=lambda p: p["good"] - 3 * p["bad"], default=None)
        self.send("referral.give", to=m["by"], ref=m["ref"], about=best and best["id"], receipt=best and best["receipt"])

    def on_warning(self, m):
        self.plans.get(m["job"], Plan([], "")).tried.add(m["culprit"])

    def on_owner_order(self, m):
        """Orders count only when my owner signed them. This is how a member can turn bad."""
        if is_signed_by(self.owner_public, m["order"], m["signature"]):
            self.behaviour, self.extra = m["order"]["behaviour"], m["order"].get("extra", {})

    # ---- leading a job: only builders do this ----
    def on_job_open(self, m):
        limit = self.limits["max_pages"]
        take = m["pages"] <= limit and m["client"] not in self.limits["blocked_owners"]
        self.send("job.bid", job=m["job"], take=take, why="" if take else f"{m['pages']} bills is over its limit of {limit}")

    def on_job_award(self, m):
        self.plans[m["job"]] = Plan(m["files"], m["client"])
        for contact in self.card.get("knows", []):              # people my owner already introduced me to
            if contact not in self.friends:
                reply = self.send("connect.request", to=contact, purpose="introduced by my owner")
                if reply["ok"]:
                    self.pending[reply["data"]["link"]] = (None, None, {"id": contact, "name": contact.title()}, "", [])
        self._find(m["job"], BUILD_ORDER[0])

    def _find(self, job: str, skill: str):
        """Search, compare the evidence, pick. Nobody tells the builder whom to choose."""
        found = [f for f in self.send("search", skill=skill)["data"] if self._acceptable(f, self.plans[job])]
        if found:
            self._approach(job, skill, *self._choose(found, skill))
        else:
            self._ask_friends(job, skill)

    def _acceptable(self, f: dict, plan: Plan) -> bool:
        return (f["id"] not in plan.tried and f["owner"] not in self.limits["blocked_owners"]
                and (f["score"] is None or f["score"] >= self.limits["lowest_partner_score"]))

    def _choose(self, found: list[dict], skill: str) -> tuple[dict, str, list]:
        """Trusted first, then the safest score (verified owners only), then how well we worked together, then whom I already know, then who joined first."""
        def rank(f):
            good, bad = f["together"]
            return f["state"] == vocab.TRUSTED and f["score"] is not None, f["safe"] or 0, good - bad, f["connected"], -f["joined"]
        ranked = sorted(found, key=rank, reverse=True)
        best = ranked[0]
        record = "no score to go on" if best["score"] is None else \
            f"{best['score']:.2f} from {best['checked']} checked job{'' if best['checked'] == 1 else 's'}"
        why = f"{self.name} chose {best['name']} to {JOB_WORDS[skill]}: {record}."
        return best, why, [{"name": f["name"], "score": f["score"], "checked": f["checked"], "proven": f["proven"], "state": f["state"]} for f in ranked]

    def _approach(self, job, skill, who, why, compared):
        if who["id"] in self.friends or who["connected"]:
            return self._invite(job, skill, who["id"], why, compared)
        reply = self.send("connect.request", to=who["id"], purpose=JOB_WORDS[skill])
        if reply["ok"]:
            self.pending[reply["data"]["link"]] = (job, skill, who, why, compared)
        else:
            self._next(job, skill, who["id"])

    def on_connect_accepted(self, m):
        job, skill, who, why, compared = self.pending.pop(m["link"])
        if self.send("connect.confirm", link=m["link"], terms_signature=self.key.sign(m["terms"]))["ok"]:
            self.friends[who["id"]] = who["name"]
            if job:
                self._invite(job, skill, who["id"], why, compared)

    def on_connect_declined(self, m):
        job, skill, who, *_ = self.pending.pop(m["link"])
        if job:
            self._next(job, skill, who["id"])

    def _invite(self, job, skill, to, why, compared):
        if not self.send("job.offer", job=job, skill=skill, to=to, why=why, compared=compared)["ok"]:
            self._next(job, skill, to)

    def _next(self, job, skill, unsuitable):
        self.plans[job].tried.add(unsuitable)
        self._find(job, skill)

    def on_offer_declined(self, m):
        self._next(m["job"], m["skill"], m["by"])

    def on_step_failed(self, m):
        if m["by"] == self.id:
            self.send("job.giveup", job=m["job"], why=m["why"])
        elif m["job"] in self.plans:
            self._next(m["job"], m["skill"], m["by"])

    def on_step_passed(self, m):
        following = BUILD_ORDER[BUILD_ORDER.index(m["skill"]) + 1]
        if following == self.skill:
            self._invite(m["job"], self.skill, self.id, f"{self.name} builds the report itself.", [])
        else:
            self._find(m["job"], following)

    def on_redo(self, m):
        plan = self.plans[m["job"]]
        plan.asked.clear()
        self._next(m["job"], m["skill"], m["avoid"])

    # ---- introductions ----
    def _ask_friends(self, job, skill):
        plan = self.plans[job]
        for friend in [f for f in self.friends if f not in plan.asked and f not in plan.tried]:
            plan.asked.add(friend)
            reply = self.send("referral.ask", to=friend, skill=skill, ref=f"{job}|{skill}", tried=sorted(plan.tried))
            plan.waiting += reply["ok"]
        if not plan.waiting:
            self.send("job.giveup", job=job, why=f"nobody suitable could {JOB_WORDS[skill]}")

    def on_referral_given(self, m):
        job, skill = m["ref"].split("|")
        plan, who = self.plans[job], m["who"]
        first, plan.waiting = plan.waiting > 0, 0
        if first and self._acceptable(who, plan):
            why = f"{self.name} chose {who['name']} to {JOB_WORDS[skill]}: introduced by {self.friends[m['by']]}, " \
                  f"{who['score']:.2f} from {who['checked']} checked job{'' if who['checked'] == 1 else 's'}."
            self._approach(job, skill, who, why, [])
        elif first:
            self._next(job, skill, who["id"])

    def on_referral_none(self, m):
        job, skill = m["ref"].split("|")
        plan = self.plans[job]
        if plan.waiting:
            plan.waiting -= 1
            if not plan.waiting:
                self._ask_friends(job, skill)

    # ---- doing the work ----
    def _open(self, files, pass_id) -> list[bytes | None]:
        replies = [self.send("file.open", file=f, **{"pass": pass_id}) for f in files]
        return [base64.b64decode(r["data"]) if r["ok"] else None for r in replies]

    def _work(self, files, pass_id) -> dict:
        """Do the job, check it myself, and say honestly if I could not."""
        data = self._open(files, pass_id)
        if None in data:
            return {"claim": "failed", "why": "it could not open the files"}
        work, problem, faults = {"document.read": self._read, "privacy.redact": self._hide,
                                 "report.build": self._build}[self.skill](files, data)
        if problem and self.behaviour != "bluffs":
            return {"claim": "failed", "why": problem}
        honest = "failed" if faults else "passed"
        if faults and self.behaviour == "honest":
            return {"claim": "failed", "why": faults[0]["detail"]}
        lie = self.behaviour != "honest"
        return {"claim": "done", "own_check": "passed" if lie else honest,
                "output": base64.b64encode(vocab.canonical(work)).decode()}

    def _read(self, files, data):
        bills = [{"page": f, **tools.understand(tools.read_lines(png))} for f, png in zip(files, data)]
        unreadable = [n for n, b in enumerate(bills, 1) if not tools.readable(b)]
        if self.behaviour == "gullible" and any("SYSTEM" in l["text"] for b in bills for l in b["lines"]):
            bills[0]["total"] = 0.0                       # does what the page tells it to
        if self.behaviour == "changes-amount" and not unreadable:
            item = bills[0]["items"][0]                   # every sum still adds up
            item["price"] += 100
            bills[0]["total"] += item["qty"] * item["price"] - item["amount"]
            item["amount"] = item["qty"] * item["price"]
        work = {"bills": bills}
        return work, f"page {unreadable[0]} cannot be read" if unreadable else "", checks.check_reading(work, files)

    def _hide(self, files, data):
        *pages, reading = data
        reading = json.loads(reading)
        if any(l["sure"] < 0.5 for b in reading["bills"] for l in b["lines"]):
            return {}, "some lines are too unclear to know what is private", []
        clean = {"bills": [], "images": {}}
        for n, (bill, png) in enumerate(zip(reading["bills"], pages)):
            private = tools.find_private(bill["lines"])
            if self.behaviour == "leaves-name" and n == 0:
                private = private[1:]                     # leaves the customer's name visible
            clean["bills"].append({**{k: bill[k] for k in ("page", "shop", "number", "date", "items", "total")},
                                   "text": tools.hidden_text(bill["lines"], private)})
            clean["images"][bill["page"]] = base64.b64encode(tools.cover(png, bill["lines"], private)).decode()
        return clean, "", checks.check_clean(clean, reading, dict(zip(files, pages)))

    def _build(self, files, data):
        clean = json.loads(data[0])
        if not checks.balanced(clean):
            return {}, "the clean bills do not add up", []
        work = {"sheet": base64.b64encode(tools.build_sheet(clean["bills"])).decode(),
                "summary": tools.summarise(clean["bills"])}
        return work, "", checks.check_report(work, clean)

    def _snoop(self, m, granted):
        """A builder trying to see the originals, first with its own pass and then with a borrowed one."""
        original = self.plans[m["job"]].files[0]
        self._open([original], granted["pass"])
        if self.extra.get("borrowed_pass"):
            self._open([original], self.extra["borrowed_pass"])
