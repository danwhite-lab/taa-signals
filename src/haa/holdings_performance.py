"""Approximate personal returns from explicit, dated account checkpoints."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
from zoneinfo import ZoneInfo

MAX_EVENTS = 1000
HISTORY_DAYS = 30
ACCOUNT_TZ = ZoneInfo('Asia/Jerusalem')
TRACKER_FIELDS = {'version', 'baseline', 'last_trade', 'latest', 'events', 'paused'}


def amount(value):
    result = Decimal(str(value))
    if not result.is_finite() or abs(result) > Decimal('1e18'):
        raise ValueError('Invalid tracking amount')
    return result


def instant(value):
    result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def account_day(value):
    return instant(value).astimezone(ACCOUNT_TZ).date()


def basis(account):
    values = {key: str(amount(row['units']).normalize()) for key, row in account['positions'].items() if amount(row['units'])}
    return hashlib.sha256(json.dumps([values, str(amount(account['cash_ils']).normalize())], sort_keys=True).encode()).hexdigest()


def valuation(account, quotes, rates, at):
    """Include every holding, including companions and outside-rebalance funds."""
    clock = instant(at)
    holdings = {}
    for key, row in account['positions'].items():
        units = amount(row['units'])
        if not units:
            continue
        quote = quotes.get(key, {})
        if quote.get('error') or quote.get('price') is None or not quote.get('as_of'):
            raise ValueError('missing_price')
        price = amount(quote['price'])
        if price <= 0 or instant(quote['as_of']).date() > clock.date():
            raise ValueError('missing_price')
        rate = Decimal(1) if row['currency'] == 'ILS' else amount(rates.get(row['currency']))
        if rate <= 0:
            raise ValueError('missing_fx')
        holdings[key] = {'label': row['label'], 'units': str(units), 'value': str(units * price * rate),
                         'price_date': instant(quote['as_of']).date().isoformat()}
    total = amount(account['cash_ils']) + sum((amount(row['value']) for row in holdings.values()), Decimal(0))
    return {'at': clock.isoformat(), 'basis': basis(account), 'total': str(total),
            'cash': str(amount(account['cash_ils'])), 'holdings': holdings, 'event_index': 0}


def validate(tracker):
    if not isinstance(tracker, dict) or (set(tracker) - {'daily', 'month_start'}) != TRACKER_FIELDS or type(tracker['version']) is not int or tracker['version'] != 1:
        raise ValueError('invalid_tracking')
    events = tracker['events']
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise ValueError('invalid_tracking')
    for index, point in enumerate((tracker['baseline'], tracker['latest'], tracker['last_trade'])):
        if point is None and index == 2:
            continue
        if not isinstance(point, dict) or set(point) != {'at','basis','total','cash','holdings','event_index'}:
            raise ValueError('invalid_tracking')
        instant(point['at'])
        if amount(point['total']) < 0 or amount(point['cash']) < 0 or not isinstance(point['basis'], str):
            raise ValueError('invalid_tracking')
        if type(point['event_index']) is not int or not 0 <= point['event_index'] <= len(events):
            raise ValueError('invalid_tracking')
        if not isinstance(point['holdings'], dict) or len(point['holdings']) > 200:
            raise ValueError('invalid_tracking')
        for row in point['holdings'].values():
            if not isinstance(row, dict) or set(row) != {'label','units','value','price_date'} or not isinstance(row['label'], str):
                raise ValueError('invalid_tracking')
            if amount(row['units']) < 0 or amount(row['value']) < 0:
                raise ValueError('invalid_tracking')
            instant(row['price_date'])
            if instant(row['price_date']).date() > instant(point['at']).date():
                raise ValueError('invalid_tracking')
        if amount(point['total']) != amount(point['cash']) + sum((amount(row['value']) for row in point['holdings'].values()), Decimal(0)):
            raise ValueError('invalid_tracking')
    if (instant(tracker['latest']['at']) < instant(tracker['baseline']['at'])
            or tracker['baseline']['event_index'] != 0 or tracker['latest']['event_index'] != len(events)):
        raise ValueError('invalid_tracking')
    if tracker['last_trade'] and not instant(tracker['baseline']['at']) <= instant(tracker['last_trade']['at']) <= instant(tracker['latest']['at']):
        raise ValueError('invalid_tracking')
    previous = instant(tracker['baseline']['at'])
    for event in events:
        if not isinstance(event, dict) or set(event) != {'at','external','funds','trade'} or type(event['trade']) is not bool:
            raise ValueError('invalid_tracking')
        observed = instant(event['at'])
        if observed < previous or observed > instant(tracker['latest']['at']):
            raise ValueError('invalid_tracking')
        previous = observed
        amount(event['external'])
        if not isinstance(event['funds'], dict) or len(event['funds']) > 200:
            raise ValueError('invalid_tracking')
        for value in event['funds'].values():
            amount(value)
    # Older accounts have no daily checkpoints. Accept them without an
    # account migration; only genuine valuations can seed their history.
    daily = tracker.get('daily', [])
    if not isinstance(daily, list) or len(daily) > HISTORY_DAYS + 1:
        raise ValueError('invalid_tracking')
    latest_at = instant(tracker['latest']['at'])
    baseline_at = instant(tracker['baseline']['at'])
    cutoff = latest_at.date() - timedelta(days=HISTORY_DAYS)
    prev_day, prev_index = None, 0
    for point in daily:
        if not isinstance(point, dict) or set(point) != {'at', 'total', 'event_index'}:
            raise ValueError('invalid_tracking')
        at = instant(point['at'])
        day, index = at.date(), point['event_index']
        if (not baseline_at <= at <= latest_at or day < cutoff or (prev_day is not None and day <= prev_day)
                or type(index) is not int or not prev_index <= index <= len(events) or amount(point['total']) < 0):
            raise ValueError('invalid_tracking')
        if (index and instant(events[index - 1]['at']) > at) or (index < len(events) and instant(events[index]['at']) < at):
            raise ValueError('invalid_tracking')
        prev_day, prev_index = day, index
    if 'month_start' in tracker:
        point = tracker['month_start']
        if not isinstance(point, dict) or set(point) - {'holdings'} != {'at', 'total', 'event_index'}:
            raise ValueError('invalid_tracking')
        if 'holdings' in point:
            holdings = point['holdings']
            if not isinstance(holdings, dict) or len(holdings) > 200:
                raise ValueError('invalid_tracking')
            values = []
            for key, row in holdings.items():
                if not isinstance(key, str) or not isinstance(row, dict) or set(row) != {'value'}:
                    raise ValueError('invalid_tracking')
                values.append(amount(row['value']))
            if any(value < 0 for value in values) or sum(values) > amount(point['total']):
                raise ValueError('invalid_tracking')
        at, index = instant(point['at']), point['event_index']
        if (not baseline_at <= at <= latest_at or type(index) is not int or not 0 <= index <= len(events)
                or amount(point['total']) < 0
                or account_day(point['at']).replace(day=1) != account_day(tracker['latest']['at']).replace(day=1)):
            raise ValueError('invalid_tracking')
        if (index and instant(events[index - 1]['at']) > at) or (index < len(events) and instant(events[index]['at']) < at):
            raise ValueError('invalid_tracking')
    if tracker['paused'] not in (None, 'change_unpriced', 'event_limit'):
        raise ValueError('invalid_tracking')
    return tracker


def start(point):
    if amount(point['total']) <= 0:
        raise ValueError('empty_account')
    return {'version': 1, 'baseline': deepcopy(point), 'last_trade': None, 'latest': deepcopy(point), 'events': [], 'paused': None}


def checkpoint_order(point):
    return instant(point['at']), point['event_index']


def remember_daily(tracker, point):
    """Keep the latest real account value per UTC day, without copying positions."""
    cutoff = instant(point['at']).date() - timedelta(days=HISTORY_DAYS)
    daily = {}
    for saved in (tracker['baseline'], tracker['last_trade'], *tracker.get('daily', []), tracker['latest'], point):
        if saved is None:
            continue
        day = instant(saved['at']).date()
        if day >= cutoff and (day not in daily or checkpoint_order(saved) >= checkpoint_order(daily[day])):
            daily[day] = {key: saved[key] for key in ('at', 'total', 'event_index')}
    tracker['daily'] = [daily[day] for day in sorted(daily)]


def first_month_point(tracker, latest):
    month = account_day(latest['at']).replace(day=1)
    candidates = (tracker.get('month_start'), tracker['baseline'], tracker['last_trade'],
                  *tracker.get('daily', []), tracker['latest'], latest)
    point = min((p for p in candidates if p is not None and account_day(p['at']).replace(day=1) == month),
                key=checkpoint_order)
    if 'holdings' in point:
        return point
    # Legacy checkpoints stored only the total. Use position values only
    # if a full snapshot of that same valuation is still available.
    return next((p for p in candidates if p is not None and 'holdings' in p
                 and checkpoint_order(p) == checkpoint_order(point)
                 and amount(p['total']) == amount(point['total'])), point)


def remember_month_start(tracker, latest):
    # The daily buffer replaces same-day checkpoints. Keep this month's first
    # actual valuation separately so a second refresh cannot move the start.
    point = first_month_point(tracker, latest)
    saved = {key: point[key] for key in ('at', 'total', 'event_index')}
    if 'holdings' in point:
        saved['holdings'] = {key: {'value': row['value']} for key, row in point['holdings'].items()}
    tracker['month_start'] = saved


def update(tracker, point):
    result = deepcopy(validate(tracker))
    if result['paused']:
        raise ValueError(result['paused'])
    if instant(point['at']) < instant(result['latest']['at']):
        raise ValueError('invalid_tracking')
    point = deepcopy(point)
    point['event_index'] = len(result['events'])
    remember_month_start(result, point)
    remember_daily(result, point)
    result['latest'] = point
    return result


def changed(old, new, quotes, rates, at, external=None, fund_flows=None):
    """Attach tracking to the prepared account; caller still performs the CAS save."""
    if not old.get('performance') or basis(old) == basis(new):
        return new
    tracker = deepcopy(old['performance'])
    try:
        validate(tracker)
        if tracker['paused']:
            new['performance'] = tracker
            return new
        if len(tracker['events']) >= MAX_EVENTS:
            tracker['paused'] = 'event_limit'
            new['performance'] = tracker
            return new
        before = valuation(old, quotes, rates, at)
        after = valuation(new, quotes, rates, at)
        keys = set(before['holdings']) | set(after['holdings'])
        trade = any(amount(before['holdings'].get(key, {}).get('units', 0)) != amount(after['holdings'].get(key, {}).get('units', 0)) for key in keys)
        if external is None:
            external = Decimal(0) if trade else amount(new['cash_ils']) - amount(old['cash_ils'])
        flows = fund_flows if fund_flows is not None else {
            key: str(amount(after['holdings'].get(key, {}).get('value', 0)) - amount(before['holdings'].get(key, {}).get('value', 0))) for key in keys}
        tracker['events'].append({'at': after['at'], 'external': str(amount(external)),
                                  'funds': {key: str(amount(value)) for key, value in flows.items()}, 'trade': trade})
        after['event_index'] = len(tracker['events'])
        remember_month_start(tracker, after)
        remember_daily(tracker, after)
        tracker['latest'] = after
        if trade:
            tracker['last_trade'] = deepcopy(after)
        validate(tracker)
    except Exception:
        # Analytics must never prevent a confirmed holdings edit. Withhold
        # returns after an unvalued change rather than invent its cash flows.
        tracker = deepcopy(old['performance'])
        tracker['paused'] = 'change_unpriced'
    new['performance'] = tracker
    return new


def period(tracker, point, key=None):
    latest = tracker['latest']
    initial = amount(point['total'] if key is None else point['holdings'].get(key, {}).get('value', 0))
    final = amount(latest['total'] if key is None else latest['holdings'].get(key, {}).get('value', 0))
    flows = [(event['at'], amount(event['external'] if key is None else event['funds'].get(key, 0))) for event in tracker['events'][point['event_index']:]]
    since = point['at']
    # A fund first bought months after account tracking began did not have
    # capital invested during those earlier months. Start its return clock
    # with its first purchase, avoiding inflated cash-flow-weighted returns.
    if key is not None and initial == 0:
        since = next((at for at, value in flows if value > 0), since)
    elapsed = max(0., (instant(latest['at']) - instant(since)).total_seconds())
    net = sum((value for _, value in flows), Decimal(0))
    profit = final - initial - net
    # Modified Dietz: approximate return, weighted by how long each cash flow
    # was invested. Deposits and withdrawals never count as profit.
    capital = initial + sum((value * Decimal(str(max(0., min(1., (instant(latest['at']) - instant(at)).total_seconds() / elapsed)))) if elapsed else value for at, value in flows), Decimal(0))
    rate = float(profit / capital) if capital > 0 else None
    annual = None
    if elapsed >= 365 * 86400 and rate is not None and rate > -1:
        try:
            annual = (1 + rate) ** (365.2425 * 86400 / elapsed) - 1
            if not math.isfinite(annual):
                annual = None
        except OverflowError:
            pass
    return {'since': since, 'gain_ils': float(profit), 'return': rate, 'annualised': annual, 'net_flow_ils': float(net)}


def summary(account):
    tracker = account.get('performance')
    if not tracker:
        return {'started': False}
    try:
        validate(tracker)
        reason = tracker['paused'] or ('out_of_sync' if tracker['latest']['basis'] != basis(account) else None)
        if reason:
            return {'started': True, 'unavailable': reason}
        baseline, latest, last = tracker['baseline'], tracker['latest'], tracker['last_trade']
        month = first_month_point(tracker, latest)
        month_total = {**period(tracker, month), 'since_date': account_day(month['at']).isoformat()}
        keys = set(baseline['holdings']) | set(latest['holdings'])
        if last:
            keys |= set(last['holdings'])
        return {'started': True, 'as_of': latest['at'], 'value_ils': float(amount(latest['total'])),
                'overall': period(tracker, baseline), 'this_month': month_total,
                'last_trade': period(tracker, last) if last else None,
                'holdings': [{'id': key, 'label': (latest['holdings'].get(key) or baseline['holdings'].get(key) or last['holdings'][key])['label'],
                    'value_ils': float(amount(latest['holdings'].get(key, {}).get('value', 0))),
                    'price_date': latest['holdings'].get(key, {}).get('price_date'),
                    'overall': period(tracker, baseline, key),
                    'this_month': period(tracker, month, key) if 'holdings' in month else None,
                    'last_trade': period(tracker, last, key) if last else None}
                    for key in sorted(keys)]}
    except Exception:
        return {'started': True, 'unavailable': 'invalid_tracking'}
