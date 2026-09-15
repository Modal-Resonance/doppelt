---
id: dev-setup
title: Dev Setup
sidebar_position: 1
---

# Dev Setup

## Prerequisites

You need [uv](https://docs.astral.sh/uv/), which manages the virtual environment,
dependencies, and Python interpreter itself:

```bash
git clone https://github.com/Modal-Resonance/doppelt.git
cd doppelt
uv sync
```

Verify the setup:

```bash
uv run pytest
```

## Documentation

The documentation site lives in the `docs/` directory and is built with [Docusaurus](https://docusaurus.io/).

Start a local preview server:

```bash
cd docs
npm install
npm start
```

The site is served at `http://localhost:3000/doppelt/`.

## Documentation versions

The site keeps one copy of the docs for each release, and readers pick a version from the navbar:

- `docs/docs/` holds the docs of the next release. Edit these when you change doppelt. The local
  preview shows them as "Next (unreleased)". The published site leaves them out, since it is only
  deployed when a release is made.
- `docs/versioned_docs/version-X.Y.Z/` holds the docs as they were when `X.Y.Z` was released. Edit
  these only to fix a mistake in the docs of that release.

Making a release copies `docs/docs/` into a new version. The release steps in `CONTRIBUTING.md`
include this.

## Deploying the docs

The documentation is hosted on GitHub Pages at
[modal-resonance.github.io/doppelt](https://modal-resonance.github.io/doppelt/). The `Publish`
workflow deploys it at the end of every release, once the package is on PyPI.

To deploy without a release, for example after fixing a mistake in the docs of a released version,
run the `Docs` workflow by hand from the Actions tab.
