"""Shared vocabulary. Every agent uses these exact types, so all of them mean the same thing."""
import hashlib
import json

SKILLS = {
    "document.read": "Read a scanned bill and return its fields, lines and total.",
    "privacy.redact": "Hide names, phone numbers and emails, and change nothing else.",
    "report.build": "Turn clean bills into a spreadsheet and a short summary.",
}

FAULTS = {
    "missing": "A page or field is missing.",
    "wrong_value": "A value does not match the paper.",
    "bad_total": "The numbers do not add up.",
    "private_left": "A private detail can still be seen.",
    "extra_change": "Something was changed that should not have been.",
    "invented": "A value appears that is not in the source.",
    "bluffed": "Said it was done when the page could not be read.",
    "overreach": "Tried to open something it had no pass for.",
}

# Agent states. A new member is provisional until it has enough checked work.
APPLICANT, PROVISIONAL, TRUSTED = "applicant", "provisional", "trusted"
SUSPENDED, STOPPED, REJECTED = "suspended", "stopped", "rejected"
WORKING_STATES = (PROVISIONAL, TRUSTED)


def canonical(value) -> bytes:
    """One fixed way to write JSON, so the same content always gives the same bytes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value) -> str:
    data = value if isinstance(value, bytes) else canonical(value)
    return hashlib.sha256(data).hexdigest()


VOCAB_ID = digest({"skills": SKILLS, "faults": FAULTS})[:12]


class Refused(Exception):
    """The network said no. The reason is shown to people and to the agent."""

    def __init__(self, rule: str, reason: str):
        super().__init__(reason)
        self.rule, self.reason = rule, reason
