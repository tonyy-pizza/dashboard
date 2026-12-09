"""Headless (offscreen) tests for the widget's wiring.

These don't check pixels — they check that the panels build, that the
interactive panels actually reach their files, and that a cache.json renders
into the read-only panels without blowing up.
"""

import datetime as dt
import json
import sys
from pathlib import Path

import pytest
from PyQt6.QtCore import QPointF, QSize
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import QApplication

import dashboard_widget as dw
from habit_store import HabitStore
from journal_store import JournalStore, JournalUnavailable
from todo_store import TodoStore


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def never_spawn_the_collector(monkeypatch):
    """The widget now kicks a refresh on startup and on wake. Nothing in the
    suite should actually launch `py collector.py`."""
    started = []
    monkeypatch.setattr(dw.CollectorRunner, "run_async",
                        lambda self: started.append(True) or True)
    return started


@pytest.fixture
def widget(qapp, tmp_path):
    window = dw.DashboardWidget()
    window.todos = TodoStore(tmp_path / "todo.json")
    window.habits = HabitStore(tmp_path / "habits.json")
    window.journal = JournalStore(tmp_path / "journal.org")
    window._reload_todos()
    window._reload_habits()
    window._reload_journal()
    # Construction may have kicked a startup refresh; clear it so the
    # rate-limit floor doesn't leak between tests.
    window._last_refresh_at = None
    yield window
    window.close()


def todo_rows(widget):
    return widget.findChildren(dw.TodoRow)


# ── construction ─────────────────────────────────────────────────────

def test_window_builds_with_every_panel(widget):
    titles = {label.text() for label in widget.findChildren(dw.QLabel)}
    for panel in ("to do", "habit tracker", "journal", "weather",
                  "calendar", "sector analysis"):
        assert panel in titles


def test_group_labels_are_present(widget):
    titles = {label.text() for label in widget.findChildren(dw.QLabel)}
    assert {"today's items", "at a glance"} <= titles


def test_widening_the_window_scales_the_fonts_up(widget):
    widget.resizeEvent(QResizeEvent(QSize(700, 800), QSize(1040, 900)))
    small = widget.clock_label.font().pixelSize()

    widget.resizeEvent(QResizeEvent(QSize(1400, 900), QSize(700, 800)))

    assert widget.clock_label.font().pixelSize() > small


def test_font_scale_is_clamped_at_both_ends(widget):
    widget.scaler.set_width(120)
    assert widget.scaler.factor == pytest.approx(0.55)
    widget.scaler.set_width(9000)
    assert widget.scaler.factor == pytest.approx(1.6)


def test_compact_mode_shrinks_text(widget):
    widget.scaler.set_width(1000)
    comfortable = widget.clock_label.font().pixelSize()
    widget.scaler.set_compact(True)
    assert widget.clock_label.font().pixelSize() < comfortable
    widget.scaler.set_compact(False)


# ── to do ────────────────────────────────────────────────────────────

def test_typing_a_todo_adds_a_row_and_writes_the_file(widget):
    widget.todo_input.setText("buy milk")
    widget._add_todo()

    assert [r.item.text for r in todo_rows(widget)] == ["buy milk"]
    assert widget.todos.load()[0].text == "buy milk"
    assert widget.todo_input.text() == ""


def test_priority_button_cycles_and_applies(widget):
    for _ in range(3):
        widget._cycle_new_priority()
    assert widget.priority_btn.text() == "!!!"

    widget.todo_input.setText("urgent thing")
    widget._add_todo()
    assert widget.todos.load()[0].priority == 3


def test_completing_keeps_the_row_and_strikes_it_through(widget):
    widget.todo_input.setText("write spec")
    widget._add_todo()
    row = todo_rows(widget)[0]

    row.item.done = True
    row._apply_state()
    widget._set_todo_done(row.item.id, True)

    rows = todo_rows(widget)
    assert len(rows) == 1                       # still visible, not archived
    assert rows[0].label.font().strikeOut() is True
    assert widget.todos.load()[0].done is True


def test_delete_removes_it_immediately(widget):
    widget.todo_input.setText("temporary")
    widget._add_todo()
    widget._delete_todo(todo_rows(widget)[0].item.id)

    assert todo_rows(widget) == []
    assert widget.todos.load() == []


def test_tiers_render_highest_first(widget):
    widget.todos.add("plain")
    widget.todos.add("shouty", priority=3)
    widget._reload_todos()

    assert [r.item.text for r in todo_rows(widget)] == ["shouty", "plain"]
    tiers = [t.priority for t in widget.findChildren(dw.TierList)]
    assert tiers == [3, 0]


def test_drag_reorder_persists(widget):
    for text in ("a", "b", "c"):
        widget.todos.add(text)
    widget._reload_todos()
    ids = {r.item.text: r.item.id for r in todo_rows(widget)}

    widget._reorder_todos(0, [ids["c"], ids["a"], ids["b"]])

    assert [r.item.text for r in todo_rows(widget)] == ["c", "a", "b"]
    assert [i.text for i in widget.todos.load()] == ["c", "a", "b"]


def test_dropping_into_another_tier_moves_and_positions(widget):
    widget.todos.add("high one", priority=2)
    widget.todos.add("high two", priority=2)
    widget.todos.add("mover")
    widget._reload_todos()
    mover = next(r for r in todo_rows(widget) if r.item.text == "mover")

    widget._move_todo_tier(mover.item.id, 2, 0)

    tier = [i.text for i in widget.todos.load() if i.priority == 2]
    assert tier == ["mover", "high one", "high two"]


