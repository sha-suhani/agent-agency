"""The web server. Agents may use /challenge, /register and /gate. Everything else is for the person
holding the link printed at start-up, so an agent cannot press Stop or read the dashboard."""
import asyncio
import base64
import json
import random
import secrets
import threading
import time
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse

from . import vocab
from .attacks import ATTACKS
from .town import CLIENTS, FIRST_JOBS, LiveTown
from .vocab import Refused

WEB = Path(__file__).parent.parent / "web"
AUDIT_WAIT = 3        # seconds between releasing a report and auditing it


def create_app(town: LiveTown, person_key: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    agency = town.agency
    app.state.busy, app.state.results = "Opening the network", {}

    # ---- agents ----
    @app.post("/{path}")
    def agent_door(path: str, body: dict = Body(...)):
        if path not in ("challenge", "register", "gate"):
            raise HTTPException(404)
        return agency.receive(path, body)

    # ---- the person ----
    def person(request: Request):
        if not secrets.compare_digest(request.cookies.get("person", ""), person_key):
            raise HTTPException(403, "Open the link printed in the terminal.")

    only_person = [Depends(person)]

    @app.get("/")
    def page(request: Request, key: str = ""):
        if key and secrets.compare_digest(key, person_key):
            answer = RedirectResponse("/")
            answer.set_cookie("person", person_key, httponly=True, samesite="strict")
            return answer
        person(request)
        return FileResponse(WEB / "index.html")

    @app.get("/{name}.{kind}", dependencies=only_person)
    def page_part(name: str, kind: str):
        if f"{name}.{kind}" not in ("app.js", "style.css", "pixel.woff2", "mono.woff2"):
            raise HTTPException(404)
        return FileResponse(WEB / f"{name}.{kind}")

    @app.get("/view/state", dependencies=only_person)
    def state():
        with agency.lock:
            return {"members": [_member(agency, m) for m in agency.net.members.values() if m.role == "agent"],
                    "jobs": [_job(agency, j) for j in list(agency.board.jobs.values()) if not agency.board.is_direct(j)][-8:],
                    "links": [[l.a, l.b] for l in agency.net.links.values() if l.state == "active"],
                    "busy": app.state.busy, "results": app.state.results, "clients": CLIENTS,
                    "log_intact": agency.ledger.first_broken_row() is None, "last": len(agency.ledger.since())}

    @app.get("/view/events", dependencies=only_person)
    async def events(request: Request, after: int = 0):
        last = int(request.headers.get("last-event-id", after))

        async def stream():
            seen = last
            while not await request.is_disconnected():
                for e in agency.ledger.since(seen):
                    seen = e["seq"]
                    yield f"id: {seen}\ndata: {json.dumps(e)}\n\n"
                await asyncio.sleep(0.15)
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.get("/view/picture/{job_id}/{page}/{which}", dependencies=only_person)
    def picture(job_id: str, page: int, which: str):
        """People may compare an original with its safe copy. Agents never reach this address."""
        job = _find(agency, job_id)
        if which == "original":
            data = agency.store.read(job.files[page])
        else:
            clean = json.loads(agency.store.read(_result(job, "privacy.redact")))
            data = base64.b64decode(clean["images"][job.files[page]])
        return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/view/report/{job_id}", dependencies=only_person)
    def report(job_id: str):
        job = _find(agency, job_id)
        item = agency.store.files[_result(job, "report.build")]
        if item.status != "ok":
            raise HTTPException(409, "This report is on hold.")
        sheet = base64.b64decode(json.loads(agency.store.read(item.id))["sheet"])
        return Response(sheet, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename={job_id}-costs.xlsx"})

    @app.put("/do/job", dependencies=only_person)
    def new_job(body: dict = Body(...)):
        pages, client = int(body.get("pages", 3)), body.get("client", CLIENTS[0])
        if not 1 <= pages <= 6 or client not in CLIENTS:
            raise HTTPException(400, "Choose 1 to 6 bills and a listed customer.")
        return {"job": town.post(random.randrange(10**6), pages, client).id}

    @app.put("/do/stop/{agent_id}", dependencies=only_person)
    def stop(agent_id: str):
        ids = [m.id for m in agency.net.members.values() if m.role == "agent" and m.state in vocab.WORKING_STATES] \
            if agent_id == "everyone" else [agent_id]
        try:
            return {i: town.stop(i) for i in ids}
        except Refused as no:
            raise HTTPException(400, no.reason)

    @app.put("/do/resume/{agent_id}", dependencies=only_person)
    def resume(agent_id: str):
        ids = [m.id for m in agency.net.members.values() if m.state == vocab.STOPPED] if agent_id == "everyone" else [agent_id]
        try:
            for i in ids:
                town.resume(i)
        except Refused as no:
            raise HTTPException(400, no.reason)
        return {"back": ids}

    @app.put("/do/attack/{name}", dependencies=only_person)
    def attack(name: str):
        if name not in ATTACKS:
            raise HTTPException(404)
        if app.state.busy:
            raise HTTPException(409, "Something is already running.")
        app.state.busy = name
        threading.Thread(target=_run_attack, args=(app, town, name), daemon=True).start()
        return {"started": name}

    return app


def _run_attack(app, town, name):
    """Run it live, then repeat it in a separate copy with the defence off."""
    on, off = ATTACKS[name]
    try:
        app.state.results[name] = on(town)
        if off:
            app.state.results[name]["off"] = off()
            town.agency.ledger.add("attack.off", "attack", app.state.results[name]["off"], attack=name)
    except Exception as error:                      # show the failure on the dashboard, never hide it
        town.agency.ledger.add("attack.error", "attack", f"The attack could not run. {error}", attack=name)
    finally:
        app.state.busy = ""


def _find(agency, job_id):
    if job_id not in agency.board.jobs:
        raise HTTPException(404)
    return agency.board.jobs[job_id]


def _result(job, skill):
    if skill not in job.results:
        raise HTTPException(404, "Not ready yet.")
    return job.results[skill]


def _member(agency, m) -> dict:
    s = agency.net.score(m)
    return {"id": m.id, "name": m.name, "owner": m.owner, "skill": m.skill, "about": m.about, "may": m.may,
            "limits": m.limits, "listed": m.listed, "state": m.state, "why": m.why_state, "tested": m.tested,
            "score": s.shown, "checked": s.checked, "good": s.good, "bad": s.bad}


def _job(agency, j) -> dict:
    steps = [{"skill": s.skill, "worker": s.worker, "status": s.status}
             for s in agency.board.steps.values() if s.job == j.id]
    report = j.results.get("report.build")
    item = agency.store.files.get(report)
    return {"id": j.id, "title": j.title, "client": j.client, "status": j.status, "lead": j.lead, "note": j.note,
            "pages": len(j.files), "steps": steps, "audited": j.audited, "has_clean": "privacy.redact" in j.results,
            "report": bool(item and item.status == "ok"), "on_hold": bool(item and item.status == "unverified"),
            "summary": json.loads(agency.store.read(report))["summary"] if item and item.status == "ok" else ""}


def serve(port: int = 8000, folder: str | None = None, open_browser: bool = True):
    import uvicorn
    folder = folder or f"data/run-{time.strftime('%Y%m%d-%H%M%S')}"
    town = LiveTown(folder, f"http://127.0.0.1:{port}")
    key = secrets.token_urlsafe(16)
    app = create_app(town, key)
    link = f"http://127.0.0.1:{port}/?key={key}"

    def background():
        while True:
            town.agency.audit_finished(AUDIT_WAIT)
            with town.agency.lock:
                town.agency.board.tick()
            town.step_outsiders()
            time.sleep(0.4)

    def opening():
        time.sleep(1)
        print(f"\n  Dashboard: {link}\n", flush=True)
        if open_browser:
            import webbrowser
            webbrowser.open(link)
        town.open()
        for seed, pages, client in FIRST_JOBS:
            town.run_job(seed, pages, client)
        app.state.busy = ""

    threading.Thread(target=opening, daemon=True).start()
    threading.Thread(target=background, daemon=True).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=1)
    finally:
        town.close()
