"""Calendar shaping — parsing a real .ics without going near the network."""

import datetime as dt
import sys
from zoneinfo import ZoneInfo

import pytest

import calendar_feed

# Every fixture below is written in Vancouver time, and the panel renders in
# the machine's timezone — so the tests pin the render timezone rather than
# depending on where they happen to run.
VANCOUVER = ZoneInfo("America/Vancouver")

WEEK_START = dt.date(2026, 8, 9)          # a Sunday
WEEK_END = dt.date(2026, 8, 15)           # the Saturday that closes it
THAT_WEEK = dt.date(2026, 8, 12)          # any day inside the week


def ics(*events):
    body = "\n".join(events)
    return ("BEGIN:VCALENDAR\n"
            "PRODID:-//Google Inc//Google Calendar 70.9054//EN\n"
            "VERSION:2.0\n"
            "CALSCALE:GREGORIAN\n"
            "X-WR-TIMEZONE:America/Vancouver\n"
            f"{body}\n"
            "END:VCALENDAR\n")


def timed(summary, start, end, extra=""):
    return (f"BEGIN:VEVENT\nDTSTART;TZID=America/Vancouver:{start}\n"
            f"DTEND;TZID=America/Vancouver:{end}\nSUMMARY:{summary}\n"
            f"{extra}END:VEVENT")


def all_day(summary, start, end, extra=""):
    return (f"BEGIN:VEVENT\nDTSTART;VALUE=DATE:{start}\n"
            f"DTEND;VALUE=DATE:{end}\nSUMMARY:{summary}\n{extra}END:VEVENT")


def days_of(payload):
    return {day["date"]: day["events"] for day in payload["days"]}


def collect(*events, today=THAT_WEEK, tz=VANCOUVER):
    return calendar_feed.collect_calendar(today=today, ics_text=ics(*events), tz=tz)


# ── week bounds ──────────────────────────────────────────────────────

@pytest.mark.parametrize("today,start", [
    (dt.date(2026, 8, 16), dt.date(2026, 8, 16)),   # the Sunday itself
    (dt.date(2026, 8, 10), dt.date(2026, 8, 9)),    # a Monday
    (dt.date(2026, 1, 1), dt.date(2025, 12, 28)),   # week spanning new year
])
def test_week_runs_sunday_to_saturday(today, start):
    assert calendar_feed.week_bounds(today) == (start, start + dt.timedelta(days=6))


def test_the_current_week_stays_at_the_top_level():
    """A cache written by this collector still has to be readable by a panel
    that predates paging, which looks for days/week_start/week_end."""
    payload = collect()
    assert len(payload["days"]) == 7
    assert payload["week_start"] == "2026-08-09"
    assert payload["week_end"] == "2026-08-15"


def test_the_window_spans_every_pageable_week():
    payload = collect()
    weeks = payload["weeks"]

    assert len(weeks) == calendar_feed.WEEKS_BACK + calendar_feed.WEEKS_AHEAD + 1
    assert payload["current_week"] == calendar_feed.WEEKS_BACK
    # the indexed week is the one repeated at the top level
    assert weeks[payload["current_week"]]["week_start"] == payload["week_start"]
    # and the window runs forward without gaps
    starts = [dt.date.fromisoformat(w["week_start"]) for w in weeks]
    assert all((b - a).days == 7 for a, b in zip(starts, starts[1:]))


# ── parsing ──────────────────────────────────────────────────────────

def test_timed_event_lands_on_its_day_with_local_times():
    days = days_of(collect(timed("standup", "20260811T090000", "20260811T091500")))

    assert [e["summary"] for e in days["2026-08-11"]] == ["standup"]
    event = days["2026-08-11"][0]
    assert event["start"] == "09:00"
    assert event["end"] == "09:15"
    assert event["all_day"] is False


def test_utc_times_are_converted_to_the_render_timezone():
    body = ("BEGIN:VEVENT\nDTSTART:20260811T160000Z\nDTEND:20260811T163000Z\n"
            "SUMMARY:standup\nEND:VEVENT")
    days = days_of(collect(body))

    assert days["2026-08-11"][0]["start"] == "09:00"      # 16:00Z − 7h


