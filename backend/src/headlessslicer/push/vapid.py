"""VAPID key pair, generated once and persisted as ``$HS_DATA_DIR/vapid_private.pem`` (0600).

A file rather than the settings table: the key is a secret, the data dir is already the
persistence boundary (Docker volume), and 0600 keeps it from other local users, which the
SQLite file does not. The private key is never logged or returned by the API.
"""

import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid

KEY_FILE = "vapid_private.pem"


class VapidKeys:
    def __init__(self, vapid: Vapid) -> None:
        self.vapid = vapid

    @classmethod
    def load_or_create(cls, data_dir: Path) -> "VapidKeys":
        path = data_dir / KEY_FILE
        if not path.exists():
            data_dir.mkdir(parents=True, exist_ok=True)
            vapid = Vapid()
            vapid.generate_keys()
            pem = vapid.private_pem()
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
        return cls(Vapid.from_file(str(path)))

    @property
    def public_key(self) -> str:
        """Uncompressed P-256 point, base64url: the PWA's ``applicationServerKey``."""
        raw = self.vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def __repr__(self) -> str:
        return "VapidKeys(<redacted>)"
