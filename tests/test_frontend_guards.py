"""Guards on the chart page's scripts, from a bug sweep of the front end (there is no JavaScript
runtime in the test suite, so these read the sources): requests the server would refuse, links
from feeds, and redraws that must not move the chart."""
from __future__ import annotations

import re
from pathlib import Path

from liminal_charts.gui import server

STATIC = Path(server.__file__).parent / "static"


def _js(name: str) -> str:
    """A page file as served: the app's own, else the library's (icons.js since liminal-libs 1.7.0)."""
    from liminal_libs import ui

    return ((STATIC / name) if (STATIC / name).is_file() else (ui.STATIC / name)).read_text(encoding="utf-8")


def test_the_time_axis_asks_for_calendars_the_server_answers():
    days = int(re.search(r"const CALENDAR_DAYS = (\d+);", _js("timeaxis.js")).group(1))
    assert days < server.CALENDAR_MAX_DAYS  # a wider request failed, and was asked again every frame


def test_a_failed_calendar_request_is_not_redrawn_into_another():
    loader = _js("timeaxis.js").split("function loadSessions()", 1)[1].split("state.sessions = sess", 1)[0]
    failure = loader.split(".catch(", 1)[1].split(".finally(", 1)[0]
    assert "redraw()" not in failure and "sess.failed" in failure
    assert "CALENDAR_RETRY_MS" in loader


def test_a_redraw_does_not_reset_the_scroll_position():
    redraw = _js("timeaxis.js").split("function redraw()", 1)[1].split("\n  }\n", 1)[0]
    assert "setOffsetRightDistance" not in redraw  # read back as 0 when scrolled into history: a jump to now


def test_links_from_feeds_are_web_addresses_only():
    for name in ("news.js", "activity.js", "globe.js"):
        src = _js(name)
        assert "href=\"${esc(it.url)}\"" not in src, name
        assert "safeUrl(it.url)" in src, name
    assert re.search(r"const safeUrl = .*https\?", _js("icons.js"))


def test_one_outage_is_one_step_of_the_request_pause():
    failed = _js("app.js").split("function apiFailed(", 1)[1].split("\n}\n", 1)[0]
    assert failed.index("Date.now() < f.until") < failed.index("f.count += 1")


def test_render_loop_loaders_are_rate_limited():
    globe = _js("globe.js")
    assert "const loadTopo50 = loader(" in globe and "const loadHiresIndex = loader(" in globe
    assert "tilesLoading >= 4" in globe and "tileFailed" in globe
    assert "CACHE_MAX" in _js("globeicon.js")


def test_the_market_map_is_drawn_once_the_dialog_has_a_size():
    app = _js("app.js")
    opening = app.split("function openSymbolDialog()", 1)[1].split("\n}\n", 1)[0]
    assert opening.index("showModal()") < opening.index("renderSymbolList(")  # open first: a closed dialog is 0 px wide
    drawing = app.split("function renderMapList(", 1)[1].split("\n}\n", 1)[0]
    assert drawing.index("clientWidth") < drawing.index("MarketMap.render(")  # never laid out at no size


def _function(src: str, name: str) -> str:
    return src.split(f"function {name}(", 1)[1].split("\n}\n", 1)[0]


def test_bricks_keep_their_level_whatever_the_zoom():
    app = _js("app.js")
    assert "if (PRICE_BASED.has(state.chartType)) return;" in _function(app, "checkLod")
    loader = app.split("chart.setDataLoader(", 1)[1]
    assert "res.level?.fixed" in loader  # the level the server built them from, shown as the chart's


def test_a_level_where_the_model_draws_nothing_is_passed_over():
    app = _js("app.js")
    assert "emptyLevels()" in _function(app, "chooseLevel")
    assert "skipEmptyLevel()" in app.split("chart.setDataLoader(", 1)[1]


def test_the_auto_chart_loads_a_model_without_a_whole_history_probe():
    probe = _function(_js("app.js"), "reloadWithModelPrecision")
    assert probe.index("state.meta?.auto") < probe.index("api('/api/bars'")  # the probe has no auto: the series path


def test_zooming_with_a_model_reloads_only_for_more_decimals():
    assert "want < sym.pricePrecision" in _function(_js("app.js"), "applyModelPrecision")


def test_the_detail_slider_sets_the_narrowest_candle_and_its_middle_is_the_old_setting():
    app = _js("app.js")
    width = _function(app, "autoMinPx")
    assert "2 * Math.pow(2, (50 - state.autoDetail) / 25)" in width  # 50: 2 px (as before); 100: 0.5 px; 0: 8 px
    assert "prefs.get('autoDetail', 50)" in app
    assert "chartWidth() / autoMinPx()" in _function(app, "chooseLevel")
    assert "autoPage()" in app.split("chart.setDataLoader(", 1)[1]  # pages grow with the candles a screen holds
    assert re.search(r"Math\.min\(20000,", _function(app, "autoPage")) and server.MAX_LIMIT >= 20000


