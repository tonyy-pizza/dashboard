# Dionysus — joputer dashboard

Frameless PyQt6 desktop dashboard. Two pieces, two very different data flows.

- **`collector.py`** — headless, standalone gatherer for the *read-only*
  panels: weather (Open-Meteo), CNN Fear & Greed, sector ETF performance
  (yfinance) and this week's calendar (a secret iCal feed). Writes everything
  **atomically** to `cache.json` (tmp file + rename).
- **`dashboard_widget.py`** — the window. It **never fetches remote data**. It
  watches `cache.json` with a `QFileSystemWatcher` (no polling) and re-renders
  on change; the ↻ button spawns `collector.py` through `CollectorRunner`.

The interactive panels break that flow on purpose. To Do, Habit Tracker,
Journal and Rough Notes are written **straight from the widget to their own
files** — a click has to show up immediately, and `cache.json` stays
collector-owned. Nothing about those panels goes through the watcher.

No Ollama anywhere. Local inference used to lock the machine up for ~5 minutes
on every refresh, so the Daily Briefing, AI-inferred To Do and Project Status
panels are gone, and so is the News RSS panel.

## Setup

Install into **the interpreter your startup shortcut uses**, not whatever `py`
happens to resolve to:

```
<that python> -m pip install -r requirements.txt
```

To find it: right-click the shortcut → Properties → Target. `python.exe` and
`pythonw.exe` inside one install share `site-packages`, so either answers for
both.

This matters because `py` is the Windows *launcher* — it runs whichever install
is registered as default, which need not be the one behind your shortcut. The
widget used to spawn the collector with a bare `py`, so the two halves of the
dashboard could end up on two separate sets of `site-packages`: a package
installed for one was invisible to the other, and the panel reported it as
unconfigured rather than uninstalled. The widget now spawns the collector with
its own interpreter, so one install covers everything.

`orgparse` reads and writes the journal datetree; `icalendar` and
`recurring-ical-events` parse the calendar feed. Both are optional in the same
way: if a package is missing, its panel now says which package and which
interpreter needs it, and the rest of the dashboard still starts.

Paths live in `paths.py`. They default to the real joputer locations and can
be pointed elsewhere with `DASHBOARD_DATA_DIR` / `DASHBOARD_NOTES_DIR` (that's
how the tests run off-machine).

## Calendar — one address per calendar

No Google API, no OAuth, no consent screen. The collector fetches `.ics` files
over HTTPS, so this works with any provider that publishes a private iCal
address. Until one is set, the Calendar panel shows the setup steps instead of
a week grid and nothing else is affected.

**An iCal address always covers exactly ONE calendar — never a whole
account.** This is the thing that catches people out: your Google sidebar is a
*view* over several calendars, and a feed is one of them. So a calendar that
sits happily in that sidebar — a shared team calendar, or an Outlook calendar
you routed into Google — does **not** appear in your own calendar's feed. Each
one you want on the dashboard needs its own address. They are merged into one
grid and de-duplicated, so an invite that lands on two of them is drawn once.

Where to get each address:

- **a Google calendar you own** — Settings → pick it under *Settings for my
  calendars* → **Integrate calendar** → **Secret address in iCal format**
  (ends in `/basic.ics`). Calendars under *Settings for other calendars* are
  subscriptions, not yours, and have no such row.
- **an Outlook/Exchange calendar** — publish it directly rather than routing
  it through Google: Outlook on the web → Settings → Calendar → **Shared
  calendars** → *Publish a calendar*, permission **Can view all details**,
  then copy the **ICS** link. Going direct avoids Google's re-fetch delay,
  which can run to hours.
- **a calendar someone else owns** — Google offers no secret address for it.
  Ask the owner for theirs (it is per-calendar, not per-account), or have them
  make it public and use the public iCal address.

Put them in **one** of two places:

- `ICAL_URLS` at the top of `calendar_feed.py` — a list of bare URLs or
  `("Label", "URL")` pairs, or
- `secrets\calendar_url.txt`, one calendar per line, each a bare URL or
  `Label = URL`. Blank lines and `#` comments are ignored.

The label is what the event popup shows under "calendar", so name them the way
you think of them.

