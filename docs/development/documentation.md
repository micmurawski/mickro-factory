# Maintain these docs

The documentation is plain Markdown in `docs/`, read on GitHub. There is no site generator, build
step or configuration: [`docs/index.md`](../index.md) is the table of contents, and every page links to
the others with relative links.

## Keep one home for each topic

- `concepts.md`: the concept overview and glossary, kept in step with the code.
- `concepts/`: longer explanations of how related concepts fit together.
- `start/`: installation and one end-to-end tutorial.
- `guides/`: how to complete a task with the current public API.
- `reference/`: every command, option, public name, harness, sandbox and file, in tables.
- `examples/`: a short map to the runnable files in `examples/` and the README's recipes.
- `development/`: contributing, releases, and this page.

Add a new page to the contents in `docs/index.md`. Avoid copying whole guides into the README; the
README is a short introduction that links here.

## Conventions

- Titles say what the page helps with ("Split work into tasks"); reference pages are named after what
  they describe ("CLI").
- Lines wrap at about 100 characters. Code blocks name their language (`python`, `sh`, `text`).
- Use relative links within the docs, and relative links to source files (`../../src/mickro_factory/starters/sdlc/factory.py`).
- Label commands that call models, and state what a page needs before it starts.
- Every option, default and behaviour comes from the code, which wins over older text. When the code
  changes, update the reference page and the guide that covers it in the same commit.
- Never publish credentials, local paths, run output or transcripts.

## Check before committing

Python snippets should at least import and build their flow without running agents. `fac check` on a
saved snippet does both, and so does `Flow.validate()`. For command-line help, compare
[the CLI reference](../reference/cli.md) with `fac <command> --help`.

To find broken links, check that every relative link's target exists:

```sh
python3 - <<'PY'
import glob, os, re
for page in glob.glob("docs/**/*.md", recursive=True):
    for target in re.findall(r"\]\(([^)#\s]+)", open(page).read()):
        if "://" not in target and not os.path.exists(os.path.join(os.path.dirname(page), target)):
            print(f"{page}: {target}")
PY
```
