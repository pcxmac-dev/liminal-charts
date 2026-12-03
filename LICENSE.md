# Licence requirements: liminal-charts

## This repository's code

Everything in this repository that is not listed under "Third-party parts" below is Liminal's own code, released under
the **BSD Zero Clause License (0BSD)**. The full text is in [LICENSE](LICENSE). You may use, copy, modify and
distribute it for any purpose, with or without a fee, and nothing is asked of you in return: no notice to keep, no
credit to give, no conditions. It comes with no warranty.

The copyright holder (the Liminal authors, pcxmac-dev) may release *future* versions under a stricter licence if that is
ever needed. Every version already released stays 0BSD: a copy you have under 0BSD stays yours under 0BSD.
Contributions from outside are accepted only under 0BSD terms that keep that freedom: by offering one, you license it
under 0BSD, so it can go on with the code whatever licence a later version takes.

## Third-party parts in this repository

These files are not ours. Each keeps its own licence, and the duties below fall on anyone who copies or ships them.
Those under `src/liminal_charts/gui/static/vendor/klinecharts/`, `vendor/sky/` and the files directly in
`vendor/world/` are package-data, so a wheel carries them; `vendor/world/coast-h/` is in the repository but not in the
wheel.

- **KLineChart 10.1.0** (`vendor/klinecharts/klinecharts.min.js`, unchanged from npm), which includes code from
  **TradingView Lightweight Charts**. Licence: **Apache-2.0** (`LICENSE`), with a `NOTICE` naming "KLineChart Copyright
  (c) 2019 lihu" and "TradingView Lightweight Charts Copyright (c) 2019 TradingView, Inc.". Asks: keep `LICENSE` and
  `NOTICE` with every copy (done), and mark the file as changed if it is ever changed. Under D18 our own chart engine
  is to replace it.
- **d3-celestial 0.7.35 data** (`vendor/sky/stars.6.json`, `constellations.json`, `constellations.lines.json`; Olaf
  Frohn). Licence: **BSD-3-Clause** (`vendor/sky/LICENSE`). Asks: keep the copyright notice, the conditions and the
  disclaimer with copies and in the documentation of a distribution; do not use the author's name to endorse anything.
- **world-atlas 2.0.2** maps (`vendor/world/countries-110m.json`, `countries-50m.json`, `countries-10m.json`; Michael
  Bostock). Licence: **ISC** (`vendor/world/LICENSE`). Asks: keep the copyright and permission notice with every copy.
  The map data inside is **Natural Earth**, public domain: nothing asked.
- **time-zones.json** (`vendor/world/`), built by `tools/build_timezones.py` from Natural Earth's 1:10m time zones and
  the tz database: both public domain, nothing asked.
- **NASA Blue Marble and Black Marble** images (`vendor/world/blue-marble.jpg`, `black-marble.jpg`; not used by any
  page at present). Public domain; NASA asks to be credited as the source (`LICENSE-NASA.txt`). Nothing binding.
