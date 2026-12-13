"""Process-local persistence for the standalone discovery campaign runner."""

import hashlib
import json
import re
import zipfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .discovery import evaluation, study

DIGESTS = "candidate-signal-digests.json"
CANDIDATE = re.compile(r"b\d+-c\d+-r\d+")


def array_digest(values):
    values = np.ascontiguousarray(values)
    result = hashlib.sha256(str((values.shape, values.dtype.str)).encode())
    result.update(memoryview(values).cast("B"))
    return result.hexdigest()


def retain_ledger(identity, phase, filename):
    return phase == "validation" and filename == "ic.json" and bool(CANDIDATE.fullmatch(identity))


class FactorStorage:
    """Apply only to a new, exclusively owned campaign output. Keep research inputs unchanged."""

    def __init__(self, output):
        self.root = Path(output).resolve()
        self.signals = {}

    @contextmanager
    def recording(self):
        if self.root.exists():
            raise FileExistsError(self.root)
        original_ledger, original_study = evaluation.write_json, study.write_json
        ledgers = self.root / "execution" / "ledgers"

        def ledger_writer(path, body):
            absolute = Path(path).resolve()
            if absolute.parent.parent.parent == ledgers:
                identity, phase, name = absolute.relative_to(ledgers).parts
                if name in {"ic.json", "trades.json", "daily.json"} and not retain_ledger(
                    identity, phase, name
                ):
                    return
            original_ledger(path, body)

        def study_writer(path, body):
            original_study(path, body)
            path = Path(path).resolve()
            if path.parent != self.root / "results" or not CANDIDATE.fullmatch(path.stem):
                return
            if body.get("signal_file") != path.stem + ".npy":
                return
            signal = self.root / body["signal_file"]
            if signal.is_symlink() or signal.resolve().parent != self.root:
                raise ValueError("Expected a campaign-owned signal")
            self.signals[path.stem] = array_digest(
                np.load(signal, mmap_mode="r", allow_pickle=False)
            )
            original_study(self.root / DIGESTS, self.signals)
            # Only eligible rows can reach batch selection or become a reference in later batches.
            if body["status"] != "eligible":
                signal.unlink()

        evaluation.write_json, study.write_json = ledger_writer, study_writer
        try:
            yield
        finally:
            evaluation.write_json, study.write_json = original_ledger, original_study

    def finish(self):
        """Release remaining selection caches only after a verifiable checkpoint exists."""
        archive = self.root / "research-evidence.zip"
        if not self.signals or not archive.exists():
            return
        with zipfile.ZipFile(archive) as z:
            body = z.read(DIGESTS)
            if (
                hashlib.sha256(body).hexdigest() != json.loads(z.read("manifest.json")).get(DIGESTS)
                or json.loads(body) != self.signals
            ):
                raise ValueError("Archived signal digests differ from the campaign")
        for key, expected in self.signals.items():
            path = self.root / (key + ".npy")
            if path.exists() and not path.is_symlink() and path.resolve().parent == self.root:
                if array_digest(np.load(path, mmap_mode="r", allow_pickle=False)) != expected:
                    raise ValueError("Candidate signal changed after measurement")
                try:
                    path.unlink()
                except PermissionError:
                    # A stopped study's traceback can still hold a selected mmap on Windows.
                    # The verified file is safe to leave in place for recovery.
                    continue
