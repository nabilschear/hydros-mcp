# Changing things on the controller

HYDROS's API has three write calls, and the write tools use exactly those:
set an override on an output, clear one override, and send an output a one-off
command (which is also how the operating mode is switched). Nothing here can
change schedules, settings, alert limits or how an output is configured, and
nothing can clear every override at once; the API reference lists no calls for
those.

**It only works with a write key.** A device key is read or write from the
moment it's created. A **Read only** key gets a refusal from HYDROS and
nothing changes; the tool says so and explains the fix. To move from reading
to writing, make a new device key with write access in the HYDROS app, save
it in place of the old one on the server's page, and revoke the old key.

**The key is the whole choice.** The server has no second switch: each
person picks read or write when they make their key in the HYDROS app, and
that is what Claude gets. HYDROS's API has no read call that says which kind
a key is, and the server never sends a change to find out. It learns it from
HYDROS's answer the first time that person asks for a change: accepted means
a write key, "this device key is read-only" means a read key. From then on
the app page shows which it is, the admin page shows it beside each
person, and a key known to be read-only is refused by the server itself
without another call to HYDROS. Saving a replacement key starts over. To go
back to reading only, replace a write key with a Read only one and revoke the
old key in the app.

**Read this before you make a write key.** CoralVue's API reference says
overrides are applied *without the controller's own safety checks*, and that
an incorrect override may damage equipment or harm livestock. An override
also has no end time: the output ignores its schedule and automatic control
until the override is cleared, here or in the HYDROS app. A heater forced on,
or a return pump forced off and forgotten, is a real risk to a tank.

What the server does about that:

- Every write tool is marked as one that changes things, so Claude's apps
  can ask you before each call. If the app offers to always allow these
  tools, leaving it on "ask each time" is strongly recommended.
- Before anything is sent, the request is checked against what the controller
  itself reports can be controlled: the output must exist (by its exact name
  or key), an on/off output only takes true or false, a level must be inside
  the output's range, and a command must be one the output lists. Anything
  else is refused without calling HYDROS.
- A write is sent once and never retried. The tool waits about five seconds
  for the controller to confirm and reports whether it did. An override sent
  while the controller is offline is held by HYDROS and applied when it
  reconnects; a command or mode change sent while it's offline is dropped.
- One output per call, and a person's write key only ever reaches that
  person's own controller.
- Each person can send at most 6 changes a minute and 30 an hour (set with
  `WRITE_LIMIT_PER_MINUTE` and `WRITE_LIMIT_PER_HOUR`; 0 switches a limit
  off). Past that the server refuses without calling HYDROS, so an AI assistant
  stuck in a loop can't keep switching equipment. Clearing an override is
  never limited, because it hands the output back to its own schedule.
- Every attempt is written to the log (see [What the logs hold](security.md#what-the-logs-hold)), so you can
  see afterwards what was changed, by whom and whether the controller
  confirmed it.
- The server's instructions tell Claude to change something only when you ask
  for that change, never because of text it read in a log or an event.

**To run the server strictly read-only**, set `WRITE_TOOLS=off`. The four
write tools then aren't offered at all, even to people with a write key:

```bash
gcloud run services update hydros-mcp --region=us-west1 --update-env-vars=WRITE_TOOLS=off
```

(`deploy/setup.sh` also asks, so a later rerun keeps your choice.) Level
values use HYDROS's own scale, which the API reference doesn't name; where an
output's range is 0 to 10000 it appears to be hundredths of a percent.

---

[Back to the README](../README.md)
