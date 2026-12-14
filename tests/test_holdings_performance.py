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


def test_this_month_resets_and_preserves_the_since_tracking_return():
    book = tracked('0', '100')
    january = refresh(book, '2026-01-30', '11')
    assert january['this_month']['since_date'] == '2026-01-01'
    assert january['this_month']['gain_ils'] == 100
    february = refresh(book, '2026-02-03', '12')  # No opening-day checkpoint.
    assert february['this_month']['since_date'] == '2026-02-03'
    assert february['this_month']['gain_ils'] == 0
    later = refresh(book, '2026-02-25', '13')
    assert later['this_month']['gain_ils'] == 100
    assert later['this_month']['return'] == pytest.approx(100 / 1200)
    assert later['overall']['gain_ils'] == 300
    assert later['overall']['since'].startswith('2026-01-01')


def test_month_start_is_first_saved_valuation_even_if_refreshed_again_same_day():
    book = tracked('0', '100')
    refresh(book, '2026-02-03T08:00:00Z', '11')
    updated = refresh(book, '2026-02-03T18:00:00Z', '12')
    assert updated['this_month']['since'] == '2026-02-03T08:00:00+00:00'
    assert updated['this_month']['gain_ils'] == 100
    assert book['performance']['daily'][-1]['at'] == '2026-02-03T18:00:00+00:00'
    assert refresh(book, '2026-02-27', '13')['this_month']['gain_ils'] == 200


def test_month_reset_uses_the_israeli_calendar_and_restart_clears_old_values():
    book = tracked('0', '100')
    january = refresh(book, '2026-01-31T21:59:59Z', '11')
    assert january['this_month']['since_date'] == '2026-01-01'
    february = refresh(book, '2026-01-31T22:00:00Z', '12')
    assert february['this_month']['since_date'] == '2026-02-01'
    assert february['this_month']['gain_ils'] == 0
    refresh(book, '2026-02-05', '13')
    book['performance'] = p.start(book['performance']['latest'])
    after_restart = p.summary(book)['this_month']
    assert after_restart['since_date'] == '2026-02-05'
    assert after_restart['gain_ils'] == 0


def test_monthly_gain_excludes_deposits_and_withdrawals():
    old = tracked('200', '100')
    refresh(old, '2026-02-03', '12')
    deposited = deepcopy(old)
    deposited['cash_ils'] = '500'
    p.changed(old, deposited, prices('12', '2026-02-12'), {}, '2026-02-12')
    withdrawn = deepcopy(deposited)
    withdrawn['cash_ils'] = '400'
    p.changed(deposited, withdrawn, prices('12', '2026-02-21'), {}, '2026-02-21')
    recent = refresh(withdrawn, '2026-02-28', '13')['this_month']
    assert recent['net_flow_ils'] == 200
    assert recent['gain_ils'] == 100
    assert recent['return'] == pytest.approx(100 / (1400 + 300 * 16/25 - 100 * 7/25))
    assert p.summary(withdrawn)['overall']['gain_ils'] == 300


def test_legacy_daily_checkpoint_is_reused_without_writing_or_resetting():
    book = tracked('0', '100')
    refresh(book, '2026-02-03', '11')
    refresh(book, '2026-02-12', '12')
    del book['performance']['month_start']
    before = deepcopy(book)
    assert p.summary(book)['this_month']['since_date'] == '2026-02-03'
    assert book == before
    assert refresh(book, '2026-02-28', '13')['this_month']['gain_ils'] == 200
    assert book['performance']['month_start']['at'].startswith('2026-02-03')


def test_monthly_holdings_use_independent_values_and_preserve_the_same_day_opening_snapshot():
    book = tracked('0', '100')
    second = 'TASE:7654321'
    book['positions'][second] = {'label': 'Second', 'units': '100', 'currency': 'ILS'}
    def record(at, first_price, second_price, start=False):
        quotes = {**prices(first_price, at[:10]), second: {'price': second_price, 'as_of': at[:10]}}
        point = p.valuation(book, quotes, {}, at)
        book['performance'] = p.start(point) if start else p.update(book['performance'], point)
        return p.summary(book)

    record('2026-01-01', '10', '10', start=True)
    record('2026-02-02T08:00:00Z', '12', '10')
    record('2026-02-02T18:00:00Z', '13', '9.5')
    result = record('2026-02-12', '14', '9')
    funds = {row['id']: row['this_month'] for row in result['holdings']}
    assert funds['TASE:1234567']['gain_ils'] == 200
    assert funds['TASE:1234567']['return'] == pytest.approx(200 / 1200)
    assert funds[second]['gain_ils'] == -100
    assert funds[second]['return'] == pytest.approx(-.10)
    assert result['this_month']['gain_ils'] == 100
    assert result['overall']['gain_ils'] == 300


def test_monthly_holding_return_uses_recorded_buy_cost_not_invested_amount_as_gain():
    book = tracked()
    refresh(book, '2026-02-02')
    bought = deepcopy(book)
    bought['positions']['TASE:1234567']['units'] = '10'
    bought['cash_ils'] = '890'
    p.changed(book, bought, prices('10', '2026-02-04'), {}, '2026-02-04',
              external='0', fund_flows={'TASE:1234567': '110'})
    result = refresh(bought, '2026-02-09', '12')['holdings'][0]['this_month']
    assert result['since'].startswith('2026-02-04')
    assert result['gain_ils'] == 10
    assert result['return'] == pytest.approx(10 / 110)


def test_legacy_month_shows_real_holding_values_only_if_original_breakdown_exists():
    book = tracked('0', '100')
    refresh(book, '2026-01-12', '12')
    del book['performance']['month_start']['holdings']
    # The original January baseline has the exact fund values.
    assert p.summary(book)['holdings'][0]['this_month']['gain_ils'] == 200
    refresh(book, '2026-02-02', '12')
    refresh(book, '2026-02-12', '13')
    del book['performance']['month_start']['holdings']
    # February's account-only checkpoint is still usable at account level.
    result = p.summary(book)
    assert result['this_month']['gain_ils'] == 100
    assert result['holdings'][0]['this_month'] is None
    assert refresh(book, '2026-03-03', '14')['holdings'][0]['this_month']['gain_ils'] == 0
