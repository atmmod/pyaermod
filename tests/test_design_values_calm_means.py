"""24-hour and annual means of hourly rows with the calm and missing hours named.

AERMOD writes such an hour to a 1-HR POSTFILE as 0.0. Its own averages
leave the hour out: AVER (calc2.f) divides a 24-hour sum by the hours
left and by no fewer than 18, PERAVE (output.f) divides the annual sum
by the hours left.
"""

import warnings

import pandas as pd
import pytest

from pyaermod import design_values as dv


def _hourly(days=3, value=10.0, start="2019-01-01", hours=None):
    t = pd.date_range(start, periods=hours or 24 * days, freq="h")
    return pd.DataFrame({
        "x": 0.0, "y": 0.0,
        "date": [f"{s:%y%m%d}{s.hour + 1:02d}" for s in t],
        "concentration": float(value), "ave": "1-HR", "grp": "ALL",
    })


def _calm(f, stamps):
    """Zero the rows of ``stamps``, as AERMOD writes a calm hour."""
    f.loc[f["date"].isin(stamps), "concentration"] = 0.0
    return list(stamps)


def _quiet(fn, *args, **kwargs):
    """Call with every warning an error: the calm hours were named."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        return fn(*args, **kwargs)


def _daily(f, calm):
    return dv._daily_series(f, "mean", calm).set_index("date")["concentration"]


def test_a_24_hour_mean_divides_by_the_hours_that_were_modelled():
    f = _hourly()
    calm = _calm(f, [f"190101{h:02d}" for h in (3, 4, 5, 6)])
    daily = _daily(f, calm)
    assert daily.iloc[0] == pytest.approx(10.0)           # 200 / 20
    assert dv._daily_series(f, "mean").set_index("date")["concentration"].iloc[0] \
        == pytest.approx(200.0 / 24.0)
    assert daily.iloc[1] == pytest.approx(10.0)


def test_a_24_hour_mean_divides_by_no_fewer_than_18_hours():
    f = _hourly()
    calm = _calm(f, [f"190102{h:02d}" for h in range(1, 11)])   # 14 hours left
    assert _daily(f, calm).iloc[1] == pytest.approx(140.0 / 18.0)


def test_a_day_of_calms_is_zero():
    f = _hourly()
    calm = _calm(f, [f"190103{h:02d}" for h in range(1, 25)])
    assert _daily(f, calm).iloc[2] == 0.0


def test_a_short_day_keeps_the_75_percent_floor():
    """DNINT(12 * 0.75 + 0.4) = 9 of a day's 12 rows."""
    f = _hourly(hours=36)
    calm = _calm(f, [f"190102{h:02d}" for h in range(1, 7)])    # 6 of 12 left
    assert _daily(f, calm).iloc[1] == pytest.approx(60.0 / 9.0)


def test_a_named_hour_is_left_out_whatever_its_row_holds():
    """A background added to every row does not count on a calm hour."""
    f = _hourly()
    calm = _calm(f, ["19010103", "19010104"])
    f["concentration"] += 5.0
    assert _daily(f, calm).iloc[0] == pytest.approx(15.0)


def test_block_averages_are_not_changed():
    f = _hourly(days=3).iloc[23::24].assign(ave="24-HR")
    got = _quiet(_daily, f, ["19010124"])
    assert list(got) == [10.0, 10.0, 10.0]


@pytest.mark.parametrize("fn, kwargs", [
    (dv.pm25_24hr_design_value, {"n_years": 1}),
    (dv.pm10_24hr_design_value, {"rank": 1}),
    (dv.nth_highest_daily_max_design_value, {"rank": 1, "daily": "mean"}),
])
def test_the_24_hour_forms_take_the_calm_hours(fn, kwargs):
    f = _hourly(days=365)
    calm = _calm(f, [f"19{m:02d}{d:02d}{h:02d}" for m in range(1, 13)
                     for d in range(1, 29) for h in (1, 2, 3)])
    with pytest.warns(UserWarning, match="divides by the number of rows"):
        low = fn(f, **kwargs)
    got = _quiet(fn, f, calm_missing=calm, **kwargs)
    assert got["concentration"].iloc[0] == pytest.approx(10.0)
    # Rank 1 finds a day without calms either way; a lower rank would not.
    assert low["concentration"].iloc[0] == pytest.approx(10.0)


def test_the_98th_percentile_rises_when_every_day_has_calms():
    f = _hourly(days=365)
    calm = _calm(f, [s for s in f["date"] if s[6:] in ("01", "02", "03")])
    with pytest.warns(UserWarning, match="divides by the number of rows"):
        low = dv.pm25_24hr_design_value(f, n_years=1)
    got = _quiet(dv.pm25_24hr_design_value, f, n_years=1, calm_missing=calm)
    assert low["concentration"].iloc[0] == pytest.approx(210.0 / 24.0)
    assert got["concentration"].iloc[0] == pytest.approx(10.0)


def test_an_annual_mean_divides_by_the_hours_that_were_modelled():
    f = _hourly(days=365)
    calm = _calm(f, list(f["date"].iloc[::10]))
    with pytest.warns(UserWarning, match="divides by the number of rows"):
        low = dv.annual_mean(f)
    got = _quiet(dv.annual_mean, f, calm_missing=calm)
    assert low["concentration"].iloc[0] == pytest.approx(9.0)
    assert got["concentration"].iloc[0] == pytest.approx(10.0)


@pytest.mark.parametrize("pollutant", ["PM2.5", "PM10", "PM2.5_annual", "NO2_annual",
                                       "SO2_annual"])
def test_the_report_passes_the_calm_hours_to_every_mean(pollutant):
    f = _hourly(days=365)
    calm = _calm(f, [s for s in f["date"] if s[6:] in ("01", "02", "03")])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        # One year where a form names three, or sets the PM10 rank.
        warnings.filterwarnings("ignore", message=".*year")
        got = dv.naaqs_compliance_report(pollutant, f, calm_missing=calm)
    assert got["design_value"].iloc[0] == pytest.approx(10.0)


def test_the_annual_no2_coverage_still_counts_the_calm_hours():
    """Blanked, the calm hours are still hours of the year with data."""
    f = _hourly(days=365)
    calm = _calm(f, [s for s in f["date"] if int(s[6:]) <= 7])   # 29 % of hours
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        got = dv.naaqs_compliance_report("NO2_annual", f, calm_missing=calm)
    assert got["design_value"].iloc[0] == pytest.approx(10.0)


def test_calm_hours_that_match_no_row_warn():
    f = _hourly()
    with pytest.warns(UserWarning, match="none of the calm or missing hours"):
        dv.annual_mean(f, calm_missing=["88030101"])
    with pytest.warns(UserWarning, match="none of the calm or missing hours"):
        dv.pm25_24hr_design_value(f, n_years=1, calm_missing=["88030101"])
