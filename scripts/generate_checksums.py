#!/usr/bin/env python3
"""Create <file>.sha256 sidecars in the standard ``hash  filename`` format."""
import hashlib
import os
import sys


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(paths):
    for path in paths:
        checksum = sha256(path)
        output = path + ".sha256"
        with open(output, "w", encoding="utf-8") as handle:
            handle.write(f"{checksum}  {os.path.basename(path)}\n")
        print(f"{output}: {checksum}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: generate_checksums.py FILE [FILE ...]")
    main(sys.argv[1:])