**Anyone with one of those URLs can read that calendar.** Prefer
`calendar_url.txt`: `secrets\` is gitignored, so the address can't be
committed by accident, while `calendar_feed.py` is tracked. Regenerate the
address from the same settings page if one ever leaks.

The panel pages eight weeks either side of today with `‹ ›` — that window is
`WEEKS_BACK`/`WEEKS_AHEAD` in `calendar_feed.py`, and the widget still fetches
nothing: it only moves within the weeks the collector already wrote, stopping
dead at each end rather than wrapping. Widening it costs cache size and parse
time: 17 weeks of three busy calendars measured 374 KB and well under a second,
against 210 KB for the 9 weeks it used to hold. `MAX_EVENTS` bounds that cache
per feed across the whole window, so it has to be raised alongside the window. Weeks run
Sunday→Saturday (`week_bounds`, plus `_week_start_of_today` in the widget).

Recurring events, cancelled occurrences and multi-day all-day events are all
handled — `recurring-ical-events` expands the RRULEs across the window. One
unreachable calendar leaves the others on screen with a notice rather than
blanking the panel.

**If the panel looks stale, test the feed:**

```
py calendar_feed.py
```

It walks the same three steps the collector does — find the URL, fetch it,
parse it — says which one broke, and prints the week it would render. A 404
means the address was reset, a sign-in page means it's the public URL rather
than the secret one, and a clean pass means the feed is fine and the problem
is the collector not running. It never prints the URL itself, only a masked
form.

## Google ↔ Outlook two-way sync (`calendar_sync.py`)

Standalone from the dashboard. The Calendar panel above *reads* an ICS feed
for display; this script *writes* to both calendars, so it has its own
credentials, its own schedule, and its own log.

```
py -m pip install msal google-api-python-client google-auth-oauthlib

py calendar_sync.py --auth-google      # one browser sign-in
py calendar_sync.py --auth-outlook     # one device code
py calendar_sync.py --dry-run          # ← always do this first
py calendar_sync.py                    # for real
```

**What it does.** Primary calendar on each side. A rolling window of 7 days
back to 120 days forward, recomputed every run; anything outside it is left
alone entirely. Creates and edits propagate both ways. Edited on both sides
since the last run → the most recent edit wins, compared on Graph's
`lastModifiedDateTime` against Google's `updated`.

**What it deliberately doesn't do.**

- **Deletions never propagate.** Delete an event and its mirror stays put for
  you to remove by hand. A sync bug that deletes real calendar entries is
  worse than a stale copy.
- **Attendees are mirrored as text in the description, not as real
  attendees.** Everything travels — names, addresses, subject, description,
  location — but a mirrored copy never sends its own invitations. Without
  this, every work meeting would re-invite clients from your personal Gmail
  and every personal event would invite people from the work account.
- **Recurring events are synced as individual occurrences**, since both APIs
  expand them for us (`calendarView` on Graph, `singleEvents=True` on
  Google). Consequence: "this and all future events" isn't a single edit
  here — each affected occurrence updates itself on the next run instead.

**Setup — Microsoft.** You have Global Admin, so this is self-service:

1. portal.azure.com → Microsoft Entra ID → App registrations → New registration
2. Accounts in this organizational directory only; no redirect URI
3. Authentication → Advanced → **Allow public client flows: Yes**
4. API permissions → Microsoft Graph → Delegated → **Calendars.ReadWrite**
5. API permissions → **Grant admin consent for Agrotek**
6. Overview → put the ids in `graph_app.json`:
   `{"client_id": "…", "tenant_id": "…"}`
7. `py calendar_sync.py --auth-outlook` and enter the code it prints

It's a public client, so there is no client secret to store anywhere. The
refresh token is cached in `graph_token_cache.json` for unattended runs.

**Setup — Google.** A separate OAuth client from anything else here, because
this needs the read/write `calendar` scope: enable the Calendar API, create a
**Desktop app** OAuth client, save it as `gcal_sync_credentials.json`, then
`py calendar_sync.py --auth-google`.

**First run.** Nothing is tagged yet, so a plain first run would create a
second copy of every event already sitting in both calendars. Use
`--reconcile`, which links events that already exist on both sides —
identical title, identical start, unambiguous 1:1 — instead of duplicating
them. Ambiguous matches are skipped and sync normally.

```
py calendar_sync.py --dry-run --reconcile     # read the log before going on
py calendar_sync.py --reconcile               # once only
py calendar_sync.py                           # every run after that
```

Read the dry-run log properly before the second command. Every `link` line is
a claim that two events are the same thing; a wrong link welds two unrelated
events together, and unlike a duplicate it won't be obvious later. `--reconcile`
is only needed once — after the first real run everything carries markers, and
the scheduled task runs without it.

**Scheduling.** Task Scheduler on joputer, every 10 minutes:

```
schtasks /create /tn "Calendar sync" /sc minute /mo 10 ^
  /tr "pyw C:\Users\joey\dashboard-project-files\calendar_sync.py"