def test_without_an_explicit_timezone_it_uses_the_machines():
    """What the collector actually does on joputer."""
    body = ("BEGIN:VEVENT\nDTSTART:20260811T160000Z\nDTEND:20260811T163000Z\n"
            "SUMMARY:standup\nEND:VEVENT")
    expected = dt.datetime(2026, 8, 11, 16, 0,
                           tzinfo=dt.timezone.utc).astimezone().strftime("%H:%M")

    payload = calendar_feed.collect_calendar(today=THAT_WEEK, ics_text=ics(body))

    starts = [e["start"] for day in payload["days"] for e in day["events"]]
    assert starts == [expected]


def test_all_day_event_uses_an_exclusive_end():
    days = days_of(collect(all_day("holiday", "20260812", "20260813")))

    assert [d for d, e in days.items() if e] == ["2026-08-12"]
    assert days["2026-08-12"][0]["all_day"] is True
    assert days["2026-08-12"][0]["start"] is None


def test_multi_day_all_day_event_covers_each_day():
    days = days_of(collect(all_day("conference", "20260813", "20260816")))

    assert [d for d, e in days.items() if e] == [
        "2026-08-13", "2026-08-14", "2026-08-15"]


def test_multi_day_event_is_clipped_to_the_week():
    """days_of() reads the top-level week, so an event running past both ends
    fills it edge to edge rather than spilling out of the grid."""
    days = days_of(collect(all_day("long trip", "20260805", "20260820")))

    filled = [d for d, e in days.items() if e]
    assert filled[0] == "2026-08-09" and filled[-1] == "2026-08-15"


def test_events_outside_the_week_are_dropped():
    days = days_of(collect(timed("last month", "20260701T090000", "20260701T100000"),
                           timed("next month", "20260901T090000", "20260901T100000")))

    assert all(not events for events in days.values())


def test_location_and_missing_title_are_handled():
    days = days_of(collect(
        timed("dentist", "20260811T143000", "20260811T153000",
              extra="LOCATION:Broadway\n"),
        "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20260812\nDTEND;VALUE=DATE:20260813\n"
        "END:VEVENT"))

    assert days["2026-08-11"][0]["location"] == "Broadway"
    assert days["2026-08-12"][0]["summary"] == "(no title)"


def test_all_day_events_sort_above_timed_ones():
    days = days_of(collect(
        timed("late", "20260811T160000", "20260811T170000"),
        timed("early", "20260811T080000", "20260811T090000"),
        all_day("birthday", "20260811", "20260812")))

    assert [e["summary"] for e in days["2026-08-11"]] == ["birthday", "early", "late"]


# ── recurrence ───────────────────────────────────────────────────────

def test_weekly_recurrence_is_expanded_into_this_week():
    # Started back in June, still running.
    body = ("BEGIN:VEVENT\nDTSTART;TZID=America/Vancouver:20260602T090000\n"
            "DTEND;TZID=America/Vancouver:20260602T093000\n"
            "RRULE:FREQ=WEEKLY;BYDAY=TU\nSUMMARY:standup\nEND:VEVENT")
    days = days_of(collect(body))

    assert [e["summary"] for e in days["2026-08-11"]] == ["standup"]


def test_daily_recurrence_fills_the_whole_week():
    body = ("BEGIN:VEVENT\nDTSTART;TZID=America/Vancouver:20260601T070000\n"
            "DTEND;TZID=America/Vancouver:20260601T073000\n"
            "RRULE:FREQ=DAILY\nSUMMARY:meds\nEND:VEVENT")
    days = days_of(collect(body))

    assert all(len(events) == 1 for events in days.values())


def test_cancelled_occurrences_are_skipped():
    body = ("BEGIN:VEVENT\nDTSTART;TZID=America/Vancouver:20260602T090000\n"
            "DTEND;TZID=America/Vancouver:20260602T093000\n"
            "RRULE:FREQ=WEEKLY;BYDAY=TU\n"
            "EXDATE;TZID=America/Vancouver:20260811T090000\n"
            "SUMMARY:standup\nEND:VEVENT")
    days = days_of(collect(body))

    assert days["2026-08-11"] == []


