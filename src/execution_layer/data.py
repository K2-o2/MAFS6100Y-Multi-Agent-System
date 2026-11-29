"""Content-frozen US CSV inputs and strict, cutoff-bounded panels for C6."""

from __future__ import annotations

import bisect
import csv
import hashlib
import io
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from research_layer.contracts import Contract, EvidenceItem, EvidencePacket, Identifier
from research_layer.us_data import COLUMN_MAP, MEMBERSHIP_FILE, PRICE_DIR, SECURITY_FILE, SPY_FILE

from .contracts import ArtifactRef, DataCatalog, Sha256
from .protocol import canonical, digest

FIELDS = frozenset(COLUMN_MAP.values())
CLASSIFICATION_COLUMNS = {"sector": "gsector", "industry": "gind", "subindustry": "gsubind"}
CLASSIFICATIONS = frozenset(CLASSIFICATION_COLUMNS)
PROCESSING_FILE = ".imputation-policy.json"


class DataError(ValueError):
    pass


def classification_intervals(rows, cutoff):
    for row in rows:
        try:
            left = parse_date(row["indfrom"])
            right = parse_date(row["indthru"]) if row["indthru"].strip() else date.max
            if right < left:
                raise DataError("invalid classification interval")
            link_start, link_end = (row.get(name, "") or "" for name in ("linkdt", "linkenddt"))
            if link_start.strip():
                left = max(left, parse_date(link_start))
            if link_end.strip():
                right = min(right, parse_date(link_end))
            if left <= right and left <= cutoff:
                yield permno(row["permno"]), left, min(right, cutoff), row
        except (KeyError, TypeError, AttributeError) as exc:
            raise DataError("invalid classification interval") from exc


def classification_value(row, column):
    value = (row.get(column) or "").strip()
    return value if value and value.casefold() not in {"0", "nan", "n/a", "na", "none"} else None


