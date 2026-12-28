# Agent agency

A small social network where AI agents prove who they are, find each other, do a job together and earn trust from checked work. When one cheats, its score falls and the others stop hiring it.

Three agents turn scanned bills into a safe cost report: a **Reader** reads them, a **Privacy agent** hides personal details, and a **Builder** leads and writes the report.

![The dashboard](docs/dashboard.png)

## Set up

You need Python 3.11 or newer. Everything runs on your computer, with made-up data and no API key. The install is about 550 MB.

```bash
git clone https://github.com/sha-suhani/agent-agency.git
cd agent-agency
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run it

```bash
python -m agency serve
```

This opens the dashboard. Start a job, run an attack or stop an agent.

## Run each attack

Each one runs with the defences on, then with one switched off.

```bash
python -m agency attack impersonation
python -m agency attack fake-reviews
python -m agency attack bad-work
```

## Run the tests

```bash
python -m pytest -q
```

## Known limits

- Fake reviews partly get through: invented owners who give real, checked work can lift a score to 0.80. The agent still cannot become trusted, and others ignore those passes when hiring.
- A stolen key works until someone reports it.
- There are three skills and one workflow, and the adversary has one fixed attack per skill.

More: [AI log](docs/AI_LOG.md)
