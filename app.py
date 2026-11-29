from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).parent / "src"))
from haa.constants import ASSETS, DEFAULT_TAX_RATE, FRED_ASSETS, ISRAEL_SIMPLE_ASSETS, OECD_CLI_DIFFUSION_ASSET, TA125_SMART_MOMENTUM_ASSET
# Comparison logic stays outside the UI so it can enforce a shared period.
from haa.comparison import ModelInput, compare_models
from haa.data import adjusted_assets, combine_replacements, common_monthly_period, date_ranges, default_ticker_map, download_fred_series, download_latest_yahoo_close, download_oecd_cli_diffusion, download_yahoo_prices, download_yahoo_daily_bars, parse_ticker_map, read_uploaded_csv, to_month_end, upload_asset_from_filename
from haa.deep_history import ALL_DEEP_HISTORY_SPECS, DEEP_HISTORY_BENCHMARKS, DEEP_HISTORY_SPECS, deep_history_model_input, deep_history_options, load_deep_history
from haa.backtest_options import result_metrics as backtest_result_metrics, unit_curves
from haa.buy_and_hold_funds import declared_proxy_assets, price_only_yahoo_assets
from haa.portfolio_config import backtest_portfolio_config, deep_history_portfolio_config
from haa.synthetic_history import monthly_blend_input
from haa.portfolio_comparison import compare_portfolios


from haa.engine import run_backtest
from haa.monthly_execution import execution_bounds, observed_execution_date
from haa.daily_engine import daily_performance_metrics
from haa.metrics import annual_returns, performance_metrics, rolling_annualized_returns, worst_rolling_annualized_return
from haa.model_catalog import MODEL_CATALOG, definition_for_label, implementations, resolve, strategies as catalog_strategies, variants
from haa.portfolio import aggregate_holdings_by_currency, convert_currency, execution_security_label, funding_plan, total_weight
from haa.portfolio_signals import monthly_strategy_input, portfolio_signal
from haa.portfolio_backtest import run_portfolio_backtest
# Streamlit reruns app.py after deployment but can retain imported modules from
# the previous revision. Refresh both dispatch layers when their API is stale.
import inspect
import importlib
import haa.portfolio_backtest as portfolio_backtest_module
import haa.mixed_portfolio as mixed_portfolio_module
if (
    "sleeve_rebalance_mode" not in inspect.signature(run_portfolio_backtest).parameters
    or "sleeve_rebalance_mode" not in inspect.signature(mixed_portfolio_module.run_mixed_portfolio).parameters
):
    importlib.reload(mixed_portfolio_module)
    run_portfolio_backtest = importlib.reload(portfolio_backtest_module).run_portfolio_backtest
from haa.signals import daily_signal_heading, execution_assets, first_trading_day_after, latest_actionable_signal, latest_preview_signal, month_to_date_snapshot
from haa.strategies import BAAG4Aggressive, BAAG4AggressiveIsrael, CenturyMomentum, CenturyMomentumIsrael, GEM, GEMIsrael, GGCEMLinkOriginal, GGCEMLinkOriginalIsrael, GrowthInflationConcentrated, GrowthInflationConcentratedIsrael, GrowthInflationDiversified, HAA4, HAA4Israel, HAA4Leveraged2x, HAAClassicLeveragedNoQQQ, HAAClassicNoQQQ, HAASimple, HAASimpleIsrael, HAASimpleLeveraged2x, InflationCompassFast, InflationCompassStandard, InflationCompassSteady, OrthogonalAlpha, TA125SmartMomentum, VAAG4
from haa.tase_data import ISRAEL_DEFAULT_TASE_SUBSTITUTIONS, TASE_ISRAEL_ASSET_IDS, TaseDataError, download_tase_israel_prices, download_tase_security_prices
from haa.validation import ValidationInput, profile_for, research_unavailable_reason, run_deterministic_validation
from haa.supabase_sync import config_from_secrets, list_portfolios as list_cloud_portfolios, save_portfolio as save_cloud_portfolio, delete_portfolio as delete_cloud_portfolio, clear_default as clear_cloud_default, verified_session, load_workspace, save_workspace
from haa.workspace_sync import snapshot as workspace_snapshot, restore as restore_workspace


def add_test_dates(table, result):
    """Date rows are actual observed coverage, never a requested but unfilled date."""
    observed = result.daily if result.daily is not None and not result.daily.empty else result.monthly
    table.loc["Tested from (first observation)"] = observed.index.min().strftime("%Y-%m-%d")
    table.loc["Tested through (last observation)"] = observed.index.max().strftime("%Y-%m-%d")


MODEL_OPTIONS = {item.label: item.model_class for item in MODEL_CATALOG}
BACKTEST_MODEL_OPTIONS = {label: model_class for label, model_class in MODEL_OPTIONS.items() if getattr(model_class, "backtest_available", True)}
MODEL_RULES = {
    "Momentum-Correlation Triplet": """**Momentum-Correlation Triplet:** At each completed month-end, calculate equal-weighted 3-, 6- and 12-month simple returns for BWX, EEM, EWJ, GLDM, IEF, PDBC, QQQ, RWX, SCZ, SPY, TIP, TLT, VGK and VNQ, and for the BIL cash hurdle. Retain candidates whose composite momentum is strictly greater than BIL's and take the highest-ranked five. Equal momentum scores retain the listed universe order; BIL is not a ranked candidate.

From those five, evaluate every three-asset combination using the most recent 252 daily simple-return observations on dates common to all three assets, through the signal date. Choose the triplet with the lowest mean of its three pairwise Pearson correlations and hold each member at one-third weight. Equal correlation scores retain combination order from the momentum ranking. Do not forward-fill returns across trading calendars. If no triplet has 252 common observations, use the top three momentum qualifiers. If fewer than three assets qualify, give each one-third and put the unfilled slots in BIL; with no qualifiers, hold 100% BIL.

Decisions are monthly despite the daily correlation inputs, and execute at the next available trading-session close. Fees and optional realized-gain tax use the shared engine. This documents the implemented rule, not an independently verified reproduction of published performance.""",
    "Buy and Hold S&P 500 x3 Israel": """**Buy and Hold S&P 500 x3 Israel:** Hold Ayalon Extreme S&P 500 x3 mutual fund 5117759 continuously in ILS. Currency-hedged: dollar/shekel exposure is hedged, giving the S&P 500's own moves x3 largely without USD/ILS moves. No timing, rotation or cash rule. Actual Maya redemption-price history only, starting where the public endpoint returns observations within the existing five-year request window; no proxy, pre-fund extension or forward fill. Management fees of 1.85% and trustee fees of 0.04% are embedded in redemption prices and are not deducted again. 3x leverage cuts both ways: held continuously through all falls, it can lose most or all of its value. The purchase addition (about 0.4% as of October 2026) is not embedded in prices and is not modeled; real results with repeated purchases would be modestly worse than shown.""",
    "Buy and Hold DAX x3 Monthly Israel": """**Buy and Hold DAX x3 Monthly Israel:** Hold KSM DAX x3 Monthly ETF 1146984 continuously in ILS, unhedged with EUR exposure from the underlying. Leverage resets monthly. No timing, rotation or cash rule. Actual TASE fund history only, starting where the public endpoint returns observations within the existing five-year request window; no DAX-index or other proxy, pre-fund extension or forward fill. Management fees of 2.75% and trustee fees of 0.03% are embedded in prices and are not deducted again. Exchange-traded: no purchase addition; only ordinary broker commission applies. 3x leveraged fund with a monthly leverage reset, held continuously through all falls: it can lose most or all of its value.""",
    "Buy and Hold TA-125 x3 Israel": """**Buy and Hold TA-125 x3 Israel:** Hold Ayalon Extreme TA-125 x3 fund 5117684 continuously in ILS. No timing, rotation or cash rule. Uses actual local Maya redemption-price history only, starting where the public endpoint returns observations; no proxy, pre-fund splice or forward fill. Fund management expenses are embedded in prices and are not deducted again. 3x leverage cuts both ways: continuous holding through falls can lose most or all of its value. As of October 2026, the purchase entry fee is about 0.4% per purchase, is not embedded in the price series and is not modeled; real results with repeated purchases would be modestly worse than shown.""",
    "Buy and Hold Nasdaq-100 x3 Monthly Israel": """**Buy and Hold Nasdaq-100 x3 Monthly Israel:** Hold MTF Nasdaq-100 x3 Monthly ETF 1187079 continuously in ILS, with USD exposure from the underlying. Leverage resets monthly. No timing, rotation or cash rule. Uses actual local TASE fund history only, starting where the public endpoint returns observations; no QQQ/TQQQ proxy, pre-fund splice or forward fill. Fund management expenses are embedded in prices and are not deducted again. 3x leverage cuts both ways: continuous holding through falls can lose most or all of its value.""",
    "Chimeric Asset Allocation Full Retreat": """**Experimental Chimeric Asset Allocation — Full Retreat.** Uses the same universe, nine-signal correlation-adjusted ranking, ERX energy, warm-up and actual ETF prices as Standard.

**Only allocation-rule difference:** when TIP's equal-weight 1/3/6/12-month momentum is strictly negative, hold 100% of whichever has stronger momentum: IEF or SGOV. A defensive tie selects IEF. Zero TIP momentum remains normal mode. Otherwise retain the Standard top-four 25% slots subject to positive own momentum, replacing unfilled slots with the defensive winner.

Monthly decisions execute at the next available session close using the existing fees and optional realized-gain tax logic. This is an ablation, not the creator's Standard partial-retreat rule. No synthetic prehistory or claim of matching published performance; compare both variants over the same available dates.

The Standard Rules page documents the shared scoring formulas and conventions.""",
    "Chimeric Asset Allocation": """**Experimental monthly Chimeric Asset Allocation.** Rank UPRO, TQQQ, EURL, EDC, TNA, PDBC, ERX, UGL, EDV and TMF using nine signals: total return and log-return path efficiency over 63/126/252 trading days, and price versus 3/6/12-month simple averages including the current monthly close. Divide each signal by one plus its 252-session daily-simple-return correlation to the equal-weight ten-asset universe (including itself), percentile-rank each signal with average ties, then average the nine ranks.

Take the top four at 25% each, retaining a slot only if its own equal-weight 1/3/6/12-month momentum is strictly positive. When TIP momentum is negative, retain only the best-ranked equity and diversifiers in the overall top three, still subject to positive own momentum. Replace rejected slots with whichever of IEF/SGOV has stronger 13612 momentum in either regime; do not refill from lower ranks.

**Conventions:** ERX rather than DIG; alphabetical final-score ties; IEF wins a defensive tie; zero TIP momentum is normal mode. Undefined correlation or zero path length rejects the signal. Actual adjusted ETF history only, with 12 completed prior monthly observations and 252 daily returns. Monthly decisions execute at the next session close through existing fees/tax logic. No synthetic prehistory or claim of reproducing published performance.

Source: [creator's published replication note](https://www.reddit.com/r/LETFs/comments/1w6rva4/chimeric_asset_allocation_drink_the_koolaid/).""",
    "A-RVol Shifter V3 Cash-Only": """**Daily three-state Cash-Only interpretation.** TQQQ → QLD when RVol >18%, VR >1.25, or SPY is below SMA(200)−3%. QLD → BIL when RVol >36%, VR >1.40, SPY is below SMA−3%, or the HYG/LQD ratio falls more than 4% in 20 sessions. Otherwise QLD → BIL on a close-based 40-session QQQ low with RVol ≥20%; QLD → TQQQ when RVol <14%, VR <0.90 and SPY is above SMA+3%. Ordinary BIL → QLD requires RVol <25%, VR <1.10 and SPY above SMA−1.5%. After a Donchian exit, QQQ recovery ≥3% from its trailing five-session closing low or a 20-session timeout replaces the ordinary re-entry gate.

**Explicit conventions:** RVol is 15-session log-return sample standard deviation × √252. VR divides that RVol by its trailing 252-session mean, including the current session. All indicators use adjusted closes; rolling lows include the current close. Start in BIL after full warm-up and actual ETF availability. One state transition per signal; ordinary exits take priority over Donchian. A signal executes at the next session **open**, using adjusted opening prices from the same source as adjusted closes. The old holding earns the overnight move; the new holding earns the open-to-close move. No synthetic ETF prehistory or closing-price fallback for missing opens. Fees apply to each buy and sell; tax uses the existing realized-gain/loss-carryforward logic without final liquidation. This is not a verified reproduction of published performance.

Sources: [creator V3 post](https://www.reddit.com/r/TQQQ/comments/1se30ow/update_2_arvol_v3_adding_credit_spreads_and/) and [original post/code](https://www.reddit.com/r/TQQQ/comments/1rpzweg/stop_blindly_holding_3x_the_rvol_shifter_for_the/).""",
    "Century Momentum Israel": """**Century Momentum Israel:** At each completed month-end, compare MTF Tracking S&P 500 Momentum (4D) (5140850) with its 10-month simple moving average, calculated from the ten completed TASE month-end closes including the current signal close. If it is strictly above the average, hold 100% MTF Tracking S&P 500 Momentum (4D) (5140850); if it is equal to or below the average, hold 100% iShares $ Treasury Bond 7–10yr UCITS (1159268). The decision takes effect from the following available TASE trading day. This ILS execution variant uses actual TASE fund histories only; it does not synthesize a longer history.""",
    "Century Momentum": """**Century Momentum:** At each completed month-end, compare SPMO's close with its 10-month simple moving average, calculated from the ten completed month-end closes including the current signal close. If SPMO is strictly above the average, hold 100% SPMO; if it is equal to or below the average, hold 100% IEF. The decision takes effect from the following available trading day. The backtest deliberately starts with SPMO's actual ETF history; it does not splice in the non-investable academic Fama-French momentum-decile history.""",
    "Growth-Inflation Concentrated Israel": """**Growth-Inflation Concentrated Israel:** Uses the original strategy's completed U.S. daily signals—SPY versus its 200-day SMA for growth and the inflation-positive/negative sector ratio versus its 200-day SMA for inflation—but executes each selected regime through TASE-listed instruments in ILS: reflation → KSM ETF S&P Energy (1145903); goldilocks → iShares S&P 500 IT UCITS (1159193); stagflation → MTF סל S&P Health Care (4D) (1150390); deflation → MTF S&P Consumer Staples (1150366). Decisions are made at month-end and take effect on the following available TASE trading day.""",
    "Orthogonal Alpha (BTAL/QLD)": """**Orthogonal Alpha (BTAL/QLD):** Thomas Carlson's monthly core-satellite allocation holds a permanent 25% QLD and 25% BTAL core. The remaining 50% satellite compares BTAL and BIL using equal-weighted 1-, 3-, 6-, and 12-month returns. If BTAL's blended momentum is strictly greater than BIL's, the satellite holds BTAL (25% QLD / 75% BTAL); otherwise, including a tie, it holds QLD (75% QLD / 25% BTAL). The month-end decision takes effect from the next trading day.""",
    "VAA-G4 (T1/B1)": """**VAA-G4 (T1/B1):** At each completed month-end, calculate 13612W for SPY, EFA, EEM, AGG, LQD, IEF, and SHY: `(12×R1 + 4×R3 + 2×R6 + R12) / 4`. If any offensive asset (SPY, EFA, EEM, AGG) has non-positive momentum, VAA holds 100% of the best defensive asset (LQD, IEF, SHY). Otherwise it holds 100% of the highest-momentum offensive asset. It is deliberately aggressive: `B=1` means one weak offensive asset activates full defense.""",
    "BAA-G4 (Aggressive)": """**BAA-G4 (Aggressive):** At each completed month-end, calculate 13612W canary momentum for SPY, VEA, VWO, and BND: `(12×R1 + 4×R3 + 2×R6 + R12) / 4`. If every canary is strictly positive, hold 100% of the highest-ranked asset from QQQ, VWO, VEA, and BND. If any canary is zero or negative, rank TIP, DBC, BIL, IEF, TLT, LQD, and BND; select the top three equally, then replace each selected asset whose 13-month SMA relative momentum is below BIL's with BIL. Relative momentum is current price divided by the average of the current and prior twelve completed month-ends, minus one. The decision takes effect on the following available trading day. DBC is the published commodity ETF; PDBC is not substituted.""",
    "BAA-G4 (Aggressive) Israel": """**BAA-G4 (Aggressive) Israel:** Uses the unchanged published BAA-G4 USD signals and displays the selected holdings through TASE-listed ILS proxies: QQQ→1186063, VWO→1159169, VEA→VXUS proxy 5142476, BND→BNDW proxy 1159102, TIP→1159060, DBC→GLDM 1147875, BIL→Keren Kaspit 5136866, IEF/TLT→IEF 1159268, and LQD→1159185. SPY remains the published signal-only canary. Its backtest uses U.S. proxy returns—VXUS, BNDW, and GLDM—rather than TASE fund returns, ILS currency performance, or Israeli-fund costs.""",
    "GEM": """**GEM (Global Equities Momentum):** At each completed month-end, calculate 12-month returns for SPY, VEU, AGG, and BIL. If SPY's return is strictly greater than BIL's, hold 100% SPY when SPY's return is at least VEU's; otherwise hold 100% VEU. If SPY is at or below BIL, hold 100% AGG. The decision takes effect on the following available trading day.""",
    "GEM Israel": """**GEM Israel:** Uses the unchanged published GEM USD signals and displays holdings through CSPX (1159250), the ACWX proxy (5142476), and the BNDW proxy (1159102). BIL remains a signal-only asset. Its backtest uses U.S. ACWX and BNDW returns, not TASE fund, ILS-currency, or Israeli-fund-cost performance.""",
    "GGCEM Link Original": """**GGCEM Link Original:** At each completed month-end, use the prior month's OECD Composite Leading Indicator diffusion: strictly more than half of available individual-country CLIs rising is risk-on; 50% or below is risk-off. In risk-on, hold the higher 12-month-return asset of SPY and VEU. In risk-off, hold the higher 12-month-return asset of IEF and BIL. If OECD data is unavailable, the disclosed failsafe uses SPY's 12-month return versus BIL to set the regime. The decision takes effect on the next available trading day.""",
    "GGCEM Link Original Israel": """**GGCEM Link Original Israel:** Uses the unchanged GGCEM USD regime and momentum signals while displaying SPY through CSPX (1159250), VEU through ACWX (5142476), IEF through 1159268, and BIL through Keren Kaspit (5136866). Its backtest uses U.S. return proxies, not TASE fund, ILS-currency, or Israeli-fund-cost performance.""",
    "Growth-Inflation Concentrated": """**Growth-Inflation Concentrated:** At each completed month-end, growth is high when SPY is above its 200-day SMA. Inflation is high when the equal-weighted XLE/XLB/XLI/XLF basket divided by the equal-weighted XLU/XLV/XLP/XLY basket is above its 200-day SMA. The four fixed allocations are: high growth/high inflation → XLE; high growth/low inflation → XLK; low growth/high inflation → XLV; low growth/low inflation → XLP. Inflation Compass is the later successor: it keeps this quadrant idea but makes five-year breakeven inflation its primary signal and uses sector relative strength as confirmation.""",
    "Growth-Inflation Diversified": """**Growth-Inflation Diversified:** Uses the same SPY and sector-ratio 200-day signals as the Concentrated variant, but holds fixed 50/50 pairs: high growth/high inflation → XLE/XLI; high growth/low inflation → XLK/XLY; low growth/high inflation → XLE/XLB; low growth/low inflation → XLV/XLP. The pairs are fixed; no sectors are dynamically ranked. Inflation Compass is the later successor: it keeps this quadrant idea but makes five-year breakeven inflation its primary signal and uses sector relative strength as confirmation.""",
    "TA-125 Smart Momentum": """**TA-125 Smart Momentum:** An Israeli equity momentum strategy implemented through Migdal MTF TA-125 Smart Momentum (fund 5134713). The underlying TA-125 Smart Momentum index dynamically adjusts TA-125 stock weights according to momentum and trend strength, including the relationship between 50-day and 200-day moving averages. The fund is held continuously rather than tactically traded, so selection and reweighting happen inside the index without investor-level trading on each rebalance.""",
    "Buy and Hold SPY": """**Buy and Hold SPY:** Holds the SPDR S&P 500 ETF Trust continuously. There is no timing, rotation, or cash rule; the backtest uses only actual SPY ETF history available from Yahoo Finance.""",
    "Buy and Hold SPY Israel": """**Buy and Hold SPY Israel:** Holds CSPX, TASE security 1159250, continuously. Backtests use the available local security history in ILS, including currency exposure. There is no timing or rotation rule.""",
    "Buy and Hold ACWI": """**Buy and Hold ACWI:** Holds iShares MSCI ACWI ETF continuously. There is no timing, rotation, or cash rule; the backtest uses only actual ACWI ETF history available from Yahoo Finance.""",
    "Buy and Hold Global Israel": """**Buy and Hold Global Israel:** Holds FTSE All-World, TASE security 1209220, continuously. Backtests use available local security history in ILS, including currency exposure. There is no timing or rotation rule.""",
    "Buy and Hold QQQ": """**Buy and Hold QQQ:** Holds QQQ continuously using actual ETF history from Yahoo Finance. There is no timing, rotation, or cash rule; no pre-ETF history is spliced in.""",
    "Buy and Hold QQQ Israel": """**Buy and Hold QQQ Israel:** Holds Nasdaq-100 through TASE security 1186063 continuously. Backtests use available local security history in ILS, including currency exposure, rather than QQQ proxy history.""",
    "Buy and Hold Gold Israel": """**Buy and Hold Gold Israel:** Hold 100% gold security 1147875 continuously in ILS. No timing, rotation or cash signal. Uses actual TASE fund prices only; no GLD/GLDM, futures, or pre-fund history is spliced in. Fund expenses are embedded in its prices, not deducted twice. Any uploaded replacement is unverified and explicitly flagged.""",
    "Buy and Hold Gold GLD": """**Buy and Hold Gold GLD:** Hold 100% GLD continuously in USD using its actual ETF history from Yahoo Finance. No timing, rotation or cash rule. No futures, pre-ETF history or TASE prices are spliced in, and expenses embedded in fund prices are not deducted again.""",
    "Buy and Hold IEF": """**Buy and Hold IEF:** Hold 100% IEF continuously in USD using its actual ETF history from Yahoo Finance. No timing, rotation or cash signal. No pre-ETF index proxy or TASE fund history is spliced in, and expenses embedded in fund prices are not deducted again. Replacements are explicitly flagged.""",
    "Buy and Hold Harel Government Bonds Israel": """**Buy and Hold Harel Government Bonds Israel:** Hold 100% Harel government-bond fund 5131792 continuously in ILS, using actual Maya redemption prices. No timing or rotation rule, index 602 proxy, pre-fund extension or extra 0.12% fee deduction. Any uploaded replacement is unverified and explicitly flagged.""",
    "HAA-Simple": """**HAA-Simple:** At each month-end, calculate equal-weighted 13612U momentum for SPY and TIP. If both are strictly positive, hold 100% SPY. Otherwise, compare IEF and BIL 13612U momentum and hold 100% of the higher-momentum asset. The decision earns the following month's return only.""",
    "HAA 4": """**HAA 4:** TIP is the sole canary. If TIP's equal-weighted 13612U momentum is zero or negative, hold 100% of the higher-momentum asset from IEF and BIL. If TIP is strictly positive, rank SPY, VEA, VNQ, and IEF by 13612U and select the top two at 50% each. Then replace each selected asset whose own momentum is zero or negative with the higher-momentum IEF/BIL defensive asset. This can produce a mixed offensive/defensive allocation. IEF is eligible in both universes.""",
    "HAA 4 Israel": """**HAA 4 Israel:** Uses the published HAA-4 USD signal logic: TIP is the canary; SPY, VEA, VNQ, and IEF are ranked by 13612U; and IEF/BIL provide defensive replacement. Holdings map to CSPX (1159250), IBI MSCI AC World ex USA (5142476), IBI DJ US Real Estate (5131834), IEF (1159268), and Keren Kaspit (5136866). Its backtest uses VXUS as the U.S. return proxy for the ex-US execution fund, so it is not actual TASE or ILS performance.""",
    "HAA 4 Leveraged 2x": """**HAA 4 Leveraged 2x:** HAA-4's TIP gate, Top-2 ranking, and sleeve-level defensive replacement all use unleveraged TIP, SPY, VEA, VNQ, IEF, and BIL momentum. Only after that decision are holdings mapped: SPY→SSO, VEA→EFO, VNQ→URE, IEF→UST, and BIL→BIL. If TIP is zero or negative, the defensive winner is held at 100%; otherwise each selected non-positive sleeve is replaced by that defensive winner. EFO and URE are practical execution proxies, not exact tracker matches for VEA and VNQ.

**Risk:** high-drawdown leveraged satellite, not a core holding. These ETFs target 2× daily returns, so results over a month or longer can materially differ from 2× the underlying return.""",
    "Inflation Compass Steady (80-day)": """**Inflation Compass Steady (80-day):** On the final NYSE trading day of each month, growth is on when SPY is above its 200-day SMA. Inflation is on when the prior trading day's T5YIE is above 2% and either exceeds its value 80 valid trading observations earlier or the 80-day linear-regression slope of the published inflation-sector indicator is positive. The indicator compounds daily rebalanced positive-basket returns (50% XLE; one-sixth each XLI/XLF/XLB) divided by daily rebalanced negative-basket returns (one-third each XLU/XLV/XLP). Holdings are XLE, XLK, XLU, or 50/50 XLP/IEF by the resulting regime. No CPI fallback is used, so the model begins in 2003.

**Risk:** concentrated sector allocation. T5YIE is market-implied and may be distorted in stressed markets; signals are informational only.""",
    "Inflation Compass Standard": """**Inflation Compass Standard:** The published 60-trading-day version of Inflation Compass. On the final NYSE trading day of each month, growth is on when SPY is above its 200-day SMA. Inflation is on when the prior trading day's T5YIE is above 2% and either exceeds its value 60 valid trading observations earlier or the 60-day linear-regression slope of the published inflation-sector indicator is positive. The indicator compounds daily rebalanced positive-basket returns (50% XLE; one-sixth each XLI/XLF/XLB) divided by daily rebalanced negative-basket returns (one-third each XLU/XLV/XLP). Holdings are XLE, XLK, XLU, or 50/50 XLP/IEF by the resulting regime. No CPI fallback is used, so the model begins in 2003.

**Risk:** concentrated sector allocation. T5YIE is market-implied and may be distorted in stressed markets; signals are informational only.""",
    "Inflation Compass Fast (40-day)": """**Inflation Compass Fast (40-day):** A faster 40-trading-day version of Inflation Compass. On the final NYSE trading day of each month, growth is on when SPY is above its 200-day SMA. Inflation is on when the prior trading day's T5YIE is above 2% and either exceeds its value 40 valid trading observations earlier or the 40-day linear-regression slope of the published inflation-sector indicator is positive. The indicator compounds daily rebalanced positive-basket returns (50% XLE; one-sixth each XLI/XLF/XLB) divided by daily rebalanced negative-basket returns (one-third each XLU/XLV/XLP). Holdings are XLE, XLK, XLU, or 50/50 XLP/IEF by the resulting regime. No CPI fallback is used, so the model begins in 2003.

**Risk:** shorter confirmation windows can enter and exit inflationary regimes earlier, but can also increase whipsaw and trading activity.""",
    "HAA-Simple Leveraged 2x (SSO)": """**HAA-Simple Leveraged 2x (SSO):** Calculate equal-weighted 13612U using unleveraged SPY and TIP. If both are strictly positive, hold 100% SSO. Otherwise, compare IEF and BIL momentum and hold the higher-momentum defensive asset. SSO momentum never controls the gate; IEF and BIL remain unleveraged.

**Risk:** high-drawdown satellite, not a core holding. A monthly signal cannot prevent losses from a fast intramonth crash.""",
    "HAA-Simple Israel": """**HAA-Simple Israel:** TIP is a U.S. signal-only canary. Use equal-weighted 13612U momentum for TIP, TASE-listed CSPX (1159250), iShares $ Treasury Bond 7–10yr UCITS (1159268), and Ayalon Kaspit (5136866). If TIP and CSPX are strictly positive, hold 100% CSPX. Otherwise compare 1159268 and Ayalon Kaspit and hold the higher-momentum asset; an exact tie selects 1159268. All instruments require real 12-month history. This ILS local-investability variant includes USD/ILS exposure; MAKAM 800 is not a holding series.""",
    "HAA Classic (No QQQ)": """**HAA Classic (No QQQ):** TIP is the sole canary. If TIP's equal-weighted 13612U momentum is strictly positive, rank IEF, SPY, IWM, PDBC, TLT, VEA, VNQ, and VWO by 13612U and hold the top four at 25% each. If TIP is zero or negative, compare IEF and BIL momentum and hold the higher-momentum asset. QQQ is intentionally excluded; no leverage is used.""",
    "HAA Classic Leveraged 2x (No QQQ)": """**HAA Classic Leveraged 2x (No QQQ):** TIP is the sole canary and all momentum scores use unleveraged ETFs. If TIP's equal-weighted 13612U momentum is strictly positive, rank IEF, SPY, IWM, PDBC, TLT, VEA, VNQ, and VWO, select the top four, and allocate 25% to each mapped holding: IEF→UST, SPY→SSO, IWM→UWM, PDBC→PDBC, TLT→UBT, VEA→EFO, VNQ→URE, and VWO→EET. If TIP is zero or negative, compare 1× IEF and BIL momentum; hold UST if IEF wins or BIL otherwise. QQQ is excluded.

**Risk:** high-drawdown leveraged satellite, not a core holding. A monthly signal cannot prevent losses from a fast intramonth crash.""",
}
ALL_MODEL_ASSETS = tuple(dict.fromkeys(asset for model_class in MODEL_OPTIONS.values() for asset in getattr(model_class, "data_assets", ASSETS)))
for _definition in MODEL_CATALOG:
    if _definition.label not in MODEL_RULES and _definition.description:
        MODEL_RULES[_definition.label] = _definition.description
    if _definition.strategy == "Gold Cross-Asset":
        MODEL_RULES[_definition.label] = _definition.description
    if getattr(_definition.model_class, "signal_calendar", None) == "XNYS":
        MODEL_RULES[_definition.label] = (
            MODEL_RULES["A-RVol Shifter V3 Cash-Only"] + "\n\n"
            + _definition.model_class.risk_warning
            + "\n\nSignals use original adjusted US prices. Execution uses actual TASE ILS funds, with US and TASE calendars validated separately. Cash is Ayalon 5117700; top state is monthly-reset MTF 1187079. "
            + "US holidays carry the existing state without another observation; multiple US signals before a TASE reopening execute only the latest eligible state. "
            + "The first eligible TASE session is modeled at its closing/NAV price. No prices are forward-filled. "
            + "[Implementation and reference differences](https://github.com/danwhite-lab/taa-signals/blob/main/docs/arvol-us-signals-tase.md)."
        )