def test_a_recurrence_that_ended_before_this_week_is_gone():
    body = ("BEGIN:VEVENT\nDTSTART;TZID=America/Vancouver:20260602T090000\n"
            "DTEND;TZID=America/Vancouver:20260602T093000\n"
            "RRULE:FREQ=WEEKLY;BYDAY=TU;UNTIL=20260701T000000Z\n"
            "SUMMARY:old standup\nEND:VEVENT")
    days = days_of(collect(body))

    assert all(not events for events in days.values())


# ── URL resolution ───────────────────────────────────────────────────

def test_placeholder_url_reports_setup_needed(monkeypatch, tmp_path):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "calendar_url.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded):
        calendar_feed.resolve_url()


def test_url_from_the_constant_wins(monkeypatch):
    monkeypatch.setattr(calendar_feed, "ICAL_URL",
                        "https://calendar.google.com/calendar/ical/x/basic.ics")
    assert calendar_feed.resolve_url().endswith("basic.ics")


def test_url_falls_back_to_the_sidecar_file(monkeypatch, tmp_path):
    path = tmp_path / "calendar_url.txt"
    path.write_text("# my secret feed\nhttps://example.com/private/basic.ics\n",
                    encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", path)

    assert calendar_feed.resolve_url() == "https://example.com/private/basic.ics"


def test_webcal_urls_are_rewritten(monkeypatch):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "webcal://example.com/f.ics")
    assert calendar_feed.resolve_url() == "https://example.com/f.ics"


def test_a_url_that_isnt_a_link_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "my-calendar")
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "nope.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded, match="doesn't start with https"):
        calendar_feed.resolve_url()


# ── graceful degradation ─────────────────────────────────────────────

def test_unconfigured_feed_renders_setup_steps(monkeypatch, tmp_path):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "calendar_url.txt")

    payload = calendar_feed.collect_calendar(today=THAT_WEEK)

    assert payload["needs_setup"] is True
    assert payload["setup_steps"]
    assert len(payload["days"]) == 7          # the grid still renders, empty


def test_missing_parser_reports_setup_needed(monkeypatch):
    monkeypatch.setattr(calendar_feed, "_ical_modules", lambda: (_ for _ in ()).throw(
        calendar_feed.CalendarSetupNeeded("no icalendar — pip install icalendar")))

    payload = calendar_feed.collect_calendar(today=THAT_WEEK)

    assert payload["needs_setup"] is True
    assert "pip install" in payload["error"]


def test_the_parser_hint_names_this_interpreter():
    """A bare `py` sends you to the launcher's default install, which may not
    be the one that just failed to import icalendar."""
    assert sys.executable in calendar_feed.PIP_HINT
    assert "icalendar" in calendar_feed.PIP_HINT
    assert "recurring-ical-events" in calendar_feed.PIP_HINT


def test_fetch_failure_is_reported_without_the_setup_banner(monkeypatch):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "https://example.com/f.ics")
    monkeypatch.setattr(calendar_feed, "fetch_ics",
                        lambda url: (_ for _ in ()).throw(RuntimeError("403 Forbidden")))

    payload = calendar_feed.collect_calendar(today=THAT_WEEK)

    assert "403 Forbidden" in payload["error"]
    assert payload.get("needs_setup") is not True


def test_a_non_calendar_response_is_rejected(monkeypatch):
    class Response:
        status_code = 200
        text = "<html>sign in</html>"
        headers = {"Content-Type": "text/html"}

        def raise_for_status(self):
            pass

    monkeypatch.setattr(calendar_feed, "FETCH_ATTEMPTS", 1)
    monkeypatch.setattr(calendar_feed.requests, "get", lambda *a, **k: Response())

    with pytest.raises(RuntimeError, match="wasn't an iCal feed"):
        calendar_feed.fetch_ics("https://example.com/f.ics")


