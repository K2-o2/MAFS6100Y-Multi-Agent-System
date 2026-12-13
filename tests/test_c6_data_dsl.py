import copy
import csv
import io
import json
from datetime import date

import pytest

from execution_layer.backtest import BacktestError, C6Evaluator
from execution_layer.data import CsvDataService, DataError
from execution_layer.demo import demo_plan, write_demo_data
from execution_layer.dsl import ExpressionError, compile_formula, evaluate
from execution_layer.factor_engineer import CoreFactorEngineer, FieldUnavailable
from execution_layer.protocol import C6Protocol, ExecutionProtocol, Registration, digest
from research_layer.orchestrator import plan_digest
from research_layer.us_data import MEMBERSHIP_FILE, PRICE_DIR, SECURITY_FILE, SPY_FILE


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "data"
    write_demo_data(root)
    service = CsvDataService(root, tmp_path / "snapshots")
    manifest = service.freeze(research_as_of=date(2020, 5, 15), source_kind="synthetic")
    return root, service, manifest


def test_snapshot_checks_content_not_just_size(source):
    root, service, manifest = source
    assert (
        service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic") == manifest
    )
    path = root / SPY_FILE
    original = path.read_text()
    path.write_text(original.replace("2019-12-02", "2019-12-03", 1))
    assert len(original) == len(path.read_text())
    with pytest.raises(DataError, match="content differs"):
        service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    changed = service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic")
    assert changed.snapshot_id != manifest.snapshot_id


def test_classification_uses_intersection_of_link_and_industry_dates(source):
    root, service, original = source
    (root / SECURITY_FILE).write_text(
        "permno,indfrom,indthru,linkdt,linkenddt,gsector,gind,gsubind\n"
        "10001,2019-01-01,,2019-01-01,2020-01-14,10,101010,10101010\n"
        "10001,2019-01-01,,2020-01-15,,20,201010,20101010\n"
    )
    manifest = service.freeze(research_as_of=original.research_as_of, source_kind="synthetic")
    assert {"sector", "industry", "subindustry"} <= set(
        service.catalog(manifest.snapshot_id).available_fields
    )
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 14), date(2020, 1, 16), warmup=0)
    assert panel.classifications["subindustry"]["s10001"] == ["10101010", "20101010", "20101010"]


def test_optional_classification_conflicts_are_disclosed_without_blocking_numeric_fields(source):
    root, service, original = source
    path = root / SECURITY_FILE
    raw = (
        "permno,indfrom,indthru,gind,gsector\n"
        "10001,2019-01-01,2020-01-31,A,10\n"
        "10001,2020-01-15,2020-05-15,B,10\n"
    )
    path.write_text(raw)
    manifest = service.freeze(research_as_of=original.research_as_of, source_kind="synthetic")
    catalog = service.catalog(manifest.snapshot_id)
    assert "industry" not in catalog.available_fields and "sector" in catalog.available_fields
    assert any("industry unavailable: 1 conflicting" in note for note in catalog.limitations)
    evidence = service.evidence(manifest.snapshot_id, manifest.research_as_of)
    assert evidence.limitations == catalog.limitations
    numeric = service.load_panel(
        manifest.snapshot_id,
        date(2020, 1, 1),
        date(2020, 1, 31),
        warmup=5,
        classification_fields=(),
    )
    assert numeric.fields["close"]["s10001"] and path.read_text() == raw
    sector = service.load_panel(
        manifest.snapshot_id,
        date(2020, 1, 1),
        date(2020, 1, 31),
        warmup=5,
        classification_fields=("sector",),
    )
    assert sector.classifications["sector"]["s10001"][-1] == "10"
    with pytest.raises(DataError, match="conflicting"):
        service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    plan = demo_plan(manifest.snapshot_id)
    factor = plan.factor.model_copy(
        update={
            "conceptual_expression": "neutralize(close,industry)",
            "required_fields": ("close", "industry"),
        }
    )
    with pytest.raises(FieldUnavailable):
        CoreFactorEngineer(C6Protocol()).build_spec(
            plan.model_copy(update={"factor": factor}), catalog
        )
    path.write_text(raw.replace(",B,10", ",C,10"))
    with pytest.raises(DataError, match="content differs"):
        service.load_panel(
            manifest.snapshot_id,
            date(2020, 1, 1),
            date(2020, 1, 31),
            warmup=5,
            classification_fields=(),
        )


