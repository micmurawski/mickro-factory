import re
import subprocess
import sys
import tomllib
from glob import glob
from pathlib import Path

import pytest

from mickro_factory import skill
from mickro_factory.cli import main
from mickro_factory.scaffold import starters

ROOT = Path(__file__).resolve().parent.parent


def test_the_skill_has_the_version_of_the_library():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    text = (skill.SOURCE / "SKILL.md").read_text()
    assert re.match(r"---\nname: mickro-factory\ndescription: .+\n", text)
    assert skill.skill_version(skill.SOURCE) == project["version"]
    assert f"mickro-factory {project['version']}" in text  # the body says so too


def test_the_skill_is_packaged():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]
    files = {path.relative_to(skill.SOURCE.parent).as_posix() for path in skill.SOURCE.rglob("*") if path.is_file()}
    patterns = data["mickro_factory"]
    assert all(any(Path(name).match(pattern) for pattern in patterns) for name in files), files


def test_install_updates_and_reports_versions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    destination = tmp_path / ".claude" / "skills" / "mickro-factory"
    current = skill.skill_version(skill.SOURCE)

    assert main(["skill"]) == 0
    assert "Not installed" in capsys.readouterr().out

    destination.mkdir(parents=True)
    old = (skill.SOURCE / "SKILL.md").read_text().replace(f"version: {current}", "version: 0.0.1")
    (destination / "SKILL.md").write_text(old)
    (destination / "stale.md").write_text("from an older version")
    assert main(["skill"]) == 0
    assert "out of date" in capsys.readouterr().out

    assert main(["skill", "install"]) == 0
    assert f"0.0.1 -> {current}" in capsys.readouterr().out
    assert skill.skill_version(destination) == current
    assert not (destination / "stale.md").exists()


def test_install_leaves_other_folders_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    mine = tmp_path / ".claude" / "skills" / "mickro-factory"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("---\nname: something-else\n---\n")
    assert main(["skill", "install", "--project"]) == 2
    assert "holds something else" in capsys.readouterr().err
    assert (mine / "SKILL.md").read_text().startswith("---\nname: something-else")


def test_install_for_other_harnesses(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    shared, claude = (tmp_path / folder / "skills" / "mickro-factory" for folder in (".agents", ".claude"))
    current = skill.skill_version(skill.SOURCE)

    assert main(["skill", "install", "--harness", "codex", "--harness", "antigravity"]) == 0
    assert capsys.readouterr().out.count("for codex and antigravity") == 1  # they read the same folder
    assert skill.skill_version(shared) == current and not claude.exists()
    assert main(["skill"]) == 0
    out = capsys.readouterr().out
    assert "claude: Not installed" in out and f"codex and antigravity: Installed: {current}" in out

    old = (shared / "SKILL.md").read_text().replace(f"version: {current}", "version: 0.0.1")
    (shared / "SKILL.md").write_text(old)
    assert main(["skill", "install"]) == 0  # updates the copy there is, and adds none
    assert skill.skill_version(shared) == current and not claude.exists()

    (tmp_path / "project").mkdir()
    monkeypatch.chdir(tmp_path / "project")
    assert main(["skill", "install", "--project", "--harness", "codex"]) == 0
    assert skill.skill_version(tmp_path / "project" / ".agents" / "skills" / "mickro-factory") == current


def test_install_for_opencode(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    current = skill.skill_version(skill.SOURCE)

    assert main(["skill", "install", "--harness", "opencode"]) == 0
    assert capsys.readouterr().out.count("for opencode") == 1
    assert skill.skill_version(tmp_path / ".config" / "opencode" / "skills" / "mickro-factory") == current

    (tmp_path / "project").mkdir()
    monkeypatch.chdir(tmp_path / "project")
    assert main(["skill", "install", "--project", "--harness", "opencode"]) == 0
    assert skill.skill_version(tmp_path / "project" / ".opencode" / "skills" / "mickro-factory") == current


def test_check_validates_without_running(tmp_path, capsys):
    (tmp_path / "recipe.py").write_text(
        "from mickro_factory import Check, Flow, Step, Scripted, Reply\n"
        "work = Step('work', Scripted(lambda turn: Reply('done')), 'Do it', inputs=['idea'])\n"
        "factory = Flow(work >> Check('gate', 'false'), name='demo')\n"
    )
    home = str(tmp_path / "home")
    assert main(["--home", home, "check", str(tmp_path / "recipe.py"), "--input", "idea=x"]) == 0
    out, err = capsys.readouterr()
    assert "flowchart" in out and "demo: ok" in err
    assert not (tmp_path / "home").exists()  # nothing ran
    assert main(["--home", home, "check", str(tmp_path / "recipe.py")]) == 2
    assert "idea" in capsys.readouterr().err


def test_version_flag(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.startswith("fac ")


def test_new_copies_a_starter_that_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["new"]) == 0
    out = capsys.readouterr().out
    assert "Created factory/ from the sdlc starter" in out and "fac check factory/factory.py" in out
    folder = tmp_path / "factory"
    assert {"factory.py", "prompts", "plugin", "README.md"} <= {path.name for path in folder.iterdir()}
    assert (folder / "plugin" / ".claude-plugin" / "plugin.json").is_file()
    assert not list(folder.rglob("__pycache__"))
    assert main(["--home", str(tmp_path / "home"), "check", "factory/factory.py"]) == 0  # needs no inputs
    assert "sdlc: ok" in capsys.readouterr().err
    assert not (tmp_path / "home").exists()  # checking ran nothing

    assert main(["new"]) == 2  # never over an existing folder
    assert "already exists" in capsys.readouterr().err


@pytest.mark.parametrize("starter", starters())
def test_every_starter_works_on_its_own(tmp_path, monkeypatch, capsys, starter):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "--starter", starter]) == 0
    for name in re.findall(r"factory/[\w./-]*\w", capsys.readouterr().out):
        assert (tmp_path / name).exists(), name
    assert not [path for path in (tmp_path / "factory").rglob("*") if path.is_symlink()]
    command = [sys.executable, "-m", "mickro_factory", "check", "factory/factory.py"]  # its imports, not ours
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and f"{starter}: ok" in done.stderr, done.stderr


def test_every_starter_file_is_packaged():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]
    starters = skill.SOURCE.parent / "starters"
    files = [path.relative_to(skill.SOURCE.parent) for path in starters.rglob("*") if path.is_file()]
    files = [path for path in files if "__pycache__" not in path.parts]
    base = skill.SOURCE.parent
    packaged = {
        Path(found).relative_to(base) for p in data["mickro_factory"] for found in glob(str(base / p), recursive=True)
    }
    assert files and sorted(set(files) - packaged) == []
