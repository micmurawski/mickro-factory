import pytest
from conftest import step

from mickro_factory import Check, Flow, FlowError, Human, Merge, each


def units(*names):
    return [step(name)[0] for name in names]


def test_expressions_are_values_with_expected_precedence():
    a, b, c, d = units("a", "b", "c", "d")
    line = a >> b * c >> d
    assert (line.entry, line.tail) == (a, d)
    flow = Flow(line, b * c - "exhausted" >> d)
    assert flow.edges == {("a", "done"): "b+c", ("b+c", "done"): "d", ("b+c", "exhausted"): "d"}
    # Using a in another flow is unaffected by the first.
    assert Flow(a >> c).edges == {("a", "done"): "c"}


def test_route_can_be_used_inside_a_chain():
    a, b, c = units("a", "b", "c")
    assert Flow(a >> b - "blocked" >> c).edges == {("a", "done"): "b", ("b", "blocked"): "c"}


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda a, b, c: Flow(a - "blocked"), "no target"),
        (lambda a, b, c: Flow(a - "blokced" >> b), "never ends with"),
        (lambda a, b, c: Flow(a >> b, a >> c), "two targets"),
        (lambda a, b, c: Flow(a >> step("a", outputs={"x": "x"})[0]), "Two different units"),
        (lambda a, b, c: Flow(a >> b, c), "Not reachable"),
        (lambda a, b, c: a * each(b, over="t"), "cannot be a reviewer"),
        (lambda a, b, c: a * a, "Both sides"),
        (lambda a, b, c: (a * b).limit(0), "at least one round"),
        (lambda a, b, c: step("bad name"), "Invalid name"),
        (lambda a, b, c: step("x", outputs={"x": "../x"}), "inside the workspace"),
        (lambda a, b, c: Flow(a >> Merge()).validate(), "only works inside"),
    ],
)
def test_mistakes_fail_before_running(build, message):
    with pytest.raises(FlowError, match=message):
        build(*units("a", "b", "c"))


def test_artifacts_must_exist_on_every_route():
    make = step("make", outputs={"spec": "spec.md"})[0]
    use = step("use", inputs=["spec"])[0]
    Flow(make >> use).validate()
    Flow(use).validate({"spec": "inline"})
    with pytest.raises(FlowError, match="'use' needs spec"):
        Flow(make >> use, make - "blocked" >> use).validate()
    with pytest.raises(FlowError, match="'use' needs spec"):
        Flow(use >> make).validate()
    # A loop back from later work does not lose what was already produced.
    again = Human("again")
    Flow(make >> use >> again, again - "revise" >> use).validate()
    Flow(make * Human("ok") >> use).validate()


def test_chains_nest_and_render():
    a, b, c = units("a", "b", "c")
    flow = Flow((a >> b) * c >> each(Check("t", "true"), over="tasks", isolation="shared"))
    text = flow.to_mermaid()
    assert "each task in tasks" in text and "-. revise .->" in text
    assert flow.entry.worker.units.keys() == {"a", "b"}
