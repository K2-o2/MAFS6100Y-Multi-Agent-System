"""Validate study evidence without extracting paths, then idempotently import its memory."""

import hashlib
import json
import stat
import zipfile
from pathlib import PurePosixPath

from .memory import Memory


def import_evidence(archive_path, memory_root):
    with zipfile.ZipFile(archive_path) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)) or len(names) > 10000:
            raise ValueError("duplicate or excessive archive members")
        if sum(i.file_size for i in infos) > 8 * 1024**3:
            raise ValueError("evidence archive exceeds size limit")
        for i in infos:
            p = PurePosixPath(i.filename)
            if (
                p.is_absolute()
                or ".." in p.parts
                or "\\" in i.filename
                or ":" in i.filename
                or i.is_dir()
                or stat.S_ISLNK(i.external_attr >> 16)
                or i.flag_bits & 1
                or i.file_size > 128 * 1024**2
            ):
                raise ValueError("unsafe or excessive evidence member")
        if "manifest.json" not in names or "memory-records.json" not in names:
            raise ValueError("study manifest or memory records missing")
        manifest = json.loads(z.read("manifest.json"))
        if set(names) != set(manifest) | {"manifest.json"}:
            raise ValueError("evidence manifest member mismatch")
        for name, expected in manifest.items():
            h = hashlib.sha256()
            with z.open(name) as stream:
                for chunk in iter(lambda: stream.read(1048576), b""):
                    h.update(chunk)
            if h.hexdigest() != expected:
                raise ValueError("evidence hash mismatch")
        rows = json.loads(z.read("memory-records.json"))
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("invalid research memory records")
    memory = Memory(memory_root)
    before = len(memory.records())
    for row in rows:
        memory.append(row)
    return {
        "records_imported": len(memory.records()) - before,
        "total_records": len(memory.records()),
    }
