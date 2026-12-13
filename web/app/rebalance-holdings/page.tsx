"use client";

import { useContext, useEffect, useRef, useState } from "react";
import { SignedInUserContext } from "../../components/AuthGate";
import { activePortfolio, scopeEvent } from "../../lib/device-results";
import { readSavedRebalance, saveRebalance, clearSavedRebalance } from "../../lib/rebalance-local-result";
import { loadedTodayTime, loadedBeforeToday } from "../../lib/today-local-result";
import text from "../../content/rebalance.json";
import holdings from "../../content/holdings.json";
import performanceWords from "../../content/performance.json";
import HoldingsPerformance from "../../components/HoldingsPerformance";
import pickerStyles from "../../components/search-picker.module.css";
import { ActualFundLabel, ChoiceDetails, FundFacts, MetadataStatus, SearchResults, usePickerMetadata } from "../../components/SearchPicker";
import pickerWords from "../../content/pickers.json";
import { fundChoice, fundName, modelCaption } from "../../lib/picker-display";
import { byLabel, savedOrder } from "../../lib/ui-order";
import fundWords from "../../content/my-funds.json";
import HoldingEditorRow from "../../components/HoldingEditorRow";
import { rebalanceRequest as request, saveHoldings, saveAllocationMode, type AllocationMode, RebalanceError } from "../../lib/rebalanceApi";
import * as fmt from "../../lib/format";

type Row = Record<string, string | boolean | null>;
type Instrument = { id: string; identifier: string; market: string; currency: string; label: string };
type Account = { revision: number; cash_ils: string; performance?: {paused?: string | null} | null; manual_fx?: string | null; manual_fx_date?: string | null; [key: string]: unknown };
type Quote = Record<string, unknown>;
type State = { workspace_revision: number; account: Account; account_hash: string; portfolio_id: string | null; allocation_mode: AllocationMode;
  portfolios: { id: string; name: string; is_default?: boolean }[]; rows: Row[]; instruments: Record<string, Instrument>; quotes: Record<string, Quote>;
  comparison: { id: string; Fund: string; target_display: string; actual_display: string; "Actual %"?: number | null; Status: string; companion_of?: string }[];
  replacement_review?: { from: string; to: string; from_label: string; to_label: string }[];
  sell_review?: { id: string; action: "sell" | "keep" | "pending"; before_units: string; after_units: string }[];
  targets?: Record<string,number>;
  target_funds?: {id:string;label:string}[];
  total_display: string; total_ils?: string | null; full_total_display: string; full_total_ils: string | null; ready: boolean; blocked: string[];
  stale?: string[]; held_blocked: string[]; fx: Quote; other_fx?: Record<string, Quote>; partial: boolean; overweight: boolean; signals: unknown[]; errors: string[]; target_diagnostics?: {stage:string;code:string;message:string}[]; source_settings: string; seconds: number };
type Plan = { id: string; orders: { id: string; units: number | string; estimated_ils: string }[]; leftover_ils: string; unspent_by_fund?: Record<string, string>; unit_costs_ils?: Record<string, string> };
type Preview = { account: Account | null; preview: Record<string, unknown>[]; errors: string[]; quotes?: Record<string, Quote> };
const show = (value: unknown, context="") => fmt.cell(value, context);
const allocationColours = ["#17645f", "#3b82a0", "#d28b34", "#7a5ba6", "#bf5b5b", "#5b8c59", "#6b7280"];
const extraAllocationColours = ["#8b6f47", "#db4c77", "#3f7cac", "#8c6bb1", "#2a9d8f"];
const allocationColour = (index: number) => allocationColours[index] ?? extraAllocationColours[index - allocationColours.length]
  ?? `hsl(${Math.round((index * 137.508) % 360)} 58% 42%)`;