def test_the_next_hour_level_is_read_ahead_without_touching_the_chart_requests():
    app = _js("app.js")
    ahead = _function(app, "prefetchFiner")
    assert "fetch(`/api/bars?" in ahead and "api(" not in ahead  # a failure must not pause the chart's requests
    assert "state.prefetched.has(key)" in ahead  # once a window
    assert "prefetchFiner(w, cur)" in _function(app, "checkLod")
    assert "Math.max(1000," in _function(app, "autoPage")  # two screens, not 3,000 bars of 4 hours


def test_every_chart_request_says_which_view_it_reads():
    app = _js("app.js")
    assert "...(state.unfiltered ? { unfiltered: 1 } : {})" in _function(app, "typeQuery")  # bars, future, stream
    assert "...typeQuery()" in _function(app, "prefetchFiner")
    assert 'id="unfilteredBtn"' in _js("index.html") and 'id="pPruned"' in _js("index.html")


def test_the_time_zone_wheel_shows_six_and_turns_round_and_round():
    app = _js("app.js")
    assert "const TZ_ROWS = 6;" in app
    # places in their own zones, so each keeps its daylight saving (a fixed '-08:00' was Los Angeles in
    # standard time all year, an hour off from March to November), round the world by their offset now
    cities = re.search(r"const ZONE_CITIES = \{(.+?)\};", app, re.S).group(1)
    for zone in ("America/Los_Angeles", "America/Phoenix", "America/New_York", "Europe/London", "Asia/Tokyo",
                 "Australia/Sydney", "Pacific/Auckland", "Etc/GMT+12", "Pacific/Kiritimati"):
        assert f"'{zone}':" in cities, zone
    assert "Object.keys(ZONE_CITIES).sort((a, b) => zoneOffset(a) - zoneOffset(b))" in app
    offsets = re.search(r"const OFFSET_ZONES = \{(.+?)\};", app, re.S).group(1)
    assert "'-08:00': 'America/Los_Angeles'" in offsets  # a fixed offset picked before: the place it stood for
    assert all(f"'{'-' if h < 0 else '+'}{abs(h):02d}:00':" in offsets for h in range(-12, 15))
    assert "timeZoneName: 'shortOffset'" in _function(app, "gmtLabel")  # "GMT−7" now, "GMT−8" in winter
    turn = app.split("tzMenu.addEventListener('wheel'", 1)[1].split("});", 1)[0]
    assert "% TIMEZONES.length + TIMEZONES.length) % TIMEZONES.length" in turn  # wraps both ways
    assert "e.preventDefault()" in turn
    zone = _function(app, "labelZone")
    assert "if (daily) return" in zone and "return pickedZone();" in zone  # days keep the market's own dates


def test_the_gaps_between_panes_are_the_windows_grey_and_hold_no_crosshair_line():
    app = _js("app.js")
    spacing = _function(app, "applyPaneSpacing")
    assert "separator: { size: PANE_GAP, color: gapColor() }" in spacing and "placeAxisGap();" in spacing
    # as wide as the page's gap between panels (under the toolbar), not a band of its own
    assert "const PANE_GAP = parseFloat(getComputedStyle(document.body).getPropertyValue('--gap')) || 6;" in app
    assert "crosshair" not in spacing  # the library's dashed line, drawn in the panes only
    assert "getPropertyValue('--frame')" in app.split("const gapColor", 1)[1].splitlines()[0]  # the page's grey, between panels
    assert "applyPaneSpacing();" in _function(app, "applyChartType")  # after every theme

def test_the_time_zone_and_session_switches_are_buttons_on_the_date_row():
    # the user, 2026-10-31: "this needs to look more like a button but be styled similiarly"; "need a
    # session picker button", "on lower left", "get rid of session picker up top"
    app = _js("app.js")
    top = _function(app, "axisButtonTop")
    # "center the two buttons vertically": in the axis's band below the gap band
    assert "return axis.top + PANE_GAP + Math.max(0, (axis.height - PANE_GAP - AXIS_BTN_HEIGHT) / 2);" in top
    place = _function(app, "placeTimezone")
    assert "right: `${TZ_INSET / 2}px`" in place and "left: `${TZ_INSET / 2}px`" in place  # each at its end
    css = _js("style.css")
    btn = css.split(".axis-btn {", 1)[1].split("}", 1)[0]
    assert "border: 1px solid var(--border)" in btn and "background: var(--panel)" in btn  # as the toolbar's pickers
    assert '.axis-btn::after { content: "\\25BE";' in css and '.axis-btn[aria-expanded="true"]' in css
    assert '<select id="sessionSelect" hidden' in (STATIC / "index.html").read_text(encoding="utf-8")
    assert "sessBtn.hidden = meta.aroundTheClock;" in app and "renderSessionButton();" in _function(app, "renderSession")
    assert "$('sessionSelect').dispatchEvent(new Event('change'));" in app.split("sessMenu.addEventListener('click'", 1)[1]


