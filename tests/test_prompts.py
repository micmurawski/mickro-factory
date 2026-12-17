import pytest

from mickro_factory import Claude, FlowError, PromptTemplate, Step


def test_fill_returns_clean_text():
    template = PromptTemplate("""
        Plan {days} days for {goal}.
          Keep {goal} in mind.
    """)
    text: str = template.fill(days=3, goal="a wedding")
    assert text == "Plan 3 days for a wedding.\n  Keep a wedding in mind."
    assert template.names == {"days", "goal"}


def test_other_braces_and_values_are_left_alone():
    template = PromptTemplate('Return {"status": "ok", "n": {}} like {{x}}, not {x}')
    assert template.fill(x="{y}\\1\n  z") == 'Return {"status": "ok", "n": {}} like {x}, not {y}\\1\n  z'


def test_names_must_match_exactly():
    with pytest.raises(ValueError, match=r"missing: y; unknown: z"):
        PromptTemplate("{x} {y}").fill(x=1, z=2)
    assert PromptTemplate("{self}").fill(self="ok") == "ok"


def test_step_rejects_an_unfilled_template():
    with pytest.raises(FlowError, match="fill"):
        Step("a", Claude(), PromptTemplate("{x}"))