MODEL_RULES["A-RVol Shifter V3 Cash-Only Israel"] = """**A-RVol Shifter V3 Cash-Only Israel:** Uses the V3 state-machine thresholds on actual TASE ILS inputs: Nasdaq 1149038, S&P 500 1144385, corporate bonds 1159185, high yield 1159078. TQQQ state holds MTF monthly-reset x3 1187079. QLD state enters 50% 1187079 / 50% 1149038, allows drift, and restores 50/50 on the first session of each new year. Cash holds Ayalon 5117700 (shekels). State changes and annual resets trade at next-session closing/NAV prices. This is a local adaptation, not a replication of US daily-reset TQQQ/QLD. Actual available fund history only; fund expenses are embedded in NAV, not deducted twice. Investor-level fees and realized-sale taxes apply separately. No assumed 1.8-point drift or 0.06% cost is hardcoded."""
TASE_ASSETS = tuple(TASE_ISRAEL_ASSET_IDS)
YAHOO_ASSETS = tuple(asset for asset in ALL_MODEL_ASSETS if asset not in (*TASE_ASSETS, *FRED_ASSETS, OECD_CLI_DIFFUSION_ASSET))

st.set_page_config(
    page_title="TAA Signals",
    page_icon="static/taa-signals-icon-512.png",
    layout="wide",
    initial_sidebar_state="collapsed",
)


google_auth_component = components.declare_component(
    'taa_google_auth', path=str(Path(__file__).parent / 'src' / 'haa' / 'auth_component')
)


def clear_sign_in():
    logout_version = st.session_state.get('auth_logout_version', 0) + 1
    st.session_state.clear()
    st.session_state['auth_logout_version'] = logout_version
    st.session_state['auth_logout_pending'] = True
    st.rerun()


def require_google_sign_in() -> tuple[str, str]:
    # Publishable credentials identify the project; RLS provides authorization.
    config = config_from_secrets(st.secrets) or (
        'https://bngyhvwxqvjudxnprzxy.supabase.co',
        'sb_publishable_6b_6PunYcE-tjnipK4ZqgA_FG99ss_f',
    )
    result = google_auth_component(
        url=config[0], publishable_key=config[1], key='taa-auth',
        logout_version=st.session_state.get('auth_logout_version', 0),
        logout_pending=bool(st.session_state.get('auth_logout_pending')),
        default=None,
    )
    tokens = result.get('session') if isinstance(result, dict) else None
    if st.session_state.get('auth_logout_pending'):
        if tokens:
            st.stop()
        st.session_state.pop('auth_logout_pending', None)
    if not tokens:
        st.stop()
    if st.session_state.get('verified_auth_token') != tokens.get('access_token'):
        try:
            session = verified_session(*config, tokens)
        except Exception:
            st.error('Your sign-in session could not be verified. Please sign in again.')
            if st.button('Reset sign-in'):
                clear_sign_in()
            st.stop()
        previous = st.session_state.get('supabase_session')
        if previous and previous['user_id'] != session['user_id']:
            for state_key in list(st.session_state):
                if state_key != 'auth_logout_version':
                    del st.session_state[state_key]
        st.session_state['supabase_session'] = session
        st.session_state['verified_auth_token'] = tokens['access_token']
    return config
components.html(
    """
    <script>
    const head = window.parent.document.head;
    const add = (selector, tag, attributes) => {
      let element = head.querySelector(selector);
      if (!element) {
        element = window.parent.document.createElement(tag);
        head.appendChild(element);
      }
      Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
    };
    add('link[rel="apple-touch-icon"]', 'link', {
      rel: 'apple-touch-icon', sizes: '180x180',
      href: '/app/static/apple-touch-icon.png?v=1'
    });
    add('link[rel="manifest"]', 'link', {
      rel: 'manifest', href: '/app/static/manifest.json?v=1'
    });
    add('meta[name="apple-mobile-web-app-capable"]', 'meta', {
      name: 'apple-mobile-web-app-capable', content: 'yes'
    });
    add('meta[name="apple-mobile-web-app-status-bar-style"]', 'meta', {
      name: 'apple-mobile-web-app-status-bar-style', content: 'default'
    });
    add('meta[name="apple-mobile-web-app-title"]', 'meta', {
      name: 'apple-mobile-web-app-title', content: 'TAA Signals'
    });
    </script>
    """,
    height=0,
    width=0,
)
st.markdown("""
<style>
.block-container { max-width: 1440px; padding-top: 0.8rem !important; }
.st-key-primary-navigation {
  margin: 2.65rem 0 1.2rem;
  padding: 0.35rem 0.45rem;
  border: 1px solid rgba(49, 51, 63, 0.14);
  border-radius: 0.65rem;
  background: rgba(250, 250, 252, 0.72);
}
.st-key-primary-navigation [data-testid="stRadio"] > div { gap: 0.25rem; }
.st-key-primary-navigation label { margin: 0; padding: 0.35rem 0.7rem; border-radius: 0.4rem; }
.st-key-signals-model-selector,
.st-key-backtest-model-selector,
.st-key-rules-model-selector,
.st-key-backtest-configuration {
  margin: 0.25rem 0 1rem;
  padding: 0.9rem 1rem;
  border: 1px solid rgba(49, 51, 63, 0.12);
  border-radius: 0.65rem;
  background: rgba(250, 250, 252, 0.58);
}
.st-key-portfolio-investment-settings {
  max-width: 46rem;
  margin: 0.25rem 0 1rem;
}
.st-key-portfolio-sleeve-heading [data-testid="stHorizontalBlock"] {
  align-items: end;
  gap: 0.25rem;
}
.st-key-portfolio-sleeve-heading h3 { margin-bottom: 0; }
.st-key-portfolio-sleeve-heading [data-testid="stButton"] > button {
  min-width: 2rem;
  width: 2rem;
  height: 2rem;
  padding: 0;
  color: rgb(49, 51, 63);
  font-size: 1.25rem;
  font-weight: 650;
  line-height: 1;
}
@media (max-width: 640px) {
  .block-container { padding: 0.6rem 0.75rem 1.5rem !important; }
  .st-key-primary-navigation {
    width: 100%;
    margin-top: 2.4rem;
    padding: 0.25rem;
  }
  .st-key-primary-navigation [data-testid="stRadio"] > div {
    display: flex;
    flex-flow: row wrap;
    width: 100%;
    gap: 0.2rem;
  }
  .st-key-primary-navigation label {
    flex: 1 1 calc(33.33% - 0.2rem);
    min-width: calc(33.33% - 0.2rem);
    justify-content: center;
    padding: 0.38rem 0.2rem;
    font-size: 0.78rem;
    line-height: 1.1;
    white-space: nowrap;
  }
  .st-key-signals-model-selector [data-testid="stHorizontalBlock"],
  [class*="st-key-portfolio_"][class*="-sleeve-row"] [data-testid="stHorizontalBlock"] {
    flex-wrap: wrap;
    gap: 0.35rem;
  }
  .st-key-signals-model-selector [data-testid="stColumn"]:nth-child(-n+2) {
    flex: 1 1 calc(50% - 0.35rem) !important;
    min-width: calc(50% - 0.35rem) !important;
    width: calc(50% - 0.35rem) !important;
  }
  .st-key-signals-model-selector [data-testid="stColumn"]:nth-child(3) {
    flex: 1 1 100% !important;
    min-width: 100% !important;
    width: 100% !important;
  }
  [class*="st-key-portfolio_"][class*="-sleeve-row"] [data-testid="stColumn"]:nth-child(-n+2) {
    flex: 1 1 calc(50% - 0.35rem) !important;
    min-width: calc(50% - 0.35rem) !important;
    width: calc(50% - 0.35rem) !important;
  }
  [class*="st-key-portfolio_"][class*="-sleeve-row"] [data-testid="stColumn"]:nth-child(3) {
    flex: 1 1 calc(60% - 0.35rem) !important;
    min-width: calc(60% - 0.35rem) !important;
    width: calc(60% - 0.35rem) !important;
  }
  [class*="st-key-portfolio_"][class*="-sleeve-row"] [data-testid="stColumn"]:nth-child(4) {
    flex: 1 1 calc(40% - 0.35rem) !important;
    min-width: calc(40% - 0.35rem) !important;
    width: calc(40% - 0.35rem) !important;
  }
  .st-key-portfolio-sleeve-heading [data-testid="stColumn"]:nth-child(1) {
    flex: 0 1 auto !important;
    min-width: 0 !important;
    width: auto !important;
  }
  .st-key-portfolio-sleeve-heading [data-testid="stColumn"]:nth-child(2),
  .st-key-portfolio-sleeve-heading [data-testid="stColumn"]:nth-child(3) {
    flex: 0 0 2rem !important;
    min-width: 2rem !important;
    width: 2rem !important;
  }
  .st-key-portfolio-sleeve-heading [data-testid="stColumn"]:nth-child(4) {
    flex: 1 1 auto !important;
    min-width: 0 !important;
    width: auto !important;
  }
  [data-testid="stDataFrame"] { max-width: 100%; overflow-x: auto; }
  .st-key-user-settings { right: 8.35rem; }
}
</style>
""", unsafe_allow_html=True)

DEFAULT_TICKERS = "\n".join(f"{role}={ticker}" for role, ticker in default_ticker_map(YAHOO_ASSETS).items())
DEFAULT_MODEL = "HAA-Simple"


def seed_model_selection(prefix: str, label: str) -> None:
    definition = definition_for_label(label)
    st.session_state.setdefault(f"{prefix}_strategy", definition.strategy)
    st.session_state.setdefault(f"{prefix}_variant", definition.variant)
    st.session_state.setdefault(f"{prefix}_implementation", definition.implementation)


def model_selector(prefix: str, heading: str | None = None, columns=None, implementation_dropdown: bool = False) -> str:
    if heading:
        st.subheader(heading)
    strategy_key, variant_key, implementation_key = (f"{prefix}_{name}" for name in ("strategy", "variant", "implementation"))
    available_strategies = catalog_strategies()
    if st.session_state.get(strategy_key) not in available_strategies:
        st.session_state[strategy_key] = definition_for_label(DEFAULT_MODEL).strategy
    if columns is None:
        with st.container(key=f"{prefix}-model-selector"):
            selected_strategy = st.selectbox("Strategy", available_strategies, key=strategy_key)
            available_variants = variants(selected_strategy)
            if st.session_state.get(variant_key) not in available_variants:
                st.session_state[variant_key] = available_variants[0]
            if available_variants == (None,):
                selected_variant = None
                st.session_state[variant_key] = None
                st.caption("No variants")
            else:
                selected_variant = st.selectbox("Variant", available_variants, key=variant_key)
            available_implementations = implementations(selected_strategy, selected_variant)
            if st.session_state.get(implementation_key) not in available_implementations:
                st.session_state[implementation_key] = available_implementations[0]
            if implementation_dropdown:
                st.selectbox("Implementation", available_implementations, key=implementation_key)
            else:
                st.segmented_control("Implementation", available_implementations, default=st.session_state[implementation_key], key=implementation_key, selection_mode="single")
    else:
        strategy_column, variant_column, implementation_column = columns
        with strategy_column:
            selected_strategy = st.selectbox("Strategy", available_strategies, key=strategy_key)
        available_variants = variants(selected_strategy)
        if st.session_state.get(variant_key) not in available_variants:
            st.session_state[variant_key] = available_variants[0]
        with variant_column:
            if available_variants == (None,):
                selected_variant = None
                st.session_state[variant_key] = None
                st.caption("No variant")
            else:
                selected_variant = st.selectbox("Variant", available_variants, key=variant_key)
        available_implementations = implementations(selected_strategy, selected_variant)
        if st.session_state.get(implementation_key) not in available_implementations:
            st.session_state[implementation_key] = available_implementations[0]
        with implementation_column:
            if implementation_dropdown:
                st.selectbox("Implementation", available_implementations, key=implementation_key)
            else:
                st.segmented_control("Implementation", available_implementations, default=st.session_state[implementation_key], key=implementation_key, selection_mode="single")
    return resolve(selected_strategy, selected_variant, st.session_state[implementation_key]).label


def render_analysis_chart(figure, **kwargs):
    """Style an existing chart without changing its traces or source values."""
    figure.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        colorway=["#17645f", "#6488a3", "#b58a52", "#7b799c", "#89969b", "#ad6971"],
        margin=dict(l=12, r=12, t=50, b=65),
        title=dict(font=dict(size=16), x=0),
        legend=dict(orientation="h", yanchor="top", y=-0.18, xanchor="left", x=0),
    )
    figure.update_xaxes(showgrid=False)
    figure.update_yaxes(gridcolor="rgba(128,128,128,0.15)", zerolinecolor="rgba(128,128,128,0.15)")
    st.plotly_chart(figure, **kwargs)


def render_deep_history_rolling_returns(monthly_returns: pd.DataFrame, key_prefix: str) -> None:
    """Render comparable rolling CAGRs from Deep History's exact holding returns."""
    available_years = tuple(years for years in (1, 3, 5, 10) if len(monthly_returns) >= years * 12)
    if not available_years:
        return
    with st.expander("Rolling returns", expanded=False):
        default_years = 5 if 5 in available_years else available_years[-1]
        years = st.selectbox(
            "Rolling period",
            available_years,
            index=available_years.index(default_years),
            format_func=lambda value: f"{value}-year rolling CAGR",
            key=f"{key_prefix}_rolling_years",
        )
        rolling = pd.DataFrame({
            column: rolling_annualized_returns(monthly_returns[column], years)
            for column in monthly_returns.columns
        }).dropna(how="all")
        st.caption("Each point is the annualized compounded return for the preceding complete rolling period.")
        st.plotly_chart(px.line(rolling, title=f"{years}-year rolling CAGR"), use_container_width=True)
        st.dataframe(rolling.style.format("{:.2%}"), use_container_width=True)


def append_missing_default_tickers(text: str) -> str:
    """Retain custom sources while migrating saved sessions to new model assets."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    roles = {line.split("=", 1)[0].strip().upper() for line in lines if "=" in line}
    # Older sessions included Yahoo placeholders for Israeli assets.  Those
    # values must not quietly override the dedicated TASE/Maya adapter.
    lines = [line for line in lines if line.split("=", 1)[0].strip().upper() not in TASE_ASSETS]
    defaults = default_ticker_map(YAHOO_ASSETS)
    lines.extend(f"{asset}={defaults[asset]}" for asset in YAHOO_ASSETS if asset not in roles)
    return "\n".join(lines)


def substitution_ticker_map(
    base_tickers: dict[str, str], yahoo_substitutions: dict[str, str]
) -> dict[str, str]:
    """Return a second role-to-ticker map without changing the published run.

    Strategy classes continue to receive their canonical asset-role columns
    (for example ``SPY`` or ``IEF``). The selected-source comparison changes only the
    Yahoo series placed into those columns, so it can run the exact same rules
    beside the unmodified published inputs.
    """
    return {asset: yahoo_substitutions.get(asset, ticker) for asset, ticker in base_tickers.items()}


def portfolio_payload(sleeves: list[dict], total_ils: float, ils_per_usd: float, name: str) -> dict:
    """Return the small, browser-only configuration used by Today."""
    return {
        "version": 1,
        "name": name.strip() or "My portfolio",
        "sleeves": [
            {"id": int(sleeve["id"]), "weight": float(sleeve["weight"]), "model": sleeve["model"]}
            for sleeve in sleeves
        ],
        "total_ils": float(total_ils),
        "ils_per_usd": float(ils_per_usd),
    }


def apply_browser_portfolio(payload: object, *, as_default: bool = False) -> bool:
    """Validate an untrusted browser payload before placing it in session state."""
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return False
    sleeves = payload.get("sleeves")
    if not isinstance(sleeves, list) or not sleeves:
        return False
    cleaned_sleeves = []
    for position, sleeve in enumerate(sleeves, start=1):
        if not isinstance(sleeve, dict) or sleeve.get("model") not in MODEL_OPTIONS:
            return False
        try:
            weight = float(sleeve["weight"])
        except (KeyError, TypeError, ValueError):
            return False
        if not 0 <= weight <= 100:
            return False
        cleaned_sleeves.append({"id": position, "weight": weight, "model": sleeve["model"]})
    try:
        total_ils = max(0.0, float(payload.get("total_ils", 0.0)))
        ils_per_usd = float(payload.get("ils_per_usd", 3.7))
    except (TypeError, ValueError):
        return False
    if ils_per_usd <= 0:
        return False
    # Model selector and weight widgets retain their own session values. Clear
    # them before loading so the saved sleeve choices are not overwritten on
    # the next Streamlit render.
    for key in list(st.session_state):
        if key.startswith("portfolio_") and any(
            token in key for token in ("_strategy", "_variant", "_implementation", "_weight", "_model", "_currency_")
        ):
            del st.session_state[key]
    st.session_state["portfolio_sleeves"] = cleaned_sleeves
    st.session_state["portfolio_next_id"] = len(cleaned_sleeves) + 1
    st.session_state["portfolio_total_ils"] = total_ils
    st.session_state["portfolio_capital_text"] = f"{total_ils:,.2f}".rstrip("0").rstrip(".")
    st.session_state["portfolio_fx_rate"] = ils_per_usd
    st.session_state["portfolio_name"] = str(payload.get("name", "My portfolio"))[:80] or "My portfolio"
    for sleeve in cleaned_sleeves:
        definition = definition_for_label(sleeve["model"])
        prefix = f"portfolio_{sleeve['id']}"
        st.session_state[f"{prefix}_strategy"] = definition.strategy
        st.session_state[f"{prefix}_variant"] = definition.variant
        st.session_state[f"{prefix}_implementation"] = definition.implementation
        st.session_state[f"{prefix}_weight"] = sleeve["weight"]
    if as_default:
        st.session_state["browser_default_portfolio"] = portfolio_payload(cleaned_sleeves, total_ils, ils_per_usd, st.session_state["portfolio_name"])
    return True




def refresh_cloud_portfolios() -> None:
    """Refresh the signed-in user's remote library, preserving local data."""
    config = sync_config
    session = st.session_state.get("supabase_session")
    if config is None or session is None:
        return
    rows = list_cloud_portfolios(*config, session)
    st.session_state["cloud_portfolio_rows"] = rows
    st.session_state["cloud_portfolios_loaded"] = True
    st.session_state["browser_portfolio_library"] = [row['payload'] for row in rows]
    st.session_state["browser_default_portfolio"] = next((row['payload'] for row in rows if row.get('is_default')), None)


def restore_cloud_default() -> None:
    """Make the current user's cloud default available to Today on this device."""
    for row in st.session_state.get("cloud_portfolio_rows", []):
        if row.get("is_default") and apply_browser_portfolio(row.get("payload"), as_default=True):
            st.session_state["browser_portfolio_checked"] = True
            return


sync_config = require_google_sign_in()

# Recover libraries from the previous workspace-only save implementation.
if not st.session_state.get('cloud_library_ready'):
    try:
        remote_legacy = load_workspace(*sync_config, st.session_state['supabase_session'])
        legacy_payload = remote_legacy['payload'] if remote_legacy else {}
        legacy_library = list(legacy_payload.get('browser_portfolio_library', [])) + list(st.session_state.get('browser_portfolio_library', []))
        legacy_default = st.session_state.get('browser_default_portfolio') or legacy_payload.get('browser_default_portfolio')
        refresh_cloud_portfolios()
        known_names = {row['name'].casefold() for row in st.session_state['cloud_portfolio_rows']}
        for old_portfolio in legacy_library:
            old_name = str(old_portfolio.get('name', '')).strip()
            if old_name and old_name.casefold() not in known_names:
                save_cloud_portfolio(*sync_config, st.session_state['supabase_session'], old_portfolio, is_default=bool(legacy_default and legacy_default.get('name') == old_name))
                known_names.add(old_name.casefold())
        refresh_cloud_portfolios()
        st.session_state['cloud_library_ready'] = True
    except Exception:
        st.error('Could not load your saved portfolios. Reload to retry; your account data has not been changed.')
        st.stop()

if not st.session_state.get('workspace_loaded'):
    try:
        remote = load_workspace(*sync_config, st.session_state['supabase_session'])
        saved = restore_workspace(remote['payload']) if remote else {}
        st.session_state.update(saved)
        st.session_state['workspace_shadow'] = saved
        st.session_state['workspace_revision'] = remote['revision'] if remote else 0
        st.session_state['workspace_last_saved'] = remote['payload'] if remote else {}
        st.session_state['workspace_loaded'] = True
        refresh_cloud_portfolios()
    except Exception:
        st.error('Could not load your saved workspace. Reload to retry; your saved data has not been changed.')
        st.stop()

# Restore shadow values before applying defaults after widget cleanup.
for saved_key, saved_value in st.session_state.get('workspace_shadow', {}).items():
    # Explicit assignment detaches saved preferences from Streamlit's widget
    # cleanup when their page is not rendered during this run.
    st.session_state[saved_key] = st.session_state.get(saved_key, saved_value)

for key, value in {
    "model_name": DEFAULT_MODEL,
    "signals_model_name": DEFAULT_MODEL,
    "page": "Today",
    "ticker_text": DEFAULT_TICKERS,
    "initial": 100_000.0,
    "cost_pct": 0.0,
    "tax_enabled": False,
    "tax_rate": DEFAULT_TAX_RATE,
    "compare_initial": 100_000.0,
    "compare_cost_pct": 0.0,
    "compare_tax_enabled": False,
    "compare_tax_rate": DEFAULT_TAX_RATE,
    "uploaded_replacements": {},
    "portfolio_sleeves": [{"id": 1, "weight": 100.0, "model": DEFAULT_MODEL}],
    "portfolio_next_id": 2,
    "portfolio_base_currency": "USD",
    "portfolio_name": "My portfolio",
    "browser_default_portfolio": None,
    "browser_portfolio_library": [],
    "browser_portfolio_checked": False,
    "supabase_session": None,
    "cloud_portfolio_rows": [],
    "cloud_portfolios_loaded": False,
    "backtest_mode": "Single strategy",
    "backtest_sleeves": [{"id": 1, "weight": 100.0, "model": DEFAULT_MODEL}],
    "backtest_next_id": 2,
    "deep_proxy_sleeves": [{"id": 1, "weight": 100.0, "model": "century_momentum"}],
    "deep_proxy_next_id": 2,
    "research_model_name": DEFAULT_MODEL,
}.items():
    st.session_state.setdefault(key, value)

def persist_workspace():
    payload = {**workspace_snapshot(st.session_state.get('workspace_shadow', {})), **workspace_snapshot(st.session_state)}
    st.session_state['workspace_shadow'] = restore_workspace(payload)
    if payload == st.session_state.get('workspace_last_saved'):
        return
    if st.session_state.get('workspace_conflict'):
        if st.session_state.get('page') != 'Rebalance Holdings':
            st.warning('This workspace changed on another device. Reload this page to load those changes before editing further.')
        return
    try:
        revision = save_workspace(*sync_config, st.session_state['supabase_session'], payload, st.session_state['workspace_revision'])
        if revision is None:
            if st.session_state.get('page') == 'Rebalance Holdings':
                # Only acknowledge a concurrent save automatically when the
                # entire saved payload is identical. Never overwrite a newer
                # book just to suppress a revision-conflict notice.
                remote = load_workspace(*sync_config, st.session_state['supabase_session'])
                if remote and remote['payload'] == payload:
                    st.session_state['workspace_revision'] = remote['revision']
                    st.session_state['workspace_last_saved'] = payload
                    st.session_state.pop('rebalance_sync_unavailable', None)
                    return
            st.session_state['workspace_conflict'] = True
            if st.session_state.get('page') != 'Rebalance Holdings':
                st.warning('This workspace changed on another device. Reload this page to load those changes before editing further.')
        else:
            st.session_state['workspace_revision'] = revision
            st.session_state['workspace_last_saved'] = payload
            if st.session_state.get('page') == 'Rebalance Holdings':
                st.session_state.pop('rebalance_sync_unavailable', None)
    except Exception:
        if st.session_state.get('page') == 'Rebalance Holdings':
            st.session_state['rebalance_sync_unavailable'] = True
        else:
            st.warning('Sync is temporarily unavailable. Keep this page open; saving will retry automatically.')


@st.fragment(run_every='5s')
def autosave_workspace():
    persist_workspace()
    try:
        previous_rows = st.session_state.get('cloud_portfolio_rows', [])
        refresh_cloud_portfolios()
        if previous_rows != st.session_state['cloud_portfolio_rows']:
            st.rerun()
    except Exception:
        st.caption('Saved portfolio refresh is temporarily unavailable.')


autosave_workspace()

# Remove obsolete portfolio URL handoffs from the browser-only version.
for old_handoff_key in ('portfolio_state', 'portfolio_library_state'):
    if old_handoff_key in st.query_params:
        del st.query_params[old_handoff_key]

pending_backtest = st.session_state.pop("pending_backtest_portfolio", None)
if pending_backtest is not None:
    try:
        loaded_sleeves, loaded_capital = backtest_portfolio_config(pending_backtest, MODEL_OPTIONS)
        for key in list(st.session_state):
            if key.startswith("backtest_sleeve_"):
                del st.session_state[key]
        st.session_state["backtest_sleeves"] = loaded_sleeves
        st.session_state["backtest_next_id"] = len(loaded_sleeves)+1
        st.session_state["initial"] = loaded_capital
    except (ValueError, TypeError) as exc:
        st.error(str(exc))
pending_deep = st.session_state.pop("pending_deep_portfolio", None)
if pending_deep is not None:
    try:
        loaded_sleeves, loaded_capital = deep_history_portfolio_config(pending_deep, MODEL_OPTIONS, ALL_DEEP_HISTORY_SPECS)
        for key in list(st.session_state):
            if key.startswith("deep_proxy_sleeve_"):
                del st.session_state[key]
        st.session_state["deep_proxy_sleeves"] = loaded_sleeves
        st.session_state["deep_proxy_next_id"] = len(loaded_sleeves) + 1
        st.session_state["initial"] = loaded_capital
    except (ValueError, TypeError) as exc:
        st.error(str(exc))
seed_model_selection("signals", st.session_state["signals_model_name"])
seed_model_selection("backtest", st.session_state["model_name"])
seed_model_selection("rules", st.session_state["model_name"])
seed_model_selection("research", st.session_state["research_model_name"])
st.session_state.setdefault("settings_cost_pct", st.session_state["cost_pct"] * 100)
st.session_state.setdefault("settings_tax_rate", st.session_state["tax_rate"] * 100)
if st.session_state["page"] == "Validation":
    st.session_state["page"] = "Research"
if st.session_state["page"] == "Compare Models":
    st.session_state["page"] = "Compare"
st.session_state["ticker_text"] = append_missing_default_tickers(st.session_state["ticker_text"])

with st.expander("Account & private sync", expanded=False):
    sync_session = st.session_state["supabase_session"]
    st.caption(f"Signed in as {sync_session['email']}. Your portfolios and settings sync privately.")
    st.caption('Changes save automatically. Uploaded CSV data stays in the current session.')
    refresh_column, sign_out_column = st.columns(2)
    with refresh_column:
        if st.button("Reload synced workspace", key="refresh_cloud_portfolios"):
            keep = {name: st.session_state[name] for name in ('supabase_session', 'verified_auth_token', 'auth_logout_version') if name in st.session_state}
            st.session_state.clear()
            st.session_state.update(keep)
            st.rerun()
    with sign_out_column:
        if st.button("Sign out", key="supabase_sign_out"):
            persist_workspace()
            clear_sign_in()

with st.container(key="primary-navigation"):
    page = st.radio("Primary navigation", ("Today", "Signals", "Portfolio", "Rebalance Holdings", "Backtest", "Research", "Compare", "Rules"), horizontal=True, label_visibility="collapsed", key="page")

if page == "Rebalance Holdings":
    from haa.rebalance_holdings import execution_security, security
    from haa.rebalance_page import render_rebalance_page
    from haa.supabase_sync import save_holdings_workspace

    def commit_rebalance_account(account):
        if st.session_state.get('workspace_conflict'):
            raise RuntimeError('Reload the synced workspace to resolve the other-device conflict first.')
        current = st.session_state.get('holdings_account', {'revision': 0})
        if account['revision'] != current['revision'] + 1:
            raise ValueError('Holdings changed. Reload before saving.')
        payload = {**workspace_snapshot(st.session_state.get('workspace_shadow', {})), **workspace_snapshot(st.session_state)}
        payload['holdings_account'] = account
        try:
            saved = save_holdings_workspace(*sync_config, st.session_state['supabase_session'], payload,
                                           st.session_state['workspace_revision'])
        except Exception:
            # Freeze autosave after an uncertain write; never overwrite a
            # remotely committed purchase with the old local holdings.
            st.session_state['workspace_conflict'] = True
            raise
        st.session_state['holdings_account'] = saved['payload']['holdings_account']
        st.session_state['workspace_revision'] = saved['revision']
        st.session_state['workspace_last_saved'] = saved['payload']
        st.session_state['workspace_shadow'] = restore_workspace(saved['payload'])
        if saved['payload'] != payload:
            # A confirmed operation can coexist with later remote preference
            # edits. Preserve those edits until the user reloads as well.
            st.session_state['workspace_conflict'] = True

    known_instruments = {}
    for asset in YAHOO_ASSETS:
        item = security(asset, 'US')
        known_instruments[item['id']] = item
    for asset in TASE_ASSETS:
        item = execution_security(asset, 'ILS')
        known_instruments[item['id']] = item
    try:
        rebalance_ticker_items = tuple(parse_ticker_map(st.session_state['ticker_text'], YAHOO_ASSETS).items())
        rebalance_source_error = None
    except (ValueError, TypeError) as exc:
        rebalance_ticker_items, rebalance_source_error = (), str(exc)
    render_rebalance_page(st.session_state['cloud_portfolio_rows'], known_instruments,
                          rebalance_ticker_items, st.session_state['uploaded_replacements'],
                          commit_rebalance_account, rebalance_source_error)
    st.stop()

