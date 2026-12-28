"""Who is speaking? Keys, owner grants and signed messages (Ed25519)."""
import time
import uuid

from nacl.encoding import HexEncoder
from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

from .vocab import Refused, canonical

MAX_AGE = 60  # seconds a signed message stays valid


class Key:
    """A secret signing key. Agents keep their own; the server never sees it."""

    def __init__(self, secret_hex: str | None = None):
        self._key = SigningKey(secret_hex, HexEncoder) if secret_hex else SigningKey.generate()
        self.public = self._key.verify_key.encode(HexEncoder).decode()

    def secret_hex(self) -> str:
        return self._key.encode(HexEncoder).decode()

    def sign(self, value) -> str:
        return self._key.sign(canonical(value)).signature.hex()


def is_signed_by(public: str, value, signature: str) -> bool:
    try:
        VerifyKey(public, HexEncoder).verify(canonical(value), bytes.fromhex(signature))
        return True
    except (BadSignatureError, ValueError, TypeError):
        return False


def seal(key: Key, sender: str, kind: str, body: dict) -> dict:
    """Build a signed message. The signature covers every field."""
    message = {"sender": sender, "kind": kind, "body": body,
               "time": time.time(), "nonce": uuid.uuid4().hex}
    return {**message, "signature": key.sign(message)}


class MessageCheck:
    """Refuses messages that are altered, old, repeated or signed by the wrong key."""

    def __init__(self):
        self._seen: dict[str, float] = {}

    def verify(self, envelope: dict, public: str):
        message = {k: v for k, v in envelope.items() if k != "signature"}
        if not is_signed_by(public, message, envelope.get("signature", "")):
            raise Refused("signature", "the signature does not match the registered key")
        now = time.time()
        if abs(now - float(envelope["time"])) > MAX_AGE:
            raise Refused("expired", "the message is too old")
        self._seen = {n: t for n, t in self._seen.items() if now - t <= 2 * MAX_AGE}
        if envelope["nonce"] in self._seen:
            raise Refused("replay", "this exact message was already used")
        self._seen[envelope["nonce"]] = now


def same_look(name: str) -> str:
    """Fold look-alike letters, so 'lris' and 'Iris' count as the same name."""
    return name.lower().translate(str.maketrans({"l": "i", "1": "i", "|": "i", "0": "o", "5": "s"})).strip()
