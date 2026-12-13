from copy import deepcopy
import pytest

from test_api import client
from test_private_api import HEADERS, signed_in
from test_rebalance import book, post, request
from haa import holdings_performance as performance
from server import rebalance_quotes as market, private_api
from haa.rebalance_holdings import fingerprint


def test_confirmed_purchases_and_manual_sales_stage_idempotent_trade_checkpoints(book,monkeypatch):
    remote,_,_,quotes,fx=book
    account=remote['payload']['holdings_account'];account['cash_ils']='100'
    account['performance']=performance.start(performance.valuation(account,quotes,{'USD':fx['price']},'2026-10-15'))
    monkeypatch.setattr(market,'utc_now',lambda:'2026-11-01T00:00:00+00:00')
    plan=post('plan',request(remote)).json()['plan']
    confirmations=[{'id':plan['orders'][0]['id'],'units':'2','paid_ils':'23.5'}]
    body=request(remote,plan=plan,confirmations=confirmations,acknowledge=True)
    original=deepcopy(remote)
    result=post('record',body)
    assert result.status_code==200,result.text
    candidate=result.json()['account']
    assert remote==original  # Preparation is not a private-data write.
    summary=performance.summary(candidate)
    assert summary['overall']['gain_ils']==-3.5
    assert summary['overall']['net_flow_ils']==100
    assert summary['last_trade']['gain_ils']==0
    assert len(candidate['performance']['events'])==1
    remote['payload']['holdings_account']=candidate
    assert post('record',body).json()['account']['performance']==candidate['performance']
    state=client.get('/api/rebalance',headers=HEADERS).json()
    rows=state['rows']
    held=next(row for row in rows if row['Security']==confirmations[0]['id'])
    held.update(Units='1',**{'Units edited':True})
    monkeypatch.setattr(market,'utc_now',lambda:'2026-11-02T00:00:00+00:00')
    edited=post('editor',request(remote,rows=rows,cash='186.5',manual_fx='',manual_fx_date=None)).json()['account']
    assert len(edited['performance']['events'])==2
    assert performance.summary(edited)['overall']['gain_ils']==-3.5
    assert performance.summary(edited)['last_trade']['gain_ils']==0
    assert remote['payload']['holdings_account']==candidate


@pytest.mark.parametrize('existing_gain',[0,100])
@pytest.mark.parametrize('via_holdings',[True,False])
def test_5000_deposit_then_fee_free_purchase_is_not_profit_and_preserves_overall_baseline(book,monkeypatch,existing_gain,via_holdings):
    remote,_,targets,quotes,fx=book
    first,second=list(targets)
    account=remote['payload']['holdings_account']
    account['cash_ils']='0';account['positions'][first]['units']='100'
    rates={'USD':fx['price']}
    account['performance']=performance.start(performance.valuation(account,quotes,rates,'2026-10-15'))
    baseline=deepcopy(account['performance']['baseline'])
    quotes[first]['price']='11' if existing_gain else '10'
    for quote in quotes.values():quote['as_of']='2026-10-16'
    account['performance']=performance.update(account['performance'],performance.valuation(account,quotes,rates,'2026-10-16'))
    assert performance.summary(account)['overall']['gain_ils']==existing_gain

    def save(url,key,session,payload,revision):
        assert revision==remote['revision'] and session['user_id']=='mock-user'
        remote.update(payload=deepcopy(payload),revision=revision+1)
        return deepcopy(remote)
    monkeypatch.setattr(private_api.sync,'save_holdings_workspace',save)
    monkeypatch.setattr(market,'utc_now',lambda:'2026-10-19T00:00:00+00:00')
    for quote in quotes.values():quote['as_of']='2026-10-19'
    if via_holdings:
        state=client.get('/api/rebalance',headers=HEADERS).json()
        edited=post('editor',request(remote,rows=state['rows'],cash='5000',manual_fx='',manual_fx_date=None))
        assert edited.status_code==200,edited.text
        saved=client.put('/api/workspace',headers=HEADERS,json={
            'revision':remote['revision'],'payload':{'holdings_account':edited.json()['account']}})
        assert saved.status_code==200,saved.text
    else:
        deposit=client.post('/api/holdings-performance',headers=HEADERS,json={
            'account_hash':fingerprint(account),'action':'flow','amount_ils':'5000'})
        assert deposit.status_code==200,deposit.text
    deposited=client.get('/api/holdings-performance',headers=HEADERS).json()['performance']
    assert deposited['overall']['gain_ils']==existing_gain
    assert deposited['value_ils']==6000+existing_gain

    # The deposit is already saved as cash. The buy list adds NO new money.
    targets.clear();targets[second]=1.
    monkeypatch.setattr(market,'utc_now',lambda:'2026-10-20T00:00:00+00:00')
    for quote in quotes.values():quote['as_of']='2026-10-20'
    plan_response=post('plan',request(remote,new_money='0'))
    assert plan_response.status_code==200,plan_response.text
    plan=plan_response.json()['plan']
    assert [(row['id'],row['units']) for row in plan['orders']]==[(second,250)]
    confirmed=post('record',request(remote,new_money='0',plan=plan,
        confirmations=[{'id':second,'units':'250','paid_ils':'5000'}],acknowledge=True))
    assert confirmed.status_code==200,confirmed.text
    candidate=confirmed.json()['account']
    result=performance.summary(candidate)
    assert candidate['cash_ils']=='0'
    assert result['value_ils']==6000+existing_gain
    assert result['overall']['gain_ils']==existing_gain  # No new profit.
    assert result['overall']['net_flow_ils']==5000  # Deposit counted once.
    assert candidate['performance']['baseline']==baseline
    assert result['last_trade']['gain_ils']==0 and result['last_trade']['return']==0
    assert result['last_trade']['net_flow_ils']==0
    assert result['last_trade']['since']=='2026-10-20T00:00:00+00:00'
    assert candidate['performance']['last_trade']['total']==str(6000+existing_gain)
    assert result['overall']['since']==baseline['at']
    if existing_gain:assert result['overall']['return']>0
    else:assert result['overall']['return']==0

    saved=client.put('/api/workspace',headers=HEADERS,json={
        'revision':remote['revision'],'payload':{'holdings_account':candidate}})
    assert saved.status_code==200,saved.text
    # Both screens read the identical saved snapshot, without getting a new
    # quote or a new valuation date merely because the page was opened.
    monkeypatch.setattr(market,'unit_quote',lambda *args:(_ for _ in ()).throw(AssertionError('Saved performance reads must not fetch prices')))
    today=client.get('/api/holdings-performance',headers=HEADERS).json()['performance']
    holdings=client.get('/api/holdings-performance',headers=HEADERS).json()['performance']
    assert today==holdings==result
    assert today['as_of']==holdings['as_of']=='2026-10-20T00:00:00+00:00'
