"""평가점수 사후 검증의 계산 (#91): 기준일 뒤 N거래일 수익률·최대 상승폭·최대 하락폭과 구간별 요약.

시세와 DB 없이 계산만 검증한다. 값이 없으면 0 으로 채우지 않고 사유(아직 기간이 안 됨·시세 없음)를 남긴다.
"""

from datetime import date

import pandas as pd
import pytest

from krx_screener.outcomes import (
    NO_PRICE,
    OK,
    PENDING,
    CandidateResult,
    Outcome,
    days_after,
    forward_outcome,
    group_stats,
)
from krx_screener.repository import Item

AS_OF = date(2026, 11, 5)
# 기준일 뒤의 거래일 (주말 11-07·08 은 없다)
AFTER = [date(2026, 11, d) for d in (6, 9, 10, 11, 12)]


def _history(closes: dict[date, float]) -> pd.DataFrame:
    index = pd.DatetimeIndex([pd.Timestamp(d) for d in closes], name="Date")
    return pd.DataFrame({"Close": list(closes.values()), "Volume": 1000.0}, index=index)


def _calendar() -> pd.DataFrame:
    return _history({date(2026, 11, 4): 1.0, AS_OF: 1.0, **dict.fromkeys(AFTER, 1.0)})


# --- 거래일 ---


def test_trading_days_after_the_base_date_come_from_the_reference_calendar():
    assert days_after(_calendar(), AS_OF) == AFTER


# --- 종목 하나 ---


def test_return_and_the_best_and_worst_close_within_the_window():
    hist = _history({AS_OF: 100.0, AFTER[0]: 110.0, AFTER[1]: 90.0, AFTER[2]: 105.0})
    out = forward_outcome(hist, AS_OF, AFTER, 3)
    assert out.status == OK
    assert out.ret == pytest.approx(0.05)
    assert out.mfe == pytest.approx(0.10)
    assert out.mae == pytest.approx(-0.10)


def test_days_after_the_window_are_not_used():
    hist = _history({AS_OF: 100.0, AFTER[0]: 101.0, AFTER[1]: 200.0})
    out = forward_outcome(hist, AS_OF, AFTER, 1)
    assert out.ret == pytest.approx(0.01) and out.mfe == pytest.approx(0.01)


def test_before_n_trading_days_have_passed_the_result_is_pending_not_zero():
    hist = _history({AS_OF: 100.0, **dict.fromkeys(AFTER, 100.0)})
    out = forward_outcome(hist, AS_OF, AFTER, 20)
    assert out == Outcome(PENDING)
    assert out.ret is None and out.mfe is None and out.mae is None


def test_a_stock_without_a_close_on_the_target_day_has_no_price_not_zero():
    hist = _history({AS_OF: 100.0, AFTER[0]: 105.0})  # 거래정지 등으로 뒤의 봉이 없다
    assert forward_outcome(hist, AS_OF, AFTER, 3) == Outcome(NO_PRICE)


def test_a_stock_without_a_close_on_the_base_date_has_no_price():
    hist = _history({AFTER[0]: 100.0, AFTER[1]: 105.0})
    assert forward_outcome(hist, AS_OF, AFTER, 2) == Outcome(NO_PRICE)


def test_a_missing_history_has_no_price():
    assert forward_outcome(None, AS_OF, AFTER, 1) == Outcome(NO_PRICE)


# --- 구간별 요약 ---


def _result(seq, *, rank=None, score=None, state="done", ret=None, status=OK):
    item = Item(seq=seq, code=f"{seq:06d}", name=f"종목{seq}", market="KOSPI", state=state, score=score, rank=rank)
    out = Outcome(status, ret, ret, ret) if status == OK else Outcome(status)
    return CandidateResult(item=item, outcomes={5: out})


def _by_label(rows):
    return {r.label: r for r in rows}


def test_groups_split_ranked_candidates_into_thirds_and_by_score_sign():
    results = [
        _result(1, rank=1, score=1.5, ret=0.10),
        _result(2, rank=2, score=1.0, ret=0.04),
        _result(3, rank=3, score=0.0, ret=0.00),
        _result(4, rank=4, score=-0.5, ret=-0.02),
        _result(5, rank=5, score=-1.0, ret=-0.06),
        _result(6, rank=6, score=-1.0, ret=-0.08),
    ]
    rows = _by_label(group_stats(results, 5))
    assert rows["전체"].total == 6 and rows["전체"].computed == 6
    assert rows["순위 상위 1/3"].mean == pytest.approx(0.07)
    assert rows["순위 중간 1/3"].mean == pytest.approx(-0.01)
    assert rows["순위 하위 1/3"].mean == pytest.approx(-0.07)
    assert rows["평가점수 > 0"].total == 2
    assert rows["평가점수 = 0"].total == 1
    assert rows["평가점수 < 0"].total == 3
    assert rows["평가점수 < 0"].median == pytest.approx(-0.06)


def test_candidates_without_a_rank_are_their_own_group():
    results = [
        _result(1, rank=1, score=1.0, ret=0.01),
        _result(2, state="failed", ret=0.03),
        _result(3, state="pending", ret=0.05),
    ]
    rows = _by_label(group_stats(results, 5))
    assert rows["순위 없음 (실패·점수 없음·미처리)"].total == 2
    assert rows["순위 없음 (실패·점수 없음·미처리)"].mean == pytest.approx(0.04)
    assert rows["전체"].total == 3


def test_averages_skip_candidates_that_could_not_be_computed():
    results = [
        _result(1, rank=1, score=1.0, ret=0.10),
        _result(2, rank=2, score=1.0, status=NO_PRICE),
        _result(3, rank=3, score=1.0, status=PENDING),
    ]
    whole = _by_label(group_stats(results, 5))["전체"]
    assert whole.total == 3 and whole.computed == 1
    assert whole.mean == pytest.approx(0.10)


def test_a_group_with_nothing_computed_has_no_average_rather_than_zero():
    results = [_result(1, rank=1, score=1.0, status=PENDING)]
    whole = _by_label(group_stats(results, 5))["전체"]
    assert whole.computed == 0
    assert whole.mean is None and whole.median is None and whole.mean_mfe is None and whole.mean_mae is None


def test_empty_groups_are_left_out():
    rows = _by_label(group_stats([_result(1, rank=1, score=1.0, ret=0.01)], 5))
    assert "평가점수 < 0" not in rows
    assert "순위 없음 (실패·점수 없음·미처리)" not in rows