def test_garbled_feed_is_reported_not_raised(monkeypatch):
    payload = calendar_feed.collect_calendar(today=THAT_WEEK,
                                             ics_text="BEGIN:VCALENDAR\nnonsense")

    assert "error" in payload
    assert len(payload["days"]) == 7


# ── the diagnostic, and keeping the secret out of logs ───────────────

def test_the_url_is_masked_for_printing():
    masked = calendar_feed.mask_url(
        "https://calendar.google.com/calendar/ical/joey%40x.com/private-abc123def/basic.ics")

    assert "private-abc123def" not in masked
    assert "joey%40x.com" not in masked
    assert masked.startswith("https://calendar.google.com/calendar/ical/")
    assert masked.endswith("basic.ics")


def test_a_fetch_error_never_carries_the_secret(monkeypatch):
    """requests puts the whole URL in its error text, and that text is
    printed, stored in cache.json and shown in the panel."""
    secret = "https://calendar.google.com/calendar/ical/private-sssh/basic.ics"

    def explode(*a, **k):
        raise RuntimeError(f"404 Client Error for url: {secret}")

    monkeypatch.setattr(calendar_feed, "FETCH_ATTEMPTS", 1)
    monkeypatch.setattr(calendar_feed.requests, "get", explode)

    with pytest.raises(RuntimeError) as caught:
        calendar_feed.fetch_ics(secret)

    assert "private-sssh" not in str(caught.value)
    assert "404" in str(caught.value)


def test_the_error_stored_in_the_cache_is_scrubbed(monkeypatch):
    secret = "https://calendar.google.com/calendar/ical/private-sssh/basic.ics"
    monkeypatch.setattr(calendar_feed, "ICAL_URL", secret)
    monkeypatch.setattr(calendar_feed, "FETCH_ATTEMPTS", 1)
    monkeypatch.setattr(calendar_feed.requests, "get",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError(f"boom for url: {secret}")))

    payload = calendar_feed.collect_calendar(today=THAT_WEEK)

    assert "private-sssh" not in payload["error"]


def test_resolve_reports_where_the_url_came_from(monkeypatch, tmp_path):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "https://example.com/a.ics")
    url, source = calendar_feed.resolve_url_with_source()
    assert url == "https://example.com/a.ics"
    assert "calendar_feed.py" in source

    path = tmp_path / "calendar_url.txt"
    path.write_text("https://example.com/b.ics", encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", path)
    url, source = calendar_feed.resolve_url_with_source()
    assert url == "https://example.com/b.ics"
    assert source == str(path)


def test_the_diagnostic_reports_a_missing_url(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "none.txt")

    assert calendar_feed.check() == 1
    assert "NOT SET" in capsys.readouterr().out


def test_the_diagnostic_passes_on_a_good_feed(monkeypatch, capsys):
    # check() windows around the real today, so a fixture pinned to a past
    # date would fetch and parse fine and then list a week of dashes. Put the
    # event in today's week so the day listing is exercised too.
    stamp = dt.date.today().strftime("%Y%m%d")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "https://example.com/f.ics")
    monkeypatch.setattr(calendar_feed, "fetch_ics",
                        lambda url: ics(timed("standup", f"{stamp}T090000",
                                              f"{stamp}T091500")))

    assert calendar_feed.check() == 0
    out = capsys.readouterr().out
    assert "fetch ... ok" in out
    assert "1 events in the feed" in out
    assert "standup" in out


def test_the_diagnostic_explains_a_404(monkeypatch, capsys):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "https://example.com/f.ics")
    monkeypatch.setattr(calendar_feed, "fetch_ics",
                        lambda url: (_ for _ in ()).throw(
                            RuntimeError("404 Client Error")))

    assert calendar_feed.check() == 1
    assert "Reset" in capsys.readouterr().out


# ── several calendars at once ────────────────────────────────────────
#
# A provider's iCal address covers exactly ONE calendar, so a Google sidebar
# showing work + personal + a shared team calendar is three feeds here. These
# cover the merge: every calendar lands in one grid, an invite sitting on two
# of them is drawn once, and one dead feed does not take the others down.

