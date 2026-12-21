"""Today: public sleeve calculations, fresh private read-only composition."""
from time import perf_counter
import math
import json
import re
from pathlib import Path
import pandas as pd
from haa.constants import ASSETS
from haa.tase_data import plain_holding_provenance
from haa.model_catalog import MODEL_CATALOG, definition_for_label
from haa.portfolio_signals import portfolio_signal, monthly_strategy_input
from haa.portfolio import execution_security_label, total_weight
from haa.rebalance_holdings import (combined_targets, companion_anchor_map, sleeve_target_ids, compare_holdings, excluded_holdings,
                                    rebalance_targets, number)
from haa.signals import month_to_date_snapshot, latest_preview_signal
from haa.strategies.gold_cross_asset import GoldCrossAsset
from haa.strategies.inflation_compass_steady import InflationCompassBase
from . import signals as signals_page
from .cache import ResultCache, data_version, digest
from .signals_presentation import display_allocation
from .signals_wire import clean, table
from . import rebalance_quotes as market

from haa.my_funds import registered_fund, valuations
from .fund_scope import require_portfolio_funds

MODEL_OPTIONS = {m.label: m.model_class for m in MODEL_CATALOG}
RESULTS = ResultCache()
WORDS = json.loads((Path(__file__).resolve().parents[1]/"web/content/today.json").read_text())


def preview_for(model_label, all_prices, clock=None):
    # The inner helper is verbatim app.py source; the frame is request-local,
    # never a mutable process-global frame shared by concurrent users.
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
    model = MODEL_OPTIONS.get(model_label)
    if model is not None and issubclass(model, GoldCrossAsset):
        strategy = model()
        prices = all_prices.loc[:, list(strategy.signal_assets)]
        clock = utc_now() if clock is None else clock
        # Gold needs only GLD/IEF for a provisional allocation; local execution
        # NAVs do not determine its signal or the USD price-through date.
        _, price_as_of, reason = month_to_date_snapshot(prices.iloc[:0], prices, strategy.signal_assets, as_of=clock)
        if reason is not None or price_as_of is None:
            return None, reason or "No common current-month price row is available."
        decisions = strategy.decisions(prices.loc[:price_as_of], as_of=clock, include_current_month=True)
        status = latest_preview_signal(decisions, price_as_of)
        if status.decision is None:
            return None, status.reason or "No preview is available."
        decision = status.decision
        return {"decision": decision, "weights": dict(decision["target_weights"]), "price_as_of": status.price_as_of}, None
    if getattr(model, "execution_market", None):
        return None, "This sleeve uses completed months only."
    preview, reason = next_portfolio_preview(model_label)
    if (preview is None and model is not None and issubclass(model, InflationCompassBase)
            and reason == "No preview is available: insufficient valid history."
            and all_prices["T5YIE"].dropna().empty):
        return None, "Could not load the five-year inflation expectations data (T5YIE) from the St. Louis Fed."
    return preview, reason


class Unavailable(Exception):
    def __init__(self, payload):
        self.payload = payload


def utc_now():
    return pd.Timestamp.now(tz="UTC")


def cached_sleeve(definition, prices, metadata, warnings, code, clock, include_preview=True):
    """Public observations in, public cached piece out. No private inputs."""
    rows = {str(asset): [{"date": day.isoformat(), "value": clean(value)} for day, value in prices[asset].items()] for asset in prices}
    version = data_version(rows)
    strategy = definition.model_class()
    cutoff = str(strategy.completed_cutoff(clock)) if hasattr(strategy, "completed_cutoff") else None
    params = {"engine_code": code, "utc_date": str(clock.date()), "daily_cutoff": cutoff,
              "sources": digest(table(metadata)), "presentation": "today-v2", "content":digest(WORDS), "include_preview": include_preview}
    try:
        if warnings or registered_fund(definition.label):
            # Retrieval failures must not be hidden by an earlier valid hit.
            result = build_sleeve(definition, prices, metadata, warnings, include_preview, clock=clock)
            return result, {"hit": None, "warnings": ["Unavailable or degraded sleeve result was not cached."] if warnings else []}, version
        result, info = RESULTS.run(model=definition.label, params=params, start=str(prices.index.min()), end=str(prices.index.max()),
                                  version=version, compute=lambda: build_sleeve(definition, prices, metadata, warnings, include_preview, clock=clock))
    except Unavailable as exc:
        result = exc.payload
        info = {"hit": None, "warnings": ["Unavailable or degraded sleeve result was not cached."]}
    return result, info, version


