from copy import deepcopy

import pytest

from haa import holdings_performance as p


def account(cash='1000', units='0'):
    return {'cash_ils':cash,'positions':{'TASE:1234567':{'label':'Fund','units':units,'currency':'ILS','outside_rebalance':True}}}


def prices(value='10', date='2026-01-01'):
    return {'TASE:1234567':{'price':value,'as_of':date}}


def tracked(cash='1000',units='0'):
    result=account(cash,units)
    result['performance']=p.start(p.valuation(result,prices(),{},'2026-01-01'))
    return result


@pytest.mark.parametrize('flow',['200','-200'])
def test_cash_movements_never_appear_as_investment_profit(flow):
    old=tracked();new=deepcopy(old)
    new['cash_ils']=str(p.amount(old['cash_ils'])+p.amount(flow))
    p.changed(old,new,{}, {},'2026-01-16',external=flow)
    result=p.summary(new)
    assert result['overall']['gain_ils']==0
    assert result['overall']['return']==0
    assert result['overall']['net_flow_ils']==float(flow)
    assert result['last_trade'] is None


def test_actual_purchase_costs_and_sale_checkpoint_keep_both_return_periods():
    old=tracked();bought=deepcopy(old)
    bought['positions']['TASE:1234567']['units']='10';bought['cash_ils']='890'
    p.changed(old,bought,prices(date='2026-01-15'),{},'2026-01-15',external='0',fund_flows={'TASE:1234567':'110'})
    assert p.summary(bought)['overall']['gain_ils']==-10
    assert p.summary(bought)['last_trade']['gain_ils']==0
    bought['performance']=p.update(bought['performance'],p.valuation(bought,prices('12','2026-02-01'),{},'2026-02-01'))
    result=p.summary(bought)
    assert result['overall']['gain_ils']==10
    assert result['last_trade']['gain_ils']==20
    assert result['holdings'][0]['overall']['gain_ils']==10
    assert result['holdings'][0]['last_trade']['gain_ils']==20
    sold=deepcopy(bought);sold['cash_ils']='950';sold['positions']['TASE:1234567']['units']='5'
    p.changed(bought,sold,prices('12','2026-02-02'),{},'2026-02-02',external='0')
    assert p.summary(sold)['overall']['gain_ils']==10
    assert p.summary(sold)['last_trade']['gain_ils']==0


def test_cash_only_edits_default_to_flow_but_explicit_zero_can_record_income():
    old=tracked();new=deepcopy(old);new['cash_ils']='1100'
    p.changed(old,new,{}, {},'2026-02-01')
    assert p.summary(new)['overall']['gain_ils']==0
    p.changed(old,new,{}, {},'2026-02-01',external='0')
    assert p.summary(new)['overall']['gain_ils']==100


def test_outside_holdings_and_fx_are_included_and_short_periods_not_annualised():
    book=tracked('0','100')
    book['performance']=p.update(book['performance'],p.valuation(book,prices('11','2026-02-01'),{},'2026-02-01'))
    assert p.summary(book)['value_ils']==1100
    assert p.summary(book)['overall']['return']==pytest.approx(.1)
    assert p.summary(book)['overall']['annualised'] is None
    book['performance']=p.update(book['performance'],p.valuation(book,prices('11','2027-01-01'),{},'2027-01-01'))
    assert .099 < p.summary(book)['overall']['annualised'] < .101
    usd=account('0','2');usd['positions']['TASE:1234567']['currency']='USD'
    assert p.valuation(usd,prices(),{'USD':'3.5'},'2026-01-01')['total']=='70.0'


def test_unpriced_trade_pauses_returns_without_blocking_or_inventing_values():
    old=tracked();new=deepcopy(old);new['positions']['TASE:1234567']['units']='10';new['cash_ils']='900'
    p.changed(old,new,{}, {},'2026-01-15')
    assert new['positions']['TASE:1234567']['units']=='10'
    assert p.summary(new)=={'started':True,'unavailable':'change_unpriced'}
    p.validate(new['performance'])


