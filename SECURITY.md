# Security Policy

Doppelt reads credentials and encryption keys, and deletes and rewrites rows in production
databases. A vulnerability in it can expose or destroy data, so please report one privately, not in
a public issue.

## Supported versions

Doppelt is in its 0.x series. Security fixes go into the latest release only.

## Reporting a vulnerability

Report it through
[GitHub's private vulnerability reporting](https://github.com/Modal-Resonance/doppelt/security/advisories/new),
or by email to <daniel.perez@modalresonance.com>.

Please include:

- The doppelt version (`doppelt version`), and the database and its version.
- What an attacker could do, and the steps or config that show it. Remove real credentials and keys
  from the config first.

You will get a reply within a week. Once a fix is released, the vulnerability is published as a
GitHub security advisory, crediting you unless you prefer otherwise.
