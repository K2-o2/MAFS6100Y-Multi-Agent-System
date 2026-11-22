"""Audited, conservative public-source price patches in a separate dataset version."""

from __future__ import annotations

import argparse
import bisect
import csv
import io
import json
import math
import shutil
import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from research_layer.us_data import MAPPING_FILE, PRICE_DIR

from .data import CsvDataService, parse_date, permno
from .protocol import canonical, digest
from .repair_request import file_hash, write_csv

POLICY_V1 = {
    "version": "yahoo-cross-source-v1",
    "min_overlap_dates": 20,
    "min_complete_open_anchors": 20,
    "min_return_correlation": 0.995,
    "min_complete_bar_agreement_fraction": 0.90,
    "complete_bar_agreement_tolerance": 0.0025,
    "max_median_complete_bar_error": 0.0001,
    "max_target_hlc_ratio_error": 0.001,
    "max_gap_anchor_calendar_days": 7,
    "max_gap_anchor_scale_difference": 0.0001,
    "max_volume_anchor_scale_difference": 0.0001,
    "holdout_evaluated": False,
}
POLICY = {
    **POLICY_V1,
    "version": "yahoo-cross-source-v2",
    "open_anchor_gates_enforced": False,
    "min_hlc_agreement_fraction": 0.90,
    "max_median_hlc_error": 0.0001,
    "max_median_adjusted_return_difference": 0.0001,
    "max_p90_adjusted_return_difference": 0.001,
    "source_adjustment_factor_outlier_tolerance": 0.0001,
}


class PublicSourceError(ValueError):
    pass


def positive(value):
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def yahoo_quotes(raw, *, symbol, cutoff):
    result = json.loads(raw)["chart"]["result"][0]
    meta = result["meta"]
    if (
        meta.get("symbol") != symbol
        or meta.get("currency") != "USD"
        or meta.get("instrumentType") != "EQUITY"
    ):
        raise PublicSourceError("source_security_metadata_mismatch")
    quote = result["indicators"]["quote"][0]
    adjusted = result["indicators"]["adjclose"][0]["adjclose"]
    stamps = result.get("timestamp", [])
    if any(len(quote[k]) != len(stamps) for k in ("open", "high", "low", "close", "volume")) or len(
        adjusted
    ) != len(stamps):
        raise PublicSourceError("source_column_length_mismatch")
    rows, previous = {}, None
    for i, timestamp in enumerate(stamps):
        day = datetime.fromtimestamp(timestamp, UTC).date()
        if previous is not None and day <= previous:
            raise PublicSourceError("source_dates_not_strictly_ordered")
        previous = day
        if day <= cutoff:
            rows[day] = {k: quote[k][i] for k in quote}
            rows[day]["adjclose"] = adjusted[i]
    return rows


def numeric(row, field):
    raw = row.get(field)
    try:
        value = float(raw) if raw is not None and str(raw).strip() else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and math.isfinite(value) else None


def archived_csv_quotes(raw, *, symbol, cutoff, source_format):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    required = (
        {"ticker", "date", "open", "high", "low", "close", "adj_close", "volume"}
        if source_format == "quandl_wiki_csv"
        else {"Date", "Open", "High", "Low", "Close", "Volume"}
    )
    if not required <= set(reader.fieldnames or []):
        raise PublicSourceError("archive_schema_mismatch")
    rows = {}
    for row in reader:
        wiki = source_format == "quandl_wiki_csv"
        if wiki and row["ticker"] != symbol:
            raise PublicSourceError("archive_ticker_mismatch")
        day = parse_date(row["date" if wiki else "Date"][:10])
        if day > cutoff:
            continue
        if day in rows:
            raise PublicSourceError("archive_duplicate_date")
        rows[day] = {
            k: numeric(row, k if wiki else k.title())
            for k in ("open", "high", "low", "close", "volume")
        }
        rows[day]["adjclose"] = numeric(
            row,
            "adj_close"
            if wiki
            else "Adj Close"
            if source_format == "yahoo_archived_csv"
            else "Close",
        )
    return rows