def test_a_roll_marker_names_only_the_contract_it_becomes():
    marker = _js("app.js").split("name: 'rollMarker'", 1)[1].split("});", 1)[0]
    assert "text: r.to," in marker and "gap" not in marker and "r.from" not in marker


def test_the_plot_info_box_is_in_the_price_windows_upper_right_corner():
    render = _js("panels.js").split("function renderCursor()", 1)[1].split("box.innerHTML", 1)[0]
    assert "chart.getSize('candle_pane', 'main')" in render and "volumePane()" not in render
    assert "box.style.right = " in render and "box.style.left" not in render
    assert re.search(r"\.cursor-box \{[^}]*text-align: right", _js("style.css"))


def test_replay_plays_at_the_six_speeds_and_skips_closed_markets():
    replay = _js("replay.js")
    assert "const SPEEDS = [1, 2, 4, 8, 16, 32];" in replay
    assert "const GAP_SKIP_MS = 15 * 60_000;" in replay
    tick = _function(replay, "tick")
    assert "r.clock += (now - r.last) * r.speed" in tick and "if (f.timestamp - r.clock > GAP_SKIP_MS) r.clock = f.timestamp;" in tick
    assert "> r.clock) break;" in tick  # a finer bar shows once its own time has passed


def test_a_replay_shows_nothing_newer_than_it_has_played():
    app = _js("app.js")
    loader = app.split("chart.setDataLoader(", 1)[1]
    assert "if (type === 'backward' && state.replay) { callback([], { backward: false }); return; }" in loader
    assert "if (type === 'init' && state.replay) params.to = state.replay.start;" in loader
    assert "if (state.replay) { closeStream(); return; }" in loader  # no polls or live stream while replaying
    assert "if (state.replay) return;" in _function(app, "checkLod")  # the level holds
    closing = _function(_js("replay.js"), "closeForming")
    assert "r.complete.get(r.forming.timestamp)" in closing  # a closed bar becomes the chart's own


def test_schemes_show_what_the_replay_has_reached_only():
    schemes = _js("schemes.js")
    assert "const seen = (t) => S.shownTo == null || t <= S.shownTo;" in schemes
    for name in ("SCHEME_EQUITY", "SCHEME_CUSUM"):
        calc = schemes.split(f"name: '{name}'", 1)[1].split("calc:", 1)[1].split("}),", 1)[0]
        assert "!seen(d.timestamp)" in calc, name
    assert "seen(p.known)" in schemes  # a swing point once the bar that confirmed it closed
    html = _js("index.html")
    assert 'id="pSchemes"' in html and 'src="schemes.js"' in html and 'src="replay.js"' in html and 'id="replayBtn"' in html


def test_the_trading_view_is_on_the_rail_and_writes_paper_orders_only():
    assert 'id="railTrading"' in _js("index.html") and 'id="paneTrading"' in _js("index.html")
    assert "trading: 'chart'" in _js("panels.js")  # the chart in the main area, the account beside it
    assert "const WORKSPACES = ['stock', 'analysis', 'trading'];" in _js("app.js")  # its own indicators and interval
    trading = _js("trading.js")
    assert "apiWrite('POST', '/api/trading/orders'" in trading  # the write header: no other page can place one
    assert "Live trading is off" in trading


def test_panels_sit_on_the_lighter_grey_as_large_as_what_they_hold():
    css = _js("style.css")
    body = re.search(r"\nbody \{[^}]*\}", css).group(0)
    assert "--frame:" in body and "background: var(--frame)" in body  # the page is the grey
    for theme in ("body.light {", 'body[data-theme="midnight"] {', 'body[data-theme="graphite"] {',
                  'body.light[data-theme="paper"] {'):
        assert "--frame:" in css.split(theme, 1)[1].split("}", 1)[0], theme
    for panel in ("#tools", "#rail"):  # as tall as their tools, not the page
        rule = re.search(re.escape(panel) + r" \{[^}]*\}", css).group(0)
        assert "align-self: flex-start" in rule and "background: var(--card)" in rule, panel
    assert re.search(r"#sidePanel section \{[^}]*background: var\(--card\)", css)  # each section a panel
    assert re.search(r"\.strip \{[^}]*background: var\(--card\)", css) and _js("index.html").count('class="strip"') >= 6
    assert re.search(r"main \{[^}]*gap: var\(--gap\)", css)


