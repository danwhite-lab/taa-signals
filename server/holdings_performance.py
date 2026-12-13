"""Private performance checkpoints. GET never writes or loads live prices."""
from copy import deepcopy
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from haa import holdings_performance as performance
from haa.rebalance_holdings import empty_account, validate_account, fingerprint
from haa.my_funds import valuations
from . import private_api as private, rebalance_quotes as market
from .fund_scope import account_scope, require_holdings_funds

router = APIRouter()


class Checkpoint(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account_hash: str
    action: str = 'refresh'
    amount_ils: str = '0'
    confirm_restart: bool = False


def loaded(session):
    workspace = private.workspace(session)
    account = workspace['payload'].get('holdings_account', empty_account())
    require_holdings_funds(account)
    return workspace, validate_account(account)


def observations(accounts):
    positions = {}
    for account in accounts:
        positions.update({key: row for key, row in account['positions'].items() if performance.amount(row['units'])})
    quotes = {key: market.unit_quote(row, row) for key, row in positions.items()}
    currencies = {row['currency'] for row in positions.values()} - {'ILS'}
    rates = {}
    if 'USD' in currencies:
        fx = market.fx_quote(accounts[-1])
        if fx.get('error') or not fx.get('as_of'):
            raise ValueError('missing_fx')
        rates['USD'] = fx.get('price')
    for currency, quote in valuations(currencies - {'USD'}).items():
        if quote.get('error'):
            raise ValueError('missing_fx')
        rates[currency] = quote.get('price')
    return quotes, rates


def account_change(old, new, external=None, fund_flows=None, quotes=None, rates=None):
    if old.get('performance') and performance.basis(old) != performance.basis(new):
        try:
            if quotes is None:
                quotes, rates = observations([old, new])
            performance.changed(old, new, quotes, rates, market.utc_now(), external, fund_flows)
        except Exception:
            new['performance'] = deepcopy(old['performance'])
            new['performance']['paused'] = 'change_unpriced'
    return new


def response(workspace, account):
    return {'performance': performance.summary(account), 'account_hash': fingerprint(account),
            'workspace_revision': workspace['revision']}


@router.get('/api/holdings-performance')
@account_scope
def get_performance(session=Depends(private.authenticated)):
    workspace, account = loaded(session)
    return response(workspace, account)


@router.post('/api/holdings-performance')
@account_scope
def checkpoint(body: Checkpoint, session=Depends(private.authenticated)):
    workspace, account = loaded(session)
    if body.account_hash != fingerprint(account):
        raise HTTPException(409, 'Holdings changed. Reload before updating performance.')
    if body.action not in {'start','refresh','flow'}:
        raise HTTPException(400, 'Unknown tracking action.')
    candidate = deepcopy(account)
    try:
        quotes, rates = observations([account])
        now = market.utc_now()
        if body.action == 'start':
            if account.get('performance') and not body.confirm_restart:
                raise HTTPException(400, 'Confirm restarting the performance baseline.')
            candidate['performance'] = performance.start(performance.valuation(account, quotes, rates, now))
        else:
            tracker = performance.validate(account['performance'])
            if tracker['latest']['basis'] != performance.basis(account):
                raise ValueError('out_of_sync')
            if body.action == 'flow':
                amount = performance.amount(body.amount_ils)
                if not amount or performance.amount(account['cash_ils']) + amount < 0:
                    raise ValueError('invalid_flow')
                candidate['cash_ils'] = str(performance.amount(account['cash_ils']) + amount)
                performance.changed(account, candidate, quotes, rates, now, external=amount, fund_flows={})
                if candidate['performance']['paused']:
                    raise ValueError(candidate['performance']['paused'])
            else:
                candidate['performance'] = performance.update(tracker, performance.valuation(account, quotes, rates, now))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, 'Performance could not be updated. Check published prices, exchange rates and cash; restart tracking if a holdings change could not be valued.') from None
    candidate.update(revision=account['revision'] + 1, last_operation_id=str(uuid4()), updated_at=now)
    saved = private.save_workspace(private.WorkspaceWrite(revision=workspace['revision'], payload={'holdings_account': candidate}), session)
    return response(saved, saved['payload']['holdings_account'])
