from app.dashboard import dashboard_html
from app.main import app


def test_fastapi_app_exposes_signal_journal_routes():
    paths = {route.path for route in app.routes}
    assert '/api/signals' in paths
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