def bar_error(local, quote, *, include_open):
    lc, qc = numeric(local, "Adj_Close"), quote.get("close")
    if not positive(lc) or not positive(qc):
        return None
    errors = []
    for field in ("open", "high", "low") if include_open else ("high", "low"):
        left, right = numeric(local, "Adj_" + field.title()), quote.get(field)
        if not positive(left) or not positive(right):
            return None
        errors.append(abs((left / lc) / (right / qc) - 1))
    return max(errors)


def correlation(left, right):
    ml, mr = statistics.mean(left), statistics.mean(right)
    numerator = sum((x - ml) * (y - mr) for x, y in zip(left, right, strict=True))
    denominator = math.sqrt(sum((x - ml) ** 2 for x in left) * sum((y - mr) ** 2 for y in right))
    return numerator / denominator if denominator else None


def check_overlap(local, quotes, *, policy=POLICY):
    paired = [
        day
        for day in sorted(set(local) & set(quotes))
        if positive(numeric(local[day], "Adj_Close")) and positive(quotes[day].get("adjclose"))
    ]
    if len(paired) < policy["min_overlap_dates"]:
        raise PublicSourceError("insufficient_overlap_for_security_match")
    left, right = [], []
    for before, after in zip(paired, paired[1:], strict=False):
        left.append(
            math.log(numeric(local[after], "Adj_Close") / numeric(local[before], "Adj_Close"))
        )
        right.append(math.log(quotes[after]["adjclose"] / quotes[before]["adjclose"]))
    corr = correlation(left, right)
    errors = [
        error
        for day in paired
        if (error := bar_error(local[day], quotes[day], include_open=True)) is not None
    ]
    if policy["version"].endswith("v1") and len(errors) < policy["min_complete_open_anchors"]:
        raise PublicSourceError("insufficient_existing_open_anchors")
    fraction = (
        sum(e <= policy["complete_bar_agreement_tolerance"] for e in errors) / len(errors)
        if errors
        else 0.0
    )
    result = {
        "paired_dates": len(paired),
        "return_correlation": corr,
        "complete_open_anchors": len(errors),
        "complete_bar_agreement_fraction": fraction,
        "median_complete_bar_error": statistics.median(errors) if errors else None,
        "identity_assurance": "empirical_overlap_not_authenticated_PERMNO_mapping",
    }
    if policy["version"].endswith("v1") and (
        corr is None
        or corr < policy["min_return_correlation"]
        or fraction < policy["min_complete_bar_agreement_fraction"]
        or statistics.median(errors) > policy["max_median_complete_bar_error"]
    ):
        raise PublicSourceError("cross_source_history_does_not_match")
    if not policy["version"].endswith("v1"):
        hlc = [
            error
            for day in paired
            if (error := bar_error(local[day], quotes[day], include_open=False)) is not None
        ]
        differences = sorted(abs(a - b) for a, b in zip(left, right, strict=True))
        median_difference = statistics.median(differences)
        p90 = differences[min(len(differences) - 1, int(0.90 * len(differences)))]
        fraction_hlc = (
            sum(e <= policy["complete_bar_agreement_tolerance"] for e in hlc) / len(hlc)
            if hlc
            else 0
        )
        robust_return_match = (
            median_difference <= policy["max_median_adjusted_return_difference"]
            and p90 <= policy["max_p90_adjusted_return_difference"]
        )
        if (
            len(hlc) < policy["min_overlap_dates"]
            or fraction_hlc < policy["min_hlc_agreement_fraction"]
            or statistics.median(hlc) > policy["max_median_hlc_error"]
            or not (
                (corr is not None and corr >= policy["min_return_correlation"])
                or robust_return_match
            )
        ):
            raise PublicSourceError("cross_source_history_does_not_match")
        result.update(
            hlc_agreement_fraction=fraction_hlc,
            median_hlc_error=statistics.median(hlc),
            median_adjusted_return_difference=median_difference,
            p90_adjusted_return_difference=p90,
            open_anchor_gates_enforced=False,
        )
    return result


