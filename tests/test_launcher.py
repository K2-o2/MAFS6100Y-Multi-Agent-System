"""The workbench launch form builds valid requests without storing a model key."""

from datetime import date

import pytest

from research_layer.launcher import build_request, launch


def test_blank_form_uses_train_first_defaults():
    request = build_request()
    assert request.splits.train.start == date(2000, 1, 1)
    assert request.splits.validation.start == date(2018, 1, 1)
    assert request.splits.validation.end == date(2019, 12, 1)
    assert request.research_as_of == date(2019, 12, 1)
    assert request.splits.decay is not None
    assert request.question


def test_idea_is_put_into_the_question():
    request = build_request(idea="short-term reversal is liquidity provision")
    assert "short-term reversal" in request.question
    assert "Economic idea" in request.question


def test_bad_dates_are_rejected():
    with pytest.raises(ValueError, match="dates"):
        build_request(validation_start="2020-01-01", validation_end="2019-01-01")


def test_launch_requires_a_server_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        launch()
