from datetime import date

import pandas as pd
import pytest
from helpers import make_history

from krx_screener.prices import PriceFetchError, PriceStore, normalize

AS_OF = date(2026, 11, 6)
TODAY = date(2026, 11, 9)


class FakeFetcher:
    def __init__(self, failures: int = 0):
        self.calls: list[tuple[str, date, date]] = []
        self.failures = failures

    def __call__(self, code, start, end):
        self.calls.append((code, start, end))
        if len(self.calls) <= self.failures:
            raise PriceFetchError("일시 오류")
        frame = make_history([100.0, 101.0, 102.0], 10, AS_OF)
        frame["Open"] = 1.0  # 정규화가 종가·거래량만 남기는지 확인
        return frame


def _store(fetcher, tmp_path, **kwargs):
    return PriceStore(fetcher, AS_OF, 100, tmp_path, today=kwargs.pop("today", TODAY), retry_wait=0, **kwargs)


def test_normalize_keeps_close_and_volume_sorted_and_deduped():
    raw = make_history([1.0, 2.0, 3.0], 5, AS_OF)
    raw = pd.concat([raw.iloc[::-1], raw.iloc[[0]]])  # 뒤집고 첫 행을 중복
    raw["Open"] = 0
    out = normalize(raw)
    assert list(out.columns) == ["Close", "Volume"]
    assert out.index.is_monotonic_increasing
    assert not out.index.has_duplicates
    assert len(out) == 3


def test_normalize_empty_and_missing_columns():
    assert normalize(None).empty
    assert normalize(pd.DataFrame()).empty
    with pytest.raises(PriceFetchError, match="컬럼"):
        normalize(pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime(["2026-11-06"])))


def test_second_call_uses_cache(tmp_path):
    fetcher = FakeFetcher()
    store = _store(fetcher, tmp_path)
    first = store.get("005930")
    second = store.get("005930")
    assert len(fetcher.calls) == 1
    assert (tmp_path / "prices" / "2026-11-06" / "005930.csv").exists()
    pd.testing.assert_frame_equal(first, second, check_freq=False)


def test_cache_is_shared_between_store_instances(tmp_path):
    fetcher = FakeFetcher()
    _store(fetcher, tmp_path).get("0126Z0")
    _store(fetcher, tmp_path).get("0126Z0")
    assert len(fetcher.calls) == 1


def test_refresh_refetches_and_rewrites_cache(tmp_path):
    fetcher = FakeFetcher()
    _store(fetcher, tmp_path).get("005930")
    _store(fetcher, tmp_path, refresh=True).get("005930")
    assert len(fetcher.calls) == 2


def test_today_as_of_is_never_cached(tmp_path):
    fetcher = FakeFetcher()
    store = _store(fetcher, tmp_path, today=AS_OF)
    store.get("005930")
    store.get("005930")
    assert len(fetcher.calls) == 2
    assert not (tmp_path / "prices").exists()


def test_corrupt_cache_is_refetched(tmp_path):
    fetcher = FakeFetcher()
    store = _store(fetcher, tmp_path)
    store.get("005930")
    (tmp_path / "prices" / "2026-11-06" / "005930.csv").write_text("garbage\x00", encoding="utf-8")
    assert not store.get("005930").empty
    assert len(fetcher.calls) == 2


def test_retry_then_success(tmp_path):
    fetcher = FakeFetcher(failures=1)
    assert not _store(fetcher, tmp_path).get("005930").empty
    assert len(fetcher.calls) == 2


def test_gives_up_after_retries(tmp_path):
    fetcher = FakeFetcher(failures=5)
    with pytest.raises(PriceFetchError, match="일시 오류"):
        _store(fetcher, tmp_path).get("005930")
    assert len(fetcher.calls) == 2  # 처음 1번 + 재시도 1번


@pytest.mark.parametrize("code", ["../etc/passwd", "5930", "ABC", "00593O!", ""])
def test_rejects_unsafe_codes_without_fetching(tmp_path, code):
    fetcher = FakeFetcher()
    with pytest.raises(PriceFetchError, match="형식"):
        _store(fetcher, tmp_path).get(code)
    assert fetcher.calls == []


def test_a_cache_fetched_for_a_shorter_lookback_is_fetched_again(tmp_path):
    # 조회 구간이 늘면(장기 추세, #93) 짧게 받아 둔 캐시를 그대로 쓰지 않는다. 상장한 지 얼마 안 된 종목처럼
    # 같은 구간으로 받아도 짧은 캐시는 다시 받지 않는다
    fetcher = FakeFetcher()
    PriceStore(fetcher, AS_OF, 100, tmp_path, today=TODAY, retry_wait=0).get("005930")
    PriceStore(fetcher, AS_OF, 100, tmp_path, today=TODAY, retry_wait=0).get("005930")
    assert len(fetcher.calls) == 1
    PriceStore(fetcher, AS_OF, 400, tmp_path, today=TODAY, retry_wait=0).get("005930")
    assert len(fetcher.calls) == 2
    PriceStore(fetcher, AS_OF, 100, tmp_path, today=TODAY, retry_wait=0).get("005930")  # 더 길게 받은 캐시는 짧은 구간에도 쓴다
    assert len(fetcher.calls) == 2


def test_an_old_cache_without_its_lookback_is_fetched_again_only_if_it_starts_too_late(tmp_path):
    folder = tmp_path / "prices" / AS_OF.isoformat()
    folder.mkdir(parents=True)
    make_history([100.0] * 60, 10, AS_OF).to_csv(folder / "000010.csv")  # 기록 없는 예전 캐시: 약 3달치
    fetcher = FakeFetcher()
    PriceStore(fetcher, AS_OF, 60, tmp_path, today=TODAY, retry_wait=0).get("000010")
    assert fetcher.calls == []  # 필요한 구간을 덮는다
    PriceStore(fetcher, AS_OF, 400, tmp_path, today=TODAY, retry_wait=0).get("000010")
    assert len(fetcher.calls) == 1  # 1년 넘게 필요한데 3달치뿐이다
