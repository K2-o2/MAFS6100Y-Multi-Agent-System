"""Alpha101 translations with an explicit opt-in close-based dollar-volume proxy."""

import json
from importlib.resources import files

from execution_layer.protocol import digest

from .engine import compile_expression
from .policy import CLOSE_ADV, DATA_PROFILES, OBSERVED

SOURCE = "https://arxiv.org/abs/1601.00991v3"


def translations(name):
    resource = files(__package__).joinpath(name)
    return {
        int(key): value for key, value in json.loads(resource.read_text(encoding="utf-8")).items()
    }


EXPRESSIONS = translations("translations.json")
CLOSE_ADV_EXPRESSIONS = translations("translations_close_adv.json")


def cards(profile=OBSERVED, classification_fields=None):
    if profile not in DATA_PROFILES:
        raise ValueError("unknown Alpha101 data profile")
    original = json.loads(files(__package__).joinpath("alpha101.json").read_text(encoding="utf-8"))
    result = []
    for row in original:
        number = row["number"]
        uses_proxy = profile == CLOSE_ADV and number in CLOSE_ADV_EXPRESSIONS
        expr = CLOSE_ADV_EXPRESSIONS[number] if uses_proxy else EXPRESSIONS.get(number)
        formula = compile_expression(expr) if expr else None
        missing = []
        raw = row["original_formula"].lower()
        if "vwap" in raw:
            missing.append("observed_vwap")
        groups = {
            level for level in ("sector", "industry", "subindustry") if f"indclass.{level}" in raw
        }
        if groups and classification_fields is not None:
            missing.extend(
                f"dated_classification:{level}"
                for level in sorted(groups - set(classification_fields))
            )
        if "adv" in raw and not uses_proxy:
            missing.append("observed_dollar_volume_for_adv")
        result.append(
            {
                **row,
                "factor_id": f"alpha{number:03d}",
                "source": SOURCE,
                "expression": expr,
                "required_fields": sorted(formula.required_fields) if formula else [],
                "status": "implemented" if expr and not missing else "excluded",
                "input_basis": "close_times_volume_proxy" if uses_proxy else "source_fields",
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


def suite_id(catalogue):
    return "alpha101-" + digest(catalogue)
