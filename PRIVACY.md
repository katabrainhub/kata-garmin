# Privacy

kata-garmin is software you run yourself. Nobody else operates it, and it
sends nothing to its authors.

## What it keeps, and where

- **The store:** one SQLite file holding the Garmin data you import or it
  fetches. That covers workouts, daily health, sleep, HRV, stress, Body
  Battery, training metrics, zones, hydration and food you logged in Garmin
  Connect, and the goals you set. It is at `~/.local/share/kata-garmin/store.db`
  unless you choose another place.
- **Beside it:** the API's short-lived access token, backups (`backups/`),
  original workout files fetched from the API (`fit/`) and charts
  (`charts/`).
- **Private to your user:** these files are created readable by you only
  (0600), and so are the folders kata-garmin creates. A folder you choose
  keeps its own permissions. Nothing is encrypted at rest: keep the store
  and its backups where you trust the disk.
- **Your API key:** in the system keychain (macOS Keychain, or the Secret
  Service on Linux), or a file readable only by you. It is never printed or
  written to the store.

## What leaves your machine

- **Calls to Garmin's Personal API,** with your key, to fetch your own data.
  The key is sent only to Garmin's hosts over HTTPS.
- **One-time downloads** when you run `garmin setup`: Garmin's FIT SDK from
  PyPI, and the chart renderer from GitHub. They are pinned and checked
  against known hashes, and no data is sent.
- **Your agent's model provider.** When an agent (Claude, Codex, OpenClaw's
  model) uses kata-garmin's tools, what the tools return becomes part of
  that conversation and reaches the provider, under its own terms.
- **Nothing else.** No analytics, telemetry or crash reports. The
  dashboard (`garmin dashboard`) is served to your own browser on this
  machine, and its page loads nothing from elsewhere.

## Your control

- **Delete everything:** remove the store's folder (with its backups, `fit/`
  and `charts/`), and `garmin auth remove` to delete the key.
- **Offline:** `--offline` answers from the store without calling Garmin.
  Without an API key it never calls Garmin at all.
- **Memories:** goals can name a page in a memory such as KataBrain. The
  agent copies health data into a memory only when you ask it to.

Garmin's own privacy policy covers your data at Garmin:
<https://www.garmin.com/en-US/privacy/connect/policy/>.
