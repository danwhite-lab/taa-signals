"""Dated, display-only amounts; no market or broker writes."""
from copy import deepcopy

import pandas as pd
import pytest

from haa.rebalance_holdings import empty_account, security
from server import today as page
from test_today import fake_portfolio, fake_public

CLOCK=pd.Timestamp('2026-12-01',tz='UTC')
CASH='TASE:5140918'
GOLD='TASE:5141627'


@pytest.fixture
def setup_estimates(monkeypatch):
    def public(label,*args):
        pending=label=='Gold Cross-Asset Israel'
        value=fake_public(weights={'GOLD_CASH_IL' if pending else 'GOLD_IL':1.},preview=False,date='2026-11-30')
        value['currency']='ILS'
        value['current'].update(signal_details={},regime='risk-off',execution_pending=pending,
                                status=page.WORDS['executionPending'] if pending else 'Ready')
        return value
    monkeypatch.setattr(page,'public_sleeve',public)
    account=empty_account();account['cash_ils']='1000'
    return account


def test_complete_signal_with_pending_execution_has_a_dated_estimate(setup_estimates,monkeypatch):
    account=setup_estimates
    original=deepcopy(account)
    calls=[]
    def quote(instrument,position):
        calls.append(position)
        return {'price':'2','as_of':'2026-11-30','fresh':False,'source':'Published NAV'}
    monkeypatch.setattr(page.market,'unit_quote',quote)
    result=page.compose(fake_portfolio(['Gold Cross-Asset Israel']),account,'code',CLOCK,False)
    assert result['signals'][0]['holding_display']
    assert result['signals'][0]['execution_pending'] is True
    assert result['signals'][0]['regime']=='risk-off'
    assert result['estimates']==[{'id':CASH,'fund':result['estimates'][0]['fund'],
        'amount_text':'about ₪1,000','direction':'buy','price_as_of':'2026-11-30','reason_code':None}]
    assert result['actions']==[] and result['comparison'] is None
    assert result['monthly_action']=='unavailable'
    assert calls==[{}]  # Published quote path; no manual price substitution.
    assert account==original


def test_switch_estimates_use_each_funds_published_date_and_preserve_outside_holdings(setup_estimates,monkeypatch):
    account=setup_estimates;account['cash_ils']='0'
    gold=security('5141627','TASE','ILS','Old gold holding')
    account['positions'][GOLD]={**gold,'units':'100','manual_price':'999','manual_price_date':'2026-12-01'}
    outside=security('5132972','TASE','ILS','Semiconductors outside rebalance')
    account['positions'][outside['id']]={**outside,'units':'50','outside_rebalance':True}
    original=deepcopy(account)
    def quote(instrument,position):
        assert position=={}
        if instrument['id']==outside['id']: return {'error':'No published observations'}
        return {'price':'2' if instrument['id']==CASH else '3',
                'as_of':'2026-11-30' if instrument['id']==CASH else '2026-11-27','fresh':False}
    monkeypatch.setattr(page.market,'unit_quote',quote)
    result=page.compose(fake_portfolio(['Gold Cross-Asset Israel']),account,'code',CLOCK,False)
    rows={row['id']:row for row in result['estimates']}
    assert rows[CASH]['direction']=='buy' and rows[CASH]['amount_text']=='about ₪300'
    assert rows[CASH]['price_as_of']=='2026-11-30'
    assert rows[GOLD]['direction']=='over' and rows[GOLD]['amount_text']=='about ₪300'
    assert rows[GOLD]['price_as_of']=='2026-11-27'
    assert outside['id'] not in rows
    assert result['actions']==[]
    assert account==original


@pytest.mark.parametrize('held',[False,True])
def test_no_published_price_has_no_amount_and_never_invents_a_portfolio_value(setup_estimates,monkeypatch,held):
    account=setup_estimates
    if held:
        fund=security('5140918','TASE','ILS','Cash fund')
        account['positions'][CASH]={**fund,'units':'10','manual_price':'999','manual_price_date':'2026-12-01'}
    original=deepcopy(account)
    def quote(instrument,position):
        assert position=={}  # A manual entry is not a published NAV.
        return {'error':'No published observations'} if instrument['id']==CASH else {
            'price':'3','as_of':'2026-11-27','fresh':False,'source':'Published NAV'}
    monkeypatch.setattr(page.market,'unit_quote',quote)
    result=page.compose(fake_portfolio(['Gold Cross-Asset Israel','Buy and Hold Gold Israel']),account,'code',CLOCK,False)
    rows={row['id']:row for row in result['estimates']}
    assert rows[CASH]['amount_text'] is None and rows[CASH]['direction'] is None
    assert rows[CASH]['price_as_of'] is None
    assert rows[CASH]['reason_code']=='no_published_price'
    if held:
        assert rows[GOLD]['amount_text'] is None
        assert rows[GOLD]['reason_code']=='portfolio_unpriced'
    else:
        assert rows[GOLD]['amount_text']=='about ₪500'
        assert rows[GOLD]['price_as_of']=='2026-11-27'
    assert result['actions']==[] and result['comparison'] is None
    assert account==original
