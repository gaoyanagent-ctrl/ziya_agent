"""Local administration only. The API mounts just the digest directory."""

import argparse
import base64
import hashlib
import os
import re
import secrets
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["issue", "list", "revoke"])
    parser.add_argument("name", nargs="?")
    args = parser.parse_args()
    root = Path(os.environ.get("SEARCH_HOME", Path.home() / ".config/agent-search"))
    auth = root / "auth"
    clients = root / "clients"
    os.umask(0o077)
    for folder in (auth, clients, root / "stats", root / "provider"):
        folder.mkdir(parents=True, exist_ok=True)
    encryption_key = root / "provider.key"
    if not encryption_key.exists() and not (root / "provider/config.json").exists():
        with encryption_key.open("xb") as stream:
            stream.write(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    if args.action == "list":
        print(*sorted(p.name for p in auth.iterdir() if p.is_file()), sep="\n")
        return
    name = args.name or ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name):
        parser.error("provide an agent name (letters, digits, - or _)")
    digest = auth / name
    key = clients / (name + ".token")
    if args.action == "revoke":
        digest.unlink(missing_ok=True)
        key.unlink(missing_ok=True)
        return
    if digest.exists() or key.exists():
        parser.error("name in use, revoke it first")
    token = name + "." + secrets.token_urlsafe(32)
    with key.open("x") as f:
        f.write(token + "\n")
    with digest.open("x") as f:
        f.write(hashlib.sha256(token.encode()).hexdigest())
    print(key)


if __name__ == "__main__":
    main()