def repair_open(local, quote, *, policy=POLICY):
    error = bar_error(local, quote, include_open=False)
    if error is None or error > policy["max_target_hlc_ratio_error"]:
        raise PublicSourceError("target_high_low_close_ratios_conflict")
    if not positive(quote.get("open")):
        raise PublicSourceError("source_open_unavailable")
    scale = numeric(local, "Adj_Close") / quote["close"]
    value = quote["open"] * scale
    low, high = numeric(local, "Adj_Low"), numeric(local, "Adj_High")
    if value < low * (1 - 1e-6) or value > high * (1 + 1e-6):
        raise PublicSourceError("reconstructed_open_outside_original_bar")
    return {"Adj_Open": value}, {
        "method": "same_day_close_scale_with_HL_and_overlap_checks",
        "scale": scale,
        "target_hlc_ratio_error": error,
    }


def corroborated_open(local, primary, secondary):
    """Two observed opens must agree after unit conversion; no price is interpolated."""
    if not all(
        positive(q.get(k)) for q in (primary, secondary) for k in ("open", "close", "volume")
    ):
        raise PublicSourceError("corroborating_observed_open_unavailable")
    close = numeric(local, "Adj_Close")
    if not positive(close):
        raise PublicSourceError("original_close_unavailable_for_unit_conversion")
    left, right = (q["open"] * close / q["close"] for q in (primary, secondary))
    difference = abs(left / right - 1)
    if difference > 0.0001:
        raise PublicSourceError("two_observed_opens_disagree")
    low, high = numeric(local, "Adj_Low"), numeric(local, "Adj_High")
    if not positive(low) or not positive(high) or not low * (1 - 1e-6) <= left <= high * (1 + 1e-6):
        raise PublicSourceError("corroborated_open_outside_original_bar")
    return {"Adj_Open": left}, {
        "method": "two_observed_source_opens_agree_in_local_units",
        "relative_open_difference": difference,
        "original_hlc_conflict_retained_in_audit": True,
        "original_nonmissing_fields_overwritten": False,
    }


def repair_row(day, local, quotes, *, policy=POLICY):
    quote = quotes[day]
    if not all(
        positive(quote.get(k)) for k in ("open", "high", "low", "close", "adjclose", "volume")
    ):
        raise PublicSourceError("source_row_incomplete_or_no_observed_volume")
    if (
        not quote["low"]
        <= min(quote["open"], quote["close"])
        <= max(quote["open"], quote["close"])
        <= quote["high"]
    ):
        raise PublicSourceError("source_row_has_inconsistent_ohlc")
    anchors = sorted(
        d
        for d in set(local) & set(quotes)
        if positive(numeric(local[d], "Adj_Close"))
        and positive(quotes[d].get("adjclose"))
        and positive(quotes[d].get("close"))
    )
    index = bisect.bisect_left(anchors, day)
    if not index or index == len(anchors):
        raise PublicSourceError("missing_two_sided_adjustment_anchors")
    before, after = anchors[index - 1], anchors[index]
    if max((day - before).days, (after - day).days) > policy["max_gap_anchor_calendar_days"]:
        raise PublicSourceError("adjustment_anchors_too_distant")
    first, last = (numeric(local[d], "Adj_Close") / quotes[d]["adjclose"] for d in (before, after))
    if abs(last / first - 1) > policy["max_gap_anchor_scale_difference"]:
        raise PublicSourceError("adjustment_anchor_scales_disagree")
    factors = [quotes[d]["adjclose"] / quotes[d]["close"] for d in (before, after)]
    target_factor = quote["adjclose"] / quote["close"]
    if policy.get("source_adjustment_factor_outlier_tolerance") is not None and (
        target_factor < min(factors) * (1 - policy["source_adjustment_factor_outlier_tolerance"])
        or target_factor > max(factors) * (1 + policy["source_adjustment_factor_outlier_tolerance"])
    ):
        raise PublicSourceError("source_adjustment_factor_outlier")
    scale = first * quote["adjclose"] / quote["close"]
    patched = {"Adj_" + k.title(): quote[k] * scale for k in ("open", "high", "low", "close")}
    patched.update(Adj_Volume=None, Adj_MktCap=None)
    volumes = [(numeric(local[d], "Adj_Volume"), quotes[d].get("volume")) for d in (before, after)]
    if all(positive(a) and positive(b) for a, b in volumes):
        vfirst, vlast = (a / b for a, b in volumes)
        if abs(vlast / vfirst - 1) <= policy["max_volume_anchor_scale_difference"]:
            patched["Adj_Volume"] = quote["volume"] * vfirst
    return patched, {
        "method": "source_ohlc_with_two_sided_adjustment_scale_check",
        "scale": scale,
        "prior_anchor": before.isoformat(),
        "next_anchor": after.isoformat(),
        "anchor_scale_difference": abs(last / first - 1),
        "market_cap_inferred": False,
    }