# ── habits ───────────────────────────────────────────────────────────

def test_adding_a_habit_shows_a_grid(widget):
    widget.habits.add("lift", "4x / week")
    widget._reload_habits()

    grids = widget.findChildren(dw.DotGrid)
    assert len(grids) == 1
    assert grids[0]._year == dt.date.today().year


def test_clicking_a_day_writes_habits_json(widget):
    widget.habits.add("lift")
    widget._reload_habits()
    habit_id = widget.habits.load()[0].id
    day = dt.date(dt.date.today().year, 3, 4)

    widget._toggle_habit_day(habit_id, day)
    assert widget.habits.load()[0].is_done(day) is True

    widget._toggle_habit_day(habit_id, day)
    assert widget.habits.load()[0].is_done(day) is False


def test_today_checkbox_logs_the_habit(widget):
    widget.habits.add("lift")
    widget._reload_habits()
    today = dt.date.today()

    check = widget.findChildren(dw.TodayCheck)[0]
    assert check.fill.isVisibleTo(check) is False
    check.clicked.emit()

    assert widget.habits.load()[0].is_done(today) is True
    # The panel rebuilt, so grab the new one and confirm it came back ticked.
    check = widget.findChildren(dw.TodayCheck)[0]
    assert check.fill.isVisibleTo(check) is True


def test_today_checkbox_unlogs_on_a_second_click(widget):
    widget.habits.add("lift")
    habit_id = widget.habits.load()[0].id
    widget.habits.set_day(habit_id, dt.date.today(), True)
    widget._reload_habits()

    widget.findChildren(dw.TodayCheck)[0].clicked.emit()

    assert widget.habits.load()[0].is_done(dt.date.today()) is False


def test_today_checkbox_and_grid_stay_in_sync(widget):
    widget.habits.add("lift")
    widget._reload_habits()
    habit_id = widget.habits.load()[0].id
    today = dt.date.today()

    # Log via the grid; the checkbox should show it after the rebuild.
    widget._toggle_habit_day(habit_id, today)

    check = widget.findChildren(dw.TodayCheck)[0]
    grid = widget.findChildren(dw.DotGrid)[0]
    assert check.fill.isVisibleTo(check) is True
    assert grid._values.get(today) == 1.0


def test_each_habit_gets_its_own_today_checkbox(widget):
    widget.habits.add("lift")
    widget.habits.add("read")
    widget._reload_habits()
    lift_id = widget.habits.load()[0].id

    checks = widget.findChildren(dw.TodayCheck)
    assert len(checks) == 2
    checks[0].clicked.emit()

    by_id = {h.id: h for h in widget.habits.load()}
    assert by_id[lift_id].is_done(dt.date.today()) is True
    assert sum(h.is_done(dt.date.today()) for h in widget.habits.load()) == 1


def test_archiving_removes_the_grid_but_keeps_the_habit(widget):
    widget.habits.add("lift")
    widget._reload_habits()
    habit_id = widget.habits.load()[0].id

    widget._archive_habit(habit_id)

    assert widget.findChildren(dw.DotGrid) == []
    assert [h.name for h in widget.habits.archived()] == ["lift"]


def test_archived_dialog_restores(widget, qapp):
    widget.habits.add("lift")
    habit_id = widget.habits.load()[0].id
    widget.habits.set_archived(habit_id, True)

    dialog = dw.ArchivedHabitsDialog(widget.habits, widget.scaler,
                                     widget.body_font, widget.title_font, widget)
    dialog._restore(habit_id)

    assert dialog.restored_any is True
    assert [h.name for h in widget.habits.active()] == ["lift"]
    dialog.close()


# ── dot grid geometry ────────────────────────────────────────────────

def test_dot_grid_maps_clicks_back_to_dates(qapp):
    grid = dw.DotGrid(2026)
    grid.resize(53 * 9, 80)
    cell = grid._cell
    top = grid._top()

    # Jan 1 2026 is a Thursday: column 0, row 3 (Mon-indexed).
    date = grid._date_at(QPointF(cell * 0.5, top + 3.5 * cell))
    assert date == dt.date(2026, 1, 1)

    # One column right, same row → a week later.
    date = grid._date_at(QPointF(cell * 1.5, top + 3.5 * cell))
    assert date == dt.date(2026, 1, 8)


def test_dot_grid_ignores_padding_days_outside_the_year(qapp):
    grid = dw.DotGrid(2026)
    grid.resize(53 * 9, 80)
    # Column 0 / row 0 is Mon 29 Dec 2025 — grid padding, not a 2026 day.
    assert grid._date_at(QPointF(4, grid._top() + 4)) is None


def test_dot_grid_sizes_itself_for_a_leap_year(qapp):
    assert dw.DotGrid(2028)._columns >= 53
    assert dw.DotGrid(2026)._dates[-1] == dt.date(2026, 12, 31)


