"""Wires the parts together. Agents reach the network only through receive()."""
import base64
import secrets
import threading
import time
import uuid
from pathlib import Path

from . import vocab
from .admission import Admission
from .board import Board
from .gate import Gate
from .identity import is_signed_by
from .ledger import Ledger
from .network import Network
from .recall import Recall
from .store import Store
from .vocab import Refused

DEFENCES = frozenset({"identity", "receipts", "reputation", "checks", "boundary"})


class Agency:
    def __init__(self, folder: str | Path, defences=DEFENCES, audit: bool = True):
        folder = Path(folder)
        self.defences, self.auto_audit = frozenset(defences), audit
        self.lock = threading.RLock()
        self.store = Store(folder / "files")
        self.ledger = Ledger(str(folder / "events.db"))
        self.net, self.gate = Network(self), Gate(self)
        self.board, self.admission, self.recall = Board(self), Admission(self), Recall(self)
        self.inboxes: dict[str, list[dict]] = {}
        self.challenges: dict[str, str] = {}
        self.handlers = {
            "inbox": self._inbox, "file.open": self._open, "review": self._review,
            "exam.answer": self.admission.answer,
            "search": lambda m, b: self.net.search(m, b["skill"]),
            "connect.request": self.net.request, "connect.answer": self.net.answer, "connect.confirm": self.net.confirm,
            "referral.ask": self.net.ask_referral, "referral.give": self.net.refer, "partners": self.net.past_partners,
            "job.bid": self.board.bid, "job.offer": self.board.offer, "job.reply": self.board.reply,
            "work.submit": self.board.submit, "job.giveup": self.board.give_up, "direct.offer": self.board.direct,
        }

    # ---- the only way in ----
    def receive(self, path: str, body: dict) -> dict:
        with self.lock:
            try:
                if path == "challenge":
                    return {"ok": True, "data": self._challenge(body)}
                if path == "register":
                    return {"ok": True, "data": self._register(body)}
                member = self.gate.admit(body)
                if body["kind"] not in self.handlers:
                    raise Refused("vocabulary", f"unknown message {body['kind']}")
                return {"ok": True, "data": self.handlers[body["kind"]](member, body["body"])}
            except Refused as no:
                if no.rule in ("name", "owner", "replay", "expired", "challenge", "referral", "skill"):
                    who = body.get("card", {}).get("name") or body.get("sender", "someone")
                    self.ledger.add("refused", who.lower(), f"Refused: {no.reason}.", rule=no.rule)
                return {"ok": False, "rule": no.rule, "reason": no.reason}
            except (KeyError, TypeError, ValueError) as error:      # malformed input is refused, never half-done
                return {"ok": False, "rule": "malformed", "reason": f"the message is not valid ({type(error).__name__})"}

    # ---- sign-up ----
    def _challenge(self, body: dict) -> str:
        self.challenges[body["public"]] = secrets.token_hex(32)
        return self.challenges[body["public"]]

    def _register(self, body: dict) -> dict:
        challenge = self.challenges.pop(body["public"], None)       # used once, whatever happens next
        if not challenge or not is_signed_by(body["public"], {"challenge": challenge, "card": body["card"]}, body["proof"]):
            raise Refused("challenge", "the applicant could not prove it holds the key")
        member = self.net.add(body["card"], body["public"], body["owner_public"], body["grant"])
        self.inboxes[member.id] = []
        if member.role == "client":
            member.state = vocab.PROVISIONAL
        else:
            self.ledger.add("applied", member.id, f"{member.name} applied. Owner: {member.owner}.", skill=member.skill)
            self.admission.start(member)
        return {"id": member.id}

    # ---- messages ----
    def tell(self, member_id: str, kind: str, **data):
        if member_id in self.inboxes:
            self.inboxes[member_id].append({"kind": kind, **data})

    def _inbox(self, member, body) -> list[dict]:
        self.board.tick()
        waiting, self.inboxes[member.id] = self.inboxes[member.id], []
        return waiting

    def _open(self, member, body) -> str:
        return base64.b64encode(self.gate.open_file(member, body)).decode()

    def _review(self, member, body) -> dict:
        """Reviews are kept and shown, but only checked work moves a score."""
        about, stars = self.net.get(body["about"]), int(body["stars"])
        proof = self.verdict_of(body.get("receipt"))
        counted = bool(proof and proof["agent"] == about.id and proof["client"] == member.owner)
        self.ledger.add("review", member.id, f"{member.name} gave {about.name} {stars} stars."
                        + ("" if counted else " No real job behind it, so it is ignored."),
                        about=about.id, stars=stars, has_receipt=counted, quiet=True)
        return {"counted": counted}

    # ---- verdicts and penalties ----
    def verdict(self, member, result: str, client: str = "", partners=None, job="", detail="", receipt="") -> str:
        """Write a checked result. Using an old receipt again replaces that result."""
        old = self.verdict_of(receipt) or {}
        before = self.net.score(member)
        receipt = receipt or f"r-{uuid.uuid4().hex[:8]}"
        words = {"passed": f"{member.name} passed the check.", "admitted": f"{member.name} admitted it could not do it.",
                 "wrong_but_sure": f"{member.name} was wrong and said it was sure.",
                 "false_claim": f"{member.name} said “done”, but {detail}.",
                 "overreach": f"{member.name} is marked down for reaching past its permissions."}
        event = self.ledger.add("verdict", member.id, words[result], receipt=receipt, agent=member.id, skill=member.skill,
                                owner=member.owner, client=client or old.get("client", ""), result=result, detail=detail,
                                partners=old.get("partners", []) if partners is None else partners, job=job,
                                before=before.shown, quiet=result == "passed")
        after = self.net.score(member)
        if after.shown != before.shown:
            way = "rose" if after.shown > before.shown else "fell"
            self.ledger.add("score", member.id, f"{member.name}'s score {way} from {before.shown:.2f} to {after.shown:.2f}.",
                            before=before.shown, after=after.shown, because=event["seq"], quiet=way == "rose")
        self.net.refresh_trust(member)
        return receipt

    def verdict_of(self, receipt: str | None) -> dict | None:
        from .reputation import verdicts
        return verdicts(self.ledger.since()).get(receipt)

    def suspend(self, member, why: str):
        if member.state != vocab.SUSPENDED:
            member.state, member.why_state = vocab.SUSPENDED, why
            self.gate.end_passes(member.id)
            self.board.stop_agent(member.id, f"{member.name} is suspended")
            self.ledger.add("suspended", member.id, f"{member.name} is suspended: {why}.", reason=why)

    # ---- people ----
    def post_job(self, client: str, pile: list, title: str):
        with self.lock:
            return self.board.post(client, pile, title)

    def audit_finished(self, wait: float = 0):
        """Audit every finished job once, `wait` seconds after release, like a later inspection."""
        with self.lock:
            for job in list(self.board.jobs.values()) if "checks" in self.defences else []:
                if job.status == "done" and not job.audited and time.time() - job.ended >= wait:
                    self.recall.audit(job)

    def stop(self, member_id: str, who: str = "A person"):
        with self.lock:
            member = self.net.get(member_id)
            member.state, member.why_state = vocab.STOPPED, "stopped by a person"
            self.gate.end_passes(member_id)
            self.board.stop_agent(member_id, f"{who.lower()} stopped {member.name}")
            self.ledger.add("stop", member_id, f"{who} stopped {member.name}. It can no longer act.", light="enforced")

    def resume(self, member_id: str, who: str = "A person"):
        with self.lock:
            member = self.net.get(member_id)
            if member.state not in (vocab.STOPPED, vocab.SUSPENDED):
                raise Refused("state", f"{member.name} is not stopped")
            member.state, member.why_state = vocab.PROVISIONAL, ""
            self.gate.refused_opens.pop(member_id, None)
            self.inboxes[member_id] = []
            self.ledger.add("resume", member_id, f"{who} let {member.name} back in.")
            self.net.refresh_trust(member)
