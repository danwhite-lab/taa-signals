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
    'Account value','Gain/loss since 1 Jan 2026','Updated',
  ]);
  expect(summary.textContent).toContain('₪1,600.00');
  expect([...summaryGain()!.querySelectorAll('dd span')].map(value=>value.textContent)).toEqual(['₪100.00',' (10.00%)']);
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
  expect([...summaryGain()!.querySelectorAll('dd span')].map(value=>value.textContent)).toEqual(['₪0.00',' (0.00%)']);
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
  expect([...summaryGain()!.querySelectorAll('dd span')].map(value=>value.textContent)).toEqual(['₪100.00',' (10.00%)']);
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

it('directs cash movements to Holdings without offering a second form',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('table',{name:words.table});
  expect(screen.queryByText('Money added or withdrawn')).toBeNull();
  expect(screen.queryByRole('button',{name:'Record cash movement',hidden:true})).toBeNull();
  expect(screen.getByText(words.trades).textContent).toMatch(/unallocated cash in Holdings/);
  expect(mock.response.mock.calls).toEqual([['/api/holdings-performance',{}]]);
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

it('shows the monthly change and its actual start date on a separate row',async()=>{
  vi.spyOn(Date,'now').mockReturnValue(Date.parse('2026-02-12T12:00:00Z'));
  mock.response.mockImplementation(async()=>reply({...result,performance:{...result.performance,
    as_of:'2026-02-12',this_month:{...period,since:'2026-02-02T22:00:00Z',since_date:'2026-02-03',gain_ils:0,return:0}}}));
  render(signed(<HoldingsPerformance/>));
  const date=await screen.findByText('(since 3 Feb 2026)');
  const label=date.closest('dt')!;
  expect([...label.parentElement!.querySelectorAll('dd span')].map(value=>value.textContent)).toEqual(['₪0.00',' (0.00%)']);
  const labels=[...label.closest('dl')!.querySelectorAll('dt')].map(node=>node.textContent?.replace(/\s+/g,' ').trim());
  expect(labels).toEqual([words.accountValue,'Gain/loss since 1 Jan 2026','This month (since 3 Feb 2026)',words.lastUpdated]);
});

it('shows the shekel gain without empty parentheses when the percentage is unavailable',async()=>{
  mock.response.mockImplementation(async()=>reply({...result,performance:{...result.performance,
    overall:{...period,return:null}}}));
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('table',{name:words.table});
  expect(summaryGain()!.querySelector('dd')!.textContent).toBe('₪100.00');
});

it('hides last month’s result until a current-month valuation has been saved',async()=>{
  vi.spyOn(Date,'now').mockReturnValue(Date.parse('2026-01-31T22:00:00Z'));
  mock.response.mockImplementation(async()=>reply({...result,performance:{...result.performance,
    as_of:'2026-01-31T21:59:59Z',this_month:{...period,since_date:'2026-01-01'}}}));
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('table',{name:words.table});
  expect(screen.queryByText(/since 1 Jan 2026/, {selector:'small'})).toBeNull();
  expect(summaryGain()).toBeTruthy();
});

it('shows each holding’s month gain beside its since-tracking amount, or a dash without a starting value',async()=>{
  vi.spyOn(Date,'now').mockReturnValue(Date.parse('2026-02-12T12:00:00Z'));
  const holding=result.performance.holdings[0];
  mock.response.mockImplementation(async()=>reply({...result,performance:{...result.performance,
    as_of:'2026-02-12',this_month:{...period,since_date:'2026-02-03'},
    holdings:[{...holding,this_month:{...period,gain_ils:-15,return:-.015}},
      {...holding,id:'TASE:7654321',label:'No snapshot',this_month:null}]}}));
  render(signed(<HoldingsPerformance/>));
  const table=await screen.findByRole('table',{name:words.table});
  const headers=within(table).getAllByRole('columnheader').map(node=>node.textContent);
  const i=headers.indexOf(words.thisMonth);
  expect(i).toBe(headers.indexOf(words.overall)+1);
  const [fund,missing]=within(table).getAllByRole('row').slice(1);
  expect(within(fund).getAllByRole('cell')[i].textContent).toMatch(/15\.00 · -1\.50%/);
  expect(within(missing).getAllByRole('cell')[i].textContent).toBe(words.unknown);
});