def permno(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[sS]?[0-9]+", value):
        raise DataError("invalid PERMNO identifier")
    return "s" + str(int(value.lstrip("sS")))


def asset_key(value: str) -> int:
    return int(permno(value)[1:])


def parse_date(value: str) -> date:
    value = value.strip()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DataError("invalid input date") from exc


class InputFile(Contract):
    path: str
    sha256: Sha256
    size: int = Field(ge=0)


class ImputationPolicy(Contract):
    kind: Literal["user-authorized-causal-forward-fill-v1"]
    purpose: Literal["workflow_integration"]
    parent_snapshot_id: Identifier
    root_original_snapshot_id: Identifier
    cutoff: date
    fields: tuple[str, ...]
    holding_tail_sessions: int = Field(ge=0)
    filled_cells: dict[str, int]
    added_rows: int = Field(ge=0)
    unfilled_leading_cells: dict[str, int]
    patches_sha256: Sha256
    existing_nonmissing_unchanged: Literal[True] = True
    post_cutoff_unchanged: Literal[True] = True
    execution_on_imputed_prices: Literal[True] = True

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not set(self.fields) <= FIELDS or not self.fields:
            raise ValueError("unsupported forward-fill fields")
        if any(n < 0 for n in (*self.filled_cells.values(), *self.unfilled_leading_cells.values())):
            raise ValueError("negative imputation count")
        return self


class DataManifest(Contract):
    snapshot_id: Identifier
    source_kind: Literal["market", "synthetic"]
    research_as_of: date
    adjustment_status: Literal["unverified"] = "unverified"
    files: tuple[InputFile, ...]

    def identity(self):
        return self.model_dump(mode="json", exclude={"snapshot_id"})

    @model_validator(mode="after")
    def consistent(self) -> Self:
        names = [f.path for f in self.files]
        if names != sorted(set(names)):
            raise ValueError("manifest paths must be sorted and unique")
        if not {MEMBERSHIP_FILE, SPY_FILE} <= set(names):
            raise ValueError("manifest missing calendar or membership")
        for name in names:
            if name in {MEMBERSHIP_FILE, SPY_FILE, SECURITY_FILE, PROCESSING_FILE}:
                continue
            if not re.fullmatch(rf"{PRICE_DIR}/s[0-9]+\.csv", name):
                raise ValueError("unsafe input manifest path")
        if self.snapshot_id != "data-" + digest(self.identity()):
            raise ValueError("data snapshot identity mismatch")
        return self


@dataclass
class MarketPanel:
    dates: list[date]
    fields: dict[str, dict[str, list[float | None]]]
    membership: dict[date, frozenset[str]]
    classifications: dict[str, dict[str, list[str | None]]]
    manifest: DataManifest
    requested_start: date | None = None
    requested_end: date | None = None

    @property
    def assets(self) -> list[str]:
        return sorted(self.fields["close"], key=asset_key)


class CsvDataService:
    def __init__(self, root: Path, cache: Path):
        self.root = root.resolve(strict=True)
        self.cache = cache.resolve()
        self.cache.mkdir(parents=True, exist_ok=True)

    def _paths(self) -> list[str]:
        prices = sorted((self.root / PRICE_DIR).glob("s[0-9]*.csv"))
        if not prices:
            raise DataError("no price files in OHLCVolumeMktCap")
        ids = [permno(p.stem) for p in prices]
        if len(ids) != len(set(ids)):
            raise DataError("duplicate normalized price PERMNO")
        names = [p.relative_to(self.root).as_posix() for p in prices]
        for name in (MEMBERSHIP_FILE, SPY_FILE):
            if not (self.root / name).is_file():
                raise DataError("missing required calendar or membership input")
            names.append(name)
        if (self.root / SECURITY_FILE).is_file():
            names.append(SECURITY_FILE)
        if (self.root / PROCESSING_FILE).is_file():
            names.append(PROCESSING_FILE)
        return sorted(names)

    def _path(self, name: str) -> Path:
        path = self.root / name
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise DataError("input symlinks outside the dataset are not supported")
        return path

    def freeze(self, *, research_as_of: date, source_kind: str) -> DataManifest:
        entries = []
        for name in self._paths():
            path = self._path(name)
            before = path.stat()
            sha = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    sha.update(chunk)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise DataError("input changed during snapshot hashing")
            entries.append(InputFile(path=name, size=after.st_size, sha256=sha.hexdigest()))
        fields = {
            "schema_version": "0.1.0",
            "source_kind": source_kind,
            "research_as_of": research_as_of.isoformat(),
            "adjustment_status": "unverified",
            "files": [f.model_dump(mode="json") for f in entries],
        }
        manifest = DataManifest.model_validate({"snapshot_id": "data-" + digest(fields), **fields})
        path = self.cache / f"{manifest.snapshot_id}.json"
        try:
            with path.open("xb") as stream:
                stream.write(canonical(manifest))
        except FileExistsError as exc:
            if path.read_bytes() != canonical(manifest):
                raise DataError("snapshot cache identity conflict") from exc
        return manifest

    def manifest(self, snapshot_id: str) -> DataManifest:
        if not re.fullmatch(r"data-[0-9a-f]{64}", snapshot_id):
            raise DataError("C6 requires a content-hashed data snapshot")
        try:
            manifest = DataManifest.model_validate_json(
                (self.cache / f"{snapshot_id}.json").read_bytes()
            )
        except FileNotFoundError as exc:
            raise DataError(
                "snapshot manifest missing; import or create it before execution"
            ) from exc
        except ValidationError as exc:
            raise DataError("invalid or corrupted snapshot manifest") from exc
        if manifest.snapshot_id != snapshot_id:
            raise DataError("snapshot cache identity mismatch")
        return manifest

    def _read(self, entry: InputFile) -> str:
        try:
            data = self._path(entry.path).read_bytes()
        except OSError as exc:
            raise DataError("registered input is unavailable") from exc
        if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
            raise DataError("input content differs from frozen snapshot")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DataError("input is not UTF-8 CSV") from exc

    def _rows(self, entry: InputFile, required: set[str]):
        reader = csv.DictReader(io.StringIO(self._read(entry)))
        if not required <= set(reader.fieldnames or []):
            raise DataError(f"input schema mismatch: {entry.path}")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise DataError("duplicate CSV column names")
        return reader

    def _classification_availability(self, manifest):
        entry = next((f for f in manifest.files if f.path == SECURITY_FILE), None)
        if entry is None:
            return (), ()
        # Always verify identity, including when these optional fields will not be used.
        reader = csv.DictReader(io.StringIO(self._read(entry)))
        header = reader.fieldnames or []
        if not {"permno", "indfrom", "indthru"} <= set(header) or len(header) != len(set(header)):
            return (), (
                "Optional classification columns are invalid; industry/sector unavailable.",
            )
        intervals = {name: {} for name in CLASSIFICATIONS}
        try:
            for asset, left, right, row in classification_intervals(
                reader, manifest.research_as_of
            ):
                for name, column in CLASSIFICATION_COLUMNS.items():
                    value = classification_value(row, column)
                    if value is not None:
                        intervals[name].setdefault(asset, []).append((left, right, value))
        except DataError:
            return (), ("Optional classification intervals are invalid.",)
        available, warnings = [], []
        for name, assets in sorted(intervals.items()):
            conflicts = 0
            for rows in assets.values():
                active = []
                for left, right, value in sorted(rows):
                    active = [(end, code) for end, code in active if end >= left]
                    conflicts += sum(code != value for _, code in active)
                    active.append((right, value))
            if not assets:
                warnings.append(
                    f"Optional {name} unavailable: no labels through the research cutoff."
                )
            elif conflicts:
                warnings.append(
                    f"Optional {name} unavailable: {conflicts} conflicting interval pairs "
                    f"through {manifest.research_as_of}; source file retained, labels not inferred."
                )
            else:
                available.append(name)
        return tuple(available), tuple(warnings)

    def catalog(self, snapshot_id: str) -> DataCatalog:
        manifest = self.manifest(snapshot_id)
        raw = canonical(manifest)
        fields = sorted(FIELDS)
        classifications, classification_warnings = self._classification_availability(manifest)
        processing = self.processing_policy(snapshot_id)
        fields += sorted(classifications)
        return DataCatalog(
            snapshot_id=snapshot_id,
            available_fields=tuple(fields),
            manifest=ArtifactRef(
                uri=f"snapshots/{snapshot_id}.json",
                sha256=hashlib.sha256(raw).hexdigest(),
                media_type="application/json",
            ),
            adjustment_status="unverified",
            limitations=(
                "Adjusted price conventions and corporate actions are unverified.",
                "Membership end dates are inclusive; source availability is unverified.",
                "No borrow availability, delisting-return or execution-capacity audit.",
                "Industry/sector classifications, if supplied, remain provisional.",
                f"Caller-declared source kind: {manifest.source_kind}; not authenticated.",
            )
            + classification_warnings
            + (
                ("Input processing: user-authorized causal forward fill for workflow integration.",)
                if processing is not None
                else ()
            ),
        )

    def processing_policy(self, snapshot_id: str) -> ImputationPolicy | None:
        manifest = self.manifest(snapshot_id)
        entry = next((f for f in manifest.files if f.path == PROCESSING_FILE), None)
        if entry is None:
            return None
        try:
            policy = ImputationPolicy.model_validate_json(self._read(entry))
        except ValidationError as exc:
            raise DataError("invalid imputation processing policy") from exc
        if manifest.research_as_of > policy.cutoff:
            raise DataError("research cutoff exceeds processed data coverage")
        return policy

    def evidence(self, snapshot_id: str, research_as_of: date) -> EvidencePacket:
        manifest = self.manifest(snapshot_id)
        if research_as_of != manifest.research_as_of:
            raise DataError("evidence cutoff differs from snapshot cutoff")
        catalog = self.catalog(snapshot_id)
        return EvidencePacket(
            snapshot_id=snapshot_id,
            available_fields=catalog.available_fields,
            items=(
                EvidenceItem(
                    evidence_id="c6-input-manifest",
                    source="content-hashed local input manifest",
                    summary=(
                        f"{len(manifest.files)} input files frozen; "
                        f"source kind {manifest.source_kind}."
                    ),
                    available_at=research_as_of,
                    kind="metadata",
                ),
            ),
            limitations=catalog.limitations,
        )

    def load_panel(
        self,
        snapshot_id: str,
        start: date,
        end: date,
        *,
        warmup: int,
        classification_fields: tuple[str, ...] | None = None,
    ) -> MarketPanel:
        requested_classifications = (
            CLASSIFICATIONS if classification_fields is None else frozenset(classification_fields)
        )
        if not requested_classifications <= CLASSIFICATIONS:
            raise DataError("unknown classification field")
        manifest = self.manifest(snapshot_id)
        if end > manifest.research_as_of or start > end or warmup < 0:
            raise DataError("panel request violates snapshot cutoff or date bounds")
        if self._paths() != [f.path for f in manifest.files]:
            raise DataError("input file set differs from frozen snapshot")
        entries = {f.path: f for f in manifest.files}
        calendar = []
        covers_end = False
        for row in self._rows(entries[SPY_FILE], {"DlyCalDt"}):
            day = parse_date(row["DlyCalDt"])
            if day >= end:
                covers_end = True
            if day <= end:
                if calendar and day <= calendar[-1]:
                    raise DataError("trading calendar is not strictly increasing")
                calendar.append(day)
        if not covers_end:
            raise DataError("trading calendar does not cover the requested sample endpoint")
        begin = max(0, bisect.bisect_left(calendar, start) - warmup)
        dates = calendar[begin:]
        if not dates or not any(start <= day <= end for day in dates):
            raise DataError("requested sample contains no trading dates")
        intervals = []
        for row in self._rows(entries[MEMBERSHIP_FILE], {"permno", "start_date", "end_date"}):
            asset = permno(row["permno"])
            left = parse_date(row["start_date"])
            right = parse_date(row["end_date"]) if row["end_date"].strip() else None
            if right is not None and right < left:
                raise DataError("membership interval ends before it starts")
            intervals.append((asset, left, right))
        membership = {
            day: frozenset(
                a for a, left, right in intervals if left <= day and (right is None or day <= right)
            )
            for day in dates
        }
        assets = set().union(*membership.values())
        fields = {name: {a: [None] * len(dates) for a in assets} for name in FIELDS}
        positions = {day: i for i, day in enumerate(dates)}
        for entry in manifest.files:
            if not entry.path.startswith(PRICE_DIR + "/"):
                continue
            asset = permno(Path(entry.path).stem)
            # Every price file is content-verified, including currently inactive assets.
            rows = self._rows(entry, {"DATE", *COLUMN_MAP})
            if asset not in assets:
                continue
            seen = set()
            previous = None
            for row in rows:
                day = parse_date(row["DATE"])
                if day not in positions:
                    continue
                if day in seen or (previous is not None and day < previous):
                    raise DataError("duplicate or unordered price observations")
                seen.add(day)
                previous = day
                values = {}
                for column, name in COLUMN_MAP.items():
                    raw = (row[column] or "").strip()
                    try:
                        value = float(raw) if raw else None
                    except ValueError as exc:
                        raise DataError("non-numeric price-panel observation") from exc
                    if value is not None:
                        if (
                            not math.isfinite(value)
                            or value < 0
                            or (name in {"open", "high", "low", "close"} and value == 0)
                        ):
                            raise DataError("invalid or non-finite price-panel observation")
                    values[name] = value
                    fields[name][asset][positions[day]] = value
                high, low = values["high"], values["low"]
                if high is not None and low is not None and high < low:
                    raise DataError("high is below low")
        classifications = {
            name: {a: [None] * len(dates) for a in assets} for name in requested_classifications
        }
        if SECURITY_FILE in entries and not requested_classifications:
            self._read(entries[SECURITY_FILE])
        if SECURITY_FILE in entries and requested_classifications:
            rows = self._rows(entries[SECURITY_FILE], {"permno", "indfrom", "indthru"})
            for asset, left, right, row in classification_intervals(rows, end):
                if asset not in assets:
                    continue
                start_idx = bisect.bisect_left(dates, left)
                end_idx = bisect.bisect_right(dates, right)
                for name in requested_classifications:
                    value = classification_value(row, CLASSIFICATION_COLUMNS[name])
                    if value is None:
                        continue
                    series = classifications[name][asset]
                    if any(old is not None and old != value for old in series[start_idx:end_idx]):
                        raise DataError("conflicting classification intervals")
                    series[start_idx:end_idx] = [value] * (end_idx - start_idx)
        return MarketPanel(dates, fields, membership, classifications, manifest, start, end)

    def panel(
        self, snapshot_id: str, start: date, end: date, fields: tuple[str, ...]
    ) -> ArtifactRef:
        if not set(fields) <= FIELDS:
            raise DataError("panel export supports numeric fields only")
        panel = self.load_panel(snapshot_id, start, end, warmup=0, classification_fields=())
        data = canonical(
            {
                "snapshot_id": snapshot_id,
                "dates": [d.isoformat() for d in panel.dates],
                "fields": {name: panel.fields[name] for name in fields},
                "membership": {
                    d.isoformat(): sorted(v, key=asset_key) for d, v in panel.membership.items()
                },
            }
        )
        sha = hashlib.sha256(data).hexdigest()
        path = self.cache / f"panel-{sha}.json"
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError as exc:
            if path.read_bytes() != data:
                raise DataError("panel cache content conflict") from exc
        return ArtifactRef(
            uri=f"panels/panel-{sha}.json", sha256=sha, media_type="application/json"
        )