def build_sleeve(definition, prices, metadata, warnings, include_preview=True, *, clock=None):
    model = definition.model_class
    signal, reason = (portfolio_signal(model, prices, as_of=clock) if getattr(model, "execution_market", None)
                      else portfolio_signal(model, prices))
    result = {"model": definition.label, "currency": definition.execution_currency,
              "current": None, "reason": reason, "preview": None, "preview_reason": None,
              "metadata": table(metadata), "warnings": list(warnings), "data_ranges": table(signals_page.data.date_ranges(prices))}
    if signal is None and reason and reason.startswith((
            "No complete monthly price row is available for", "No actionable signal: missing completed-month price data")):
        result["not_ready"] = True
    if getattr(model, "actual_history_only", False):
        assets = getattr(model, "data_assets", ASSETS)
        provenance = plain_holding_provenance(metadata, assets)
        result["provenance"] = table(provenance)
        result["provenance_csv"] = provenance.to_csv()
        result["history_note"] = WORDS["buyHoldNote"]
        for asset, row in provenance.iterrows():
            if row.history_kind != "Actual fund history":
                result["warnings"].append(WORDS["proxyWarning"].format(asset=asset,kind=row.history_kind))
            elif row.price_field in {"Published ETF NAV", "End-of-day close"}:
                result["warnings"].append(WORDS["totalReturnWarning"].format(asset=asset,field=row.price_field))
    if signal is not None:
        decision = signal["decision"]
        result["current"] = {"decision": signals_page.decision_record(decision), "weights": signal["weights"],
            "signal_date": pd.Timestamp(decision.name).isoformat(), "regime": decision["regime"],
            "trade": bool(decision.get("trade", False)),
            "holding": display_allocation(signal["weights"], definition.execution_currency),
            "status": f"Ready · {decision['regime']}"}
        if getattr(model, "execution_market", None):
            strategy = signal["strategy"]
            result["current"]["signal_details"] = strategy.signal_details(decision)
            if signals_page.observed_execution_date(strategy, prices, pd.Timestamp(decision.name), decision) is None:
                result["current"]["execution_pending"] = True
                result["current"]["status"] = WORDS["executionPending"]
    if not include_preview:
        result = clean(result)
        if warnings or signal is None: raise Unavailable(result)
        return result
    try:
        preview, error = preview_for(definition.label, prices, clock)
    except Exception as exc:
        result["preview_reason"] = signals_page.safe_error(exc)
        raise Unavailable(clean(result)) from None
    result["preview_reason"] = error
    if preview is not None:
        result["preview"] = {"decision": signals_page.decision_record(preview["decision"]), "weights": preview["weights"],
                             "price_as_of": preview["price_as_of"].isoformat(),
                             "allocation": display_allocation(preview["weights"], definition.execution_currency)}
    skipped_preview = (definition.strategy_mode == "buy_and_hold"
                       or getattr(model, "execution_frequency", "monthly") == "daily"
                       or getattr(model, "execution_market", None))
    # Expected continuous/daily messages are not failures. Missing monthly
    # previews, failed inputs and unavailable current signals are not cached.
    result = clean(result)
    if warnings or signal is None or (preview is None and not skipped_preview):
        raise Unavailable(result)
    return result


def public_sleeve(label, code, clock=None, include_preview=True):
    """No portfolio, user, sleeve weight, capital or FX arguments enter here."""
    started = perf_counter()
    clock = utc_now() if clock is None else pd.Timestamp(clock)
    definition = definition_for_label(label)
    try:
        prices, metadata, warnings = signals_page.load_inputs(definition)
        prices = prices.loc[prices.index <= clock.tz_localize(None)]
        loaded = perf_counter()
        result, cache, version = cached_sleeve(definition, prices, metadata, warnings, code, clock, include_preview)
        result.update(cache=cache, data_version=version, fallback_warnings=[signals_page.LIVE_NOTICE],
                      timing={"data_source": prices.attrs.get("input_source"),
                              "load_seconds": round(loaded-started, 6), "calculation_or_cache_seconds": round(perf_counter()-loaded, 6),
                              "total_seconds": round(perf_counter()-started, 6)})
        return clean(result)
    except Exception as exc:
        return {"model": label, "currency": definition.execution_currency, "current": None,
                "reason": signals_page.safe_error(exc), "preview": None, "preview_reason": signals_page.safe_error(exc),
                "warnings": [], "fallback_warnings": [signals_page.LIVE_NOTICE], "metadata": None, "data_ranges": None,
                "cache": {"hit": None, "warnings": ["Failed sleeve result was not cached."]},
                "timing": {"total_seconds": round(perf_counter()-started, 6)}}


