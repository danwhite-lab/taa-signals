import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from haa.data import default_ticker_map, download_latest_yahoo_close, download_yahoo_prices


def test_download_latest_yahoo_close_uses_most_recent_valid_close(monkeypatch):
    history = pd.DataFrame(
        {"Close": [3.68, None, 3.71]},
        index=pd.to_datetime(["2026-09-25 10:00Z", "2026-09-25 11:00Z", "2026-09-25 12:00Z"]),
    )
    fake_yfinance = SimpleNamespace(Ticker=lambda ticker: SimpleNamespace(history=lambda **kwargs: history))
    monkeypatch.setitem(sys.modules, "yfinance", fake_yfinance)

    rate, timestamp = download_latest_yahoo_close("USDILS=X")

    assert rate == 3.71
    assert timestamp == pd.Timestamp("2026-09-25 12:00")


def test_download_latest_yahoo_close_rejects_empty_history(monkeypatch):
    fake_yfinance = SimpleNamespace(Ticker=lambda ticker: SimpleNamespace(history=lambda **kwargs: pd.DataFrame()))
    monkeypatch.setitem(sys.modules, "yfinance", fake_yfinance)

    with pytest.raises(RuntimeError, match="no recent close"):
        download_latest_yahoo_close("USDILS=X")



def test_download_yahoo_prices_names_an_unavailable_ticker(monkeypatch):
    columns = pd.MultiIndex.from_product([["Adj Close"], ["SPY", "TIP", "IEF", "BIL"]])
    raw = pd.DataFrame(
        [[100.0, 90.0, 80.0, float("nan")]],
        columns=columns,
        index=pd.to_datetime(["2026-08-31"]),
    )
    fake_yfinance = SimpleNamespace(download=lambda *args, **kwargs: raw)
    monkeypatch.setitem(sys.modules, "yfinance", fake_yfinance)

    with pytest.raises(RuntimeError, match="BIL"):
        download_yahoo_prices({"SPY": "SPY", "TIP": "TIP", "IEF": "IEF", "BIL": "BIL"})


def test_nikkei_price_index_uses_close_not_adjusted_close_and_data_file_tickers():
    raw = pd.DataFrame({"Adj Close": [100.], "Close": [90.]}, index=pd.to_datetime(["2026-08-31"]))
    from haa.data import _normalise_frame

    assert _normalise_frame(raw, "^N225", price_only=True).iloc[0] == 90.
    assert default_ticker_map(("SOXX", "NIKKEI_225")) == {"SOXX": "SOXX", "NIKKEI_225": "^N225"}


def test_fred_uses_primary_series_and_preserves_missing_observations(monkeypatch):
    from haa import data

    def read(url):
        assert url == "https://fred.stlouisfed.org/graph/fredgraph.csv?id=T5YIE"
        return pd.DataFrame({"observation_date": ["2026-12-17", "2026-12-18"], "T5YIE": [".", "2.13"]})

    monkeypatch.setattr(data, "_read_fred_csv", read)
    series = data.download_fred_series(["T5YIE"])["T5YIE"]
    assert pd.isna(series.loc["2026-12-17"])
    assert series.loc["2026-12-18"] == 2.13


def test_fred_http_error_uses_same_series_from_current_alfred_release(monkeypatch):
    from haa import data
    from urllib.error import HTTPError

    as_of = pd.Timestamp.now(tz="UTC").normalize()
    calls = []

    def read(url):
        calls.append(url)
        if len(calls) == 1:
            raise HTTPError(url, 403, "Forbidden", None, None)
        return pd.DataFrame({
            "observation_date": [(as_of - pd.Timedelta(days=1)).strftime("%Y-%m-%d"), as_of.strftime("%Y-%m-%d")],
            f"T5YIE_{as_of:%Y%m%d}": [".", "2.13"],
        })

    monkeypatch.setattr(data, "_read_fred_csv", read)
    result = data.download_fred_series(["T5YIE"])
    assert calls == ["https://fred.stlouisfed.org/graph/fredgraph.csv?id=T5YIE", "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=T5YIE"]
    assert result["T5YIE"].isna().tolist() == [True, False]
    assert result["T5YIE"].dropna().tolist() == [2.13]


@pytest.mark.parametrize("column", ["OTHER_20030102", "T5YIE_20030102"])
def test_fred_does_not_silently_use_a_different_or_stale_series(monkeypatch, column):
    from haa import data

    def read(url):
        if "alfred" not in url:
            raise TimeoutError("FRED timeout")
        return pd.DataFrame({"observation_date": ["2003-01-02"], column: [2.13]})

    monkeypatch.setattr(data, "_read_fred_csv", read)
    with pytest.raises(RuntimeError, match="FRED download failed for T5YIE.*ALFRED fallback"):
        data.download_fred_series(["T5YIE"])
