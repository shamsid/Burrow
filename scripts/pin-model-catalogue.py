#!/usr/bin/env python3
"""Pin engine/src/burrow_engine/catalogue.json to Hugging Face commits.

For each model format it reads the repo's current commit and file list from
the Hugging Face API, checks every file's size and hash against the catalogue,
and writes the commit into "revision". Run it where huggingface.co is
reachable; it changes nothing when a file differs, and says which.

    python3 scripts/pin-model-catalogue.py          # check and pin
    python3 scripts/pin-model-catalogue.py --check  # check only
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[1] / "engine/src/burrow_engine/catalogue.json"
API = "https://huggingface.co/api/models"


def get(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "burrow-pin"})) as r:
        return json.load(r)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="check only, don't write")
    args = parser.parse_args()
    data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    problems = []
    for model in data["models"]:
        for fmt, spec in model["formats"].items():
            commit = get(f"{API}/{spec['repo']}/revision/main")["sha"]
            tree = {e["path"]: e for e in get(f"{API}/{spec['repo']}/tree/{commit}") if e["type"] == "file"}
            for f in spec["files"]:
                entry = tree.get(f["name"])
                where = f"{model['id']} {fmt} {f['name']}"
                if entry is None:
                    problems.append(f"{where}: not in {spec['repo']}")
                    continue
                lfs = entry.get("lfs") or {}
                size = lfs.get("size", entry["size"])
                if size != f["size"]:
                    problems.append(f"{where}: size {size}, catalogue says {f['size']}")
                if f.get("sha256") and lfs.get("oid") != f["sha256"]:
                    problems.append(f"{where}: sha256 {lfs.get('oid')}, catalogue says {f['sha256']}")
                if f.get("git_sha1") and entry["oid"] != f["git_sha1"]:
                    problems.append(f"{where}: blob {entry['oid']}, catalogue says {f['git_sha1']}")
            print(f"{model['id']} {fmt}: {spec['repo']} @ {commit}")
            spec["revision"] = commit
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    if not args.check:
        CATALOGUE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Pinned {CATALOGUE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
