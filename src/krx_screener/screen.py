"""1단계 스크리닝: 유니버스 제외 → 시세 필터.

모델을 쓰지 않고 시세만으로 판정한다. 데이터가 없다는 이유로 종목을 조용히 버리지 않는다 —
시세를 받지 못했거나 이력이 부족한 종목은 "판정 불가"로 사유와 함께 따로 기록한다.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from krx_screener.config import YEAR_TRADING_DAYS, Config, Filters, TrendConfig
from krx_screener.flow import FlowStats
from krx_screener.indicators import avg_trading_value_approx, rsi_wilder, sma
from krx_screener.prices import PriceFetchError, PriceStore

# 목록의 종류 정보만으로 판정하는 제외 종류. zero_volume 은 기준일 시세가 필요해서 따로 처리한다.
STATIC_KEYS: tuple[str, ...] = (
    "preferred",
    "spac",
    "managed",
    "new_listing",
    "reit",
    "caution",
    "foreign",
)

EVALUATED = "evaluated"
ZERO_VOLUME = "zero_volume"
UNDETERMINED = "undetermined"


# 장기 추세 표시 칸 (#93). 값은 참·거짓, 이력이 모자라 판정할 수 없으면 None. 후보를 거르는 데 쓰지 않는다.
TREND_KEYS: tuple[str, ...] = (
    "trend_above_long_ma",  # 종가 > 장기 이동평균
    "trend_long_ma_rising",  # 장기 이동평균이 rising_days 거래일 전보다 높다
    "trend_above_year_low",  # 종가 ≥ 52주 최저 종가 × (1 + above_year_low_pct%)
    "trend_near_year_high",  # 종가 ≥ 52주 최고 종가 × (1 − near_year_high_pct%)
)


# 시장 폭 추이 (#94): 기준일까지 최근 이만큼의 거래일마다 이동평균선 위 종목 수를 센다. 표시만 하고 판정에 쓰지 않는다.
BREADTH_TREND_DAYS = 20


@dataclass(frozen=True)
class Evaluation:
    status: str
    reason: str = ""
    metrics: dict[str, float] = field(default_factory=dict)
    passes: dict[str, bool] = field(default_factory=dict)
    trend: dict[str, bool | None] = field(default_factory=dict)  # 장기 추세 표시 (TREND_KEYS). 조건이 아니다
    ma_days: dict[str, dict[int, bool]] = field(default_factory=dict)  # 시장 폭 추이용: 날짜(ISO) → {이동평균 일수: 종가가 그 위인가}


def trend_marks(close: pd.Series, trend: TrendConfig) -> dict[str, bool | None]:
    """기준일까지의 종가로 장기 추세 네 가지를 판정한다. 필요한 거래일 수가 모자란 항목만 None (지어내지 않는다).

    52주 최고·최저는 장중 고가·저가가 아니라 **종가** 기준이다 (시세 캐시가 종가·거래량만 둔다).
    """
    last = float(close.iloc[-1])
    long_now = sma(close, trend.long_ma)
    rising = None
    if long_now is not None and len(close) >= trend.long_ma + trend.rising_days:
        long_before = sma(close.iloc[: -trend.rising_days], trend.long_ma)
        rising = long_before is not None and long_now > long_before
    above_low = near_high = None
    if len(close) >= YEAR_TRADING_DAYS:
        year = close.iloc[-YEAR_TRADING_DAYS:]
        above_low = last >= float(year.min()) * (1 + trend.above_year_low_pct / 100)
        near_high = last >= float(year.max()) * (1 - trend.near_year_high_pct / 100)
    return {
        "trend_above_long_ma": None if long_now is None else last > long_now,
        "trend_long_ma_rising": rising,
        "trend_above_year_low": above_low,
        "trend_near_year_high": near_high,
    }


def ma_days(close: pd.Series, days: tuple[int, ...], window: int = BREADTH_TREND_DAYS) -> dict[str, dict[int, bool]]:
    """기준일까지 최근 ``window`` 거래일마다, 그날까지의 종가로 종가가 각 이동평균선 위인지 판정한다.

    그날까지 이력이 모자라 이동평균을 낼 수 없는 일수는 넣지 않는다 (거짓으로 채우지 않는다). 계산은 필터와 같은 ``sma`` 다.
    """
    out: dict[str, dict[int, bool]] = {}
    for back in range(min(window, len(close))):
        upto = close.iloc[: len(close) - back]
        marks = {n: float(upto.iloc[-1]) > value for n in days if (value := sma(upto, n)) is not None}
        out[upto.index[-1].date().isoformat()] = marks
    return out


def condition_names(filters: Filters) -> list[str]:
    """탈락 사유를 세는 순서. 첫 번째로 만족하지 못한 조건이 그 종목의 탈락 사유가 된다."""
    names = ["avg_trading_value", *[f"above_ma{n}" for n in filters.price_above_ma]]
    return [*names, "rsi"] if filters.rsi_max is not None else names


# 시세 조회 구간: 필요한 거래일 수의 약 1.7배 + 여유 (주말·휴장 반영)
_LOOKBACK_FACTOR = 1.7
_LOOKBACK_MARGIN_DAYS = 20


def lookback_days(filters: Filters, trend: TrendConfig | None = None) -> int:
    """지표를 계산하는 데 필요한 만큼 시세를 거슬러 올라가 받을 달력 일수. 장기 추세를 주면 그것까지 덮는다 (#93)."""
    rows = max(filters.required_rows, trend.required_rows if trend is not None else 0)
    return int(rows * _LOOKBACK_FACTOR) + _LOOKBACK_MARGIN_DAYS


def evaluate(
    history: pd.DataFrame, filters: Filters, as_of: date, exclude_zero_volume: bool, trend: TrendConfig | None = None
) -> Evaluation:
    """기준일 시세로 필터 조건을 판정한다. ``history`` 는 ``Close``/``Volume`` 컬럼의 일봉.

    ``trend`` 를 주면 장기 추세 표시(``Evaluation.trend``)도 계산한다. 판정(통과·탈락)에는 쓰지 않는다.
    """
    hist = history.loc[history.index <= pd.Timestamp(as_of)].dropna(subset=["Close", "Volume"])
    if hist.empty:
        return Evaluation(UNDETERMINED, "시세 없음")

    has_as_of_row = hist.index[-1].date() == as_of
    if not has_as_of_row:
        # 기준일 봉이 없는 종목: 거래정지 의심. 제외하지 않는 설정이면 기준일 값을 못 구해 판정 불가.
        if exclude_zero_volume:
            return Evaluation(ZERO_VOLUME, "기준일 시세 없음")
        return Evaluation(UNDETERMINED, "기준일 시세 없음")
    if exclude_zero_volume and hist["Volume"].iloc[-1] == 0:
        return Evaluation(ZERO_VOLUME, "기준일 거래량 0")

    if len(hist) < filters.required_rows:
        return Evaluation(UNDETERMINED, f"시세 부족 ({len(hist)}거래일 < {filters.required_rows})")

    close, volume = hist["Close"], hist["Volume"]
    metrics: dict[str, float] = {"close": float(close.iloc[-1])}
    passes: dict[str, bool] = {}

    avg_tv = avg_trading_value_approx(close, volume, filters.avg_trading_value_window)
    rsi = rsi_wilder(close, filters.rsi_period)
    mas = {n: sma(close, n) for n in filters.price_above_ma}
    if avg_tv is None or rsi is None or any(v is None for v in mas.values()):
        return Evaluation(UNDETERMINED, "지표 계산 불가")

    metrics["avg_trading_value_approx"] = avg_tv
    passes["avg_trading_value"] = avg_tv >= filters.min_avg_trading_value_krw
    for n, value in mas.items():
        assert value is not None
        metrics[f"sma{n}"] = value
        passes[f"above_ma{n}"] = metrics["close"] > value
    metrics["rsi"] = rsi
    if filters.rsi_max is not None:  # RSI 값은 늘 저장하고, 조건이 있을 때만 판정한다
        passes["rsi"] = rsi < filters.rsi_max
    marks = trend_marks(close, trend) if trend is not None else {}
    return Evaluation(
        EVALUATED, metrics=metrics, passes=passes, trend=marks, ma_days=ma_days(close, tuple(filters.price_above_ma))
    )


def apply_static_exclusions(
    classified: pd.DataFrame, exclude: frozenset[str]
) -> tuple[pd.DataFrame, dict[str, int]]:
    """목록의 종류 정보로 유니버스를 줄인다. 종류별 개수는 겹침을 그대로 센다 (합 ≥ 제외된 수)."""
    keys = [k for k in STATIC_KEYS if k in exclude]
    by_kind = {k: int(classified[f"is_{k}"].sum()) for k in keys}
    if not keys:
        return classified.copy(), by_kind
    mask = classified[[f"is_{k}" for k in keys]].any(axis=1)
    return classified[~mask].copy(), by_kind


@dataclass
class ScreenResult:
    as_of: date
    candidates: pd.DataFrame
    listing_total: int
    static_excluded_by_kind: dict[str, int]
    after_static: int
    zero_volume_excluded: int
    undetermined: list[dict[str, str]]
    evaluated: int
    drop_first: dict[str, int]  # 첫 번째로 만족하지 못한 조건별 탈락 수 (합 = 탈락 수)
    fail_each: dict[str, int]  # 조건별로 독립적으로 센 불충족 수 (겹침 있음, 임계값 조정용)
    flow: FlowStats | None = None  # 1.5단계를 돌렸을 때만
    # 시장 폭 추이 (#94): 오래된 날부터 [{"date": ISO, "above_ma": {"20": [위인 수, 셀 수 있던 수], ...}}]. 판정 대상 종목만 센다
    breadth_trend: list[dict] = field(default_factory=list)


def map_with_progress(pool: ThreadPoolExecutor, fn: Callable, items: list, progress: Callable[[int, int], None] | None = None) -> list:
    """``pool.map`` 처럼 입력 순서대로 결과를 돌려주되, 진행은 **끝난 순서**로 센다.

    ``pool.map`` 을 순서대로 돌면 앞 종목 하나가 느릴 때 뒤 종목이 다 끝나도 개수가 늘지 않는다.
    ``progress(끝난 개수, 전체)`` 는 부른 쪽 스레드에서만 불린다 (DB 연결을 같이 써도 안전하다).
    """
    futures = [pool.submit(fn, item) for item in items]
    for done, _ in enumerate(as_completed(futures), start=1):
        if progress:
            progress(done, len(futures))
    return [future.result() for future in futures]


def run_screen(
    classified: pd.DataFrame,
    config: Config,
    as_of: date,
    store: PriceStore,
    workers: int = 8,
    progress: Callable[[int, int], None] | None = None,
) -> ScreenResult:
    filters = config.filters
    universe, by_kind = apply_static_exclusions(classified, config.exclude)
    exclude_zero = "zero_volume" in config.exclude

    rows = universe.to_dict("records")

    def work(row: dict) -> Evaluation:
        try:
            history = store.get(str(row["Code"]))
        except PriceFetchError as exc:
            return Evaluation(UNDETERMINED, f"시세 조회 실패: {exc}")
        return evaluate(history, filters, as_of, exclude_zero, config.trend)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        evaluations = map_with_progress(pool, work, rows, progress)

    order = condition_names(filters)
    drop_first = dict.fromkeys(order, 0)
    fail_each = dict.fromkeys(order, 0)
    undetermined: list[dict[str, str]] = []
    zero_volume = 0
    evaluated = 0
    candidate_rows: list[dict] = []

    for row, ev in zip(rows, evaluations, strict=True):
        if ev.status == ZERO_VOLUME:
            zero_volume += 1
            continue
        if ev.status == UNDETERMINED:
            undetermined.append(
                {"code": str(row["Code"]), "name": str(row["Name"]), "reason": ev.reason}
            )
            continue
        evaluated += 1
        failed = [name for name in order if not ev.passes[name]]
        for name in failed:
            fail_each[name] += 1
        if failed:
            drop_first[failed[0]] += 1
            continue
        candidate_rows.append(
            {
                "code": str(row["Code"]),
                "name": str(row["Name"]),
                "market": str(row["Market"]),
                **{k: _round_metric(k, v) for k, v in ev.metrics.items()},
                "is_caution": bool(row["is_caution"]),
                "is_foreign": bool(row["is_foreign"]),
                **{k: ev.trend.get(k) for k in TREND_KEYS},  # 표시만 한다 (None = 판정 불가)
            }
        )

    candidates = pd.DataFrame(candidate_rows)
    if not candidates.empty:
        candidates = candidates.sort_values(
            "avg_trading_value_approx", ascending=False, ignore_index=True
        )

    return ScreenResult(
        breadth_trend=_breadth_trend([ev for ev in evaluations if ev.status == EVALUATED]),
        as_of=as_of,
        candidates=candidates,
        listing_total=len(classified),
        static_excluded_by_kind=by_kind,
        after_static=len(universe),
        zero_volume_excluded=zero_volume,
        undetermined=undetermined,
        evaluated=evaluated,
        drop_first=drop_first,
        fail_each=fail_each,
    )


def _breadth_trend(evaluations: list[Evaluation], window: int = BREADTH_TREND_DAYS) -> list[dict]:
    """판정 대상 종목의 날짜별 표시를 모아 최근 ``window`` 거래일의 (위인 수, 셀 수 있던 수)로 센다.

    그날 봉(일봉 행)이 없거나 이력이 모자란 종목은 그날 분모에서 빠진다 (0 으로 치지 않는다).
    """
    counts: dict[str, dict[int, list[int]]] = {}
    for ev in evaluations:
        for day, marks in ev.ma_days.items():
            per_day = counts.setdefault(day, {})
            for n, above in marks.items():
                pair = per_day.setdefault(n, [0, 0])
                pair[0] += int(above)
                pair[1] += 1
    days = sorted(counts)[-window:]
    return [{"date": d, "above_ma": {str(n): counts[d][n] for n in sorted(counts[d])}} for d in days]


def _round_metric(key: str, value: float) -> float:
    if key in {"close", "avg_trading_value_approx"}:
        return round(value)
    return round(value, 1)
