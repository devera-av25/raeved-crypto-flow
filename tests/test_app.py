from app.dashboard import dashboard_html
from app.main import app


def test_fastapi_app_exposes_signal_journal_routes():
    paths = {route.path for route in app.routes}
    assert '/api/signals' in paths
    assert '/api/signals/{signal_id}' in paths
    assert '/api/signals/{signal_id}/status' in paths
    assert '/api/trades' in paths
    assert '/api/trades/{signal_id}' in paths
    assert '/api/statistics' in paths
    assert '/api/settings' in paths


def test_dashboard_contains_class_trade_statistics_and_settings_tabs():
    html = dashboard_html().body.decode('utf-8')
    for label in [
        'All Signals',
        'Class A',
        'Class B',
        'Class C',
        'Class D',
        'Class E',
        'Traded',
        'Statistics',
        'Settings',
    ]:
        assert label in html
    assert 'Reason for close' in html
    assert 'Maximum accepted post age' in html


def test_dashboard_contains_sortable_table_headers():
    html = dashboard_html().body.decode('utf-8')
    assert 'th class="sortable"' in html
    assert 'data-table="signals"' in html
    assert 'data-table="trades"' in html
    assert 'sortData' in html
    assert 'updateSortIcons' in html


def test_dashboard_contains_trade_drawer_and_tradingview():
    html = dashboard_html().body.decode('utf-8')
    assert 's3.tradingview.com/tv.js' in html
    assert 'tradeDrawer' in html
    assert 'tradingview_chart' in html
    assert 'openTradeDrawer' in html
    assert 'statRR' in html
    assert 'slipLeverage' in html
    assert 'btnConfirmTrade' in html
    assert 'btnBinanceLink' in html


def test_paper_trading_routes_and_dashboard_elements():
    paths = {route.path for route in app.routes}
    assert '/api/paper-trades' in paths
    assert '/api/paper-account' in paths
    assert '/api/paper-analytics' in paths
    assert '/api/paper-trades/{trade_id}/close' in paths

    html = dashboard_html().body.decode('utf-8')
    assert 'Paper Trading' in html
    assert 'Active Paper Positions' in html
    assert 'Signal Provider Performance & Profitability' in html
    assert 'Paper Trading History' in html
    assert 'kpBalance' in html
    assert 'kpUnrealizedPnL' in html
    assert 'kpLocked' in html
    assert 'kpAvail' in html
    assert 'paperEnabled' in html
    assert 'paperInitialBalance' in html
    assert 'paperMarginPct' in html
    assert 'paperMaxExposurePct' in html
    assert 'paperLeverage' in html
    assert 'paperFeeRatePct' in html
    assert 'paperMaxOpen' in html
    assert 'paperForceTpEnabled' in html
    assert 'paperForceTpPct' in html
    assert 'data-table="paperSources" data-key="unrealized_pnl"' in html
    assert 'data-table="paperSources" data-key="realized_pnl"' in html


def test_settings_paper_unlimited_and_force_tp():
    from starlette.testclient import TestClient
    client = TestClient(app)
    orig = client.get('/api/settings').json()
    try:
        # Update settings with unlimited positions and 10% force TP
        put_res = client.put('/api/settings', json={
            'paper_max_open': 0,
            'paper_force_tp_enabled': True,
            'paper_force_tp_pct': 10.0,
            'paper_force_tp_mode': 'roe',
        })
        assert put_res.status_code == 200
        data = put_res.json()
        assert data['paper_max_open'] == 0
        assert data['paper_force_tp_enabled'] is True
        assert data['paper_force_tp_pct'] == 10.0
        assert data['paper_force_tp_mode'] == 'roe'

        # Verify GET returns updated settings
        get_res = client.get('/api/settings')
        assert get_res.status_code == 200
        get_data = get_res.json()
        assert get_data['paper_max_open'] == 0
        assert get_data['paper_force_tp_enabled'] is True
        assert get_data['paper_force_tp_pct'] == 10.0
        assert get_data['paper_force_tp_mode'] == 'roe'
    finally:
        client.put('/api/settings', json={
            'paper_max_open': orig.get('paper_max_open', 10),
            'paper_force_tp_enabled': orig.get('paper_force_tp_enabled', False),
            'paper_force_tp_pct': orig.get('paper_force_tp_pct', 10.0),
            'paper_force_tp_mode': orig.get('paper_force_tp_mode', 'roe'),
        })


def test_paper_analytics_endpoint():
    from starlette.testclient import TestClient
    client = TestClient(app)
    res = client.get('/api/paper-analytics')
    assert res.status_code == 200
    data = res.json()
    assert 'sources' in data
    assert 'count' in data
    for s in data['sources']:
        assert 'unrealized_pnl' in s
        assert 'realized_pnl' in s


def test_date_range_filtering_and_get_signal_endpoint():
    from starlette.testclient import TestClient
    client = TestClient(app)

    # Test GET /api/signals default returns items
    signals_res = client.get('/api/signals')
    assert signals_res.status_code == 200
    signals_data = signals_res.json()
    assert 'items' in signals_data

    # Test date range params on /api/signals
    filtered_res = client.get('/api/signals?start_date=2026-09-01&end_date=2026-09-30')
    assert filtered_res.status_code == 200

    # Test date range params on /api/paper-trades
    paper_res = client.get('/api/paper-trades?start_date=2026-09-01&end_date=2026-09-30')
    assert paper_res.status_code == 200

    # Test date range params on /api/statistics
    stats_res = client.get('/api/statistics?start_date=2026-09-01&end_date=2026-09-30')
    assert stats_res.status_code == 200

    # Test GET /api/signals/{signal_id}
    if signals_data['items']:
        sig_id = signals_data['items'][0]['id']
        single_res = client.get(f'/api/signals/{sig_id}')
        assert single_res.status_code == 200
        sig_obj = single_res.json()
        assert sig_obj['id'] == sig_id
        assert 'paper_trades' in sig_obj

    # 404 for non-existent signal
    not_found = client.get('/api/signals/99999999')
    assert not_found.status_code == 404


def test_dashboard_contains_scrollable_tables_date_filters_and_paper_details():
    html = dashboard_html().body.decode('utf-8')
    # Table scrollable container styling
    assert 'max-height:clamp(380px,62vh,660px)' in html
    # Date range inputs in toolbar
    assert 'id="startDate"' in html
    assert 'id="endDate"' in html
    assert 'id="clearDateBtn"' in html
    # Source and Mode columns in active paper table
    assert 'data-table="paperOpen" data-key="username"' in html
    assert 'data-table="paperOpen" data-key="mode"' in html
    # Dedicated paper position inspection card in drawer
    assert 'id="drawerPaperSection"' in html
    assert 'id="drawerPaperAuthor"' in html
    assert 'id="drawerPaperCloseBtn"' in html




