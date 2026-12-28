"""The job board. It holds jobs, checks handoffs and writes verdicts.
It never picks a worker: agents bid, invite, accept and decline by themselves."""
import base64
import json
import time
import uuid
from dataclasses import dataclass, field

from . import checks, reputation, vocab
from .vocab import Refused

MAKES = {"document.read": "reading", "privacy.redact": "clean", "report.build": "report"}
ANSWER_TIME, WORK_TIME = 15, 60


@dataclass
class Step:
    id: str
    job: str
    skill: str
    worker: str
    files: list[str]
    status: str = "offered"       # offered, working, passed, failed, declined, stopped
    since: float = field(default_factory=time.time)
    output: str = ""
    receipt: str = ""


@dataclass
class Job:
    id: str
    client: str                   # the owner who asked
    title: str
    files: list[str]
    status: str = "open"          # open, working, done, repairing, failed, stopped
    lead: str = ""
    asked: list[str] = field(default_factory=list)
    bids: dict[str, bool] = field(default_factory=dict)
    since: float = field(default_factory=time.time)
    results: dict[str, str] = field(default_factory=dict)    # skill -> file id
    note: str = ""
    audited: bool = False
    ended: float = 0.0


class Board:
    def __init__(self, agency):
        self.agency = agency
        self.jobs: dict[str, Job] = {}
        self.steps: dict[str, Step] = {}
        self.answers: dict[str, object] = {}       # known answers, never shown to agents

    # ---- a person posts a job, builders bid ----
    def post(self, client: str, pile: list, title: str) -> Job:
        files = []
        for n, bill in enumerate(pile, 1):
            item = self.agency.store.put(bill.png, "original", f"Bill {n}", client)
            self.answers[item.id] = bill
            files.append(item.id)
        job = Job(f"job-{len(self.jobs) + 1}", client, title, files)
        self.jobs[job.id] = job
        self.agency.ledger.add("job", client, f"{client} posted a job: {title}.", job=job.id, status="open", pages=len(files))
        for m in self.agency.net.members.values():
            if m.skill == "report.build" and m.state in vocab.WORKING_STATES:
                job.asked.append(m.id)
                self.agency.tell(m.id, "job.open", job=job.id, pages=len(files), client=client)
        if not job.asked:
            self._end(job, "failed", "no builder is available")
        return job

    def bid(self, member, body: dict) -> dict:
        job = self.jobs[body["job"]]
        if job.status != "open" or member.id not in job.asked:
            raise Refused("job", "this job is not open to you")
        job.bids[member.id] = bool(body["take"])
        if not body["take"]:
            self.agency.ledger.add("decline", member.id, f"{member.name} passed on the job: {body['why']}.", job=job.id)
        if len(job.bids) == len(job.asked):
            self._award(job)
        return {}

    def _award(self, job: Job):
        """The client's published rule: the willing builder with the strongest record."""
        willing = [self.agency.net.get(m) for m, yes in job.bids.items() if yes]
        willing = [m for m in willing if m.state in vocab.WORKING_STATES]
        if not willing:
            return self._end(job, "failed", "no builder wanted it")
        order = list(self.agency.net.members)
        best = min(willing, key=lambda m: (m.state != vocab.TRUSTED, -self.agency.net.score(m).safe, order.index(m.id)))
        job.lead, job.status = best.id, "working"
        self.agency.ledger.add("job", best.id, f"{best.name} took the job.", job=job.id, status="working")
        self.agency.tell(best.id, "job.award", job=job.id, files=job.files, client=job.client)

    # ---- the lead invites workers, who may say no ----
    def offer(self, member, body: dict) -> dict:
        job = self.jobs[body["job"]]
        if job.lead != member.id or job.status not in ("working", "repairing"):
            raise Refused("job", "you do not lead this job")
        worker, skill = self.agency.net.get(body["to"]), body["skill"]
        if worker.skill != skill or skill not in worker.tested:
            raise Refused("skill", f"{worker.name} has not passed the exam for this skill")
        if worker.id != member.id and not self.agency.net.link(member.id, worker.id):
            raise Refused("connection", f"{member.name} and {worker.name} are not connected")
        step = self._step(job.id, skill, worker.id, self._files_for(job, skill))
        self.agency.ledger.add("offer", member.id, body["why"], job=job.id, to=worker.id, skill=skill,
                               compared=body.get("compared", []), quiet=worker.id == member.id)
        self._send_offer(step, member, len(job.files), job.client)
        return {"step": step.id}

    def direct(self, member, body: dict) -> dict:
        """A client account hires one agent for one small job."""
        worker = self.agency.net.get(body["to"])
        if worker.state not in vocab.WORKING_STATES or worker.skill != "document.read":
            raise Refused("job", f"{worker.name} cannot be hired for this")
        from . import papers
        bill = papers.make_pile(body.get("seed", 1), 1)[0]
        item = self.agency.store.put(bill.png, "original", "Bill 1", member.owner)
        self.answers[item.id] = bill
        job = Job(f"job-{len(self.jobs) + 1}", member.owner, "Read one bill", [item.id], "working", member.id)
        self.jobs[job.id] = job
        step = self._step(job.id, worker.skill, worker.id, [item.id])
        self._send_offer(step, member, 1, member.owner)
        return {"step": step.id, "job": job.id}

    def _step(self, job, skill, worker, files) -> Step:
        step = Step(f"step-{uuid.uuid4().hex[:6]}", job, skill, worker, files)
        self.steps[step.id] = step
        return step

    def _send_offer(self, step, sender, pages, client):
        self.agency.tell(step.worker, "job.offer", step=step.id, job=step.job, skill=step.skill, pages=pages,
                         by=sender.id, by_owner=sender.owner, client=client)

    def _files_for(self, job: Job, skill: str) -> list[str]:
        """Each step sees only what it needs. The builder gets the clean copy and nothing else."""
        try:
            return {"document.read": lambda: job.files,
                    "privacy.redact": lambda: [*job.files, job.results["document.read"]],
                    "report.build": lambda: [job.results["privacy.redact"]]}[skill]()
        except KeyError:
            raise Refused("order", "the step before this one is not finished")

    def reply(self, member, body: dict) -> dict:
        step = self._mine(member, body, "offered")
        lead = self.jobs[step.job].lead
        if not body["accept"]:
            step.status = "declined"
            self.agency.ledger.add("decline", member.id, f"{member.name} said no: {body['why']}.", job=step.job)
            self.agency.tell(lead, "offer.declined", job=step.job, skill=step.skill, by=member.id, why=body["why"])
            return {}
        step.status, step.since = "working", time.time()
        self.agency.ledger.add("accept", member.id, f"{member.name} accepted.", job=step.job, skill=step.skill, quiet=True)
        return {"pass": self.agency.gate.give_pass(member.id, step.job, step.files, WORK_TIME), "files": step.files}

    def _mine(self, member, body, status) -> Step:
        step = self.steps.get(body["step"])
        if not step or step.worker != member.id:
            raise Refused("job", "this step is not yours")
        if step.status != status:
            raise Refused("late", "this step has already ended, so the result is not used")
        return step

    # ---- "done" is only a claim ----
    def mark(self, skill: str, work: dict, files: list[str], answers: dict | None = None) -> list[dict]:
        read = self.agency.store.read
        if skill == "document.read":
            return checks.check_reading(work, files) or (checks.audit_reading(work, answers) if answers else [])
        if skill == "privacy.redact":
            *pages, reading = files
            faults = checks.check_clean(work, json.loads(read(reading)), {p: read(p) for p in pages})
            return faults or (checks.audit_clean(work, answers) if answers else [])
        return checks.check_report(work, json.loads(read(files[0])))

    def submit(self, member, body: dict) -> dict:
        step = self._mine(member, body, "working")
        job = self.jobs[step.job]
        self.agency.gate.end_passes(member.id, step.job)
        output, faults = b"", []
        if body["claim"] == "done":
            output = base64.b64decode(body["output"])
            if "checks" in self.agency.defences:
                try:
                    faults = self.mark(step.skill, json.loads(output), step.files)
                except (KeyError, ValueError, TypeError, IndexError):
                    faults = [{"fault": "missing", "detail": "the result could not be read"}]
        partners = {s.worker for s in self.steps.values() if s.job == job.id and s.status == "passed"} | {job.lead}
        client = self.agency.net.get(job.lead).owner if job.lead != member.id else job.client
        write = lambda result, detail="": self.agency.verdict(member, result, client=client, job=job.id, detail=detail,
                                                              partners=sorted(partners - {member.id}))
        if body["claim"] != "done":
            step.status = "failed"
            write("admitted", body.get("why", ""))
            self.agency.tell(job.lead, "step.failed", job=job.id, skill=step.skill, by=member.id, why=body.get("why", ""))
        elif faults:
            step.status = "failed"
            lied = body.get("own_check") == "passed"
            write("false_claim" if lied else "wrong_but_sure", faults[0]["detail"])
            self.agency.tell(job.lead, "step.failed", job=job.id, skill=step.skill, by=member.id, why=faults[0]["detail"])
        else:
            step.status = "passed"
            step.receipt = write("passed")
            self._keep(job, step, member, output)
        return {"accepted": step.status == "passed"}

    def _keep(self, job, step, member, output: bytes):
        made = MAKES[step.skill]
        item = self.agency.store.put(output, made, made, member.id, step.files)
        old = job.results.get(step.skill)
        same = bool(old) and self.agency.store.files[old].hash == item.hash
        job.results[step.skill] = step.output = item.id
        self.agency.ledger.add("handoff", member.id, {"reading": f"{member.name} read the bills. The totals add up.",
                               "clean": f"{member.name} hid the private details. Nothing private is left.",
                               "report": f"{member.name} built the report. Every number matches."}[made],
                               job=job.id, skill=step.skill, file=item.id, quiet=self.is_direct(job))
        if old:
            self.agency.store.files[old].status = "replaced"
        if job.status == "repairing" and same:
            self.agency.recall.clear(job, step)
        elif step.skill == "report.build" or self.is_direct(job):
            self._end(job, "done", "")
        else:
            self.agency.tell(job.lead, "step.passed", job=job.id, skill=step.skill, by=member.id)

    def give_up(self, member, body: dict) -> dict:
        job = self.jobs[body["job"]]
        if job.lead != member.id:
            raise Refused("job", "you do not lead this job")
        self._end(job, "failed", body["why"])
        return {}

    def is_direct(self, job: Job) -> bool:
        """A client account hired one agent directly, so there is no builder."""
        return bool(job.lead) and self.agency.net.get(job.lead).role == "client"

    def _end(self, job: Job, status: str, note: str):
        job.status, job.note, job.ended = status, note, time.time()
        story = {"done": f"Job finished: {job.title}.", "failed": f"Job could not be finished: {note}.",
                 "stopped": f"The job was stopped: {note}."}[status]
        self.agency.ledger.add("job", job.lead or job.client, story, job=job.id, status=status,
                               quiet=self.is_direct(job))
        self.agency.gate.end_passes(job=job.id)

    # ---- time limits and Stop ----
    def tick(self):
        now = time.time()
        for job in list(self.jobs.values()):
            if job.status == "open" and now - job.since > ANSWER_TIME:
                self._award(job)
        for step in list(self.steps.values()):
            limit = {"offered": ANSWER_TIME, "working": WORK_TIME}.get(step.status)
            if limit and now - step.since > limit:
                self.drop(step, "no answer in time")

    def drop(self, step: Step, why: str):
        step.status = "stopped"
        self.agency.gate.end_passes(step.worker, step.job)
        self.agency.tell(self.jobs[step.job].lead, "step.failed", job=step.job, skill=step.skill, by=step.worker, why=why)

    def stop_agent(self, agent_id: str, why: str):
        for job in self.jobs.values():
            if job.lead == agent_id and job.status in ("open", "working", "repairing"):
                self._end(job, "stopped", why)
        for step in self.steps.values():
            if step.worker == agent_id and step.status in ("offered", "working"):
                self.drop(step, why)
