# Contributing

Thanks for helping make web development less irrational!

## Setup

```console
$ python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
$ pip install -e ".[dev,docs,browser]"
$ playwright install chromium                         # optional: real-browser tests
```

## Checks

Every change should pass:

```console
$ pytest --cov                   # CI requires >= 90%, branches included (--ignore=tests/browser skips the browser)
$ ruff check . && ruff format --check .
$ mypy                           # strict
$ npx --yes eslint@10.12.0 src/rational/static   # the browser runtime; installs nothing here
$ python -m sphinx -W -b html docs docs/_build/html
```

## Guidelines

- Keep the core small. A feature that can live in user code or an optional module should.
- Every behaviour change needs a test; security-relevant code needs a test for the *attack*,
  not only the happy path.
- Public API changes need docs (`docs/`) and a `CHANGELOG.md` entry under *Unreleased*.
- A new component, or a new look, needs a preview in `docs/gallery.rst`. `.. live::` (`docs/_ext/live.py`) runs the code
  under it and shows the page. Sphinx does not see that a component changed: build with `-E` to draw all previews again.
- Performance claims need a benchmark (`benchmarks/run.py`).
- Write code that reads like the code around it.

## Releasing (maintainers)

1. Start these workflows by hand (*Actions*, *Run workflow*) and read what they say. They are not part of CI, because they
   take long or need a key: *Screen readers* if a component changed, *Load test* if the server did, and *Stripe* if
   `rational.stripe` did, together with the list in `tests/stripe_api/by_hand.py`.
2. Move *Unreleased* entries in `CHANGELOG.md` under the new version and commit.
3. Tag `vX.Y.Z` and push the commit and tag together: `git push --atomic origin main vX.Y.Z`.
   The version comes from the tag (there is no version number to edit). The *Release* workflow
   builds, checks, and, once a maintainer approves the `pypi` environment, publishes to PyPI
   through trusted publishing. When it succeeds, the *Docs* workflow publishes the docs of that release.