GARBLED = "BEGIN:VCALENDAR\nnonsense"


def collect_feeds(*feeds, today=THAT_WEEK, tz=VANCOUVER):
    """collect_calendar over several (label, ics text) pairs."""
    return calendar_feed.collect_calendar(today=today, ics_text=list(feeds), tz=tz)


def test_two_calendars_merge_into_one_grid():
    payload = collect_feeds(
        ("Work", ics(timed("standup", "20260810T090000", "20260810T091500"))),
        ("Personal", ics(timed("dentist", "20260812T140000", "20260812T150000"))),
    )
    days = days_of(payload)

    assert [e["summary"] for e in days["2026-08-10"]] == ["standup"]
    assert [e["summary"] for e in days["2026-08-12"]] == ["dentist"]
    assert payload["events_in_feed"] == 2
    assert len(payload["feeds"]) == 2


def test_events_carry_the_calendar_they_came_from():
    """The label is what the event popup shows under "calendar", so it has to
    survive the merge rather than being lost once feeds are combined."""
    payload = collect_feeds(
        ("Work", ics(timed("standup", "20260810T090000", "20260810T091500"))),
        ("Personal", ics(timed("dentist", "20260812T140000", "20260812T150000"))),
    )
    days = days_of(payload)

    assert days["2026-08-10"][0]["calendar"] == "Work"
    assert days["2026-08-12"][0]["calendar"] == "Personal"


def test_the_same_invite_on_two_calendars_is_drawn_once():
    """An invite that lands on both your own and a shared calendar arrives
    once per feed with the same UID — drawing both would double the grid."""
    invite = timed("all hands", "20260811T100000", "20260811T110000",
                   extra="UID:shared-invite-1\n")
    payload = collect_feeds(("Work", ics(invite)), ("Team", ics(invite)))
    days = days_of(payload)

    assert [e["summary"] for e in days["2026-08-11"]] == ["all hands"]
    # credited to the first feed that carried it, and both feeds still counted
    assert days["2026-08-11"][0]["calendar"] == "Work"
    assert payload["events_in_feed"] == 2
    assert payload["feeds"][1]["events_drawn"] == 0


def test_one_dead_calendar_leaves_the_others_on_screen():
    payload = collect_feeds(
        ("Work", ics(timed("standup", "20260810T090000", "20260810T091500"))),
        ("Broken", GARBLED),
    )

    # the working feed still renders ...
    assert [e["summary"] for e in days_of(payload)["2026-08-10"]] == ["standup"]
    # ... and the failure is a notice, not an error that blanks the panel
    assert "error" not in payload
    assert "1 of 2 calendars could not be read" in payload["notice"]
    assert payload["feed_errors"][0]["calendar"] == "Broken"


def test_every_calendar_failing_is_an_error():
    payload = collect_feeds(("Work", GARBLED), ("Team", GARBLED))

    assert "Work" in payload["error"] and "Team" in payload["error"]
    assert len(payload["days"]) == 7          # the grid still renders, empty


def test_a_feed_that_parses_but_is_empty_says_so():
    """Silence here used to be indistinguishable from a quiet week."""
    payload = collect_feeds(("Work", ics()))

    assert payload["needs_setup"] is True
    assert "holds no events" in payload["notice"]


# ── the sidecar file, one calendar per line ──────────────────────────

