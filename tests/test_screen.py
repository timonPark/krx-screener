from dataclasses import replace
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from helpers import falling_closes, make_history, make_listing, passing_closes

from krx_screener import universe as uni
from krx_screener.config import Filters, load_config
from krx_screener.prices import PriceFetchError
from krx_screener.screen import (
    BREADTH_TREND_DAYS,
    EVALUATED,
    UNDETERMINED,
    ZERO_VOLUME,
    apply_static_exclusions,
    condition_names,
    evaluate,
    lookback_days,
    run_screen,
)

AS_OF = date(2026, 11, 6)
FILTERS = Filters(
    min_avg_trading_value_krw=1_000_000_000,
    avg_trading_value_window=20,
    price_above_ma=(20, 60),
    rsi_period=14,
    rsi_max=70.0,
)
CONFIG = load_config(Path(__file__).resolve().parents[1] / "config.yaml")


def _ev(closes, volume=3_000_000, exclude_zero=True, as_of=AS_OF):
    return evaluate(make_history(closes, volume, as_of), FILTERS, as_of, exclude_zero)


def test_passing_stock_meets_every_condition():
    ev = _ev(passing_closes())
    assert ev.status == EVALUATED
    assert all(ev.passes.values()), ev.passes
    assert ev.metrics["close"] < ev.metrics["avg_trading_value_approx"]
    assert ev.metrics["rsi"] < 70


def test_falling_stock_fails_both_moving_averages():
    ev = _ev(falling_closes())
    assert ev.status == EVALUATED
    assert ev.passes["above_ma20"] is False
    assert ev.passes["above_ma60"] is False
    assert ev.passes["avg_trading_value"] is True


def test_low_volume_fails_trading_value_only():
    ev = _ev(passing_closes(), volume=10)
    assert [k for k, ok in ev.passes.items() if not ok] == ["avg_trading_value"]


def test_overheated_stock_fails_rsi():
    ev = _ev([1000.0 + 10 * i for i in range(80)])  # 매일 상승 → RSI 100
    assert ev.passes["rsi"] is False
    assert ev.metrics["rsi"] == 100.0


def test_without_an_rsi_condition_an_overheated_stock_still_passes_and_its_rsi_is_kept():
    no_rsi = replace(FILTERS, rsi_max=None)
    overheated = make_history([1000.0 + 10 * i for i in range(80)], 3_000_000, AS_OF)  # 매일 상승 → RSI 100
    ev = evaluate(overheated, no_rsi, AS_OF, True)
    assert ev.status == EVALUATED
    assert "rsi" not in ev.passes  # 조건이 없으니 판정하지 않는다
    assert all(ev.passes.values())
    assert ev.metrics["rsi"] == 100.0  # 값은 계산해서 남긴다


def test_condition_names_follow_the_rsi_setting():
    assert condition_names(FILTERS) == ["avg_trading_value", "above_ma20", "above_ma60", "rsi"]
    assert condition_names(replace(FILTERS, rsi_max=None)) == ["avg_trading_value", "above_ma20", "above_ma60"]


def test_lookback_covers_the_longest_indicator_window():
    assert lookback_days(FILTERS) == int(60 * 1.7) + 20  # 가장 긴 이동평균(60일)이 기준


def test_zero_volume_on_as_of_is_excluded_or_evaluated_by_setting():
    volumes = [3_000_000.0] * 79 + [0.0]
    hist = make_history(passing_closes(), volumes, AS_OF)
    assert evaluate(hist, FILTERS, AS_OF, True).status == ZERO_VOLUME
    assert evaluate(hist, FILTERS, AS_OF, False).status == EVALUATED


def test_missing_as_of_row_is_suspected_halt_or_undetermined():
    hist = make_history(passing_closes(), 3_000_000, date(2026, 11, 5))  # 기준일 전날까지만 있음
    assert evaluate(hist, FILTERS, AS_OF, True).status == ZERO_VOLUME
    ev = evaluate(hist, FILTERS, AS_OF, False)
    assert ev.status == UNDETERMINED
    assert "기준일 시세 없음" in ev.reason


def test_too_short_or_empty_history_is_undetermined_not_dropped():
    short = _ev(passing_closes(30))
    assert short.status == UNDETERMINED
    assert "시세 부족" in short.reason
    empty = evaluate(pd.DataFrame(columns=["Close", "Volume"], index=pd.DatetimeIndex([])), FILTERS, AS_OF, True)
    assert empty.status == UNDETERMINED