def test_future_classification_conflicts_do_not_disable_current_fields(source):
    root, service, original = source
    (root / SECURITY_FILE).write_text(
        "permno,indfrom,indthru,gind,gsector\n"
        "10001,2019-01-01,2020-12-31,A,10\n"
        "10001,2020-06-01,2020-12-31,B,20\n"
    )
    manifest = service.freeze(research_as_of=original.research_as_of, source_kind="synthetic")
    assert {"industry", "sector"} <= set(service.catalog(manifest.snapshot_id).available_fields)


def test_cutoff_and_exact_trading_day_warmup(source):
    _, service, manifest = source
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    assert len([d for d in panel.dates if d < date(2020, 1, 1)]) == 5
    assert max(panel.dates) == date(2020, 1, 31)
    with pytest.raises(DataError, match="cutoff"):
        service.load_panel(manifest.snapshot_id, date(2020, 6, 1), date(2020, 6, 30), warmup=5)
    packet = service.evidence(manifest.snapshot_id, manifest.research_as_of)
    assert packet.snapshot_id == manifest.snapshot_id
    assert "Adjusted price" in " ".join(packet.limitations)
    with pytest.raises(DataError, match="cutoff"):
        service.evidence(manifest.snapshot_id, date(2020, 1, 1))


def test_duplicate_price_dates_and_changed_file_set_are_rejected(source):
    root, service, manifest = source
    path = root / PRICE_DIR / "s10001.csv"
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[1], lines[1], *lines[2:]]) + "\n")
    changed = service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic")
    with pytest.raises(DataError, match="duplicate"):
        service.load_panel(changed.snapshot_id, date(2019, 12, 2), date(2019, 12, 31), warmup=0)
    (root / PRICE_DIR / "s99999.csv").write_text(path.read_text())
    with pytest.raises(DataError, match="file set"):
        service.load_panel(changed.snapshot_id, date(2019, 12, 2), date(2019, 12, 31), warmup=0)


def test_future_prices_do_not_enter_cutoff_panel(source):
    root, service, manifest = source
    before = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    path = root / PRICE_DIR / "s10001.csv"
    rows = list(csv.DictReader(io.StringIO(path.read_text())))
    for row in rows:
        if row["DATE"] >= "20200601":
            row["Adj_Close"] = "not-a-number"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    changed = service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic")
    after = service.load_panel(changed.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    assert before.fields == after.fields


def test_membership_controls_cross_section_without_future_filtering(source):
    root, service, manifest = source
    path = root / MEMBERSHIP_FILE
    path.write_text(path.read_text().replace("10020,2000-01-01", "10020,2020-01-15"))
    changed = service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic")
    panel = service.load_panel(changed.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    original = evaluate(compile_formula("rank(close)"), panel)
    index = panel.dates.index(date(2020, 1, 10))
    assert original["s10020"][index] is None
    panel.fields["close"]["s10020"][index] = 1e10
    new = evaluate(compile_formula("rank(close)"), panel)
    assert {a: v[index] for a, v in original.items()} == {a: v[index] for a, v in new.items()}
    assert original["s10020"][panel.dates.index(date(2020, 1, 15))] is not None


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os')",
        "close.__class__",
        "delay(close,-1)",
        "mean(close,0)",
        "mean(close,True)",
        "return(close,253)",
        "rank(1)",
        "close ** 2",
        "[x for x in close]",
        "rank(close,foo=1)",
        "neutralize(close,unknown)",
        "1e999 * close",
    ],
)
def test_dsl_rejects_unsafe_or_noncausal_formulas(expression):
    with pytest.raises(ExpressionError):
        compile_formula(expression)


def test_history_is_additive_and_future_changes_do_not_change_past_signals(source):
    _, service, manifest = source
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=10)
    formula = compile_formula("rank(mean(return(close,3),4))")
    assert formula.lookback == 6
    before = evaluate(formula, panel)
    altered = copy.deepcopy(panel)
    for a in altered.assets:
        altered.fields["close"][a][-1] *= 1000
    after = evaluate(formula, altered)
    assert all(before[a][:-1] == after[a][:-1] for a in panel.assets)
    delayed = evaluate(compile_formula("delay(close,252)"), panel)
    assert all(len(v) == len(panel.dates) for v in delayed.values())


