"""``pyaermod.gui_v2.run_results``: what Results shows, from a run's files (T0).

The runs are real AERMOD output (tests/fixtures/output_parser/, see its
README): each ``aermod.out`` is placed in a working directory as a run
of the GUI would leave it, and the view is built from it.
"""

from __future__ import annotations

import gc
import gzip
import os
import shutil
import threading
import weakref
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import pytest

from pyaermod.gui_v2 import run_results as rr
from pyaermod.gui_v2.session import Change, RunRecord, Session, SessionEvent
from pyaermod.runner import AERMODRunResult, parse_aermod_messages

RUNS = Path(__file__).parent / "fixtures" / "output_parser"
AERTEST = Path(__file__).parent / "fixtures" / "gui" / "aermod_recordings" / "aertest"
EPA = Path(__file__).parent / "fixtures" / "epa_official"


def _record(case: str, tmp_path: Path, number: int = 1,
            work_dir: Optional[Path] = None) -> RunRecord:
    wd = work_dir or tmp_path / case
    wd.mkdir(parents=True, exist_ok=True)
    started = datetime.now() - timedelta(seconds=1)
    deck = wd / "pyaermod_gui.inp"
    shutil.copy(RUNS / case / "aermod.inp", deck)
    out = wd / "pyaermod_gui.out"
    shutil.copy(RUNS / case / "aermod.out", out)
    for plot in (RUNS / case).glob("*.plt"):
        shutil.copy(plot, wd)
    messages = parse_aermod_messages(out)
    result = AERMODRunResult(success=True, input_file=str(deck), return_code=0,
                             output_file=str(out), messages=messages,
                             finished_successfully=True)
    return RunRecord(number=number, work_dir=wd, deck_path=deck, started_at=started,
                     finished_at=datetime.now(), result=result)


def test_flags_are_kept_on_the_maxima(tmp_path):
    view = rr.build_view(_record("calm_missing", tmp_path))
    assert view.succeeded and view.headline == "Run 1 succeeded"
    tables = {t.averaging_period: t for t in view.concentration_tables()}
    assert list(tables) == ["1HR", "3HR", "24HR", "PERIOD"]
    day = tables["24HR"].max_row
    assert (day["value_text"], day["flag"]) == ("15.94753", "b")
    assert rr.FLAG_MEANINGS["b"] == "includes calm and missing hours"


def test_deposition_is_shown_as_deposition(tmp_path):
    view = rr.build_view(_record("conc_ddep", tmp_path))
    assert [t.averaging_period for t in view.concentration_tables()] == ["1HR", "24HR", "PERIOD"]
    dep = view.deposition_tables()
    assert [(t.output_type, t.averaging_period, t.units) for t in dep] == [
        ("DDEP", "1HR", "g/m^2"), ("DDEP", "24HR", "g/m^2"), ("DDEP", "PERIOD", "g/m^2")]
    assert dep[0].max_row["value_text"] == "0.00274"
    # Pollutant OTHER has no NAAQS.
    assert view.naaqs == ()


def test_a_deposition_only_run_has_no_concentration_tables(tmp_path):
    view = rr.build_view(_record("ddep_only", tmp_path))
    assert view.concentration_tables() == []
    assert [t.output_type for t in view.deposition_tables()] == ["DDEP"] * 3


def test_a_deposition_only_run_is_mapped_as_deposition(tmp_path):
    """Its plot files hold DRY DEPO where a concentration run has AVERAGE CONC."""
    from pyaermod.gui_v2.results_map import map_description

    view = rr.build_view(_record("ddep_only", tmp_path))
    assert [(p.file.name, p.period, p.output_type) for p in view.plots] == [
        ("ddep_01H.plt", "1HR", "DDEP"), ("ddep_PERIOD.plt", "PERIOD", "DDEP")]
    one = view.plots[0]
    assert one.title == "1ST highest 1-HR dry deposition values, source group ALL"
    assert view.plot_units(one) == "g/m^2"
    # The plot file's peak is the summary table's: 0.00274 at (519.62, -300.00).
    x, y, value = one.peak
    assert (round(x, 2), round(y, 2), value) == (519.62, -300.0, 0.00274)
    assert view.deposition_tables()[0].max_value == pytest.approx(value)
    assert map_description(one, "g/m²") == (
        "Dry deposition map of the 1ST highest 1-HR dry deposition values, source group "
        "ALL from ddep_01H.plt: 72 receptors, highest 0.00274 g/m² at (519.62, -300.00).")
    assert [f.name for f in view.files] == [
        "pyaermod_gui.inp", "pyaermod_gui.out", "ddep_01H.plt", "ddep_PERIOD.plt"]