def apply_repairs(
    data_root, report_path, cache, dataset, output, *, policy_version="v2", corroboration_cache=None
):
    policy = {"v1": POLICY_V1, "v2": POLICY}[policy_version]
    if corroboration_cache is not None:
        if policy_version != "v2":
            raise ValueError("two-source checks extend v2 only")
        policy = {
            **policy,
            "version": "yahoo-cross-source-v2+two-source-open",
            "target_hlc_conflict_requires_two_observed_opens": True,
            "max_cross_source_open_difference": 0.0001,
        }
    data_root, report_path, cache, dataset, output = map(
        Path, (data_root, report_path, cache, dataset, output)
    )
    if (
        dataset.exists()
        or output.exists()
        or dataset.resolve().is_relative_to(data_root.resolve())
        or output.resolve().is_relative_to(data_root.resolve())
    ):
        raise ValueError("use new dataset and report directories outside the original source")
    report = json.loads(report_path.read_bytes())
    if (
        report.get("holdout_evaluated")
        or report.get("errors")
        or report["report_id"]
        != "readiness-" + digest({k: v for k, v in report.items() if k != "report_id"})
    ):
        raise ValueError("invalid original readiness report")
    gap_path = report_path.parent / report["gaps"]["file"]
    if (
        gap_path.resolve().parent != report_path.resolve().parent
        or file_hash(gap_path) != report["gaps"]["sha256"]
    ):
        raise ValueError("invalid gap file identity")
    output.mkdir(parents=True, exist_ok=False)
    source = CsvDataService(data_root, output / "original-snapshots")
    cutoff = parse_date(report["research_as_of"])
    original = source.freeze(research_as_of=cutoff, source_kind=report["source_kind"])
    if original.snapshot_id != report["snapshot_id"]:
        raise ValueError("original data changed since audit")
    prior_path = data_root / ".repair-provenance.json"
    prior = json.loads(prior_path.read_bytes()) if prior_path.is_file() else None
    if prior is not None and prior.get("repaired_snapshot_id") != original.snapshot_id:
        raise ValueError("prior repair provenance does not bind input snapshot")
    with gap_path.open(encoding="utf-8-sig", newline="") as stream:
        gaps = list(csv.DictReader(stream))
    if dict(Counter(r["problem"] for r in gaps)) != report["gap_counts"]:
        raise ValueError("gap counts mismatch")
    grouped = defaultdict(list)
    for gap in gaps:
        grouped[permno(gap["asset"])].append(gap)
    fetched = {row["asset"]: row for row in json.loads((cache / "fetch-summary.json").read_bytes())}
    secondary = {}
    if corroboration_cache is not None:
        corroboration_cache = Path(corroboration_cache)
        secondary = {
            r["asset"]: r
            for r in json.loads((corroboration_cache / "fetch-summary.json").read_bytes())
        }
    patches, unresolved, checks, files = [], [], [], []
    changes = {}
    for asset, missing in sorted(grouped.items()):
        meta = fetched.get(asset, {"status": "source_not_fetched"})
        try:
            if meta["status"] != "downloaded":
                raise PublicSourceError(meta["status"])
            if meta["mapping_source_sha256"] != file_hash(data_root / MAPPING_FILE):
                raise PublicSourceError("ticker_mapping_changed_since_download")
            raw = cache / meta.get("cache_file", f"{asset}.json")
            if raw.resolve().parent != cache.resolve() or raw.is_symlink():
                raise PublicSourceError("unsafe_cached_source_path")
            if file_hash(raw) != meta["sha256"] or meta["research_as_of"] != cutoff.isoformat():
                raise PublicSourceError("cached_source_identity_mismatch")
            source_format = meta.get("source_format", "yahoo_chart_json")
            if source_format == "yahoo_chart_json":
                quotes = yahoo_quotes(raw.read_bytes(), symbol=meta["symbol"], cutoff=cutoff)
            elif source_format in {"quandl_wiki_csv", "stooq_csv", "yahoo_archived_csv"}:
                quotes = archived_csv_quotes(
                    raw.read_bytes(),
                    symbol=meta["symbol"],
                    cutoff=cutoff,
                    source_format=source_format,
                )
            else:
                raise PublicSourceError("unsupported_public_source_format")
            path = f"{PRICE_DIR}/{asset}.csv"
            entry = next(e for e in original.files if e.path == path)
            reader = csv.DictReader(source._read(entry).splitlines())
            header, rows = reader.fieldnames, list(reader)
            dated = {parse_date(r["DATE"]): r for r in rows}
            local = {d: r for d, r in dated.items() if d <= cutoff}
            check = check_overlap(local, quotes, policy=policy)
            checks.append(
                {"asset": asset, "symbol": meta["symbol"], "status": "overlap_checked", **check}
            )
        except (PublicSourceError, KeyError, ValueError, TypeError, OSError) as exc:
            checks.append({"asset": asset, "status": "not_usable", "reason": str(exc)[:180]})
            unresolved.extend({**gap, "reason": str(exc)[:180]} for gap in missing)
            continue
        changed = False
        second_quotes = None
        second_meta = secondary.get(asset)
        if (
            second_meta
            and second_meta.get("status") == "downloaded"
            and meta.get("source_format") == "quandl_wiki_csv"
        ):
            try:
                second_raw = corroboration_cache / f"{asset}.json"
                if (
                    second_meta["sha256"] != file_hash(second_raw)
                    or second_meta["mapping_source_sha256"] != file_hash(data_root / MAPPING_FILE)
                    or second_meta["research_as_of"] != cutoff.isoformat()
                ):
                    raise PublicSourceError("corroborating_source_identity_mismatch")
                second_quotes = yahoo_quotes(
                    second_raw.read_bytes(), symbol=second_meta["symbol"], cutoff=cutoff
                )
                check_overlap(local, second_quotes)
            except (PublicSourceError, ValueError, KeyError, OSError, TypeError):
                second_quotes = None
        for gap in missing:
            day = parse_date(gap["date"])
            try:
                if day > cutoff:
                    raise PublicSourceError("target_exceeds_cutoff")
                if day not in quotes:
                    raise PublicSourceError("source_target_date_absent")
                if (
                    gap["problem"] == "missing_open"
                    and day in dated
                    and not (dated[day]["Adj_Open"] or "").strip()
                ):
                    try:
                        values, evidence = repair_open(dated[day], quotes[day], policy=policy)
                    except PublicSourceError as exc:
                        if (
                            str(exc) != "target_high_low_close_ratios_conflict"
                            or second_quotes is None
                            or day not in second_quotes
                        ):
                            raise
                        values, evidence = corroborated_open(
                            dated[day], quotes[day], second_quotes[day]
                        )
                        evidence.update(
                            corroborating_source_url=second_meta["url"],
                            corroborating_source_sha256=second_meta["sha256"],
                        )
                elif gap["problem"] == "missing_row" and day not in dated:
                    values, evidence = repair_row(day, local, quotes, policy=policy)
                    row = dict.fromkeys(header, "")
                    row["DATE"] = day.strftime("%Y%m%d")
                    if "TICKER" in header:
                        row["TICKER"] = asset
                    dated[day] = row
                else:
                    raise PublicSourceError("target_not_a_supported_source_gap")
                for field, value in values.items():
                    if value is None:
                        continue
                    dated[day][field] = repr(value)
                    patches.append(
                        {
                            "asset": asset,
                            "date": day.isoformat(),
                            "field": field,
                            "old_value": "",
                            "new_value": repr(value),
                            "gap_type": gap["problem"],
                            "source_url": meta["url"],
                            "source_sha256": meta["sha256"],
                            "evidence": json.dumps(evidence, sort_keys=True),
                        }
                    )
                changed = True
            except PublicSourceError as exc:
                unresolved.append({**gap, "reason": str(exc)})
        if changed:
            changes[path] = (header, [dated[d] for d in sorted(dated)])
    # Copy before writing any patches. Never hardlink or mutate teacher inputs.
    shutil.copytree(data_root, dataset)
    copied = CsvDataService(dataset, output / "copied-snapshots")
    if (
        copied.freeze(research_as_of=cutoff, source_kind=original.source_kind).snapshot_id
        != original.snapshot_id
    ):
        raise ValueError("copy differs from audited original")
    for relative, (header, rows) in changes.items():
        path = dataset / relative
        before = file_hash(path)
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        files.append({"path": relative, "original_sha256": before, "new_sha256": file_hash(path)})
    revised = copied.freeze(research_as_of=cutoff, source_kind=original.source_kind)
    if (
        source.freeze(research_as_of=cutoff, source_kind=original.source_kind).snapshot_id
        != original.snapshot_id
    ):
        raise ValueError("original source changed during repair")
    write_csv(
        output / "patches.csv",
        patches,
        (
            "asset",
            "date",
            "field",
            "old_value",
            "new_value",
            "gap_type",
            "source_url",
            "source_sha256",
            "evidence",
        ),
    )
    write_csv(
        output / "unresolved.csv",
        unresolved,
        ("asset", "split", "date", "field", "problem", "reason"),
    )
    (output / "asset-checks.json").write_bytes(canonical(checks))
    summary = {
        "policy": policy,
        "original_snapshot_id": original.snapshot_id,
        "repaired_snapshot_id": revised.snapshot_id,
        "status": "partial_public_source_repair"
        if unresolved
        else "coverage_gaps_patched_pending_recheck",
        "original_data_unchanged": True,
        "dataset": str(dataset.resolve()),
        "source": "; ".join(
            sorted(
                {
                    m.get("provider", "Yahoo Finance chart")
                    for m in fetched.values()
                    if m["status"] == "downloaded"
                }
            )
        ),
        "root_original_snapshot_id": (
            prior.get("root_original_snapshot_id", prior["original_snapshot_id"])
            if prior
            else original.snapshot_id
        ),
        "prior_repair_provenance_sha256": file_hash(prior_path) if prior else None,
        "original_gap_items": len(gaps),
        "resolved_original_gap_items": len(gaps) - len(unresolved),
        "patched_field_values": len(patches),
        "patched_files": files,
        "remaining_original_gap_items": len(unresolved),
        "remaining_reasons": dict(Counter(r["reason"] for r in unresolved)),
        "membership_modified": False,
        "holdout_evaluated": False,
        "source_kind_authenticated": False,
        "limitations": [
            "Cross-source conversion verified by overlapping prices; "
            "teacher's adjustment method is still unaudited.",
            "No synthetic prices, forward-filled prices or membership truncation.",
            "New OHLC rows may retain missing volume or market cap; "
            "only available fields are supplied.",
            "This is a mixed-source engineering dataset, not an authenticated CRSP correction.",
            "Opening-trade definitions may differ between vendors; new opens use the cited source.",
        ],
        "evidence_files": {p.name: file_hash(p) for p in output.iterdir() if p.is_file()},
    }
    (output / "summary.json").write_bytes(canonical(summary))
    (dataset / ".repair-provenance.json").write_bytes(canonical(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-root", "report", "cache", "dataset", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--policy", choices=("v1", "v2"), default="v2")
    parser.add_argument("--corroboration-cache", type=Path)
    args = parser.parse_args()
    result = apply_repairs(
        args.data_root,
        args.report,
        args.cache,
        args.dataset,
        args.output,
        policy_version=args.policy,
        corroboration_cache=args.corroboration_cache,
    )
    print(json.dumps({k: v for k, v in result.items() if k != "patched_files"}, indent=2))