if page in {"Signals", "Backtest", "Research", "Compare"}:
    st.markdown("""
<style>
.st-key-analysis-workspace { --analysis-accent: #17645f; }
.st-key-analysis-workspace [data-testid="stVerticalBlock"] { gap: 0.85rem; }
.st-key-analysis-setup {
  padding: 1.25rem; border-radius: 0.6rem;
  background: color-mix(in srgb, var(--text-color) 4%, var(--background-color));
}
.st-key-analysis-setup [data-testid="stVerticalBlock"] { gap: 0.55rem; }
.st-key-analysis-setup [data-testid="stWidgetLabel"] p { font-size: 0.8rem; }
.st-key-analysis-setup h2, .st-key-analysis-setup h3 { font-size: 0.95rem; padding-top: 0.4rem; }
.st-key-analysis-setup .st-key-backtest-configuration,
.st-key-analysis-setup .st-key-signals-model-selector,
.st-key-analysis-setup .st-key-backtest-model-selector,
.st-key-analysis-setup .st-key-research-model-selector {
  border: 0; padding: 0; background: transparent; margin: 0;
}
.st-key-analysis-setup [data-testid="stButton"] button[kind="primary"] {
  background: var(--analysis-accent); border-color: var(--analysis-accent); color: white;
}
.st-key-analysis-results h1 { font-size: 2rem; font-weight: 600; letter-spacing: -0.05rem; padding-top: 0; }
.st-key-analysis-results h3 { font-size: 1.05rem; font-weight: 600; }
.st-key-analysis-results [data-testid="stMetric"] { padding: 0.9rem 0; }
.st-key-analysis-results [data-testid="stMetricValue"] { font-size: 1.65rem; font-weight: 500; }
.st-key-analysis-results [data-baseweb="tab-highlight"] { background-color: var(--analysis-accent); }
.st-key-analysis-results [data-baseweb="tab"] { padding-left: 0; padding-right: 0.9rem; }
.st-key-signal-current-allocation {
  padding: 1.25rem; border-radius: 0.6rem;
  background: color-mix(in srgb, var(--analysis-accent) 8%, var(--background-color));
}
.st-key-signal-current-allocation h3 { font-size: 1.45rem; }
.st-key-analysis-results [data-testid="stDataFrame"] { border-radius: 0.4rem; }
.st-key-analysis-setup [class*="-compact-editor"] {
  padding: 0.8rem; background: var(--background-color); border-radius: 0.45rem;
  border: 1px solid color-mix(in srgb, var(--text-color) 12%, transparent);
}
.st-key-analysis-setup [class*="-compact-editor"] [data-testid="stExpander"] details { border: 0; }
@media (max-width: 800px) {
  .st-key-analysis-workspace > [data-testid="stHorizontalBlock"],
  .st-key-analysis-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
  .st-key-analysis-workspace > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
  .st-key-analysis-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { width: 100% !important; flex: 1 1 100% !important; min-width: 0 !important; }
}
</style>
""", unsafe_allow_html=True)
    with st.container(key="analysis-workspace"):
        setup_column, results_column = st.columns([1, 2.65], gap="large")
        with setup_column:
            workspace_setup = st.container(key="analysis-setup")
            workspace_setup.caption(f"{page.upper()} SETUP")
        with results_column:
            workspace_results = st.container(key="analysis-results")
            workspace_results.caption(page.upper())
            title_column = workspace_results.container()
else:
    title_column = st.container()

# Signals has its own selector.  Use its saved selection for the early data
# validation below; otherwise an unavailable *Backtest* selection can prevent
# the Signals selector from ever being rendered.
model_name = st.session_state["signals_model_name"] if page == "Signals" else st.session_state["model_name"]
ticker_text = st.session_state["ticker_text"]
initial = st.session_state["initial"]
cost_pct = st.session_state["cost_pct"]
tax_enabled = st.session_state["tax_enabled"]
tax_rate = st.session_state["tax_rate"]
uploads = []
backtest_configuration = None

if page == "Backtest":
    backtest_configuration = workspace_setup.container(key="backtest-configuration")
    with backtest_configuration:
        st.caption("Choose your model and assumptions.")
        backtest_mode = st.selectbox("Backtest mode", ("Single strategy", "Portfolio", "Deep History / Proxy"), key="backtest_mode")
        if backtest_mode == "Single strategy":
            model_name = model_selector("backtest", "Model")
            st.session_state["model_name"] = model_name
            st.toggle("Israeli capital-gains tax", key="tax_enabled")
            st.number_input("Tax rate (%)", min_value=0.0, max_value=100.0, step=0.1, disabled=not st.session_state["tax_enabled"], key="settings_tax_rate")
        elif backtest_mode == "Portfolio":
            with st.expander("Load saved portfolio"):
                library = st.session_state["browser_portfolio_library"]
                if library:
                    saved_index = st.selectbox("Saved in your account", range(len(library)), format_func=lambda i: library[i]["name"], key="backtest_saved_picker")
                    if st.button("Load saved portfolio", key="backtest_load_browser"):
                        st.session_state["pending_backtest_portfolio"] = library[saved_index]
                        st.rerun()
                else:
                    st.caption("No portfolios saved in your account. Save one on the Portfolio page or load a JSON file below.")
                saved_file = st.file_uploader("Portfolio JSON from device", type=["json"], key="backtest_portfolio_file")
                if saved_file is not None and st.button("Load portfolio file", key="backtest_load_file"):
                    try:
                        if saved_file.size > 100000: raise ValueError("Portfolio file is too large.")
                        payload = json.loads(saved_file.getvalue())
                        backtest_portfolio_config(payload, MODEL_OPTIONS)
                        st.session_state["pending_backtest_portfolio"] = payload
                        st.rerun()
                    except (ValueError, TypeError) as exc:
                        st.error(str(exc))
                st.caption("Loads sleeve choices and weights; capital is converted from saved ILS to USD using the saved FX rate. Browser defaults are unchanged. Unavailable backtest strategies will be flagged.")
            st.subheader("Portfolio sleeves")
            st.caption("Choose sleeves and starting weights. With A-RVol, weights drift without transfers between sleeves; monthly-only portfolios retain their monthly weight reset.")
            configured_sleeves = st.session_state["backtest_sleeves"]
            add_backtest_sleeve = st.button("+", key="backtest_add_sleeve", help="Add sleeve")
            remove_backtest_id = None
            updated_backtest_sleeves = []
            for sleeve in configured_sleeves:
                sleeve_id = sleeve["id"]
                prefix = f"backtest_sleeve_{sleeve_id}"
                seed_model_selection(prefix, sleeve.get("model", DEFAULT_MODEL))
                with st.container(key=f"{prefix}-compact-editor"):
                    sleeve_heading, sleeve_remove = st.columns([4, 1])
                    with sleeve_remove:
                        if st.button("Remove", key=f"{prefix}_remove", help="Remove this sleeve", disabled=len(configured_sleeves) == 1):
                            remove_backtest_id = sleeve_id
                    with st.expander("Edit sleeve"):
                        sleeve_model = model_selector(prefix, implementation_dropdown=True)
                        sleeve_weight = st.number_input("Weight (%)", min_value=0.0, max_value=100.0, value=float(sleeve["weight"]), step=1.0, key=f"{prefix}_weight")
                    sleeve_definition = definition_for_label(sleeve_model)
                    sleeve_heading.markdown(f"**{sleeve_definition.strategy}{' · ' + sleeve_definition.variant if sleeve_definition.variant else ''}**")
                    sleeve_heading.caption(f"{sleeve_definition.implementation} · {sleeve_weight:g}%")
                updated_backtest_sleeves.append({"id": sleeve_id, "weight": float(sleeve_weight), "model": sleeve_model})
            st.session_state["backtest_sleeves"] = updated_backtest_sleeves
            if add_backtest_sleeve:
                next_id = st.session_state["backtest_next_id"]
                st.session_state["backtest_next_id"] = next_id + 1
                st.session_state["backtest_sleeves"].append({"id": next_id, "weight": 0.0, "model": DEFAULT_MODEL})
                st.rerun()
            if remove_backtest_id is not None:
                st.session_state["backtest_sleeves"] = [s for s in updated_backtest_sleeves if s["id"] != remove_backtest_id]
                st.rerun()
            backtest_weight_total = total_weight(updated_backtest_sleeves)
            if abs(backtest_weight_total - 100.0) > 1e-9:
                st.warning(f"Sleeve weights total {backtest_weight_total:.2f}%. Set them to exactly 100% to run the portfolio backtest.")
            else:
                st.success("Sleeve weights total 100%.")
            st.subheader("Mixed-sleeve rebalancing")
            st.caption("Applies only when a daily sleeve such as A-RVol is included. Transfers are checked at the stated close and are included in fees, turnover, and the sleeve-level realized-gain tax estimate.")
            rebalance_label = st.selectbox(
                "Sleeve transfer rule",
                ("No transfers — allow drift", "Quarterly RVol cap", "Annual target-weight reset"),
                key="mixed_rebalance_rule",
            )
            rvol_sleeves = [f"{s['model']} ({s['id']})" for s in updated_backtest_sleeves if "RVol" in s["model"]]
            if rebalance_label == "Quarterly RVol cap":
                if not rvol_sleeves:
                    st.warning("Quarterly RVol cap requires an A-RVol sleeve.")
                else:
                    st.selectbox("RVol sleeve to cap", rvol_sleeves, key="mixed_rebalance_sleeve")
                    cap_column, target_column = st.columns(2)
                    with cap_column:
                        st.number_input("RVol cap (%)", min_value=1.0, max_value=99.0, value=15.0, step=1.0, key="mixed_rebalance_cap")
                    with target_column:
                        st.number_input("RVol reset target (%)", min_value=1.0, max_value=98.0, value=10.0, step=1.0, key="mixed_rebalance_target")
            st.toggle("Israeli capital-gains tax", key="tax_enabled")
            st.number_input("Tax rate (%)", min_value=0.0, max_value=100.0, step=0.1, disabled=not st.session_state["tax_enabled"], key="settings_tax_rate")
            st.caption("Tax applies to realized sales. With A-RVol, strategy tax bases and loss carryforwards stay separate by sleeve; optional sleeve transfers use a separate, auditable sleeve-level realized-gain estimate, without cross-sleeve loss offsets. This is a simplified tax model.")
        else:
            st.subheader("Proxy history sleeves")
            with st.expander("Load saved portfolio"):
                library = st.session_state["browser_portfolio_library"]
                if library:
                    saved_index = st.selectbox("Saved in your account", range(len(library)), format_func=lambda i: library[i]["name"], key="deep_saved_picker")
                    if st.button("Load saved portfolio", key="deep_load_browser"):
                        st.session_state["pending_deep_portfolio"] = library[saved_index]
                        st.rerun()
                saved_file = st.file_uploader("Portfolio JSON from device", type=["json"], key="deep_portfolio_file")
                if saved_file is not None and st.button("Load portfolio file", key="deep_load_file"):
                    try:
                        if saved_file.size > 100000: raise ValueError("Portfolio file is too large.")
                        payload = json.loads(saved_file.getvalue())
                        deep_history_portfolio_config(payload, MODEL_OPTIONS, ALL_DEEP_HISTORY_SPECS)
                        st.session_state["pending_deep_portfolio"] = payload
                        st.rerun()
                    except (ValueError, TypeError) as exc:
                        st.error(str(exc))
                st.caption("Loads compatible strategy proxies and weights, not actual ETF/ILS history. Unsupported variants are rejected. Saved capital is converted to USD; your default portfolio stay unchanged.")
            st.caption("Bundled strategy-level monthly returns and signal histories extend beyond the available ETF/TASE price histories. Results are proxy backtests, not security-level historical returns.")
            benchmark_key = st.selectbox("Deep History benchmark", tuple(DEEP_HISTORY_BENCHMARKS), format_func=lambda key: DEEP_HISTORY_BENCHMARKS[key].label, key="deep_history_benchmark", help="The global option uses nominal USD ACWI proxy returns from 1970. Early history uses substitute assets; it is not actual ACWI or ISAC ETF history throughout.")
            deep_history_benchmark = DEEP_HISTORY_BENCHMARKS[benchmark_key]
            configured_proxy_sleeves = st.session_state["deep_proxy_sleeves"]
            proxy_options = deep_history_options(len(configured_proxy_sleeves))
            proxy_labels = {key: spec.label for key, spec in ALL_DEEP_HISTORY_SPECS.items()}
            configured_daily_proxy = any(st.session_state.get(f"deep_proxy_sleeve_{sleeve['id']}_model", sleeve["model"]) == "rvol_daily" for sleeve in configured_proxy_sleeves)
            add_proxy_sleeve = st.button("+", key="deep_proxy_add_sleeve", help="Add proxy sleeve; long synthetic A-RVol supports monthly blends", disabled=configured_daily_proxy or len(configured_proxy_sleeves) >= len(deep_history_options(2)))
            remove_proxy_id = None
            updated_proxy_sleeves = []
            for sleeve in configured_proxy_sleeves:
                sleeve_id = sleeve["id"]
                model_key = f"deep_proxy_sleeve_{sleeve_id}_model"
                st.session_state.setdefault(model_key, sleeve["model"])
                with st.container(key=f"deep-proxy-sleeve-{sleeve_id}"):
                    strategy_column, weight_column, remove_column = st.columns((2.7, 0.8, 0.8))
                    with remove_column:
                        if st.button("Remove", key=f"deep_proxy_sleeve_{sleeve_id}_remove", help="Remove this proxy sleeve", disabled=len(configured_proxy_sleeves) == 1):
                            remove_proxy_id = sleeve_id
                    with strategy_column:
                        sleeve_model = st.selectbox("Proxy strategy", proxy_options, format_func=lambda key: proxy_labels[key], key=model_key)
                    with weight_column:
                        is_daily_proxy = sleeve_model == "rvol_daily"
                        if is_daily_proxy:
                            st.text_input("Weight (%)", value="100", disabled=True, key=f"daily_proxy_fixed_weight_{sleeve_id}")
                            sleeve_weight = 100.0
                        else:
                            sleeve_weight = st.number_input("Weight (%)", min_value=0.0, max_value=100.0, value=float(sleeve["weight"]), step=1.0, key=f"deep_proxy_sleeve_{sleeve_id}_weight")
                updated_proxy_sleeves.append({"id": sleeve_id, "weight": float(sleeve_weight), "model": sleeve_model})
            st.session_state["deep_proxy_sleeves"] = updated_proxy_sleeves
            if add_proxy_sleeve:
                next_id = st.session_state["deep_proxy_next_id"]
                st.session_state["deep_proxy_next_id"] = next_id + 1
                unused_proxy = next(key for key in deep_history_options(2) if key not in {s["model"] for s in updated_proxy_sleeves})
                st.session_state["deep_proxy_sleeves"].append({"id": next_id, "weight": 0.0, "model": unused_proxy})
                st.rerun()
            if remove_proxy_id is not None:
                st.session_state["deep_proxy_sleeves"] = [s for s in updated_proxy_sleeves if s["id"] != remove_proxy_id]
                st.rerun()
            proxy_weight_total = total_weight(updated_proxy_sleeves)
            duplicate_proxy_models = len({sleeve["model"] for sleeve in updated_proxy_sleeves}) != len(updated_proxy_sleeves)
            if duplicate_proxy_models:
                st.warning("Choose each proxy strategy at most once.")
            elif abs(proxy_weight_total - 100.0) > 1e-9:
                st.warning(f"Sleeve weights total {proxy_weight_total:.2f}%. Set them to exactly 100% to run the proxy backtest.")
            else:
                st.success("Sleeve weights total 100%.")
            if any(s["model"] == "rvol_daily" for s in updated_proxy_sleeves):
                st.toggle("Israeli capital-gains tax (unavailable for this import)", value=False, disabled=True, key="daily_proxy_tax_unavailable")
                st.caption("The earlier daily-signal import lacks trade values and remains standalone only, without tax or extra fees.")
            else:
                st.toggle("Israeli capital-gains tax", key="tax_enabled")
                st.number_input("Tax rate (%)", min_value=0.0, max_value=100.0, step=0.1, disabled=not st.session_state["tax_enabled"], key="settings_tax_rate")
                st.caption(f"Tax is applied using the existing realized-gain engine. Because these files contain strategy-level returns rather than security-level prices, tax realization at allocation changes is an explicit proxy approximation. Benchmark: {deep_history_benchmark.label}.")
                if any(s["model"] == "rvol_synthetic" for s in updated_proxy_sleeves):
                    st.warning("Synthetic tax estimate: A-RVol's daily sales are reconstructed from frozen inputs; other sleeves use monthly allocation-change proxies. Monthly weight-reset sales are taxed too. Average cost and separate loss carryforwards by sleeve; no cross-sleeve loss offsets, FX/indexation or terminal liquidation. Modeled cash gains are taxed on sale, not as interest. Extra trading fees remain unsupported.")
        with st.expander("Capital, fees & contributions", expanded=True):
            investment_column = st.container()
            cost_column = st.container()
            with investment_column:
                st.number_input("Initial investment", min_value=1.0, key="initial", step=1_000.0)
            with cost_column:
                fee_mode = st.selectbox("Trading fee type", ("Percentage", "Fixed amount"), key="backtest_fee_mode")
                if fee_mode == "Percentage":
                    st.number_input("Transaction cost per entry/change (%)", min_value=0.0, max_value=10.0, step=0.01, key="settings_cost_pct")
                else:
                    st.number_input("Fee per buy/sell order (backtest currency)", min_value=0.0, value=5.0, step=1.0, key="backtest_fixed_fee")
            st.toggle("Monthly DCA contributions", key="backtest_dca_enabled")
            if st.session_state["backtest_dca_enabled"]:
                st.number_input("Monthly contribution (backtest currency)", min_value=0.0, value=1000.0, step=100.0, key="backtest_dca_amount")
                st.caption("Starts in the month after initial funding. Contributions buy at the next monthly execution boundary, or the first session's open for daily strategies. Synthetic proxies invest at the start of each complete reporting month. CAGR and drawdown exclude deposits; benchmarks receive the same deposits and are shown without trading fees.")
        with st.expander("Advanced data controls", expanded=False):
            ticker_text = st.text_area("Yahoo Finance ticker sources", value=ticker_text, help="One asset role per line. Israeli roles CSPX_IL, IEF_IL, and AYALON_KASPIT always use public TASE/Maya data via tasekit; TIP and all other roles use Yahoo Finance.")
            uploads = st.file_uploader("Upload replacement CSV files", type="csv", accept_multiple_files=True, help=f"Upload one or more files named with one valid asset: {', '.join(ALL_MODEL_ASSETS)}.")
    st.session_state["ticker_text"] = ticker_text

st.session_state["cost_pct"] = st.session_state["settings_cost_pct"] / 100
st.session_state["tax_rate"] = st.session_state["settings_tax_rate"] / 100
tax_enabled = st.session_state["tax_enabled"]
backtest_extra = {}
if page == "Backtest":
    backtest_extra = {"monthly_contribution": st.session_state.get("backtest_dca_amount", 0.) if st.session_state.get("backtest_dca_enabled") else 0.,
                      "fixed_fee": st.session_state.get("backtest_fixed_fee", 0.) if st.session_state.get("backtest_fee_mode") == "Fixed amount" else 0.}
    if backtest_mode == "Portfolio":
        rule = st.session_state.get("mixed_rebalance_rule", "No transfers — allow drift")
        mode = {"No transfers — allow drift": "none", "Quarterly RVol cap": "rvol_cap", "Annual target-weight reset": "annual_target"}[rule]
        backtest_extra.update({
            "sleeve_rebalance_mode": mode,
            "rebalance_sleeve": st.session_state.get("mixed_rebalance_sleeve"),
            "rebalance_cap": st.session_state.get("mixed_rebalance_cap", 15.) / 100,
            "rebalance_target": st.session_state.get("mixed_rebalance_target", 10.) / 100,
        })
    if st.session_state.get("backtest_fee_mode") == "Fixed amount": cost_pct = 0.
tax_rate = st.session_state["tax_rate"]

if page == "Backtest" and backtest_mode == "Deep History / Proxy":
    with workspace_results:
        proxy_specs = ALL_DEEP_HISTORY_SPECS
        try:
            proxy_sleeves = st.session_state["deep_proxy_sleeves"]
            if any(proxy_specs[s["model"]].daily_signal_history for s in proxy_sleeves):
                if any(s["model"] == "rvol_daily" for s in proxy_sleeves) and len(proxy_sleeves) != 1:
                    raise ValueError("Daily supplied proxies support a single strategy only, not blends.")
                if backtest_extra.get("fixed_fee") or cost_pct:
                    st.info("Additional trading-fee assumptions are not supported for this daily proxy import and are not applied. DCA remains available; the long synthetic option also supports modeled CGT.")
                if any(s["model"] == "rvol_daily" for s in proxy_sleeves):
                    tax_enabled = False
                cost_pct = 0.0
                backtest_extra["fixed_fee"] = 0.
            for selected_proxy in dict.fromkeys(sleeve["model"] for sleeve in proxy_sleeves):
                if proxy_specs[selected_proxy].caveat:
                    st.warning(proxy_specs[selected_proxy].caveat)
                if proxy_specs[selected_proxy].actual_etf_ticker:
                    st.download_button(f"Download {proxy_specs[selected_proxy].actual_etf_ticker} actual monthly source CSV",
                        (Path(__file__).parent / "data" / "deep_history" / proxy_specs[selected_proxy].returns_file).read_bytes(),
                        proxy_specs[selected_proxy].returns_file, "text/csv", key=f"deep_actual_source_{selected_proxy}")
                    if proxy_specs[selected_proxy].pre_etf_returns_file:
                        st.download_button(f"Download {proxy_specs[selected_proxy].actual_etf_ticker} early monthly source CSV",
                            (Path(__file__).parent / "data" / "deep_history" / proxy_specs[selected_proxy].pre_etf_returns_file).read_bytes(),
                            proxy_specs[selected_proxy].pre_etf_returns_file, "text/csv", key=f"deep_early_source_{selected_proxy}")
            proxy_weight_total = total_weight(proxy_sleeves)
            if abs(proxy_weight_total - 100.0) > 1e-9 or any(float(sleeve["weight"]) <= 0 for sleeve in proxy_sleeves):
                raise ValueError("Set one or more positive proxy sleeve weights totaling exactly 100%.")
            if len({sleeve["model"] for sleeve in proxy_sleeves}) != len(proxy_sleeves):
                raise ValueError("Choose each proxy strategy at most once.")
            if len(proxy_sleeves) == 1:
                spec = proxy_specs[proxy_sleeves[0]["model"]]
                proxy_input = deep_history_model_input(spec, benchmark=deep_history_benchmark)
                full_result = run_backtest(
                    proxy_input.decisions,
                    proxy_input.monthly_prices,
                    initial,
                    daily_prices=proxy_input.daily_prices,
                    **backtest_extra,
                    transaction_cost=cost_pct,
                    tax_enabled=tax_enabled,
                    tax_rate=tax_rate,
                    benchmark_asset=proxy_input.benchmark_asset,
                )
                proxy_min = full_result.monthly.index.min().date()
                proxy_max = full_result.monthly.index.max().date()
                proxy_start = min(max(pd.Timestamp(st.session_state.get("deep_proxy_start", proxy_min)).date(), proxy_min), proxy_max)
                proxy_end = min(max(pd.Timestamp(st.session_state.get("deep_proxy_end", proxy_max)).date(), proxy_min), proxy_max)
                if proxy_start > proxy_end:
                    proxy_start, proxy_end = proxy_min, proxy_max
                st.session_state["deep_proxy_start"] = proxy_start
                st.session_state["deep_proxy_end"] = proxy_end
                with backtest_configuration:
                    st.caption(f"Available proxy holding periods: {proxy_min} to {proxy_max}.")
                    proxy_start = st.date_input("Proxy backtest start", value=proxy_start, min_value=proxy_min, max_value=proxy_max, key="deep_proxy_start")
                    proxy_end = st.date_input("Proxy backtest end", value=proxy_end, min_value=proxy_min, max_value=proxy_max, key="deep_proxy_end")
                result = run_backtest(
                    proxy_input.decisions,
                    proxy_input.monthly_prices,
                    initial,
                    daily_prices=proxy_input.daily_prices,
                    **backtest_extra,
                    transaction_cost=cost_pct,
                    tax_enabled=tax_enabled,
                    tax_rate=tax_rate,
                    start=pd.Timestamp(proxy_start),
                    end=pd.Timestamp(proxy_end),
                    benchmark_asset=proxy_input.benchmark_asset,
                )
                title_column.title(f"{spec.label} — Deep History / Proxy")
                if not spec.actual_etf_ticker and not spec.daily_signal_history:
                    st.warning("Proxy result: the bundled CSV contains strategy-level returns and signals, not historical security prices. Capital-gains realization at allocation changes is therefore an approximation.")
                st.caption(f"Holding periods: {result.monthly.index.min().date()} through {result.monthly.index.max().date()}. Benchmark: {deep_history_benchmark.label}. {deep_history_benchmark.caveat}")
                proxy_label = f"{spec.label} proxy pre-tax"
                proxy_after_label = f"{spec.label} proxy after-tax"
                benchmark_label = deep_history_benchmark.label
                summary = pd.DataFrame({proxy_label: backtest_result_metrics(result, "pre_tax_value", initial)})
                if tax_enabled:
                    summary[proxy_after_label] = backtest_result_metrics(result, "after_tax_value", initial)
                # Keep the benchmark at the far right, after the comparable tax views.
                summary[benchmark_label] = backtest_result_metrics(result, "benchmark_value", initial)
                if spec.daily_nav_history:
                    daily_values = result.daily["pre_tax_value"]
                    daily_units = initial*(1+result.daily.pre_tax_daily_return).cumprod()
                    daily_drawdown = daily_units / daily_units.cummax().clip(lower=initial) - 1
                    summary.loc["Daily maximum drawdown", proxy_label] = daily_drawdown.min()
                    if tax_enabled:
                        after_units=initial*(1+result.daily.after_tax_daily_return).cumprod()
                        summary.loc["Daily maximum drawdown", proxy_after_label]=(after_units/after_units.cummax().clip(lower=initial)-1).min()
                    summary.loc["Daily maximum drawdown", benchmark_label] = float("nan")
                summary.loc["Worst 5-year rolling CAGR", proxy_label] = worst_rolling_annualized_return(result.monthly["pre_tax_monthly_return"], 5)
                summary.loc["Worst 5-year rolling CAGR", benchmark_label] = worst_rolling_annualized_return(result.monthly["benchmark_monthly_return"], 5)
                if tax_enabled:
                    summary.loc["Worst 5-year rolling CAGR", proxy_after_label] = worst_rolling_annualized_return(result.monthly["after_tax_monthly_return"], 5)
                st.subheader("Results")
                result_columns = st.columns(5 if tax_enabled else 3)
                result_columns[0].metric("Proxy CAGR", f"{summary.loc['CAGR', proxy_label]:.2%}")
                if tax_enabled:
                    result_columns[1].metric("After-tax CAGR", f"{summary.loc['CAGR', proxy_after_label]:.2%}", delta=f"{summary.loc['CAGR', proxy_after_label] - summary.loc['CAGR', proxy_label]:+.2%}")
                    result_columns[2].metric("Pre-tax final value", f"{summary.loc['Final value', proxy_label]:,.0f}")
                    result_columns[3].metric("After-tax final value", f"{summary.loc['Final value', proxy_after_label]:,.0f}")
                    result_columns[4].metric("Benchmark CAGR", f"{summary.loc['CAGR', benchmark_label]:.2%}")
                else:
                    result_columns[1].metric("Final value", f"{summary.loc['Final value', proxy_label]:,.0f}")
                    result_columns[2].metric("Benchmark CAGR", f"{summary.loc['CAGR', benchmark_label]:.2%}")
                curves = pd.DataFrame({proxy_label: result.monthly["pre_tax_value"], benchmark_label: result.monthly["benchmark_value"]})
                if tax_enabled:
                    curves[proxy_after_label] = result.monthly["after_tax_value"]
                performance_tab, drawdown_tab, details_tab, returns_tab = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
                with performance_tab:
                    render_analysis_chart(px.line(curves, title="Proxy equity curve"), use_container_width=True)
                units = unit_curves(result, {proxy_label:"pre_tax_value", benchmark_label:"benchmark_value", **({proxy_after_label:"after_tax_value"} if tax_enabled else {})}, initial)
                with drawdown_tab:
                    render_analysis_chart(px.line(units.div(units.cummax().clip(lower=initial)).sub(1), title="Proxy drawdown"), use_container_width=True)
                if spec.daily_nav_history:
                    with performance_tab:
                        render_analysis_chart(px.line(daily_values.rename(proxy_label), title="Synthetic daily equity curve"), use_container_width=True)
                    with drawdown_tab:
                        render_analysis_chart(px.line(daily_drawdown.rename(proxy_label), title="Synthetic daily drawdown"), use_container_width=True)
                with details_tab:
                    st.subheader("Performance and tax details")
                    add_test_dates(summary, result)
                    proxy_percentage_rows = [row for row in ["CAGR", "Total return", "Maximum drawdown", "Daily maximum drawdown", "Annualized volatility", "Worst 5-year rolling CAGR", "Best month", "Worst month"] if row in summary.index]
                    proxy_numeric_rows = [row for row in ["Final value", "Total contributed", "Investment gain", "Allocation changes", "Average changes/year"] if row in summary.index]
                    st.dataframe(summary.style.format("{:.2%}", subset=pd.IndexSlice[proxy_percentage_rows, :]).format("{:.2f}", subset=pd.IndexSlice[proxy_numeric_rows, :]), use_container_width=True)
                    if not spec.daily_signal_history:
                        st.caption(f"Realized-gain tax events recorded: {len(result.tax_events)}.")
                    elif spec.daily_nav_history:
                        st.caption(f"Comparable metrics use complete monthly periods; daily drawdown uses every synthetic daily NAV. No daily benchmark observations are invented. Modeled sale events: {len(result.tax_events)}. Tax is a simplified USD realized-gain estimate; extra fees are unsupported.")
                    else:
                        st.caption("Monthly return statistics. Daily maximum drawdown and realized-gain tax are unavailable from this import.")
                    if tax_enabled and spec.daily_nav_history:
                        st.download_button("Download modeled tax ledger", result.tax_events.to_csv(index=False).encode(), "arvol_synthetic_tax_ledger.csv", "text/csv", key="synthetic_single_tax_download")
                        st.download_button("Download daily pre-tax / after-tax NAV", result.daily.to_csv().encode(), "arvol_synthetic_funded_nav.csv", "text/csv", key="synthetic_single_funded_download")
                        st.download_button("Download modeled transactions", result.audit.to_csv(index=False).encode(), "arvol_synthetic_transactions.csv", "text/csv", key="synthetic_single_audit_download")
                annual = pd.DataFrame({proxy_label: annual_returns(result.monthly["pre_tax_monthly_return"]), benchmark_label: annual_returns(result.monthly["benchmark_monthly_return"])})
                monthly_returns = pd.DataFrame({proxy_label: result.monthly["pre_tax_monthly_return"], benchmark_label: result.monthly["benchmark_monthly_return"]})
                if tax_enabled:
                    annual[proxy_after_label] = annual_returns(result.monthly["after_tax_monthly_return"])
                    monthly_returns[proxy_after_label] = result.monthly["after_tax_monthly_return"]
                with returns_tab:
                    annual_tab, monthly_tab = st.tabs(["Annual", "Monthly"])
                    with annual_tab:
                        st.dataframe(annual.style.format("{:.2%}"), use_container_width=True)
                    with monthly_tab:
                        st.dataframe(monthly_returns.style.format("{:.2%}"), use_container_width=True)
                render_deep_history_rolling_returns(monthly_returns, "deep_proxy_single")
                if spec.daily_signal_history:
                    with st.expander("Supplied daily signal changes (not monthly execution dates)"):
                        source_signals, _ = load_deep_history(spec)
                        visible = source_signals.copy()
                        if spec.daily_nav_history:
                            st.caption("Positions before and after each day's execution are source holdings, not today's live signal. Open trade-day returns combine old-position overnight and new-position intraday returns. The full source includes partial first and last months, excluded from benchmark comparisons.")
                            st.download_button("Download synthetic daily history", visible.to_csv().encode("utf-8"), "arvol_synthetic_daily.csv", "text/csv", key="arvol_synthetic_source")
                            visible = visible.loc[visible.position != visible.position_end_of_day]
                        else:
                            visible["target_weights"] = visible["target_weights"].map(lambda weights: ", ".join(f"{a} {w:.0%}" for a, w in weights.items()))
                        st.dataframe(visible.sort_index(ascending=False), use_container_width=True)
                        if not spec.daily_nav_history:
                            st.download_button("Download supplied daily signal history", visible.to_csv().encode("utf-8"), "rvol_daily_signal_history.csv", "text/csv", key="rvol_proxy_source_signals")

            else:
                portfolio_inputs = {}
                selected_sleeves = []
                for sleeve in proxy_sleeves:
                    spec = proxy_specs[sleeve["model"]]
                    sleeve_key = f"{spec.label} ({sleeve['id']})"
                    weight = float(sleeve["weight"]) / 100
                    portfolio_inputs[sleeve_key] = (weight, monthly_blend_input(deep_history_model_input(spec, benchmark=deep_history_benchmark)))
                    selected_sleeves.append(f"{weight:.0%} {spec.label}")
                preliminary = run_portfolio_backtest(portfolio_inputs, initial, transaction_cost=cost_pct, tax_enabled=tax_enabled, tax_rate=tax_rate, **backtest_extra)
                proxy_min = preliminary.common_index.min().date()
                proxy_max = preliminary.common_index.max().date()
                proxy_start = min(max(pd.Timestamp(st.session_state.get("deep_proxy_start", proxy_min)).date(), proxy_min), proxy_max)
                proxy_end = min(max(pd.Timestamp(st.session_state.get("deep_proxy_end", proxy_max)).date(), proxy_min), proxy_max)
                if proxy_start > proxy_end:
                    proxy_start, proxy_end = proxy_min, proxy_max
                st.session_state["deep_proxy_start"] = proxy_start
                st.session_state["deep_proxy_end"] = proxy_end
                with backtest_configuration:
                    st.caption(f"Common proxy holding periods: {proxy_min} to {proxy_max}.")
                    proxy_start = st.date_input("Proxy blend start", value=proxy_start, min_value=proxy_min, max_value=proxy_max, key="deep_proxy_start")
                    proxy_end = st.date_input("Proxy blend end", value=proxy_end, min_value=proxy_min, max_value=proxy_max, key="deep_proxy_end")
                result = run_portfolio_backtest(
                    portfolio_inputs,
                    initial,
                    transaction_cost=cost_pct,
                    tax_enabled=tax_enabled,
                    tax_rate=tax_rate,
                    start=pd.Timestamp(proxy_start),
                    end=pd.Timestamp(proxy_end),
                    **backtest_extra,
                )
                title_column.title("Deep History / Proxy portfolio blend")
                st.warning("Proxy blend: exact monthly returns are combined over shared history, with monthly sleeve weight resets. Daily portfolio drawdown is unavailable. When tax is enabled, A-RVol uses reconstructed daily sales and other sleeves use monthly allocation-change approximations; reset sales are included. Extra fees remain unsupported with synthetic A-RVol.")
                st.caption(f"{' / '.join(selected_sleeves)}. Holding periods: {result.monthly.index.min().date()} through {result.monthly.index.max().date()}. Benchmark: {deep_history_benchmark.label}. {deep_history_benchmark.caveat}")
                blend_label = "Proxy blend pre-tax"
                blend_after_label = "Proxy blend after-tax"
                benchmark_label = deep_history_benchmark.label
                summary = pd.DataFrame({blend_label: backtest_result_metrics(result, "pre_tax_value", initial)})
                if tax_enabled:
                    summary[blend_after_label] = backtest_result_metrics(result, "after_tax_value", initial)
                # Keep the benchmark at the far right, after the comparable tax views.
                summary[benchmark_label] = backtest_result_metrics(result, "benchmark_value", initial)
                summary.loc["Worst 5-year rolling CAGR", blend_label] = worst_rolling_annualized_return(result.monthly["pre_tax_monthly_return"], 5)
                summary.loc["Worst 5-year rolling CAGR", benchmark_label] = worst_rolling_annualized_return(result.monthly["benchmark_monthly_return"], 5)
                if tax_enabled:
                    summary.loc["Worst 5-year rolling CAGR", blend_after_label] = worst_rolling_annualized_return(result.monthly["after_tax_monthly_return"], 5)
                st.subheader("Results")
                result_columns = st.columns(5 if tax_enabled else 3)
                result_columns[0].metric("Blend CAGR", f"{summary.loc['CAGR', blend_label]:.2%}")
                if tax_enabled:
                    result_columns[1].metric("After-tax CAGR", f"{summary.loc['CAGR', blend_after_label]:.2%}", delta=f"{summary.loc['CAGR', blend_after_label] - summary.loc['CAGR', blend_label]:+.2%}")
                    result_columns[2].metric("Pre-tax final value", f"{summary.loc['Final value', blend_label]:,.0f}")
                    result_columns[3].metric("After-tax final value", f"{summary.loc['Final value', blend_after_label]:,.0f}")
                    result_columns[4].metric("Benchmark CAGR", f"{summary.loc['CAGR', benchmark_label]:.2%}")
                else:
                    result_columns[1].metric("Final value", f"{summary.loc['Final value', blend_label]:,.0f}")
                    result_columns[2].metric("Benchmark CAGR", f"{summary.loc['CAGR', benchmark_label]:.2%}")
                curves = pd.DataFrame({blend_label: result.monthly["pre_tax_value"], benchmark_label: result.monthly["benchmark_value"]})
                if tax_enabled:
                    curves[blend_after_label] = result.monthly["after_tax_value"]
                performance_tab, drawdown_tab, details_tab, returns_tab = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
                with performance_tab:
                    render_analysis_chart(px.line(curves, title="Proxy blend equity curve"), use_container_width=True)
                units = unit_curves(result, {blend_label:"pre_tax_value", benchmark_label:"benchmark_value", **({blend_after_label:"after_tax_value"} if tax_enabled else {})}, initial)
                with drawdown_tab:
                    render_analysis_chart(px.line(units.div(units.cummax().clip(lower=initial)).sub(1), title="Proxy blend drawdown"), use_container_width=True)
                with details_tab:
                    st.subheader("Performance and tax details")
                    add_test_dates(summary, result)
                    proxy_percentage_rows = [row for row in ["CAGR", "Total return", "Maximum drawdown", "Annualized volatility", "Worst 5-year rolling CAGR", "Best month", "Worst month"] if row in summary.index]
                    proxy_numeric_rows = [row for row in ["Final value", "Total contributed", "Investment gain", "Allocation changes", "Average changes/year"] if row in summary.index]
                    st.dataframe(summary.style.format("{:.2%}", subset=pd.IndexSlice[proxy_percentage_rows, :]).format("{:.2f}", subset=pd.IndexSlice[proxy_numeric_rows, :]), use_container_width=True)
                    st.caption(f"Realized-gain tax events recorded: {len(result.tax_events)}.")
                    if tax_enabled:
                        st.download_button("Download portfolio tax ledger", result.tax_events.to_csv(index=False).encode(), "deep_history_portfolio_tax_ledger.csv", "text/csv", key="deep_blend_tax_download")
                        if result.audit is not None:
                            st.download_button("Download modeled portfolio transactions", result.audit.to_csv(index=False).encode(), "deep_history_portfolio_transactions.csv", "text/csv", key="deep_blend_audit_download")
                annual = pd.DataFrame({blend_label: annual_returns(result.monthly["pre_tax_monthly_return"]), benchmark_label: annual_returns(result.monthly["benchmark_monthly_return"])})
                monthly_returns = pd.DataFrame({blend_label: result.monthly["pre_tax_monthly_return"], benchmark_label: result.monthly["benchmark_monthly_return"]})
                if tax_enabled:
                    annual[blend_after_label] = annual_returns(result.monthly["after_tax_monthly_return"])
                    monthly_returns[blend_after_label] = result.monthly["after_tax_monthly_return"]
                with returns_tab:
                    annual_tab, monthly_tab = st.tabs(["Annual", "Monthly"])
                    with annual_tab:
                        st.dataframe(annual.style.format("{:.2%}"), use_container_width=True)
                    with monthly_tab:
                        st.dataframe(monthly_returns.style.format("{:.2%}"), use_container_width=True)
                render_deep_history_rolling_returns(monthly_returns, "deep_proxy_blend")
        except (ValueError, KeyError, OSError) as exc:
            title_column.title("Deep History / Proxy backtest")
            st.error(str(exc))
        st.stop()