def test_numeric_domains_and_declared_fields_are_explicit(source):
    _, service, manifest = source
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    values = evaluate(compile_formula("close + 1 / 0"), panel)
    assert all(v is None for series in values.values() for v in series)
    plan = demo_plan(manifest.snapshot_id)
    engineer = CoreFactorEngineer(C6Protocol())
    undeclared = plan.model_copy(
        update={"factor": plan.factor.model_copy(update={"conceptual_expression": "rank(volume)"})}
    )
    with pytest.raises(FieldUnavailable, match="not declared"):
        engineer.build_spec(undeclared, service.catalog(manifest.snapshot_id))
    short = plan.model_copy(
        update={
            "factor": plan.factor.model_copy(
                update={
                    "conceptual_expression": "mean(return(close,3),4)",
                    "lookback_days": 5,
                }
            )
        }
    )
    with pytest.raises(ExpressionError, match="lookback"):
        engineer.build_spec(short, service.catalog(manifest.snapshot_id))


def test_one_element_windows_clip_and_numeric_overflow_are_well_defined(source):
    _, service, manifest = source
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    for expression in ("min(close,1)", "max(close,1)", "mean(close,1)"):
        assert evaluate(compile_formula(expression), panel) == panel.fields["close"]
    clipped = evaluate(compile_formula("clip(close,-1,1)"), panel)
    assert all(value == 1 for values in clipped.values() for value in values)
    for values in panel.fields["close"].values():
        values[:] = [1e308] * len(values)
    overflowed = evaluate(compile_formula("std(close,2)"), panel)
    assert all(value is None for values in overflowed.values() for value in values)


def test_v1_identity_survives_v2_protocol_union(source):
    _, _, manifest = source
    plan = demo_plan(manifest.snapshot_id)
    fields = {
        "schema_version": "0.1.0",
        "plan": plan.model_dump(mode="json"),
        "protocol": ExecutionProtocol().model_dump(mode="json"),
        "plan_sha256": plan_digest(plan),
        "code_commit": "a" * 40,
        "code_dirty": False,
    }
    identity = "reg-" + digest(fields)
    reg = Registration.model_validate_json(json.dumps({"registration_id": identity, **fields}))
    assert reg.registration_id == identity
    assert type(reg.protocol) is ExecutionProtocol
    v2 = Registration.create(plan, C6Protocol(), "a" * 40, False)
    assert type(Registration.model_validate_json(v2.model_dump_json()).protocol) is C6Protocol
    assert v2.registration_id != identity


def test_incomplete_calendar_and_prepared_sample_cannot_masquerade_as_full_sample(source):
    root, service, manifest = source
    plan = demo_plan(manifest.snapshot_id)
    factor = CoreFactorEngineer(C6Protocol()).build_spec(
        plan, service.catalog(manifest.snapshot_id)
    )
    panel = service.load_panel(manifest.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)
    formula = compile_formula(factor.expression)
    evaluator = C6Evaluator(C6Protocol(), panel, formula, evaluate(formula, panel))
    with pytest.raises(BacktestError, match="registered sample"):
        evaluator.evaluate_report(plan, factor, split="train", cost_bps=0)
    path = root / SPY_FILE
    rows = list(csv.DictReader(io.StringIO(path.read_text())))
    path.write_text(
        "DlyCalDt\n"
        + "\n".join(r["DlyCalDt"] for r in rows if r["DlyCalDt"] <= "2020-01-15")
        + "\n"
    )
    changed = service.freeze(research_as_of=manifest.research_as_of, source_kind="synthetic")
    with pytest.raises(DataError, match="calendar does not cover"):
        service.load_panel(changed.snapshot_id, date(2020, 1, 1), date(2020, 1, 31), warmup=5)


def test_factor_version_binds_capital_and_execution_settings(source):
    _, service, manifest = source
    plan = demo_plan(manifest.snapshot_id)
    protocol = C6Protocol()
    factor = CoreFactorEngineer(protocol).build_spec(plan, service.catalog(manifest.snapshot_id))
    panel = service.load_panel(
        manifest.snapshot_id, plan.splits.train.start, plan.splits.train.end, warmup=5
    )
    formula = compile_formula(factor.expression)
    evaluator = C6Evaluator(C6Protocol(initial_nav=2000), panel, formula, evaluate(formula, panel))
    with pytest.raises(ValueError, match="prepared evaluator"):
        evaluator.evaluate_report(plan, factor, split="train", cost_bps=0)