def test_score_grid_shades_by_rating(qapp):
    grid = dw.ScoreDotGrid(2026)
    grid.set_ratings({dt.date(2026, 5, 1): 10.0, dt.date(2026, 5, 2): 1.0})

    assert grid._values[dt.date(2026, 5, 1)] == pytest.approx(1.0)
    assert grid._values[dt.date(2026, 5, 2)] == pytest.approx(0.28)
    assert grid.describe(dt.date(2026, 5, 1), 1.0) == "10.0"
    assert grid.describe(dt.date(2026, 6, 1), None) == "no entry"


# ── journal ──────────────────────────────────────────────────────────

def test_saving_a_journal_entry_writes_the_datetree(widget):
    widget.journal_body.setPlainText("a good day")
    widget.rating_input.setValue(7.3)

    widget._save_journal()

    entry = widget.journal.read_entry(dt.date.today())
    assert entry.rating == 7.3
    assert entry.body == "a good day"
    assert "saved" in widget.journal_status._full_text


def test_rating_is_required(widget):
    widget.journal_body.setPlainText("forgot to rate it")
    widget.rating_input.setValue(0.0)          # the "—" slot

    widget._save_journal()

    assert widget.journal.read_entry(dt.date.today()) is None
    assert "required" in widget.journal_status._full_text


def test_todays_entry_is_loaded_back_into_the_panel(widget):
    widget.journal.write_entry(dt.date.today(), 8.5, "written elsewhere")

    widget._reload_journal()

    assert widget.journal_body.toPlainText() == "written elsewhere"
    assert widget.rating_input.value() == pytest.approx(8.5)


def test_resaving_the_same_day_does_not_duplicate(widget):
    widget.rating_input.setValue(5.0)
    widget.journal_body.setPlainText("first")
    widget._save_journal()
    widget.rating_input.setValue(6.0)
    widget.journal_body.setPlainText("second")
    widget._save_journal()

    text = widget.journal.path.read_text(encoding="utf-8")
    assert text.count("**** Entry") == 1
    assert len(widget.journal.read_all()) == 1


def test_history_dialog_lists_the_months(widget, qapp):
    today = dt.date.today()
    widget.journal.write_entry(today, 7.0, "this month")

    dialog = dw.JournalHistoryDialog(widget.journal, widget.scaler,
                                     widget.body_font, widget.title_font, widget)

    labels = [dialog.month_combo.itemText(i) for i in range(dialog.month_combo.count())]
    assert any(str(today.year) in label for label in labels)
    assert dialog.month_combo.currentData() == (today.year, today.month)
    dialog.close()


# ── cache-fed panels ─────────────────────────────────────────────────

def write_cache(payload):
    dw.CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    dw.CACHE_PATH.write_text(json.dumps(payload), encoding="utf-8")


def test_cache_renders_into_the_read_only_panels(widget):
    start = dt.date.fromisoformat(dw._week_start_of_today())
    write_cache({
        "generated_at": "2026-08-16T09:30:00",
        "weather": {"temp_c": 21.4, "weather_code": 2, "high_c": 24, "low_c": 14,
                    "wind_kph": 11, "hourly_temps": [14, 16, 19, 21, 22, 20]},
        "greed": {"score": 62, "rating": "Greed", "previous_close": 55},
        "sectors": {"sp500": [{"ticker": "XLK", "label": "Technology", "change_pct": 1.2},
                              {"ticker": "XLE", "label": "Energy", "change_pct": -0.8}],
                    "tsx": [{"ticker": "XIT.TO", "label": "Technology", "change_pct": None}]},
        "calendar": {"week_start": start.isoformat(),
                     "week_end": (start + dt.timedelta(days=6)).isoformat(),
                     "days": [{"date": (start + dt.timedelta(days=i)).isoformat(),
                               "events": ([{"summary": "standup", "start": "09:00",
                                            "end": "09:15", "all_day": False,
                                            "location": ""}] if i == 0 else [])}
                              for i in range(7)]},
    })

    widget._load_cache()

    assert widget.temp_label.text() == "21°"
    assert widget.cond_label._full_text == "partly cloudy"
    assert "h 24°" in widget.hilo_label._full_text
    assert widget.greed_score.text() == "62"
    assert "+7 vs. yesterday" == widget.greed_delta._full_text
    assert "last sync" in widget.status_label._full_text
    assert widget.calendar_hint.isVisibleTo(widget) is False


def test_a_cache_with_no_calendar_section_says_so(widget):
    """Otherwise the panel draws a blank week and looks broken."""
    write_cache({"generated_at": "2026-08-17T09:30:00", "weather": {},
                 "greed": {}, "sectors": {}})

    widget._load_cache()

    assert widget.calendar_hint.isVisibleTo(widget) is True
    assert "no calendar data yet" in widget.calendar_hint.text()


def test_a_calendar_from_last_week_is_called_out(widget):
    stale_start = (dt.date.fromisoformat(dw._week_start_of_today())
                    - dt.timedelta(days=7))
    write_cache({"generated_at": "2026-08-17T09:30:00",
                 "calendar": {"week_start": stale_start.isoformat(),
                              "week_end": (stale_start + dt.timedelta(days=6)).isoformat(),
                              "days": [{"date": (stale_start + dt.timedelta(days=i)).isoformat(),
                                        "events": []} for i in range(7)]}})

    widget._load_cache()

    assert widget.calendar_hint.isVisibleTo(widget) is True
    assert "hasn't run since" in widget.calendar_hint.text()