- **GSHHG 2.3.7** coastlines and borders (Wessel and Smith), `vendor/world/coast-h/`: 433 tiles and `index.json`,
  **changed** from GSHHG's files: cut into 10-degree tiles and their points rounded by `tools/build_coastlines.py`,
  from `https://www.soest.hawaii.edu/pwessel/gshhg/gshhg-bin-2.3.7.zip` (this notice is the statement of the changes).
  Licence: **LGPL-3.0-or-later**, with GSHHG's older permission notice (`coast-h/LICENSE.TXT`). Asks of anyone who
  copies or ships them: keep them under LGPL-3.0-or-later; keep `LICENSE.TXT`, `COPYING.LESSERv3` and the GPL-3.0 text
  the LGPL builds on with them; state the changes; make the corresponding source available (GSHHG's zip above plus
  `tools/build_coastlines.py`); charge no more than a reasonable fee for copies; do not use GSHHG's name in
  advertising. **This copy is missing `COPYINGv3`** (the GPL-3.0 text; liminal-libs' copy has it): to add, or the
  tiles to be replaced by Natural Earth (public domain) as D21 plans. The LGPL covers these data files only, not the
  code that reads them.
- **DataHub data sets**, three git submodules under `data/github/datasets/` (pinned commits, not copied into this
  tree): `commodity-prices`, `s-and-p-500` and `s-and-p-500-companies`. Their terms are under "Data terms" below.
- Test fixtures in `tests/test_datasets.py` imitate the layout of Kenneth R. French's factor files, including their
  closing line "Copyright 2026 Kenneth R. French", with made-up values: a few lines, test input only, not in the
  package.

## Dependencies (installed, not included)

None of these is in this repository: pip installs them.

- **liminal-libs** (from pcxmac-dev/liminal-libs, branch release/0.2.0): Liminal's own library, 0BSD under the same
  decision (D21). It brings pandas, numpy, requests, plotly, tzdata, exchange_calendars, duckdb and pymongo and a few
  third-party files, all listed in its own LICENSE.md; among them **certifi** (MPL-2.0, a file-level copyleft: unchanged
  it only needs its notice kept, a changed copy of its files must stay MPL-2.0).
- Optional extras, all Liminal's own (0BSD, each with its own LICENSE.md): `integrator` (liminal-integrator), `login`
  (liminal-xiu), `plugins` (the plugin-integrator-* and plugin-platform-claude, -grok and -codex packages).
- Tests only (`dev` extra): **pytest** (MIT).

All of these are notice-only apart from certifi as said: installing and using them asks nothing of you, and whoever
redistributes them keeps their licence and notice files with them.

CI only: `.github/workflows/ci.yml` and `fetch.yml` run GitHub's `actions/checkout` and `actions/setup-python` on
GitHub's runners.

## Software and services it drives

Separate programs and services the user installs and whose terms the user accepts. Liminal does not ship or re-publish
them, so their licences put no duty on Liminal or on anyone who copies this repository.

- **MongoDB Community Server** (through liminal-libs): **SSPL-1.0**, no duty for local use; duties start only if MongoDB
  is redistributed or offered to others as a service.
- **Git** (GPL-2.0-only), run for the Codebase view; the **Windows Task Scheduler** (`schtasks`, part of Windows).
- **SQLite** (public domain, through Python's `sqlite3`), and the user's browser (WebGL2, Server-Sent Events).
- **The Massive REST API** (`fetch_prev_close.py`, run by `.github/workflows/fetch.yml`): Massive's terms, below.

## Data terms

- **Bundled**: Natural Earth and the tz database (public domain: personal, commercial and redistribution all allowed);
  d3-celestial's star data (BSD-3-Clause: allowed with its notice kept); GSHHG (LGPL-3.0-or-later as above: allowed with
  the licence kept); NASA imagery (public domain, credit asked).
- **IMF Primary Commodity Prices** (submodule `commodity-prices`): DataHub's `datapackage.json` says ODC-PDDL-1.0, but
  its README passes on the IMF's terms: **personal, non-commercial use only**, no resale, redistribution or derivative
  works. Commercial use and sharing the data (or series derived from it) are not allowed. A permissive replacement
  is to confirm (the World Bank's commodity prices are CC BY 4.0, which still asks for credit).
- **S&P 500 companies list** (submodule `s-and-p-500-companies`): **CC BY-SA 4.0**, derived from Wikipedia's "List of
  S&P 500 companies" (upstream says so since 2026-11-30, about the list as a whole; the commit pinned here still says
  PDDL). Allowed: personal and commercial use and redistribution, with credit to Wikipedia's list where it is shown,
  and derived data that is passed on under CC BY-SA 4.0. Liminal's labels still say "ODC PDDL" and show no Wikipedia
  credit: to fix while the data set stays. "S&P 500" is a trademark of S&P Dow Jones Indices, used only to name it.
- **Shiller's US stock market data** (submodule `s-and-p-500`): the maintainer's **ODC-PDDL-1.0** dedication; the
  original data's licence is not stated (UNKNOWN). Crediting Robert Shiller is asked, not required.
- **Massive** (bars and logos): Massive's terms, to confirm; most market-data terms forbid redistribution.
  `fetch_prev_close.py` prints the bar it gets, and this repository is public, so its GitHub Actions logs are public:
  scheduled runs from 2026-10-23 to 2026-11-21 published one daily AAPL bar each. The schedule is gone (manual runs
  only); D21 has the printing stopped.
- **Everything else the app shows** (bars, ticks, news, other data sets) comes through liminal-integrator from the
  plug-ins: each plug-in's LICENSE.md gives its provider's terms.

Liminal's master licence summary: https://github.com/pcxmac-dev/liminal/blob/main/LICENSES.md
