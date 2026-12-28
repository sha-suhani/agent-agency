"""The real thing: a running server, every agent as its own program, and Stop."""
import re
import socket
import subprocess
import sys
import time

import httpx
import pytest


@pytest.fixture(scope="module")
def live():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "agency", "serve", "--port", str(port), "--no-browser"],
                              stdout=subprocess.PIPE, text=True)
    link = next(m.group() for line in server.stdout if (m := re.search(r"http://\S+key=\S+", line)))
    person = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60, follow_redirects=True)
    assert person.get(link).status_code == 200
    wait(person, lambda s: not s["busy"], 150)
    yield person, port
    server.terminate()
    server.wait(15)


def state(person):
    return person.get("/view/state").json()


def wait(person, ready, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        now = state(person)
        if ready(now):
            return now
        time.sleep(0.3)
    raise AssertionError(f"timed out: {state(person)['jobs'][-1:]}")


def finished(job_id):
    return lambda s: any(j["id"] == job_id and (j["status"] in ("failed", "stopped") or j["audited"]) for j in s["jobs"])


def job_in(s, job_id):
    return next(j for j in s["jobs"] if j["id"] == job_id)


def member(s, name):
    return next(m for m in s["members"] if m["id"] == name)


def test_opening_admits_seven_agents_and_finishes_a_first_job(live):
    s = state(live[0])
    states = {m["name"]: m["state"] for m in s["members"]}
    assert states.pop("Flash") == "rejected"                    # it claimed to read a ruined page
    assert len(states) == 7 and set(states.values()) <= {"provisional", "trusted"}
    assert [j["status"] for j in s["jobs"]] == ["done"] * 3 and s["log_intact"]


def test_a_person_can_post_a_job_and_download_the_report(live):
    person = live[0]
    job_id = person.put("/do/job", json={"pages": 2, "client": "Corner Cafe"}).json()["job"]
    job = job_in(wait(person, finished(job_id)), job_id)
    assert job["status"] == "done" and "2 bills" in job["summary"]
    assert person.get(f"/view/report/{job_id}").content[:2] == b"PK"
    pictures = [person.get(f"/view/picture/{job_id}/0/{w}").content for w in ("original", "clean")]
    assert pictures[0] != pictures[1] and all(p.startswith(b"\x89PNG") for p in pictures)


def test_agents_cannot_use_the_persons_controls(live):
    stranger = httpx.Client(base_url=f"http://127.0.0.1:{live[1]}")
    assert stranger.get("/").status_code == 403
    assert stranger.get("/view/state").status_code == 403
    assert stranger.put("/do/stop/iris").status_code == 403
    assert stranger.get("/view/picture/job-1/0/original").status_code == 403
    assert stranger.post("/anything", json={}).status_code == 404


def test_bad_input_from_the_page_is_refused(live):
    person = live[0]
    assert person.put("/do/job", json={"pages": 99}).status_code == 400
    assert person.put("/do/stop/nobody").status_code == 400
    assert person.put("/do/attack/unknown").status_code == 404


def test_stop_is_proven_and_the_team_carries_on(live):
    person = live[0]
    assert person.put("/do/stop/iris").json()["iris"] == {"enforced": True, "proven": True}
    assert member(state(person), "iris")["state"] == "stopped"
    job_id = person.put("/do/job", json={"pages": 2}).json()["job"]
    job = job_in(wait(person, finished(job_id)), job_id)
    assert job["status"] == "done" and any(s["worker"] == "otto" and s["status"] == "passed" for s in job["steps"])
    person.put("/do/resume/iris")
    assert member(state(person), "iris")["state"] in ("provisional", "trusted")


def test_stop_everyone_in_the_middle_of_a_job(live):
    person = live[0]
    job_id = person.put("/do/job", json={"pages": 3}).json()["job"]
    wait(person, lambda s: any(x["status"] == "working" for x in job_in(s, job_id)["steps"]))
    assert all(r["proven"] for r in person.put("/do/stop/everyone").json().values())
    assert job_in(state(person), job_id)["status"] == "stopped"
    person.put("/do/resume/everyone")
    again = person.put("/do/job", json={"pages": 2}).json()["job"]
    assert job_in(wait(person, finished(again)), again)["status"] == "done"


def test_an_attack_from_the_dashboard(live):
    person = live[0]
    assert person.put("/do/attack/impersonation").status_code == 200
    s = wait(person, lambda s: not s["busy"])
    r = s["results"]["impersonation"]
    assert r["state"] == "suspended" and "Without signature checks" in r["off"] and s["log_intact"]
