---
description: Check fresh-web (Python, cache, each search backend) and report problems
allowed-tools: Bash
---

Run the fresh-web self-check through the plugin's own launcher and show the output as is, then summarise which
backends are `ok`, cooling or failing, and what the user can do about it (see the Limitations section of the README).

- On Windows: `"${CLAUDE_PLUGIN_ROOT}\launcher\fresh-web.cmd" doctor`
- Otherwise: `"${CLAUDE_PLUGIN_ROOT}/launcher/fresh-web" doctor`

It exits with code 1 when a search kind has no working primary backend; that is a finding to report, not an error in
the command.
