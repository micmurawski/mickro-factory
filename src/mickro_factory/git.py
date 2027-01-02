"""The few git operations needed to isolate work in worktrees and integrate it."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from contextvars import ContextVar
from pathlib import Path

from .process import Completed, run_to_end

# The lock file of the current run, held by each git command while it works.
run_lock: ContextVar[Path | None] = ContextVar("run_lock", default=None)


class GitError(RuntimeError):
    pass


_EXECUTABLE_CONFIG = re.compile(
    r"^(?:filter\.(.+)\.(?:clean|smudge|process|required)|"
    r"merge\.(.+)\.driver|diff\.(.+)\.(?:command|textconv))$",
    re.IGNORECASE,
)
_EXECUTABLE_CONFIG_GIT_REGEX = (
    r"^filter\..*\.(clean|smudge|process|required)$|"
    r"^merge\..*\.driver$|^diff\..*\.(command|textconv)$"
)


def safe_git_options(cwd: Path) -> list[str]:
    """Disable configured Git drivers before reading workspace files.

    A repository's .gitattributes can select any configured clean, smudge,
    process, merge, or diff driver. Keep ordinary Git config such as identity,
    but blank every configured driver for this invocation.
    """
    configured = subprocess.run(
        ["git", "config", "--name-only", "--get-regexp", _EXECUTABLE_CONFIG_GIT_REGEX],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    names: set[tuple[str, str]] = set()
    for key in configured.stdout.splitlines():
        match = _EXECUTABLE_CONFIG.fullmatch(key)
        if match:
            if match.group(1):
                names.add(("filter", match.group(1)))
            elif match.group(2):
                names.add(("merge", match.group(2)))
            elif match.group(3):
                names.add(("diff", match.group(3)))

    options = [
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "gc.auto=0",
        "-c",
        "diff.external=",
    ]
    for kind, name in sorted(names):
        if kind == "filter":
            options.extend(
                (
                    "-c",
                    f"filter.{name}.clean=",
                    "-c",
                    f"filter.{name}.smudge=",
                    "-c",
                    f"filter.{name}.process=",
                    "-c",
                    f"filter.{name}.required=false",
                )
            )
        elif kind == "merge":
            options.extend(("-c", f"merge.{name}.driver="))
        else:
            options.extend(
                (
                    "-c",
                    f"diff.{name}.command=",
                    "-c",
                    f"diff.{name}.textconv=",
                )
            )
    return options


class NestedRepository(GitError):
    """The workspace contains another repository, which is not safe to inspect."""


async def _git(cwd: Path, *args: str, ok: tuple[int, ...] = (0,)) -> Completed:
    # Hooks and configured Git drivers may name programs from agent-writable files.
    # Submodules are never looked into: their config, which an agent can edit, may name programs too.
    safe = safe_git_options(cwd)
    safe += ["-c", "diff.ignoreSubmodules=all", "-c", "submodule.recurse=false"]
    result = await run_to_end(["git", *safe, *args], cwd=cwd, lock=run_lock.get())
    if result.code not in ok:
        raise GitError(f"git {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result


async def head(cwd: Path) -> str:
    return (await _git(cwd, "rev-parse", "HEAD")).stdout.strip()


async def require_root(path: Path) -> None:
    try:
        top = (await _git(path, "rev-parse", "--show-toplevel")).stdout.strip()
        await head(path)
    except GitError as exc:
        raise ValueError(f"{path} is not a git repository with a commit; pass isolate=False to run in place") from exc
    if Path(top).resolve() != path.resolve():
        raise ValueError(f"workspace must be the repository root: {top}")


async def is_dirty(cwd: Path) -> bool:
    return bool((await _git(cwd, "status", "--porcelain")).stdout)


async def add_worktree(source: Path, path: Path, branch: str) -> None:
    """Create a worktree on a new branch at source's HEAD, or reuse it when resuming."""
    ready = path.with_name(f"{path.name}.ready")
    if ready.exists():
        await unlock(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # Interrupted while checking out: missing files would look like deletions by the agent.
        await _git(source, "worktree", "remove", "--force", "--force", str(path), ok=(0, 128))
        shutil.rmtree(path, ignore_errors=True)
    await _git(source, "worktree", "prune")
    exists = (await _git(source, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", ok=(0, 1))).code == 0
    if exists:
        await _git(source, "worktree", "add", str(path), branch)
    else:
        await _git(source, "worktree", "add", "-b", branch, str(path), await head(source))
    ready.touch()


async def remove_run_worktrees(source: Path, directory: Path, run_id: str) -> None:
    """Remove only the worktrees and local branches owned by one factory run."""
    prefix = f"factory/{run_id}/"
    listing = await _git(source, "worktree", "list", "--porcelain")
    registered = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listing.stdout.splitlines()
        if line.startswith("worktree ")
    }
    root = (directory / "worktrees").resolve()
    for path in sorted(registered):
        if path != root and root not in path.parents:
            continue
        if path.exists():
            await _git(source, "worktree", "remove", "--force", str(path))
    await _git(source, "worktree", "prune")
    branches = await _git(source, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}")
    for branch in branches.stdout.splitlines():
        if branch.startswith(prefix):
            await _git(source, "branch", "-D", branch)


def _nested_repositories(cwd: Path, submodules: frozenset[str] = frozenset()) -> list[str]:
    found = []
    for directory, folders, files in os.walk(cwd):
        relative = str(Path(directory).relative_to(cwd))
        if relative in submodules:
            folders.clear()
        elif Path(directory) != cwd and ".git" in (*folders, *files):
            found.append(relative)
            folders.clear()
        elif ".git" in folders:
            folders.remove(".git")
    return found


async def _submodules(cwd: Path) -> frozenset[str]:
    """Paths HEAD records as submodules (gitlinks), such as a test fixture checked out with
    `git submodule update --init`. They keep the commit HEAD records: commit_all never stages them."""
    listed = (await _git(cwd, "ls-tree", "-r", "-z", "HEAD", ok=(0, 128))).stdout
    return frozenset(
        entry.split("\t", 1)[1] for entry in listed.split("\0") if entry.startswith("160000 ") and "\t" in entry
    )


async def unlock(cwd: Path) -> None:
    """Remove locks of a git command that was killed. Only for worktrees nothing else uses."""
    directory = (await _git(cwd, "rev-parse", "--absolute-git-dir")).stdout.strip()
    for lock in Path(directory).rglob("*.lock"):
        lock.unlink(missing_ok=True)


async def unlock_branches(cwd: Path, prefix: str) -> None:
    """The same for branches of this run, which live in the user's repository."""
    for lock in (await common_dir(cwd) / "refs" / "heads" / prefix).rglob("*.lock"):
        lock.unlink(missing_ok=True)


async def set_aside(cwd: Path, name: str) -> bool:
    """Return to the last commit, keeping any other changes in the stash."""
    if not await is_dirty(cwd):
        return False
    await _git(cwd, "stash", "push", "--include-untracked", "-m", name)
    return True


async def commit_all(cwd: Path, message: str) -> None:
    # Git reads a nested repository's own config, which can name programs to run here.
    submodules = await _submodules(cwd)
    if nested := _nested_repositories(cwd, submodules):
        raise NestedRepository(f"Remove the nested git repositories: {', '.join(nested)}")
    await _git(cwd, "add", "-A", "--", ".", *(f":(exclude,literal){path}" for path in sorted(submodules)))
    merging = (await _git(cwd, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", ok=(0, 1))).code == 0
    changed = (await _git(cwd, "diff", "--cached", "--quiet", ok=(0, 1))).code == 1
    if merging or changed:
        await _git(cwd, "commit", "-m", message)


async def conflicts(cwd: Path) -> list[str]:
    return (await _git(cwd, "diff", "--name-only", "--diff-filter=U")).stdout.splitlines()


async def unresolved(cwd: Path) -> list[str]:
    """Conflicted files that still contain markers."""

    def marked(name: str) -> bool:
        path = cwd / name
        return path.is_file() and b"<<<<<<< " in path.read_bytes()

    return [name for name in await conflicts(cwd) if marked(name)]


async def contains(cwd: Path, commit: str) -> bool:
    return (await _git(cwd, "merge-base", "--is-ancestor", commit, "HEAD", ok=(0, 1))).code == 0


async def merge(cwd: Path, commit: str) -> list[str]:
    """Merge commit into cwd; return conflicted files, left in place to be resolved."""
    result = await _git(cwd, "merge", "--no-edit", commit, ok=(0, 1))
    if result.code == 0:
        return []
    files = await conflicts(cwd)
    if not files:
        raise GitError(f"git merge failed: {(result.stderr or result.stdout).strip()}")
    return files


async def fast_forward(cwd: Path, commit: str) -> None:
    await _git(cwd, "merge", "--ff-only", commit)


async def common_dir(cwd: Path) -> Path:
    """The repository that a worktree belongs to."""
    return Path((await _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")).stdout.strip())


async def merge_base(cwd: Path, other: str) -> str:
    return (await _git(cwd, "merge-base", "HEAD", other)).stdout.strip()