def finite(value, *, positive=False):
    if isinstance(value, bool) or value is None:
        raise ValueError()
    value = float(value)
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError()
    return value


def allocation_display(weights, currency):
    """Today-only label pieces; shared execution labels and weights stay unchanged."""
    single = len(weights) == 1 and next(iter(weights.values())) == 1
    rows = []
    # Match the existing amount-row order so multi-holding columns line up.
    for asset, weight in sorted(weights.items()):
        fund = registered_fund(asset)
        if fund:
            rows.append({"name": fund["name"], "security_number": fund["identifier"],
                         "weight_text": None if single else f"{weight:.0%}"})
            continue
        label = execution_security_label(asset, currency)
        match = re.fullmatch(r"(.+?)\s+[-–—]\s+(\d+)", label) if currency == "ILS" else None
        rows.append({"name": match[1] if match else label,
                     "security_number": match[2] if match else None,
                     "weight_text": None if single else f"{weight:.0%}"})
    return rows


def preview_kind(reason):
    return {
        "This sleeve is held continuously and has no next-month timing preview.": "always_held",
        "This sleeve uses completed daily signals, not a next-month preview. Review its daily Signals page.": "daily_signals",
    }.get(reason, "no_preview" if reason is not None else None)


def published_quote_available(quote, clock):
    """Display estimates need a real, dated observation, never an invented NAV."""
    try:
        stamp = pd.Timestamp(quote["as_of"])
        return (not quote.get("error") and not pd.isna(stamp)
                and stamp.tz_localize(None).normalize() <= clock.tz_localize(None).normalize()
                and finite(quote["price"], positive=True) > 0)
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