def test_the_status_is_polled_fast_only_while_its_views_are_open():
    act = _js("activity.js")
    rule = act.split("const fast = ", 1)[1].split(";", 1)[0]
    assert "viewOpen('fetcher')" in rule and "viewOpen('live')" in rule and "running" not in rule and "job" not in rule
    assert "data?.running || job?.phase === 'waiting' ? POLL_RUN_MS : POLL_SLOW_MS" in act
    assert "const POLL_RUN_MS = 5000;" in act
    once = act.split("  function poll() {", 1)[1].split("\n  }\n", 1)[0]
    assert "if (!polling) polling = pollOnce()" in once  # a poll while one is on its way joins it: one loop
    tail = act.split("async function pollOnce()", 1)[1].split("\n  }\n", 1)[0]
    assert tail.index("clearTimeout(timer);") < tail.index("timer = setTimeout(poll,")  # one timer, never two


def test_the_fetcher_shows_the_queue_of_every_plugins_resources():
    """The user, 2026-10-31: "the fetcher will then just show the queue of all resources being
    downloaded like symbols": its per-feed tabs, tiles, limits, symbols, runs and log are gone (each
    plugin's are on its page); the queue across plugins, filtered by plugin, kind and state."""
    html = _js("index.html").split('id="viewFetcher"', 1)[1].split('id="viewLive"', 1)[0]
    assert 'id="qRows"' in html and 'id="qFilters"' in html and 'id="qCounts"' in html
    for gone in ("actFeeds", "actTiles", "actLimits", "actSymbols", "actRuns", "actLog", "actAudits", "depsRows", "datasetRows"):
        assert gone not in html and gone not in _js("activity.js"), gone
    act = _js("activity.js")
    assert "fetch(`/api/queue?${q}`)" in act and "Date.now() - queueAt < Q_EVERY_MS" in act  # asked at most every 3 s
    assert "e.target.closest('#qRows tr.has-data, #viewLive tr.has-data')" in act  # a symbol's row opens it
    states = act.split("const Q_STATES = [", 1)[1].split("];", 1)[0]
    css = _js("style.css")
    for name, table in (("Q_CLASS", ".state."), ("Q_DOT", ".st-dot.")):
        body = act.split(f"const {name} = {{", 1)[1].split("};", 1)[0]
        got = dict(re.findall(r"(\w+): '([\w-]+)'", body))
        assert set(got) == set(re.findall(r"'(\w+)'", states)), name  # every state its look
        for cls in got.values():
            assert f"{table}{cls}" in css, (name, cls)
    assert "Dependencies" in _js("resources.js") and "/api/deps" in _js("resources.js")  # moved to Resources


def test_the_fetchers_disk_turns_while_fetching_without_restarting_each_poll():
    panels = _js("panels.js")
    assert "icon('disk', RAIL_ICON)" in panels and "dataset.drawn !== fetcherIcon" in panels  # redrawn on change only
    assert "class=\"disk-platter\"" in _js("icons.js") and "class=\"disk-arm\"" in _js("icons.js")
    css = _js("style.css")
    assert re.search(r"#railFetcher\.busy \.disk-platter \{ animation: spin", css)
    assert re.search(r"#railFetcher\.busy \.disk-arm \{ animation: disk-seek 3\.2s ease-in-out infinite alternate", css)


def test_drawings_copy_cut_and_paste_by_keys_and_right_click():
    clip = _js("drawclip.js")
    keys = clip.split("document.addEventListener('keydown'", 1)[1].split("});", 1)[0]
    assert "k === 'c' ? copy() : k === 'x' ? cut() : k === 'v' ? paste()" in keys
    assert "input, select, textarea" in keys and "if (done) e.preventDefault();" in keys  # typing and text copy untouched
    assert "localStorage.setItem(KEY" in clip  # pastes into the other views, symbols and tabs
    assert "chart.convertFromPixel([{ x: at.x, y: at.y }], { paneId: 'candle_pane' })" in clip  # at the pointer
    for act in ("copy", "cut", "paste", "duplicate", "delete"):
        assert f"data-act=\"${{act}}\"" in clip or f"item('{act}'" in clip, act
    events = _function(_js("app.js"), "overlayEvents")
    assert "e.preventDefault?.(); window.DrawingClipboard?.rightClick(e.overlay);" in events  # not deleted by the library
    assert "setTimeout(saveDrawings, 0)" in events  # saved once the drawing is off the chart
    assert 'src="drawclip.js"' in _js("index.html")