def test_external_holdings_changes_and_corrupt_tracking_never_show_returns():
    book=tracked();book['cash_ils']='2000'
    assert p.summary(book)['unavailable']=='out_of_sync'
    book['performance']['events']=[{}]
    assert p.summary(book)['unavailable']=='invalid_tracking'


def test_missing_and_future_prices_fail_closed_without_mutating_account():
    book=account('0','10');original=deepcopy(book)
    with pytest.raises(ValueError):p.valuation(book,{}, {},'2026-01-01')
    with pytest.raises(ValueError):p.valuation(book,prices(date='2026-01-02'),{},'2026-01-01')
    assert book==original


def test_new_fund_return_starts_at_purchase_not_months_of_uninvested_tracking():
    old=tracked();bought=deepcopy(old)
    bought['positions']['TASE:1234567']['units']='100';bought['cash_ils']='0'
    p.changed(old,bought,prices(date='2026-11-01'),{},'2026-11-01')
    bought['performance']=p.update(bought['performance'],p.valuation(bought,prices('10.1','2026-11-02'),{},'2026-11-02'))
    result=p.summary(bought)['holdings'][0]['overall']
    assert result['gain_ils']==10
    assert result['return']==pytest.approx(.01)
    assert result['since'].startswith('2026-11-01')


def refresh(book, at, price='10'):
    book['performance'] = p.update(book['performance'], p.valuation(book, prices(price, at[:10]), {}, at))
    return p.summary(book)


def test_rolling_return_reuses_existing_baseline_without_restart_and_requires_exact_day():
    book = tracked('0', '100')  # Legacy data starts without a history list.
    assert 'daily' not in book['performance']
    assert refresh(book, '2026-01-30', '11')['last_30_days'] is None
    recent = refresh(book, '2026-01-31', '12')['last_30_days']
    assert recent['since'].startswith('2026-01-01')
    assert recent['gain_ils'] == 200
    assert recent['return'] == pytest.approx(.2)
    # No 2 January snapshot: do not call a 31-day return a 30-day return.
    assert refresh(book, '2026-02-01', '12')['last_30_days'] is None
    assert refresh(book, '2026-03-01', '13')['last_30_days']['since'].startswith('2026-01-30')


def test_rolling_uses_latest_checkpoint_on_reference_day_and_excludes_cash_flows():
    old = tracked('200', '100')
    refresh(old, '2026-01-10T08:00:00Z', '10')
    refresh(old, '2026-01-10T18:00:00Z', '12')
    deposited = deepcopy(old)
    deposited['cash_ils'] = '500'
    p.changed(old, deposited, prices('12', '2026-01-20'), {}, '2026-01-20')
    withdrawn = deepcopy(deposited)
    withdrawn['cash_ils'] = '400'
    p.changed(deposited, withdrawn, prices('12', '2026-01-25'), {}, '2026-01-25')
    recent = refresh(withdrawn, '2026-02-09T18:00:00Z', '13')['last_30_days']
    assert recent['since'] == '2026-01-10T18:00:00+00:00'
    assert recent['net_flow_ils'] == 200
    assert recent['gain_ils'] == 100
    assert recent['return'] == pytest.approx(100 / (1400 + 300 * 20.75/30 - 100 * 15.75/30))
    assert p.summary(withdrawn)['overall']['gain_ils'] == 300


def test_daily_history_stays_small_and_restart_clears_it():
    from datetime import date, timedelta

    book = tracked()
    for days in range(1, 70):
        refresh(book, (date(2026, 1, 1) + timedelta(days=days)).isoformat())
    tracker = book['performance']
    assert len(tracker['daily']) == 31
    assert all(set(point) == {'at', 'total', 'event_index'} for point in tracker['daily'])
    assert p.summary(book)['last_30_days']['gain_ils'] == 0
    assert tracker['baseline']['at'].startswith('2026-01-01')
    book['performance'] = p.start(tracker['latest'])
    assert p.summary(book)['last_30_days'] is None
