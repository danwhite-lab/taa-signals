from copy import deepcopy

from test_api import client
from test_private_api import HEADERS, signed_in
from test_rebalance import book, post, request
from haa import holdings_performance as performance
from server import rebalance_quotes as market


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