def test_the_level_2_follows_the_cursors_price_and_the_bar_box_its_bar():
    # this chart's crosshair event carries the pointer's x and y only: the bar comes from the x
    helper = _function(_js("app.js"), "crosshairBar")
    assert "chart.convertFromPixel([{ x: c.x" in helper and "kLineData" not in helper
    l2 = _js("level2.js")
    assert "chart.subscribeAction('onCrosshairChange', followCursor);" in l2
    follow = l2.split("function followCursor(c) {", 1)[1].split("\n  }\n", 1)[0]
    assert "convertFromPixel" in follow and "pt.value" in follow  # the ladder follows the cursor's price ...
    assert "at =" not in follow and "kLineData" not in l2  # ... not its time: the bar shown stays put
    assert "lastProfile = p;\n    markCursor();" in l2  # marked again after each load
    assert "cursorIndex = crosshairBar(c)?.index ?? null;" in _js("panels.js")


def test_a_highlight_shows_its_major_prices_in_the_level_2():
    l2 = _js("level2.js")
    load = l2.split("async function load() {", 1)[1].split("\n  }\n", 1)[0]
    assert "const c = cover();" in load and "{ from: c.from, to: c.to }" in load  # a stretch, not one bar
    assert "if (busy) { again = true; return; }" in load  # one request at a time while scrolling
    assert "addEventListener('liminal:highlight', coverMoved)" in l2  # read again when it moves
    marks = l2.split("function marksOf(r, m) {", 1)[1].split("\n  }\n", 1)[0]
    for mark in ("'poc'", "'va'", "'vah'", "'val'", "'hvn'"):
        assert mark in marks
    assert "box.querySelector(range ? 'tr.poc' : 'tr.at')" in l2  # opened at the point of control
    assert "window.dispatchEvent(new Event('liminal:highlight'))" in _function(_js("app.js"), "scheduleHighlightPanel")
    css = _js("style.css")
    assert "table.l2 tr.va td" in css and "table.l2 tr.poc" in css and ".l2-tag" in css


def test_without_a_highlight_the_level_2_covers_the_bars_in_view():
    # so the cursor's price has a row wherever it is on the chart, not only within the newest bar
    l2 = _js("level2.js")
    cover = l2.split("function cover() {", 1)[1].split("\n  }\n", 1)[0]
    assert cover.index("highlightSpan()") < cover.index("chart.getVisibleRange()")  # the highlight first
    assert "over: 'view'" in cover and "rp.lastClosed" in cover  # in a replay, nothing it has not closed
    assert "chart.subscribeAction('onVisibleRangeChange', coverMoved);" in l2  # read again after a scroll or zoom


def test_the_gov_view_has_its_rail_button_icon_and_script():
    html = _js("index.html")
    assert 'id="railGov"' in html and 'id="viewGov" data-view="gov"' in html and 'src="gov.js"' in html
    panels = _js("panels.js")
    assert "gov: 'gov'" in panels and "$('railGov').innerHTML = icon('statehouse', RAIL_ICON);" in panels
    assert "statehouse:" in _js("icons.js")
    g = _js("gov.js")
    assert "api('/api/gov')" in g and "e.detail.view === 'gov'" in g


def test_the_resources_view_has_its_rail_button_icon_and_script():
    html = _js("index.html")
    assert 'id="railResources"' in html and 'id="viewResources" data-view="resources"' in html
    assert 'src="resources.js"' in html
    panels = _js("panels.js")
    assert "resources: 'resources'" in panels and "$('railResources').innerHTML = icon('chip', RAIL_ICON);" in panels
    assert "chip:" in _js("icons.js")
    r = _js("resources.js")
    assert "api('/api/resources', { span })" in r and "e.detail.view === 'resources'" in r
    assert "box.scrollTop = scrolled;" in r  # drawn again every couple of seconds: the reader keeps their place
    assert "document.hidden" in r and "clearTimeout(timer)" in r  # nothing asked while hidden or on another view


def test_the_databases_view_has_its_rail_button_icon_script_and_three_columns():
    # the user, 2026-11-07: "the integrator will have stats for the databases themselves"; laid out like every app's
    # page: what there is | the one picked | its specifics, before the rail
    html = _js("index.html")
    assert 'id="railDatabases"' in html and 'id="viewDatabases" data-view="databases"' in html and 'src="databases.js"' in html
    assert 'class="view ex-view db-view"' in html
    rail = html.split('<nav id="rail"', 1)[1].split("</nav>", 1)[0]
    assert rail.index('id="railPlugins"') < rail.index('id="railDatabases"') < rail.index('id="railResources"')
    panels = _js("panels.js")
    assert "databases: 'databases'" in panels and "$('railDatabases').innerHTML = icon('database', RAIL_ICON);" in panels
    assert "['databases', 'Databases', 'database']" in panels  # Preferences' switch for it, its right click
    assert "database:" in _js("icons.js")
    d = _js("databases.js")
    assert "api('/api/databases')" in d and "api('/api/databases/detail', { id })" in d and "ev.detail.view === 'databases'" in d
    for part in ('class="ex-venues"', 'class="ex-list"', 'class="ex-side"'):
        assert part in d, part
    assert "document.hidden" in d and "clearTimeout(timer)" in d  # nothing asked while hidden or on another view
    assert "el.scrollTop = keep[i]" in d  # drawn again every 10 s: the reader keeps their place
    assert ".db-view" in _js("style.css")