```

`pyw`, not `py` — the console launcher pops a terminal window on every run,
which on a 10-minute timer is maddening. `pyw` runs it windowless; the run
still lands in `calendar_sync.log` either way, so nothing is lost by not
seeing the console. To change the interval later:
`schtasks /change /tn "Calendar sync" /ri 5`, or fix an existing task's
window problem with
`schtasks /change /tn "Calendar sync" /tr "pyw C:\Users\joey\dashboard-project-files\calendar_sync.py"`.

Polling only — nothing listens on a port, nothing is exposed to the internet.

**Output.** `calendar_sync.log` gets one timestamped line per action
(created / updated / linked / failed, with the reason). `calendar_sync_status.json`
carries `last_run_utc`, `last_success_utc`, `last_error` and
`events_synced_count`; the dashboard's Calendar panel shows a
"synced 4m ago" line from it, picked up by the same `QFileSystemWatcher` as
everything else. A failed run keeps the previous `last_success_utc`, so the
panel can show both.

## Files

The scripts sit in the project root; everything they generate goes into one of
four folders beside them. **They're created automatically on the next run** —
`collector.py`, `calendar_sync.py` and the widget all call `paths.prepare()`
before touching anything — so you don't have to make them by hand, but the
names are:

```
C:\Users\joey\dashboard-project-files\
    *.py            the scripts (unchanged)
    fonts\          Inter + Fraunces, optional
    cache\          generated, safe to delete at any time
    data\           your content — back this one up
    secrets\        credentials, never commit
    logs\
```

| File | Folder | Owner | Notes |
|---|---|---|---|
| `cache.json` | `cache\` | collector | weather, greed, sectors, calendar |
| `calendar_sync_status.json` | `cache\` | calendar_sync | last run, last success, error, count |
| `todo.json` | `data\` | widget | text, priority tier, done flag, manual order |
| `habits.json` | `data\` | widget | name, goal, archived flag, completed days |
| `rough_notes.txt` | `data\` | widget | freeform panel (currently switched off) |
| `calendar_url.txt` | `secrets\` | you | the private iCal address |
| `gcal_sync_credentials.json` / `gcal_sync_token.json` | `secrets\` | you / Google | sync OAuth, read-write scope |
| `graph_app.json` / `graph_token_cache.json` | `secrets\` | you / Microsoft | sync app ids + token cache |
| `calendar_sync.log` | `logs\` | calendar_sync | one line per action |
| `dashboard_crash.log` | `logs\` | widget | only written if startup fails |
| `journal.org` | `doomnotes\` | widget **and Emacs** | org datetree, stays hand-editable |

**Your existing files move themselves.** Anything left in the project root
from the old flat layout is relocated on the next run, and each move is
printed. A file is only ever moved into an empty slot, so it can never
overwrite something newer.

Three things stay in the root because they aren't ours to move: `.git\`,
`.gitignore` and `__pycache__\`.

**`.tmp` files** are atomic-write scratch: each save writes one and renames it
over its target, which is what makes the write atomic. They deliberately don't
get their own folder — the rename is only atomic within a single directory.
One is only left behind when a write is killed part-way, and `paths.prepare()`
deletes any that are over an hour old on the next run, so they can't pile up.
Deleting them by hand is always safe.

### journal.org

Standard Doom `file+datetree` structure — the same one the `j` capture
template produces, so entries written here and entries written in Emacs are
the same thing:

```org
* 2026
** 2026-08 August
*** 2026-08-16 Sunday
**** Entry
:PROPERTIES:
:RATING: 7.3
:END:
body text…
```

Parsing goes through `orgparse`, and days are matched on the ISO date prefix
of the heading plus the nesting — not on org's full generated date string, so
`2026-08-16 Sunday`, `2026-08-16 Sun` and a bare `2026-08-16` all resolve to
the same day. Writing splices into the existing lines: today's entry is
updated in place rather than appended twice, and other captures, extra
properties and sub-headings under a day survive untouched.

## Panels

| Group | Panel | Source |
|---|---|---|
| today's items | Weather | Open-Meteo, current + H/L + hourly sparkline |
| today's items | Calendar | secret iCal feed, this week, read-only |
| today's items | To Do | `todo.json` — add, complete, delete, drag within a tier |
| today's items | Habit Tracker | `habits.json` — `[✓] today` per habit, or click any day in the year grid to backfill |
| today's items | Journal | `journal.org` — one entry/day, rating 1.0–10.0 |
| at a glance | Greed Index | CNN Fear & Greed |
| at a glance | Sector Analysis | S&P 500 + TSX sector ETFs, 1-day change |
| freeform | Rough Notes | `rough_notes.txt`, autosaved — **switched off**, see below |

Weather and Calendar share the top row at roughly 30/70 — the calendar is the
anchor of the group and gets the height and width to match. To Do and the
habit tracker share the next row, so the habit grid uses small dots sized to
fit a full year in a half-width column.

The wall clock lives in the title bar rather than in a panel of its own.

Rough Notes is switched off: `SHOW_ROUGH_NOTES = False` near the top of
`dashboard_widget.py`. The panel, its autosave and `rough_notes.txt` are all
still there and intact — flip the flag to True to bring the panel and its
"freeform" heading back.

## Look

Deep navy ground (`#0B1120`), panels `#141B2E` on `#232E47` borders, cream
text (`#F0E6D2`), white highlights, hard corners, lowercase panel titles.
**Fraunces** for titles, **Inter** for everything else, with tabular numerals
wherever numbers need to line up. Drop the `.ttf` files into a `fonts/` folder
next to `dashboard_widget.py` (Google Fonts, OFL) and they load at startup;
without them the widget falls back to installed serif/sans faces.