def compose(portfolios, account, code, clock=None, include_preview=True):
    """Fresh private composition, never passed to ResultCache or a save helper."""
    started = perf_counter()
    clock = utc_now() if clock is None else pd.Timestamp(clock)
    defaults = [p for p in portfolios if isinstance(p, dict) and p.get("is_default") is True]
    has_holdings = bool(account and (account.get("positions") or number(account.get("cash_ils", 0))))
    result = {"has_default": bool(defaults), "has_holdings": has_holdings, "caption": None, "issues": [], "signals": [], "comparison": None, "actions": [], "action_notice": None, "pot_total": None,
              "monthly_action": "unavailable", "latest_caption": None, "stale": False,
              "previews": [], "preview_caption": None, "warnings": [], "public_sleeves": [], "timing": {}}
    if not defaults:
        return result
    if len(defaults) != 1:
        result["issues"].append("multiple_defaults")
        return result
    payload = defaults[0].get("payload")
    if not isinstance(payload, dict):
        result["issues"].append("invalid_payload")
        return result
    require_portfolio_funds(payload)
    name = payload.get("name")
    if isinstance(name, str) and name.strip():
        result["caption"] = f"{name} · private synced portfolio"
    else:
        result["issues"].append("missing_name")
    saved_sleeves = payload.get("sleeves")
    if not isinstance(saved_sleeves, list) or not saved_sleeves:
        result["issues"].append("missing_sleeves")
        return result
    if len(saved_sleeves) > 100:
        result["issues"].append("invalid_sleeves")
        return result
    valid_sleeves, signal_dates, changed_models, current_weights_by_model, normalized = [], [], [], {}, []
    all_weights = True
    for raw in saved_sleeves:
        sleeve = raw if isinstance(raw, dict) else {}
        label = sleeve.get("model")
        row = {"label": label if isinstance(label, str) else None, "weight": None, "weight_text": None,
               "holding": None, "status": None, "error_code": None,
               "holding_display": [], "regime": None, "status_code": "unavailable"}
        try:
            weight = finite(sleeve.get("weight"), positive=True)
            row.update(weight=weight/100, weight_text=f"{weight/100:.2%}")
            normalized.append({"weight": weight})
        except (ValueError, TypeError, OverflowError):
            weight, all_weights, row["error_code"] = None, False, "invalid_weight"
        if not isinstance(label, str) or (label not in MODEL_OPTIONS and registered_fund(label) is None):
            row["error_code"] = "unknown_model"
            result["signals"].append(row)
            result["previews"].append({"label": row["label"], "allocation": None, "change": None, "price_as_of": None, "error_code": "unknown_model", "reason": None})
            continue
        # Only this public label goes into the public loader/calculation cache.
        public = public_sleeve(label, code, clock) if include_preview else public_sleeve(label, code, clock, False)
        fund = registered_fund(label)
        if fund:
            row["display_name"] = fund["name"]
        result["public_sleeves"].append(public)
        result["warnings"] += public.get("warnings", []) + public.get("fallback_warnings", []) + public["cache"]["warnings"]
        signal = public["current"]
        if signal is not None and weight is not None:
            row.update(holding=signal["holding"], status=signal["status"])
            age = (clock.tz_localize(None).normalize() - pd.Timestamp(signal["signal_date"]).tz_localize(None).normalize()).days
            row.update(holding_display=allocation_display(signal["weights"], public["currency"]),
                       regime=signal.get("regime"), status_code="check_data" if age > 45 else "ok")
            if "signal_details" in signal:
                row["signal_details"] = signal["signal_details"]
                if signal.get("execution_pending"):
                    row["status_code"] = "not_ready"
                    row["execution_pending"] = True
            decision = signal["decision"]
            signal_dates.append(pd.Timestamp(signal["signal_date"]))
            if bool(decision.get("trade", False)):
                changed_models.append(label)
            current_weights_by_model[label] = signal["weights"]
            if signal.get("execution_pending"):
                result["action_notice"] = "cannot_price"
            valid_sleeves.append({"name": label, "weight": weight, "currency": public["currency"], "target_weights": signal["weights"]})
        elif weight is not None:
            row["status"] = public["reason"]
            if public.get("not_ready"):
                row["status_code"] = "not_ready"
        result["signals"].append(row)
        projected = public["preview"]
        result["previews"].append({"label": label, "allocation": projected["allocation"] if projected else None,
            "allocation_display": allocation_display(projected["weights"], public["currency"]) if projected else [],
            "kind": preview_kind(public["preview_reason"]),
            "change": ("yes" if projected["weights"] != current_weights_by_model.get(label) else "no") if projected else None,
            "price_as_of": pd.Timestamp(projected["price_as_of"]).date().isoformat() if projected else None,
            "reason": public["preview_reason"], "error_code": None})
    saved_total_weight = total_weight(normalized) if all_weights else None
    signals_complete = len(valid_sleeves) == len(saved_sleeves) and saved_total_weight is not None and abs(saved_total_weight - 100.0) < 1e-9
    execution_pending = any(row.get("execution_pending") for row in result["signals"])
    valid = signals_complete and not execution_pending
    estimated = signals_complete and execution_pending and all(
        not row["error_code"] and (row["status_code"] == "ok" or row.get("execution_pending")) for row in result["signals"])
    if (valid or estimated) and has_holdings:
        try:
            instruments, targets = combined_targets(valid_sleeves)
            instruments.update({key: {field: row[field] for field in ("id", "identifier", "market", "currency", "label")}
                                for key, row in account["positions"].items()})
            anchor_map = companion_anchor_map(valid_sleeves)
            targets = rebalance_targets(account, targets, anchor_map)
            excluded = excluded_holdings(account, targets, anchor_map)
            visible = set(targets) | set(account["positions"])
            relevant = set(targets) | {key for key, row in account["positions"].items() if number(row["units"])}
            # Estimates use published observations, not a user-entered manual
            # execution price. Normal plan quoting keeps its existing behavior.
            quotes = {key: market.unit_quote(instruments[key], {} if estimated else account["positions"].get(key, {})) for key in sorted(visible)}
            unpriced = {key for key in relevant - excluded if not published_quote_available(quotes[key], clock)} if estimated else set()
            uses_usd = any(instruments[key]["currency"] == "USD" for key in relevant - excluded)
            fx = market.fx_quote(account) if uses_usd else {"price": "1", "fresh": True}
            other_fx = valuations(instruments[key]["currency"] for key in relevant - excluded)
            rates = {"USD": fx.get("price"), **{currency: rate.get("price") for currency, rate in other_fx.items()}}
            if other_fx:
                result["other_fx"] = other_fx
            missing_held = {key for key in relevant - excluded if number(account["positions"].get(key, {}).get("units", 0))
                            and (key in unpriced or quotes[key].get("error") or quotes[key].get("price") is None
                                 or (instruments[key]["currency"] in other_fx and not rates[instruments[key]["currency"]]))}
            if missing_held or fx.get("error") or fx.get("price") is None:
                if estimated:
                    result["estimates"] = [{"id": key, "fund": instruments[key]["label"], "amount_text": None,
                        "direction": None, "price_as_of": quotes[key].get("as_of") if key not in unpriced else None,
                        "reason_code": "no_published_price" if key in unpriced else "portfolio_unpriced" if missing_held else "fx_unavailable"}
                        for key in sorted(visible - excluded) if not account["positions"].get(key, {}).get("companion_of")]
                else:
                    result["comparison"] = [{"id": key, "Fund": instruments[key]["label"], "Target %": targets.get(key, 0),
                                         "Actual %": None, "Gap (₪)": None, "Status": "Cannot price",
                                         "price_as_of": quotes[key].get("as_of"), "price_fresh": quotes[key].get("fresh")}
                                        for key in sorted(visible - excluded) if not account["positions"].get(key, {}).get("companion_of")]
                result["action_notice"] = "cannot_price"
            else:
                comparison, _, total = compare_holdings(account, instruments, targets, quotes, rates, anchor_map)
                rows = []
                for row in comparison:
                    key = row["id"]
                    if key in excluded or account["positions"].get(key, {}).get("companion_of"):
                        continue
                    row.update(price_as_of=quotes.get(key, {}).get("as_of"), price_fresh=quotes.get(key, {}).get("fresh"))
                    rows.append(row)
                threshold = float(total) * .01
                if estimated:
                    result["estimates"] = [{"id": row["id"], "fund": row["Fund"],
                        "amount_text": None if row["id"] in unpriced else WORDS["estimateAmount"].format(amount=f'{abs(row["Gap (₪)"]):,.0f}'),
                        "direction": None if row["id"] in unpriced else "buy" if row["Gap (₪)"] > 0 else "over",
                        "price_as_of": quotes[row["id"]].get("as_of") if row["id"] not in unpriced else None,
                        "reason_code": "no_published_price" if row["id"] in unpriced else None}
                        for row in rows if row["id"] in unpriced or (row.get("Gap (₪)") is not None and abs(row["Gap (₪)"]) > threshold)]
                else:
                    result["comparison"], result["pot_total"] = rows, float(total)
                actions = []
                for row in sorted(rows, key=lambda item: abs(item.get("Gap (₪)") or 0), reverse=True):
                    gap = row.get("Gap (₪)")
                    if gap is None or abs(gap) <= threshold:
                        continue
                    # A target may be shared by several sleeves; name every sleeve that moved into it.
                    moved_here = [s["name"] for s in valid_sleeves if s["name"] in changed_models
                                  and row["id"] in sleeve_target_ids(s)]
                    actions.append({"id": row["id"], "fund": row["Fund"],
                                    "amount_text": f"about ₪{abs(gap):,.0f}",
                                    "direction": "buy" if gap > 0 else "over", "moved_here": moved_here})
                if not estimated:
                    result["actions"] = actions
                if not actions and not estimated:
                    result["action_notice"] = "nothing_to_do"
        except Exception:
            result["comparison"] = None
            result["action_notice"] = "valuation_failed"
    result["monthly_action"] = ("changed" if changed_models else "unchanged") if valid else "unavailable"
    if signal_dates:
        newest_signal_date = max(signal_dates)
        result["latest_caption"] = f"Latest completed signal: {newest_signal_date:%Y-%m-%d}"
        result["stale"] = (clock.tz_localize(None).normalize() - newest_signal_date.tz_localize(None).normalize()).days > 45
    preview_dates = [pd.Timestamp(p["price_as_of"]) for p in result["previews"] if p["price_as_of"]]
    if preview_dates:
        result["preview_caption"] = f"Uses the latest common eligible price data for each sleeve (latest: {max(preview_dates):%Y-%m-%d}). The official portfolio remains the completed-month signal above."
    result["warnings"] = list(dict.fromkeys(result["warnings"]))
    result["timing"] = {"total_seconds": round(perf_counter()-started, 6),
                        "sleeves": [{"model": p["model"], **p["timing"], "cache_hit": p["cache"]["hit"]} for p in result["public_sleeves"]]}
    return clean(result)