if page == "Signals":
    with workspace_setup:
        model_name = model_selector("signals", implementation_dropdown=True)
    st.session_state["signals_model_name"] = model_name
if page == "Rules":
    model_name = model_selector("rules", "Choose model")
if page == "Research":
    with workspace_setup:
        model_name = model_selector("research", "Model", implementation_dropdown=True)
    st.session_state["research_model_name"] = model_name

backtest_mode = st.session_state["backtest_mode"]
strategy = MODEL_OPTIONS[model_name]()
model_definition = definition_for_label(model_name)
research_profile = profile_for(strategy)
if page in {"Backtest", "Rules"} and backtest_mode == "Single strategy" and not getattr(strategy, "backtest_available", True):
    title_column.title(strategy.name)
    st.info("Signals and Portfolio use the unchanged USD Compass inputs and map the final holdings to Israeli securities. Backtesting is unavailable until reliable historical prices for those Israeli execution securities are configured.")
    st.stop()
if page == "Research" and research_profile is None:
    title_column.title("Research")
    st.info(research_unavailable_reason(strategy) or f"{strategy.name} does not yet declare a validation profile. Add one beside the strategy implementation before running research validation.")
    st.stop()
if page == "Research" and not getattr(strategy, "backtest_available", True):
    title_column.title("Research")
    st.info(f"{strategy.name} has a validation profile, but its executable historical-price data is not available for research backtests yet.")
    st.stop()
benchmark_asset = getattr(strategy, "benchmark_asset", "SPY")
data_assets = tuple(dict.fromkeys((*getattr(strategy, "data_assets", ASSETS), benchmark_asset)))
benchmark_label = f"{benchmark_asset} buy-and-hold"

try:
    ticker_map = parse_ticker_map(ticker_text, YAHOO_ASSETS)
except (ValueError, TypeError) as exc:
    st.error(str(exc))
    st.stop()

substitution_mode = "Original"
yahoo_substitutions: dict[str, str] = {}
tase_substitutions: dict[str, str] = {}
if page == "Backtest" and backtest_mode == "Single strategy" and not getattr(strategy, "execution_timing", "") == "next-session-close":
    substitutable_assets = tuple(asset for asset in data_assets if asset not in (*FRED_ASSETS, OECD_CLI_DIFFUSION_ASSET))
    with backtest_configuration:
        st.divider()
        substitution_mode = st.segmented_control(
            "Asset sources",
            ("Original", "Israeli defaults", "Custom"),
            default="Original",
            key="substitution_mode",
            help="Original preserves published inputs. Israeli defaults use available locally traded TASE implementations. Custom lets you select Yahoo Finance tickers or numeric TASE security IDs for individual asset roles.",
        )
        if substitution_mode == "Israeli defaults":
            for asset in substitutable_assets:
                security_id = ISRAEL_DEFAULT_TASE_SUBSTITUTIONS.get(asset)
                if security_id:
                    tase_substitutions[asset] = security_id
            mapped = [f"{asset} -> TASE {security_id}" for asset, security_id in tase_substitutions.items()]
            unmapped = [asset for asset in substitutable_assets if asset not in tase_substitutions]
            if mapped:
                st.success("Israeli defaults: " + ", ".join(mapped))
            if unmapped:
                st.info("No Israeli default is configured for: " + ", ".join(unmapped) + ". Those roles keep their original data.")
            st.caption("Defaults are practical local implementations, not claims of identical exposures or returns. Public TASE history can be materially shorter than Yahoo history.")
        elif substitution_mode == "Custom":
            st.caption(
                "Choose the data source for each role. A TASE entry is a numeric security ID, not an index code. The strategy rules remain unchanged, but the selected source replaces that role's price history."
            )
            for asset in substitutable_assets:
                source_column, kind_column, replacement_column = st.columns((1, 1.05, 1.4))
                with source_column:
                    baseline = ticker_map.get(asset, f"TASE {TASE_ISRAEL_ASSET_IDS.get(asset, asset)}")
                    st.text_input(f"{asset} original", value=baseline, disabled=True, key=f"published_ticker_{asset}")
                with kind_column:
                    source_kind = st.selectbox("Source", ("Original", "Yahoo Finance", "TASE security"), key=f"substitution_source_{model_name}_{asset}", label_visibility="collapsed")
                with replacement_column:
                    if source_kind == "Yahoo Finance":
                        replacement = st.text_input(f"{asset} Yahoo ticker", placeholder="Example: EFA", key=f"substitution_yahoo_{model_name}_{asset}").strip().upper()
                    elif source_kind == "TASE security":
                        replacement = st.text_input(f"{asset} TASE security ID", placeholder="Example: 1159250", key=f"substitution_tase_{model_name}_{asset}").strip()
                    else:
                        replacement = ""
                        st.caption("Keep original")
                if source_kind == "Yahoo Finance" and replacement:
                    yahoo_substitutions[asset] = replacement
                elif source_kind == "TASE security" and replacement:
                    tase_substitutions[asset] = replacement
            if tase_substitutions and any(not identifier.isdigit() for identifier in tase_substitutions.values()):
                st.error("Each custom TASE security ID must contain digits only.")
                st.stop()
            chosen = [*(f"{asset} -> Yahoo {ticker}" for asset, ticker in yahoo_substitutions.items()), *(f"{asset} -> TASE {identifier}" for asset, identifier in tase_substitutions.items())]
            if chosen:
                st.success("Custom sources: " + ", ".join(chosen))
            else:
                st.info("Select at least one Yahoo ticker or TASE security ID, or choose Original mode.")

@st.cache_data(ttl=3600, show_spinner="Downloading Yahoo Finance price history...")
def load_data(source_items: tuple[tuple[str, str], ...]):
    return download_yahoo_prices(dict(source_items))


@st.cache_data(ttl=3600, show_spinner="Downloading actual adjusted US V3 prices...")
def load_strict_us_data(source_items, strict_assets):
    sources = dict(source_items)
    if any(sources.get(asset) != asset for asset in strict_assets):
        raise ValueError("US-signals/TASE variants require original US tickers; signal ticker proxies are not enabled.")
    return download_yahoo_prices(sources, require_adjusted_assets=strict_assets)


@st.cache_data(ttl=3600, show_spinner="Downloading daily closing and opening prices...")
def load_daily_bars(source_items: tuple[tuple[str, str], ...]):
    return download_yahoo_daily_bars(dict(source_items))


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Downloading FRED macro data...")
def load_fred_data():
    return download_fred_series(FRED_ASSETS)


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Downloading OECD CLI macro data...")
def load_oecd_cli_data():
    return download_oecd_cli_diffusion()


def assets_for_models(model_labels: list[str] | tuple[str, ...], include_spy_benchmark: bool = False, include_research_proxies: bool = False) -> tuple[str, ...]:
    """Return only the histories needed by the active screen's selected models."""
    assets: list[str] = []
    for label in model_labels:
        strategy_class = MODEL_OPTIONS[label]
        assets.extend(getattr(strategy_class, "data_assets", ASSETS))
        benchmark = getattr(strategy_class, "benchmark_asset", "SPY")
        assets.append(benchmark)
        if include_research_proxies:
            profile = profile_for(strategy_class())
            if profile is not None:
                assets.extend(proxy.proxy_asset for proxy in profile.proxy_substitutions)
    if include_spy_benchmark:
        assets.append("RVOL_SPY_IL" if model_labels and all(definition_for_label(label).execution_currency == "ILS" for label in model_labels) and any(getattr(MODEL_OPTIONS[label], "execution_frequency", "monthly") == "daily" for label in model_labels) else "SPY")
    return tuple(dict.fromkeys(assets))


def selected_sleeve_labels(sleeves: list[dict[str, object]], prefix: str) -> list[str]:
    """Include a sleeve's pending widget selection before its UI is rendered."""
    labels: list[str] = []
    for sleeve in sleeves:
        fallback = str(sleeve["model"])
        definition = definition_for_label(fallback)
        sleeve_prefix = f"{prefix}_{sleeve['id']}"
        try:
            selected_strategy = st.session_state.get(f"{sleeve_prefix}_strategy", definition.strategy)
            available_variants = variants(selected_strategy)
            selected_variant = st.session_state.get(f"{sleeve_prefix}_variant", definition.variant)
            if selected_variant not in available_variants:
                selected_variant = available_variants[0]
            available_implementations = implementations(selected_strategy, selected_variant)
            selected_implementation = st.session_state.get(f"{sleeve_prefix}_implementation", definition.implementation)
            if selected_implementation not in available_implementations:
                selected_implementation = available_implementations[0]
            label = resolve(
                selected_strategy, selected_variant, selected_implementation,
            ).label
        except ValueError:
            label = fallback
        labels.append(label)
    return labels


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Downloading public TASE/Maya price history...")
def load_tase_data(assets: tuple[str, ...]):
    """Cache closing valuations v2, retaining published no-trade rows for A-RVol."""
    return download_tase_israel_prices(assets)


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Downloading selected TASE security history...")
def load_tase_substitution_data(source_items: tuple[tuple[str, str], ...]):
    """Cache custom TASE security lookups by canonical role and security ID."""
    return download_tase_security_prices(dict(source_items))

if page == "Portfolio":
    active_model_labels = selected_sleeve_labels(st.session_state["portfolio_sleeves"], "portfolio")
elif page == "Today":
    active_model_labels = [sleeve["model"] for sleeve in st.session_state["browser_default_portfolio"]["sleeves"]] if st.session_state.get("browser_default_portfolio") else []
elif page == "Backtest" and backtest_mode == "Portfolio":
    active_model_labels = selected_sleeve_labels(st.session_state["backtest_sleeves"], "backtest_sleeve")
elif page == "Compare":
    with workspace_setup:
        comparison_mode = st.selectbox("Compare", ("Models", "Portfolios"), key="comparison_mode")
        if comparison_mode == "Portfolios":
            library = st.session_state["browser_portfolio_library"]
            selected_portfolio_indices = st.multiselect("Load saved portfolios", range(len(library)), format_func=lambda i: library[i]["name"], key="comparison_saved_portfolios")
            st.caption("Save portfolios on the Portfolio page first. Loading here does not change your default portfolio.")
            portfolio_drift = st.selectbox("Portfolio method", ("Monthly sleeve weight resets", "Initial weights / daily valuation"), key="comparison_portfolio_method") == "Initial weights / daily valuation"
            st.caption("Daily valuation preserves each sleeve's trading schedule and lets weights drift. Required for A-RVol. Monthly resets are for monthly strategies only. USD sleeves only.")
    default_comparison = [model_name if model_name in BACKTEST_MODEL_OPTIONS else next(iter(BACKTEST_MODEL_OPTIONS))]
    default_comparison.append(next(label for label in BACKTEST_MODEL_OPTIONS if label != default_comparison[0]))
    active_model_labels = list(st.session_state.get("compare_models", default_comparison))
    if comparison_mode == "Portfolios":
        active_model_labels = list(dict.fromkeys(s["model"] for i in selected_portfolio_indices for s in library[i]["sleeves"]))
        if len(selected_portfolio_indices) < 2:
            title_column.title("Compare portfolios")
            st.info("Load at least two saved portfolios to compare.")
            st.stop()
else:
    active_model_labels = [model_name]

# Streamlit reruns on every widget interaction.  Keep the expensive market-data
# preparation scoped to the models visible on this screen instead of the full
# catalogue of strategies.
runtime_assets = assets_for_models(
    active_model_labels,
    include_spy_benchmark=(page == "Backtest" and backtest_mode == "Portfolio") or (page == "Compare" and comparison_mode == "Portfolios"),
    include_research_proxies=page == "Research",
)
runtime_yahoo_assets = tuple(asset for asset in runtime_assets if asset in YAHOO_ASSETS)
runtime_tase_assets = tuple(asset for asset in runtime_assets if asset in TASE_ASSETS)
runtime_fred_assets = tuple(asset for asset in runtime_assets if asset in FRED_ASSETS)
needs_oecd = OECD_CLI_DIFFUSION_ASSET in runtime_assets

try:
    execution_opens = None
    exact_gold_assets = {asset for label in active_model_labels
                         for asset in getattr(MODEL_OPTIONS[label], "require_adjusted_assets", ())}
    exact_gold_holdings = {asset for label in active_model_labels
                           if getattr(MODEL_OPTIONS[label], "execution_market", None)
                           for asset in MODEL_OPTIONS[label].execution_assets}
    if any(ticker_map.get(asset) != asset for asset in exact_gold_assets):
        st.error("Gold Cross-Asset requires the original Yahoo ticker sources. Restore the default tickers to continue.")
        st.stop()
    mixed_portfolio_requested = page == "Backtest" and backtest_mode == "Portfolio" and any(getattr(MODEL_OPTIONS[label], "execution_frequency", "monthly") == "daily" for label in active_model_labels)
    needs_open_prices = page == "Backtest" and (mixed_portfolio_requested or (backtest_mode != "Portfolio" and getattr(strategy, "execution_frequency", "monthly") == "daily"))
    needs_open_prices = needs_open_prices or (page == "Compare" and comparison_mode == "Portfolios" and portfolio_drift)
    if active_model_labels and all(definition_for_label(label).execution_currency == "ILS" for label in active_model_labels):
        needs_open_prices = False
    if needs_open_prices:
        downloaded, execution_opens = load_daily_bars(tuple((asset, ticker_map[asset]) for asset in runtime_yahoo_assets))
    else:
        strict_us_assets = tuple(dict.fromkeys(asset for label in active_model_labels
            for asset in adjusted_assets(MODEL_OPTIONS[label])))
        source_items = tuple((asset, ticker_map[asset]) for asset in runtime_yahoo_assets)
        downloaded = (load_strict_us_data(source_items, strict_us_assets) if strict_us_assets
                      else load_data(source_items)) if runtime_yahoo_assets else pd.DataFrame()
except Exception as exc:
    st.error(f"Yahoo Finance download failed: {exc}")
    st.stop()

substitution_downloaded: pd.DataFrame | None = None
if yahoo_substitutions:
    try:
        substituted_tickers = substitution_ticker_map(ticker_map, yahoo_substitutions)
        substitution_downloaded = load_data(
            tuple((asset, substituted_tickers[asset]) for asset in runtime_yahoo_assets)
        )
    except Exception as exc:
        st.error(f"Selected-source Yahoo data download failed: {exc}")
        st.stop()

if runtime_fred_assets:
    try:
        fred_prices = load_fred_data()
        fred_warning: str | None = None
    except Exception as exc:
        # FRED is required only by Inflation Compass; keep existing models usable.
        fred_warning = str(exc)
        fred_prices = pd.DataFrame(columns=FRED_ASSETS, dtype=float)
else:
    fred_prices, fred_warning = pd.DataFrame(), None

if needs_oecd:
    try:
        oecd_prices = load_oecd_cli_data()
        oecd_warning: str | None = None
    except Exception as exc:
        oecd_warning = str(exc)
        oecd_prices = pd.DataFrame(columns=[OECD_CLI_DIFFUSION_ASSET], dtype=float)
else:
    oecd_prices, oecd_warning = pd.DataFrame(), None

tase_warning: str | None = None
if runtime_tase_assets:
    try:
        tase_prices, tase_metadata = load_tase_data(runtime_tase_assets)
        tase_prices = tase_prices.reindex(columns=runtime_tase_assets)
        tase_metadata = tase_metadata.reindex(runtime_tase_assets)
    except TaseDataError as exc:
        # Do not take down US models if the public TASE/Maya site is unavailable.
        # CSV uploads remain a deliberate, visible fallback for the Israel model.
        tase_warning = str(exc)
        tase_prices = pd.DataFrame(columns=runtime_tase_assets, dtype=float)
        tase_metadata = pd.DataFrame(
            {"source": "TASE/Maya via tasekit (unavailable)", "identifier": [TASE_ISRAEL_ASSET_IDS[asset] for asset in runtime_tase_assets], "price_field": "Unavailable"},
            index=pd.Index(runtime_tase_assets, name="asset"),
        )
else:
    tase_prices = pd.DataFrame()
    tase_metadata = pd.DataFrame(columns=["source", "identifier", "price_field"])

substitution_tase_prices: pd.DataFrame | None = None
if tase_substitutions:
    try:
        substitution_tase_prices, _ = load_tase_substitution_data(tuple(tase_substitutions.items()))
    except TaseDataError as exc:
        st.error(f"TASE substitution data failed: {exc}")
        st.stop()

replacements = st.session_state["uploaded_replacements"].copy()
if page == "Backtest":
    replacements = {}
    for upload in uploads or []:
        try:
            asset = upload_asset_from_filename(upload.name, ALL_MODEL_ASSETS)
            if asset in replacements:
                raise ValueError(f"More than one upload targets {asset}; upload only one replacement file per canonical role.")
            replacements[asset] = read_uploaded_csv(upload.getvalue(), asset)
        except ValueError as exc:
            st.error(str(exc))
    st.session_state["uploaded_replacements"] = replacements
downloaded_all = downloaded.join(tase_prices, how="outer").join(fred_prices, how="outer").join(oecd_prices, how="outer")
if (set(replacements).intersection(exact_gold_assets | exact_gold_holdings)
        or (getattr(strategy, "execution_market", None) and (yahoo_substitutions or tase_substitutions))):
    st.error("Gold Cross-Asset uses original signal and execution histories. Remove substitutions and replacement files for this model.")
    st.stop()
all_prices = combine_replacements(downloaded_all, replacements, runtime_assets)
if any(getattr(MODEL_OPTIONS[label], "signal_calendar", None) == "XNYS" for label in active_model_labels):
    if set(replacements).intersection(("QQQ", "SPY", "HYG", "LQD", "TQQQ", "QLD", "BIL")):
        st.error("US signal CSV replacements are not enabled for the exact US V3 / TASE variants. Use original adjusted US data.")
        st.stop()
if needs_open_prices and set(replacements).intersection(runtime_assets):
    st.error("Next-open A-RVol backtests require opening and closing prices from the same source. Close-only CSV replacements cannot be used; remove these uploads or select a Yahoo ticker source.")
    st.stop()
substitution_all_prices: pd.DataFrame | None = None
if substitution_downloaded is not None or substitution_tase_prices is not None:
    substitution_all_prices = all_prices.copy()
    for asset in yahoo_substitutions:
        # Assign by index rather than replacing the full frame: macro, TASE,
        # and uploaded CSV inputs remain identical in both comparison runs.
        substitution_all_prices[asset] = substitution_downloaded[asset]
    if substitution_tase_prices is not None:
        for asset in tase_substitutions:
            substitution_all_prices[asset] = substitution_tase_prices[asset]
source_metadata = pd.DataFrame(
    {
        "source": "Yahoo Finance",
        "identifier": [ticker_map[asset] for asset in runtime_yahoo_assets],
        "price_field": "Adj Close (Close fallback)",
    },
    index=pd.Index(runtime_yahoo_assets, name="asset"),
)
source_metadata = pd.concat([source_metadata, tase_metadata]).reindex(runtime_assets)
for asset in declared_proxy_assets().intersection(runtime_yahoo_assets):
    source_metadata.loc[asset, "source"] = "Yahoo Finance — declared proxy"
    source_metadata.loc[asset, "price_field"] = "Adjusted close for proxy ETF"
for asset in price_only_yahoo_assets().intersection(runtime_yahoo_assets):
    source_metadata.loc[asset, "source"] = "Yahoo Finance — price index"
    source_metadata.loc[asset, "price_field"] = "Close only — price return, not total return"
for _label in active_model_labels:
    if getattr(MODEL_OPTIONS[_label], "signal_calendar", None) == "XNYS":
        source_metadata.loc[list(MODEL_OPTIONS[_label].us_data_assets), "price_field"] = "Required adjusted close; no raw Close fallback"
for asset in runtime_fred_assets:
    source_metadata.loc[asset] = {"source": "FRED", "identifier": asset, "price_field": "Daily observation"}
if needs_oecd:
    source_metadata.loc[OECD_CLI_DIFFUSION_ASSET] = {"source": "OECD SDMX", "identifier": "CLI diffusion (dynamic country panel)", "price_field": "Monthly observation; one-month lag"}
for asset in replacements:
    source_metadata.loc[asset] = {"source": "User CSV replacement", "identifier": asset, "price_field": "Adj Close or Close"}

# These plain holdings do not acquire or silently splice proxy histories.
# Replacements cannot be certified as actual fund prices, so flag them wherever
# they are used and include the same classification in downloadable metadata.
plain_holding_assets = tuple(asset for label in active_model_labels
    if getattr(MODEL_OPTIONS[label], "actual_history_only", False)
    for asset in MODEL_OPTIONS[label].data_assets)
if plain_holding_assets:
    from haa.tase_data import plain_holding_provenance
    holding_provenance = plain_holding_provenance(source_metadata, plain_holding_assets, replacements, declared_proxy_assets())
    st.caption("Plain buy-and-hold assets use their configured available price history only; no automatic proxy extension or pre-fund splice. Declared proxies and price-only index histories are labelled.")
    for asset, row in holding_provenance.iterrows():
        if row.history_kind != "Actual fund history":
            st.warning(f"{asset}: {row.history_kind}. Any stand-in or pre-fund period belongs to the selected replacement/source, not verified actual fund history.")
        elif row.price_field in {"Published ETF NAV", "End-of-day close"}:
            st.warning(f"{asset}: using {row.price_field}; dividend/distribution-adjusted total return is not verified.")
    with st.expander("Plain buy-and-hold history sources"):
        st.dataframe(holding_provenance, hide_index=False)
        st.download_button("Download buy-and-hold history sources CSV", holding_provenance.to_csv().encode("utf-8"), "plain_holdings_history_sources.csv", "text/csv")