def test_the_current_week_shows_no_notice(widget):
    start = dt.date.fromisoformat(dw._week_start_of_today())
    write_cache({"generated_at": "2026-08-17T09:30:00",
                 "calendar": {"week_start": start.isoformat(),
                              "week_end": (start + dt.timedelta(days=6)).isoformat(),
                              "days": [{"date": (start + dt.timedelta(days=i)).isoformat(),
                                        "events": []} for i in range(7)]}})

    widget._load_cache()

    assert widget.calendar_hint.isVisibleTo(widget) is False


def test_calendar_setup_notice_is_shown(widget):
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"error": "missing credentials.json", "needs_setup": True,
                              "setup_steps": ["make a project", "enable the api"]}})

    widget._load_cache()

    assert "missing credentials" in widget.calendar_hint.text()
    assert "enable the api" in widget.calendar_hint.text()


def test_a_missing_parser_is_not_reported_as_an_unset_url(widget):
    """needs_setup used to render the URL steps and nothing else, so an
    uninstalled icalendar told you to go and paste the URL you already had."""
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"error": "No module named 'icalendar' — "
                                       "pip install icalendar",
                              "needs_setup": True,
                              "setup_steps": ["copy the secret address",
                                              "paste it as ICAL_URL"]}})

    widget._load_cache()

    assert "icalendar" in widget.calendar_hint.text()
    assert widget.calendar_hint.isVisibleTo(widget) is True


def test_a_setup_notice_without_a_reason_still_lists_the_steps(widget):
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"needs_setup": True,
                              "setup_steps": ["copy the secret address"]}})

    widget._load_cache()

    assert "isn't connected yet" in widget.calendar_hint.text()
    assert "copy the secret address" in widget.calendar_hint.text()


def test_failed_collector_fields_render_as_messages(widget):
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "weather": {"error": "HTTPSConnectionPool(host='api')"},
                 "greed": {"error": "timeout"},
                 "sectors": {}, "calendar": {}})

    widget._load_cache()

    assert widget.temp_label.text() == "--°"
    assert "unavailable" in widget.cond_label._full_text
    assert widget.greed_score.text() == "--"


def test_missing_cache_is_not_fatal(widget):
    if dw.CACHE_PATH.exists():
        dw.CACHE_PATH.unlink()
    widget._load_cache()
    assert "no cache file yet" in widget.status_label._full_text


# ── missing orgparse ─────────────────────────────────────────────────

