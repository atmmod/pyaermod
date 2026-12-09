"""
End-to-end regression against a real AERMOD binary.

Skips if `aermod` isn't on PATH. When it's present, this module:

1. Copies tests/fixtures/epa_official/aertest.inp + AERMET2.{SFC,PFL}
   into a temp directory and rewrites the met paths to bare filenames
2. Runs AERMOD once (shared session fixture) via the `AERMODRunner`
3. Asserts the run finishes successfully with the EPA success marker
4. Parses the AERTEST plotfile the run produced and confirms:
   - the headline peak concentration is in the expected range, and
   - **every receptor** matches EPA's published reference plotfile
     (tests/fixtures/epa_official/AERTEST_01H.PLT) to a tight tolerance.
5. Runs the three decks recorded in tests/fixtures/runner/ (a success,
   fatal error E480 at run time and E500 at setup, both of which AERMOD
   ends with exit code 0) and checks that the runner takes AERMOD's
   verdict from the .out file and that the recordings still match; runs
   the E322 (OPENPIT) and E140 (SRCGROUP) decks recorded there; and stops
   a run with SIGTERM part way through to check that the result names the
   signal.

Step 4's full-field comparison is the regulatory-grade check: it proves
pyaermod drives the real AERMOD Fortran to reproduce EPA's own published
concentrations, not merely that a run completes. The reference file was
produced by EPA with AERMOD 26135 (its data rows are identical to the
24142 release's); a gfortran -O2 build of the same EPA
source reproduces all 144 AERTEST receptors bit-for-bit (to the 5 decimal
places the PLT format carries), so the tolerance below is tight with only
modest headroom for cross-compiler last-digit rounding.

One working end-to-end test matters more than any number of mocked
ones: it proves our input files are actually acceptable to the real
AERMOD Fortran code *and* numerically correct.

To enable locally:
    Make sure the `aermod` binary is on PATH, then:
    pytest tests/test_real_aermod.py -v
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from pyaermod import AERMODRunner, parse_aermod_messages, read_plotfile

FIXT = Path(__file__).parent / "fixtures" / "epa_official"

# Empirically, a gfortran -O2 build of the EPA AERMOD source reproduces the
# vendored EPA reference plotfile exactly. We allow a small relative tolerance
# (0.01%) plus a tiny absolute floor so the test stays robust to last-digit
# rounding differences across compilers/platforms while still catching any real
# regression (an input-generation bug shifts concentrations by far more than
# this). Loosen `REL_TOL` toward 1e-3 only if a CI compiler shows genuine drift.
REL_TOL = 1e-4
ABS_TOL = 1e-3



def _aermod_available() -> bool:
    return shutil.which("aermod") is not None


pytestmark = pytest.mark.skipif(
    not _aermod_available(),
    reason="AERMOD binary not found on PATH",
)


def _prepare_workdir(work: Path) -> Path:
    """Copy AERTEST + met files into `work` and rewrite met paths.

    AERTEST's shipped input file uses relative paths of the form
    `../meteorology/AERMET2.SFC`. We flatten that to bare filenames
    so the test doesn't depend on the EPA archive layout.
    """
    shutil.copy(FIXT / "AERMET2.SFC", work / "AERMET2.SFC")
    shutil.copy(FIXT / "AERMET2.PFL", work / "AERMET2.PFL")
    text = (FIXT / "aertest.inp").read_text(encoding="utf-8")
    # Flatten every relative path that assumed the EPA archive layout.
    # EPA's 26135 archive spells the met files in lower case
    # (aermet2.sfc); the vendored copies keep the upper-case names, which
    # matters on case-sensitive filesystems (Linux CI).
    replacements = {
        "../meteorology/AERMET2.SFC": "AERMET2.SFC",
        "../meteorology/AERMET2.PFL": "AERMET2.PFL",
        "../meteorology/aermet2.sfc": "AERMET2.SFC",
        "../meteorology/aermet2.pfl": "AERMET2.PFL",
        "../Outputs/AERTEST_ERRORS.OUT": "AERTEST_ERRORS.OUT",
        "../Outputs/AERTEST.SUM": "AERTEST.SUM",
        "../plotfiles/AERTEST_01H.PLT": "AERTEST_01H.PLT",
        "../postfiles/AERTEST_01H.PST": "AERTEST_01H.PST",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    inp_path = work / "aertest.inp"
    inp_path.write_text(text, encoding="utf-8")
    return inp_path


@pytest.fixture(scope="session")
def aertest_run(tmp_path_factory):
    """Run the EPA AERTEST case once for the whole module.

    Returns the (RunResult, working_dir) pair so each test can make its
    own assertions without paying for repeated AERMOD invocations.
    """
    work = tmp_path_factory.mktemp("aertest")
    inp_path = _prepare_workdir(work)
    result = AERMODRunner().run(str(inp_path), working_dir=str(work), timeout=300)
    return result, work


def _receptor_conc_map(plot) -> dict[tuple[float, float], float]:
    """Map (x, y) -> concentration for every receptor in a parsed plotfile."""
    conc_col = plot.concentration_column
    assert conc_col, f"no concentration column in plotfile: {plot.column_names}"
    out: dict[tuple[float, float], float] = {}
    for r in plot.records:
        val = r[conc_col]
        if isinstance(val, (int, float)):
            out[(round(r["X"], 3), round(r["Y"], 3))] = val
    return out


def test_aermod_runs_aertest_successfully(aertest_run):
    """The canonical EPA AERTEST case must run to completion under the
    real AERMOD Fortran binary."""
    result, _work = aertest_run

    assert result.success, (
        f"AERMOD failed: return_code={result.return_code} "
        f"stderr={(result.stderr or '')[:500]}"
    )

    # Main .out file must have the success marker. "FINISHES SUCCESSFULLY"
    # alone is not enough: a run that fails after setup still prints
    # "*** SETUP Finishes Successfully ***".
    out_text = Path(result.output_file).read_text(encoding="latin-1")
    assert "AERMOD FINISHES SUCCESSFULLY" in out_text.upper(), \
        "AERMOD .out missing success marker"
    assert result.finished_successfully
    assert result.fatal_count == 0


def test_aermod_aertest_peak_concentration(aertest_run):
    """After running, the AERTEST case's 1-hour high-1st peak should
    match the EPA-published value within a modest tolerance."""
    result, work = aertest_run
    assert result.success

    plots = list(work.glob("*.PLT")) + list(work.glob("*.plt"))
    if not plots:
        pytest.skip("AERTEST did not produce a .PLT file in this run")

    peak = max(_receptor_conc_map(read_plotfile(plots[0])).values())
    # EPA reference peak for AERTEST 1-HR is ~753.66 ug/m^3. Broad bounds
    # here; the bit-level check lives in the reference-comparison test.
    assert 400 < peak < 1500, (
        f"Peak concentration {peak} outside expected AERTEST range"
    )


def test_aermod_aertest_matches_epa_reference(aertest_run):
    """Every AERTEST receptor must match EPA's published reference plotfile.

    This is the regulatory-grade regression: it proves pyaermod drives the
    real AERMOD Fortran to reproduce EPA's own published concentrations
    receptor-for-receptor, not merely that a run completes.
    """
    result, work = aertest_run
    assert result.success

    plots = list(work.glob("*.PLT")) + list(work.glob("*.plt"))
    if not plots:
        pytest.skip("AERTEST did not produce a .PLT file in this run")

    got = _receptor_conc_map(read_plotfile(plots[0]))
    ref = _receptor_conc_map(read_plotfile(FIXT / "AERTEST_01H.PLT"))

    # The reference pins the AERTEST grid at 144 receptors.
    assert len(ref) == 144, f"reference receptor count changed: {len(ref)}"
    assert set(got) == set(ref), (
        "receptor coordinates differ from EPA reference; "
        f"symmetric difference: {sorted(set(got) ^ set(ref))[:5]}"
    )

    worst = None  # (rel_diff, coord, got, ref)
    for coord, ref_val in ref.items():
        got_val = got[coord]
        abs_diff = abs(got_val - ref_val)
        rel_diff = abs_diff / abs(ref_val) if ref_val else abs_diff
        if worst is None or rel_diff > worst[0]:
            worst = (rel_diff, coord, got_val, ref_val)
        assert abs_diff <= ABS_TOL + REL_TOL * abs(ref_val), (
            f"Receptor {coord}: got {got_val}, EPA reference {ref_val} "
            f"(abs diff {abs_diff:.6g}, rel diff {rel_diff:.3e}) "
            f"exceeds tolerance (rtol={REL_TOL}, atol={ABS_TOL})"
        )

    # Surface the closeness even on success — useful when CI tightens tol.
    print(
        f"\nAERTEST vs EPA reference: {len(ref)} receptors, "
        f"max rel diff {worst[0]:.3e} at {worst[1]} "
        f"(got {worst[2]}, ref {worst[3]})"
    )


# ---------------------------------------------------------------------------
# Run status: AERMOD's own verdict, not its exit code
#
# AERMOD exits with code 0 even when a fatal error stops the run. These
# tests run the three decks recorded in tests/fixtures/runner/ (see its
# README) and check that the runner reads the verdict from the .out file,
# and that the recordings the default suite replays still match what the
# binary prints.
# ---------------------------------------------------------------------------

RECORDINGS = Path(__file__).parent / "fixtures" / "runner"


def _run_recorded_deck(case: str, work: Path):
    """Run the deck of recording ``case`` with the Albany met files beside it."""
    shutil.copy(FIXT / "AERMET2.SFC", work / "AERMET2.SFC")
    shutil.copy(FIXT / "AERMET2.PFL", work / "AERMET2.PFL")
    inp = work / f"{case}.inp"
    shutil.copy(RECORDINGS / case / "aermod.inp", inp)
    return AERMODRunner(log_level="WARNING").run(str(inp), working_dir=str(work), timeout=300)


def test_run_status_success(tmp_path):
    result = _run_recorded_deck("success", tmp_path)
    assert result.success, result.error_message
    assert result.return_code == 0
    assert result.finished_successfully
    assert result.fatal_count == 0
    assert [m.code for m in result.warning_messages] == [
        "W206", "W361", "W362", "W362", "W214", "W403",
    ]
    assert result.messages == parse_aermod_messages(RECORDINGS / "success" / "aermod.out")


def test_run_status_e480_fails_despite_exit_code_zero(tmp_path):
    """Defect D1: ANNUAL averages with four days of met data (E480)."""
    result = _run_recorded_deck("runtime_error_e480", tmp_path)
    assert result.return_code == 0
    assert result.output_file is not None
    assert result.success is False
    assert not result.finished_successfully
    assert [m.code for m in result.fatal_messages] == ["E480"]
    e480 = result.fatal_messages[0]
    assert e480.text == "Less than 1yr for MULTYEAR, MAXDCONT or ANNUAL Ave"
    assert result.error_message.startswith(
        "E480 MAIN: Less than 1yr for MULTYEAR, MAXDCONT or ANNUAL Ave"
    )
    assert result.messages == parse_aermod_messages(
        RECORDINGS / "runtime_error_e480" / "aermod.out"
    )


def test_run_status_setup_error_e500(tmp_path):
    """A surface file that does not exist stops AERMOD in setup (E500)."""
    result = _run_recorded_deck("setup_error_e500", tmp_path)
    assert result.return_code == 0
    assert result.success is False
    assert [(m.pathway, m.code, m.detail) for m in result.fatal_messages] == [
        ("ME", "E500", "SURFFILE"),
    ]
    assert result.error_message == (
        "E500 MEOPEN: Fatal Error Occurs Opening the Data File of SURFFILE"
    )
    assert result.messages == parse_aermod_messages(
        RECORDINGS / "setup_error_e500" / "aermod.out"
    )


@pytest.mark.parametrize(("case", "code"), [
    ("setup_error_e322_openpit", "E322"),
    ("setup_error_e140_srcgroup", "E140"),
])
def test_run_status_openpit_srcgroup_setup_errors(tmp_path, case, code):
    """The recorded OPENPIT (E322) and SRCGROUP (E140) decks fail."""
    result = _run_recorded_deck(case, tmp_path)
    assert result.return_code == 0
    assert result.success is False
    assert result.fatal_messages[0].code == code
    assert result.messages == parse_aermod_messages(RECORDINGS / case / "aermod.out")


@pytest.mark.skipif(shutil.which("pgrep") is None, reason="needs pgrep to find AERMOD")
def test_sigterm_mid_run_reports_the_signal(tmp_path):
    """SIGTERM part way through a run: the result says so, and resume says todo."""
    import os
    import signal
    import subprocess
    import threading
    import time

    from pyaermod.runner_utils import resume_batch

    def _stop_aermod_once_it_writes():
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            # AERMOD opens aermod.out as it starts, long before it finishes.
            if (tmp_path / "aermod.out").exists():
                found = subprocess.run(
                    ["pgrep", "-x", "-P", str(os.getpid()), "aermod"],
                    capture_output=True, text=True,
                ).stdout.split()
                for pid in found:
                    os.kill(int(pid), signal.SIGTERM)
                if found:
                    return
            time.sleep(0.02)

    killer = threading.Thread(target=_stop_aermod_once_it_writes, daemon=True)
    killer.start()
    result = _run_recorded_deck("killed_sigterm", tmp_path)
    killer.join(timeout=5)

    assert result.return_code == -signal.SIGTERM
    assert result.success is False
    assert result.error_message.startswith(
        "AERMOD was stopped by SIGTERM (signal 15) before it finished"
    )
    inp = tmp_path / "killed_sigterm.inp"
    assert resume_batch([inp], tmp_path) == {"done": [], "todo": [inp]}


@pytest.mark.parametrize("background", [False, True])
def test_calm_and_missing_hours_in_postfiles(tmp_path, background):
    """AERMOD writes a calm or missing hour to a 1-HR POSTFILE as 0.0, and
    leaves it out of its own 24-hour and PERIOD averages.

    HRLOOP (aermod.f) skips CALC for such an hour and still calls POSTFL,
    so the hour has a row per receptor holding zero and nothing marks it.
    AVER (calc2.f) and PERAVE (output.f) divide by the hours left. The
    design-value functions reproduce both from the hourly rows once the
    hours are named (calm_missing=...), which is checked here against the
    24-HR and PERIOD POSTFILEs of the same run, without and with a
    background in the source group.
    """
    import subprocess

    from pyaermod import design_values as dv
    from pyaermod.postfile import read_postfile

    calm_dir = FIXT.parent / "output_parser" / "calm_missing"
    deck = (calm_dir / "aermod.inp").read_text()
    deck = deck.replace("OU STARTING\n",
                        "OU STARTING\n   POSTFILE  1  ALL  PLOT  HOURLY.PST\n"
                        "   POSTFILE  24  ALL  PLOT  DAILY.PST\n"
                        "   POSTFILE  PERIOD  ALL  PLOT  PERIOD.PST\n")
    assert "POSTFILE" in deck
    if background:
        # BACKGRND reaches a group only when its card names BACKGROUND.
        deck = deck.replace("   SRCGROUP  ALL\n",
                            "   BACKGRND  ANNUAL  5.0\n   SRCGROUP  ALL  BACKGROUND\n")
        assert "BACKGROUND" in deck
    (tmp_path / "aermod.inp").write_text(deck)
    shutil.copy(calm_dir / "CALM.SFC", tmp_path)
    shutil.copy(FIXT / "AERMET2.PFL", tmp_path)
    subprocess.run([shutil.which("aermod")], cwd=tmp_path, check=True,
                   capture_output=True, timeout=300)
    out = (tmp_path / "aermod.out").read_text()
    assert "AERMOD Finishes Successfully" in out, out[-2000:]

    df = read_postfile(tmp_path / "HOURLY.PST").data
    stamps = df["date"].astype(str).str.zfill(8)
    calm = dv.calm_and_missing_hours(calm_dir / "CALM.SFC")
    skipped = set(calm)
    assert len(skipped) == 7
    # A row for every hour of the file, calm and missing ones included.
    assert stamps.nunique() == 96 and skipped <= set(stamps)
    by_hour = df.groupby(stamps)["concentration"].agg(["min", "max"])
    # Zero on those hours, the background included.
    assert (by_hour.loc[sorted(skipped)] == 0.0).all().all(), by_hour.loc[sorted(skipped)]
    # The other hours are modelled, and most print a value above zero at
    # some receptor. None takes HRLOOP's ZI <= 0 branch (message 470).
    assert "I470" not in out and "Mixing Height Value is <" not in out
    rest = by_hour.drop(index=sorted(skipped))
    assert (rest["max"] > 0.0).mean() > 0.5
    if background:
        assert (rest["min"] >= 5.0 - 1e-5).mean() > 0.5, rest["min"].describe()

    def keyed(frame, value):
        return frame.set_index(["x", "y", "date"])[value].sort_index()

    # AERMOD's 24-hour averages, from the hourly rows.
    daily = read_postfile(tmp_path / "DAILY.PST").data
    daily = daily.assign(date=dv._parse_yymmddhh_to_date(daily["date"]))
    mine = dv._daily_series(df, "mean", calm)
    assert len(mine) == len(daily) == 4 * 360
    gap = (keyed(mine, "concentration") - keyed(daily, "concentration")).abs()
    assert gap.max() < 1e-4, gap.sort_values().tail()
    # The plain mean of the rows is lower wherever the day had such an hour.
    plain = dv._daily_series(df, "mean")
    assert (keyed(daily, "concentration") - keyed(plain, "concentration")).max() > 1e-3

    # AERMOD's PERIOD average, from the hourly rows.
    period = read_postfile(tmp_path / "PERIOD.PST").data
    annual = dv.annual_mean(df, calm_missing=calm)
    both = annual.merge(period, on=["x", "y"], suffixes=("", "_aermod"))
    assert len(both) == 360
    gap = (both["concentration"] - both["concentration_aermod"]).abs()
    assert gap.max() < 1e-4, both.loc[gap.sort_values().tail().index]