def test_a_design_value_table_is_labelled_with_its_rank():
    """Headings as AERMOD prints them (full_year here, EPA's testpm25)."""
    assert rr.table_qualifier("THE SUMMARY OF HIGHEST 24-HR RESULTS") == ""
    assert rr.table_qualifier("THE SUMMARY OF MAXIMUM PERIOD ( 96 HRS) RESULTS") == ""
    assert rr.table_qualifier("THE SUMMARY OF MAXIMUM ANNUAL RESULTS AVERAGED OVER 5 YEARS") == ""
    assert rr.table_qualifier(
        "THE SUMMARY OF MAXIMUM 1ST-HIGHEST MAX DAILY 1-HR RESULTS AVERAGED OVER 1 YEARS") == ""
    assert rr.table_qualifier(
        "THE SUMMARY OF MAXIMUM 4TH-HIGHEST MAX DAILY 1-HR RESULTS AVERAGED OVER 1 YEARS"
    ) == "4th-highest daily maximum, averaged over 1 year"
    assert rr.table_qualifier(
        "THE SUMMARY OF MAXIMUM 8TH-HIGHEST 24-HR RESULTS AVERAGED OVER 5 YEARS"
    ) == "8th-highest, averaged over 5 years"


def test_aermods_own_design_value_is_compared_with_the_naaqs(tmp_path):
    """SO2, AVERTIME 1 ANNUAL, a year of met: AERMOD's 4TH-HIGHEST table."""
    view = rr.build_view(_record("full_year", tmp_path))
    [check] = view.naaqs
    assert check.label == "SO2 1-hour (99th percentile of daily max)"
    assert check.basis == "design value"
    assert check.how == ('AERMOD\'s table "THE SUMMARY OF MAXIMUM 4TH-HIGHEST MAX DAILY '
                         '1-HR RESULTS AVERAGED OVER 1 YEARS" (1 year of met data)')
    assert check.value == pytest.approx(76.07952, abs=5e-6)
    assert check.location == pytest.approx((519.62, -300.0))
    assert check.level_ugm3 == pytest.approx(196.39, abs=0.01)
    # The deck adds no BACKGRND, and the verdict says so (code-G10).
    assert check.verdict == "Below the NAAQS (modelled value only: the run added no background concentration)"
    assert check.level_text == "196.4 µg/m³ (75 ppb)"


def test_a_design_value_table_at_another_rank_is_not_a_screen(tmp_path):
    """SO2 with RECTABLE 1 8TH: the only 1-hour table is the 8th-highest daily
    maximum, which can be below the 4th-highest design value."""
    view = rr.build_view(_record("so2_8th_only", tmp_path))
    [check] = view.naaqs
    assert check.label == "SO2 1-hour (99th percentile of daily max)"
    assert check.basis == "not compared"
    assert check.value is None
    assert check.verdict == "Not compared"
    assert check.how == ("the run has only AERMOD's 1-HR table of the 8th-highest daily "
                         "maximum, averaged over 1 year, which can be below the design "
                         "value; the design value is the 4th-highest")


def test_a_file_changed_after_the_run_is_not_offered(tmp_path):
    record = _record("calm_missing", tmp_path)
    view = rr.build_view(record)
    assert view.deck.read() == record.deck_path.read_bytes()
    record.deck_path.write_text("CO STARTING\n")
    with pytest.raises(rr.StaleFileError, match="has changed since run 1 finished"):
        view.deck.read()


