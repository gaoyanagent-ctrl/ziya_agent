"""Provision local credentials. Prints paths only, never the password."""

import argparse
import base64
import hashlib
import os
import secrets
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    base = Path.home() / ".config"
    admin = base / "agent-admin"
    search = base / "agent-search"
    for folder in (admin, search / "provider", search / "stats", base / "agent-sandbox" / "stats"):
        folder.mkdir(parents=True, exist_ok=True)
    key = search / "provider.key"
    if not key.exists():
        if (search / "provider/config.json").exists():
            raise SystemExit("Missing encryption key. Restore provider.key first.")
        with key.open("xb") as f:
            f.write(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    if args.reset or not (admin / "verifier").exists():
        password = secrets.token_urlsafe(24)
        salt = os.urandom(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
        for name, value in [
            ("password", password + "\n"),
            ("verifier", salt.hex() + ":" + digest.hex()),
        ]:
            tmp = admin / ("." + name)
            tmp.write_text(value)
            tmp.replace(admin / name)
    print("admin", admin / "password")
