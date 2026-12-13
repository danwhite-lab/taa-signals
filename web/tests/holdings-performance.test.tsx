import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import HoldingsPerformance from '../components/HoldingsPerformance';
import {SignedInUserContext} from '../components/AuthGate';
import words from '../content/performance.json';

const mock=vi.hoisted(()=>({response:vi.fn()}));
vi.mock('../lib/api',()=>({authorizedResponse:mock.response}));
vi.mock('next/navigation',()=>({usePathname:()=>'/today/'}));
const period={since:'2026-01-01',gain_ils:100,return:.1,annualised:null,net_flow_ils:500};
const result={performance:{started:true,as_of:'2026-03-01',value_ils:1600,overall:period,
  last_trade:{...period,gain_ils:20,return:.02,since:'2026-02-01'},
  holdings:[{id:'TASE:1234567',label:'Example fund',value_ils:1000,price_date:'2026-02-27',overall:period,last_trade:period}]},account_hash:'current',workspace_revision:1};
const reply=(data:unknown,status=200)=>new Response(JSON.stringify(data),{status});
const signed=(element:React.ReactNode)=><SignedInUserContext.Provider value='a'>{element}</SignedInUserContext.Provider>;
const summaryGain=()=>screen.getByText('Gain/loss since 1 Jan 2026').parentElement;
afterEach(()=>{cleanup();mock.response.mockReset();vi.restoreAllMocks();});

it('shows saved overall and last-trade values on Today without loading prices or writing',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<HoldingsPerformance compact/>));
  await screen.findByText('₪100.00 · 10.00%');
  expect(screen.getByText('₪20.00 · 2.00%')).toBeTruthy();
  expect(screen.getByText('Last valuation: 1 Mar 2026')).toBeTruthy();
  expect(screen.getByRole('link',{name:words.details}).getAttribute('href')).toMatch(/^\/rebalance-holdings\/?#my-performance$/);
  expect(mock.response.mock.calls).toEqual([['/api/holdings-performance',{}]]);
});

it('shows just the three summary metrics before the table and collapses the explanations',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<HoldingsPerformance/>));
  const table=await screen.findByRole('table',{name:words.table});
  const summary=summaryGain()?.closest('dl')!;
  expect([...summary.querySelectorAll('dt')].map(label=>label.textContent)).toEqual([
    'Account value','Gain/loss since 1 Jan 2026','Last updated',
  ]);
  expect(summary.textContent).toContain('₪1,600.00');
  expect(summary.textContent).toContain('₪100.00 · 10.00%');
  expect(summary.textContent).toContain('1 Mar 2026');
  expect(summary.nextElementSibling?.contains(table)).toBe(true);
  const details=screen.getByText('How it works').closest('details')!;
  expect(details.open).toBe(false);
  expect(details.textContent).toContain(words.method);
  expect(details.textContent).not.toContain(words.annualised);
  expect(details.textContent).toContain('₪20.00 · 2.00%');
  expect(mock.response.mock.calls).toEqual([['/api/holdings-performance',{}]]);
});

it('omits unpopulated trade and annual-return metrics but keeps zero gains',async()=>{
  const zero={...period,gain_ils:0,return:0};
  mock.response.mockImplementation(async()=>reply({...result,performance:{...result.performance,
    overall:zero,last_trade:null,holdings:[{...result.performance.holdings[0],last_trade:null}]}}));
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('table',{name:words.table});
  expect(summaryGain()?.textContent).toContain('₪0.00 · 0.00%');
  expect(screen.queryByText(words.lastTrade)).toBeNull();
  expect(screen.queryByText(words.annualised)).toBeNull();
});

it('starts only on explicit click and uses the current account hash',async()=>{
  mock.response.mockImplementation(async(_path:string,init:RequestInit)=>reply(init.method ? result : {...result,performance:{started:false}}));
  render(signed(<HoldingsPerformance/>));
  const start=await screen.findByRole('button',{name:words.start});
  await waitFor(()=>expect(start).toHaveProperty('disabled',false));
  expect(mock.response).toHaveBeenCalledTimes(1);
  fireEvent.click(start);
  await screen.findByText('Gain/loss since 1 Jan 2026');
  expect(summaryGain()?.textContent).toContain('₪100.00 · 10.00%');
  expect(JSON.parse(mock.response.mock.calls[1][1].body)).toMatchObject({account_hash:'current',action:'start'});
  expect(screen.getByRole('table',{name:words.table}).textContent).toContain('Example fund');
  expect(screen.getByText('27 Feb 2026')).toBeTruthy();
});

it('refreshes from the main Today Refresh only after tracking has started',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  const view=render(signed(<HoldingsPerformance compact refreshVersion={0}/>));
  await screen.findByRole('heading',{name:words.overall});
  view.rerender(signed(<HoldingsPerformance compact refreshVersion={1}/>));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body).action).toBe('refresh');
});

it('handles main Refresh arriving before its saved summary finishes loading',async()=>{
  let resolve!:(value:Response)=>void;
  mock.response.mockImplementation((_path:string,init:RequestInit)=>init.method ? Promise.resolve(reply(result)) : new Promise<Response>(done=>{resolve=done;}));
  const view=render(signed(<HoldingsPerformance compact refreshVersion={0}/>));
  view.rerender(signed(<HoldingsPerformance compact refreshVersion={1}/>));
  expect(mock.response).toHaveBeenCalledTimes(1);
  resolve(reply(result));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body).action).toBe('refresh');
});

it('keeps the saved values on a conflicting update and never retries the write',async()=>{
  mock.response.mockImplementation(async(_path:string,init:RequestInit)=>reply(init.method ? {} : result,init.method ? 409 : 200));
  const view=render(signed(<HoldingsPerformance compact refreshVersion={0}/>));
  await screen.findByRole('heading',{name:words.overall});
  view.rerender(signed(<HoldingsPerformance compact refreshVersion={1}/>));
  await screen.findByText(words.conflict);
  expect(screen.getByText('₪100.00 · 10.00%')).toBeTruthy();
  expect(mock.response).toHaveBeenCalledTimes(2);
});

it('records a signed withdrawal once and blocks invalid amounts',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<HoldingsPerformance/>));
  await screen.findByText('Gain/loss since 1 Jan 2026');
  fireEvent.click(screen.getByText(words.flowTitle,{selector:'summary'}));
  fireEvent.click(screen.getByRole('button',{name:words.recordFlow}));
  await screen.findByText(words.flowInvalid);
  expect(mock.response).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText(words.flowTitle,{selector:'select'}),{target:{value:'withdrawal'}});
  fireEvent.change(screen.getByLabelText(words.amount),{target:{value:'100'}});
  fireEvent.click(screen.getByRole('button',{name:words.recordFlow}));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body)).toMatchObject({action:'flow',amount_ils:'-100'});
});

it('requires confirmation before replacing an existing baseline',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  const confirm=vi.spyOn(window,'confirm').mockReturnValue(false);
  render(signed(<HoldingsPerformance/>));
  await screen.findByText('Gain/loss since 1 Jan 2026');
  fireEvent.click(screen.getByRole('button',{name:words.restart}));
  expect(mock.response).toHaveBeenCalledTimes(1);
  expect(confirm).toHaveBeenCalledWith(words.restartConfirm);
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole('button',{name:words.restart}));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body)).toMatchObject({action:'start',confirm_restart:true});
});