if page == "Backtest" and backtest_mode == "Portfolio":
    with workspace_results:
        percentage_rows = ["CAGR", "Total return", "Maximum drawdown", "Annualized volatility", "Best month", "Worst month", "Annual turnover"]
        ratio_rows = ["Sharpe", "Sortino", "Calmar"]
        numeric_rows = ["Final value", "Total contributed", "Investment gain", "Allocation changes", "Average changes/year"]
        portfolio_sleeves = st.session_state["backtest_sleeves"]
        portfolio_weight_total = total_weight(portfolio_sleeves)
        if abs(portfolio_weight_total - 100.0) > 1e-9 or any(float(sleeve["weight"]) <= 0 for sleeve in portfolio_sleeves):
            title_column.title("Portfolio backtest")
            st.info("Set one or more positive sleeve weights totaling exactly 100% to run the portfolio backtest.")
            st.stop()
        try:
            portfolio_inputs = {}
            portfolio_benchmark_asset = "RVOL_SPY_IL" if mixed_portfolio_requested and all(definition_for_label(sleeve["model"]).execution_currency == "ILS" for sleeve in portfolio_sleeves) else "SPY"
            for sleeve in portfolio_sleeves:
                sleeve_name = sleeve["model"]
                sleeve_key = f"{sleeve_name} ({sleeve['id']})"
                sleeve_strategy = MODEL_OPTIONS[sleeve_name]()
                if not getattr(sleeve_strategy, "backtest_available", True):
                    raise ValueError(f"{sleeve_name} is not available for backtesting.")
                sleeve_assets = tuple(dict.fromkeys((*getattr(sleeve_strategy, "data_assets", ASSETS), portfolio_benchmark_asset)))
                sleeve_daily = all_prices.loc[:, sleeve_assets]
                sleeve_market_assets = tuple(dict.fromkeys((*getattr(sleeve_strategy, "market_data_assets", sleeve_assets), portfolio_benchmark_asset)))
                sleeve_monthly, sleeve_decision_monthly = monthly_strategy_input(sleeve_daily, sleeve_market_assets)
                sleeve_decision_prices = sleeve_daily if getattr(sleeve_strategy, "uses_daily_signals", False) else sleeve_decision_monthly
                portfolio_inputs[sleeve_key] = (float(sleeve["weight"]) / 100, ModelInput(
                    sleeve_key, sleeve_strategy.decisions(sleeve_decision_prices), sleeve_monthly, sleeve_daily, portfolio_benchmark_asset,
                    execution_opens, definition_for_label(sleeve_name).execution_currency
                ))
            if any(model.decisions.attrs.get("full_coverage_assets") for _, model in portfolio_inputs.values()):
                ranges = [
                    execution_bounds(model.decisions, model.daily_prices, model.benchmark_asset)
                    if model.decisions.attrs.get("monthly_execution_market")
                    else common_monthly_period(model.monthly_prices)
                    for _, model in portfolio_inputs.values()
                ]
                if any(first is None or last is None for first, last in ranges):
                    raise ValueError("The selected sleeves have no common executable holding periods.")
                portfolio_start_min = max(first for first, _ in ranges).date()
                portfolio_end_max = min(last for _, last in ranges).date()
                if portfolio_start_min > portfolio_end_max:
                    raise ValueError("The selected sleeves have no common executable holding periods.")
            else:
                preliminary_portfolio = run_portfolio_backtest(
                    portfolio_inputs, initial, transaction_cost=cost_pct, tax_enabled=tax_enabled, tax_rate=tax_rate, **backtest_extra
                )
                portfolio_start_min = preliminary_portfolio.common_index.min().date()
                portfolio_end_max = preliminary_portfolio.common_index.max().date()
        except (ValueError, KeyError) as exc:
            title_column.title("Portfolio backtest")
            st.error(str(exc))
            st.stop()

        saved_portfolio_start = st.session_state.get("portfolio_backtest_start", portfolio_start_min)
        saved_portfolio_end = st.session_state.get("portfolio_backtest_end", portfolio_end_max)
        portfolio_start = min(max(saved_portfolio_start, portfolio_start_min), portfolio_end_max)
        portfolio_end = min(max(saved_portfolio_end, portfolio_start_min), portfolio_end_max)
        if portfolio_start > portfolio_end:
            portfolio_start = portfolio_start_min
        with backtest_configuration:
            st.caption(f"Common executable holding periods: {portfolio_start_min} to {portfolio_end_max}. The start date reflects the shortest available sleeve history.")
            portfolio_start = st.date_input("Portfolio backtest start", value=portfolio_start, min_value=portfolio_start_min, max_value=portfolio_end_max)
            portfolio_end = st.date_input("Portfolio backtest end", value=portfolio_end, min_value=portfolio_start_min, max_value=portfolio_end_max)
        st.session_state.update({"portfolio_backtest_start": portfolio_start, "portfolio_backtest_end": portfolio_end})
        try:
            portfolio_result = run_portfolio_backtest(
                portfolio_inputs,
                initial,
                transaction_cost=cost_pct,
                tax_enabled=tax_enabled,
                tax_rate=tax_rate,
                start=pd.Timestamp(portfolio_start),
                end=pd.Timestamp(portfolio_end),
                **backtest_extra,
            )
        except ValueError as exc:
            title_column.title("Portfolio backtest")
            st.error(str(exc))
            st.stop()

        title_column.title("Portfolio backtest")
        mixed_daily = portfolio_result.daily is not None
        if mixed_daily:
            mode = backtest_extra.get("sleeve_rebalance_mode", "none")
            if mode == "none":
                st.caption("Initial sleeve weights only: no transfers or monthly resets between sleeves. Israel sleeves execute at next-session closing/NAV prices; US A-RVol executes at the next open. Monthly sleeves execute at next-session close. Portfolio values are marked daily at the close.")
            elif mode == "rvol_cap":
                st.caption("Quarterly RVol-cap review: when the selected sleeve exceeds its cap at quarter-end, it is reset to the chosen target and the other sleeves receive the proceeds in their target proportions.")
            else:
                st.caption("Annual target-weight reset: all sleeves are restored to their starting target weights at each calendar year-end close.")
            st.caption("Fees apply per actual buy/sell side. Strategy taxes use each sleeve's own ledger; transfer taxes are a sleeve-level realized-gain approximation, without cross-sleeve loss offsets, FX/indexation, or terminal liquidation. All sleeves must share one execution currency and calendar; no USD/ILS conversion is assumed.")
            st.download_button("Download daily portfolio NAV", portfolio_result.daily.to_csv().encode("utf-8"), "mixed_portfolio_daily_nav.csv", "text/csv")
            st.download_button("Download daily sleeve NAV", portfolio_result.sleeve_nav.to_csv().encode("utf-8"), "mixed_portfolio_sleeve_nav.csv", "text/csv")
            st.download_button("Download sleeve executions", portfolio_result.audit.to_csv(index=False).encode("utf-8"), "mixed_portfolio_executions.csv", "text/csv")
            if tax_enabled:
                st.download_button("Download sleeve tax events", portfolio_result.tax_events.to_csv(index=False).encode("utf-8"), "mixed_portfolio_tax_events.csv", "text/csv")
        else:
            st.caption("Monthly sleeve rebalancing resets sleeve weights to targets at each month-end and uses only shared available history.")
        st.caption(f"Holding periods: {portfolio_result.common_index.min().date()} through {portfolio_result.common_index.max().date()}. SPY is the buy-and-hold benchmark.")
        portfolio_label = "Portfolio pre-tax"
        portfolio_after_tax_label = "Portfolio after-tax"
        benchmark_label = "Tachlit S&P 500 (1144385) buy-and-hold" if portfolio_benchmark_asset == "RVOL_SPY_IL" else "SPY buy-and-hold"
        portfolio_metric = lambda column: backtest_result_metrics(portfolio_result, column, initial)
        summary = pd.DataFrame({
            portfolio_label: portfolio_metric("pre_tax_value"),
            benchmark_label: portfolio_metric("benchmark_value"),
        })
        if tax_enabled:
            summary.insert(1, portfolio_after_tax_label, portfolio_metric("after_tax_value"))
        portfolio_percentage_rows = [row for row in percentage_rows if row in summary.index]
        portfolio_numeric_rows = [row for row in ratio_rows + numeric_rows if row in summary.index]
        styled_summary = summary.style.format("{:.2%}", subset=pd.IndexSlice[portfolio_percentage_rows, :]).format("{:.2f}", subset=pd.IndexSlice[portfolio_numeric_rows, :])
        st.subheader("Results")
        result_columns = st.columns(4 if tax_enabled else 3)
        result_columns[0].metric("Portfolio CAGR", f"{summary.loc['CAGR', portfolio_label]:.2%}")
        if tax_enabled:
            result_columns[1].metric("After-tax CAGR", f"{summary.loc['CAGR', portfolio_after_tax_label]:.2%}", delta=f"{summary.loc['CAGR', portfolio_after_tax_label] - summary.loc['CAGR', portfolio_label]:+.2%}")
            result_columns[2].metric("Pre-tax final value", f"{summary.loc['Final value', portfolio_label]:,.0f}")
            result_columns[3].metric("After-tax final value", f"{summary.loc['Final value', portfolio_after_tax_label]:,.0f}")
        else:
            result_columns[1].metric("Maximum drawdown", f"{summary.loc['Maximum drawdown', portfolio_label]:.2%}")
            result_columns[2].metric("Final value", f"{summary.loc['Final value', portfolio_label]:,.0f}")
        portfolio_nav = portfolio_result.daily if mixed_daily else portfolio_result.monthly
        curves = pd.DataFrame({portfolio_label: portfolio_nav["pre_tax_value"], benchmark_label: portfolio_nav["benchmark_value"]})
        if tax_enabled:
            curves.insert(1, portfolio_after_tax_label, portfolio_nav["after_tax_value"])
        performance_tab, drawdown_tab, details_tab, returns_tab = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
        with performance_tab:
            render_analysis_chart(px.line(curves, title="Equity curve"), use_container_width=True)
        units = unit_curves(portfolio_result, {portfolio_label:"pre_tax_value", benchmark_label:"benchmark_value", **({portfolio_after_tax_label:"after_tax_value"} if tax_enabled else {})}, initial)
        with drawdown_tab:
            render_analysis_chart(px.line(units.div(units.cummax().clip(lower=initial)).sub(1), title="Drawdown"), use_container_width=True)
        with details_tab:
            st.subheader("Full performance table")
            add_test_dates(summary, portfolio_result)
            st.dataframe(styled_summary, use_container_width=True)
        with details_tab:
            st.subheader("Selected sleeves")
            if backtest_extra.get("monthly_contribution") or backtest_extra.get("fixed_fee"):
                st.caption("Aggregate returns exclude deposits and include order fees. Monthly-only per-sleeve statistics are before portfolio-level fees; orders are counted separately by sleeve, even when sleeves hold the same ETF.")
            sleeve_summary = pd.DataFrame([
                {"Sleeve": sleeve["model"], "Initial weight" if mixed_daily else "Target weight": sleeve["weight"] / 100,
                 "CAGR": performance_metrics((1 + portfolio_result.sleeve_returns[f"{sleeve['model']} ({sleeve['id']})"]).cumprod() * initial, initial).get("CAGR"),
                 "Total return": performance_metrics((1 + portfolio_result.sleeve_returns[f"{sleeve['model']} ({sleeve['id']})"]).cumprod() * initial, initial).get("Total return")}
                for sleeve in portfolio_sleeves
            ])
            if mixed_daily:
                sleeve_summary["Ending weight (pre-tax)"] = [portfolio_result.sleeve_nav[f"{s['model']} ({s['id']})"].iloc[-1] / portfolio_result.daily.pre_tax_value.iloc[-1] for s in portfolio_sleeves]
                elapsed_years = max((portfolio_result.daily.index[-1] - portfolio_result.daily.index[0]).days + 6.5 / 24, 6.5 / 24) / 365.25
                if not backtest_extra.get("monthly_contribution"):
                    sleeve_summary["CAGR"] = [(portfolio_result.sleeve_nav[f"{s['model']} ({s['id']})"].iloc[-1] / (initial * float(s['weight']) / 100)) ** (1 / elapsed_years) - 1 for s in portfolio_sleeves]
            st.dataframe(sleeve_summary.style.format({"Initial weight" if mixed_daily else "Target weight": "{:.2%}", "Ending weight (pre-tax)": "{:.2%}", "CAGR": "{:.2%}", "Total return": "{:.2%}"}), use_container_width=True, hide_index=True)
        annual = pd.DataFrame({portfolio_label: annual_returns(portfolio_result.monthly["pre_tax_monthly_return"]), benchmark_label: annual_returns(portfolio_result.monthly["benchmark_monthly_return"])})
        monthly_returns = pd.DataFrame({portfolio_label: portfolio_result.monthly["pre_tax_monthly_return"], benchmark_label: portfolio_result.monthly["benchmark_monthly_return"]})
        if tax_enabled:
            annual.insert(1, portfolio_after_tax_label, annual_returns(portfolio_result.monthly["after_tax_monthly_return"]))
            monthly_returns.insert(1, portfolio_after_tax_label, portfolio_result.monthly["after_tax_monthly_return"])
        with returns_tab:
            history_tab, monthly_tab = st.tabs(["Annual", "Monthly"])
            with history_tab:
                st.dataframe(annual.style.format("{:.2%}"), use_container_width=True)
            with monthly_tab:
                st.dataframe(monthly_returns.style.format("{:.2%}"), use_container_width=True)
        st.stop()
if page in {"Backtest", "Research", "Rules"}:
    prices = all_prices.loc[:, data_assets]
    market_data_assets = tuple(dict.fromkeys((*getattr(strategy, "market_data_assets", data_assets), benchmark_asset)))
    monthly, monthly_decision_input = monthly_strategy_input(prices, market_data_assets)
    substitution_prices: pd.DataFrame | None = None
    substitution_monthly: pd.DataFrame | None = None
    substitution_decision_input: pd.DataFrame | None = None
    all_monthly = to_month_end(all_prices)
    ranges = date_ranges(prices)
    common_start, common_end = common_monthly_period(monthly)
    if getattr(strategy, "execution_market", None):
        try:
            common_start, common_end = execution_bounds(strategy.decisions(prices), prices, benchmark_asset)
        except ValueError as exc:
            st.error(str(exc))
            st.stop()

    if substitution_all_prices is not None:
        if getattr(strategy, "execution_frequency", "monthly") == "daily":
            st.error("Daily RVol Shifter currently supports Original assets only. Substitution comparisons require separate daily-history alignment and are not enabled.")
            st.stop()
        substitution_prices = substitution_all_prices.loc[:, data_assets]
        substitution_monthly, substitution_decision_input = monthly_strategy_input(substitution_prices, market_data_assets)
        substitution_common_start, substitution_common_end = common_monthly_period(substitution_monthly)
        if substitution_common_start is None or substitution_common_end is None:
            st.error("The substituted assets have no common month-end history. Choose replacements with overlapping price history.")
            st.stop()
        # Both versions must use the same completed holding periods. This prevents
        # a newer replacement ETF from giving either result a different sample.
        if common_start is not None and common_end is not None:
            common_start = max(common_start, substitution_common_start)
            common_end = min(common_end, substitution_common_end)

    if common_start is None or common_end is None or common_start > common_end:
        if isinstance(strategy, HAASimpleIsrael) and tase_warning:
            st.error(f"HAA-Simple Israel has no common month-end observations because its public TASE/Maya data source is unavailable. {tase_warning}")
        else:
            st.error("The selected model assets have no common month-end observations. Check the data sources or upload compatible CSV histories.")
        st.stop()
    if getattr(strategy, "execution_frequency", "monthly") == "daily":
        try:
            daily_available_decisions = strategy.decisions(prices)
        except ValueError as exc:
            st.error(str(exc))
            st.stop()
        if daily_available_decisions.empty:
            st.error("Insufficient daily warm-up and actual ETF history for this strategy.")
            st.stop()
        if getattr(strategy, "signal_calendar", None) == "XNYS":
            from haa.cross_market_daily import market_frame, tase_execution_schedule
            local_sessions = market_frame(prices, strategy.execution_assets, "TASE").loc[:daily_available_decisions.attrs['completed_through']].dropna().index
            executable = tase_execution_schedule(daily_available_decisions, local_sessions)
            common_start = min(executable) if executable else None
        else:
            common_start = first_trading_day_after(prices, daily_available_decisions.index.min(), strategy.data_assets)
        common_end = daily_available_decisions.attrs["completed_through"]
        if daily_available_decisions.attrs.get("pending_price_dates"):
            st.caption(f"Latest fund prices are still pending. Backtest history stops at the last complete session: {common_end.date()}.")
        if common_start is None or common_start > common_end:
            st.error("No completed post-signal execution session is available.")
            st.stop()
    start = st.session_state.get("start", common_start.date())
    execution_end_limit = common_end.date() if getattr(strategy, "execution_market", None) else prices.index.max().date()
    if getattr(strategy, "execution_frequency", "monthly") == "daily":
        execution_end_limit = common_end.date()
    if substitution_prices is not None:
        execution_end_limit = min(execution_end_limit, substitution_prices.index.max().date())
    end = st.session_state.get("end", execution_end_limit)
    # A model can have a shorter history than the previously configured model.
    # Keep saved backtest dates valid when returning to its configuration page.
    start = min(max(start, common_start.date()), common_end.date())
    end = min(max(end, common_start.date()), execution_end_limit)
    if start > end:
        start = common_start.date()
    if page == "Backtest":
        with backtest_configuration:
            data_frequency = "daily execution" if getattr(strategy, "execution_frequency", "monthly") == "daily" else "monthly"
            st.caption(f"Common {data_frequency} data: {common_start.date()} to {common_end.date()}")
            with st.expander("Data & validation"):
                st.caption("Available adjusted-price history for the assets required by the selected model.")
                st.dataframe(ranges, use_container_width=True, hide_index=True)
                st.caption(f"Actual common {data_frequency} data period: {common_start.date()} through {common_end.date()}.")
            start = st.date_input("Backtest start (holding-period end)", value=start, min_value=common_start.date(), max_value=common_end.date())
            end = st.date_input("Backtest end (holding-period execution date)", value=end, min_value=common_start.date(), max_value=execution_end_limit)
        st.session_state.update({"start": start, "end": end})

    decision_prices = prices if getattr(strategy, "uses_daily_signals", False) else monthly_decision_input
    try:
        if getattr(strategy, "signal_calendar", None) == "XNYS":
            reference_cash_start = False
            if page == "Backtest":
                with backtest_configuration:
                    reference_cash_start = st.checkbox("Reference replay: restart V3 in cash at backtest start", value=False, key="us_tase_cash_replay")
                    st.caption("Keeps prior indicator warm-up. Reference uses a different, unverified December month-end reset and FIFO/spread/final-sale accounting; its taxable CAGR is not a match target.")
            decisions = strategy.decisions(decision_prices, cash_start=start if reference_cash_start else None)
        else:
            decisions = strategy.decisions(decision_prices)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    if decisions.empty:
        st.error(f"Insufficient history for {strategy.name}.")
        st.stop()
    substitution_decisions: pd.DataFrame | None = None
    if substitution_prices is not None and substitution_monthly is not None and substitution_decision_input is not None:
        substitution_signal_prices = substitution_prices if getattr(strategy, "uses_daily_signals", False) else substitution_decision_input
        substitution_decisions = strategy.decisions(substitution_signal_prices)
        if substitution_decisions.empty:
            st.error(f"Insufficient history for the substituted {strategy.name} run.")
            st.stop()
    first_signal = decisions.index.min()
    try:
        result = run_backtest(decisions, monthly, initial, cost_pct, tax_enabled, tax_rate, pd.Timestamp(start), pd.Timestamp(end), daily_prices=prices, benchmark_asset=benchmark_asset, daily_open_prices=execution_opens, trading_fees=getattr(strategy, "default_trading_fees", None), **backtest_extra)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    if getattr(strategy, "actual_history_only", False):
        provenance = holding_provenance.loc[strategy.holding_asset]
        for field in ("source", "identifier", "price_field", "history_kind", "automatic_proxy_extension"):
            result.audit[f"history_{field}"] = provenance[field]
    substitution_result = None
    if substitution_decisions is not None and substitution_monthly is not None and substitution_prices is not None:
        try:
            substitution_result = run_backtest(
                substitution_decisions,
                substitution_monthly,
                initial,
                cost_pct,
                tax_enabled,
                tax_rate,
                pd.Timestamp(start),
                pd.Timestamp(end),
                daily_prices=substitution_prices,
                benchmark_asset=benchmark_asset,
                daily_open_prices=execution_opens,
                trading_fees=getattr(strategy, "default_trading_fees", None),
                **backtest_extra,
            )
        except ValueError as exc:
            st.error(f"The substituted run could not be compared: {exc}")
            st.stop()

# Shared result-table formatting used by both Backtest and Compare Models.
percentage_rows = ["CAGR", "Total return", "Maximum drawdown", "Annualized volatility", "Best month", "Worst month", "Annual turnover"]
ratio_rows = ["Sharpe", "Sortino", "Calmar"]
numeric_rows = ["Final value", "Total contributed", "Investment gain", "Allocation changes", "Average changes/year"]

if page == "Research":
    with workspace_results:
        title_column.title("Research")
        title_column.caption("Stress-test the selected strategy to see whether its historical result remains broadly credible when timing, costs, parameters, periods, data, and return sequences change. Validation runs are research-only and never modify live strategy rules.")
        with st.expander("How to read this page", expanded=False):
            st.markdown("""- **Summary** compares the published backtest with every completed stress-test scenario.
    - **Parameters & Execution** asks whether nearby settings, small timing changes, costs, tax, or minor input-price changes materially alter the result.
    - **Periods** shows whether the strategy worked across rolling 5-, 10-, and 20-year windows and named market eras, rather than only across one favourable start date.
    - **Proxies & Data** checks practical implementation substitutes where declared and flags missing, stale, invalid, or potentially look-ahead-biased data.
    - **Monte Carlo** reorders blocks of the strategy's actual monthly returns into many plausible paths. It is scenario analysis, not a forecast.
    - **Robustness Scorecard** condenses the completed evidence. A stronger grade means the worst completed tests stayed closer to the published baseline; it is not an investment recommendation.

    The useful question is not which strategy has the highest historical CAGR. It is whether a strategy remains reasonably similar when realistic assumptions change.""")
        workspace_setup.caption(f"Profile: {research_profile.profile_id} · Data confidence: {research_profile.data_confidence.title()}")
        with st.expander("Published baseline and declared research scope"):
            parameters = pd.DataFrame([
                {
                    "Parameter": item.key,
                    "Published value": item.published_value,
                    "Research candidates": ", ".join(map(str, item.candidate_values)) or "None — immutable",
                    "Description": item.description,
                }
                for item in research_profile.published_parameters
            ])
            st.dataframe(parameters, use_container_width=True, hide_index=True)
            st.caption(research_profile.notes or "Only the tests declared by this profile are run.")

        proxy_monthly_prices = {}
        proxy_daily_prices = {}
        for proxy in research_profile.proxy_substitutions:
            if proxy.proxy_asset in all_prices:
                proxy_monthly_prices[proxy.proxy_asset] = to_month_end(all_prices.loc[:, [proxy.proxy_asset]])[proxy.proxy_asset]
                proxy_daily_prices[proxy.proxy_asset] = all_prices[proxy.proxy_asset]
        research_input = ValidationInput(
            model_name,
            decisions,
            monthly,
            prices,
            benchmark_asset,
            research_profile,
            proxy_monthly_prices,
            proxy_daily_prices,
            strategy,
            decision_prices,
        )
        history_start, history_end = result.monthly.index.min(), result.monthly.index.max()
        history_years = len(result.monthly) / 12
        st.subheader("Quick confidence check")
        st.caption(
            f"History examined: {history_start:%B %Y}–{history_end:%B %Y} ({history_years:.1f} years). "
            "This is the shared period with usable data for every asset this model needs."
        )
        st.info("This checks whether the historical result stays broadly similar after realistic timing delays, costs, and different periods. It is not a prediction or a guarantee.")
        with workspace_setup:
            run_confidence_check = st.button("Run confidence check", type="primary", key="run_full_validation", use_container_width=True)
        if run_confidence_check:
            with st.spinner("Running deterministic validation and block-bootstrap scenarios…"):
                st.session_state["research_report"] = run_deterministic_validation(research_input, initial)
            st.session_state["research_report_model"] = model_name
            st.session_state["research_report_completed"] = model_name

        report = st.session_state.get("research_report") if st.session_state.get("research_report_model") == model_name else None
        if report is None:
            st.caption("Run the confidence check to see a plain-English summary. Advanced technical results remain optional below.")
        else:
            if st.session_state.get("research_report_completed") == model_name:
                st.success("Confidence check completed for the currently selected model and data.")
            complete = report.scenarios.loc[report.scenarios["status"] == "complete"].copy()
            baseline_row = complete.loc[complete["test"] == "baseline"]
            overall = report.scorecard.loc[report.scorecard["Category"] == "Overall robustness"]
            grade = str(overall.iloc[0]["Grade"]) if not overall.empty else "Not assessed"
            plain_verdict = {
                "A": "Reasonably robust", "B+": "Reasonably robust", "B": "Reasonably robust",
                "C": "Mixed", "D": "Fragile", "Not assessed": "Not enough evidence yet",
            }.get(grade, "Mixed")
            verdict_column, cagr_column, drawdown_column = st.columns(3)
            verdict_column.metric("Historical confidence", plain_verdict)
            if not baseline_row.empty:
                baseline_metrics = baseline_row.iloc[0]
                cagr_column.metric("Historical CAGR", f"{baseline_metrics['CAGR']:.2%}")
                drawdown_column.metric("Historical max drawdown", f"{baseline_metrics['Maximum drawdown']:.2%}")
            else:
                cagr_column.metric("Historical CAGR", "Unavailable")
                drawdown_column.metric("Historical max drawdown", "Unavailable")
            evidence = report.scorecard.set_index("Category")["Evidence"] if not report.scorecard.empty else pd.Series(dtype=str)
            simple_rows = [
                {"Check": "Trading delays", "What it asks": "Would small delays in trading materially change the result?", "Result": evidence.get("Execution robustness", "Not assessed")},
                {"Check": "Trading costs", "What it asks": "Would realistic costs materially reduce the result?", "Result": evidence.get("Costs and tax resilience", "Not assessed")},
                {"Check": "Different periods", "What it asks": "Did it work across different historical windows, not only one lucky start?", "Result": evidence.get("Rolling-period resilience", "Not assessed")},
            ]
            st.subheader("The three checks that matter most")
            st.dataframe(pd.DataFrame(simple_rows), use_container_width=True, hide_index=True)
            st.subheader("What this means for me")
            if plain_verdict == "Reasonably robust":
                st.write("The available historical tests did not show a large dependence on one exact timing or assumption. That supports further consideration, but does not predict future returns.")
            elif plain_verdict == "Mixed":
                st.write("Some historical checks were less convincing. Treat the strategy as an idea to diversify with, rather than evidence that it will reliably perform on its own.")
            elif plain_verdict == "Fragile":
                st.write("The historical result changed materially in at least some realistic checks. Be cautious about relying on the published backtest alone.")
            else:
                st.write("There is not enough completed evidence to give a useful robustness verdict. The date range and available scenarios are shown above.")
            st.caption("Limits: this uses the price and macro histories available to the app. It cannot know future market conditions, your exact execution, or data revisions that were not available in real time.")
            summary_tab, execution_tab, periods_tab, proxy_data_tab, monte_carlo_tab, scorecard_tab = st.tabs(["Summary", "Parameters & Execution", "Periods", "Proxies & Data", "Monte Carlo", "Robustness Scorecard"])
            with summary_tab:
                st.dataframe(report.scenarios, use_container_width=True, hide_index=True)
                if not complete.empty:
                    render_analysis_chart(px.bar(complete, x="scenario", y="CAGR", color="test", title="CAGR across completed validation scenarios"), use_container_width=True)
                st.download_button("Download validation scenarios CSV", report.scenarios.to_csv(index=False).encode("utf-8"), f"{strategy.name.lower().replace(' ', '_')}_validation_scenarios.csv", "text/csv")
            with execution_tab:
                execution_tests = report.scenarios.loc[report.scenarios["test"].isin(["parameter_sweep", "execution_delay", "transaction_cost", "israeli_tax", "alternate_start", "rebalance_shift", "signal_perturbation"])]
                st.dataframe(execution_tests, use_container_width=True, hide_index=True)
                st.caption("Parameter and shifted-date scenarios recompute a copied research instance only. Daily-signal strategies remain explicitly unavailable for generic rebalance shifts, rather than treating a later trade as a shifted signal.")
            with periods_tab:
                st.subheader("Rolling periods")
                st.dataframe(report.rolling_periods, use_container_width=True, hide_index=True)
                if not report.rolling_periods.empty and "CAGR" in report.rolling_periods:
                    completed_rolling = report.rolling_periods.loc[report.rolling_periods["status"] == "complete"]
                    if not completed_rolling.empty:
                        render_analysis_chart(px.box(completed_rolling, x="scenario", y="CAGR", title="Distribution of rolling-period CAGR"), use_container_width=True)
                st.subheader("Named subperiods")
                st.dataframe(report.subperiods, use_container_width=True, hide_index=True)
            with proxy_data_tab:
                proxy_rows = report.scenarios.loc[report.scenarios["test"] == "proxy_substitution"]
                st.subheader("Declared execution proxies")
                st.dataframe(proxy_rows, use_container_width=True, hide_index=True)
                st.caption("A proxy result is available only when the proxy's actual monthly and daily history is available. It replaces the executed holding, not the strategy's published signal input.")
                st.subheader("Data quality and timing")
                st.caption("Raw gaps can reflect ordinary exchange holidays, different publication schedules, or pre-inception history. They are shown for transparency, but do not lower the robustness score unless a price required for an actual execution path is missing.")
                st.dataframe(report.data_quality, use_container_width=True, hide_index=True)
                st.download_button("Download data-quality CSV", report.data_quality.to_csv(index=False).encode("utf-8"), f"{strategy.name.lower().replace(' ', '_')}_data_quality.csv", "text/csv")
            with monte_carlo_tab:
                st.caption("Circular block bootstrap of realised monthly strategy returns. It preserves short return sequences from history, uses a fixed seed for reproducibility, and is scenario analysis—not a forecast.")
                if report.monte_carlo.empty:
                    st.info("This strategy has no declared block-bootstrap analysis.")
                else:
                    st.dataframe(report.monte_carlo, use_container_width=True, hide_index=True)
                    complete_bootstrap = report.monte_carlo.loc[report.monte_carlo["status"] == "complete"]
                    if not complete_bootstrap.empty:
                        bootstrap_chart = complete_bootstrap.melt(id_vars="horizon", value_vars=["CAGR p10", "CAGR median", "CAGR p90"], var_name="Outcome", value_name="CAGR")
                        render_analysis_chart(px.bar(bootstrap_chart, x="horizon", y="CAGR", color="Outcome", barmode="group", title="Bootstrap CAGR range by horizon"), use_container_width=True)
                    st.download_button("Download Monte Carlo CSV", report.monte_carlo.to_csv(index=False).encode("utf-8"), f"{strategy.name.lower().replace(' ', '_')}_block_bootstrap.csv", "text/csv")
            with scorecard_tab:
                overall = report.scorecard.loc[report.scorecard["Category"] == "Overall robustness"]
                if not overall.empty:
                    st.metric("Overall robustness", str(overall.iloc[0]["Grade"]))
                st.caption("This is an evidence summary, not an investment rating or forecast. Its fixed bands compare the worst completed scenario CAGR with the published baseline; unrun or unavailable tests are shown as not assessed.")
                with st.expander("How the final robustness score is calculated", expanded=False):
                    st.markdown("""
                    Each completed evidence category is graded from its weakest completed result relative to the published baseline CAGR:

                    - **Good (3 points):** no more than 2 percentage points below the baseline.
                    - **Moderate (2 points):** more than 2, but no more than 5 percentage points below.
                    - **Weak (1 point):** more than 5 percentage points below, or a failed data-integrity check.
                    - **Not assessed:** the test was not declared, could not run, or lacked enough history. It does not count for or against the result.

                    The overall grade is the average of the assessed categories, and needs at least four assessed categories. A is 2.75–3.00 points, B+ is 2.40–2.74, B is 2.00–2.39, C is 1.50–1.99, and D is below 1.50.

                    **Data confidence is different:** ordinary calendar, holiday, and pre-inception gaps are reported but are not penalised. It is marked down only when a price needed at an actual entry, exit, or benchmark comparison is missing or invalid, or when the timing check cannot rule out look-ahead.
                    """)
                st.dataframe(report.scorecard, use_container_width=True, hide_index=True)
                st.download_button("Download robustness scorecard CSV", report.scorecard.to_csv(index=False).encode("utf-8"), f"{strategy.name.lower().replace(' ', '_')}_robustness_scorecard.csv", "text/csv")
        st.stop()