def test_the_sidecar_file_takes_one_calendar_per_line(monkeypatch, tmp_path):
    sidecar = tmp_path / "calendar_url.txt"
    sidecar.write_text(
        "# work, published from Outlook\n"
        "Work = https://outlook.office365.com/owa/calendar/abc/def/calendar.ics\n"
        "\n"
        "Personal = https://calendar.google.com/calendar/ical/xyz/basic.ics\n"
        "https://example.com/unlabelled.ics\n",
        encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", sidecar)

    feeds = calendar_feed.resolve_feeds()

    assert [f.label for f in feeds] == ["Work", "Personal", ""]
    assert feeds[2].url == "https://example.com/unlabelled.ics"
    # the '=' split must not fire on a query string full of them
    assert feeds[0].url.startswith("https://outlook.office365.com/")


def test_the_same_address_listed_twice_is_read_once(monkeypatch, tmp_path):
    sidecar = tmp_path / "calendar_url.txt"
    sidecar.write_text("https://example.com/f.ics\n"
                       "Duplicate = https://example.com/f.ics\n", encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", sidecar)

    assert len(calendar_feed.resolve_feeds()) == 1


def test_three_calendars_with_a_shared_one_in_the_middle():
    """The real shape: your own Google calendar, a published Outlook feed, and
    a Google calendar shared with other people. The team event sits on both
    your own calendar and the shared one, so it must still draw once — and the
    shared feed is the one most likely to go stale, so losing it must not take
    the other two with it."""
    team_event = timed("team sync", "20260812T100000", "20260812T110000",
                       extra="UID:team-1\n")
    feeds = [
        ("Google", ics(timed("dentist", "20260811T140000", "20260811T150000",
                             extra="UID:g1\n"), team_event)),
        ("Outlook", ics(timed("1:1", "20260810T090000", "20260810T093000",
                              extra="UID:o1\n"))),
        ("Team", ics(team_event, timed("retro", "20260813T160000",
                                       "20260813T170000", extra="UID:t2\n"))),
    ]

    payload = collect_feeds(*feeds)
    days = days_of(payload)

    assert [e["summary"] for e in days["2026-08-12"]] == ["team sync"]
    assert days["2026-08-12"][0]["calendar"] == "Google"   # first feed wins
    assert [f["events_drawn"] for f in payload["feeds"]] == [2, 1, 1]
    assert "error" not in payload and "notice" not in payload

    # the shared feed going unreachable leaves the other two on screen
    feeds[2] = ("Team", GARBLED)
    degraded = collect_feeds(*feeds)

    assert "error" not in degraded
    assert "1 of 3 calendars could not be read" in degraded["notice"]
    assert sorted(e["summary"] for d in degraded["days"] for e in d["events"]) == [
        "1:1", "dentist", "team sync"]


# ── whatever Notepad saved the sidecar as ────────────────────────────
#
# Both of these used to fail silently and send you off to re-copy an address
# that was already sitting on disk.

@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_the_sidecar_is_read_in_any_encoding_notepad_offers(
        monkeypatch, tmp_path, encoding):
    """'UTF-8 with BOM' left U+FEFF on the front of the URL, which failed the
    scheme check with an error that still looked like https. 'Unicode' means
    UTF-16, which did not decode at all and made the file look absent."""
    sidecar = tmp_path / "calendar_url.txt"
    sidecar.write_text("https://example.com/f.ics\n", encoding=encoding)
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", sidecar)

    feeds = calendar_feed.resolve_feeds()

    assert [f.url for f in feeds] == ["https://example.com/f.ics"]


def test_a_bom_pasted_into_the_module_is_stripped_too(monkeypatch, tmp_path):
    monkeypatch.setattr(calendar_feed, "ICAL_URL", "﻿https://example.com/f.ics")
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "none.txt")

    assert calendar_feed.resolve_url() == "https://example.com/f.ics"


# ── "not set" and "set but unusable" are different problems ──────────

def test_a_sidecar_with_nothing_usable_says_so(monkeypatch, tmp_path):
    sidecar = tmp_path / "calendar_url.txt"
    sidecar.write_text("# paste the address here\n\n", encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", sidecar)

    with pytest.raises(calendar_feed.CalendarSetupNeeded,
                       match="exists but holds no usable address"):
        calendar_feed.resolve_feeds()


def test_a_doubled_txt_extension_is_called_out(monkeypatch, tmp_path):
    """Windows hides known extensions, so New → Text Document plus typing
    calendar_url.txt lands calendar_url.txt.txt — right in Explorer, invisible
    to us."""
    (tmp_path / "calendar_url.txt.txt").write_text("https://example.com/f.ics\n",
                                                   encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", tmp_path / "calendar_url.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded, match="doubled .txt"):
        calendar_feed.resolve_feeds()


def test_a_genuinely_absent_sidecar_still_reads_as_not_set(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", secrets / "calendar_url.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded, match="no iCal URL set yet"):
        calendar_feed.resolve_feeds()


def test_the_old_flat_location_is_named_not_called_missing(monkeypatch, tmp_path):
    """The layout that predates secrets/ kept calendar_url.txt in the project
    root, and so did the README. paths.prepare() rehomes it, but anything that
    reads the feed without calling prepare() used to report a file plainly on
    disk as "no iCal URL set yet"."""
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (tmp_path / "calendar_url.txt").write_text("https://example.com/f.ics\n",
                                               encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", secrets / "calendar_url.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded, match="the old location"):
        calendar_feed.resolve_feeds()


def test_a_doubled_extension_in_the_old_location_is_found_too(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (tmp_path / "calendar_url.txt.txt").write_text("https://example.com/f.ics\n",
                                                   encoding="utf-8")
    monkeypatch.setattr(calendar_feed, "ICAL_URL", calendar_feed.PLACEHOLDER)
    monkeypatch.setattr(calendar_feed, "ICAL_URLS", [])
    monkeypatch.setattr(calendar_feed, "ICAL_URL_PATH", secrets / "calendar_url.txt")

    with pytest.raises(calendar_feed.CalendarSetupNeeded, match="doubled .txt"):
        calendar_feed.resolve_feeds()


# ── where did my events go? ──────────────────────────────────────────
#
# "N events in the feed, 0 drawn in the window" is the one summary that
# leaves you no wiser: the feed plainly read, so the events exist somewhere.
# Without saying where, the only move left is widening the window and hoping.

def locate(ics_text, today=THAT_WEEK):
    payload = calendar_feed.collect_calendar(today=today, ics_text=ics_text)
    return "\n".join(calendar_feed._locate_events(ics_text, payload["weeks"]))


def test_events_entirely_in_the_past_are_located(monkeypatch):
    """The shape a stale or wrong Google calendar takes: it reads fine, every
    event is months old, and the panel is empty with no explanation."""
    old = ics(*[timed(f"old {i}", f"2025010{i}T090000", f"2025010{i}T100000",
                      extra=f"UID:g{i}\n") for i in range(1, 6)])

    report = locate(old)

    assert "none in the window" in report
    assert "all 5 before it" in report
    assert "2025-01-01" in report          # the span it actually covers
    assert "days before" in report         # and how far off the nearest is


def test_events_entirely_in_the_future_are_located(monkeypatch):
    future = ics(timed("far off", "20280301T090000", "20280301T100000",
                       extra="UID:f1\n"))

    report = locate(future)

    assert "all 1 after it" in report
    assert "days after" in report


def test_events_either_side_of_the_window_are_counted_separately():
    straddling = ics(
        timed("before", "20250601T090000", "20250601T100000", extra="UID:b\n"),
        timed("after", "20270601T090000", "20270601T100000", extra="UID:a\n"))

    report = locate(straddling)

    assert "1 before it, 1 after it" in report


def test_a_feed_whose_events_are_nowhere_near_says_to_check_the_address():
    """Beyond the reach of any window the panel could page to, widening is
    not the fix and saying 'they are N days away' would imply it is."""
    miles_off = ics(timed("ancient", "20100101T090000", "20100101T100000",
                          extra="UID:x\n"))

    report = locate(miles_off)

    assert "not a window you can widen" in report
    assert "check the address" in report


def test_a_feed_that_drew_events_is_not_second_guessed():
    """The locating only runs for a feed that drew nothing — it is an
    explanation, not a report on every healthy feed."""
    payload = collect_feeds(("Work", ics(timed("standup", "20260810T090000",
                                               "20260810T093000",
                                               extra="UID:o1\n"))))

    assert payload["feeds"][0]["events_drawn"] == 1
