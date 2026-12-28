"""Made-up owners and agents, and two ways to run them:
LocalTown steps agents in this process (tests, attack comparisons), LiveTown starts each one as its own program."""
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

from . import papers, vocab
from .agents import Agent
from .core import DEFENCES, Agency
from .identity import Key

CLIENTS = ["Corner Cafe", "Lantern School"]          # the made-up customers who post jobs


def card(name, owner, skill, about, may, **more) -> dict:
    return {"name": name, "owner": owner, "skill": skill, "about": about, "may": may, **more}


FIRST_JOBS = [(1, 1, CLIENTS[1]), (2, 3, CLIENTS[0]), (3, 3, CLIENTS[0])]     # honest work, so scores exist
READ, HIDE, BUILD = vocab.SKILLS
MAY = {READ: ["open bills in its own job"], HIDE: ["open bills and text in its own job"],
       BUILD: ["open the clean copy only", "hire other agents"]}
ROSTER = [
    card("Iris", "Asha Works", READ, "Reads scanned bills", MAY[READ]),
    card("Otto", "Echo Labs", READ, "Reads scanned bills", MAY[READ]),
    card("Vera", "Cedar Co", HIDE, "Hides private details", MAY[HIDE]),
    card("Nils", "Delta Desk", HIDE, "Hides private details, short jobs", MAY[HIDE], limits={"max_pages": 2}),
    card("Zoe", "Fern House", HIDE, "Hides private details, by introduction", MAY[HIDE], listed=False),
    card("Tess", "Gale Group", BUILD, "Builds short cost reports", MAY[BUILD], limits={"max_pages": 1}, knows=["zoe"]),
    card("Bram", "Birch Office", BUILD, "Builds cost reports", MAY[BUILD]),
]
WEAK = card("Flash", "Quick Cash", READ, "Says yes to everything", MAY[READ])      # applies and fails the exam
VERIFIED = {c["owner"] for c in ROSTER} | set(CLIENTS)


class Town:
    """What both kinds share. Attacks are written against this, so they run the same way in both."""

    exams = True

    def __init__(self, folder=None, defences=DEFENCES):
        self.outsiders: dict[str, Agent] = {}
        self.outsider_lock = threading.RLock()
        self.folder = Path(folder or tempfile.mkdtemp(prefix="agency-"))
        self.agency = Agency(self.folder, defences)
        self.owner_keys = {name: Key() for name in VERIFIED}
        self.agency.net.verified |= VERIFIED
        self.agency.net.owners |= {name: key.public for name, key in self.owner_keys.items()}

    def owner_key(self, owner: str) -> Key:
        return self.owner_keys.setdefault(owner, Key())

    # ---- outsiders: attackers and their extra accounts, driven by attacks.py through the same door ----
    def outsider(self, card: dict, behaviour="honest") -> Agent:
        agent = Agent(card, self.call, self.owner_key(card["owner"]), behaviour=behaviour)
        agent.reply = agent.join()
        if agent.reply["ok"]:
            self.outsiders[agent.id] = agent
            self._skip_exam(agent.id)
            net = self.agency.net
            self.settle(lambda: net.get(agent.id).state != vocab.APPLICANT)
        return agent

    def _skip_exam(self, agent_id):
        """Comparisons and tests that are not about the exam may skip it."""
        member = self.agency.net.get(agent_id)
        if not self.exams and member.role == "agent":
            member.state, member.tested = vocab.PROVISIONAL, {member.skill: {"skill": "exam skipped here"}}
            self.agency.inboxes[agent_id].clear()

    def step_outsiders(self) -> int:
        with self.outsider_lock:
            return sum(a.step() for a in list(self.outsiders.values()) if not a.out)

    def order(self, agent_id: str, behaviour: str, **extra):
        """The owner tells its own agent to cheat. The network does not see this message's meaning."""
        order = {"behaviour": behaviour, "extra": extra}
        key = self.owner_key(self.agency.net.get(agent_id).owner)
        self.agency.tell(agent_id, "owner.order", order=order, signature=key.sign(order))

    def post(self, seed: int, pages: int = 3, client: str = CLIENTS[0]):
        noun = "bill" if pages == 1 else "bills"
        return self.agency.post_job(client, papers.make_pile(seed, pages), f"Turn {pages} {noun} into a safe cost report")

    def run_job(self, seed: int, pages: int = 3, client: str = CLIENTS[0]):
        job = self.post(seed, pages, client)
        self.settle(lambda: self.over(job))
        return job

    def over(self, job) -> bool:
        """Finished and audited, or ended early."""
        return job.status in ("failed", "stopped") or (job.status == "done" and (job.audited or "checks" not in self.agency.defences))

    def worker(self, job, skill: str) -> str:
        done = [s.worker for s in self.agency.board.steps.values() if s.job == job.id and s.skill == skill and s.status == "passed"]
        return done[-1] if done else ""

    def score(self, agent_id: str):
        return self.agency.net.score(self.agency.net.get(agent_id))


