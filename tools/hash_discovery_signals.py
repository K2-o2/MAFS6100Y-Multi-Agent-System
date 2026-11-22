"""Record immutable candidate-signal file identities without copying market data."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("study", type=Path)
    args = parser.parse_args()
    state = json.loads(args.study.joinpath("study.json").read_bytes())
    if state["status"] != "development_complete":
        raise ValueError("freeze the candidate list before recording final signal identities")
    rows = {}
    for path in sorted(args.study.glob("*.npy")):
        values = np.load(path, mmap_mode="r", allow_pickle=False)
        with path.open("rb") as stream:
            sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        rows[path.name] = {
            "sha256": sha256,
            "bytes": path.stat().st_size,
            "shape": list(values.shape),
            "dtype": str(values.dtype),
        }
    target = args.study / "candidate-signal-hashes.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(rows, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(json.dumps({"path": str(target), "signals": len(rows)}))


if __name__ == "__main__":
    main()