def test_a_run_that_did_not_start_has_no_results(tmp_path):
    wd = tmp_path / "run"
    wd.mkdir()
    (wd / "pyaermod_gui.inp").write_text("CO STARTING\n")
    record = RunRecord(number=1, work_dir=wd, deck_path=wd / "pyaermod_gui.inp",
                       started_at=datetime.now(), finished_at=datetime.now(),
                       error="no aermod on PATH")
    view = rr.build_view(record)
    assert not view.succeeded and view.results is None
    assert view.detail == "AERMOD could not be run: no aermod on PATH"
    assert [f.name for f in view.files] == ["pyaermod_gui.inp"]


def test_views_are_built_when_runs_finish_and_kept(tmp_path):
    session = Session()
    unsubscribe = rr.watch(session)
    record = _record("full_year", tmp_path)
    session.runs.append(record)
    session._emit(Change(SessionEvent.RUN_FINISHED, run=record))
    view = rr.view_of(record)
    # The files are overwritten by a later run in the same directory ...
    shutil.copy(RUNS / "calm_missing" / "aermod.out", record.work_dir / "pyaermod_gui.out")
    later = _record("calm_missing", tmp_path, number=2, work_dir=record.work_dir)
    session.runs.append(later)
    # ... and the first run's view still holds its own values.
    assert rr.view_of(record) is view
    assert list(view.results.concentrations) == ["ANNUAL", "1HR"]
    assert rr.overwritten_by(session, record) is later
    assert rr.overwritten_by(session, later) is None
    assert rr.completed_runs(session) == [later, record]
    unsubscribe()
    assert session._observers == []


def test_a_view_goes_with_its_run(tmp_path):
    """The cache holds a view only while its run record is alive."""
    record = _record("calm_missing", tmp_path)
    view = rr.view_of(record)
    assert rr.view_of(record) is view
    key, alive = id(record), weakref.ref(record)
    del record
    gc.collect()
    assert alive() is None
    assert key not in rr._VIEWS
    # The view is still usable on its own.
    assert view.headline == "Run 1 succeeded" and view.started_at is not None


def test_a_view_is_read_in_a_thread_of_its_own(tmp_path, monkeypatch):
    """prepare() returns at once; the view is built once, in another thread."""
    release, threads, real = threading.Event(), [], rr.build_view

    def slow(record):
        threads.append(threading.current_thread())
        assert release.wait(timeout=20)
        return real(record)

    monkeypatch.setattr(rr, "build_view", slow)
    record = _record("calm_missing", tmp_path)
    future = rr.prepare(record)
    assert rr.prepare(record) is future          # one build, however many ask
    assert rr.cached_view(record) is None and not future.done()
    release.set()
    view = future.result(timeout=20)
    assert threads == [threads[0]] and threads[0] is not threading.current_thread()
    assert rr.cached_view(record) is view and rr.view_of(record) is view
    assert rr.prepare(record).result() is view


def test_a_failed_build_is_kept_until_retried(tmp_path, monkeypatch):
    """A view that cannot be built is not built again each time it is asked for."""
    calls, real = [], rr.build_view

    def boom(record):
        calls.append(record.number)
        raise RuntimeError("unreadable")

    monkeypatch.setattr(rr, "build_view", boom)
    record = _record("calm_missing", tmp_path)
    future = rr.prepare(record)
    with pytest.raises(RuntimeError, match="unreadable"):
        future.result(timeout=20)
    assert rr.prepare(record) is future
    with pytest.raises(RuntimeError, match="unreadable"):
        rr.view_of(record)
    assert rr.cached_view(record) is None
    assert str(rr.build_error(record)) == "unreadable"
    assert calls == [1]
    # The user asks again, and now the files can be read.
    monkeypatch.setattr(rr, "build_view", real)
    view = rr.retry(record).result(timeout=20)
    assert view.headline == "Run 1 succeeded"
    assert rr.build_error(record) is None and rr.cached_view(record) is view
    assert rr.retry(record).result() is view      # a built view is not rebuilt