def test_rows_after_as_of_are_ignored():
    hist = make_history(passing_closes(80), 3_000_000, date(2026, 11, 13))  # 기준일 이후 5거래일 포함
    ev = evaluate(hist, FILTERS, AS_OF, True)
    assert ev.status == EVALUATED
    assert ev.metrics["close"] == passing_closes(80)[-6]  # 11-13 이 80번째 → 11-06 은 75번째


class FakeStore:
    def __init__(self, histories):
        self.histories = histories
        self.calls: list[str] = []

    def get(self, code):
        self.calls.append(code)
        item = self.histories[code]
        if isinstance(item, Exception):
            raise item
        return item


def _screen_fixture():
    listing = make_listing(
        [
            {"Code": "000010", "Name": "통과전자"},
            {"Code": "000025", "Name": "통과전자우"},  # 우선주 (끝자리 5)
            {"Code": "000030", "Name": "조회실패"},
            {"Code": "000040", "Name": "거래정지"},
            {"Code": "000050", "Name": "하락중"},
            {"Code": "000060", "Name": "환기종목", "Dept": "투자주의환기종목(소속부없음)"},
            {"Code": "000070", "Name": "외국기업", "Dept": "외국기업(소속부없음)", "Market": "KOSDAQ"},
            {"Code": "000080", "Name": "거래부진"},
            {"Code": "000090", "Name": "대신밸류리츠"},
        ]
    )
    up = passing_closes()
    histories = {
        "000010": make_history(up, 3_000_000, AS_OF),
        "000030": PriceFetchError("연결 실패"),
        "000040": make_history(up, [3_000_000.0] * 79 + [0.0], AS_OF),
        "000050": make_history(falling_closes(), 3_000_000, AS_OF),
        "000060": make_history(up, 2_000_000, AS_OF),
        "000070": make_history(up, 1_000_000, AS_OF),
        "000080": make_history(up, 10, AS_OF),
    }
    return uni.classify(listing, AS_OF), histories


def test_run_screen_end_to_end():
    classified, histories = _screen_fixture()
    store = FakeStore(histories)
    result = run_screen(classified, CONFIG, AS_OF, store, workers=3)

    assert result.listing_total == 9
    assert result.static_excluded_by_kind == {"preferred": 1, "reit": 1, "spac": 0, "managed": 0, "new_listing": 0}
    assert result.after_static == 7
    assert result.zero_volume_excluded == 1
    assert [u["code"] for u in result.undetermined] == ["000030"]
    assert "연결 실패" in result.undetermined[0]["reason"]
    assert result.evaluated == 5

    # 제외된 종류는 시세를 조회하지도 않는다
    assert "000025" not in store.calls
    assert "000090" not in store.calls

    # 통과: 평균 거래대금 큰 순서. 투자주의환기·외국기업은 제외되지 않고 표시만 붙는다
    assert result.candidates["code"].tolist() == ["000010", "000060", "000070"]
    flags = result.candidates.set_index("code")
    assert bool(flags.loc["000060", "is_caution"]) is True
    assert bool(flags.loc["000070", "is_foreign"]) is True
    assert bool(flags.loc["000010", "is_caution"]) is False
    assert flags.loc["000070", "market"] == "KOSDAQ"

    # 저장소 설정에는 RSI 조건이 없으므로 탈락 사유 집계에도 rsi 가 없다
    assert result.drop_first == {"avg_trading_value": 1, "above_ma20": 1, "above_ma60": 0}
    assert result.fail_each == {"avg_trading_value": 1, "above_ma20": 1, "above_ma60": 1}
    # 판정 대상 = 후보 + 탈락
    assert result.evaluated == len(result.candidates) + sum(result.drop_first.values())


def test_run_screen_reports_progress():
    classified, histories = _screen_fixture()
    seen = []
    run_screen(classified, CONFIG, AS_OF, FakeStore(histories), workers=2, progress=lambda d, t: seen.append((d, t)))
    assert seen[-1] == (7, 7)
    assert [d for d, _ in seen] == list(range(1, 8))


def test_run_screen_with_no_candidates_returns_empty_frame():
    classified, histories = _screen_fixture()
    only_falling = classified[classified["Code"] == "000050"].reset_index(drop=True)
    result = run_screen(only_falling, CONFIG, AS_OF, FakeStore(histories))
    assert result.candidates.empty
    assert result.drop_first["above_ma20"] == 1


