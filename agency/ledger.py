"""The event log. Rows can only be added, and each row carries the hash of the row before it."""
import json
import sqlite3
import threading
import time

from .vocab import digest

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  seq INTEGER PRIMARY KEY, time REAL, kind TEXT, actor TEXT, story TEXT, data TEXT, prev TEXT, hash TEXT);
CREATE TRIGGER IF NOT EXISTS no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'the log cannot be edited'); END;
CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'the log cannot be deleted'); END;
"""


class Ledger:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._events: list[dict] = []
        self._last = "start"
        self.on_add = None              # optional: called with each new event

    def add(self, kind: str, actor: str, story: str, **data) -> dict:
        """Write one event. `story` is the plain sentence people read."""
        with self._lock:
            event = {"seq": len(self._events) + 1, "time": round(time.time(), 3), "kind": kind,
                     "actor": actor, "story": story, "data": data, "prev": self._last}
            event["hash"] = digest(event)
            self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
                            (event["seq"], event["time"], kind, actor, story,
                             json.dumps(data), event["prev"], event["hash"]))
            self.db.commit()
            self._events.append(event)
            self._last = event["hash"]
        if self.on_add:
            self.on_add(event)
        return event

    def since(self, seq: int = 0) -> list[dict]:
        return self._events[seq:]

    def of(self, *kinds: str) -> list[dict]:
        return [e for e in self._events if e["kind"] in kinds]

    def first_broken_row(self) -> int | None:
        """Re-read the file and check every link. None means the log is intact."""
        prev = "start"
        for seq, when, kind, actor, story, data, link, stored in self.db.execute("SELECT * FROM events ORDER BY seq"):
            event = {"seq": seq, "time": when, "kind": kind, "actor": actor,
                     "story": story, "data": json.loads(data), "prev": link}
            if link != prev or digest(event) != stored:
                return seq
            prev = stored
        return None if prev == self._last else -1