def test_the_databases_view_lists_the_engines_and_links_the_platform_for_any_change():
    # the user, 2026-11-15: "for the integrator i need plugins for each type of database and in each plugin can setup
    # either new databases or connections to existing databases ... each instance in the plugin has it's own
    # configuration how it's shared, ports, permissions etc": the database plugins head the Databases view's list.
    # 0.2.8 (Monday list item 30, step 5; the user, 2026-11-25: the instance forms move to the platform's Databases
    # section, the platform the only writer of instance settings): their forms are links there
    # (tests/test_databases_on_platform.py), Test alone stays here, a read
    d = _js("databases.js")
    assert "engines = await api('/api/databases/plugins');" in d and ">Engines</h4>" in d and 'data-db="plugin:${esc(p.name)}"' in d
    # an integrator from before them answers neither route: the view is then as it was
    assert "if (/not found/i.test(String(err.message || err))) engines = null;" in d
    assert "confirm(" not in d and "alert(" not in d  # no native question either
    assert "fetch('/api/databases/instances', { method: 'POST', headers: WRITE_HEADERS," in d  # Test, its one write
    assert "action: 'test'" in d and d.count("action: '") == 1  # the only action the page sends
    # what a plugin says is text on the page, never markup
    assert "${esc(said.said)}" in d and "<li>${esc(l)}</li>" in d
    # each part keeps a place of its own, so a test's answer appearing leaves the rest as it is (Views.patch)
    assert "const slot = (html) => html || '<div class=\"db-slot\" hidden></div>';" in d
    # its API card, as every plugin's page shows it (plugin API 2.2), folded
    assert "window.LiminalApis.html(p.apis || [], p.apiFacts || {}, { owner: p.name, fold: true })" in d
    css = _js("style.css")
    for rule in (".db-said.failed", ".db-acts button", ".db-links {"):
        assert rule in css, rule


def test_views_restored_on_opening_the_page_load_their_content():
    # panels.js restores the last view before these scripts listen for its event: each loads itself too
    order = _js("index.html")
    for name, view in (("news.js", "news"), ("gov.js", "gov"), ("datasets.js", "datasets"),
                       ("resources.js", "resources")):
        assert order.index('src="panels.js"') < order.index(f'src="{name}"')
        assert f"if (document.body.dataset.view === '{view}')" in _js(name).split("liminal:view", 1)[1]


def test_every_symbol_state_has_its_name_and_icon():
    from liminal_charts.gui.activity import STATE_RANK

    icons = _js("icons.js")
    labels = icons.split("const DATA_LABEL = {", 1)[1].split("};", 1)[0]
    named = set(re.findall(r"(\w+): '", labels))
    assert set(STATE_RANK) <= named  # "next" and "held" had none: an empty chip
    icon = icons.split("function dataIcon(", 1)[1].split("\n  }\n", 1)[0]
    assert "d.state === 'next' ? icon('next'" in icon and "d.state === 'held' ? icon('pause'" in icon
    css = _js("style.css")
    for state in STATE_RANK:
        assert f".st-dot.{state}" in css, state


def test_the_status_bar_names_the_feeds_an_opened_symbol_waits_for():
    page = _js("activity.js")
    assert "phase: 'waiting', feeds, need: body.need || []" in page
    bar = page.split("function renderStatusBar()", 1)[1].split("\n  }\n", 1)[0]
    assert "next on ${esc(need.join(', '))}" in bar and "waiting for ${" in bar  # each fetching now, or not
    assert "`${t}: next in line" not in bar  # it read as if the feed fetching now, with nothing for it, were about to


def test_the_page_follows_every_feed_fetching_side_by_side():
    page = _js("activity.js")
    poll = page.split("async function pollOnce()", 1)[1].split("\n  }\n", 1)[0]
    assert "!going.has(f)" in poll  # any feed's run ending may have brought new data
    # the opened symbol's own run ends on its own: Massive's pass goes on beside it for hours; it is
    # over once seen going and ended, not on the poll 400 ms after the start (before its lock and row)
    assert "const mine = data.symbolRun?.ticker === job.ticker;" in poll and "if (mine && data.symbolRun.going) job.seen = true;" in poll
    assert "job.seen ? !(mine && data.symbolRun.going) : !data.running && Date.now() - job.since > RUN_START_GRACE_MS" in poll
    assert "wasRunning" not in page
    assert "Running ${going.length} feeds" in page.split("function statusLine()", 1)[1].split("\n  }\n", 1)[0]