def test_watch_starts_the_view_without_waiting_for_it(tmp_path, monkeypatch):
    """The RUN_FINISHED observer returns before the run's files are read."""
    release, real = threading.Event(), rr.build_view
    monkeypatch.setattr(rr, "build_view",
                        lambda record: (release.wait(timeout=20), real(record))[1])
    session = Session()
    unsubscribe = rr.watch(session)
    record = _record("calm_missing", tmp_path)
    session.runs.append(record)
    session._emit(Change(SessionEvent.RUN_FINISHED, run=record))
    assert rr.cached_view(record) is None        # still being read
    release.set()
    assert rr.view_of(record).headline == "Run 1 succeeded"
    unsubscribe()


def _epa_layout_run(tmp_path: Path) -> RunRecord:
    """AERTEST as a run of EPA's own deck leaves it: working directory
    ``inputs/``, outputs in ``../Outputs``, ``../plotfiles`` and
    ``../postfiles`` (the recording's files, written by the real binary)."""
    root = tmp_path / "aermod_test_cases"
    for folder in ("inputs", "Outputs", "plotfiles", "postfiles"):
        (root / folder).mkdir(parents=True)
    wd = root / "inputs"
    started = datetime.now() - timedelta(seconds=1)
    deck = wd / "pyaermod_gui.inp"
    shutil.copy(EPA / "aertest.inp", deck)          # names ../plotfiles/AERTEST_01H.PLT
    out = wd / "pyaermod_gui.out"
    shutil.copy(AERTEST / "outputs" / "aermod.out", out)
    shutil.copy(AERTEST / "outputs" / "AERTEST.SUM", root / "Outputs")
    shutil.copy(AERTEST / "outputs" / "AERTEST_01H.PLT", root / "plotfiles")
    with gzip.open(AERTEST / "outputs" / "AERTEST_01H.PST.gz") as src:
        (root / "postfiles" / "AERTEST_01H.PST").write_bytes(src.read())
    result = AERMODRunResult(success=True, input_file=str(deck), return_code=0,
                             output_file=str(out), messages=parse_aermod_messages(out),
                             finished_successfully=True)
    return RunRecord(number=1, work_dir=wd, deck_path=deck, started_at=started,
                     finished_at=datetime.now(), result=result)


def test_the_plot_files_and_postfiles_are_the_ones_the_deck_names(tmp_path):
    """An imported deck's PLOTFILE ../plotfiles/X.PLT is found where AERMOD wrote it."""
    record = _epa_layout_run(tmp_path)
    root = record.work_dir.parent
    # A plot file of an earlier run in the working directory is not this run's.
    old = record.work_dir / "EARLIER.PLT"
    shutil.copy(root / "plotfiles" / "AERTEST_01H.PLT", old)
    long_ago = record.started_at.timestamp() - 3600
    os.utime(old, (long_ago, long_ago))
    view = rr.build_view(record)
    assert [(p.file.name, p.file.path.parent.name, p.period) for p in view.plots] == [
        ("AERTEST_01H.PLT", "plotfiles", "1HR")]
    assert [(f.name, f.path.parent.name) for f in view.postfiles] == [
        ("AERTEST_01H.PST", "postfiles")]
    [check] = view.naaqs
    # Four days of hourly values: no design value (live-G6).
    assert check.basis == "short record"
    assert check.verdict.startswith("Not a design value: 4 days of hourly values, and the "
                                    "NAAQS form needs 3 years. This value is above")
    assert check.how.startswith("design value computed by pyaermod from AERTEST_01H.PST")
    assert check.value == pytest.approx(753.65603, abs=5e-6)


def test_a_postfile_too_large_to_read_is_named_in_the_screening_row(tmp_path, monkeypatch):
    # AERTEST_01H.PST is 1.4 MB.
    monkeypatch.setattr(rr, "POSTFILE_DESIGN_VALUE_MAX_BYTES", 1024 * 1024)
    view = rr.build_view(_epa_layout_run(tmp_path))
    [check] = view.naaqs
    assert check.basis == "screening"
    assert check.how == ("the highest 1-HR value in AERMOD's summary table (AERTEST_01H.PST "
                         "not read for a design value: larger than 1 MB)")
    # Still offered for download.
    assert [f.name for f in view.postfiles] == ["AERTEST_01H.PST"]