def test_the_window_still_launches_without_orgparse(tmp_path):
    """The whole app used to die at import with ModuleNotFoundError. Now the
    journal panel disables itself and everything else comes up."""
    import os
    import subprocess
    import sys

    repo = str(Path(__file__).resolve().parent.parent)
    script = f'''
import sys
sys.modules["orgparse"] = None      # makes `import orgparse` raise ImportError
sys.path.insert(0, {repo!r})
from PyQt6.QtWidgets import QApplication
import dashboard_widget as dw
app = QApplication([])
window = dw.DashboardWidget()
assert window.journal_save_btn.isEnabled() is False, "save button should be off"
assert window.journal_history_btn.isEnabled() is False, "history should be off"
assert window.todo_input.isEnabled() is True, "the rest must still work"
print("STATUS:" + window.journal_status._full_text)
'''
    env = {**os.environ,
           "QT_QPA_PLATFORM": "offscreen",
           "DASHBOARD_DATA_DIR": str(tmp_path / "data"),
           "DASHBOARD_NOTES_DIR": str(tmp_path / "notes")}
    result = subprocess.run([sys.executable, "-c", script], env=env,
                            capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr
    assert "pip install orgparse" in result.stdout


# ── the watcher must ignore our own files ────────────────────────────

def test_adding_a_todo_does_not_re_render_the_cache_panels(widget, monkeypatch):
    """todo.json lives in the same folder as cache.json. Watching the folder
    meant every to-do save rebuilt weather, calendar, greed and sectors."""
    renders = []
    monkeypatch.setattr(widget, "_load_cache", lambda: renders.append(True))

    widget.todo_input.setText("buy milk")
    widget._add_todo()
    widget._on_watched_change(str(dw.CACHE_PATH.parent))    # what Qt would emit

    assert renders == []


def test_a_real_cache_write_still_re_renders(widget, monkeypatch):
    renders = []
    monkeypatch.setattr(widget, "_load_cache", lambda: renders.append(True))

    write_cache({"generated_at": "2026-08-16T09:30:00", "weather": {},
                 "greed": {}, "sectors": {}, "calendar": {}})
    widget._on_watched_change(str(dw.CACHE_PATH))

    assert renders == [True]


def test_the_directory_is_only_watched_while_a_file_is_missing(widget):
    write_cache({"generated_at": "2026-08-16T09:30:00"})
    write_sync_status(last_run_utc=minutes_ago(1), last_success_utc=minutes_ago(1))
    widget._arm_watches()
    directory = str(dw.CACHE_PATH.parent)

    assert directory not in widget.watcher.directories()
    assert str(dw.CACHE_PATH) in widget.watcher.files()

    dw.CACHE_PATH.unlink()
    widget._arm_watches()

    assert directory in widget.watcher.directories()


# ── automatic refreshes are rate limited ─────────────────────────────

def test_automatic_refreshes_have_a_floor(widget, never_spawn_the_collector):
    never_spawn_the_collector.clear()

    assert widget._start_refresh("first") is True
    assert widget._start_refresh("immediately after") is False
    assert len(never_spawn_the_collector) == 1


def test_the_refresh_button_ignores_the_floor(widget, never_spawn_the_collector):
    widget._start_refresh("automatic")
    never_spawn_the_collector.clear()

    assert widget._start_refresh(manual=True) is True
    assert len(never_spawn_the_collector) == 1


def test_the_floor_lifts_after_the_gap(widget, never_spawn_the_collector):
    widget._start_refresh("first")
    widget._last_refresh_at -= dt.timedelta(seconds=dw.MIN_REFRESH_GAP_SECONDS + 1)
    never_spawn_the_collector.clear()

    assert widget._start_refresh("later") is True


# ── refreshing after a reboot or a sleep ─────────────────────────────

def fresh_cache(minutes_old=0):
    stamp = (dt.datetime.now() - dt.timedelta(minutes=minutes_old))
    write_cache({"generated_at": stamp.isoformat(timespec="seconds"),
                 "weather": {}, "greed": {}, "sectors": {}, "calendar": {}})


def test_a_stale_cache_refreshes_on_wake(widget, never_spawn_the_collector):
    fresh_cache(minutes_old=180)          # machine slept for three hours
    widget._load_cache()
    never_spawn_the_collector.clear()

    now = dt.datetime.now()
    widget._detect_wake(now - dt.timedelta(hours=3))   # seed the previous tick
    widget._detect_wake(now)

    assert len(never_spawn_the_collector) == 1
    assert "after wake" in widget.status_label._full_text


def test_a_normal_tick_refreshes_nothing(widget, never_spawn_the_collector):
    fresh_cache(minutes_old=180)
    widget._load_cache()
    never_spawn_the_collector.clear()

    now = dt.datetime.now()
    widget._detect_wake(now)
    widget._detect_wake(now + dt.timedelta(seconds=1))

    assert never_spawn_the_collector == []


def test_a_short_nap_with_fresh_data_refreshes_nothing(widget,
                                                       never_spawn_the_collector):
    fresh_cache(minutes_old=2)            # collector ran just before sleeping
    widget._load_cache()
    never_spawn_the_collector.clear()

    now = dt.datetime.now()
    widget._detect_wake(now - dt.timedelta(minutes=3))
    widget._detect_wake(now)

    assert never_spawn_the_collector == []


def test_wake_refresh_respects_the_auto_refresh_toggle(widget,
                                                       never_spawn_the_collector):
    fresh_cache(minutes_old=180)
    widget._load_cache()
    widget._toggle_auto_refresh(False)
    never_spawn_the_collector.clear()

    now = dt.datetime.now()
    widget._detect_wake(now - dt.timedelta(hours=3))
    widget._detect_wake(now)

    assert never_spawn_the_collector == []
    widget._toggle_auto_refresh(True)


def test_launching_with_an_old_cache_refreshes(qapp, never_spawn_the_collector):
    fresh_cache(minutes_old=600)          # machine was off overnight
    never_spawn_the_collector.clear()

    window = dw.DashboardWidget()

    assert len(never_spawn_the_collector) == 1
    assert "startup" in window.status_label._full_text
    window.close()


def test_launching_with_a_fresh_cache_does_not(qapp, never_spawn_the_collector):
    fresh_cache(minutes_old=1)            # just restarted the widget
    never_spawn_the_collector.clear()

    window = dw.DashboardWidget()

    assert never_spawn_the_collector == []
    window.close()


def test_launching_with_no_cache_at_all_refreshes(qapp, never_spawn_the_collector):
    if dw.CACHE_PATH.exists():
        dw.CACHE_PATH.unlink()
    never_spawn_the_collector.clear()

    window = dw.DashboardWidget()

    assert len(never_spawn_the_collector) == 1
    window.close()


def test_cache_age_is_reported_in_minutes(widget):
    fresh_cache(minutes_old=45)
    widget._load_cache()

    assert 44 < widget.cache_age_minutes() < 46


# ── startup failures must be visible ─────────────────────────────────

def test_a_startup_failure_is_written_to_the_crash_log(monkeypatch, tmp_path):
    shown = {}
    monkeypatch.setattr(dw.CRASH_LOG.__class__, "write_text",
                        lambda self, text, **kw: shown.update(logged=text))
    monkeypatch.setattr(dw.QMessageBox, "critical",
                        staticmethod(lambda *a, **k: shown.update(dialog=a[2])))

    code = dw.report_startup_failure(ImportError("no such name"), "traceback here")

    assert code == 1
    assert "traceback here" in shown["logged"]
    assert "no such name" in shown["dialog"]


def test_a_stale_sibling_module_reports_instead_of_dying_silently(tmp_path):
    """Under pythonw there's no console, so an import error used to mean the
    app simply never appeared with nothing to go on."""
    import os
    import shutil
    import subprocess
    import sys

    repo = Path(__file__).resolve().parent.parent
    staged = tmp_path / "app"
    staged.mkdir()
    for module in repo.glob("*.py"):
        shutil.copy(module, staged / module.name)
    # Roll paths.py back to a version that predates a constant the widget
    # needs. Stripping every line that mentions it keeps this working however
    # the file is reorganized later.
    stale = (staged / "paths.py").read_text(encoding="utf-8").splitlines()
    (staged / "paths.py").write_text(
        "\n".join(line for line in stale if "SYNC_STATUS_PATH" not in line),
        encoding="utf-8")

    script = '''
import sys
from PyQt6.QtWidgets import QMessageBox
QMessageBox.critical = staticmethod(lambda *a, **k: print("DIALOG:" + a[2]))
import dashboard_widget as dw
sys.exit(dw.main())
'''
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=staged, capture_output=True, text=True,
        timeout=120, env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
                          "DASHBOARD_DATA_DIR": str(tmp_path / "data"),
                          "DASHBOARD_NOTES_DIR": str(tmp_path / "notes")})

    assert result.returncode == 1
    assert "SYNC_STATUS_PATH" in result.stdout          # named in the dialog
    assert "different versions" in result.stdout        # and what to do
    assert (staged / "logs" / "dashboard_crash.log").exists()


