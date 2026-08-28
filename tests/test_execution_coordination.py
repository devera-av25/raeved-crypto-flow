from app.execution import evaluate_raeved_position_overlap
from app.models import AIAnalysis
from app.paper import FuturesPaperExecutor, SignalEngine


def _signal(post_id: str, side: str):
    direction = 'bullish' if side == 'LONG' else 'bearish'
    analysis = AIAnalysis(
        relevant=True,
        assets=['ETH'],
        event_type='directional_call',
        direction=direction,
        confidence=1,
        impact=1,
        urgency=1,
        risk=0,
    )
    return SignalEngine(0).build(post_id, 'source', analysis)[0]


def test_freqtrade_opportunity_is_allowed_when_raeved_has_no_equivalent_position():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)

    result = evaluate_raeved_position_overlap(paper, 'ETHUSDT', 'LONG')

    assert result.state == 'no_raeved_position'
    assert result.allow_new_external_position


def test_same_direction_raeved_position_is_advisory_not_executable_collision():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    assert paper.simulate(_signal('long-1', 'LONG'), 100, {'ETHUSDT': 100}) is not None

    result = evaluate_raeved_position_overlap(paper, 'ETHUSDT', 'LONG')

    assert result.state == 'same_direction_existing'
    assert result.allow_new_external_position
    assert result.same_direction_lots == 1
    assert 'Research overlap' in result.reason


def test_opposite_raeved_position_is_research_conflict_but_not_hard_blocker():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    assert paper.simulate(_signal('short-1', 'SHORT'), 100, {'ETHUSDT': 100}) is not None

    result = evaluate_raeved_position_overlap(paper, 'ETHUSDT', 'LONG')

    assert result.state == 'opposing_position_conflict'
    assert result.allow_new_external_position
    assert result.opposing_lots == 1
    assert 'actual Freqtrade' in result.reason


def test_mixed_raeved_lots_remain_advisory_research_context():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    assert paper.simulate(_signal('long-1', 'LONG'), 100, {'ETHUSDT': 100}) is not None
    assert paper.simulate(_signal('short-1', 'SHORT'), 100, {'ETHUSDT': 100}) is not None

    result = evaluate_raeved_position_overlap(paper, 'ETHUSDT', 'LONG')

    assert result.state == 'mixed_raeved_exposure'
    assert result.allow_new_external_position
    assert result.same_direction_lots == 1
    assert result.opposing_lots == 1
