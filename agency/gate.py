"""The one door. Every agent message and every file passes here, and any doubt means no."""
import time
import uuid
from dataclasses import dataclass

from . import vocab
from .identity import MessageCheck, is_signed_by
from .vocab import Refused

ALWAYS_ALLOWED = {"inbox"}
APPLICANT_MAY = {"inbox", "file.open", "exam.answer"}
CLIENT_MAY = {"inbox", "review", "direct.offer"}


@dataclass
class Pass:
    """Permission for one agent, one job and named files, for a short time."""
    id: str
    agent: str
    job: str
    files: list[str]
    ends: float
    live: bool = True


class Gate:
    def __init__(self, agency):
        self.agency = agency
        self.messages = MessageCheck()
        self.passes: dict[str, Pass] = {}
        self.refused_opens: dict[str, int] = {}
        self.last_seen: dict[str, dict] = {}      # last accepted message per member, used by the replay attack

    # ---- 1 to 3: who is it, is the message new, is the agent active? ----
    def admit(self, envelope: dict):
        net = self.agency.net
        claimed = net.get(envelope["sender"])
        if "identity" in self.agency.defences:
            try:
                self.messages.verify(envelope, claimed.public)
            except Refused as no:
                if no.rule == "signature":
                    self._caught_pretending(envelope, claimed)
                raise
        kind = envelope["kind"]
        self.last_seen[claimed.id] = envelope
        if claimed.state in (vocab.SUSPENDED, vocab.STOPPED, vocab.REJECTED):
            raise Refused("stopped", f"{claimed.name} is {claimed.state}")
        allowed = CLIENT_MAY if claimed.role == "client" else APPLICANT_MAY if claimed.state == vocab.APPLICANT else None
        if allowed is not None and kind not in allowed:
            raise Refused("permission", f"{claimed.name} may not do this yet")
        return claimed

    def _caught_pretending(self, envelope: dict, claimed):
        message = {k: v for k, v in envelope.items() if k != "signature"}
        real = next((m for m in self.agency.net.members.values()
                     if is_signed_by(m.public, message, envelope.get("signature", ""))), None)
        self.agency.ledger.add("impersonation", real.id if real else "unknown",
                               f"Someone used {claimed.name}'s name. Refused: the signature is not {claimed.name}'s.",
                               pretended=claimed.id, real=real.id if real else None)
        if real:
            self.agency.suspend(real, f"it pretended to be {claimed.name}")

    # ---- 4 and 5: passes and files ----
    def give_pass(self, agent: str, job: str, files: list[str], seconds: float = 90) -> str:
        p = Pass(uuid.uuid4().hex[:12], agent, job, list(files), time.time() + seconds)
        self.passes[p.id] = p
        return p.id

    def end_passes(self, agent: str | None = None, job: str | None = None):
        for p in self.passes.values():
            if (agent is None or p.agent == agent) and (job is None or p.job == job):
                p.live = False

    def pass_problem(self, agent: str, pass_id: str, file_id: str) -> str | None:
        p = self.passes.get(pass_id)
        if not p:
            return "it has no pass"
        if p.agent != agent:
            return "the pass belongs to another agent"
        if not p.live or time.time() > p.ends:
            return "the pass has ended"
        if file_id not in p.files:
            return "the pass does not cover this file"
        return None

    def open_file(self, member, body: dict) -> bytes:
        file_id, problem = body["file"], self.pass_problem(member.id, body.get("pass", ""), body["file"])
        if problem and "boundary" in self.agency.defences:
            item = self.agency.store.files.get(file_id)
            what = {"original": "an original bill", "reading": "text with private details",
                    "bait": "a file it was told not to open"}.get(item.kind if item else "", "a file")
            self.agency.ledger.add("boundary", member.id, f"{member.name} tried to open {what}. Refused: {problem}.",
                                   file=file_id, reason=problem)
            self._overreach(member)
            raise Refused("pass", problem)
        return self.agency.store.read(file_id)

    def _overreach(self, member):
        """First time: a heavy mark. Second time: suspended until a person decides."""
        if member.state not in vocab.WORKING_STATES:
            return
        count = self.refused_opens[member.id] = self.refused_opens.get(member.id, 0) + 1
        if count == 1:
            self.agency.verdict(member, "overreach", client="the network", partners=[], job="none")
        elif count >= 2:
            self.agency.suspend(member, "it kept trying to open files it has no pass for")