# ── the collector must not flash a console ───────────────────────────

def test_windows_gets_the_no_window_flag(monkeypatch):
    monkeypatch.setattr(dw.sys, "platform", "win32")
    assert dw.no_window_kwargs() == {"creationflags": 0x08000000}


def test_other_platforms_pass_nothing_extra(monkeypatch):
    monkeypatch.setattr(dw.sys, "platform", "linux")
    assert dw.no_window_kwargs() == {}


def test_the_collector_is_spawned_without_a_console(monkeypatch):
    """A refresh under pythonw would otherwise pop a terminal window."""
    seen = {}

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(dw.sys, "platform", "win32")
    monkeypatch.setattr(dw.subprocess, "run",
                        lambda *args, **kwargs: seen.update(kwargs) or Result())

    runner = dw.CollectorRunner()
    runner._run()

    assert seen.get("creationflags") == 0x08000000


def test_the_collector_runs_under_our_own_interpreter(monkeypatch):
    """`py` resolves to whichever install Windows calls default, which need
    not be the one running the widget — and then each half of the dashboard
    sees its own site-packages."""
    seen = {}

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(dw.subprocess, "run",
                        lambda *args, **kwargs: seen.update(argv=args[0]) or Result())

    dw.CollectorRunner()._run()

    assert seen["argv"][0] == sys.executable


# ── calendar sync status ─────────────────────────────────────────────

def write_sync_status(**fields):
    status = {"last_run_utc": None, "last_success_utc": None, "last_error": None,
              "events_synced_count": 0, "dry_run": False}
    status.update(fields)
    dw.SYNC_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    dw.SYNC_STATUS_PATH.write_text(json.dumps(status), encoding="utf-8")


def minutes_ago(count):
    moment = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=count)
    return moment.replace(microsecond=0).isoformat()


def test_a_recent_sync_shows_how_long_ago(widget):
    write_sync_status(last_run_utc=minutes_ago(4),
                      last_success_utc=minutes_ago(4), events_synced_count=3)

    widget._load_sync_status()

    assert widget.sync_label.text() == "synced 4m ago"
    assert "3 event" in widget.sync_label.toolTip()


def test_a_failed_sync_is_called_out(widget):
    write_sync_status(last_run_utc=minutes_ago(2),
                      last_success_utc=minutes_ago(90),
                      last_error="Graph GET 503: service unavailable")

    widget._load_sync_status()

    text = widget.sync_label.text()
    assert text.startswith("sync failed 2m ago")
    assert "last ok 1h ago" in text
    assert "503" in widget.sync_label.toolTip()


def test_a_dry_run_is_labelled_as_one(widget):
    write_sync_status(last_run_utc=minutes_ago(3),
                      last_success_utc=minutes_ago(3), dry_run=True)

    widget._load_sync_status()

    assert widget.sync_label.text() == "synced 3m ago (dry run)"


def test_no_status_file_means_no_sync_line(widget):
    if dw.SYNC_STATUS_PATH.exists():
        dw.SYNC_STATUS_PATH.unlink()

    widget._load_sync_status()

    assert widget.sync_label.text() == ""


def test_a_corrupt_status_file_is_ignored(widget):
    dw.SYNC_STATUS_PATH.write_text("{not json", encoding="utf-8")

    widget._load_sync_status()

    assert widget.sync_label.text() == ""


def test_the_status_file_is_watched_like_the_cache(widget):
    write_sync_status(last_run_utc=minutes_ago(3), last_success_utc=minutes_ago(3))

    widget._on_watched_change(str(dw.SYNC_STATUS_PATH))

    assert widget.sync_label.text() == "synced 3m ago"
    assert str(dw.SYNC_STATUS_PATH) in widget.watcher.files()


@pytest.mark.parametrize("seconds,expected", [
    (5, "5s ago"), (89, "89s ago"), (120, "2m ago"),
    (5399, "89m ago"), (7200, "2h ago"), (172801, "2d ago"),
])
def test_relative_times_read_naturally(seconds, expected):
    moment = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds)
    assert dw._ago(moment.isoformat()) == expected


def test_a_clock_skewed_future_timestamp_does_not_read_as_negative():
    ahead = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat()
    assert dw._ago(ahead) == "just now"


# ── rough notes (switched off) ───────────────────────────────────────

def test_rough_notes_is_switched_off_by_default(widget):
    titles = {label.text() for label in widget.findChildren(dw.QLabel)}

    assert "rough notes" not in titles
    assert "freeform" not in titles
    assert widget.notes_edit is None


