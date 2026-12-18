import pytest

from mickro_factory import Claude, FlowError, Prompts, PromptTemplate, Step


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


def test_prompts_are_read_from_markdown_files_beside_the_recipe(tmp_path):
    from mickro_factory.recipe import load_flow

    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "spec-review.md").write_text("\nReview SPEC.md.\n")
    (tmp_path / "recipe.py").write_text(
        "from mickro_factory import Claude, Flow, Prompts, Step\n"
        "prompts = Prompts('prompts')\n"
        "factory = Flow(Step('review', Claude(), prompts.spec_review))\n"
    )
    flow = load_flow(str(tmp_path / "recipe.py"))  # from another working directory
    assert flow.units["review"].prompt == "Review SPEC.md."
    (tmp_path / "recipe.py").write_text("from mickro_factory import Prompts\nPrompts('prompts').spec\n")
    with pytest.raises(FlowError, match=r"No prompt spec.md in .*Found: spec-review"):
        load_flow(str(tmp_path / "recipe.py"))
    with pytest.raises(FlowError, match="No prompts folder"):
        Prompts(tmp_path / "missing")
