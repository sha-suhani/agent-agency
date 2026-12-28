"""Commands. Run `python -m agency` to see them."""
import json
import sys

HELP = """Agent agency

  python -m agency serve            open the live dashboard (--port 8000, --no-browser)
  python -m agency demo             the whole story in the terminal: teamwork, attack, caught, replaced
  python -m agency attack NAME      run one attack with the defence on, then off
                                    NAME: impersonation, fake-reviews, bad-work, altered-amount, break-in, all
"""


def show(event):
    """Print the main events as they happen. Quiet ones stay in the log."""
    if not event["data"].get("quiet"):
        print(f"  {event['seq']:>4}  {event['story']}", flush=True)


def attack(names):
    from .attacks import ATTACKS
    from .town import FIRST_JOBS, LocalTown
    for name in names:
        on, off = ATTACKS[name]
        print(f"\n=== {name} ===\nSetting up: a few honest jobs first, so scores exist.")
        town = LocalTown(exams=False).open()
        for seed, pages, client in FIRST_JOBS:
            town.run_job(seed, pages, client)
        town.agency.ledger.on_add = show
        r = on(town)
        print(f"\n  Tried:       {r['tried']}\n  Response:    {r['response']}")
        print(f"  Reputation:  {r['agent']} {r['before']:.2f} -> {r['after']:.2f}, now {r['state']}")
        print(f"  Still open:  {r['gap']}")
        if off:
            print(f"  Defence off: {off()}")


def demo():
    from .attacks import bad_work
    from .town import CLIENTS, MAY, READ, WEAK, LocalTown, card
    say = lambda text: print(f"\n--- {text} ---", flush=True)
    town = LocalTown()
    town.agency.ledger.on_add = show
    say("1. Getting in: seven agents sit the entrance exam")
    town.open()
    say("2. Two weak applicants are turned away")
    town.join(WEAK, "bluffs")
    town.join(card("Pry", "Quick Cash", READ, "Opens every file", MAY[READ]), "nosy")
    say("3. Successful teamwork")
    town.run_job(1, 1, CLIENTS[1])
    town.run_job(2, 3)
    say("4. An agent turns bad, is caught, loses its score and is replaced")
    bad_work(town)
    print(f"\n  Event log intact: {town.agency.ledger.first_broken_row() is None}")


def main(args):
    command = args[0] if args else ""
    if command == "serve":
        from .server import serve
        serve(int(args[args.index("--port") + 1]) if "--port" in args else 8000, open_browser="--no-browser" not in args)
    elif command == "demo":
        demo()
    elif command == "attack" and len(args) > 1:
        from .attacks import ATTACKS
        if args[1] != "all" and args[1] not in ATTACKS:
            sys.exit(f"Unknown attack. Choose from: {', '.join(ATTACKS)}, all")
        attack(ATTACKS if args[1] == "all" else [args[1]])
    elif command == "agent":                    # started by the server, one program per agent
        from .town import run_agent
        run_agent(json.load(sys.stdin))
    else:
        print(HELP)


if __name__ == "__main__":
    main(sys.argv[1:])