type SignalRow = {name?:string;weight?:number;target_weights?:Record<string,number>;signal_date?:string};
function DataSignals({state,plan,paused}:{state:State;plan:Plan|null;paused:boolean}) {
  const entries=Object.entries(state.quotes);
  const valid=entries.filter(([,q])=>!q.error&&q.price!=null);
  const isManual=(q:Quote)=>q.field==="Manual per-unit price"||String(q.source??"").toLowerCase().includes("manual");
  const manual=valid.filter(([,q])=>isManual(q)).length;
  const recent=valid.map(([,q])=>String(q.as_of??"")).filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(d)).sort().at(-1);
  const signals=(state.signals??[]) as SignalRow[];
  const signalDates=signals.map(s=>s.signal_date).filter((d):d is string=>!!d).sort();
  const fallback=(state.target_diagnostics??[]).find(d=>d.code==="ticker_defaulted");
  const stale=entries.filter(([,q])=>q.price!=null&&!q.error&&q.fresh===false);
  const warnings=[
    ...entries.filter(([,q])=>q.error||q.price==null).map(([id])=>`Unavailable price: ${state.instruments[id]?.label??id}. Enter a dated manual price if necessary.`),
    ...stale.map(([id,q])=>q.awaiting_dealing_day
      ? text.awaitingFundPriceWarning.replace("{date}",String(q.awaiting_dealing_day)).replace("{label}",state.instruments[id]?.label??id).replace("{published}",String(q.as_of??""))
      : `Older price: ${state.instruments[id]?.label??id} (${String(q.as_of??"unknown date")}).`),
    ...(state.fx.error?["USD/ILS exchange rate unavailable."]:state.fx.fresh===false?[`Older USD/ILS exchange rate (${String(state.fx.as_of??"unknown date")}).`]:[]),
    ...state.errors,
    ...(state.target_diagnostics??[]).filter(d=>d.code!=="ticker_defaulted"&&!state.errors.includes(d.message)).map(d=>d.message),
    ...(fallback?[`Built-in ticker used for missing saved setting: ${fallback.message.match(/roles: (.*?)(?:\.|$)/)?.[1]??"see Technical details"}. Saved settings were not changed; check only if you expected a custom ticker.`]:[])
  ];
  const date=(v?:string)=>v?fmt.date(v):"Unavailable";
  const raw=JSON.stringify({quotes:state.quotes,fx:state.fx,seconds:state.seconds,workspace_revision:state.workspace_revision,account_revision:state.account.revision,source_settings:state.source_settings,diagnostics:state.target_diagnostics,signals:state.signals,errors:state.errors,blocked:state.blocked,stale:state.stale,held_blocked:state.held_blocked,targets:state.targets,plan,allocation_mode:state.allocation_mode},null,2);
  return <section className="data-signals-dashboard" aria-label="Data and signals">
    <div className="data-signals-summary">
      <div><small>Price data</small><strong>{valid.length-manual} automatic · {manual} manual</strong></div>
      <div><small>Latest price date</small><strong>{date(recent)}</strong>{stale.length>0&&<span className="signal-warning">Some prices are older</span>}</div>
      <div><small>Strategy signals</small><strong>{signalDates.length?(signalDates[0]===signalDates[signalDates.length-1]?date(signalDates[0]):`${date(signalDates[0])} – ${date(signalDates[signalDates.length-1])}`):"Unavailable"}</strong></div>
    </div>
    {warnings.length>0&&<section aria-label="Data warnings"><h3>Data warnings</h3><ul>{warnings.map((w,i)=><li key={i} className="signal-warning">{w}</li>)}</ul></section>}
    {paused&&<p className="signal-warning" role="alert">Workspace revision conflict. Reload before saving.</p>}
    <h3>Strategy signals</h3>
    {signals.length?<div className="data-signals-table"><table className="rebalance-data-table"><thead><tr><th>Strategy</th><th>Current target / selected asset</th><th>Signal date</th></tr></thead><tbody>{signals.map((s,i)=><tr key={s.name??i}>
      <td data-label="Strategy">{s.name ? modelCaption(s.name) : "Strategy"}{typeof s.weight==="number"&&<small className="companion-note"> · {fmt.percent(s.weight/100)} sleeve</small>}</td>
      <td data-label="Current target">{Object.entries(s.target_weights??{}).filter(([,w])=>w>0).map(([asset,w])=>`${asset} ${fmt.percent(w)}`).join(", ")||"Unavailable"}</td>
      <td data-label="Signal date">{date(s.signal_date)}</td></tr>)}</tbody></table></div>:<p>No strategy signals available.</p>}
    <details><summary>Price sources ({entries.length})</summary><div className="data-signals-table"><table className="rebalance-data-table"><thead><tr><th>Holding</th><th>Price</th><th>Observation date</th><th>Source</th><th>Status</th></tr></thead><tbody>
      {entries.map(([id,q])=>{const item=state.instruments[id],missing=!!q.error||q.price==null;return <tr key={id}>
        <td data-label="Holding">{item?.label??id}{q.valuation_kind==="fund_nav"&&<small className="companion-note">Published fund valuation</small>}</td>
        <td data-label="Price">{missing?"—":`${item?.currency==="USD"?"$":"₪"}${new Intl.NumberFormat("en",{maximumFractionDigits:6,minimumFractionDigits:2}).format(Number(q.price))}`}</td>
        <td data-label="Observation date">{date(q.as_of as string|undefined)}</td><td data-label="Source">{isManual(q)?"Manual":"Automatic"}</td>
        <td data-label="Status">{missing?"Unavailable":q.fresh?"Current":q.awaiting_dealing_day?text.awaitingFundPriceStatus.replace("{date}",String(q.awaiting_dealing_day)):"Stale"}</td></tr>})}
    </tbody></table></div><p className="holding-hint">Exchange prices are delayed observations; mutual funds use published valuations. Neither is a guaranteed broker price.</p></details>
    <details><summary>Technical details</summary><button type="button" className="btn btn-secondary" onClick={()=>void navigator.clipboard?.writeText(raw)}>Copy diagnostics</button>
      <pre style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",maxHeight:480,overflow:"auto"}}>{raw}</pre></details>
    <p className="holding-hint">Indicative prices only. This application does not place trades.</p>
    {plan&&state.allocation_mode==="proportional"&&Object.entries(plan.unspent_by_fund??{}).some(([,v])=>Number(v)>0)&&<details><summary>{text.planDetails}</summary>
      {Object.entries(plan.unspent_by_fund??{}).filter(([,v])=>Number(v)>0).map(([id,v])=><p key={id}>{text.unspentShare.replace("{fund}",state.instruments[id]?.label??id).replace("{unspent}",fmt.cell(v,"cash")).replace("{cost}",fmt.cell(plan.unit_costs_ils?.[id],"price"))}</p>)}<p>{text.pooledCash}</p></details>}
  </section>;
}

