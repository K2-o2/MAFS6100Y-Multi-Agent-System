"""Reviewed OHLCV translations; all other original definitions remain searchable knowledge."""

import json
from importlib.resources import files

from execution_layer.protocol import digest

from .engine import compile_expression

SOURCE = "https://arxiv.org/abs/1601.00991v3"
# No VWAP, industry or adv-dollar-volume proxies are used in this subset.
EXPRESSIONS = {
    int(k): v
    for k, v in json.loads(
        files(__package__).joinpath("translations.json").read_text(encoding="utf-8")
    ).items()
}


def cards():
    original = json.loads(files(__package__).joinpath("alpha101.json").read_text(encoding="utf-8"))
    result = []
    for row in original:
        number = row["number"]
        expr = EXPRESSIONS.get(number)
        formula = compile_expression(expr) if expr else None
        missing = []
        raw = row["original_formula"].lower()
        if "vwap" in raw:
            missing.append("observed_vwap")
        if "indclass" in raw:
            missing.append("point_in_time_industry")
        if "adv" in raw:
            missing.append("observed_dollar_volume_for_adv")
        result.append(
            {
                **row,
                "factor_id": f"alpha{number:03d}",
                "source": SOURCE,
                "expression": expr,
                "required_fields": sorted(formula.required_fields) if formula else [],
                "status": "implemented" if expr else "excluded",
                "exclusion_reasons": missing or ([] if expr else ["translation_not_verified"]),
                "family": "volume_price" if "volume" in (expr or raw) else "price",
                "research_interpretation": (
                    "Price/volume pattern; mechanism is a research interpretation, "
                    "not established evidence."
                ),
                "source_statement": "Formula in Appendix A of 101 Formulaic Alphas.",
                "empirical_evidence": [],
                "formula_hash": digest(expr or row["original_formula"]),
            }
        )
    return result


def suite_id():
    return "alpha101-" + digest(cards())