def test_the_sessions_are_picked_by_name():
    html = _js("index.html")
    picker = html.split('<select id="sessionSelect"', 1)[1].split("</select>", 1)[0]
    for value in ("regular", "extended", "all"):
        assert f'<option value="{value}">' in picker  # every session named, overnight too
    app = _js("app.js")
    assert "ethBtn" not in app and "ethBtn" not in html  # the button that read "ETH" on regular hours only
    assert "$('sessionSelect').value = state.session;" in _function(app, "renderSession")
    assert "state.session = SESSIONS.includes(e.target.value) ? e.target.value : 'regular';" in app


def test_a_plugins_page_shows_its_limits_with_its_month_against_its_allowance():
    """The Fetcher's limits moved to each plugin's page (its Fetching section)."""
    page = _js("plugins.js").split("function fetchingHtml(name) {", 1)[1].split("\n  }\n", 1)[0]
    assert "<th>Month</th>" in page and "this month · ${Math.round((m.share ?? 0) * 100)}% by its end" in page
    assert "of ${num(x.perDay)} today" in page  # each feed's requests against its daily cap


def test_the_status_line_spans_the_open_views_own_area_in_every_view():
    place = _js("panels.js").split("function placeStatus()", 1)[1].split("\n  }\n", 1)[0]
    # not under the rail (right) nor under the chart's drawing tools (left: a strip at the view's edge)
    assert "c.tagName === 'NAV'" in place and "marginLeft" in place and "marginRight" in place
    # nor under the chart's side panel (an aside at the view's right): it ends where the chart does
    assert "c.tagName === 'ASIDE'" in place and "last.getAttribute('role') === 'separator'" in place
    panels = _js("panels.js")
    assert "const statusPlace = new ResizeObserver(placeStatus);" in panels  # no frame wait: a hidden tab has none
    assert "[$('rail'), $('tools'), $('sidePanel'), ...document.querySelectorAll('main > .view')]" in panels
    assert "window.addEventListener('liminal:view', placeStatus);" in panels
    status = _js("style.css").split("#status {", 1)[1].split("}", 1)[0]
    assert "calc(var(--gap) * 2 + 54px)" in status  # the rail's until placed


def test_the_side_panel_and_the_exchanges_wrap_rather_than_scroll_sideways():
    css = _js("style.css")
    kv = css.split("\n.kv {", 1)[1].split("}", 1)[0]
    assert "grid-template-columns: auto minmax(0, 1fr)" in kv  # the feed menu's long name no longer widens it
    assert ".kv dd select { max-width: 100%; }" in css
    assert "nowrap" not in css.split(".pr-table td {", 1)[1].split("}", 1)[0]
    assert "nowrap" not in css.split(".ex-pname {", 1)[1].split("}", 1)[0]


def test_tables_wrap_their_text_rather_than_scroll_sideways():
    css = _js("style.css")
    cell = css.split("\n.act-table td {", 1)[1].split("}", 1)[0]  # its own rule, not the light theme's
    assert "nowrap" not in cell and "overflow-wrap: break-word" in cell  # Tiingo's plans widened the Sources table
    note = css.split(".act-table .sub {", 1)[1].split("}", 1)[0]
    assert "ellipsis" not in note and "max-width" not in note  # notes shown whole, wrapped
    assert "white-space: nowrap" in css.split(".act-table .num {", 1)[1].split("}", 1)[0]  # numbers on one line


def test_profiles_have_a_login_page_and_keep_their_own_preferences():
    login = _js("login.html")
    assert 'src="login.js"' in login and 'id="profileList"' in login and 'id="newProfile"' in login
    assert "icon('vitruvian', 140)" in _js("login.js")  # Leonardo's Vitruvian Man (the user)
    # signing in opens the globe: the page loads again (a new #markets alone would leave the login page)
    assert "history.replaceState(null, '', '/#markets');\n    location.reload();" in _js("login.js")
    start = _js("panels.js").split("// -- start --", 1)[1]
    assert "Object.hasOwn(VIEWS, linked) ? linked : prefs.get('pane', 'markets')" in start  # nothing saved: the globe
    assert "history.replaceState(null, '', location.pathname + location.search);" in start  # a reload keeps your view
    assert "vitruvian:" in _js("icons.js")
    card = _js("style.css").split("\n.login {", 1)[1].split("}", 1)[0]
    assert "display: block" in card  # the app's `main { display: flex }` laid the card out in one row
    app = _js("app.js")
    assert "const PREFS_PREFIX = PROFILE === 1 ? 'mc:' : `mc:p${PROFILE}:`;" in app  # each profile its own
    assert "localStorage.getItem(PREFS_PREFIX + key)" in app and "localStorage.setItem(PREFS_PREFIX + key" in app
    assert "PROFILE === 1 && i < localStorage.length" in app  # a new profile imports no old markups
    assert 'id="railProfile"' in _js("index.html") and "/api/profiles/sign-out" in _js("panels.js")
    watch = _js("watchlist.js")
    # only your watchlists (the user, 2026-10-31: "those are only watchlists no other kinds of lists"):
    # a new profile starts with an empty Watchlist, saved with its first symbol
    assert "/api/register" not in watch and "Visited" not in watch and "Collected" not in watch
    assert "if (!lists.length) lists.push({ name: FIRST, tickers: [] });" in watch
    # nothing saved (a new profile): the first symbol with data opens, not the list's first (a queued future)
    app = _js("app.js")
    assert "state.symbols[0]" not in app and "s.feeds?.some((f) => f.data?.length)" in app
    assert "await selectSymbol(firstStored().ticker);" in app
    # the register notes the symbols you open, not the first one the page opens by itself
    assert "state.picked = String(ticker).toUpperCase();" in _js("app.js").split("function openSymbol(", 1)[1].split("\n}\n", 1)[0]
    ask = _js("activity.js").split("async function askFirst(", 1)[1].split("\n  }\n", 1)[0]
    assert "const visit = state.picked === ticker;" in ask and "${visit ? '&visit=1' : ''}" in ask