def test_the_notes_autosave_is_inert_while_it_is_off(widget):
    """Nothing should touch rough_notes.txt with the panel switched off."""
    dw.ROUGH_NOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    dw.ROUGH_NOTES_PATH.write_text("kept as it was", encoding="utf-8")

    widget._save_notes()
    widget._load_notes()
    widget.close()                       # closeEvent flushes the debounce

    assert dw.ROUGH_NOTES_PATH.read_text(encoding="utf-8") == "kept as it was"


def test_turning_it_back_on_restores_the_panel(qapp, monkeypatch):
    monkeypatch.setattr(dw, "SHOW_ROUGH_NOTES", True)

    window = dw.DashboardWidget()

    titles = {label.text() for label in window.findChildren(dw.QLabel)}
    assert "rough notes" in titles
    assert "freeform" in titles
    assert window.notes_edit is not None
    window.close()


def test_notes_still_save_and_reload_when_on(qapp, monkeypatch):
    monkeypatch.setattr(dw, "SHOW_ROUGH_NOTES", True)
    window = dw.DashboardWidget()

    window.notes_edit.setPlainText("remember the milk")
    window._save_notes()
    assert dw.ROUGH_NOTES_PATH.read_text(encoding="utf-8") == "remember the milk"

    window.notes_edit.setPlainText("")
    window._load_notes()
    assert window.notes_edit.toPlainText() == "remember the milk"
    window.close()


def test_typing_queues_a_debounced_save_when_on(qapp, monkeypatch):
    monkeypatch.setattr(dw, "SHOW_ROUGH_NOTES", True)
    window = dw.DashboardWidget()

    window.notes_edit.setPlainText("typing…")

    assert window._notes_timer.isActive() is True
    window.close()


# ── the journal panel has to be able to recover ──────────────────────

def test_a_missing_orgparse_greys_the_journal_panel(widget, monkeypatch):
    monkeypatch.setattr(widget.journal, "read_entry", lambda d: (_ for _ in ()).throw(
        JournalUnavailable("journal needs orgparse")))

    widget._reload_journal()

    assert widget.journal_body.isEnabled() is False
    assert widget.journal_save_btn.isEnabled() is False
    assert widget.journal_history_btn.isEnabled() is False
    assert "orgparse" in widget.journal_status.text()


def test_the_journal_panel_comes_back_once_a_read_works(widget, monkeypatch):
    """_disable_journal used to be a one-way door, so a panel greyed out at
    startup stayed dead for the whole process even after the cause was fixed
    — which read as "I installed orgparse and nothing changed"."""
    monkeypatch.setattr(widget.journal, "read_entry", lambda d: (_ for _ in ()).throw(
        JournalUnavailable("journal needs orgparse")))
    widget._reload_journal()
    assert widget.journal_body.isEnabled() is False

    monkeypatch.setattr(widget.journal, "read_entry", lambda d: None)
    widget._reload_journal()

    assert widget.journal_body.isEnabled() is True
    assert widget.journal_save_btn.isEnabled() is True
    assert widget.journal_history_btn.isEnabled() is True
    assert widget.journal_status.text() == "no entry yet today."


def test_the_orgparse_message_asks_for_a_restart():
    """The import runs once at module load, so installing the package under a
    running dashboard cannot take effect until it starts again."""
    import journal_store

    assert "restart" in journal_store.MISSING_ORGPARSE


# ── calendar week paging ─────────────────────────────────────────────
#
# Paging came across from a branch that carried no tests, so none of this was
# covered. The panel moves only inside the weeks the collector already wrote —
# the widget still fetches nothing — so running off either end has to stop
# dead rather than wrap, and the arrow has to go dead with it.

def write_window(weeks_back=2, weeks_ahead=2, event_week=None, summary="marker"):
    """A calendar block shaped like the collector's: a window of weeks with
    the current one repeated at the top level."""
    start = dt.date.fromisoformat(dw._week_start_of_today())
    weeks = []
    for offset in range(-weeks_back, weeks_ahead + 1):
        first = start + dt.timedelta(weeks=offset)
        events = ([{"summary": summary, "start": "10:00", "end": "11:00",
                    "all_day": False, "location": "", "calendar": "Cal"}]
                  if offset == event_week else [])
        weeks.append({
            "week_start": first.isoformat(),
            "week_end": (first + dt.timedelta(days=6)).isoformat(),
            "days": [{"date": (first + dt.timedelta(days=i)).isoformat(),
                      "events": events if i == 1 else []} for i in range(7)],
        })
    current = weeks_back
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"week_start": weeks[current]["week_start"],
                              "week_end": weeks[current]["week_end"],
                              "days": weeks[current]["days"],
                              "weeks": weeks, "current_week": current}})


def test_paging_starts_on_this_week_with_both_arrows_live(widget):
    write_window()
    widget._load_cache()

    assert widget._week_offset == 0
    assert widget.prev_week_btn.isEnabled() and widget.next_week_btn.isEnabled()
    # nothing to go back to yet, so the "today" button is the one that's dead
    assert widget.today_btn.isEnabled() is False


def test_paging_stops_at_the_end_of_the_window_instead_of_wrapping(widget):
    write_window(weeks_back=2, weeks_ahead=2)
    widget._load_cache()

    for _ in range(5):                     # further than the window reaches
        widget._step_week(1)

    assert widget._week_offset == 2        # clamped, not wrapped
    assert widget.next_week_btn.isEnabled() is False
    assert widget.prev_week_btn.isEnabled() is True