if page == "Backtest":
    with workspace_results:
        title_column.title(strategy.name)
        st.caption("These settings configure this backtest only.")
        if result.daily is not None:
            local_daily = decisions.attrs.get("local_daily_execution", False)
            if getattr(strategy, "signal_calendar", None) == "XNYS":
                st.caption("US closing signals execute at the first eligible TASE session's closing/NAV price. The 1x middle holds Harel alone; the blended middle drifts and resets on the first TASE session of each year. App tax uses average cost without spreads or final liquidation; it does not reproduce reference FIFO taxable CAGR.")
                st.caption(f"US prices/signals through {decisions.attrs['us_completed_through']:%Y-%m-%d}; TASE execution prices through {decisions.attrs['execution_prices_completed_through']:%Y-%m-%d}.")
            else:
                st.caption("Israel execution uses next-session closing/NAV prices, not exchange opens. The two-fund QLD substitute drifts until state changes or its annual reset. Fund expenses are already in NAV. Realized-sale tax and broker fees are additional. Drawdown uses daily closes; no terminal liquidation, FX/indexation or legal tax validation is assumed." if local_daily else "Signals use the completed session's closing prices. Trades execute at the next session's open. Fees apply separately to buys and sells. Drawdown and volatility use daily closing values, not intraday lows; monthly returns include partial boundary months.")
            st.info("Israel also supports same-currency ILS daily-valued portfolio Backtests. Portfolio Compare, generic monthly Research and synthetic Deep History are not available for this local implementation." if local_daily else "Also available in USD portfolio backtests and portfolio comparisons using initial weights / daily valuation. Model-only monthly Compare remains unsupported. Long synthetic A-RVol supports monthly Deep History blends and modeled CGT; the older import remains standalone only.")
        else:
            st.caption("Signals are evaluated at month-end and execute for the following holding period; no optimization or synthetic history.")
        if substitution_result is not None:
            st.caption(
                f"{substitution_mode} comparison: both runs use the same strategy rules, costs, tax settings, and shared available holding periods."
            )
        if hasattr(strategy, "risk_warning"):
            st.warning(strategy.risk_warning)
        report_nav = result.daily if result.daily is not None else result.monthly
        report_frequency = "daily sessions" if result.daily is not None else "monthly periods"
        st.caption(f"Holding periods: {report_nav.index.min().date()} through {report_nav.index.max().date()}. {benchmark_label} uses these same {report_frequency}.")
        pre_tax_label = f"Published {strategy.name} pre-tax" if substitution_result is not None else f"{strategy.name} pre-tax"
        after_tax_label = f"Published {strategy.name} after-tax" if substitution_result is not None else f"{strategy.name} after-tax"
        substitution_pre_tax_label = "Substituted strategy pre-tax"
        substitution_after_tax_label = "Substituted strategy after-tax"
        result_metrics = lambda column: backtest_result_metrics(result, column, initial)
        comparison = {pre_tax_label: result_metrics("pre_tax_value")}
        if tax_enabled:
            comparison[after_tax_label] = result_metrics("after_tax_value")
        if substitution_result is not None:
            comparison[substitution_pre_tax_label] = backtest_result_metrics(substitution_result, "pre_tax_value", initial)
            if tax_enabled:
                comparison[substitution_after_tax_label] = backtest_result_metrics(substitution_result, "after_tax_value", initial)
        # Keep the benchmark at the far right; the after-tax strategy result sits
        # beside its pre-tax counterpart for direct capital-gains comparison.
        comparison[benchmark_label] = result_metrics("benchmark_value")
        summary = pd.DataFrame(comparison)
        changes = int(result.monthly["allocation_change"].sum())
        years = len(result.monthly) / 12
        if result.daily is not None:
            years = max((result.daily.index[-1] - result.daily.index[0]).days, 1) / 365.25
            st.download_button("Download daily NAV and executions CSV", result.daily.to_csv().encode("utf-8"), "rvol_shifter_daily_nav.csv", "text/csv")
            st.download_button("Download realized-gain tax events CSV", result.tax_events.to_csv(index=False).encode("utf-8"), "rvol_shifter_tax_events.csv", "text/csv")
        annual_turnover = result.monthly["turnover"].sum() / years if "turnover" in result.monthly and years else changes / years if years else 0
        summary.loc["Allocation changes", pre_tax_label] = changes
        summary.loc["Average changes/year", pre_tax_label] = changes / years if years else 0
        summary.loc["Annual turnover", pre_tax_label] = annual_turnover
        if substitution_result is not None:
            substitution_changes = int(substitution_result.monthly["allocation_change"].sum())
            substitution_years = len(substitution_result.monthly) / 12
            substitution_turnover = substitution_result.monthly["turnover"].sum() / substitution_years if "turnover" in substitution_result.monthly and substitution_years else substitution_changes / substitution_years if substitution_years else 0
            summary.loc["Allocation changes", substitution_pre_tax_label] = substitution_changes
            summary.loc["Average changes/year", substitution_pre_tax_label] = substitution_changes / substitution_years if substitution_years else 0
            summary.loc["Annual turnover", substitution_pre_tax_label] = substitution_turnover
        st.subheader("Results")
        styled_summary = summary.style.format("{:.2%}", subset=pd.IndexSlice[percentage_rows, :]).format("{:.2f}", subset=pd.IndexSlice[[row for row in ratio_rows + numeric_rows if row in summary.index], :])
        result_columns = st.columns(4)
        if substitution_result is None:
            result_columns[0].metric("CAGR", f"{summary.loc['CAGR', pre_tax_label]:.2%}")
            result_columns[1].metric("Maximum drawdown", f"{summary.loc['Maximum drawdown', pre_tax_label]:.2%}")
            result_columns[2].metric("Final value", f"{summary.loc['Final value', pre_tax_label]:,.0f}")
            result_columns[3].metric("Changes / year", f"{changes / years:.1f}" if years else "—")
        else:
            cagr_delta = summary.loc["CAGR", substitution_pre_tax_label] - summary.loc["CAGR", pre_tax_label]
            result_columns[0].metric("Published CAGR", f"{summary.loc['CAGR', pre_tax_label]:.2%}")
            result_columns[1].metric("Substituted CAGR", f"{summary.loc['CAGR', substitution_pre_tax_label]:.2%}", delta=f"{cagr_delta:+.2%}")
            result_columns[2].metric("Published maximum drawdown", f"{summary.loc['Maximum drawdown', pre_tax_label]:.2%}")
            result_columns[3].metric("Substituted maximum drawdown", f"{summary.loc['Maximum drawdown', substitution_pre_tax_label]:.2%}")
        curves = pd.DataFrame({pre_tax_label: report_nav["pre_tax_value"]})
        if tax_enabled:
            curves[after_tax_label] = report_nav["after_tax_value"]
        if substitution_result is not None:
            curves[substitution_pre_tax_label] = substitution_result.monthly["pre_tax_value"]
            if tax_enabled:
                curves[substitution_after_tax_label] = substitution_result.monthly["after_tax_value"]
        curves[benchmark_label] = report_nav["benchmark_value"]
        performance_tab, drawdown_tab, details_tab, returns_tab = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
        with performance_tab:
            render_analysis_chart(px.line(curves, title="Equity curve"), use_container_width=True)
        units = unit_curves(result, {pre_tax_label:"pre_tax_value", benchmark_label:"benchmark_value", **({after_tax_label:"after_tax_value"} if tax_enabled else {})}, initial)
        if substitution_result is not None:
            extra_units = unit_curves(substitution_result, {substitution_pre_tax_label:"pre_tax_value", **({substitution_after_tax_label:"after_tax_value"} if tax_enabled else {})}, initial)
            units = units.join(extra_units)
        drawdowns = units.div(units.cummax().clip(lower=initial)).sub(1)
        with drawdown_tab:
            render_analysis_chart(px.line(drawdowns, title="Drawdown"), use_container_width=True)
        with details_tab:
            st.subheader("Full performance table")
            add_test_dates(summary, result)
            st.dataframe(styled_summary, use_container_width=True)
        annual = pd.DataFrame({pre_tax_label: annual_returns(result.monthly["pre_tax_monthly_return"])})
        if tax_enabled:
            annual[after_tax_label] = annual_returns(result.monthly["after_tax_monthly_return"])
        if substitution_result is not None:
            annual[substitution_pre_tax_label] = annual_returns(substitution_result.monthly["pre_tax_monthly_return"])
            if tax_enabled:
                annual[substitution_after_tax_label] = annual_returns(substitution_result.monthly["after_tax_monthly_return"])
        annual[benchmark_label] = annual_returns(result.monthly["benchmark_monthly_return"])
        monthly_returns = pd.DataFrame({pre_tax_label: result.monthly["pre_tax_monthly_return"]})
        if tax_enabled:
            monthly_returns[after_tax_label] = result.monthly["after_tax_monthly_return"]
        if substitution_result is not None:
            monthly_returns[substitution_pre_tax_label] = substitution_result.monthly["pre_tax_monthly_return"]
            if tax_enabled:
                monthly_returns[substitution_after_tax_label] = substitution_result.monthly["after_tax_monthly_return"]
        monthly_returns[benchmark_label] = result.monthly["benchmark_monthly_return"]
        with returns_tab:
            annual_tab, monthly_tab = st.tabs(["Annual", "Monthly"])
            with annual_tab:
                st.dataframe(annual.style.format("{:.2%}"), use_container_width=True)
            with monthly_tab:
                st.dataframe(monthly_returns.style.format("{:.2%}"), use_container_width=True)


def current_portfolio_signal(model_label: str):
    """Reuse a model's normal signal path and return its executable weights."""
    return portfolio_signal(MODEL_OPTIONS[model_label], all_prices)


def next_portfolio_preview(model_label: str):
    """Return one sleeve's non-actionable current-month estimate."""
    if definition_for_label(model_label).strategy_mode == "buy_and_hold":
        return None, "This sleeve is held continuously and has no next-month timing preview."
    strategy = MODEL_OPTIONS[model_label]()
    if getattr(strategy, "execution_frequency", "monthly") == "daily":
        return None, "This sleeve uses completed daily signals, not a next-month preview. Review its daily Signals page."
    assets = getattr(strategy, "data_assets", ASSETS)
    prices = all_prices.loc[:, assets]
    market_assets = getattr(strategy, "market_data_assets", assets)
    monthly, _ = monthly_strategy_input(prices, market_assets)
    preview_monthly, price_as_of, reason = month_to_date_snapshot(monthly, prices, market_assets)
    if reason is not None or price_as_of is None:
        return None, reason or "No common current-month price row is available."
    if getattr(strategy, "uses_daily_signals", False):
        preview_decisions = strategy.decisions(prices.loc[:price_as_of], include_current_month=True)
    else:
        preview_input = preview_monthly.join(
            prices.drop(columns=list(market_assets), errors="ignore").reindex(preview_monthly.index, method="ffill")
        )
        preview_decisions = strategy.decisions(preview_input)
    status = latest_preview_signal(preview_decisions, price_as_of)
    if status.decision is None:
        return None, status.reason or "No preview is available."
    decision = status.decision
    weights = decision.get("target_weights", {decision["selected_asset"]: 1.0})
    return {"decision": decision, "weights": dict(weights), "price_as_of": status.price_as_of}, None


def display_allocation(weights: dict[str, float], currency: str) -> str:
    """Format an executable allocation with broker-facing security labels."""
    return ", ".join(f"{execution_security_label(asset, currency)} {weight:.0%}" for asset, weight in weights.items())


@st.cache_data(ttl=60 * 60 * 6, show_spinner=False)
def latest_usd_ils_quote() -> tuple[float, pd.Timestamp]:
    """Get a short-lived Portfolio-only USD/ILS quote from Yahoo Finance."""
    return download_latest_yahoo_close("USDILS=X")


def update_portfolio_capital() -> None:
    """Store numeric capital while displaying thousands separators in its field."""
    try:
        amount = float(st.session_state["portfolio_capital_text"].replace(",", "").strip())
        if not math.isfinite(amount) or amount < 0:
            raise ValueError
    except ValueError:
        st.session_state["portfolio_capital_error"] = "Enter a valid non-negative capital amount, such as 100,000."
        return
    st.session_state["portfolio_total_ils"] = amount
    st.session_state["portfolio_capital_text"] = f"{amount:,.2f}".rstrip("0").rstrip(".")
    st.session_state["portfolio_capital_error"] = None


def initialise_portfolio_fx_rate() -> tuple[pd.Timestamp | None, str | None]:
    """Seed the editable Portfolio FX field once without overwriting overrides."""
    if "portfolio_fx_rate" in st.session_state:
        return st.session_state.get("portfolio_fx_quote_timestamp"), st.session_state.get("portfolio_fx_error")
    try:
        rate, quote_timestamp = latest_usd_ils_quote()
        st.session_state["portfolio_fx_rate"] = rate
        st.session_state["portfolio_fx_quote_timestamp"] = quote_timestamp
        st.session_state["portfolio_fx_error"] = None
        return quote_timestamp, None
    except Exception as exc:
        st.session_state["portfolio_fx_rate"] = 3.7
        error = f"Could not retrieve the latest USD/ILS quote from Yahoo Finance ({exc}). Using the fallback rate; you can edit it below."
        st.session_state["portfolio_fx_error"] = error
        return None, error



if page == "Today":
    title_column.title("Today")
    saved_portfolio = st.session_state.get("browser_default_portfolio")
    if not saved_portfolio:
        st.info("Set up a portfolio, then choose **Use as Today default** on the Portfolio page. It will sync privately across your devices.")
    else:
        saved_sleeves = saved_portfolio["sleeves"]
        saved_total_weight = total_weight(saved_sleeves)
        title_column.caption(f"{saved_portfolio['name']} · private synced portfolio")
        signal_rows, valid_sleeves, signal_dates, changed_models, current_weights_by_model = [], [], [], [], {}
        for sleeve in saved_sleeves:
            currency = definition_for_label(sleeve["model"]).execution_currency
            signal, error = current_portfolio_signal(sleeve["model"])
            row = {"Sleeve": sleeve["model"], "Weight": sleeve["weight"] / 100, "Current holding": "Unavailable", "Status": error or ""}
            if signal is not None:
                decision = signal["decision"]
                row["Current holding"] = display_allocation(signal["weights"], currency)
                row["Status"] = f"Ready · {decision['regime']}"
                signal_dates.append(pd.Timestamp(decision.name))
                if bool(decision.get("trade", False)):
                    changed_models.append(sleeve["model"])
                current_weights_by_model[sleeve["model"]] = signal["weights"]
                valid_sleeves.append({"name": sleeve["model"], "weight": sleeve["weight"], "currency": currency, "target_weights": signal["weights"]})
            signal_rows.append(row)
        if len(valid_sleeves) == len(saved_sleeves) and abs(saved_total_weight - 100.0) < 1e-9:
            st.subheader("What to hold now")
            grouped_holdings = aggregate_holdings_by_currency(valid_sleeves)
            for currency, holdings in grouped_holdings.items():
                holding_rows = []
                for asset, values in sorted(holdings.items()):
                    ils_allocation = saved_portfolio["total_ils"] * values["weight"]
                    holding_rows.append({"Holding": execution_security_label(asset, currency), "Portfolio weight": values["weight"], f"Allocation ({currency})": convert_currency(ils_allocation, "ILS", currency, saved_portfolio["ils_per_usd"])})
                st.dataframe(pd.DataFrame(holding_rows).style.format({"Portfolio weight": "{:.2%}", f"Allocation ({currency})": "{:,.2f}"}), use_container_width=True, hide_index=True)
        else:
            st.warning("Combined holdings are unavailable until every saved sleeve has a valid signal and the sleeve weights total 100%.")
        st.subheader("Monthly action")
        if changed_models:
            st.warning("Action required: review the changed sleeve signals below before your next trade.")
        elif len(valid_sleeves) == len(saved_sleeves) and abs(saved_total_weight - 100.0) < 1e-9:
            st.success("No changes required at the most recent completed signal.")
        else:
            st.info("No action can be determined until every sleeve has a valid signal.")
        if signal_dates:
            newest_signal_date = max(signal_dates)
            st.caption(f"Latest completed signal: {newest_signal_date:%Y-%m-%d}")
            if (pd.Timestamp.now().normalize() - newest_signal_date.normalize()).days > 45:
                st.warning("This signal may be stale. Check that the data sources are up to date before acting.")
        st.subheader("Sleeve signals")
        st.dataframe(pd.DataFrame(signal_rows).style.format({"Weight": "{:.2%}"}), use_container_width=True, hide_index=True)
        with st.expander("Next month portfolio preview (provisional)", expanded=False):
            st.warning("**Provisional only — not a trading instruction.** This estimates the next completed month-end decision from current-month prices. It can change before month-end.")
            preview_rows, preview_dates = [], []
            for sleeve in saved_sleeves:
                currency = definition_for_label(sleeve["model"]).execution_currency
                preview, error = next_portfolio_preview(sleeve["model"])
                row = {"Sleeve": sleeve["model"], "Projected allocation": "Unavailable", "Change vs current": "—", "Price data through": "—"}
                if preview is not None:
                    row["Projected allocation"] = display_allocation(preview["weights"], currency)
                    row["Change vs current"] = "Yes" if preview["weights"] != current_weights_by_model.get(sleeve["model"]) else "No"
                    row["Price data through"] = preview["price_as_of"].date().isoformat()
                    preview_dates.append(preview["price_as_of"])
                else:
                    row["Projected allocation"] = error or "Unavailable"
                preview_rows.append(row)
            st.dataframe(pd.DataFrame(preview_rows), use_container_width=True, hide_index=True)
            if preview_dates:
                st.caption(f"Uses the latest common eligible price data for each sleeve (latest: {max(preview_dates):%Y-%m-%d}). The official portfolio remains the completed-month signal above.")
        st.caption("Edit this portfolio or choose a different default on the Portfolio page.")


if page == "Portfolio":
    st.markdown("""
<style>
.st-key-portfolio-workspace { --portfolio-accent: #17645f; }
.st-key-portfolio-workspace [data-testid="stVerticalBlock"] { gap: 0.8rem; }
.st-key-portfolio-setup {
  background: color-mix(in srgb, var(--text-color) 4%, var(--background-color));
  padding: 1.3rem; border-radius: 0.6rem;
}
.st-key-portfolio-setup [data-testid="stForm"] { border: 0; padding: 0; }
.st-key-portfolio-setup [data-testid="stVerticalBlock"] { gap: 0.55rem; }
.st-key-portfolio-setup [data-testid="stWidgetLabel"] p { font-size: 0.8rem; }
.st-key-portfolio-setup [data-testid="stNumberInput"] input,
.st-key-portfolio-setup [data-testid="stTextInput"] input { background: var(--background-color); }
[class*="-compact-sleeve"] {
  padding: 0.85rem; background: var(--background-color);
  border: 1px solid color-mix(in srgb, var(--text-color) 12%, transparent); border-radius: 0.5rem;
}
[class*="-compact-sleeve"] [data-testid="stExpander"] details { border: 0; }
[class*="-compact-sleeve"] [data-testid="stExpander"] summary { padding: 0.25rem 0; }
.st-key-portfolio-main h1 { font-size: 2rem; font-weight: 600; letter-spacing: -0.06rem; padding-top: 0; }
.st-key-portfolio-main h3 { font-size: 1.1rem; font-weight: 600; }
.st-key-portfolio-main [data-testid="stMetricValue"] { font-size: 2rem; font-weight: 500; }
.st-key-portfolio-actions button[kind="primary"] {
  background: var(--portfolio-accent); border-color: var(--portfolio-accent); color: white;
}
.st-key-portfolio-summary { padding: 1.25rem 0; }
.st-key-portfolio-funding-summary {
  padding: 1rem; background: color-mix(in srgb, var(--portfolio-accent) 8%, var(--background-color));
  border-radius: 0.5rem;
}
.st-key-portfolio-funding-summary [data-testid="stMetricValue"] { font-size: 1.25rem; }
.st-key-portfolio-main [data-baseweb="tab-highlight"] { background-color: var(--portfolio-accent); }
.st-key-portfolio-main [data-baseweb="tab"] { padding-left: 0; padding-right: 1.1rem; }
@media (max-width: 800px) {
  .st-key-portfolio-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
  .st-key-portfolio-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { width: 100% !important; flex: 1 1 100% !important; min-width: 0 !important; }
}
</style>
""", unsafe_allow_html=True)
    with st.container(key="portfolio-workspace"):
        setup_column, results_column = st.columns([1, 2.65], gap="large")
        with setup_column:
            portfolio_setup = st.container(key="portfolio-setup")
        with results_column:
            portfolio_main = st.container(key="portfolio-main")
    with portfolio_setup:
        st.caption("PORTFOLIO SETUP")
        portfolio_inputs = st.container()
        portfolio_saved = st.container()
    with portfolio_saved, st.expander("Saved portfolios"):
        library = st.session_state["browser_portfolio_library"]
        if library:
            library_by_name = {portfolio["name"]: portfolio for portfolio in library}
            picker_column = st.container()
            load_column, delete_column = st.columns(2)
            with picker_column:
                selected_saved_name = st.selectbox("Saved portfolios", tuple(library_by_name), key="portfolio_library_selection")
            with load_column:
                load_saved = st.button("Edit saved portfolio", key="portfolio_load_saved")
            with delete_column:
                delete_saved = st.button("Delete", key="portfolio_delete_saved")
            if load_saved:
                apply_browser_portfolio(library_by_name[selected_saved_name])
                selected_row = next(row for row in st.session_state['cloud_portfolio_rows'] if row['name'] == selected_saved_name)
                st.session_state['editing_portfolio_id'] = selected_row['id']
                st.session_state['editing_portfolio_updated_at'] = selected_row['updated_at']
                st.rerun()
            if delete_saved:
                try:
                    selected_row = next(row for row in st.session_state['cloud_portfolio_rows'] if row['name'] == selected_saved_name)
                    delete_cloud_portfolio(*sync_config, st.session_state['supabase_session'], selected_row['id'])
                    if st.session_state.get('editing_portfolio_id') == selected_row['id']:
                        st.session_state['editing_portfolio_id'] = None
                    refresh_cloud_portfolios()
                    st.rerun()
                except Exception:
                    st.error('Could not delete the saved portfolio. Please try again.')
        else:
            st.caption("Save named portfolios here. Your library syncs privately across devices.")
        if st.button('New portfolio', key='portfolio_new'):
            apply_browser_portfolio(portfolio_payload([{'id': 1, 'weight': 100., 'model': DEFAULT_MODEL}], 100_000., st.session_state.get('portfolio_fx_rate', 3.7), 'My portfolio'))
            st.session_state['editing_portfolio_id'] = None
            st.session_state['editing_portfolio_updated_at'] = None
            st.rerun()
    with portfolio_inputs:
        fx_quote_timestamp, fx_error = initialise_portfolio_fx_rate()
        st.session_state.setdefault("portfolio_total_ils", 100_000.0)
        st.session_state.setdefault("portfolio_capital_text", f"{st.session_state['portfolio_total_ils']:,.2f}".rstrip("0").rstrip("."))
        with st.container(key="portfolio-investment-settings"):
            name_column = st.container()
            base_column = st.container()
            rate_column = st.container()
            with name_column:
                portfolio_name = st.text_input("Portfolio name", key="portfolio_name", max_chars=80)
            with base_column:
                st.text_input("Total available capital (ILS)", key="portfolio_capital_text", on_change=update_portfolio_capital)
                total_ils = st.session_state["portfolio_total_ils"]
            with rate_column:
                ils_per_usd = st.number_input("ILS per 1 USD (editable)", min_value=0.0001, step=0.01, format="%.2f", key="portfolio_fx_rate")
        if st.session_state.get("portfolio_capital_error"):
            st.error(st.session_state["portfolio_capital_error"])
        if fx_error:
            st.info(fx_error)
        elif fx_quote_timestamp is not None:
            st.caption(
                f"Latest USD/ILS from Yahoo Finance (quote time: {fx_quote_timestamp:%Y-%m-%d %H:%M UTC}; cached for up to 6 hours). "
                "Edit the rate above to use a manual override for this session."
            )
    sleeves = st.session_state["portfolio_sleeves"]
    with portfolio_setup:
        st.divider()
        st.markdown("**Strategy sleeves**")
        add_sleeve = st.button("+ Add sleeve", key="portfolio_add_sleeve", help="Add sleeve", use_container_width=True)
    remove_sleeve_id = None
    updated_sleeves = []
    for sleeve in sleeves:
        sleeve_id = sleeve["id"]
        prefix = f"portfolio_{sleeve_id}"
        previous_model = sleeve.get("model", st.session_state.get(f"{prefix}_model", DEFAULT_MODEL))
        seed_model_selection(prefix, previous_model)
        with portfolio_setup, st.container(key=f"{prefix}-compact-sleeve"):
            sleeve_summary, sleeve_remove = st.columns([4, 1])
            with sleeve_remove:
                if st.button("Remove", key=f"{prefix}_remove", help="Remove this sleeve", disabled=len(sleeves) == 1):
                    remove_sleeve_id = sleeve_id
            with st.expander("Edit sleeve", expanded=False):
                model_label = model_selector(prefix, implementation_dropdown=True)
                weight_column, currency_column = st.columns(2)
                with weight_column:
                    weight = st.number_input("Weight (%)", min_value=0.0, max_value=100.0, step=1.0, value=float(sleeve["weight"]), key=f"{prefix}_weight")
                execution_currency = definition_for_label(model_label).execution_currency
                with currency_column:
                    st.selectbox("Currency", (execution_currency,), key=f"{prefix}_currency_{execution_currency}", disabled=True)
                st.session_state[f"{prefix}_model"] = model_label
                updated_sleeves.append({"id": sleeve_id, "weight": float(weight), "model": model_label, "currency": execution_currency})
            definition = definition_for_label(model_label)
            with sleeve_summary:
                st.markdown(f"**{definition.strategy}{' · ' + definition.variant if definition.variant else ''}**")
                st.caption(f"{definition.implementation} · {weight:g}% · {execution_currency}")
    st.session_state["portfolio_sleeves"] = updated_sleeves
    if add_sleeve:
        next_id = st.session_state["portfolio_next_id"]
        st.session_state["portfolio_next_id"] = next_id + 1
        st.session_state["portfolio_sleeves"].append({"id": next_id, "weight": 0.0, "model": DEFAULT_MODEL})
        st.rerun()
    if remove_sleeve_id is not None:
        st.session_state["portfolio_sleeves"] = [s for s in updated_sleeves if s["id"] != remove_sleeve_id]
        st.rerun()
    with portfolio_setup:
        sleeve_total = total_weight(updated_sleeves)
        plan = funding_plan(updated_sleeves, total_ils, ils_per_usd)
        for sleeve in updated_sleeves:
            definition = definition_for_label(sleeve["model"])
            if definition.suggested_max_weight is not None and sleeve["weight"] > definition.suggested_max_weight * 100:
                st.info(f"{sleeve['model']} is above its suggested {definition.suggested_max_weight:.0%} portfolio maximum. This is guidance only; the allocation remains available.")
        if abs(sleeve_total - 100.0) > 1e-9:
            st.warning(f"Sleeve weights total {sleeve_total:.2f}%. Set them to exactly 100% before using the combined allocation.")
        else:
            st.caption("✓ Sleeve weights total 100%.")
    with portfolio_main:
        heading_column, actions_column = st.columns([1.25, 1.7], vertical_alignment="center")
        with heading_column:
            st.caption("PORTFOLIO")
            st.title(portfolio_name or "My portfolio")
            st.caption("Current allocations from your strategy signals")
        with actions_column:
            portfolio_actions = st.container(key="portfolio-actions")
    save_column, default_column = portfolio_actions.columns([1, 1.7])
    with save_column:
        save_named = st.button("Save changes" if st.session_state.get('editing_portfolio_id') else "Save portfolio", type="primary", use_container_width=True)
    with default_column:
        save_as_default = st.button("Use as Today default", use_container_width=True)
    valid_portfolio = abs(sleeve_total - 100.0) <= 1e-9 and all(sleeve["weight"] > 0 for sleeve in updated_sleeves)
    current_payload = portfolio_payload(updated_sleeves, total_ils, ils_per_usd, portfolio_name)
    with portfolio_setup, st.expander("Default & export"):
        clear_default = st.button("Clear saved default", disabled=st.session_state.get("browser_default_portfolio") is None)
        st.download_button("Download portfolio JSON", json.dumps(current_payload, indent=2).encode("utf-8"), "portfolio.json", "application/json", key="portfolio_export_json")
    with portfolio_main:
        if save_named or save_as_default:
            if not valid_portfolio:
                st.error("Set one or more positive sleeve weights totaling exactly 100% before saving a portfolio.")
            elif not portfolio_name.strip():
                st.error('Enter a name for your portfolio.')
            elif st.session_state.get('portfolio_capital_error'):
                st.error('Correct the portfolio capital before saving.')
            else:
                try:
                    saved_row = save_cloud_portfolio(
                        *sync_config, st.session_state['supabase_session'], current_payload,
                        existing_id=st.session_state.get('editing_portfolio_id'),
                        expected_updated_at=st.session_state.get('editing_portfolio_updated_at'),
                        is_default=bool(save_as_default),
                    )
                    st.session_state['editing_portfolio_id'] = saved_row['id']
                    st.session_state['editing_portfolio_updated_at'] = saved_row['updated_at']
                    refresh_cloud_portfolios()
                    st.success(f"Saved {saved_row['name']} to your account." + (" Set as Today’s default." if save_as_default else ""))
                except Exception as exc:
                    if getattr(exc, 'code', None) == '23505':
                        st.error('A portfolio with this name already exists. Choose Edit saved portfolio to update it, or use a different name.')
                    else:
                        st.error('Portfolio was not saved. ' + str(getattr(exc, 'message', 'Please try again; if it changed on another device, load it again first.')))
        if clear_default:
            try:
                clear_cloud_default(*sync_config, st.session_state['supabase_session'])
                refresh_cloud_portfolios()
                st.success("Removed your saved default portfolio.")
            except Exception:
                st.error('Could not remove the default. Please try again.')
    sleeve_rows, sleeve_detail_rows, valid_sleeves = [], [], []
    allocations_by_id = {int(item["id"]): item for item in plan["sleeves"]}
    for sleeve in updated_sleeves:
        definition = definition_for_label(sleeve["model"])
        signal, error = current_portfolio_signal(sleeve["model"])
        allocation = allocations_by_id[sleeve["id"]]
        base_row = {
            "Model": sleeve["model"],
            "Weight": sleeve["weight"] / 100,
            "Allocation": allocation["allocation_native"],
            "Current holding": None,
            "Status": None,
        }
        detail_row = {
            "Model": sleeve["model"], "Strategy": definition.strategy,
            "Variant": definition.variant or "—", "Implementation": definition.implementation,
            "Currency": sleeve["currency"], "Weight": sleeve["weight"] / 100,
            "Target allocation (ILS)": allocation["allocation_ils"],
            "Native allocation": allocation["allocation_native"],
        }
        if error:
            base_row.update({"Current holding": "Unavailable", "Status": error})
            detail_row.update({"Current holding": "Unavailable", "Status": error})
        else:
            target = display_allocation(signal["weights"], sleeve["currency"])
            base_row.update({"Current holding": target, "Status": f"Ready · {signal['decision']['regime']}"})
            detail_row.update({"Current holding": target, "Status": f"Ready · {signal['decision']['regime']}"})
            valid_sleeves.append({"name": sleeve["model"], "weight": sleeve["weight"], "currency": sleeve["currency"], "target_weights": signal["weights"]})
        sleeve_rows.append(base_row)
        sleeve_detail_rows.append(detail_row)
    with portfolio_main:
        with st.container(key="portfolio-summary"):
            value_column, funding_column = st.columns([1.2, 1])
            with value_column:
                st.metric("Total portfolio value (ILS)", f"₪{plan['total_ils']:,.2f}")
                st.caption(f"Equivalent to ${plan['total_usd']:,.2f} at {ils_per_usd:.2f} ILS / USD")
            with funding_column, st.container(key="portfolio-funding-summary"):
                st.caption("FUNDING REQUIRED")
                usd_column, ils_column = st.columns(2)
                usd_column.metric("USD allocation", f"${plan['required']['USD']:,.2f}")
                ils_column.metric("ILS allocation", f"₪{plan['required']['ILS']:,.2f}")
        allocations_tab, funding_tab = st.tabs(["Allocations", "Funding & FX"])
        with allocations_tab:
            st.subheader("Combined actionable holdings")
            if len(valid_sleeves) != len(updated_sleeves):
                st.info("Combined holdings are unavailable until every sleeve has a valid current signal.")
                unavailable = [f"{row['Model']}: {row['Status']}" for row in sleeve_rows if row["Current holding"] == "Unavailable"]
                st.caption(" · ".join(unavailable))
            elif abs(sleeve_total - 100.0) > 1e-9:
                st.info("Combined holdings are unavailable until sleeve weights total exactly 100%.")
            else:
                grouped_holdings = aggregate_holdings_by_currency(valid_sleeves)
                for currency, holdings in grouped_holdings.items():
                    st.markdown(f"**{currency} holdings**")
                    holding_rows, holding_detail_rows = [], []
                    for asset, values in sorted(holdings.items()):
                        ils_allocation = plan["total_ils"] * values["weight"]
                        holding_row = {
                            "Holding": execution_security_label(asset, currency),
                            "Combined weight": values["weight"],
                            f"Allocation ({currency})": convert_currency(ils_allocation, "ILS", currency, ils_per_usd),
                            "ILS equivalent": ils_allocation,
                        }
                        holding_rows.append(holding_row)
                        holding_detail_rows.append({**holding_row, "Contributing sleeves": ", ".join(values["sleeves"])})
                    st.dataframe(pd.DataFrame(holding_rows).style.format({"Combined weight": "{:.2%}", f"Allocation ({currency})": "{:,.2f}", "ILS equivalent": "{:,.2f}"}), use_container_width=True, hide_index=True)
                    with st.expander(f"{currency} holding sources", expanded=False):
                        st.dataframe(pd.DataFrame(holding_detail_rows), use_container_width=True, hide_index=True)
            st.divider()
            st.subheader("Current sleeve signals")
            sleeve_table = pd.DataFrame(sleeve_rows)
            st.dataframe(sleeve_table.style.format({"Weight": "{:.2%}", "Allocation": "{:,.2f}"}), use_container_width=True, hide_index=True)
            with st.expander("Sleeve configuration details", expanded=False):
                st.dataframe(pd.DataFrame(sleeve_detail_rows).style.format({"Weight": "{:.2%}", "Target allocation (ILS)": "{:,.2f}", "Native allocation": "{:,.2f}"}), use_container_width=True, hide_index=True)
        with funding_tab:
            st.subheader("Funding and FX")
            funding_rows = [
                {
                    "Execution currency": currency,
                    "Required allocation": plan["required"][currency],
                    "ILS equivalent": convert_currency(plan["required"][currency], currency, "ILS", ils_per_usd),
                }
                for currency in ("USD", "ILS")
            ]
            st.dataframe(
                pd.DataFrame(funding_rows).style.format({"Required allocation": "{:,.2f}", "ILS equivalent": "{:,.2f}"}),
                use_container_width=True,
                hide_index=True,
            )
            if plan["total_ils"] == 0:
                st.info("Enter your total available ILS capital to calculate sleeve funding requirements.")
            else:
                st.caption("Required native-currency amounts show what the selected sleeves need. Your broker determines whether any conversion is needed to fund those purchases.")
        st.caption("Currency amounts are informational. No conversions or trades are executed by the app.")

