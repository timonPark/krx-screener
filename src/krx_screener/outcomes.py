"""평가점수 사후 검증 (#91): 정리한 세션의 후보가 기준일 뒤 N거래일 동안 어떻게 움직였는지.

- 수익률 = N거래일 뒤 종가 ÷ 기준일 종가 − 1.
- 최대 상승폭·최대 하락폭 = 기준일 다음 거래일부터 N거래일 뒤까지 **종가** 중 가장 높은·낮은 값 ÷ 기준일 종가 − 1
  (캐시한 시세에 고가·저가가 없어서 장중 값이 아니다).
- 거래일은 기준 종목(삼성전자)의 시세에 있는 날짜로 센다 (``asof`` 와 같은 방식). 종목마다 세지 않아서
  거래정지로 봉이 빠진 종목이 "아직 기간이 안 됨"으로 잘못 보이지 않는다.
- 값을 구하지 못하면 0 으로 채우지 않는다: 기간이 아직 안 지났으면 ``PENDING``, 시세가 없으면 ``NO_PRICE``.
- 모델·TradingAgents-KR 를 부르지 않는다 (쿼터를 쓰지 않는다). 결과는 저장하지 않고 부를 때마다 계산한다.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date

import pandas as pd

from krx_screener.repository import Item

HORIZONS: tuple[int, ...] = (5, 20)  # 기준일 뒤 거래일 수

OK = "ok"
PENDING = "pending"  # 기준일 뒤 N거래일이 아직 지나지 않음
NO_PRICE = "no_price"  # 기준일 또는 N거래일 뒤의 종가가 없음 (조회 실패·거래정지 등)

# 결과와 함께 늘 보여 주는 한계 (이슈 #91 "알려진 한계")
LIMITATIONS: tuple[str, ...] = (
    "종목 종류(관리종목·상장일)는 조회 시점 기준이고 상장폐지 종목은 목록에 없습니다. "
    "과거 기준일로 볼수록 미래 정보가 섞이고 살아남은 종목만 남아 결과가 실제보다 좋게 나올 수 있습니다.",
    "최대 상승폭·최대 하락폭은 장중 고가·저가가 아니라 종가로 계산합니다. 지수 대비 초과수익이 아니라 종목 자체의 수익률입니다.",
    "세션 몇 개의 결과로는 결론을 내지 않습니다. 투자 성과를 보장하지 않으며 투자 권유가 아닙니다.",
)

UNRANKED_LABEL = "순위 없음 (실패·점수 없음·미처리)"


@dataclass(frozen=True)
class Outcome:
    status: str
    ret: float | None = None
    mfe: float | None = None  # 최대 상승폭 (종가 기준)
    mae: float | None = None  # 최대 하락폭 (종가 기준)


@dataclass(frozen=True)
class CandidateResult:
    item: Item
    outcomes: dict[int, Outcome]  # 거래일 수 → 결과


@dataclass(frozen=True)
class GroupStats:
    label: str
    total: int  # 구간에 든 후보 수
    computed: int  # 그중 값을 구한 수 (평균·중앙값은 이것만으로 계산한다)
    mean: float | None
    median: float | None
    mean_mfe: float | None
    mean_mae: float | None


def days_after(calendar: pd.DataFrame, as_of: date) -> list[date]:
    """기준 종목 시세에 있는, 기준일보다 뒤의 거래일 (오름차순)."""
    return sorted({ts.date() for ts in calendar.index if ts.date() > as_of})


def forward_outcome(history: pd.DataFrame | None, as_of: date, after: Sequence[date], n: int) -> Outcome:
    """종목 하나의 기준일 뒤 ``n`` 거래일 결과. ``after`` 는 :func:`days_after` 의 거래일."""
    if len(after) < n:
        return Outcome(PENDING)
    if history is None or history.empty:
        return Outcome(NO_PRICE)
    closes = history["Close"]
    by_day = {ts.date(): float(v) for ts, v in closes.items() if not math.isnan(v)}
    base = by_day.get(as_of)
    target = after[n - 1]
    if base is None or base <= 0 or target not in by_day:
        return Outcome(NO_PRICE)
    window = [v for d, v in by_day.items() if as_of < d <= target]
    return Outcome(OK, ret=by_day[target] / base - 1, mfe=max(window) / base - 1, mae=min(window) / base - 1)


def compute(
    items: Sequence[Item],
    as_of: date,
    after: Sequence[date],
    history: Callable[[str], pd.DataFrame | None],
    workers: int,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[CandidateResult]:
    """후보마다 :data:`HORIZONS` 의 결과를 낸다. ``history`` 는 종목코드 → 일봉 (못 읽으면 None).

    기준일 뒤 거래일이 하나도 없으면 시세를 조회하지 않는다 (모두 ``PENDING``).
    """
    frames: dict[str, pd.DataFrame | None] = {}
    if after:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(history, item.code): item.code for item in items}
            for done, future in enumerate(as_completed(futures), start=1):
                frames[futures[future]] = future.result()
                if on_progress:
                    on_progress(done, len(items))
    return [
        CandidateResult(item, {n: forward_outcome(frames.get(item.code), as_of, after, n) for n in HORIZONS})
        for item in items
    ]


def _rank_third(item: Item, ranked: int) -> int:
    assert item.rank is not None
    return (item.rank - 1) * 3 // ranked


def _groups(results: Sequence[CandidateResult]) -> list[tuple[str, Callable[[Item], bool]]]:
    ranked = sum(1 for r in results if r.item.rank is not None)
    has_rank: Callable[[Item], bool] = lambda i: i.rank is not None  # noqa: E731
    return [
        ("전체", lambda i: True),
        ("순위 상위 1/3", lambda i: has_rank(i) and _rank_third(i, ranked) == 0),
        ("순위 중간 1/3", lambda i: has_rank(i) and _rank_third(i, ranked) == 1),
        ("순위 하위 1/3", lambda i: has_rank(i) and _rank_third(i, ranked) == 2),
        ("평가점수 > 0", lambda i: has_rank(i) and i.score is not None and i.score > 0),
        ("평가점수 = 0", lambda i: has_rank(i) and i.score == 0),
        ("평가점수 < 0", lambda i: has_rank(i) and i.score is not None and i.score < 0),
        (UNRANKED_LABEL, lambda i: not has_rank(i)),
    ]


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def group_stats(results: Sequence[CandidateResult], n: int) -> list[GroupStats]:
    """``n`` 거래일 결과를 구간별로 묶는다. 순위·점수 구간은 순위가 있는 후보만 센다. 후보가 없는 구간은 뺀다."""
    rows: list[GroupStats] = []
    for label, belongs in _groups(results):
        members = [r for r in results if belongs(r.item)]
        if not members:
            continue
        done = [r.outcomes[n] for r in members if r.outcomes[n].status == OK]
        rets = [o.ret for o in done if o.ret is not None]
        rows.append(
            GroupStats(
                label=label,
                total=len(members),
                computed=len(done),
                mean=_mean(rets),
                median=statistics.median(rets) if rets else None,
                mean_mfe=_mean([o.mfe for o in done if o.mfe is not None]),
                mean_mae=_mean([o.mae for o in done if o.mae is not None]),
            )
        )
    return rows