def test_static_exclusions_count_overlaps_but_remove_once():
    listing = make_listing(
        [
            {"Code": "000010", "Name": "A"},
            {"Code": "000025", "Name": "B우", "Dept": "관리종목(소속부없음)"},  # 우선주이자 관리종목
        ]
    )
    kept, by_kind = apply_static_exclusions(uni.classify(listing, AS_OF), frozenset({"preferred", "managed"}))
    assert by_kind == {"preferred": 1, "managed": 1}
    assert kept["Code"].tolist() == ["000010"]


@pytest.mark.parametrize("keys", [frozenset(), frozenset({"zero_volume"})])
def test_no_static_exclusion_keeps_everyone(keys):
    listing = make_listing([{"Code": "000010", "Name": "A"}, {"Code": "000025", "Name": "B우"}])
    kept, by_kind = apply_static_exclusions(uni.classify(listing, AS_OF), keys)
    assert len(kept) == 2
    assert by_kind == {}


# --- 진행은 끝난 순서로 센다 (#56) ---


def test_progress_counts_finished_items_even_when_an_earlier_one_is_still_running():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from krx_screener.screen import map_with_progress

    others_done = threading.Event()
    counts: list[int] = []

    def fn(x):
        if x == 0:  # 맨 앞 종목은 나머지가 다 끝난 뒤에야 끝난다
            assert others_done.wait(timeout=5), "나머지 진행이 앞 종목을 기다린다"
        return x * 10

    def progress(done, total):
        counts.append(done)
        if done == 3:
            others_done.set()

    with ThreadPoolExecutor(max_workers=4) as pool:
        result = map_with_progress(pool, fn, [0, 1, 2, 3], progress)
    assert result == [0, 10, 20, 30]  # 결과는 입력 순서
    assert counts == [1, 2, 3, 4]


def test_map_with_progress_raises_the_error_of_a_failed_item():
    from concurrent.futures import ThreadPoolExecutor

    from krx_screener.screen import map_with_progress

    def fn(x):
        if x == 2:
            raise ValueError("boom")
        return x

    with ThreadPoolExecutor(max_workers=2) as pool, pytest.raises(ValueError, match="boom"):
        map_with_progress(pool, fn, [1, 2, 3])


# --- 장기 추세 표시 (#93): 후보를 거르지 않고 참·거짓·판정 불가(None)로 표시만 한다 ---

TREND_KEYS = ("trend_above_long_ma", "trend_long_ma_rising", "trend_above_year_low", "trend_near_year_high")


def _trend(closes):
    return evaluate(make_history(closes, 3_000_000, AS_OF), FILTERS, AS_OF, True, CONFIG.trend).trend


def test_a_long_uptrend_is_marked_on_every_long_term_item():
    assert _trend(passing_closes(300)) == dict.fromkeys(TREND_KEYS, True)


def test_a_long_downtrend_is_marked_false_on_every_long_term_item():
    assert _trend(falling_closes(300)) == dict.fromkeys(TREND_KEYS, False)


def test_a_stock_without_a_years_history_is_undetermined_not_false():
    assert _trend(passing_closes(80)) == dict.fromkeys(TREND_KEYS, None)
    partial = _trend(passing_closes(210))  # 200일선은 있지만 22거래일 전 200일선과 52주(252거래일)는 없다
    assert partial == {
        "trend_above_long_ma": True, "trend_long_ma_rising": None, "trend_above_year_low": None, "trend_near_year_high": None,
    }


def test_long_term_marks_never_remove_candidates_and_are_added_as_columns():
    listing = make_listing([{"Code": "000010", "Name": "오래된"}, {"Code": "000020", "Name": "새내기"}])
    store = FakeStore({
        "000010": make_history(falling_closes(300)[:200] + passing_closes(100), 3_000_000, AS_OF),
        "000020": make_history(passing_closes(80), 3_000_000, AS_OF),
    })
    result = run_screen(uni.classify(listing, AS_OF), CONFIG, AS_OF, store)
    frame = result.candidates.set_index("code")
    assert sorted(frame.index) == ["000010", "000020"]  # 장기 추세가 나빠도·모자라도 후보에서 빠지지 않는다
    assert set(TREND_KEYS) <= set(frame.columns)
    assert frame.loc["000020", list(TREND_KEYS)].isna().all()


def test_lookback_covers_the_longer_of_the_filters_and_the_long_term_marks():
    assert lookback_days(FILTERS, CONFIG.trend) == int(252 * 1.7) + 20  # 52주(252거래일)가 가장 길다
    assert lookback_days(FILTERS) == int(60 * 1.7) + 20  # 장기 추세 없이 부르면 예전과 같다


