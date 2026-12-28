"""Warnings that spread. When finished work turns out to be wrong, hold everything made from it,
tell only the agents that used it, and redo as little as possible."""
import json

from . import checks


class Recall:
    def __init__(self, agency):
        self.agency = agency

    def audit(self, job) -> bool:
        """A later, deeper check of finished work against the known answers. True means clean."""
        board, store = self.agency.board, self.agency.store
        for skill, look in (("document.read", checks.audit_reading), ("privacy.redact", checks.audit_clean)):
            file_id = job.results.get(skill)
            if not file_id:
                continue
            faults = look(json.loads(store.read(file_id)), board.answers)
            if faults:
                self.raise_warning(job, skill, faults[0]["detail"])
                return False
        self.agency.ledger.add("audit", "network", "A later audit found nothing wrong.", job=job.id, ok=True, quiet=True)
        job.audited = True
        return True

    def raise_warning(self, job, skill: str, detail: str):
        board, store, net = self.agency.board, self.agency.store, self.agency.net
        step = [s for s in board.steps.values() if s.job == job.id and s.skill == skill and s.status == "passed"][-1]
        culprit = net.get(step.worker)
        self.agency.ledger.add("audit", "network", f"A later audit found a fault: {detail}.", job=job.id, ok=False)
        self.agency.verdict(culprit, "wrong_but_sure", receipt=step.receipt, detail=detail, job=job.id)

        affected = store.made_from(step.output)
        for item in (store.files[step.output], *affected):
            item.status = "unverified"
        users = list(dict.fromkeys(i.made_by for i in affected))
        names = " and ".join(net.get(u).name for u in users) or "Nobody else"
        self.agency.ledger.add("warning", "network", f"{len(affected)} later results used it, so they are on hold. "
                               f"{names} {'were' if len(users) > 1 else 'was'} warned.",
                               job=job.id, culprit=culprit.id, users=users, files=[i.id for i in affected])
        for user in users:
            self.agency.tell(user, "warning", job=job.id, culprit=culprit.id, detail=detail)
        lead = net.get(job.lead)
        if lead.role == "agent":
            job.status = "repairing"
            self.agency.tell(lead.id, "redo", job=job.id, skill=skill, avoid=culprit.id)
        else:
            job.status, job.note = "failed", detail

    def clear(self, job, step):
        """The redone step gave the same result, so everything after it is still good."""
        for item in self.agency.store.files.values():
            if item.status == "unverified" and item.id in job.results.values():
                item.status = "ok"
        job.status = "done"
        self.agency.ledger.add("job", step.worker, "Nothing changed, so the later work is cleared.",
                               job=job.id, status="done")
        job.audited = False