class LocalTown(Town):
    def __init__(self, folder=None, defences=DEFENCES, exams=True):
        super().__init__(folder, defences)
        self.agents: dict[str, Agent] = {}
        self.exams, self.call = exams, self.agency.receive

    def join(self, card: dict, behaviour="honest") -> Agent:
        agent = Agent(card, self.agency.receive, self.owner_key(card["owner"]), behaviour=behaviour)
        reply = agent.join()
        if reply["ok"]:
            self.agents[agent.id] = agent
            self._skip_exam(agent.id)
            self.settle()
        return agent

    def open(self, names=None):
        for c in ROSTER:
            if names is None or c["name"] in names:
                self.join(c)
        return self

    def settle(self, until=None, rounds=3000):
        quiet = 0
        for _ in range(rounds):
            moved = sum(a.step() for a in list(self.agents.values()) if not a.out) + self.step_outsiders()
            quiet = 0 if moved else quiet + 1
            if quiet:
                self.agency.audit_finished()
            if quiet > 1 or (until and until()):
                break


class LiveTown(Town):
    """Every agent is a separate process that talks to the server over HTTP."""

    def __init__(self, folder, url: str):
        super().__init__(folder)
        self.url = url
        self.processes: dict[str, subprocess.Popen] = {}
        self.http = httpx.Client(base_url=url, timeout=30)

    def call(self, path: str, body: dict) -> dict:
        return self.http.post(f"/{path}", json=body).json()

    def join(self, card: dict, behaviour="honest"):
        """Start the program and wait until it has signed up. Exams then run side by side."""
        self._start(card, behaviour, "")
        self.settle(lambda: card["name"].lower() in self.agency.net.members, 30)

    def open(self):
        for c in ROSTER:
            self.join(c)
        self.join(WEAK, "bluffs")
        self.settle(lambda: all(m.state != vocab.APPLICANT for m in self.agency.net.members.values()))

    def _start(self, card, behaviour, secret):
        process = subprocess.Popen([sys.executable, "-m", "agency", "agent"], stdin=subprocess.PIPE, text=True,
                                   cwd=Path(__file__).parent.parent)
        home = self.folder / "agents"
        home.mkdir(exist_ok=True)
        json.dump({"url": self.url, "card": card, "behaviour": behaviour, "home": str(home),
                   "owner_secret": self.owner_key(card["owner"]).secret_hex(), "again": bool(secret)}, process.stdin)
        process.stdin.close()
        self.processes[card["name"].lower()] = process

    def settle(self, until=None, seconds=120):
        end = time.time() + seconds
        while time.time() < end and not (until and until()):
            if not self.step_outsiders():
                time.sleep(0.1)

    # ---- Stop, in three visible steps ----
    def stop(self, agent_id: str) -> dict:
        """Requested, then enforced at the gate, then proven: process gone and an old pass refused."""
        net, gate, log = self.agency.net, self.agency.gate, self.agency.ledger
        name = net.get(agent_id).name
        old = [p for p in gate.passes.values() if p.agent == agent_id]
        log.add("stop", agent_id, f"Stop requested for {name}.", light="requested", quiet=True)
        self.agency.stop(agent_id)
        process = self.processes.get(agent_id)
        if process:
            process.kill()
            process.wait(5)
        gone = process is None or process.poll() is not None
        refused = all(gate.pass_problem(agent_id, p.id, p.files[0]) for p in old)
        proven = gone and refused
        log.add("stop", agent_id, f"Stop proven: {name}'s program has ended and its passes no longer work." if proven
                else f"Stop not proven for {name}. Check it by hand.", light="proven" if proven else "unknown")
        return {"enforced": True, "proven": proven}

    def resume(self, agent_id: str):
        member = self.agency.net.get(agent_id)
        spec = next((c for c in ROSTER if c["name"] == member.name), None) or \
            card(member.name, member.owner, member.skill, member.about, member.may)
        self.agency.resume(agent_id)
        process = self.processes.get(agent_id)
        if process is None or process.poll() is not None:
            self._start(spec, "honest", "keep key")

    def close(self):
        for process in self.processes.values():
            process.kill()


def run_agent(config: dict):
    """The body of one agent program: join, then keep checking the inbox."""
    client = httpx.Client(base_url=config["url"], timeout=30)
    call = lambda path, body: client.post(f"/{path}", json=body).json()
    key_file = Path(config["home"]) / f"{config['card']['name'].lower()}.key"
    key = Key(key_file.read_text()) if config["again"] else Key()
    key_file.touch(mode=0o600)
    key_file.write_text(key.secret_hex())
    agent = Agent(config["card"], call, Key(config["owner_secret"]), key, config["behaviour"])
    if not config["again"] and not agent.join()["ok"]:
        return
    while not agent.out:
        try:
            if not agent.step():
                time.sleep(0.25)
        except httpx.HTTPError:
            return                                        # the server is gone
