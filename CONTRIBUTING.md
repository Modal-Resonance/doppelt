## Running Tests

- **Unit tests**:
  ```
  uv run pytest
  ```
- **Type check**, which CI also runs:
  ```
  uv run mypy
  ```

## Setup

- Install [uv](https://docs.astral.sh/uv/); it manages the virtual environment, dependencies,
  and the Python interpreter itself, so no separate Python install or asdf plugin is needed.
- Run `uv sync` to create the virtualenv and install dependencies.
- Run `uv run pre-commit install` once to install the git hooks, which run the same checks as CI:
  - On `git commit`: `ruff check`, a `ruff format --check` of the staged files, and `mypy`.
  - On `git push`: the same checks again. The push is aborted if any of them fail.
- To run the same checks by hand, without committing or pushing, use the commands below. They work
  whether or not the hooks are installed.
  ```
  uv run pre-commit run               # on the staged files
  uv run pre-commit run --all-files   # on every file
  ```
- Before committing, run `./scripts/format-changed.sh` to format only the Python files
  you've changed. Avoid `ruff format .`, which reformats the entire project.

## Releasing

Releases are published to [PyPI](https://pypi.org/project/doppelt/) and to GitHub Releases by the
`Publish` workflow, which runs when a `v*` tag is pushed. To release version `X.Y.Z`:

1. Set `version = "X.Y.Z"` in `pyproject.toml` and run `uv lock`.
2. In `CHANGELOG.md`, rename the `## [Unreleased]` section to `## [X.Y.Z] - YYYY-MM-DD`, add a new
   empty `## [Unreleased]` section above it, and update the links at the bottom of the file.
3. Copy the docs of the release into a new docs version:
   ```
   cd docs
   npm run docusaurus docs:version X.Y.Z
   ```
4. Commit these changes on `main` and push them.
5. Tag the commit and push the tag:
   ```
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

The workflow then runs the tests, checks that the tag matches the version in `pyproject.toml` and
that the docs have a version for it, and builds the package. It creates a draft GitHub release with
the built files and the changelog section of that version as its notes, publishes the package to
TestPyPI and then to PyPI, publishes the GitHub release, and finally deploys the docs.

A version can be uploaded to PyPI only once. If the workflow fails before the PyPI upload, delete
the draft release if there is one, fix the problem, move the tag to the fixed commit and push it
again. If a job after the PyPI upload fails, re-run it from the Actions tab.
