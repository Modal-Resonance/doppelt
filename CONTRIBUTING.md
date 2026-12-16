# Contributing to Doppelt

Thanks for helping improve Doppelt. Bug reports, documentation fixes and code are all welcome.

- **Bugs and ideas**: open an [issue](https://github.com/Modal-Resonance/doppelt/issues). For a
  bug, include the doppelt version (`doppelt version`), the database and its version, and the
  config with credentials and keys removed.
- **Security problems**: don't open an issue. Follow [SECURITY.md](SECURITY.md) instead.
- **Code**: for anything bigger than a small fix, open an issue first, so we can agree on the
  approach before you spend time on it. Then send a pull request against `main`, with tests for
  the change and an entry in `CHANGELOG.md` under `[Unreleased]`.

Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Setup

- Install [uv](https://docs.astral.sh/uv/); it manages the virtual environment, dependencies,
  and the Python interpreter itself, so no separate Python install or asdf plugin is needed.
- Run `uv sync` to create the virtualenv and install dependencies.
- Run `uv run pre-commit install` once to install the git hooks:
  - On `git commit`: `ruff check`, a `ruff format --check` of the staged files, and `mypy`.
  - On `git push`: the same checks again. The push is aborted if any of them fail.
- To run `doppelt` from the source tree, prefix it with `uv run`:
  ```
  uv run doppelt validate --config examples/example.yaml
  uv run doppelt execute --dry-run --config examples/example.yaml
  ```

## Checks

CI runs `ruff check`, `mypy` and the tests on every push to `main` and on every pull request.
Run them before you push:

- **Lint, format and type checks**, the same ones the git hooks run. These commands work whether
  or not the hooks are installed:
  ```
  uv run pre-commit run               # on the staged files
  uv run pre-commit run --all-files   # on every file
  ```
- **Tests**, which the hooks leave out because they take longer:
  ```
  uv run pytest
  ```
  The PostgreSQL and MySQL tests start their databases in containers with
  [Testcontainers](https://testcontainers.com/), so they need Docker or Podman. Podman needs its
  Docker-compatible socket turned on once, with `systemctl --user enable --now podman.socket`, and
  `DOCKER_HOST` set to `unix:///run/user/$(id -u)/podman/podman.sock`.
- **Formatting**: if the format check fails, run `./scripts/format-changed.sh` to format only the
  Python files you've changed. Avoid `ruff format .`, which reformats the entire project.

## Documentation

The documentation site lives in `docs/` and is built with [Docusaurus](https://docusaurus.io/).
To preview it while you edit it:

```
cd docs
npm install
npm start
```

The site is served at `http://localhost:3000/doppelt/` and reloads when you save a file. To see
the site as GitHub Pages will serve it, run `npm run build && npm run serve` instead.

The site keeps one copy of the docs for each minor version, such as `0.1` for every 0.1.x release,
and readers pick a version from the navbar:

- `docs/docs/` holds the docs of the next release. Edit these when you change doppelt. The local
  preview shows them as "Next (unreleased)". The published site leaves them out, since it is only
  deployed when a release is made.
- `docs/versioned_docs/version-X.Y/` holds the docs of the `X.Y.*` releases. Edit these to fix a
  mistake in them, or to add the doc changes of a patch release.

When the list of versions grows long, remove the old ones that no longer matter: delete them from
`docs/versions.json`, and delete their folder in `docs/versioned_docs/` and their file in
`docs/versioned_sidebars/`. Their docs stay readable on GitHub, in `docs/docs/` at the release tag.

Each way of running the site shows different versions:

- `npm start` opens on the latest release, not on the docs you are editing. To see your changes to
  `docs/docs/`, pick "Next (unreleased)" in the version menu at the top right, or open a page under
  `http://localhost:3000/doppelt/docs/next/`.
- `npm run build && npm run serve` shows only the released versions, as the published site does,
  so changes to `docs/docs/` never appear there.
- Changes to `docs/docs/` reach the published site only when a release copies them into a new
  version.

The documentation is hosted on GitHub Pages at
[modal-resonance.github.io/doppelt](https://modal-resonance.github.io/doppelt/). The `Publish`
workflow deploys it at the end of every release, once the package is on PyPI. To deploy without a
release, for example after fixing a mistake in the docs of a released version, run the `Docs`
workflow by hand from the Actions tab.

## Releasing

Releases are published to [PyPI](https://pypi.org/project/doppelt/) and to GitHub Releases by the
`Publish` workflow, which runs when a `v*` tag is pushed. The workflow publishes to TestPyPI first,
and then needs a maintainer's approval before it publishes to PyPI. To release version `X.Y.Z`:

1. Set `version = "X.Y.Z"` in `pyproject.toml` and run `uv lock`.
2. In `CHANGELOG.md`, rename the `## [Unreleased]` section to `## [X.Y.Z] - YYYY-MM-DD`, add a new
   empty `## [Unreleased]` section above it, and update the links at the bottom of the file.
3. For the first release of a minor or major version (`X.Y.0`), copy the docs into a new docs
   version:
   ```
   cd docs
   npm run docusaurus docs:version X.Y
   ```
   A patch release uses the existing `X.Y` docs version. If it changes the docs, make the same
   changes in `docs/versioned_docs/version-X.Y/`.
4. Commit these changes on `main` and push them.
5. Tag the commit and push the tag:
   ```
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```
6. The `Publish` workflow runs the checks and tests, builds the package and uploads it to
   [TestPyPI](https://test.pypi.org/project/doppelt/).
7. **The workflow then stops and waits for approval.** Nothing reaches PyPI until a required
   reviewer of the `pypi` environment approves it. Use the pause to try the package from TestPyPI,
   for example on the oldest supported Python:
   ```
   uvx --python 3.11 --index-url https://test.pypi.org/simple/ \
     --extra-index-url https://pypi.org/simple/ --index-strategy unsafe-best-match \
     doppelt==X.Y.Z version
   ```
   TestPyPI doesn't have doppelt's dependencies, so they come from PyPI. The `unsafe-best-match`
   strategy lets uv pick each package from whichever index has the best version.
8. Approve it: open the `Publish` run in the Actions tab, select **Review deployments**, tick
   `pypi` and approve. The workflow uploads the package to PyPI, publishes the GitHub release and
   deploys the docs.

A version can be uploaded to PyPI and to TestPyPI only once:

- If the workflow fails before the TestPyPI upload, delete the draft release if there is one, fix
  the problem, move the tag to the fixed commit and push it again.
- If the package on TestPyPI turns out to be broken, reject the deployment. The version can't be
  uploaded again, so fix the problem and release it under the next version number.
- If a job after the PyPI upload fails, re-run it from the Actions tab.