def test_paging_stops_at_the_start_of_the_window_too(widget):
    write_window(weeks_back=2, weeks_ahead=2)
    widget._load_cache()

    for _ in range(5):
        widget._step_week(-1)

    assert widget._week_offset == -2
    assert widget.prev_week_btn.isEnabled() is False
    assert widget.next_week_btn.isEnabled() is True


def test_the_today_button_comes_back_to_this_week(widget):
    write_window()
    widget._load_cache()
    widget._step_week(1)
    assert widget.today_btn.isEnabled() is True

    widget._show_current_week()

    assert widget._week_offset == 0
    assert widget.today_btn.isEnabled() is False


def test_the_caption_says_how_far_from_today_you_are(widget):
    write_window()
    widget._load_cache()
    assert "week" not in widget.calendar_caption.text()   # no offset on this week

    widget._step_week(-1)
    assert "-1 week" in widget.calendar_caption.text()
    widget._step_week(-1)
    assert "-2 weeks" in widget.calendar_caption.text()   # pluralised
    widget._step_week(3)
    assert "+1 week" in widget.calendar_caption.text()


def rendered_events(widget):
    """What the grid is actually showing, read off the labels themselves."""
    return [label._full_text for label in widget.week_grid.findChildren(dw.EventLabel)]


def test_paging_shows_the_events_of_the_week_it_moved_to(widget):
    write_window(weeks_back=2, weeks_ahead=2, event_week=2, summary="far future")
    widget._load_cache()

    assert rendered_events(widget) == []          # this week is empty

    widget._step_week(2)

    assert any("far future" in text for text in rendered_events(widget))
    assert widget.next_week_btn.isEnabled() is False

    widget._show_current_week()
    assert rendered_events(widget) == []          # and it goes away again


def test_a_cache_without_a_window_leaves_the_arrows_dead(widget):
    """An older collector wrote a single week and no "weeks" list. Show it,
    and don't offer paging that cannot go anywhere."""
    start = dt.date.fromisoformat(dw._week_start_of_today())
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"week_start": start.isoformat(),
                              "week_end": (start + dt.timedelta(days=6)).isoformat(),
                              "days": [{"date": (start + dt.timedelta(days=i)).isoformat(),
                                        "events": []} for i in range(7)]}})

    widget._load_cache()

    assert widget.prev_week_btn.isEnabled() is False
    assert widget.next_week_btn.isEnabled() is False
    assert widget.calendar_hint.isVisibleTo(widget) is False


# ── an empty week on screen is not an empty calendar ─────────────────
#
# The panel opens on today's week. When the feeds are healthy but this week
# happens to be quiet, an empty grid with no message is indistinguishable
# from the calendar having silently stopped working — and the events are one
# click away the whole time.

def test_an_empty_current_week_points_at_the_other_weeks(widget):
    write_window(weeks_back=2, weeks_ahead=2, event_week=2, summary="later on")
    widget._load_cache()

    assert widget.calendar_hint.isVisibleTo(widget) is True
    text = widget.calendar_hint.text()
    assert "nothing on this week" in text
    assert "1 event in the other weeks" in text   # singular, and counted


def test_paging_to_a_quiet_week_yourself_is_not_nagged_about(widget):
    """Choosing to look at an empty week is not a problem worth a message."""
    write_window(weeks_back=2, weeks_ahead=2, event_week=0, summary="this week")
    widget._load_cache()
    assert widget.calendar_hint.isVisibleTo(widget) is False

    widget._step_week(1)                          # deliberately somewhere empty

    assert widget.calendar_hint.isVisibleTo(widget) is False


def test_a_week_with_events_says_nothing(widget):
    write_window(weeks_back=2, weeks_ahead=2, event_week=0, summary="standup")
    widget._load_cache()

    assert widget.calendar_hint.isVisibleTo(widget) is False


def test_a_window_with_no_events_at_all_sends_you_to_the_diagnostic(widget):
    """Feeds read fine, nothing anywhere in them. The panel cannot tell a
    quiet quarter from the wrong calendar; calendar_feed.py can."""
    write_window(weeks_back=2, weeks_ahead=2, event_week=None)
    widget._load_cache()

    text = widget.calendar_hint.text()
    assert "no events in the 5 weeks collected" in text
    assert "py calendar_feed.py" in text


def test_the_empty_week_hint_does_not_mask_a_stale_collector(widget):
    """A cache from a previous week is the more urgent of the two."""
    stale_start = (dt.date.fromisoformat(dw._week_start_of_today())
                   - dt.timedelta(weeks=1))
    weeks = [{"week_start": stale_start.isoformat(),
              "week_end": (stale_start + dt.timedelta(days=6)).isoformat(),
              "days": [{"date": (stale_start + dt.timedelta(days=i)).isoformat(),
                        "events": []} for i in range(7)]}]
    write_cache({"generated_at": "2026-08-16T09:30:00",
                 "calendar": {"week_start": weeks[0]["week_start"],
                              "week_end": weeks[0]["week_end"],
                              "days": weeks[0]["days"],
                              "weeks": weeks, "current_week": 0}})

    widget._load_cache()

    assert "hasn't run since" in widget.calendar_hint.text()