def test_deck_lines_follow_the_pathway():
    deck = ("CO STARTING\n** a comment\n   ERRORFIL  ../Outputs/E.OUT\n"
            "OU STARTING\n   PLOTFILE  1  ALL  FIRST  \"my plots/a.plt\"\nOU FINISHED\n")
    assert list(rr.deck_lines(deck)) == [
        ("CO STARTING", []), ("CO ERRORFIL", ["../Outputs/E.OUT"]), ("OU STARTING", []),
        ("OU PLOTFILE", ["1", "ALL", "FIRST", "my plots/a.plt"]), ("OU FINISHED", [])]


def test_a_run_that_could_not_start_is_listed(tmp_path):
    session = Session()
    ran = _record("calm_missing", tmp_path)
    wd = tmp_path / "second"
    wd.mkdir()
    (wd / "pyaermod_gui.inp").write_text("CO STARTING\n")
    did_not = RunRecord(number=2, work_dir=wd, deck_path=wd / "pyaermod_gui.inp",
                        started_at=datetime.now(), finished_at=datetime.now(),
                        error="no aermod on PATH")
    in_progress = RunRecord(number=3, work_dir=wd, deck_path=wd / "pyaermod_gui.inp",
                            started_at=datetime.now())
    session.runs.extend([ran, did_not, in_progress])
    assert rr.completed_runs(session) == [did_not, ran]
    view = rr.view_of(did_not)
    assert (view.headline, view.ran) == ("Run 2 failed", False)


def test_period_labels():
    assert rr.period_label("1HR") == "1-HR" and rr.period_label("PERIOD") == "PERIOD"
    assert sorted(["PERIOD", "24HR", "1HR", "ANNUAL", "3HR"], key=rr.period_sort_key) == [
        "1HR", "3HR", "24HR", "PERIOD", "ANNUAL"]


def test_an_annual_no2_table_without_a_year_count_is_only_a_lower_bound():
    """AERMOD titles its ANNUAL table "... AVERAGED OVER N YEARS"; a title
    without the count could be several years, whose average the NO2 design
    value (the highest single year) can exceed."""
    from types import SimpleNamespace

    annual = SimpleNamespace(units="ug/m^3", max_value=90.0, max_location=(1.0, 2.0),
                             title="THE SUMMARY OF MAXIMUM ANNUAL RESULTS",
                             output_type="CONC", averaging_period="ANNUAL")
    results = SimpleNamespace(run_info=SimpleNamespace(pollutant_id="NO2"),
                              concentrations={"ANNUAL": annual}, summaries=[annual])
    [check] = [c for c in rr.naaqs_checks(results) if c.standard.averaging_period == "annual"]
    assert check.basis == "lower bound"
    assert "Below the NAAQS" not in check.verdict


@pytest.mark.parametrize("so_lines, adds", [
    ("   SRCGROUP  ALL\n", False),
    ("   BACKGRND  ANNUAL  5.0\n   SRCGROUP  ALL\n", False),
    ("   BACKGRND  ANNUAL  5.0\n   SRCGROUP  ALL  BACKGROUND\n", True),
    ("   BACKGRND  ANNUAL  5.0\n   SRCGROUP  ALL\n   SRCGROUP  G1  STACK1  background\n", True),
    ("   SRCGROUP  ALL  BACKGROUND\n", False),
])
def test_a_background_counts_only_when_a_source_group_names_it(tmp_path, so_lines, adds):
    """AERMOD adds BACKGRND to the groups whose card names BACKGROUND and to
    no other, so a deck with BACKGRND and a bare SRCGROUP ALL adds none."""
    record = _record("calm_missing", tmp_path)
    deck = record.deck_path.read_text()
    assert "   SRCGROUP  ALL\n" in deck
    record.deck_path.write_text(deck.replace("   SRCGROUP  ALL\n", so_lines))
    assert rr._adds_background(record) is adds