def test_buy_and_sell_place_one_order_at_a_time_each_attempt_named():
    """The review of 2026-11-21, item 26: a double click on Buy placed two paper orders. The ticket's buttons are off
    while an order is on its way, and each order carries its own clientId (the server answers a repeat with the
    order it placed: test_paper.py). Item 14's review (A3): the name was made new at every press, so no request ever
    carried one used before; it is kept for the ticket's contents until an order is placed with it, and a press again
    after no answer sends it again (the script itself is run in headless Edge on stand-ins)."""
    place = _js("trading.js").split("async function place(side) {", 1)[1].split("\n  }\n", 1)[0]
    assert place.lstrip().startswith("if (placing) return;")
    assert "clientId: attemptId()" not in place and "clientId: sent.id" in place
    assert "if (!attempt || attempt.contents !== contents) attempt = { contents, id: attemptId() };" in place
    sent = place.index("await apiWrite('POST', '/api/trading/orders', body)")
    assert place.index("placing = true;") < sent and place.index("b.disabled = true;") < sent
    # spent once an order is placed with it, never on a failure: that keeps it for the press again. An IBKR order that
    # IBKR has not acknowledged yet ("pending confirmation", answered 202) keeps it too, so a press again retries under
    # it and is reconciled, never a second order (M8 of the IBKR M1 safety review, 2026-12-04); a name the broker says
    # is spent (unknown: its trading day is over) is dropped, on the error's own flag only
    tried, failed = place.split("} catch (err) {", 1)
    assert "const pending = ['pending confirmation', 'submitting'].includes(o.status);" in tried
    assert tried.index("if (attempt === sent && !pending) attempt = null;") > tried.index("const pending =")
    assert tried.index("const pending =") > tried.index("await apiWrite(")
    assert "if (attempt === sent) attempt = null;" not in tried
    failed = failed.split("} finally {", 1)[0]
    assert [ln.strip() for ln in failed.splitlines() if "attempt = null" in ln] == [
        "if (err.data?.attempt === 'unknown' && attempt === sent) attempt = null;  // spent: a press again is a new order"]
    done = place.split("} finally {", 1)[1]
    assert "placing = false;" in done and "b.disabled = false;" in done


def test_an_errors_status_and_body_ride_on_it():
    """apiWrite's error carries the answer's status and body (the ticket reads a spent name from `attempt`)."""
    write = _js("app.js").split("async function apiWrite(", 1)[1].split("\n}\n", 1)[0]
    assert "err.status = res.status;" in write and "err.data = data;" in write and "throw err;" in write


def test_the_trading_view_draws_a_brokers_alerts_halt_limits_and_its_controls():
    """M8 of the correctness review, m7 of the safety review: Change, "Cancel all Liminal orders" (confirmed, with
    the count), the alerts, the halt's "Resume after you looked", the limits in use and each order's fills."""
    js = _js("trading.js")
    assert "put('trAlerts', alerts.map((t) => `<div>${esc(t)}</div>`).join('')" in js
    assert 'id="trResume"' in js and "apiWrite('POST', '/api/trading/resume'" in js
    assert 'id="trCancelAll"' in js and "apiWrite('POST', '/api/trading/cancel-all'" in js
    assert "if (!confirm(`Cancel all ${e.target.dataset.count} working orders Liminal placed on this account?" in js
    assert "data-change=" in js and "apiWrite('POST', '/api/trading/modify'" in js and "ref: o.ref" in js
    assert "Limits in use: ${lim.maxQty} shares" in js and "filled${o.remaining != null" in js