function CurrentAllocation({ state }: { state: State }) {
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const outside = new Map(state.comparison.map(row => [row.id, row.Status === "Outside the rebalance"]));
  const missing: string[] = [];
  const slices = state.rows.flatMap(row => {
    if (row.Remove === true || Number(row.Units) <= 0) return [];
    const id = String(row.Security);
    const instrument = state.instruments[id];
    const quote = state.quotes[id];
    const price = Number(quote?.price);
    const fx = !instrument || instrument.currency === "ILS" ? 1 : Number(instrument.currency === "USD" ? state.fx.price : state.other_fx?.[instrument.currency]?.price);
    if (!instrument || quote?.error || !Number.isFinite(price) || price <= 0 || !Number.isFinite(fx) || fx <= 0) {
      missing.push(String(row.Fund || instrument?.label || id));
      return [];
    }
    return [{ id, label: fundName(id, String(row.Fund || instrument.label)), value: Number(row.Units) * price * fx, outside: outside.get(id) === true || !outside.has(id) }];
  });
  const cash = Number(state.account.cash_ils);
  if (Number.isFinite(cash) && cash > 0) slices.push({ id: "cash", label: text.allocationCash, value: cash, outside: false });
  if (!slices.length && !missing.length) return null;
  const ordered = slices.sort((a, b) => b.value - a.value || a.label.localeCompare(b.label)).map((slice, index) => ({ ...slice, colour: allocationColour(index) }));
  const visible = ordered.filter(slice => !hidden.has(slice.id));
  const visibleTotal = visible.reduce((sum, slice) => sum + slice.value, 0);
  let cursor = 0;
  const stops = visible.map(slice => {
    const start = cursor * 100;
    cursor += slice.value / visibleTotal;
    return `${slice.colour} ${start}% ${cursor * 100}%`;
  }).join(", ");
  const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
  const summary = visible.map(slice => `${slice.label} ${percent.format(slice.value / visibleTotal)}`).join(", ");
  return <section className="holdings-allocation" aria-labelledby="current-allocation-heading">
    <div><h2 id="current-allocation-heading">{text.currentAllocation}</h2><p>{text.currentAllocationCaption}</p></div>
    {!!missing.length && <p className="signal-warning">{text.allocationMissing.replace("{holdings}", missing.join(", "))}</p>}
    {hidden.size > 0 && <p className="holding-hint">{text.allocationVisibleOnly}</p>}
    <div className="holdings-allocation-layout">
      <div className="holdings-allocation-chart" role="img" aria-label={`${text.currentAllocation}: ${summary || text.allocationNoneVisible}`} style={{ background: stops ? `conic-gradient(${stops})` : "#eef2f5" }} />
      <div className="holdings-allocation-legend-wrap"><ul className="holdings-allocation-legend">{ordered.map(slice => {
        const included = !hidden.has(slice.id);
        return <li key={slice.id} className={included ? undefined : "is-hidden"}>
          <button type="button" aria-pressed={included} aria-label={text.allocationToggle.replace("{holding}", slice.label)} onClick={() => setHidden(previous => {
            const next = new Set(previous); if (next.has(slice.id)) next.delete(slice.id); else next.add(slice.id); return next;
          })}>
            <span className="holdings-allocation-swatch" style={{ backgroundColor: slice.colour }} />
            <span>{slice.label} {slice.outside && <small>{text.allocationOutsidePlan}</small>}</span><strong>{included && visibleTotal ? percent.format(slice.value / visibleTotal) : text.allocationHidden}</strong>
          </button>
        </li>;
      })}</ul>{hidden.size > 0 && <button type="button" className="btn btn-secondary holdings-allocation-show-all" onClick={() => setHidden(new Set())}>{text.allocationShowAll}</button>}</div>
    </div>
  </section>;
}

export default function RebalanceHoldings() {
  const userId = useContext(SignedInUserContext);
  const [scope, setScope] = useState(() => userId ? activePortfolio(userId) : null);
  useEffect(() => {
    const update = () => setScope(userId ? activePortfolio(userId) : null);
    update();
    window.addEventListener(scopeEvent, update);
    window.addEventListener("storage", update);
    return () => { window.removeEventListener(scopeEvent, update); window.removeEventListener("storage", update); };
  }, [userId]);
  return <RebalanceView key={JSON.stringify([userId, scope])} userId={userId} portfolioScope={scope}/>;
}

