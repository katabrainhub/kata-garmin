# Security

## Reporting a vulnerability

Report it privately through GitHub: this repository's **Security** tab →
**Report a vulnerability**. Please do not open a public issue for it.

Include what is affected (version, client, platform), how to reproduce it,
and what an attacker could do. You will get an answer within a week.

## Scope

kata-garmin runs on your own machine and handles health data and a Garmin
API key. Reports are welcome about anything that could:

- expose the store, its backups or the key to another user or process;
- send the key or data anywhere other than Garmin's API;
- let a tool call (for example a chart spec, or an input crafted to reach
  the agent) write outside kata-garmin's folders, read local files or
  reach the network;
- let a web page, another machine or another user of this one read the
  dashboard that `garmin dashboard` serves;
- make the downloads `garmin setup` performs install something other than
  the pinned, hash-checked files.

Garmin's own services, and the agents and model providers that call
kata-garmin's tools, are out of scope; report those to their owners.

## Supported versions

The latest release. Fixes ship as a new release; update with your client's
plugin update, or by opening the new release's `.mcpb` in Claude Desktop.
