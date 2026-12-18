# Package releases

The `Release` workflow ([`.github/workflows/release.yml`](../../.github/workflows/release.yml)) publishes
to PyPI when a version tag such as `v0.3.0` is pushed. It runs the whole `CI` workflow first, then
checks that the tag equals `v` plus the version in `pyproject.toml`, builds the wheel and source
distribution, validates them with `twine check --strict`, and uploads them. Pushes to `main` and pull
requests run `CI` only and never publish.

## One-time setup

1. Create the GitHub environment `pypi`. Restrict deployments to version tags (`v*`) and optionally
   require a reviewer.
2. In PyPI, add a GitHub trusted publisher for the project `mickro-factory` with the repository's
   owner and name, the workflow filename `release.yml`, and the environment `pypi`.

No API token is stored: PyPI trusts the workflow directly
([trusted publishing](https://docs.pypi.org/trusted-publishers/)). The publishing job only downloads
the checked build and uploads it; it does not check out or run project code.

## Release

1. Update `project.version` in `pyproject.toml`.
2. Update `metadata.version` in [`src/mickro_factory/skill/SKILL.md`](../../src/mickro_factory/skill/SKILL.md)
   to the same version, and the sentence in its body that names it (see below).
3. Run the tests, commit, and push to `main`.
4. Tag that commit and push the tag:

```sh
git tag -a v0.3.0 -m "mickro-factory 0.3.0"
git push origin v0.3.0
```

Replace `0.3.0` with the new version. If the tag and the version differ, the build fails before
anything is uploaded. Optionally publish GitHub release notes for the tag with
`gh release create v0.3.0 --verify-tag --generate-notes`; this does not affect PyPI.

## The skill is versioned with the library

The Claude Code skill in `src/mickro_factory/skill/` ships inside the package (it is in
`[tool.setuptools.package-data]`), and `fac skill` compares an installed copy's version with it. So its
version must always be the package's. `tests/test_skill.py` fails otherwise: it checks that

- `SKILL.md` starts with `name: mickro-factory` and a `description`;
- its `metadata.version` equals `project.version` in `pyproject.toml`;
- its body says `mickro-factory <version>`;
- every file in the skill directory is covered by the package data patterns.

Bump both versions in the same commit.

## Local validation

```sh
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

Build into a clean `dist/` so old distributions cannot be uploaded by accident.

## Failed uploads

Check the `publish` job for trusted-publisher or environment errors. Correct the setup and rerun the
failed workflow when no files were uploaded. PyPI files are immutable: a published version cannot be
replaced, so for changed content increase the version and tag again.
