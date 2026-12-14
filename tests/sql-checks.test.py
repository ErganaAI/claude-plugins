#!/usr/bin/env python3
"""The SQL language of the rule packs' pattern checks: rules served as data, run by pack-checks.py with
pack-checks/sql-engine.mjs and the PostgreSQL parser it loads (pack-checks/vendor/libpg-query.*), with a real `node`:

    python3 tests/sql-checks.test.py
"""
import hashlib
import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks", "vendor")
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, str(detail)[:900]))
        failed.append(name)


# -- vendored parser pinned: the files of libpg-query 18.3.0's published tarball (vendor/README.md) -----------------
PINNED = {"libpg-query.cjs": "51a907f7a5e76317cdb7b0fe4bbe5352d93e0f9239804847bce864266ff1bf78",
          "libpg-query.wasm": "a25bef317620a7862466edf1fad148bb03b7e1514ff2eedd5032fc591ded4bc0"}
for name, digest in PINNED.items():
    with open(os.path.join(VENDOR, name), "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    check("vendored parser pinned: " + name, got == digest, got)

print("%d failed" % len(failed) if failed else "all ok")
sys.exit(1 if failed else 0)
