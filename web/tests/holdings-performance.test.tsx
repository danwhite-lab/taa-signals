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
const overall=()=>within(screen.getByRole('heading',{name:words.overall}).closest('article')!);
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

it('uses identical figures, valuation date and since-tracking label on Today and Holdings',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<><HoldingsPerformance compact/><HoldingsPerformance/></>));
  await waitFor(()=>expect(screen.getAllByText('Last valuation: 1 Mar 2026')).toHaveLength(2));
  expect(words.overall).toBe('Since tracking began');
  const sections=screen.getAllByRole('region',{name:words.title});
  expect(sections).toHaveLength(2);
  for(const section of sections){
    const view=within(section);
    expect(view.getByText('₪1,600.00')).toBeTruthy();
    const overallCard=within(view.getByRole('heading',{name:'Since tracking began'}).closest('article')!);
    const lastCard=within(view.getByRole('heading',{name:words.lastTrade}).closest('article')!);
    expect(overallCard.getByText('₪100.00 · 10.00%')).toBeTruthy();
    expect(lastCard.getByText('₪20.00 · 2.00%')).toBeTruthy();
    expect(view.getByText('Last valuation: 1 Mar 2026')).toBeTruthy();
    expect(view.queryByText(/annual growth/i)).toBeNull();
  }
  expect(mock.response.mock.calls).toEqual([['/api/holdings-performance',{}],['/api/holdings-performance',{}]]);
});

it('starts only on explicit click and uses the current account hash',async()=>{
  mock.response.mockImplementation(async(_path:string,init:RequestInit)=>reply(init.method ? result : {...result,performance:{started:false}}));
  render(signed(<HoldingsPerformance/>));
  const start=await screen.findByRole('button',{name:words.start});
  await waitFor(()=>expect(start).toHaveProperty('disabled',false));
  expect(mock.response).toHaveBeenCalledTimes(1);
  fireEvent.click(start);
  await screen.findByRole('heading',{name:words.overall});
  expect(overall().getByText('₪100.00 · 10.00%')).toBeTruthy();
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
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('heading',{name:words.overall});
  fireEvent.click(screen.getByRole('button',{name:words.refresh}));
  await screen.findByText(words.conflict);
  expect(overall().getByText('₪100.00 · 10.00%')).toBeTruthy();
  expect(mock.response).toHaveBeenCalledTimes(2);
});

it('records a signed withdrawal once and blocks invalid amounts',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('heading',{name:words.overall});
  fireEvent.click(screen.getByRole('button',{name:words.recordFlow}));
  await screen.findByText(words.flowInvalid);
  expect(mock.response).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'withdrawal'}});
  fireEvent.change(screen.getByRole('textbox',{name:words.amount}),{target:{value:'100'}});
  fireEvent.click(screen.getByRole('button',{name:words.recordFlow}));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body)).toMatchObject({action:'flow',amount_ils:'-100'});
});

it('requires confirmation before replacing an existing baseline',async()=>{
  mock.response.mockImplementation(async()=>reply(result));
  const confirm=vi.spyOn(window,'confirm').mockReturnValue(false);
  render(signed(<HoldingsPerformance/>));
  await screen.findByRole('heading',{name:words.overall});
  fireEvent.click(screen.getByRole('button',{name:words.restart}));
  expect(mock.response).toHaveBeenCalledTimes(1);
  expect(confirm).toHaveBeenCalledWith(words.restartConfirm);
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole('button',{name:words.restart}));
  await waitFor(()=>expect(mock.response).toHaveBeenCalledTimes(2));
  expect(JSON.parse(mock.response.mock.calls[1][1].body)).toMatchObject({action:'start',confirm_restart:true});
});