function RebalanceView({userId, portfolioScope}:{userId:string|null;portfolioScope:string|null}) {
  const [saved] = useState(() => readSavedRebalance<State>(userId));
  const [loadedAt, setLoadedAt] = useState(saved?.loadedAt ?? null);
  const alive = useRef(true);
  const [planPickerOpen, setPlanPickerOpen] = useState(false);
  const planPickerButton = useRef<HTMLButtonElement>(null);
  const [step, setStep] = useState<"holdings" | "action" | "performance">("holdings");
  useEffect(() => {
    const revealPerformance = () => {
      if (window.location.hash === "#my-performance") setStep("performance");
    };
    revealPerformance();
    window.addEventListener("hashchange", revealPerformance);
    return () => window.removeEventListener("hashchange", revealPerformance);
  }, []);
  const [actionTab, setActionTab] = useState<"balance" | "sell" | "buy" | "details">("balance");
  const actionTabs = ["balance", "sell", "buy", "details"] as const;
  function openBuy() { setStep("action"); setActionTab("buy"); }
  const [planId, setPlanId] = useState("");
  const [state, setState] = useState<State | null>(saved?.result ?? null);
  const [rows, setRows] = useState<Row[]>(saved?.result.rows ?? []);
  const [roles,setRoles] = useState<Record<string,string>>({});
  const [cash, setCash] = useState(saved?.result.account.cash_ils ?? ""); const [fx, setFx] = useState(saved?.result.account.manual_fx ?? ""); const [fxDate, setFxDate] = useState(saved?.result.account.manual_fx_date ?? "");
  const [externalFlow,setExternalFlow]=useState("");
  const [money, setMoney] = useState("0"); const [portfolio, setPortfolio] = useState<string | null>(saved?.result.portfolio_id ?? null);
  const [dirty, setDirty] = useState(false); const [paused, setPaused] = useState(false); const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); const [message, setMessage] = useState(""); const [changed, setChanged] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null); const [plan, setPlan] = useState<Plan | null>(null);
  const [recording, setRecording] = useState(false); const [ack, setAck] = useState(false);
  const [confirmed, setConfirmed] = useState<Record<string, { units: string; paid_ils: string }>>({});
  const [known, setKnown] = useState(""); const [market, setMarket] = useState("US"); const [identifier, setIdentifier] = useState(""); const [currency, setCurrency] = useState("");
  const [marketFilter, setMarketFilter] = useState(""); const [currencyFilter, setCurrencyFilter] = useState("");
  const [fundPickerOpen, setFundPickerOpen] = useState(false);
  const fundPicker = useRef<HTMLDetailsElement>(null);
  const metadata = usePickerMetadata(fundPickerOpen);
  function closeFundPicker() {
    if (fundPicker.current) {
      fundPicker.current.open = false;
      fundPicker.current.querySelector("summary")?.focus();
    }
  }
  const [catalogue, setCatalogue] = useState<Record<string, Instrument> | null>(null);
  const [catalogueError, setCatalogueError] = useState("");
  const results = Object.values(catalogue ?? {}).filter(item => (!marketFilter || item.market === marketFilter)
    && (!currencyFilter || item.currency === currencyFilter)).map(item => fundChoice(item, metadata.value));
  const inFlight = useRef(false); const generation = useRef(0);
  const holdingsHeading = useRef<HTMLHeadingElement>(null);

  function invalidate(edit = false) {
    generation.current++; if (plan) setChanged(true); setPlan(null); setRecording(false); setAck(false); setPreview(null); setError(""); setMessage("");
    if (edit) setDirty(true);
  }
  function seed(value: State) {
    setRoles({});
    setState(value); setRows(value.rows); setCash(value.account.cash_ils); setFx(value.account.manual_fx ?? ""); setFxDate(value.account.manual_fx_date ?? "");
    setPortfolio(value.portfolio_id); setDirty(false); setPlan(null); setRecording(false); setPreview(null); setChanged(Boolean(planId)); setConfirmed({});
  }
  async function action(operation: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError("");
    try { await operation(); }
    catch (failure) {
      setError(failure instanceof Error ? failure.message : text.error);
      if (failure instanceof RebalanceError && failure.status === 409) {setPaused(true);clearSavedRebalance(userId);}
    }
    finally { inFlight.current = false; setBusy(false); }
  }
  async function load() {
    const value = await request<State>("/api/rebalance");
    if (!alive.current) return;
    seed(value); remember(value); setPaused(false); setError(""); setMessage("");
  }
  function remember(value: State) {
    if (!alive.current) return;
    setLoadedAt(saveRebalance(userId, value, portfolioScope));
  }
  async function refreshView() {
    let value: State;
    try {
      value = await request<State>("/api/rebalance/refresh", {portfolio_id:portfolio});
    } catch (failure) {
      throw new Error(text.refreshFailed.replace("{reason}", failure instanceof Error ? failure.message : text.error));
    }
    if (!alive.current) return;
    seed(value); remember(value); setPaused(false); setMessage("");
    if (!value.account.performance || value.account.performance.paused) return;

    // Use the refreshed account hash, not the saved view's. Re-read the
    // workspace after the checkpoint so later edits use its new revision.
    clearSavedRebalance(userId);
    let checkpointSaved = false;
    try {
      await request("/api/holdings-performance", {action:"refresh", account_hash:value.account_hash});
      checkpointSaved = true;
      if (!alive.current) return;
      const query = value.portfolio_id ? `?portfolio_id=${encodeURIComponent(value.portfolio_id)}` : "";
      const updated = await request<State>(`/api/rebalance${query}`);
      if (!alive.current) return;
      seed(updated); remember(updated);
    } catch (failure) {
      if (!alive.current) return;
      // A failed response may still have saved a checkpoint. Never retry this
      // write automatically or let edits proceed with an uncertain revision.
      if (checkpointSaved || !(failure instanceof RebalanceError) || failure.status !== 400) setPaused(true);
      setError(failure instanceof RebalanceError && failure.status === 409 ? performanceWords.conflict : performanceWords.refreshFailed);
    }
  }
  async function loadCatalogue() {
    if (catalogue) return;
    setCatalogueError("");
    try { setCatalogue((await request<{instruments:Record<string,Instrument>}>("/api/rebalance/instruments")).instruments); }
    catch (failure) { setCatalogueError(failure instanceof Error ? failure.message : text.error); }
  }
  useEffect(() => {
    alive.current = true;
    if (!saved) void action(load);
    return () => { alive.current = false; };
  }, []);
  function edit(key: string, field: string, value: string | boolean) {
    if (field === 'Role') setRoles(previous=>({...previous,[key]:String(value)}));
    if (field === "Remove" && value === true) holdingsHeading.current?.focus({ preventScroll: true });
    invalidate(true); setRows(previous => previous.map(row => row.Security === key ? { ...row,
      ...(field === 'Role' ? {'Outside the rebalance':value==='outside', 'Companion of':value==='companion' ? row['Companion of'] ?? '' : ''} : {[field]:value}),
      ...(field === "Companion of" && value ? {"Outside the rebalance":false} : field === "Outside the rebalance" && value ? {"Companion of":""} : {}),
      ...(field === "Units" ? { "Enter as": "Units", "Units edited": true } : field === "Value (₪ / $)" ? { "Enter as": "Value" } : {}) } : row));
  }
  function args() { return { portfolio_id: portfolio, account_hash: state?.account_hash, new_money: money }; }
  async function editor() {
    if (rows.some(row=>!row.Remove && roles[String(row.Security)]==='companion' && !row['Companion of'])) throw new Error(holdings.chooseCompanion);
    return request<Preview>("/api/rebalance/editor", { ...args(), rows: rows.map(row => ({ ...row,
      "Manual price per unit": row["Manual price per unit"] === "" ? null : row["Manual price per unit"], "Price date": row["Price date"] || null })),
      cash, manual_fx: fx, manual_fx_date: fxDate || null,
      ...(state?.account.performance && externalFlow.trim() ? {external_flow_ils:externalFlow.trim()} : {}) });
  }
  async function convert() {
    const at = generation.current; const value = await editor(); if (at === generation.current) {
      setPreview(value); if (value.quotes) setState(previous => previous && ({ ...previous, quotes: { ...previous.quotes, ...value.quotes } }));
    }
  }
  async function persist(account: Account, recorded: boolean) {
    if (!state || paused) return;
    clearSavedRebalance(userId);
    const result = await saveHoldings(state.workspace_revision, account);
    if (result.uncertain) { setPaused(true); setError(text.uncertain); }
    if (!result.saved) return;
    setMessage(recorded ? text.recorded : text.saved);
    setExternalFlow("");
    setPlan(null); setRecording(false);
    if (recorded) setMoney("0");
    if (!result.uncertain) {
      // Save is already confirmed. A failed display reload must not retry it.
      try { const value = await request<State>(`/api/rebalance${portfolio ? `?portfolio_id=${encodeURIComponent(portfolio)}` : ""}`); if (alive.current) {seed(value);remember(value);} }
      catch { setPaused(true); setError(text.uncertain); }
    }
  }
  async function add(item: Instrument) {
    const existing = rows.find(row => row.Security === item.id);
    if ((existing && !existing.Remove) || (!existing && rows.length >= 200)) throw new Error(text.validation);
    if (existing) {
      invalidate(true); setRows(previous => previous.map(row => row.Security === item.id ? { ...row, Remove: false } : row)); return;
    }
    invalidate(true); setRows(previous => [...previous, { Security: item.id, Fund: item.label, Currency: item.currency, Units: "0", "Value (₪ / $)": "",
      "Outside the rebalance": false, "Enter as": "Units", "Manual price per unit": null, "Price date": null, "Minimum order (₪)": "0", Remove: false }]);
    setState(previous => previous && ({ ...previous, instruments: { ...previous.instruments, [item.id]: item } }));
  }
  async function refresh(nextPortfolio = portfolio, clear = true) {
    invalidate();
    const value = clear ? await request<State>("/api/rebalance/refresh", { ...args(), portfolio_id: nextPortfolio }) :
      await request<State>(`/api/rebalance${nextPortfolio ? `?portfolio_id=${encodeURIComponent(nextPortfolio)}` : ""}`);
    if (state && value.account_hash !== state.account_hash) throw new RebalanceError(409, text.paused);
    setState(value); setPortfolio(value.portfolio_id);
    remember(value);
    if (!dirty) {setRows(value.rows);setRoles({});}
    else setRows(previous => [...previous, ...value.rows.filter(row => !previous.some(old => old.Security === row.Security))]);
  }
  function selectAllocationMode(mode: AllocationMode) {
    if (!state || mode === state.allocation_mode) return;
    invalidate();
    void action(async () => {
      clearSavedRebalance(userId);
      const saved = await saveAllocationMode(state.workspace_revision, mode);
      setState(previous => previous && ({ ...previous, workspace_revision: saved.revision, allocation_mode: mode }));
      await refresh(portfolio, false);
    });
  }
  const targetFunds=(state?.target_funds ?? Object.keys(state?.targets ?? {}).map(id=>({id,label:state!.instruments[id]?.label || id}))).map(item => ({...item,
    weight: state?.targets?.[item.id] != null ? new Intl.NumberFormat("en", {style:"percent", maximumFractionDigits:2}).format(state.targets[item.id])
      : state?.comparison.find(row => row.id === item.id)?.target_display,
  }));
  const portfolioName = state?.portfolios.find(item => item.id === portfolio)?.name ?? text.noPlan;
  const comparison=state ? state.comparison.filter(row=>!row.companion_of).flatMap(row=>[
    row,...state.comparison.filter(child=>child.companion_of===row.id),
  ]).concat(state.comparison.filter(row=>row.companion_of&&!state.comparison.some(anchor=>anchor.id===row.companion_of))) : [];
  const sellRows = (state?.sell_review ?? []).filter(row => row.action === "sell");
  const pendingRows = (state?.sell_review ?? []).filter(row => row.action === "pending");
  const keepRows = (state?.sell_review ?? []).filter(row => row.action === "keep");
  const reviewName = (id: string) => fundName(id, state?.instruments[id]?.label ?? id);
  for (const group of [sellRows, pendingRows, keepRows]) group.sort((a, b) => byLabel(reviewName(a.id), reviewName(b.id)));
  const holdingMarker = (id: string) => {
    const row = state?.rows.find(row => row.Security === id);
    if (row?.["Outside the rebalance"] || state?.comparison.some(row => row.id === id && row.Status === "Outside the rebalance")) return holdings.outside;
    return row?.["Companion of"] ? holdings.roles.companion : null;
  };
  const staleFunds = state?.stale ?? [];
  const isStale = (id: string) => staleFunds.includes(id);
  const staleDate = (id: string) => String(state?.quotes[id]?.as_of ?? "—");
  return <main className="rebalance-page"><h1>{text.title}</h1>
    {loadedAt && <p>{text.loaded.replace("{time}", loadedTodayTime(loadedAt))}{loadedBeforeToday(loadedAt) && <> {text.savedPreviousDay}</>}</p>}
    {state && <button className="btn btn-secondary" disabled={busy} onClick={() => {
      if (!dirty || window.confirm(text.reloadConfirm)) void action(refreshView);
    }}>{text.refreshView}</button>}
    {busy && <p role="status">{state ? text.working : text.loading}</p>}
    {!state && <>{message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}</>}
    {paused && <p role="alert">{text.paused}</p>}

    {!state && <details><summary>{text.advanced}</summary>
      <button className="btn btn-secondary" disabled={busy} onClick={() => { if (!dirty || window.confirm(text.reloadConfirm)) void action(load); }}>{text.reload}</button>
    </details>}
    {state && <>
      {!!state.blocked.length && <p className="signal-warning">{text.missing} {state.blocked.map(key => state.instruments[key].label).join(", ")}</p>}
      {!!staleFunds.length && <details className="signal-warning">
        <summary>{(staleFunds.length === 1 ? text.stalePricesOne : text.stalePricesMany).replace("{count}", String(staleFunds.length))}</summary>
        <ul>{staleFunds.map(key => <li key={key}>{text.stalePricesItem.replace("{fund}", state.instruments[key].label).replace("{date}", staleDate(key))}</li>)}</ul>
      </details>}
      {!!state.held_blocked.length && <p>{text.heldBlocked}</p>}
      {!!state.replacement_review?.length && <div className="signal-warning"><p>{text.replacementReview}</p>{state.replacement_review.map(item => <button type="button" className="btn btn-secondary" key={item.from} disabled={busy || paused} onClick={() => {
        setRoles(previous => ({...previous, [item.from]: "companion"}));
        invalidate(true); setRows(previous => previous.map(row => row.Security === item.from ? {...row, "Outside the rebalance": false, "Companion of": item.to} : row));
      }}>{text.replacementConfirm.replace("{old}", item.from_label).replace("{new}", item.to_label)}</button>)}</div>}
      {Object.entries(state.other_fx ?? {}).map(([currency, rate]) => <p key={currency}>{rate.error ?
        fundWords.fxUnavailable.replace("{currency}", currency) : [rate.source, rate.price, rate.as_of].join(" · ")}</p>)}
      {!!state.fx.error || state.fx.price == null ? <p>{text.fxMissing}</p> : !state.fx.fresh && <p className="signal-warning">{text.staleFx.replace("{date}", String(state.fx.as_of ?? "—"))}</p>}
      {message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
      {dirty && <p role="status">{text.unsaved}</p>}
      {state.errors.map((value, i) => <p role="alert" key={i}>{value} {text.failedTargetsExisting}</p>)}
      {plan && staleFunds.length > 0 && <p className="signal-warning">{text.stalePlan}</p>}
      {plan && state.partial && <p>{text.partial}</p>}
      <div className="rebalance-workflow">
      <nav className="rebalance-steps" aria-label={text.stepNavigation}>
        {(["holdings", "action", "performance"] as const).map(value => <button type="button" key={value} disabled={busy} aria-current={step === value ? "step" : undefined} onClick={() => setStep(value)}>{text.steps[value]}</button>)}
      </nav>
      <div className="rebalance-step-content">
      {planId && <button type="button" className="rebalance-plan-chip" onClick={openBuy}>{text.planChip} · {changed ? text.staleChip : text.currentChip}</button>}
      <div hidden={step !== "holdings"}>
      <div className="compare-plan-picker">
        <button type="button" ref={planPickerButton} className="rebalance-plan-chip" aria-expanded={planPickerOpen} aria-controls="compare-plan-options" disabled={busy || paused}
          onClick={() => setPlanPickerOpen(previous => !previous)}>{text.comparePlan.replace("{name}", portfolioName)}</button>
        {planPickerOpen && <div id="compare-plan-options" role="group" aria-label={text.choosePlan} onKeyDown={event => { if (event.key === "Escape") {setPlanPickerOpen(false); planPickerButton.current?.focus();} }}>
          {savedOrder(state.portfolios).map(item => <button type="button" className="btn btn-secondary" key={item.id} aria-pressed={portfolio === item.id} disabled={busy || paused} onClick={() => {
            setPlanPickerOpen(false); planPickerButton.current?.focus(); void action(() => refresh(item.id, false));
          }}>{item.name}</button>)}
          {state.portfolios.length <= 1 && <p className="holding-hint">{text.morePlans}</p>}
        </div>}
      </div>
      <section aria-label={text.holdings}><h2 ref={holdingsHeading} tabIndex={-1}>{text.holdings}</h2><p className="holding-hint">{text.editorCaption}</p>
        <div className="compact-holdings-scroll" role="region" aria-label={text.holdings} tabIndex={0}>
        <table className="compact-holdings-table" aria-label={text.holdings}><thead><tr>
          <th scope="col">{holdings.fund}</th><th scope="col" className="numeric">{holdings.value}</th><th scope="col" className="numeric">{holdings.units}</th>
          <th scope="col" className="numeric">{holdings.allocation}</th><th scope="col">{holdings.type}</th><th scope="col"><span className="visually-hidden">{holdings.rowActions}</span></th>
        </tr></thead><tbody>
          {rows.filter(row => !row.Remove).map(row => <HoldingEditorRow key={String(row.Security)} row={row} quote={state.quotes[String(row.Security)]} busy={busy} onEdit={edit} targets={targetFunds} instruments={state.instruments} portfolioName={portfolioName} allocation={state.comparison.find(item => item.id === row.Security)?.actual_display ?? "—"} role={roles[String(row.Security)]}
            onBlur={() => { const at = generation.current; void convert().catch(() => { if (at === generation.current) setError(text.validation); }); }} />)}
        </tbody></table></div>
        <details ref={fundPicker} onToggle={event => { const open = event.currentTarget.open; setFundPickerOpen(open); if (open) void loadCatalogue(); }}
          onKeyDown={event => { if (event.key === "Escape" && fundPickerOpen) { event.preventDefault(); closeFundPicker(); } }}><summary className="btn btn-secondary">{text.add}</summary>
          {!catalogue && !catalogueError && <p role="status">{text.loading}</p>}
          {catalogueError && <p role="alert">{catalogueError} <button className="btn btn-secondary" onClick={() => { setCatalogue(null); void loadCatalogue(); }}>{text.retry}</button></p>}
          {known && catalogue?.[known] && <p className="chosen-fund">{text.selected}<ActualFundLabel fund={catalogue[known]} /></p>}
          <button className="btn btn-secondary" disabled={busy || !known || !catalogue?.[known]} onClick={() => { const item=catalogue?.[known]; if (item) void action(() => add(item)); }}>{text.addSelected}</button>
          {fundPickerOpen && catalogue && <>
            <MetadataStatus state={metadata} />
            <fieldset className={pickerStyles.plainGroup} disabled={busy}>
              <SearchResults choices={results} selected={[known]} onSelect={setKnown} searchLabel={text.search} autoFocus browse
                filtersContent={([[text.market, marketFilter, setMarketFilter, text.markets], [text.currency, currencyFilter, setCurrencyFilter, text.currencies]] as const).map(([caption, value, change, choices]) =>
              <div className="fund-filters" role="group" aria-label={caption} key={caption}>
                <span>{caption}</span>{["", ...choices].map(option =>
                  <button type="button" className="btn btn-secondary" aria-pressed={value === option} key={option}
                    onClick={() => change(option)}>{option || text.all}</button>)}
              </div>)}
                details={key => <ChoiceDetails>
                  <FundFacts fund={metadata.value?.funds[key]} quoteCurrency={catalogue[key]?.currency} /></ChoiceDetails>} />
            </fieldset>
          </>}
          <details><summary>{text.notFound}</summary>
          <p>{text.customCaption}</p><label>{text.market}<select value={market} onChange={event => setMarket(event.target.value)}>{text.markets.map(value => <option key={value}>{value}</option>)}</select></label>
          <label>{text.identifier}<input value={identifier} onChange={event => setIdentifier(event.target.value)} /></label>
          <label>{text.currency}<select value={currency} onChange={event => setCurrency(event.target.value)}><option value="">{text.marketDefault}</option>{text.currencies.map(value => <option key={value}>{value}</option>)}</select></label>
          <button className="btn btn-secondary" disabled={busy} onClick={() => void action(async () => add(await request<Instrument>("/api/rebalance/security", { identifier, market, currency: currency || null })))}>{text.custom}</button>
          </details>
          {fundPickerOpen && <button type="button" className="btn btn-secondary" onClick={closeFundPicker}>{pickerWords.done}</button>}
        </details>
            <label>{text.cash}<input value={cash} inputMode="decimal" disabled={busy} onChange={event => { invalidate(true); setCash(event.target.value); }} /></label>
            {!!state.account.performance && <details><summary>{performanceWords.editFlow}</summary>
              <p>{performanceWords.editFlowHelp}</p><label>{performanceWords.editFlow}<input value={externalFlow} inputMode="decimal" disabled={busy}
                onChange={event=>{invalidate(true);setExternalFlow(event.target.value);}}/></label></details>}


            <button className="btn btn-primary" disabled={busy || paused} onClick={() => void action(async () => {
              const value = await editor(); setPreview(value);
              if (value.errors.length) setError(value.errors.join(" "));
              else if (!value.account) setError(text.validation);
              else await persist(value.account, false);
            })}>{text.save}</button>
      </section>
      <button type="button" className="btn btn-secondary" onClick={() => {setStep("action"); setActionTab("balance");}}>{text.nextAction}</button>
      </div>
      <div hidden={step !== "action"}>
      <section aria-label={text.generate} className="rebalance-action-section"><h2>{text.generate}</h2>
        <div className="rebalance-controls rebalance-controls-compact" role="group" aria-label={text.controls}>
          <div className="rebalance-control-fields">
            <label>{text.newMoney}<input value={money} inputMode="decimal" disabled={busy} onChange={event => { invalidate(); setMoney(event.target.value); }} /></label>
            <div className="allocation-mode"><span>{text.allocationMode}</span><div role="group" aria-label={text.allocationMode}>{Object.entries(text.allocationModes).map(([key, caption]) => <button type="button" className="btn btn-secondary" aria-pressed={state.allocation_mode === key} disabled={busy || paused} key={key} onClick={() => selectAllocationMode(key as AllocationMode)}>{caption}</button>)}</div></div>
          </div>
          {!state.portfolios.length && <p>{text.noPortfolio}</p>}
          {changed && <p>{text.changed}</p>}
          <button className="btn btn-primary" disabled={busy || paused || dirty || !state.ready} onClick={() => void action(async () => {
              const value = await request<{ plan: Plan; state: State }>("/api/rebalance/plan", args()); setState(value.state); setPlan(value.plan); setPlanId(value.plan.id); setChanged(false); setActionTab("buy");
            })}>{text.generate}</button>
        </div>
      </section>
      <div className="rebalance-action-tabs" role="tablist" aria-label={text.actionResults}>
        {actionTabs.map((value, index) => <button type="button" role="tab" key={value} id={`action-tab-${value}`} aria-controls={`action-panel-${value}`}
          aria-selected={actionTab === value} tabIndex={actionTab === value ? 0 : -1} onClick={() => setActionTab(value)}
          onKeyDown={event => {
            let next: number;
            if (event.key === "ArrowRight") next = (index + 1) % actionTabs.length;
            else if (event.key === "ArrowLeft") next = (index + actionTabs.length - 1) % actionTabs.length;
            else if (event.key === "Home") next = 0;
            else if (event.key === "End") next = actionTabs.length - 1;
            else return;
            event.preventDefault(); setActionTab(actionTabs[next]); document.getElementById(`action-tab-${actionTabs[next]}`)?.focus();
          }}>{text.actionTabs[value]}</button>)}
      </div>
      <div role="tabpanel" id="action-panel-balance" aria-labelledby="action-tab-balance" tabIndex={0} hidden={actionTab !== "balance"}>
      <CurrentAllocation state={state} />
      <section><h2>{text.rebalanceTotal}</h2><p>{fmt.cell(state.total_display,"value")}</p><h2>{text.fullTotal}</h2><p>{fmt.cell(state.full_total_display,"value")}</p>{state.full_total_ils === null && <p>{text.fullMissing}</p>}</section>
      <section><h2>{text.comparison}</h2><table className="rebalance-data-table"><thead><tr><th>{text.fund}</th><th>{text.target}</th><th>{text.actual}</th><th>{text.status}</th></tr></thead><tbody>
        {comparison.map(row => <tr key={row.id} className={row.companion_of ? "companion-row" : undefined}><td data-label={text.fund}>{state.instruments[row.id] ? <ActualFundLabel fund={{ ...state.instruments[row.id], label: row.Fund }} /> : row.Fund}{row.companion_of && <small className="companion-note">{row.Status === "Outside the rebalance" ? text.unmatchedCompanionNote : text.companionNote}</small>}</td><td data-label={text.target}>{row.target_display}</td><td data-label={text.actual}>{row.actual_display}</td><td data-label={text.status}>{row.Status === "Companion" ? text.companionStatus : row.Status}{isStale(row.id) && <small className="companion-note">{state.quotes[row.id]?.valuation_kind === "fund_nav" ? text.staleFundNav.replace("{date}", staleDate(row.id)).replace("{session}", String(state.quotes[row.id]?.expected_through ?? "—")) : text.stalePrice.replace("{date}", staleDate(row.id))}</small>}</td></tr>)}</tbody></table>{state.overweight && <p>{text.overweight}</p>}</section>
      </div>
      <div role="tabpanel" id="action-panel-sell" aria-labelledby="action-tab-sell" tabIndex={0} hidden={actionTab !== "sell"}>
        <section><h2>{text.sellTitle}</h2><p>{text.sellCaption}</p>
        {dirty || !state.portfolio_id || state.errors.length > 0 ? <p role="status">{text.sellUnavailable}</p> : <>
          {!sellRows.length && <p>{text.noSells}</p>}
          {!!sellRows.length && <table className="rebalance-data-table" aria-label={text.sellTitle}><thead><tr><th>{text.fund}</th><th>{text.action}</th><th>{text.sellUnits}</th></tr></thead><tbody>
            {sellRows.map(row => <tr key={row.id}><td data-label={text.fund}><ActualFundLabel fund={state.instruments[row.id]} /></td><td data-label={text.action}>{text.sellAction}</td><td data-label={text.sellUnits}>{fmt.cell(row.before_units, "units")}</td></tr>)}
          </tbody></table>}
          {!!pendingRows.length && <div><h3>{text.needsReview}</h3><p>{text.replacementReview}</p>
            <table className="rebalance-data-table" aria-label={text.needsReview}><thead><tr><th>{text.fund}</th><th>{text.action}</th><th>{text.currentUnits}</th></tr></thead><tbody>
              {pendingRows.map(row => <tr key={row.id}><td data-label={text.fund}><ActualFundLabel fund={state.instruments[row.id]} /></td><td data-label={text.action}>{text.pendingReplacement}</td><td data-label={text.currentUnits}>{fmt.cell(row.before_units, "units")}</td></tr>)}
            </tbody></table>
          </div>}
          {!!keepRows.length && <details><summary>{text.keepSummary.replace("{count}", String(keepRows.length))}</summary>
            <table className="rebalance-data-table" aria-label={text.keepAction}><thead><tr><th>{text.fund}</th><th>{text.currentUnits}</th></tr></thead><tbody>
              {keepRows.map(row => <tr key={row.id}><td data-label={text.fund}><ActualFundLabel fund={state.instruments[row.id]} />{holdingMarker(row.id) && <small className="companion-note">{holdingMarker(row.id)}</small>}</td><td data-label={text.currentUnits}>{fmt.cell(row.before_units, "units")}</td></tr>)}
            </tbody></table>
          </details>}
        </>}
        <button type="button" className="btn btn-secondary" onClick={() => setStep("holdings")}>{text.backHoldings}</button>
        <button type="button" className="btn btn-primary" onClick={openBuy}>{text.nextBuy}</button>
        </section>
      </div>
      <div role="tabpanel" id="action-panel-buy" aria-labelledby="action-tab-buy" tabIndex={0} hidden={actionTab !== "buy"}>
      <p>{text.buyCaption}</p>
      {!plan && <p>{changed ? text.changed : text.buyEmpty}</p>}
      {plan && <section><h2>{text.buyList}</h2><table className="rebalance-data-table"><thead><tr><th>{text.fund}</th><th>{plan.orders.some(order => typeof order.units === "string") ? holdings.units : text.wholeUnits}</th><th>{text.estimated}</th></tr></thead><tbody>
        {plan.orders.map(order => <tr key={order.id}><td data-label={text.fund}><ActualFundLabel fund={state.instruments[order.id]} />{isStale(order.id) && <small className="companion-note">{text.staleOrder.replace("{date}", staleDate(order.id))}</small>}</td><td data-label={text.wholeUnits}>{typeof order.units === "string" ? order.units : fmt.number(order.units)}</td><td data-label={text.estimated}>{fmt.cell(order.estimated_ils,"cost")}</td></tr>)}</tbody></table>
        {state.allocation_mode === "biggest_gap_first" && plan.orders.length === 1 && <p>{text.singleOrder}</p>}{!plan.orders.length && <p>{text.emptyPlan}</p>}<p>{text.leftover}: {fmt.cell(plan.leftover_ils,"cash")}</p>
        {!!plan.orders.length && <button className="btn btn-secondary" disabled={busy || paused} onClick={() => { setRecording(true); setAck(false); setConfirmed(Object.fromEntries(plan.orders.map(order => [order.id, { units: "0", paid_ils: "0" }]))); }}>{text.record}</button>}
        {recording && <section><h3>{text.record}</h3><p>{text.recordCaption}</p>{staleFunds.length > 0 && <p className="signal-warning">{text.staleRecord}</p>}{plan.orders.map(order => <div className="record-order" key={order.id}><p><ActualFundLabel fund={state.instruments[order.id]} />{isStale(order.id) && <> — {text.staleOrder.replace("{date}", staleDate(order.id))}</>}</p>
          <label>{text.bought}<input inputMode={typeof order.units === "string" ? "decimal" : "numeric"} value={confirmed[order.id]?.units ?? "0"} disabled={busy} onChange={event => setConfirmed(previous => ({ ...previous, [order.id]: { ...previous[order.id], units: event.target.value } }))} /></label>
          <label>{text.paid}<input inputMode="decimal" value={confirmed[order.id]?.paid_ils ?? "0"} disabled={busy} onChange={event => setConfirmed(previous => ({ ...previous, [order.id]: { ...previous[order.id], paid_ils: event.target.value } }))} /></label></div>)}
          <label><input type="checkbox" checked={ack} disabled={busy} onChange={event => setAck(event.target.checked)} />{text.acknowledge}</label>
          <button className="btn btn-secondary" disabled={busy || paused || !ack} onClick={() => void action(async () => { const value = await request<{ account: Account }>("/api/rebalance/record", {
            ...args(), plan, acknowledge: ack, confirmations: plan.orders.map(order => ({ id: order.id, ...confirmed[order.id] })) }); await persist(value.account, true); })}>{text.done}</button>
          <button className="btn btn-secondary" disabled={busy} onClick={() => setRecording(false)}>{text.cancel}</button></section>}
      </section>}
      </div>
      <div role="tabpanel" id="action-panel-details" aria-labelledby="action-tab-details" tabIndex={0} hidden={actionTab !== "details"}>
      <DataSignals state={state} plan={plan} paused={paused} />
      </div>
      </div>
      <div hidden={step !== "holdings"}>
          <details><summary>{text.advanced}</summary>
            <button className="btn btn-secondary" disabled={busy} onClick={() => { if (!dirty || window.confirm(text.reloadConfirm)) void action(load); }}>{text.reload}</button>
            <p>{text.automaticCaption}</p>
            <button className="btn btn-secondary" disabled={busy || paused} onClick={() => void action(convert)}>{text.previewAction}</button>
            {preview && <section><h3>{text.preview}</h3>{preview.errors.map((value, index) => <p role="alert" key={index}>{value}</p>)}
              <table className="preview-table"><thead><tr>{Object.keys(preview.preview[0] ?? {}).map(key => <th key={key}>{key}</th>)}</tr></thead>
                <tbody>{preview.preview.map((row, index) => <tr key={index}>{Object.entries(row).map(([key,value]) => <td key={key}>{show(value,key)}</td>)}</tr>)}</tbody></table></section>}

            <details><summary>{text.fx}</summary><p>{text.fxCaption}</p><label>{text.fxRate}<input value={fx} inputMode="decimal" disabled={busy} onChange={event => { invalidate(true); setFx(event.target.value); }} /></label>
              <label>{text.fxDate}<input type="date" value={fxDate} disabled={busy} onChange={event => { invalidate(true); setFxDate(event.target.value); }} /></label></details>


        <button className="btn btn-secondary" disabled={busy || paused} onClick={() => void action(() => refresh())}>{text.refresh}</button>
      </details>
      </div>
      {step === "performance" && <HoldingsPerformance accountHash={state.account_hash} disabled={busy||paused||dirty} onBusyChange={value => {setBusy(value);if(value)clearSavedRebalance(userId);}} onUpdated={load}/>}
      </div></div>
    </>}
    <footer>{text.neverOrders}</footer>
  </main>;
}
