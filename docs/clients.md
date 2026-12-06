# Clients

One package serves every client: the skills (`skills/`) and the MCP server
(`garmin mcp`). All copies on a machine share one settings file
(`~/.config/kata-garmin/garmin.conf`) and one store.

## Claude Code

A plugin: the skills and the MCP server.

```
/plugin install kata-garmin --marketplace katabrainhub/kata-garmin
```

On Claude Code before 2.1.275, add the marketplace first
(`/plugin marketplace add katabrainhub/kata-garmin`), then
`/plugin install kata-garmin@kata-garmin`. It asks for your Garmin Personal
API key: Claude Code keeps it in the system keychain and hands it to the
plugin's server as `GARMIN_TOKEN` when it starts it. You can skip it and use
`garmin auth set` instead, which keeps it in the keychain for every copy.
`/plugin update kata-garmin@kata-garmin` (or `claude plugin update`) brings
new releases; restart Claude Code to load them.

## Claude Desktop and Cowork

**The extension** is the simple way for Claude Desktop, which Cowork uses
too. Each GitHub release carries `kata-garmin-<version>.mcpb`, built by CI
from the tagged commit; open it and Desktop installs it, asking for the
Garmin Personal API key (optional, kept in the system keychain).
`./build-mcpb.sh` builds one from a checkout.

- **No Python needed:** it runs on Desktop's uv runtime, which provides
  Python 3.11 or later itself.
- **One store:** it reads the same settings (`~/.config/kata-garmin`) and
  store as kata-garmin's other installs on the machine.
- **Updates:** open the next version's file, then restart Desktop. macOS
  only so far.
- **Check a download** before opening it: each release's `.mcpb` comes with
  signed build provenance, showing it was built by this repository's release
  workflow from the tagged commit, and with its SHA-256:

  ```sh
  gh attestation verify kata-garmin-<version>.mcpb --repo katabrainhub/kata-garmin
  shasum -a 256 -c kata-garmin-<version>.mcpb.sha256
  ```

**Or a config entry,** with a Python 3.11 or later already on the machine.
Quit Desktop, then:

```sh
./install.sh desktop ~/.local/share/kata-garmin/garmin
```

- **The CLI** is installed at that path, and a `garmin` entry is added to
  Desktop's config beside the other servers.
- **Python:** Desktop starts servers without your shell's PATH, so the entry
  names a Python 3.11 or later by its absolute path.
- **`./install.sh desktop --remove`** takes the entry out again (Desktop
  quit first). Use the entry or the extension, not both: with both, Desktop
  lists every tool twice.

**On macOS,** a store on an external drive makes Desktop ask, once, for
access to removable volumes.

## Codex

```sh
codex plugin marketplace add katabrainhub/kata-garmin
codex plugin add kata-garmin@kata-garmin
```

`codex plugin marketplace upgrade kata-garmin` fetches new releases. Codex
has no field for the key: store it with `garmin auth set`, or set
`GARMIN_TOKEN` in the environment Codex starts from. Codex reads the same
skills, and starts the server from the plugin's folder.

## OpenClaw

```sh
openclaw plugins install kata-garmin --marketplace katabrainhub/kata-garmin --accept-capabilities
openclaw plugins update kata-garmin --accept-capabilities     # later releases
```

The repository is a Claude-compatible marketplace, which OpenClaw installs
from (as a bundle; a plain `git:` source expects an npm package). Its tools
appear as `garmin__status`, `garmin__daily`, and so on.

Then:

- **Settings and the key** come from files under the gateway's home folder:
  OpenClaw gives a plugin's MCP server only `HOME`, `PATH` and a few basic
  variables, never the gateway's own secrets. Run `garmin setup` and
  `garmin auth set` as the gateway's user. Without a keychain, the key goes
  in `~/.config/garmin/connect-personal-api-key` (0600).
- **The store** can be seeded from a snapshot of another one (`VACUUM INTO`)
  or loaded from an export in that environment.
- **The scheduled reviews** (daily, weekly, monthly) call the garmin tools:

  ```sh
  openclaw/install-jobs.sh --to <chat id> --tz Area/City [--openclaw "openclaw"]
  ```

- **After an update,** restart the gateway, or stop the running
  `kata-garmin.py mcp` processes: the gateway keeps the servers it started,
  with the code they started with, and a newer store is refused by an
  older server.

## A terminal

`bin/garmin` runs from a checkout or from a plugin's folder.
`./install.sh cli ~/.local/bin/garmin` installs the CLI as one file, with
Garmin's FIT SDK beside it; `./install.sh skills DIR` copies the skills for
an agent without plugin support (it also needs `garmin mcp`). The live
dashboard, `garmin dashboard`, runs from this command: Claude Desktop's
extension does not install one.

## With KataBrain

- **Goals and plans:** a goal's notes can name a page in the brain
  (`brain: training/marathon-plan`); an agent with KataBrain's memory skill
  reads it before judging progress.
- **In KataBrain,** list `vl-convert`, `vl-convert-licenses` and `garmin.d` in
  the agent tools folder's `.backupignore`: KataBrain v0.2.5 and later then
  leave those re-downloadable files out of its backups. The agent's own store
  lives in its volume, which KataBrain's backups include.
