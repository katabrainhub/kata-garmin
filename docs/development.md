# Development

Python 3.11 or later, standard library only. The package is `src/kata_garmin`;
`bin/kata-garmin.py` runs it from a checkout or a plugin's folder. Started by
an older `python3` (macOS's own is 3.9), it hands over to a newer Python it
finds: Homebrew's, python.org's or uv's.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests use synthetic data only: a miniature export in Garmin's formats,
and a local fake of the API.

CI runs them on Python 3.11 and 3.14 and scans the whole history for
secrets (`.github/workflows/tests.yml`).

## Building

- `./build.sh [FILE]`: the CLI as one file (a Python zip application).
- `./build-mcpb.sh [FILE]`: the Claude Desktop extension, on Desktop's uv
  runtime.

## Changes

`main` takes changes only through pull requests whose checks pass (the
tests on both Python versions and the secret scan): Claude Code and Codex
install from it.

## Releasing

```sh
./release.sh 0.9.1            # --dry-run to check only
```

It checks the tree, sets the version everywhere, runs the tests, merges a
release pull request once its checks pass, and pushes the tag; CI then tests once more, builds the
Claude Desktop extension and publishes the GitHub release with it. A
denylist (`KATA_GARMIN_DENYLIST`) refuses personal text in the changes. An
executable `~/.config/kata-garmin/rollout` (or `KATA_GARMIN_ROLLOUT`) runs
last with the version: this machine's own updates. Settings can live in
`~/.config/kata-garmin/release.env`.