- https://fonts.google.com/specimen/Inter
- https://fonts.google.com/specimen/Fraunces

The app runs under Qt's Fusion style with a dark palette, set in
`theme.apply_app_style`. Windows' native style only half-honours stylesheets
on complex widgets — the rating spinner and the month dropdown come out with
light chrome otherwise.

## Run

```
py collector.py                      # populate/refresh cache.json
pythonw.exe dashboard_widget.py      # launch the widget (shell:startup target)
```

Windows quirks that are known to matter: the firewall stays disabled across
all three profiles after reboot, scripts are invoked with `py` (not
`python`), and autostart uses `pythonw` so nothing flashes a console.

**If the window doesn't appear at all**, `pythonw` has swallowed a startup
error. Run `py dashboard_widget.py` from a terminal to see it, or read
`dashboard_crash.log` next to the script — the widget writes the traceback
there and shows a dialog before giving up. The usual cause is a half-updated
folder: these modules import each other, so copy the whole set across rather
than only the file that changed.

## Tests

```
python -m pytest
```

277 tests, no display needed (Qt runs offscreen via `tests/conftest.py`).
They cover the org datetree round-trip, the JSON stores, iCal parsing
(recurrence, all-day spans, timezones), the sync engine (loop prevention,
conflict resolution, dry runs, first-run reconciliation) and the widget's
wiring — panels build, clicks reach the right file, and a `cache.json`
renders without blowing up. The sync tests use fake calendar sides, so they
never touch a real account.

## Refresh behaviour

The collector writes `cache.json` **twice per run**: weather, greed and the
calendar first, then the market data. The Yahoo fetch is 18 tickers and can
take minutes when it throttles — with a single write at the end, one slow
source meant nothing at all reached the dashboard when the widget's 300-second
timeout killed the run. The market fetch is also bounded
(`SECTOR_DEADLINE_SECONDS`), and past it the previous run's numbers are kept
rather than blanked.

The collector is re-run in the background on three occasions, all of them
*data* refreshes rather than polling — the widget still only repaints when
`QFileSystemWatcher` sees a new `cache.json`:

- **On a timer**, every `AUTO_REFRESH_MINUTES` (default 20), toggleable in
  the ⚙ menu.
- **At launch**, so a reboot doesn't leave last night's data on screen.
- **On wake**, so a machine that slept through the afternoon catches up
  immediately instead of waiting out the timer.

The last two only fire if `cache.json` is older than `STALE_CACHE_MINUTES`
(15), so restarting the widget twice in a row, or a two-minute nap, doesn't
kick off a pointless run. The status line names the reason — `refreshing
(after wake)…`.

Wake is detected by watching the wall clock in the existing one-second clock
tick: Qt timers don't fire while Windows is suspended, so a gap larger than
`WAKE_GAP_SECONDS` (90) means time passed without us running. That covers
sleep, hibernate and lid-close without hooking `WM_POWERBROADCAST`, and it
also catches a corrected system clock, which wants a refresh anyway.

**The sync is separate** — it's a scheduled task, so Windows decides when it
runs. After a reboot or a long sleep it simply resumes its 10-minute cadence,
which means up to one interval of delay. Two optional Task Scheduler settings
close that gap: tick **Run task as soon as possible after a scheduled start is
missed** (task → Settings tab), and/or add a logon trigger:

```
schtasks /create /tn "Calendar sync (logon)" /sc onlogon ^
  /tr "pyw C:\Users\joey\dashboard-project-files\calendar_sync.py"
```

Automatic runs (timer, launch, wake) also honour a floor of
`MIN_REFRESH_GAP_SECONDS` (60) between spawns, so nothing can produce a burst
of collector processes. The ↻ button is exempt.

The watcher watches the two files *other* processes write — `cache.json` and
`calendar_sync_status.json` — and never the directory they sit in, except
briefly when one of them doesn't exist yet. That folder also holds
`todo.json`, `habits.json`, `rough_notes.txt` and the temp files each atomic
save creates, all written by the widget itself; watching the directory meant
adding a single to-do re-read the cache and rebuilt four panels several times
over, which showed up as a stutter.

The other timers in the widget are the title-bar clock and the Rough Notes
autosave debounce.
