"""Files. Everything on disk is encrypted, and only the server's memory holds the key."""
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from nacl.secret import SecretBox
from nacl.utils import random

from .vocab import digest


@dataclass
class File:
    id: str
    kind: str                     # original, reading, clean, report, bait
    label: str
    hash: str
    made_by: str = "client"
    made_from: list[str] = field(default_factory=list)
    status: str = "ok"            # ok, unverified, replaced


class Store:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._box = SecretBox(random(SecretBox.KEY_SIZE))
        self.files: dict[str, File] = {}

    def put(self, data: bytes, kind: str, label: str, made_by="client", made_from=()) -> File:
        item = File(f"{kind}-{uuid.uuid4().hex[:8]}", kind, label, digest(data), made_by, list(made_from))
        (self.folder / item.id).write_bytes(self._box.encrypt(data))
        self.files[item.id] = item
        return item

    def read(self, file_id: str) -> bytes:
        """Server only. Agents must go through the gate."""
        return self._box.decrypt((self.folder / file_id).read_bytes())

    def made_from(self, file_id: str) -> list[File]:
        """Everything built from this file, nearest first."""
        found, queue = [], [file_id]
        while queue:
            current = queue.pop(0)
            for item in self.files.values():
                if current in item.made_from and item not in found:
                    found.append(item)
                    queue.append(item.id)
        return found