def test_trend_boundaries_equal_to_the_line_or_its_past_are_not_above_or_rising():
    from krx_screener.screen import trend_marks

    flat = trend_marks(pd.Series([100.0] * 222), CONFIG.trend)
    assert (flat["trend_above_long_ma"], flat["trend_long_ma_rising"]) == (False, False)  # 같으면 위도 상승도 아니다


def test_trend_boundaries_exactly_at_the_year_low_and_high_margins_count():
    from krx_screener.screen import trend_marks

    low = trend_marks(pd.Series([80.0] + [100.0] * 251), CONFIG.trend)
    assert low["trend_above_year_low"] is True  # 100 = 80 × 1.25 (이상)
    high = trend_marks(pd.Series([100.0] + [75.0] * 251), CONFIG.trend)
    assert high["trend_near_year_high"] is True  # 75 = 100 × 0.75 (안쪽에 포함)


def test_between_the_rising_check_and_a_full_year_only_the_year_items_are_undetermined():
    assert _trend(passing_closes(230)) == {
        "trend_above_long_ma": True, "trend_long_ma_rising": True, "trend_above_year_low": None, "trend_near_year_high": None,
    }


def test_prices_after_the_as_of_date_are_not_used_for_the_long_term_marks():
    later = date(2026, 11, 13)  # 기준일(11-06) 뒤 5거래일이 폭락한 시세
    history = make_history(passing_closes(300) + [1.0] * 5, 3_000_000, later)
    ev = evaluate(history, FILTERS, AS_OF, True, CONFIG.trend)
    assert ev.trend == dict.fromkeys(TREND_KEYS, True)


# --- 시장 폭 추이 (#94): 이미 받은 시세로 최근 거래일마다 이동평균선 위인지 센다 ---


def test_evaluate_marks_each_recent_trading_day_above_or_below_each_moving_average():
    closes = passing_closes()
    ev = _ev(closes)
    days = sorted(ev.ma_days)
    assert len(days) == BREADTH_TREND_DAYS and days[-1] == AS_OF.isoformat()
    # 기준일 값은 필터 판정과 같다
    assert ev.ma_days[AS_OF.isoformat()] == {20: ev.passes["above_ma20"], 60: ev.passes["above_ma60"]}
    # 사흘 전 값은 그날까지의 종가로 계산한 것이다
    three_back = make_history(closes, 3_000_000, AS_OF).index[-4].date().isoformat()
    upto = pd.Series(closes[:-3])
    assert ev.ma_days[three_back] == {20: upto.iloc[-1] > upto.iloc[-20:].mean(), 60: upto.iloc[-1] > upto.iloc[-60:].mean()}


def test_a_day_without_enough_history_for_a_moving_average_has_no_mark_for_it():
    ev = _ev(passing_closes(70))  # 60일선은 끝 11거래일만 셀 수 있다
    days = sorted(ev.ma_days)
    assert len(days) == BREADTH_TREND_DAYS
    assert all(set(ev.ma_days[d]) == {20} for d in days[:9])  # False 로 채우지 않는다
    assert all(set(ev.ma_days[d]) == {20, 60} for d in days[9:])


def test_run_screen_counts_the_breadth_trend_over_evaluated_stocks_only():
    classified, histories = _screen_fixture()
    histories["000060"] = histories["000060"].drop(histories["000060"].index[-2])  # 하루 거래가 없던 종목
    result = run_screen(classified, CONFIG, AS_OF, FakeStore(histories))

    trend = result.breadth_trend
    assert len(trend) == BREADTH_TREND_DAYS
    assert [d["date"] for d in trend] == sorted(d["date"] for d in trend)  # 오래된 날부터
    last = trend[-1]
    assert last["date"] == AS_OF.isoformat()
    # 기준일 값은 전종목 수치(evaluated − 불충족)와 같다
    for n in (20, 60):
        assert last["above_ma"][str(n)] == [result.evaluated - result.fail_each[f"above_ma{n}"], result.evaluated]
    # 거래가 없던 날은 그 종목을 분모에서 뺀다 (0 으로 치지 않는다)
    assert trend[-2]["above_ma"]["20"][1] == result.evaluated - 1


def test_the_saved_whole_market_numbers_carry_the_breadth_trend():
    from krx_screener.listing import universe_stats

    classified, histories = _screen_fixture()
    result = run_screen(classified, CONFIG, AS_OF, FakeStore(histories))
    assert universe_stats(result)["breadth_trend"] == result.breadth_trend
