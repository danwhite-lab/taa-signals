from copy import deepcopy
from uuid import uuid4

import pytest

from test_api import client
from test_private_api import signed_in, HEADERS
from server import private_api, holdings_performance as page
from haa.rebalance_holdings import empty_account, security, fingerprint


@pytest.fixture
def book(signed_in,monkeypatch):
    account=empty_account();account['cash_ils']='1000'
    remote={'revision':1,'payload':{'holdings_account':account,'unrelated':'preserve'}}
    monkeypatch.setattr(private_api,'workspace',lambda _:deepcopy(remote))
    monkeypatch.setattr(private_api.sync,'load_workspace',lambda *a:deepcopy(remote))
    writes=[]
    def save(url,key,session,payload,revision):
        assert session['user_id']=='mock-user'
        assert revision==remote['revision']
        writes.append(deepcopy(payload));remote.update(payload=deepcopy(payload),revision=revision+1)
        return deepcopy(remote)
    monkeypatch.setattr(private_api.sync,'save_holdings_workspace',save)
    monkeypatch.setattr(page.market,'utc_now',lambda:'2026-01-01T00:00:00+00:00')
    return remote,writes


def post(remote,action,**extra):
    return client.post('/api/holdings-performance',headers=HEADERS,json={
        'account_hash':fingerprint(remote['payload']['holdings_account']),'action':action,**extra})


def test_get_is_private_read_only_and_never_loads_market_prices(book,monkeypatch):
    remote,writes=book
    monkeypatch.setattr(page.market,'unit_quote',lambda *a:(_ for _ in ()).throw(AssertionError('GET must not load prices')))
    assert client.get('/api/holdings-performance').status_code==401
    response=client.get('/api/holdings-performance',headers=HEADERS)
    assert response.status_code==200
    assert response.headers['cache-control']=='no-store, private'
    assert response.json()['performance']=={'started':False}
    assert writes==[] and remote['revision']==1


def test_start_refresh_and_deposit_preserve_settings_and_require_explicit_restart(book,monkeypatch):
    remote,writes=book
    assert post(remote,'start').json()['performance']['overall']['gain_ils']==0
    assert remote['payload']['unrelated']=='preserve'
    assert post(remote,'start').status_code==400
    monkeypatch.setattr(page.market,'utc_now',lambda:'2026-02-01T00:00:00+00:00')
    response=post(remote,'flow',amount_ils='200')
    assert response.status_code==200,response.text
    assert response.json()['performance']['value_ils']==1200
    assert response.json()['performance']['overall']['gain_ils']==0
    assert remote['payload']['holdings_account']['cash_ils']=='1200'
    assert post(remote,'flow',amount_ils='-2000').status_code==400
    assert len(writes)==2
    assert post(remote,'refresh').status_code==200
    assert len(writes)==3
    restarted=post(remote,'start',confirm_restart=True)
    assert restarted.status_code==200
    assert restarted.json()['performance']['value_ils']==1200
    assert remote['payload']['holdings_account']['performance']['events']==[]
    assert remote['payload']['unrelated']=='preserve'


def test_stale_account_hash_or_missing_price_never_writes(book):
    remote,writes=book
    response=client.post('/api/holdings-performance',headers=HEADERS,json={'account_hash':'old','action':'start'})
    assert response.status_code==409 and not writes


def test_unpriced_held_fund_cannot_create_partial_baseline(book,monkeypatch):
    remote,writes=book
    fund=security('1234567','TASE','ILS','Held fund')
    remote['payload']['holdings_account']['positions'][fund['id']]={**fund,'units':'10','outside_rebalance':True}
    monkeypatch.setattr(page.market,'unit_quote',lambda *a:{'error':'No published price'})
    assert post(remote,'start').status_code==400
    assert writes==[] and 'performance' not in remote['payload']['holdings_account']


def test_invalid_tracking_and_stale_workspace_revision_are_not_saved(book,monkeypatch):
    remote,writes=book
    account=deepcopy(remote['payload']['holdings_account'])
    account.update(revision=1,last_operation_id=str(uuid4()),performance={'version':1})
    response=client.put('/api/workspace',headers=HEADERS,json={'revision':1,'payload':{'holdings_account':account}})
    assert response.status_code==422 and writes==[]
    def conflict(*args):raise RuntimeError('CAS conflict')
    monkeypatch.setattr(private_api.sync,'save_holdings_workspace',conflict)
    assert post(remote,'start').status_code==409 and writes==[]


def test_monthly_amount_resets_and_persists_without_get_writing(book, monkeypatch):
    remote, writes = book
    started = post(remote, 'start').json()['performance']
    assert started['this_month']['since_date'] == '2026-01-01'
    monkeypatch.setattr(page.market, 'utc_now', lambda: '2026-02-03T00:00:00+00:00')
    assert post(remote, 'refresh').json()['performance']['this_month']['since_date'] == '2026-02-03'
    monkeypatch.setattr(page.market, 'utc_now', lambda: '2026-02-15T00:00:00+00:00')
    assert post(remote, 'flow', amount_ils='200').status_code == 200
    monkeypatch.setattr(page.market, 'utc_now', lambda: '2026-02-25T00:00:00+00:00')
    result = post(remote, 'refresh')
    assert result.status_code == 200, result.text
    month = result.json()['performance']['this_month']
    assert month['since_date'] == '2026-02-03'
    assert month['gain_ils'] == month['return'] == 0
    assert month['net_flow_ils'] == 200
    assert result.json()['performance']['overall']['since'].startswith('2026-01-01')
    assert client.get('/api/holdings-performance', headers=HEADERS).json()['performance']['this_month'] == month
    assert len(writes) == 4
