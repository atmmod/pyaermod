"""
US National Ambient Air Quality Standards (NAAQS) reference table.

Constants reflect the standards in effect as of the 2024 EPA NAAQS
review. Concentration units are micrograms per cubic meter (µg/m³)
for particulate matter and parts per billion (ppb) for gaseous
pollutants, mirroring 40 CFR Part 50.

For each pollutant the entry encodes:

- ``averaging_period`` — averaging period of the standard
- ``form`` — statistical form ("annual", "98th percentile", etc.)
- ``level`` — numeric standard
- ``units`` — "ug/m3" or "ppb"
- ``cfr_reference`` — the 40 CFR Part 50 section and appendix
- ``primary`` — False for the one secondary standard listed, annual SO2

This is a *reference* table only. Per-pollutant design-value math
lives in :mod:`pyaermod.design_values`. The levels are compared with
unrounded modelled values, as Appendix W (40 CFR 51) 9.2.2(b) says
modelled concentrations should not be rounded; the rounding conventions
of the Part 50 appendices apply to monitored design values.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NAAQSStandard:
    """One NAAQS row.

    ``percentile`` is set for the standards whose design value is an
    annual percentile of daily values read off a rank table (40 CFR 50
    appendices N, S and T); :meth:`design_rank` turns it into the rank
    AERMOD's MAXDCONT/MXDYBYYR outputs and the design-value functions in
    :mod:`pyaermod.design_values` work with.
    """
    pollutant: str
    averaging_period: str
    form: str
    level: float
    units: str
    cfr_reference: str
    percentile: float | None = None
    #: False for a secondary (welfare) standard that has no primary twin
    #: in the table. :func:`get_naaqs` returns it when asked for by name;
    #: :func:`naaqs_averaging_periods` lists primary standards only.
    primary: bool = True

    @property
    def level_ugm3(self) -> float:
        """The level in µg/m³, the unit AERMOD reports concentrations in.

        Standards set in ppb are converted with :func:`ppb_to_ugm3` at the
        reference conditions of 40 CFR 50.3 (25 °C, 760 mm Hg): 75 ppb of
        SO2 is 196.4 µg/m³ and 100 ppb of NO2 is 188.0 µg/m³.
        """
        if self.units == "ug/m3":
            return self.level
        if self.units == "ppb":
            return ppb_to_ugm3(self.pollutant, self.level)
        raise ValueError(f"cannot convert {self.units!r} to ug/m3")

    def design_rank(self, n_days: int = 366) -> int:
        """Rank (1 = highest) of this standard's percentile in a year.

        The rank comes from the appendix tables via
        :func:`pyaermod.design_values.naaqs_percentile_rank`; for a full
        year that is the 8th-highest daily value for the 98th percentile
        (1-hour NO2, 24-hour PM2.5) and the 4th-highest for the 99th
        (1-hour SO2). Raises ``ValueError`` for a standard whose form is
        not a percentile.
        """
        if self.percentile is None:
            raise ValueError(
                f"the {self.pollutant} {self.averaging_period} NAAQS is not "
                f"a percentile form ({self.form}); it has no design rank"
            )
        from .design_values import naaqs_percentile_rank  # avoid a cycle
        return naaqs_percentile_rank(n_days, self.percentile)


# The primary PM2.5 standards are in 50.20 (89 FR 16202, 2024): the
# annual level went from 12.0 (50.18) to 9.0 and the 24-hour level stayed
# at 35. The annual PM10 standard was revoked in 2006.

NAAQS_TABLE: dict[str, list[NAAQSStandard]] = {
    "PM2.5": [
        NAAQSStandard("PM2.5", "annual", "annual mean", 9.0, "ug/m3",
                      "40 CFR 50.20(a), (b); App. N"),
        NAAQSStandard("PM2.5", "24-hour", "98th percentile", 35.0, "ug/m3",
                      "40 CFR 50.20(a), (c); App. N", percentile=98.0),
    ],
    "PM10": [
        NAAQSStandard("PM10", "24-hour",
                      "expected exceedances <= 1 per year (3-yr avg)",
                      150.0, "ug/m3", "40 CFR 50.6(a); App. K"),
    ],
    "NO2": [
        NAAQSStandard("NO2", "annual", "annual mean", 53.0, "ppb",
                      "40 CFR 50.11(a), (e); App. S"),
        NAAQSStandard("NO2", "1-hour", "98th percentile of daily max",
                      100.0, "ppb", "40 CFR 50.11(b), (f); App. S", percentile=98.0),
    ],
    "SO2": [
        NAAQSStandard("SO2", "1-hour", "99th percentile of daily max",
                      75.0, "ppb", "40 CFR 50.17", percentile=99.0),
        # Secondary standard (89 FR 105785, Dec. 2024): the three-year
        # average of annual means (App. T 3.2, 5.2).
        NAAQSStandard("SO2", "annual", "annual mean (3-yr avg)", 10.0, "ppb",
                      "40 CFR 50.21; App. T", primary=False),
    ],
    "CO": [
        NAAQSStandard("CO", "1-hour",
                      "not exceeded more than once per year",
                      35_000.0, "ppb", "40 CFR 50.8"),
        NAAQSStandard("CO", "8-hour",
                      "not exceeded more than once per year",
                      9_000.0, "ppb", "40 CFR 50.8"),
    ],
    "O3": [
        NAAQSStandard("O3", "8-hour", "annual 4th-highest daily max (3-yr avg)",
                      70.0, "ppb", "40 CFR 50.19"),
    ],
    "Pb": [
        NAAQSStandard("Pb", "rolling 3-month",
                      "rolling 3-month avg max", 0.15, "ug/m3",
                      "40 CFR 50.16"),
    ],
}


#: Molecular weights (g/mol) of the gaseous NAAQS pollutants.
MOLECULAR_WEIGHTS: dict[str, float] = {
    "SO2": 64.064,
    "NO2": 46.0055,
    "CO": 28.010,
    "O3": 47.997,
}

#: Volume of a mole of ideal gas (litres) at the reference conditions of
#: 40 CFR 50.3, 25 °C and 760 mm Hg: R * 298.15 K / 101.325 kPa.
MOLAR_VOLUME_L = 24.465


def ppb_to_ugm3(pollutant: str, ppb: float) -> float:
    """Convert a mixing ratio in ppb to a concentration in µg/m³.

    ``µg/m³ = ppb * M / 24.465`` with the molecular weight ``M`` from
    :data:`MOLECULAR_WEIGHTS` and the molar volume at 25 °C and 1 atm
    (40 CFR 50.3). Raises ``KeyError`` for a pollutant that is not a gas
    in the table (particulate matter and lead are set in µg/m³ already).

    NOTE: AERMOD converts a ``BACKGRND`` or ozone value given in ppb with
    rounded constants (``modules.f``: ``NO2_PPB = 0.5319`` and
    ``SO2_PPB = 0.3823`` ppb per µg/m³, ``CO_PPB = 1.144`` and
    ``O3_PPB = 1.960`` µg/m³ per ppb). They give 1.8800, 2.6157, 1.144
    and 1.960 µg/m³ per ppb, against 1.8805, 2.6186, 1.1449 and 1.9619
    here, a difference of 0.03 % to 0.11 %. The 1-hour SO2 level is
    196.4 µg/m³ here and 196.2 with AERMOD's constant.
    The rounded constants are used inside AERMOD only, in EPA's
    executable and in the WebAssembly build of the same source;
    pyaermod's own conversions keep the unrounded ones.
    """
    key = pollutant.strip().upper()
    if key not in MOLECULAR_WEIGHTS:
        raise KeyError(
            f"no molecular weight for {pollutant!r}; "
            f"available: {sorted(MOLECULAR_WEIGHTS)}"
        )
    return ppb * MOLECULAR_WEIGHTS[key] / MOLAR_VOLUME_L


def get_naaqs(pollutant: str, averaging_period: str) -> NAAQSStandard:
    """Look up the NAAQS for a (pollutant, averaging_period) pair.

    Raises
    ------
    KeyError
        If the pollutant or averaging period is not in the table.
    """
    # Table keys are the conventional spellings ("PM2.5", "Pb"), so match
    # case-insensitively rather than upper-casing the caller's string --
    # "Pb".upper() is "PB", which is not a key.
    # AERMOD POLLUTID spellings (PM25, PB) map to the table keys.
    key = pollutant.strip().upper()
    key = _POLLUTID_KEYS.get(key, key).upper()
    rows = next(
        (v for k, v in NAAQS_TABLE.items() if k.upper() == key), None
    )
    if rows is None:
        raise KeyError(
            f"No NAAQS entries for pollutant {pollutant!r}; "
            f"available: {sorted(NAAQS_TABLE)}"
        )
    for r in rows:
        if r.averaging_period.lower() == averaging_period.lower():
            return r
    raise KeyError(
        f"No NAAQS entry for {pollutant} averaging_period={averaging_period!r}; "
        f"available: {[r.averaging_period for r in rows]}"
    )


#: The AERMOD ``AVERTIME`` token for each NAAQS averaging period.
_AVERTIME_TOKENS = {
    "1-hour": "1",
    "3-hour": "3",
    "8-hour": "8",
    "24-hour": "24",
    "annual": "ANNUAL",
    "rolling 3-month": "MONTH",
}

#: AERMOD's ``POLLUTID`` spellings that differ from the table's keys.
_POLLUTID_KEYS = {"PM25": "PM2.5", "PM-2.5": "PM2.5", "PB": "Pb", "LEAD": "Pb"}


def naaqs_averaging_periods(pollutant: str) -> list[str]:
    """The AERMOD averaging periods (``AVERTIME`` tokens) of a pollutant's NAAQS.

    ``pollutant`` is a ``POLLUTID`` (``SO2``, ``PM25``, ...) or a table key
    (``PM2.5``). The periods come in the order AERMOD lists them, short
    ones first: ``["1"]`` for SO2, ``["1", "ANNUAL"]`` for NO2 and
    ``["24", "ANNUAL"]`` for PM2.5. The Pb rolling three-month standard
    maps to ``MONTH``, AERMOD's calendar-month average, which is the input
    to the rolling mean. A pollutant without a NAAQS (``OTHER``) has none.
    Only primary standards are listed, so the secondary annual SO2
    standard (40 CFR 50.21) adds no ``ANNUAL`` to SO2.
    """
    key = pollutant.strip().upper()
    key = _POLLUTID_KEYS.get(key, key)
    rows = next((v for k, v in NAAQS_TABLE.items() if k.upper() == key.upper()), [])
    order = list(_AVERTIME_TOKENS.values())
    tokens = {_AVERTIME_TOKENS[r.averaging_period] for r in rows if r.primary}
    return [t for t in order if t in tokens]


__all__ = [
    "MOLAR_VOLUME_L",
    "MOLECULAR_WEIGHTS",
    "NAAQS_TABLE",
    "NAAQSStandard",
    "get_naaqs",
    "naaqs_averaging_periods",
    "ppb_to_ugm3",
]