if page == "Compare":
    with workspace_results:
        title_column.title("Compare")
        if comparison_mode == "Portfolios":
            try:
                portfolios = {}
                for i in selected_portfolio_indices:
                    payload = library[i]
                    sleeves, _ = backtest_portfolio_config(payload, BACKTEST_MODEL_OPTIONS)
                    inputs = {}
                    for sleeve in sleeves:
                        label = sleeve["model"]
                        model = BACKTEST_MODEL_OPTIONS[label]()
                        currency = definition_for_label(label).execution_currency
                        if currency != "USD": raise ValueError(f"{label}: portfolio comparison requires USD sleeves.")
                        model_assets = getattr(model, "data_assets", ASSETS)
                        daily = all_prices.loc[:, list(dict.fromkeys((*model_assets, "SPY")))]
                        monthly, decision_monthly = monthly_strategy_input(daily, tuple(dict.fromkeys((*getattr(model, "market_data_assets", model_assets), "SPY"))))
                        decision_prices = daily if getattr(model, "uses_daily_signals", False) else decision_monthly
                        key = f"{label} ({sleeve['id']})"
                        inputs[key] = (sleeve["weight"] / 100, ModelInput(key, model.decisions(decision_prices), monthly, daily, "SPY", execution_opens, currency))
                    portfolios[f"{payload['name']} ({i+1})"] = inputs
                with workspace_setup:
                    compare_initial = st.number_input("Initial investment per portfolio (USD)", min_value=1., value=100000., key="portfolio_compare_initial")
                    compare_fee = st.number_input("Trading fee (%)", min_value=0., max_value=10., value=0., key="portfolio_compare_fee") / 100
                    compare_tax = st.toggle("Israeli capital-gains tax", key="portfolio_compare_tax")
                    compare_tax_rate = st.number_input("Tax rate (%)", min_value=0., max_value=100., value=25., disabled=not compare_tax, key="portfolio_compare_tax_rate") / 100
                preliminary = compare_portfolios(portfolios, compare_initial, compare_fee, compare_tax, compare_tax_rate, drift=portfolio_drift)
                minimum, maximum = preliminary.common_index[0].date(), preliminary.common_index[-1].date()
                with workspace_setup:
                    start_date = st.date_input("Compare portfolios from", value=minimum, min_value=minimum, max_value=maximum)
                    end_date = st.date_input("Compare portfolios through", value=maximum, min_value=minimum, max_value=maximum)
                if start_date > end_date: raise ValueError("Start must not be after end.")
                comparison = compare_portfolios(portfolios, compare_initial, compare_fee, compare_tax, compare_tax_rate, pd.Timestamp(start_date), pd.Timestamp(end_date), portfolio_drift)
                with workspace_setup, st.expander("Shared data coverage"):
                    st.dataframe(comparison.available_periods, hide_index=True, use_container_width=True)
                summary = pd.DataFrame({name: backtest_result_metrics(r, "after_tax_value" if compare_tax else "pre_tax_value", compare_initial) for name, r in comparison.results.items()})
                first = next(iter(comparison.results.values()))
                summary["SPY buy-and-hold"] = backtest_result_metrics(first, "benchmark_value", compare_initial)
                add_test_dates(summary, first)
                compare_performance, compare_risk, compare_details, compare_returns = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
                with compare_details:
                    st.subheader("Full performance table — after tax" if compare_tax else "Full performance table — pre tax")
                with compare_details:
                    st.dataframe(summary.style.format("{:.2%}", subset=pd.IndexSlice[[r for r in percentage_rows if r in summary.index], :]).format("{:.2f}", subset=pd.IndexSlice[[r for r in ratio_rows + numeric_rows if r in summary.index], :]), use_container_width=True)
                column = "after_tax_value" if compare_tax else "pre_tax_value"
                curves = pd.DataFrame({name: (r.daily if portfolio_drift else r.monthly)[column] for name, r in comparison.results.items()})
                curves["SPY buy-and-hold"] = (first.daily if portfolio_drift else first.monthly).benchmark_value
                with compare_performance:
                    render_analysis_chart(px.line(curves, title="Portfolio comparison"), use_container_width=True)
                with compare_risk:
                    render_analysis_chart(px.line(curves.div(curves.cummax().clip(lower=compare_initial)).sub(1), title="Drawdown"), use_container_width=True)
                returns = pd.DataFrame({name: r.monthly["after_tax_monthly_return" if compare_tax else "pre_tax_monthly_return"] for name, r in comparison.results.items()})
                returns["SPY buy-and-hold"] = first.monthly.benchmark_monthly_return
                with compare_returns:
                    st.download_button("Download portfolio comparison returns", returns.to_csv().encode(), "portfolio_comparison.csv", "text/csv")
                st.caption("Every portfolio restarts with equal capital over the same observed dates. Fees and tax are computed independently. Tax is simplified; cross-sleeve loss offsets and terminal liquidation are not modeled in daily valuation.")
            except (ValueError, KeyError, TypeError) as exc:
                st.error(str(exc))
            st.stop()
        st.caption("Each selected model is independently backtested, then restarted over the exact shared completed holding periods. Comparison settings below are independent of the Backtest page. This is informational only and does not recommend one model.")
        default_model = model_name if model_name in BACKTEST_MODEL_OPTIONS else next(iter(BACKTEST_MODEL_OPTIONS))
        default_comparison = [default_model, next(name for name in BACKTEST_MODEL_OPTIONS if name != default_model)]
        with workspace_setup:
            selected_models = st.multiselect("Models", tuple(sorted(BACKTEST_MODEL_OPTIONS, key=str.casefold)), default=default_comparison, key="compare_models")
        if len(selected_models) < 2:
            st.info("Select at least two models to compare.")
        else:
            try:
                comparison_inputs = {}
                comparison_bounds = []
                for selected_name in selected_models:
                    selected_strategy = BACKTEST_MODEL_OPTIONS[selected_name]()
                    selected_assets = getattr(selected_strategy, "data_assets", ASSETS)
                    selected_daily = all_prices.loc[:, selected_assets]
                    selected_market_assets = getattr(selected_strategy, "market_data_assets", selected_assets)
                    selected_monthly = to_month_end(selected_daily.loc[:, list(selected_market_assets)])
                    selected_decision_prices = selected_daily if getattr(selected_strategy, "uses_daily_signals", False) else selected_monthly
                    selected_decisions = selected_strategy.decisions(selected_decision_prices)
                    comparison_inputs[selected_name] = ModelInput(
                        selected_name,
                        selected_decisions,
                        selected_monthly,
                        selected_daily,
                        getattr(selected_strategy, "benchmark_asset", "SPY"),
                        trading_fees=getattr(selected_strategy, "default_trading_fees", None),
                    )
                    if getattr(selected_strategy, "execution_market", None):
                        first_date, last_date = execution_bounds(selected_decisions, selected_daily, comparison_inputs[selected_name].benchmark_asset)
                    else:
                        first_date, last_date = common_monthly_period(selected_monthly)
                    if first_date is None or last_date is None:
                        raise ValueError(f"{selected_name} has no common monthly data.")
                    comparison_bounds.append((first_date, last_date))
                if len({model.benchmark_asset for model in comparison_inputs.values()}) != 1:
                    raise ValueError("Compare only models with the same buy-and-hold benchmark. The selected models use different benchmark assets or currencies.")
                comparison_start_min = max(first for first, _ in comparison_bounds).date()
                comparison_end_max = min(last for _, last in comparison_bounds).date()
                compare_start = min(max(st.session_state.get("compare_start", comparison_start_min), comparison_start_min), comparison_end_max)
                compare_end = min(max(st.session_state.get("compare_end", comparison_end_max), comparison_start_min), comparison_end_max)
                if compare_start > compare_end:
                    compare_start = comparison_start_min
                with workspace_setup:
                    config_left = st.container()
                    config_right = st.container()
                    with config_left:
                        compare_initial = st.number_input("Initial investment", min_value=1.0, value=100_000.0, step=1_000.0, key="comparison_initial")
                        compare_cost_pct = st.number_input("Transaction cost per entry/change (%)", min_value=0.0, max_value=10.0, value=0.0, step=0.01, key="comparison_cost_pct") / 100
                        compare_tax_enabled = st.toggle("Israeli capital-gains tax", value=False, key="comparison_tax_enabled")
                        compare_tax_rate = st.number_input("Tax rate (%)", min_value=0.0, max_value=100.0, value=DEFAULT_TAX_RATE * 100, step=0.1, key="comparison_tax_rate", disabled=not compare_tax_enabled) / 100
                    with config_right:
                        st.caption(f"Shared source-data window: {comparison_start_min} through {comparison_end_max}")
                        compare_start = st.date_input("Comparison start (holding-period end)", value=compare_start, min_value=comparison_start_min, max_value=comparison_end_max, key="compare_start")
                        compare_end = st.date_input("Comparison end (holding-period end)", value=compare_end, min_value=comparison_start_min, max_value=comparison_end_max, key="compare_end")
                        if compare_start > compare_end:
                            st.error("Comparison start must not be after comparison end.")
                            st.stop()
                model_comparison = compare_models(
                    comparison_inputs,
                    compare_initial,
                    compare_cost_pct,
                    compare_tax_enabled,
                    compare_tax_rate,
                    pd.Timestamp(compare_start),
                    pd.Timestamp(compare_end),
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                with workspace_setup, st.expander("Shared data coverage"):
                    st.dataframe(model_comparison.available_periods, use_container_width=True)
                st.success(f"All results below use **{model_comparison.common_index.min().date()} through {model_comparison.common_index.max().date()}** ({len(model_comparison.common_index)} complete monthly holding periods).")
                comparison_pre = {name: performance_metrics(backtest.monthly["pre_tax_value"], compare_initial) for name, backtest in model_comparison.results.items()}
                first_comparison = next(iter(model_comparison.results.values()))
                comparison_benchmark_label = f"{next(iter(comparison_inputs.values())).benchmark_asset} buy-and-hold"
                comparison_pre[comparison_benchmark_label] = performance_metrics(first_comparison.monthly["benchmark_value"], compare_initial)
                comparison_summary = pd.DataFrame(comparison_pre)
                comparison_years = len(model_comparison.common_index) / 12
                for name, backtest in model_comparison.results.items():
                    changes = int(backtest.monthly["allocation_change"].sum())
                    turnover = backtest.monthly["turnover"].sum() / comparison_years if "turnover" in backtest.monthly and comparison_years else changes / comparison_years if comparison_years else 0
                    comparison_summary.loc["Allocation changes", name] = changes
                    comparison_summary.loc["Average changes/year", name] = changes / comparison_years if comparison_years else 0
                    comparison_summary.loc["Annual turnover", name] = turnover
                compare_performance, compare_risk, compare_details, compare_returns = st.tabs(["Performance", "Drawdown", "Details", "Returns"])
                with compare_details:
                    st.subheader("Pre-tax results")
                with compare_details:
                    st.dataframe(comparison_summary.style.format("{:.2%}", subset=pd.IndexSlice[percentage_rows, :]).format("{:.2f}", subset=pd.IndexSlice[[row for row in ratio_rows + numeric_rows if row in comparison_summary.index], :]), use_container_width=True)

                pre_curves = pd.DataFrame({name: backtest.monthly["pre_tax_value"] for name, backtest in model_comparison.results.items()})
                pre_curves[comparison_benchmark_label] = first_comparison.monthly["benchmark_value"]
                with compare_performance:
                    render_analysis_chart(px.line(pre_curves, title="Pre-tax equity curves"), use_container_width=True)
                with compare_risk:
                    render_analysis_chart(px.line(pre_curves.div(pre_curves.cummax()).sub(1), title="Monthly drawdown"), use_container_width=True)
                annual_comparison = pd.DataFrame({name: annual_returns(backtest.monthly["pre_tax_monthly_return"]) for name, backtest in model_comparison.results.items()})
                annual_comparison[comparison_benchmark_label] = annual_returns(first_comparison.monthly["benchmark_monthly_return"])
                with compare_returns:
                    st.subheader("Annual returns")
                with compare_returns:
                    st.dataframe(annual_comparison.style.format("{:.2%}"), use_container_width=True)
                monthly_comparison = pd.DataFrame({name: backtest.monthly["pre_tax_monthly_return"] for name, backtest in model_comparison.results.items()})
                monthly_comparison[comparison_benchmark_label] = first_comparison.monthly["benchmark_monthly_return"]
                with compare_returns:
                    st.subheader("Monthly returns")
                with compare_returns:
                    st.dataframe(monthly_comparison.style.format("{:.2%}"), use_container_width=True)
                with compare_returns:
                    st.download_button("Download common-period monthly returns CSV", monthly_comparison.to_csv().encode("utf-8"), "haa_model_comparison_monthly_returns.csv", "text/csv", key="comparison_monthly_download")

                if compare_tax_enabled:
                    after_summary = pd.DataFrame({name: performance_metrics(backtest.monthly["after_tax_value"], compare_initial) for name, backtest in model_comparison.results.items()})
                    with compare_details:
                        st.subheader("After-tax results")
                    with compare_details:
                        st.dataframe(after_summary.style.format("{:.2%}", subset=pd.IndexSlice[["CAGR", "Total return", "Maximum drawdown", "Annualized volatility", "Best month", "Worst month"], :]).format("{:.2f}", subset=pd.IndexSlice[ratio_rows + ["Final value"], :]), use_container_width=True)
                    after_curves = pd.DataFrame({name: backtest.monthly["after_tax_value"] for name, backtest in model_comparison.results.items()})
                    with compare_performance:
                        render_analysis_chart(px.line(after_curves, title="After-tax equity curves"), use_container_width=True)
                    after_annual = pd.DataFrame({name: annual_returns(backtest.monthly["after_tax_monthly_return"]) for name, backtest in model_comparison.results.items()})
                    with compare_returns:
                        st.subheader("After-tax annual returns")
                    with compare_returns:
                        st.dataframe(after_annual.style.format("{:.2%}"), use_container_width=True)
                    after_monthly = pd.DataFrame({name: backtest.monthly["after_tax_monthly_return"] for name, backtest in model_comparison.results.items()})
                    with compare_returns:
                        st.subheader("After-tax monthly returns")
                    with compare_returns:
                        st.dataframe(after_monthly.style.format("{:.2%}"), use_container_width=True)
                    with compare_returns:
                        st.download_button("Download common-period after-tax monthly returns CSV", after_monthly.to_csv().encode("utf-8"), "haa_model_comparison_after_tax_monthly_returns.csv", "text/csv", key="comparison_after_tax_monthly_download")

                with compare_details:
                    st.subheader("Latest allocation in the shared period")
                    allocation_rows = []
                    for name, backtest in model_comparison.results.items():
                        latest = backtest.monthly.iloc[-1]
                        weights = latest.get("target_weights")
                        allocation = ", ".join(f"{asset} {weight:.0%}" for asset, weight in weights.items()) if isinstance(weights, dict) else latest["selected_asset"]
                        allocation_rows.append({"model": name, "signal_date": latest["signal_date"], "regime": latest["regime"], "target allocation": allocation})
                    st.dataframe(pd.DataFrame(allocation_rows).set_index("model"), use_container_width=True)
                    st.subheader("Model audit downloads")
                    for name, backtest in model_comparison.results.items():
                        st.download_button(f"Download {name} common-period audit CSV", backtest.audit.to_csv().encode("utf-8"), f"{name.lower().replace(' ', '_').replace('(', '').replace(')', '')}_comparison_audit.csv", "text/csv", key=f"comparison_audit_{name}")

if page == "Signals":
    with workspace_results:
        signal_model_name = model_name
        signal_strategy = MODEL_OPTIONS[signal_model_name]()
        if hasattr(signal_strategy, "risk_warning") and getattr(signal_strategy, "execution_frequency", "monthly") != "daily":
            st.warning(signal_strategy.risk_warning)
        signal_definition = definition_for_label(signal_model_name)
        signal_execution_currency = signal_definition.execution_currency
        signal_data_assets = getattr(signal_strategy, "data_assets", ASSETS)
        signal_momentum_assets = getattr(signal_strategy, "signal_assets", signal_data_assets)
        signal_prices = all_prices.loc[:, signal_data_assets]
        signal_market_assets = getattr(signal_strategy, "market_data_assets", signal_data_assets)
        signal_monthly, signal_monthly_input = monthly_strategy_input(signal_prices, signal_market_assets)
        signal_decision_prices = signal_prices if getattr(signal_strategy, "uses_daily_signals", False) else signal_monthly_input
        try:
            signal_decisions = signal_strategy.decisions(signal_decision_prices)
        except ValueError as exc:
            st.error(str(exc))
            st.stop()
        is_daily_execution = getattr(signal_strategy, "execution_frequency", "monthly") == "daily"
        signal_status = latest_actionable_signal(signal_decisions, signal_prices if is_daily_execution else signal_monthly, signal_market_assets)
        preview_status = None
        if signal_definition.strategy_mode != "buy_and_hold" and not is_daily_execution and not getattr(signal_strategy, "execution_market", None):
            preview_monthly, preview_price_as_of, preview_reason = month_to_date_snapshot(
                signal_monthly, signal_prices, signal_market_assets
            )
            if preview_reason is not None:
                preview_status = latest_preview_signal(pd.DataFrame(), preview_price_as_of)
            elif getattr(signal_strategy, "uses_daily_signals", False):
                preview_decisions = signal_strategy.decisions(
                    signal_prices.loc[:preview_price_as_of], include_current_month=True
                )
                preview_status = latest_preview_signal(preview_decisions, preview_price_as_of)
            else:
                preview_input = preview_monthly.join(
                    signal_prices.drop(columns=list(signal_market_assets), errors="ignore").reindex(preview_monthly.index, method="ffill")
                )
                preview_decisions = signal_strategy.decisions(preview_input)
                preview_status = latest_preview_signal(preview_decisions, preview_price_as_of)
        if is_daily_execution:
            title_column.title(daily_signal_heading(signal_status.decision))
            local_daily = signal_decisions.attrs.get("local_daily_execution", False)
            title_column.caption(f"Model: {signal_model_name} · EXPERIMENTAL · closing-price decision · next-session-{'close/NAV' if local_daily else 'open'} execution")
            if getattr(signal_strategy, "signal_calendar", None) == "XNYS":
                st.caption(f"US signals through {signal_decisions.index.max():%Y-%m-%d}; actual TASE prices through {signal_decisions.attrs['execution_prices_completed_through']:%Y-%m-%d}. The US close and TASE execution session are separate dates.")
            st.warning(signal_strategy.risk_warning)
            if signal_status.decision is None:
                st.error(signal_status.reason)
            else:
                signal = signal_status.decision
                st.dataframe(pd.DataFrame([{"Decision date": signal.decision_date.date(),
                    "Execution date (scheduled close/NAV)" if local_daily else "Execution date (scheduled open)": signal.scheduled_execution_date.date(), "Target": signal.selected_asset,
                    "State transition": signal.transition_reason, "RVol": signal.rvol,
                    "VR": signal.vr, "SPY vs SMA": signal.trend, "Credit 20-session change": signal.credit,
                    "Donchian lock": signal.donchian_lock, "Defensive sessions": signal.defensive_age}]), hide_index=True)
                if getattr(signal_strategy, "signal_calendar", None) == "XNYS":
                    st.caption("US data is considered complete after 17:00 New York. Execute at the first TASE session after the US close, modeled at closing/NAV prices; verify broker dealing deadlines. Targets are not actual holdings. US holidays retain the previous state without another indicator observation.")
                else:
                    st.caption("Israel: next TASE session's closing/NAV execution assumption; verify fund dealing deadlines with your broker. A session is considered complete after 20:00 Jerusalem time. The QLD substitute drifts between entry and annual resets; displayed weights are targets, not live holdings. No confirmed broker fill is implied." if local_daily else "This closing-price decision applies at the next trading session's OPEN. If the target changes, switch at that open; otherwise hold. The date is a schedule, not a confirmed broker fill. Targets reflect model state, not your actual holding. Today's close is considered complete only after 17:00 New York time.")
            daily_history_view, daily_data_view = st.tabs(["History", "Data"])
            with daily_history_view:
                date_columns = [column for column in ("decision_date", "scheduled_execution_date") if column in signal_decisions.columns]
                history_columns = date_columns + [column for column in signal_decisions.columns if column not in date_columns]
                st.dataframe(signal_decisions.loc[:, history_columns].sort_index(ascending=False), use_container_width=True)
                st.download_button("Download daily signal history CSV", signal_decisions.to_csv().encode("utf-8"), "rvol_shifter_daily_signals.csv", "text/csv")
            with daily_data_view:
                st.dataframe(source_metadata.loc[list(signal_data_assets)], use_container_width=True)
            st.stop()
        if signal_definition.strategy_mode == "buy_and_hold":
            title_column.title(signal_model_name)
            title_column.caption("Continuous holding · no app-generated timing signal")
            if signal_status.decision is None:
                st.error(signal_status.reason)
            elif signal_model_name == "TA-125 Smart Momentum":
                st.dataframe(pd.DataFrame([{
                    "Current allocation": "100% TA-125 Smart Momentum (5134713)",
                    "External signal": "None — Buy & Hold",
                    "Internal strategy": "Momentum weighting handled by the underlying index",
                }]), use_container_width=True, hide_index=True)
                st.info("This fund is held continuously. The TA-125 Smart Momentum index performs its own momentum selection and reweighting; the app does not produce BUY, SELL, or CASH timing instructions.")
                st.caption("Fund 5134713 uses public TASE/Maya history only. No synthetic or pre-fund history is used; Backtest and Compare begin at the actual available fund history.")
            else:
                holding = execution_security_label(str(signal_status.decision["selected_asset"]), signal_execution_currency)
                st.dataframe(pd.DataFrame([{
                    "Current allocation": f"100% {holding}",
                    "External signal": "None — Buy & Hold",
                    "Implementation": f"Continuous {holding} holding",
                }]), use_container_width=True, hide_index=True)
                st.info(f"{holding} is held continuously. There is no app-generated timing signal.")
                st.caption("Backtest and Compare use the actual available security history.")
        elif signal_status.decision is None:
            title_column.title("Signal")
            title_column.caption(f"Model: {signal_model_name} · Completed month-end signal")
            st.error(signal_status.reason)
        else:
            signal = signal_status.decision
            signal_date = pd.Timestamp(signal.name)
            execution_market = getattr(signal_strategy, "execution_market", None)
            effective_start = (observed_execution_date(signal_prices, signal_date, execution_assets(signal), execution_market)
                               if execution_market else first_trading_day_after(signal_prices, signal_date, execution_assets(signal)))
            previous = signal["previous_asset"] if pd.notna(signal["previous_asset"]) else "No prior allocation"
            weights = signal.get("target_weights", {signal["selected_asset"]: 1.0})
            if getattr(signal_strategy, "is_multi_asset", False):
                action = "Hold allocation" if not bool(signal["trade"]) else ("Establish allocation" if previous == "No prior allocation" else "Rebalance allocation")
                target_allocation = display_allocation(weights, signal_execution_currency)
            else:
                selected_security = execution_security_label(signal["selected_asset"], signal_execution_currency)
                previous_security = execution_security_label(str(previous), signal_execution_currency) if previous != "No prior allocation" else previous
                action = "Hold" if not bool(signal["trade"]) else (f"Buy {selected_security}" if previous == "No prior allocation" else f"Switch {previous_security} → {selected_security}")
                target_allocation = f"100% {selected_security}"
            title_column.title("Signals")
            title_column.caption(f"Model: {signal_model_name} · Completed month-end signal")
            signal_summary = pd.DataFrame([{
                "signal date": signal_date.date().isoformat(),
                "regime": str(signal["regime"]).replace("-", " ").title(),
                "instruction": action,
                "target allocation": target_allocation,
            }])
            with st.container(key="signal-current-allocation"):
                st.caption("CURRENT ALLOCATION")
                st.markdown(f"### {target_allocation}")
                signal_date_column, regime_column = st.columns(2)
                signal_date_column.metric("Signal date", signal_date.date().isoformat())
                regime_column.metric("Regime", str(signal["regime"]).replace("-", " ").title())
                st.markdown(f"**{action}**")
            signal_overview, signal_inputs, signal_history_view, signal_data_view = st.tabs(["Overview", "Rationale", "History", "Data"])
            with signal_overview, st.expander("Signal summary"):
                st.dataframe(signal_summary, use_container_width=True, hide_index=True)
            if effective_start is not None:
                st.info(f"Effective holding period: **{effective_start.date()}** until the next month-end decision.")
            else:
                st.warning("No later trading observation is available yet, so an effective start date cannot be shown.")
            with signal_overview, st.expander("Next month preview (provisional)", expanded=False):
                if preview_status is None or preview_status.decision is None:
                    st.info("No preview is available yet because a common current-month price row is not available.")
                else:
                    preview = preview_status.decision
                    preview_weights = preview.get("target_weights", {preview["selected_asset"]: 1.0})
                    if getattr(signal_strategy, "is_multi_asset", False):
                        preview_allocation = display_allocation(preview_weights, signal_execution_currency)
                    else:
                        preview_allocation = f"100% {execution_security_label(preview['selected_asset'], signal_execution_currency)}"
                    current_weights = weights if isinstance(weights, dict) else {signal["selected_asset"]: 1.0}
                    changed = preview_weights != current_weights
                    st.warning(
                        "**Provisional only — not a trading instruction.** This estimates the next month-end decision "
                        f"from prices available through **{preview_status.price_as_of.date()}**. It can change before month-end."
                    )
                    st.dataframe(pd.DataFrame([{
                        "price data through": preview_status.price_as_of.date().isoformat(),
                        "projected regime": str(preview["regime"]).replace("-", " ").title(),
                        "projected allocation": preview_allocation,
                        "change vs current signal": "Yes" if changed else "No",
                    }]), use_container_width=True, hide_index=True)
                    st.caption("The official signal remains the completed month-end decision above. This preview uses the latest common trading-day close in the current month and does not assume a future close.")
            with signal_inputs:
                st.subheader("Why this allocation")
                if isinstance(signal_strategy, (HAA4, HAA4Leveraged2x)):
                    if signal["regime"] == "risk-off":
                        holding = signal["selected_asset"] if isinstance(signal_strategy, HAA4Leveraged2x) else signal["defensive_winner"]
                        st.write(f"TIP 13612U momentum is not positive, so the model holds 100% of the higher-momentum defensive asset: {holding}.")
                    elif signal["replaced_offensive_assets"]:
                        mapped = f" Final holdings: {signal['mapped_holding_assets']}." if isinstance(signal_strategy, HAA4Leveraged2x) else ""
                        st.write(f"TIP 13612U momentum is positive, so the model selected {signal['selected_offensive_assets']}. The non-positive sleeve(s) {signal['replaced_offensive_assets']} were replaced with {signal['defensive_winner']}.{mapped}")
                    else:
                        holdings = signal["mapped_holding_assets"] if isinstance(signal_strategy, HAA4Leveraged2x) else signal["selected_offensive_assets"]
                        st.write(f"TIP 13612U momentum is positive and both selected offensive assets are positive, so the model holds {holdings} at 50% each.")
                elif isinstance(signal_strategy, (InflationCompassFast, InflationCompassStandard, InflationCompassSteady)):
                    st.write(f"Growth is {'up' if signal['growth_up'] else 'down'} and inflation is {'on' if signal['inflation_on'] else 'off'}, producing the {signal['regime'].replace('-', ' ')} allocation.")
                elif isinstance(signal_strategy, (GrowthInflationConcentrated, GrowthInflationDiversified)):
                    st.write(f"Growth is {'high' if signal['growth_up'] else 'low'} because SPY is {'above' if signal['growth_up'] else 'at or below'} its 200-day SMA. Inflation is {'high' if signal['inflation_on'] else 'low'} because the sector ratio is {'above' if signal['inflation_on'] else 'at or below'} its 200-day SMA, producing the {signal['regime']} allocation.")
                    if isinstance(signal_strategy, GrowthInflationConcentratedIsrael):
                        st.caption("The regime is calculated from U.S. market data; the displayed allocation is the corresponding TASE-listed ILS execution security.")
                elif isinstance(signal_strategy, VAAG4):
                    if signal["regime"] == "risk-on":
                        st.write(f"All four offensive assets have positive 13612W momentum, so VAA holds the highest-scoring offensive asset: {signal['offensive_winner']}.")
                    else:
                        st.write(f"{signal['breadth_bad_count']} offensive asset(s) have non-positive 13612W momentum. With B=1, breadth protection is active and VAA holds the best defensive asset: {signal['defensive_winner']}.")
                elif isinstance(signal_strategy, BAAG4Aggressive):
                    if signal["regime"] == "risk-on":
                        st.write(f"All four canaries have positive 13612W momentum, so BAA holds the highest-ranked offensive asset: {signal['selected_asset']}.")
                    elif signal["bil_replacements"]:
                        st.write(f"{signal['breadth_bad_count']} canary asset(s) have non-positive 13612W momentum, so BAA selected the top three defensive assets. {signal['bil_replacements']} ranked below BIL and were replaced with BIL.")
                    else:
                        st.write(f"{signal['breadth_bad_count']} canary asset(s) have non-positive 13612W momentum, so BAA holds the top three defensive assets: {signal['selected_asset']}.")
                elif isinstance(signal_strategy, GEM):
                    source_holding = signal.get("signal_selected_asset", signal["selected_asset"])
                    if signal["regime"] == "risk-off":
                        st.write("SPY's completed 12-month return is at or below BIL's, so GEM holds aggregate bonds.")
                    elif source_holding == "SPY":
                        st.write("SPY's completed 12-month return is above BIL's and at least VEU's, so GEM holds U.S. equities.")
                    else:
                        st.write("SPY's completed 12-month return is above BIL's, but VEU has the higher relative return, so GEM holds international equities.")
                elif isinstance(signal_strategy, GGCEMLinkOriginal):
                    source = signal.get("macro_source")
                    if signal["risk_on"]:
                        st.write(f"{source} set a risk-on regime. The model then selected the stronger 12-month equity leg: {signal.get('signal_selected_asset', signal['selected_asset'])}.")
                    else:
                        st.write(f"{source} set a risk-off regime. The model then selected the stronger 12-month defensive leg: {signal.get('signal_selected_asset', signal['selected_asset'])}.")
                elif isinstance(signal_strategy, OrthogonalAlpha):
                    if signal["satellite_asset"] == "BTAL":
                        st.write("BTAL's blended 1/3/6/12-month momentum is strictly greater than BIL's, so the 50% satellite holds BTAL alongside the permanent 25% QLD / 25% BTAL core.")
                    else:
                        st.write("BTAL's blended 1/3/6/12-month momentum is at or below BIL's, so the 50% satellite holds QLD alongside the permanent 25% QLD / 25% BTAL core.")
                elif hasattr(signal_strategy, "signal_details"):
                    st.dataframe(pd.DataFrame([signal_strategy.signal_details(signal)]), hide_index=True)
                elif isinstance(signal_strategy, (CenturyMomentum, CenturyMomentumIsrael)):
                    comparison = "above" if signal["trend_up"] else "at or below"
                    st.write(f"{signal_strategy.equity_asset}'s completed month-end close is {comparison} its 10-month SMA, so Century Momentum holds {execution_security_label(signal['selected_asset'], signal_execution_currency)}.")
                elif isinstance(signal_strategy, (HAAClassicNoQQQ, HAAClassicLeveragedNoQQQ)) and signal["regime"] == "risk-on":
                    if isinstance(signal_strategy, HAAClassicLeveragedNoQQQ):
                        st.write(f"TIP 13612U momentum is strictly positive, so the model selects the four highest-momentum 1x underlyings ({signal['selected_underlying_assets']}) and holds their mapped 2x ETFs ({signal['mapped_holding_assets']}).")
                    else:
                        st.write(f"TIP 13612U momentum is strictly positive, so the model selects the four highest-momentum offensive assets: {signal['selected_assets']}.")
                elif isinstance(signal_strategy, (HAAClassicNoQQQ, HAAClassicLeveragedNoQQQ)):
                    if isinstance(signal_strategy, HAAClassicLeveragedNoQQQ):
                        st.write(f"TIP 13612U momentum is not positive, so the model compares 1x IEF and BIL momentum and holds the mapped defensive asset: {signal['selected_asset']}.")
                    else:
                        st.write(f"TIP 13612U momentum is not positive, so the model selects the higher-momentum defensive asset: {signal['selected_asset']}.")
                elif isinstance(signal_strategy, HAASimpleIsrael) and signal["regime"] == "risk-on":
                    st.write("TIP and CSPX_IL 13612U momentum are both strictly positive, so the model selects CSPX — 1159250.")
                elif isinstance(signal_strategy, HAASimpleIsrael):
                    selected_security = execution_security_label(signal["selected_asset"], signal_execution_currency)
                    st.write(f"At least one of TIP or CSPX_IL 13612U momentum is not positive, so the model selects the higher-momentum Israeli defensive security: {selected_security}.")
                elif signal["regime"] == "risk-on":
                    holding = "SSO" if isinstance(signal_strategy, HAASimpleLeveraged2x) else "SPY"
                    st.write(f"SPY and TIP 13612U momentum are both strictly positive, so the model selects {holding}.")
                else:
                    st.write(f"At least one of SPY or TIP 13612U momentum is not positive, so the model selects the higher-momentum defensive asset: {signal['selected_asset']}.")
                if isinstance(signal_strategy, (InflationCompassFast, InflationCompassStandard, InflationCompassSteady)):
                    window = signal_strategy.momentum_window
                    compass_inputs = pd.DataFrame([{
                        "SPY close": signal["SPY_price"],
                        "SPY 200-day SMA": signal["SPY_200d_sma"],
                        "Growth up": signal["growth_up"],
                        "T5YIE date (lagged)": signal["t5yie_lag_date"],
                        "T5YIE (lagged)": signal["t5yie_lagged"],
                        f"T5YIE {window}-day date": signal["t5yie_momentum_date"],
                        f"T5YIE {window}-day value": signal["t5yie_momentum_value"],
                        "Breakeven momentum": signal["breakeven_momentum"],
                        "Inflation indicator": signal["inflation_indicator"],
                        f"{window}-day indicator slope": signal["indicator_momentum_slope"],
                        "Asset momentum": signal["asset_momentum"],
                        "Inflation on": signal["inflation_on"],
                    }])
                    st.dataframe(compass_inputs.style.format({"SPY close": "{:.4f}", "SPY 200-day SMA": "{:.4f}", "T5YIE (lagged)": "{:.4f}", f"T5YIE {window}-day value": "{:.4f}", "Inflation indicator": "{:.6f}", f"{window}-day indicator slope": "{:.8f}"}), use_container_width=True, hide_index=True)
                    st.caption(f"T5YIE is read from the prior available trading-day observation. Both confirmation windows use {window} valid trading observations.")
                elif isinstance(signal_strategy, (GrowthInflationConcentrated, GrowthInflationDiversified)):
                    timing_inputs = pd.DataFrame([{
                        "SPY close": signal["SPY_price"],
                        "SPY 200-day SMA": signal["SPY_200d_sma"],
                        "Growth state": "High" if signal["growth_up"] else "Low",
                        "Inflation-positive basket": signal["positive_sector_basket"],
                        "Inflation-negative basket": signal["negative_sector_basket"],
                        "Inflation ratio": signal["inflation_ratio"],
                        "Inflation ratio 200-day SMA": signal["inflation_ratio_200d_sma"],
                        "Inflation state": "High" if signal["inflation_on"] else "Low",
                    }])
                    st.dataframe(timing_inputs.style.format({"SPY close": "{:.4f}", "SPY 200-day SMA": "{:.4f}", "Inflation-positive basket": "{:.4f}", "Inflation-negative basket": "{:.4f}", "Inflation ratio": "{:.6f}", "Inflation ratio 200-day SMA": "{:.6f}"}), use_container_width=True, hide_index=True)
                    st.caption("The inflation ratio is the equal-weighted inflation-positive sector basket divided by the equal-weighted inflation-negative sector basket. Both states use completed daily data at month-end.")
                elif isinstance(signal_strategy, VAAG4):
                    vaa_inputs = pd.DataFrame([{
                        "Bad offensive assets": signal["breadth_bad_count"],
                        "Breadth threshold (B)": signal["breadth_threshold"],
                        "Top offensive": signal["offensive_winner"],
                        "Top defensive": signal["defensive_winner"],
                        **{f"{asset} 13612W": signal[f"{asset}_13612w"] for asset in signal_strategy.data_assets},
                    }])
                    st.dataframe(vaa_inputs.style.format({column: "{:.6f}" for column in vaa_inputs.columns if column.endswith("13612W")}), use_container_width=True, hide_index=True)
                    st.caption("13612W = (12×1-month return + 4×3-month return + 2×6-month return + 12-month return) / 4. Momentum equal to zero is non-positive.")
                elif isinstance(signal_strategy, BAAG4Aggressive):
                    baa_inputs = pd.DataFrame([{
                        "Non-positive canaries": signal["breadth_bad_count"],
                        "Selected defensive assets": signal["selected_defensive_assets"] or "—",
                        "BIL replacements": signal["bil_replacements"] or "—",
                        **{f"{asset} 13612W": signal[f"{asset}_13612w"] for asset in signal_strategy.canary_assets},
                        **{f"{asset} SMA(12)": signal[f"{asset}_sma12"] for asset in signal_strategy.signal_assets},
                    }])
                    st.dataframe(baa_inputs.style.format({column: "{:.6f}" for column in baa_inputs.columns if column.endswith("13612W") or column.endswith("SMA(12)")}), use_container_width=True, hide_index=True)
                    st.caption("BAA ranks by current month-end price ÷ the average of the current and prior twelve month-ends − 1. Its canaries use 13612W; any value at or below zero activates defense.")
                elif isinstance(signal_strategy, GEM):
                    gem_inputs = pd.DataFrame([{
                        "SPY 12-month return": signal["SPY_12m_return"],
                        "VEU 12-month return": signal["VEU_12m_return"],
                        "AGG 12-month return": signal["AGG_12m_return"],
                        "BIL 12-month return": signal["BIL_12m_return"],
                        "Published holding": signal.get("signal_selected_asset", signal["selected_asset"]),
                    }])
                    st.dataframe(gem_inputs.style.format({column: "{:.2%}" for column in gem_inputs.columns if column.endswith("return")}), use_container_width=True, hide_index=True)
                    st.caption("GEM compares completed 12-month returns. SPY must strictly exceed BIL; an exact SPY/VEU tie selects SPY.")
                elif isinstance(signal_strategy, GGCEMLinkOriginal):
                    ggcem_inputs = pd.DataFrame([{
                        "CLI diffusion (prior month)": signal["oecd_cli_diffusion"],
                        "Regime source": signal["macro_source"],
                        "Risk-on": signal["risk_on"],
                        "SPY 12-month return": signal["SPY_12m_return"],
                        "VEU 12-month return": signal["VEU_12m_return"],
                        "IEF 12-month return": signal["IEF_12m_return"],
                        "BIL 12-month return": signal["BIL_12m_return"],
                    }])
                    st.dataframe(ggcem_inputs.style.format({column: "{:.2%}" for column in ggcem_inputs.columns if "return" in column or "diffusion" in column}), use_container_width=True, hide_index=True)
                    st.caption("Risk-on requires OECD diffusion strictly above 50%. The prior-month reading applies the publication lag; if unavailable, SPY-versus-BIL is the visible failsafe.")
                elif isinstance(signal_strategy, OrthogonalAlpha):
                    alpha_inputs = pd.DataFrame([{
                        "BTAL blended momentum": signal["BTAL_13612u"],
                        "BIL blended momentum": signal["BIL_13612u"],
                        "Satellite": signal["satellite_asset"],
                        "Core": "QLD 25% / BTAL 25%",
                        "Target allocation": display_allocation(signal["target_weights"], signal_execution_currency),
                    }])
                    st.dataframe(alpha_inputs.style.format({"BTAL blended momentum": "{:.6f}", "BIL blended momentum": "{:.6f}"}), use_container_width=True, hide_index=True)
                    st.caption("Blended momentum = (1-month return + 3-month return + 6-month return + 12-month return) / 4. A tie allocates the satellite to QLD.")
                elif isinstance(signal_strategy, (CenturyMomentum, CenturyMomentumIsrael)):
                    equity_asset = signal_strategy.equity_asset
                    century_inputs = pd.DataFrame([{
                        f"{equity_asset} close": signal[f"{equity_asset}_price"],
                        f"{equity_asset} 10-month SMA": signal[f"{equity_asset}_10m_sma"],
                        "Trend state": f"Above SMA — hold {equity_asset}" if signal["trend_up"] else f"At/below SMA — hold {signal_strategy.defensive_asset}",
                    }])
                    st.dataframe(century_inputs.style.format({f"{equity_asset} close": "{:.4f}", f"{equity_asset} 10-month SMA": "{:.4f}"}), use_container_width=True, hide_index=True)
                    st.caption(f"The SMA uses the ten completed month-end closes including the current signal close. A tie selects {signal_strategy.defensive_asset}; the decision takes effect on the next available trading day.")
                else:
                    price_columns = [f"{asset}_price" for asset in signal_momentum_assets if f"{asset}_price" in signal.index]
                    momentum_columns = [f"{asset}_13612u" for asset in signal_momentum_assets if f"{asset}_13612u" in signal.index]
                    inputs = pd.DataFrame({
                        "month-end price": {column.removesuffix("_price"): signal[column] for column in price_columns},
                        "13612U momentum": {column.removesuffix("_13612u"): signal[column] for column in momentum_columns},
                    }).T
                    st.dataframe(inputs.style.format("{:.6f}"), use_container_width=True)
                    st.caption("13612U = (1-month return + 3-month return + 6-month return + 12-month return) / 4. The leveraged model uses SPY and TIP—not SSO momentum—to determine its gate.")
        if signal_definition.strategy_mode == "buy_and_hold" or signal_status.decision is None:
            signal_history_view, signal_data_view = st.tabs(["History", "Data"])
        history_columns = ["regime", "selected_asset", "previous_asset", "trade"]
        execution_market = getattr(signal_strategy, "execution_market", None)
        if execution_market and not signal_decisions.empty:
            history_columns += ["source_month_end", "GLD_12m_return", "IEF_12m_return", "both_positive", "execution_currency"]
        if "target_weights" in signal_decisions:
            history_columns.insert(2, "target_weights")
        if signal_decisions.empty:
            history = pd.DataFrame(columns=[*history_columns, "effective_start"])
            history.index.name = "signal_date"
        else:
            history = signal_decisions.loc[:, history_columns].copy()
            history["effective_start"] = [
                observed_execution_date(signal_prices, date, execution_assets(history.loc[date]), execution_market)
                if execution_market else first_trading_day_after(signal_prices, date, execution_assets(history.loc[date]))
                for date in history.index
            ]
            if "target_weights" in history:
                history["target_weights"] = history["target_weights"].map(lambda weights: ", ".join(f"{asset} {weight:.0%}" for asset, weight in weights.items()))
            history.index = pd.to_datetime(history.index).strftime("%Y-%m-%d")
            history = history.rename_axis("signal_date")
        with signal_history_view:
            st.dataframe(history.sort_index(ascending=False), use_container_width=True)
            st.download_button("Download signal history CSV", history.to_csv().encode("utf-8"), f"{signal_strategy.name.lower().replace(' ', '_').replace('(', '').replace(')', '')}_signal_history.csv", "text/csv")
        with signal_data_view:
            st.caption("This signal uses completed month-end data only. Backtest settings do not affect it.")
            if isinstance(signal_strategy, HAASimpleIsrael) and tase_warning:
                st.warning(f"Public TASE/Maya retrieval issue: {tase_warning}")
            if isinstance(signal_strategy, (InflationCompassFast, InflationCompassStandard, InflationCompassSteady)) and fred_warning:
                st.warning(f"FRED retrieval issue: {fred_warning}")
            if isinstance(signal_strategy, GGCEMLinkOriginal) and oecd_warning:
                st.warning(f"OECD CLI retrieval issue: {oecd_warning}. This signal is using the disclosed SPY/BIL failsafe.")
            st.dataframe(source_metadata.loc[list(signal_data_assets)], use_container_width=True)
            raw_ranges = date_ranges(signal_prices)
            st.dataframe(raw_ranges, use_container_width=True)
            st.caption(f"Latest eligible completed month: {signal_status.completed_through.date()}. A partial current month is never presented as a final signal.")
        st.caption("Rules-based informational signal only; not investment advice. You are responsible for any trading decision and execution.")

if page == "Rules":
    title_column.title("Rules")
    st.subheader("Model rules")
    st.markdown(MODEL_RULES[model_name])
    if hasattr(strategy, "risk_warning") and getattr(strategy, "execution_frequency", "monthly") != "daily":
        st.warning(strategy.risk_warning)
    if getattr(strategy, "execution_frequency", "monthly") == "daily":
        st.warning(strategy.risk_warning)
        st.caption("Single-strategy and same-currency portfolio Backtests are available with drift, quarterly RVol cap or annual sleeve reset. Israel uses actual ILS history and next-session closing/NAV execution. Portfolio Compare remains USD-only; generic monthly Research does not support daily strategies.")
        st.dataframe(ranges, use_container_width=True, hide_index=True)
        st.stop()
    if model_definition.strategy_mode == "buy_and_hold" and model_name == "Buy and Hold SPY":
        st.info("SPY is held continuously. Unlike externally timed strategies, it has no app-generated BUY, SELL, or CASH signal.")
        st.markdown("**Market:** United States<br>**Fund:** SPDR S&P 500 ETF Trust (SPY)<br>**Benchmark:** S&P 500<br>**Implementation:** Buy & Hold<br>**Signal frequency:** None<br>**History:** Actual SPY ETF history only (no pre-ETF splice)", unsafe_allow_html=True)
    elif model_name in {"Buy and Hold S&P 500 x3 Israel", "Buy and Hold DAX x3 Monthly Israel", "Buy and Hold TA-125 x3 Israel", "Buy and Hold Nasdaq-100 x3 Monthly Israel", "Buy and Hold SPY Israel", "Buy and Hold ACWI", "Buy and Hold Global Israel", "Buy and Hold QQQ", "Buy and Hold QQQ Israel", "Buy and Hold Gold GLD", "Buy and Hold Gold Israel", "Buy and Hold Harel Government Bonds Israel", "Buy and Hold IEF"}:
        holding = execution_security_label(strategy.data_assets[0], model_definition.execution_currency)
        st.info(f"{holding} is held continuously. There is no app-generated timing signal.")
        st.write(f"Execution currency: {model_definition.execution_currency}. History: actual available security prices.")
    elif model_definition.strategy_mode == "buy_and_hold":
        st.info("Internally managed momentum strategy: the fund is held continuously and the underlying index manages momentum weighting. Unlike externally timed strategies, it has no app-generated BUY, SELL, or CASH signal.")
        st.write("**Market:** Israel  \\n+**Fund:** Migdal MTF TA-125 Smart Momentum (5134713)  \\n+**Underlying index:** TA-125 Smart Momentum  \\n+**Implementation:** Buy & Hold  \\n+**Signal frequency:** None  \\n+**Review frequency:** Annual  \\n+**Evidence status:** Limited / developing  \\n+**Suggested portfolio maximum:** 20% (guidance only)")

    with st.expander("Implementation and data notes", expanded=False):
        st.markdown("""**13612U:** `(1-month return + 3-month return + 6-month return + 12-month return) / 4`. Each return is `price at signal date / price at its historical month-end - 1`. This implementation therefore requires 12 earlier observations of each asset it actually needs and uses no later prices.

**Data:** TIP and all non-Israel assets use Yahoo Finance. HAA-Simple Israel retrieves CSPX_IL (1159250), IEF_IL (1159268), and AYALON_KASPIT (5136866) from public TASE/Maya endpoints through tasekit; the ETF adapter uses adjusted close when available, then published NAV, then end-of-day close, while the mutual fund uses its published Maya redemption price. Public endpoints may change or be blocked, so this source is for personal research and CSV replacement remains available. Enter `ASSET=YAHOO_TICKER` mappings only for Yahoo-sourced roles in the sidebar. Uploaded CSV data replaces an asset’s entire history; use one uploader and name files with their target role, e.g. `SSO.csv`. No missing ETF or fund history is fabricated.

**Tax:** applies only when an existing position is sold due to an allocation change. It tracks cost basis and loss carryforward, never taxes the final unrealized position, and is independent of the strategy module.""")
    st.write(f"First valid signal date: **{first_signal.date()}**")
    with st.expander("Data coverage", expanded=False):
        if isinstance(strategy, HAASimpleIsrael) and tase_warning:
            st.warning(f"Public TASE/Maya retrieval issue: {tase_warning}")
        if isinstance(strategy, (InflationCompassFast, InflationCompassStandard, InflationCompassSteady)) and fred_warning:
            st.warning(f"FRED retrieval issue: {fred_warning}")
        if isinstance(strategy, GGCEMLinkOriginal) and oecd_warning:
            st.warning(f"OECD CLI retrieval issue: {oecd_warning}. The strategy falls back to the disclosed SPY/BIL regime gate.")
        st.dataframe(source_metadata.loc[list(data_assets)].join(date_ranges(prices)), use_container_width=True)
        missing = monthly[monthly.isna().any(axis=1)]
        st.write(f"Months with at least one missing canonical price: **{len(missing)}**")
    audit_momentum_assets = getattr(strategy, "signal_assets", data_assets)
    audit_columns = [f"{asset}_price" for asset in data_assets]
    if hasattr(strategy, "signal_details"):
        audit_columns += ["source_month_end", "GLD_12m_return", "IEF_12m_return", "both_positive", "execution_currency"]
    if not isinstance(strategy, (BAAG4Aggressive, CenturyMomentum, CenturyMomentumIsrael, GEM, GrowthInflationConcentrated, GrowthInflationDiversified, VAAG4, OrthogonalAlpha)):
        audit_columns += [f"{asset}_13612u" for asset in audit_momentum_assets]
    if isinstance(strategy, (HAAClassicNoQQQ, HAAClassicLeveragedNoQQQ, HAA4, HAA4Leveraged2x)):
        audit_columns += [f"{asset}_rank" for asset in strategy.offensive_assets] + ["selected_assets", "target_weights", "previous_weights"]
        if isinstance(strategy, (HAA4, HAA4Leveraged2x)):
            audit_columns += ["defensive_winner", "selected_offensive_assets", "replaced_offensive_assets"]
        if isinstance(strategy, HAA4Leveraged2x):
            audit_columns += ["selected_underlying_assets", "mapped_holding_assets"]
    if isinstance(strategy, (InflationCompassFast, InflationCompassStandard, InflationCompassSteady)):
        audit_columns += ["SPY_200d_sma", "t5yie_lag_date", "t5yie_lagged", "t5yie_momentum_date", "t5yie_momentum_value", "positive_basket_growth", "negative_basket_growth", "inflation_indicator", "indicator_momentum_slope", "growth_up", "inflation_level", "breakeven_momentum", "asset_momentum", "inflation_on", "target_weights", "previous_weights"]
        if isinstance(strategy, HAAClassicLeveragedNoQQQ):
            audit_columns += ["selected_underlying_assets", "mapped_holding_assets"]
    if isinstance(strategy, (GrowthInflationConcentrated, GrowthInflationDiversified)):
        audit_columns += ["SPY_200d_sma", "positive_sector_basket", "negative_sector_basket", "inflation_ratio", "inflation_ratio_200d_sma", "growth_up", "inflation_on", "target_weights", "previous_weights"]
    if isinstance(strategy, VAAG4):
        audit_columns += [f"{asset}_13612w" for asset in data_assets] + ["breadth_bad_count", "breadth_threshold", "offensive_winner", "defensive_winner", "target_weights", "previous_weights"]
    if isinstance(strategy, BAAG4Aggressive):
        audit_columns += [f"{asset}_13612w" for asset in strategy.canary_assets] + [f"{asset}_sma12" for asset in data_assets] + ["breadth_bad_count", "selected_defensive_assets", "bil_replacements", "target_weights", "previous_weights"]
    if isinstance(strategy, GEM):
        audit_columns += [f"{asset}_12m_return" for asset in strategy.signal_assets] + ["signal_selected_asset"]
    if isinstance(strategy, GGCEMLinkOriginal):
        audit_columns += [f"{asset}_12m_return" for asset in strategy.signal_assets] + ["oecd_cli_diffusion", "macro_source", "risk_on", "signal_selected_asset"]
    if isinstance(strategy, OrthogonalAlpha):
        audit_columns += ["BTAL_13612u", "BIL_13612u", "satellite_asset", "target_weights", "previous_weights"]
    if isinstance(strategy, (CenturyMomentum, CenturyMomentumIsrael)):
        audit_columns += [f"{strategy.equity_asset}_10m_sma", "trend_up"]
    audit_columns += ["regime", "selected_asset", "previous_asset", "trade", "execution_date", "holding_end", "holding_period_return"]
    if getattr(strategy, "actual_history_only", False):
        audit_columns += [column for column in result.audit if column.startswith("history_")]
    audit = result.audit[[column for column in audit_columns if column in result.audit.columns]]
    with st.expander("Monthly audit table"):
        st.dataframe(audit.style.format("{:.6f}", subset=[c for c in audit.columns if c.endswith("13612u") or c.endswith("return")]), use_container_width=True)
        st.download_button("Download audit CSV", audit.to_csv().encode("utf-8"), f"{strategy.name.lower().replace(' ', '_').replace('(', '').replace(')', '')}_monthly_audit.csv", "text/csv")
    with st.expander("Raw and monthly data used", expanded=False):
        raw_tab, monthly_tab = st.tabs(["Daily", "Month-end"])
        with raw_tab:
            st.dataframe(prices, use_container_width=True)
        with monthly_tab:
            st.dataframe(monthly, use_container_width=True)
    st.caption("Automated validation: run `pytest` locally; tests cover strategy selection, timing, benchmark dates, tax realization, conditional early risk-on execution, and a hand-calculated 13612U example.")
