# kata-garmin

Your Garmin training and health history in a local store, and a plugin that
lets an AI agent answer questions about it and coach from it: skills plus an
MCP server for Claude Code, Claude Desktop and Cowork, Codex, OpenClaw and
other MCP clients.

*Not affiliated with or endorsed by Garmin.*

- **Your history,** from Garmin's bulk export: workouts and their original
  files, sleep, HRV, stress, Body Battery, readiness, training load and
  status, VO2max, race predictions, zones and FTP, records, hydration.
- **Kept current** from the official Garmin Connect Personal API, when a
  question needs newer data than the store holds.
- **A coach on top:** load and intensity against your own thresholds,
  recovery signals that speak up only when several line up, patterns over
  weeks, goals with their plans, and charts.
- **Local:** one SQLite file on your machine, readable only by you. Python
  3.11+, no dependencies.

## What you need

- **Your Garmin export:** Garmin Connect → Account → *Export Your Data*.
  Garmin emails a link when it is ready.
- **A Garmin Personal API key** (Garmin Connect → Settings → Personal API
  Token), to keep the store current. Optional: without it, answers stop at
  the export's last day.
- **Python 3.11 or later,** except for Claude Desktop's extension, which
  brings its own.

## Install

| Client | How |
|---|---|
| Claude Code | `/plugin install kata-garmin --marketplace katabrainhub/kata-garmin` |
| Claude Desktop, Cowork | Download `kata-garmin-<version>.mcpb` from [Releases](https://github.com/katabrainhub/kata-garmin/releases) and open it |
| Codex | `codex plugin marketplace add katabrainhub/kata-garmin`, then `codex plugin add kata-garmin@kata-garmin` |
| OpenClaw | `openclaw plugins install kata-garmin --marketplace katabrainhub/kata-garmin --accept-capabilities` |
| A terminal | `./install.sh cli ~/.local/bin/garmin` from a checkout |

Claude Code and Desktop ask for the API key and keep it in the system
keychain. Elsewhere, `garmin auth set` stores it there. Each client's
details, including OpenClaw's scheduled reviews: [docs/clients.md](docs/clients.md).

## First run

```sh
garmin setup --timezone Area/City                                 # this user's settings (--store PATH to choose the store's place)
garmin auth set                                                   # the API key, into the keychain
garmin setup --fit-sdk --accept-fit-license --renderer-download   # workout files and charts
garmin import ~/Downloads/<export folder or zip>
garmin status
```

Or ask the agent: it starts from `status` and says what is missing. The FIT
SDK, Garmin's library for workout files, may be used but not redistributed,
so `setup` downloads it; installing it accepts Garmin's FIT Protocol License.

## Ask it

- "How did my training go this week?"
- "Should I train hard today?"
- "Chart my HRV and resting heart rate for the last two months."
- "What happens to my sleep and HRV after hard days?"
- "Add my half marathon on April 11 as my A goal, target under 1:40."
- "How hard was yesterday's ride against my FTP?"

## What it covers

- **Workouts:** activities, laps, second-by-second samples from the original
  files, best efforts, intensity and training stress, structured workouts
  followed.
- **Recovery:** daily health, sleep and HRV, a day or a night through the
  hours, and `signals`: an alert only when resting heart rate, HRV,
  breathing, overnight stress and sleep score line up.
- **Training:** load and its ratio, intensity distribution, trends against
  a 60-day baseline, `patterns` over weeks, fitness markers, records.
- **Goals:** races and targets you set (`goal`), with weeks to go; a note
  can point an agent to a plan kept in a memory such as KataBrain.
- **Charts and reports:** dashboard presets; a week or season report as a
  card for a chat, a PDF for a phone and an HTML page for a laptop; and any
  other chart from a Vega-Lite spec.
- **A live dashboard:** `garmin dashboard` serves one to your browser, on
  your machine only: training, recovery, fitness, and each workout in
  detail.

Every command and option: [docs/commands.md](docs/commands.md). How the data
is imported, kept and backed up, and the settings: [docs/data.md](docs/data.md).

## Privacy

- **On your machine:** the store, its backups, workout files and charts,
  readable only by your user. Nothing else is collected, and there is no
  telemetry.
- **What leaves it:** calls to Garmin's API with your key (only to Garmin's
  own hosts, over HTTPS), and the one-time downloads `garmin setup` makes.
  What a tool returns to your agent reaches that agent's model provider,
  like anything else in the conversation.

More in [PRIVACY.md](PRIVACY.md). Security issues: [SECURITY.md](SECURITY.md).

## Development

Tests, building and releasing: [docs/development.md](docs/development.md).

## License

MIT ([LICENSE](LICENSE)). Garmin's FIT SDK and the chart renderer
([vl-convert](https://github.com/vega/vl-convert)) are downloaded by
`garmin setup` under their own licenses, never shipped here.
