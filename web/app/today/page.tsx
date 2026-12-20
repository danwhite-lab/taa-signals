"use client";

import { useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import Markdown from "react-markdown";
import text from "../../content/today.json";
import { registryMessage, registryResponseMessage } from "../../lib/my-funds-errors";
import { authorizedResponse, ApiError } from "../../lib/api";
import * as fmt from "../../lib/format";
import { SignedInUserContext } from "../../components/AuthGate";
import { readSavedToday, completeToday, completePreview, savePreview, displayablePreview, displayableToday, loadedTodayTime, loadedBeforeToday } from "../../lib/today-local-result";
import { activePortfolio, activateDeviceUser, syncPortfolio, scopeEvent, readDeviceResult, saveDeviceResult, type ResultScope } from "../../lib/device-results";
import StrategyHealth from "../../components/StrategyHealth";
import HoldingsPerformance from "../../components/HoldingsPerformance";
import HistorySources, { type HistorySleeve } from "./history-sources";
import { fundName, loadPickerMetadata, modelCaption, type Metadata } from "../../lib/picker-display";
import styles from "./today.module.css";

type Allocation = { name: string; security_number: string | null; weight_text: string | null };
type Signal = { execution_pending?: boolean; signal_details?: Record<string, string>; display_name?: string; label: string | null; weight_text: string | null; holding_display: Allocation[]; regime: string | null; status_code: "ok" | "check_data" | "not_ready" | "unavailable"; holding: string | null; status: string | null; error_code: string | null };
type Comparison = { id: string; Fund: string; "Target %": number | null; "Actual %": number | null; "Gap (₪)": number | null; Status: string; price_as_of?: string | null; price_fresh?: boolean };
type Action = { id: string; fund: string; amount_text: string; direction: "buy" | "over"; moved_here: string[] };
type Estimate = {id:string;fund:string;amount_text:string|null;direction:"buy"|"over"|null;price_as_of:string|null;reason_code:keyof typeof text.estimateReasons|null};
type Preview = { label: string | null; allocation: string | null; allocation_display?: Allocation[]; kind?: keyof typeof text.previewKinds | null; change: "yes" | "no" | null; price_as_of: string | null; reason: string | null; error_code: string | null };
type Today = { estimates?:Estimate[]; has_default: boolean; has_holdings: boolean; caption: string | null; issues: string[]; signals: Signal[]; comparison: Comparison[] | null; actions: Action[]; action_notice: keyof typeof text.actionNotices | null; pot_total: number | null;
  monthly_action: "changed" | "unchanged" | "unavailable"; latest_caption: string | null; stale: boolean;
  previews: Preview[]; preview_caption: string | null; warnings: string[];
  public_sleeves: HistorySleeve[]; timing: unknown };

const issue = (key: string | null) => key ? (text.errors as Record<string, string>)[key] ?? text.unavailable : null;
const requestError = (status: number) => (text.requestErrors as Record<string, string>)[String(status)] ?? `${text.httpError} (${status}). ${text.unchanged}`;
const sleeveName = (label: string | null) => label ? modelCaption(label) : text.unavailable;
class DisplayFailure extends Error {}
const failureReason = (failure: unknown) => failure instanceof DisplayFailure ? failure.message
  : failure instanceof ApiError ? requestError(failure.status) : text.requestError;
async function httpFailure(response: Response) {
  let reason=requestError(response.status);
  // Never display an arbitrary proxy/SDK error body.
  try {
    const body=await response.json();
    if(typeof body.detail === "string" && Object.hasOwn(text.requestDetails,body.detail))
      reason=(text.requestDetails as Record<string,string>)[body.detail];
    else if(response.status===503) reason=registryMessage(body.detail) ?? reason;
  } catch { /* Keep the HTTP reason for HTML and unreadable bodies. */ }
  return text.httpFailure.replace("{status}",String(response.status)).replace("{reason}",reason);
}
const signalAwaitingPrice=(row:Signal)=>row.execution_pending===true && !row.error_code && row.holding_display.length>0;
function incompleteReason(next: Today) {
  const notices=next.signals.filter(row=>row.status_code!=="ok" || row.error_code).map(row=>
    (signalAwaitingPrice(row) ? text.sleeveSignalReady : row.status_code==="not_ready" ? text.sleeveNotReady : text.sleeveUnavailable)
      .replace("{sleeve}",row.display_name ?? sleeveName(row.label))
      .replace("{reason}",signalAwaitingPrice(row) ? text.executionPending : issue(row.error_code) ?? row.status ?? text.missingSignalReason));
  notices.push(...next.issues.map(key=>issue(key) ?? text.incompleteResult));
  if(next.action_notice && ["cannot_price","valuation_failed"].includes(next.action_notice)
      && !(next.action_notice==="cannot_price" && next.signals.some(signalAwaitingPrice))) notices.push(text.actionNotices[next.action_notice]);
  return notices.join(" ") || text.incompleteResult;
}
const fullFundName = (part: Allocation) =>
  part.security_number ? fundName(`TASE:${part.security_number}`, part.name) : part.name;
const fundInfo = (part: Allocation, metadata?: Metadata) =>
  part.security_number ? metadata?.funds[`TASE:${part.security_number}`] : undefined;
const shortFundName = (part: Allocation, metadata?: Metadata) => fundInfo(part, metadata)?.ticker || fullFundName(part);
const shortSleeveName = (label: string | null, display?: string) => display ?? sleeveName(label).split(" · ")[0];
const allocationLabel = (parts: Allocation[] | undefined, metadata?: Metadata) =>
  parts?.map(part => [shortFundName(part, metadata), part.weight_text].filter(Boolean).join(" ")).join(" + ");

function FundDetails({parts, metadata}: {parts: Allocation[]; metadata?: Metadata}) {
  return <ul className={styles.fundDetails}>{parts.map((part, index) => {
    const info = fundInfo(part, metadata);
    return <li key={index}>{info?.full_name || part.name}{part.weight_text && ` · ${part.weight_text}`}
      {part.security_number && <small className={styles.secondary}>{text.securityNumber} {part.security_number}</small>}
    </li>;
  })}</ul>;
}

function TargetBar({signals, metadata}: {signals:Signal[]; metadata?:Metadata}) {
  // Current display weights are rounded. Show the combined bar only for full,
  // single-fund sleeves so it never suggests invented split-fund weights.
  const totals = new Map<string, {name:string;weight:number}>();
  for (const row of signals) {
    const [part] = row.holding_display;
    if (row.holding_display.length !== 1 || !part || part.weight_text || !row.weight_text?.endsWith("%")) return null;
    const weight = Number(row.weight_text.slice(0,-1));
    if (!Number.isFinite(weight) || weight <= 0) return null;
    const key = part.security_number ? `TASE:${part.security_number}` : part.name;
    totals.set(key,{name:shortFundName(part,metadata),weight:(totals.get(key)?.weight ?? 0)+weight});
  }
  const parts = [...totals.values()];
  const total = parts.reduce((sum, part)=>sum+part.weight,0);
  if (total < 99.949 || total > 100.051) return null;
  return <div className={styles.target}>
    <div className={styles.targetBar} aria-hidden="true">{parts.map(({weight},index)=><span key={index} style={{flexGrow:weight}} />)}</div>
    <ul className={styles.targetLegend} aria-label={text.strategyTargets}>{parts.map(({name,weight},index)=>
      <li key={index}><span aria-hidden="true" />{name} · {fmt.number(weight)}%</li>)}</ul>
  </div>;
}

function TodayView({ userId, portfolio, scopeReady, metadataBusy, refreshVersion, mainRefresh, scopeError, beforeRefresh }: {
  userId: string | null; portfolio: string | null; scopeReady: boolean; metadataBusy: boolean;
  refreshVersion: number; mainRefresh: () => void; scopeError: string; beforeRefresh: () => Promise<boolean>;
}) {
  const savedScope: ResultScope | undefined = userId && portfolio ? {userId,portfolio} : undefined;
  const [metadata,setMetadata] = useState<Metadata>();
  useEffect(() => {
    let active=true;
    void loadPickerMetadata().then(result=>{if(active)setMetadata(result);}).catch(()=>{});
    return ()=>{active=false;};
  }, []);
  const [saved] = useState(() => readSavedToday<Today>(userId));
  const [value, setValue] = useState<Today | null>(saved?.result ?? null);
  const [loadedAt, setLoadedAt] = useState<string | null>(saved?.loadedAt ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const [savedPreview] = useState(() => readDeviceResult<Today>(savedScope,"preview",completePreview));
  const [previewValue,setPreviewValue] = useState<Today | null>(savedPreview?.result ?? null);
  const [previewTime,setPreviewTime] = useState<string | null>(savedPreview?.loadedAt ?? null);
  const [previewError,setPreviewError] = useState("");
  const [previewBusy,setPreviewBusy] = useState(false), [previewLoaded,setPreviewLoaded] = useState(!!savedPreview);
  const previewQueued=useRef(false), mounted=useRef(true);
  const previewFlight = useRef(false), previewPanel = useRef<HTMLDetailsElement>(null);
  const refreshSeen = useRef(0), initialLoad = useRef(false);
  const generation = useRef(0);
  const live = useRef(false);
  async function preview(force = false) {
    if(!mounted.current || !scopeReady || (!force && previewLoaded)) return;
    if(previewFlight.current){if(force)previewQueued.current=true;return;}
    const current=generation.current; previewFlight.current=true; setPreviewBusy(true); setPreviewError("");
    try {
      const response=await authorizedResponse(`/api/today?preview=true${force || live.current ? "&live=true" : ""}`);
      if(!response.ok) throw new DisplayFailure(await httpFailure(response));
      const next=await response.json().catch(()=>{throw new DisplayFailure(text.invalidResponse);}) as Today;
      if(!displayablePreview(next)) throw new DisplayFailure(text.previewRefreshFailed);
      if(mounted.current && current===generation.current){
        setPreviewValue(next); setPreviewTime(savePreview(savedScope,next)); setPreviewLoaded(true);
      }
    } catch (failure) { if(current===generation.current)setPreviewError(failureReason(failure)); }
    finally {previewFlight.current=false;if(mounted.current && current===generation.current){setPreviewBusy(false);if(previewQueued.current){previewQueued.current=false;void preview(true);}}}
  }
  async function load(forceLive = false) {
    if (inFlight.current) return;
    live.current = forceLive;
    inFlight.current = true; setBusy(true); setError("");
    try {
      const response = await authorizedResponse(`/api/today?preview=false${forceLive ? "&live=true" : ""}`);
      if (!response.ok) {
        setError(await httpFailure(response)); return;
      }
      try {
        const next = await response.json() as Today;
        if(!mounted.current)return;
        if(!displayableToday(next)) throw new Error(text.invalidResponse);
        setValue(next);
        if(completeToday(next)) setLoadedAt(saveDeviceResult(savedScope,"today",next,completeToday));
      }
      catch { throw new ApiError(-1, text.invalidResponse); }
    } catch (failure) {
      setError(failureReason(failure));
    }
    finally { inFlight.current = false; setBusy(false); }
  }
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(() => {
    if (!scopeReady) return;
    if (refreshVersion > refreshSeen.current) {
      refreshSeen.current=refreshVersion; initialLoad.current=true;
      void load(true); void preview(true);
    } else if (!saved && !initialLoad.current) { initialLoad.current=true; void load(); }
  }, [scopeReady,refreshVersion]);
  useEffect(() => { if (scopeReady && previewPanel.current?.open && !previewLoaded) void preview(); }, [scopeReady]);
  const shownPreview=previewValue ?? value;
  const currentComplete=completeToday(value);
  const previewRows = shownPreview?.previews ?? [];
  const previewBaseline = (row: Preview) => !shownPreview?.stale && row.label !== null
    ? shownPreview?.signals.find(signal => signal.label === row.label && signal.status_code === "ok"
        && !signal.execution_pending && !signal.error_code && signal.holding_display.length > 0)
    : undefined;
  const isQuiet = (row: Preview) => !!previewBaseline(row) && row.change === "no" && !!row.price_as_of &&
    !!row.allocation_display?.length && !row.error_code && !row.reason && !row.kind;
  const unchanged = previewRows.filter(isQuiet);
  const quietRows = unchanged.length;
  const onlyExecutionPending=value && value.issues.length===0 && value.signals.some(signalAwaitingPrice)
    && value.signals.every(row=>!row.error_code && (row.status_code==="ok" || signalAwaitingPrice(row)));
  const actionMessage=onlyExecutionPending ? text.executionPlanPending : text.actions.unavailable;
  return <main className="today-page"><h1>{text.title}</h1>
    <button className="btn btn-primary" disabled={busy || metadataBusy} onClick={mainRefresh}>{text.refresh}</button>
    {(busy || (!value && metadataBusy)) && <p role="status">{text.loading}</p>}{scopeError && <p role="alert">{scopeError}</p>}{error && <p role="alert">{error}</p>}
    {value && (!value.has_default ? <div className="signal-info"><Markdown>{text.setup}</Markdown></div> : <>
      {value.caption && <p className="signal-caption">{value.caption}</p>}
      {value.issues.map((key, i) => <p role="alert" key={i}>{issue(key)}</p>)}
      {!currentComplete && <p role={value.signals.some(row=>row.status_code==="unavailable" || row.error_code) ? "alert" : "status"}>{incompleteReason(value)}</p>}
      {!currentComplete && <p role="status">{text.partialResult}</p>}
      <div className={styles.signalGrid}>
        <section className={styles.signalPanel} aria-label={text.sleeveSignals}>
          <h2>{currentComplete && !value.stale ? text.holdThisMonth : text.sleeveSignals}</h2>
          <div className={styles.monthlyStatus}>
            {!currentComplete ? <p className="today-action">{actionMessage}</p> :
              value.monthly_action === "unchanged" && <p className="today-action today-action-unchanged">{text.actions.unchanged}</p>}
            {value.latest_caption && <p>{fmt.text(value.latest_caption)}</p>}
            {loadedAt && <p>{(currentComplete ? text.loaded : text.lastCompleteLoaded).replace("{time}", loadedTodayTime(loadedAt))}{loadedBeforeToday(loadedAt) && ` ${text.refreshSaved}`}</p>}
            {value.stale && <p className="signal-warning">{text.staleWarning}</p>}
          </div>
          {currentComplete && !value.stale && <TargetBar signals={value.signals} metadata={metadata}/>}
          <ul className={styles.signalList}>{value.signals.map((row, i) => {
            const display = row.display_name ?? sleeveName(row.label);
            const hasFunds = !!row.holding_display?.length;
            return <li key={i} className={styles.signalRow}>
              <div className={styles.signalHeading}><h3>{shortSleeveName(row.label,row.display_name)}</h3><span>{row.weight_text ?? text.dash}</span></div>
              <strong className={styles.ticker}>{allocationLabel(row.holding_display,metadata) || text.unavailable}</strong>
              {signalAwaitingPrice(row) ? <p className="signal-warning">{text.executionPending}</p> :
                row.status_code !== "ok" && <p>{row.status_code === "check_data" ? text.checkData : row.status_code === "not_ready" ? text.notReady : text.unavailable}
                  {(row.error_code || row.status) && <small className={styles.secondary}>{issue(row.error_code) ?? row.status}</small>}</p>}
              {row.regime && <small className={styles.secondary}>{row.regime}</small>}
              {(hasFunds || row.signal_details || display !== shortSleeveName(row.label,row.display_name)) && <details>
                <summary>{text.details}</summary>
                {display !== shortSleeveName(row.label,row.display_name) && <p>{display}</p>}
                {hasFunds && <FundDetails parts={row.holding_display} metadata={metadata}/>}
                {row.signal_details && <><strong>{text.signalInputs}</strong><dl>
                  {Object.entries(row.signal_details).map(([label, detail]) => <div key={label}><dt>{label}</dt><dd>{detail}</dd></div>)}
                </dl></>}
              </details>}
            </li>;
          })}</ul>
        </section>
        <section className={styles.signalPanel} aria-label={text.preview}>
          <details ref={previewPanel} className={styles.previewPanel} onToggle={event=>{if(event.currentTarget.open)void preview();}}>
            <summary><span>{text.preview}</span></summary>
            <div className={styles.previewToolbar}>
              <button className="btn btn-secondary" aria-label={text.refreshPreview} disabled={previewBusy || !scopeReady} onClick={() => void beforeRefresh().then(ok=>{if(ok)void preview(true);}).catch(failure=>setPreviewError(failureReason(failure)))}>{text.refresh}</button>
              {previewTime && <p className={styles.secondary}>{(previewError || loadedBeforeToday(previewTime) ? text.previousPreview : text.loaded)
                .replace("{time}", loadedTodayTime(previewTime))}</p>}
            </div>
            {previewError && <p role="alert">{previewError}</p>}
            {previewBusy && <p role="status">{text.previewLoading}</p>}
            <ul className={styles.signalList}>{previewRows.map((row, i) => {
              if(isQuiet(row)) return null;
              const current = previewBaseline(row);
              const prior = allocationLabel(current?.holding_display,metadata);
              const projected = row.price_as_of && !row.error_code ? allocationLabel(row.allocation_display,metadata) : undefined;
              const hasFunds = !!projected && !!row.allocation_display?.length;
              const nonTiming = row.kind === "always_held" || row.kind === "daily_signals";
              return <li key={i} className={styles.signalRow}>
                <div className={styles.signalHeading}><h3>{shortSleeveName(row.label,current?.display_name)}</h3>
                  {projected && (row.change === "yes" || !prior) && <span className={styles.previewBadge}>{prior ? text.possibleChange : text.projectedAllocation}</span>}</div>
                {projected ? <strong className={styles.ticker}>{row.change === "yes" && prior && prior !== projected && <><span className={styles.secondaryInline}>{prior}</span><span aria-label=" to "> → </span></>}<span>{projected}</span></strong> :
                  nonTiming && !row.error_code ? <p>{text.previewKinds[row.kind!]}</p> :
                  <p>{text.previewKinds.no_preview}
                    {(row.error_code || row.reason) && <small className={styles.secondary}>{issue(row.error_code) ?? row.reason}</small>}
                  </p>}
                {projected && row.price_as_of && <p className={styles.secondary}>{text.priceThrough}: {fmt.date(row.price_as_of)}</p>}
                {hasFunds && <details><summary>{text.details}</summary><p>{sleeveName(row.label)}</p><FundDetails parts={row.allocation_display!} metadata={metadata}/></details>}
              </li>;
            })}</ul>
            {quietRows > 0 && <details className={styles.unchanged}><summary>{text.unchangedSleeves.replace("{count}",String(quietRows))}</summary>
              <ul className={styles.signalList}>{unchanged.map((row,i)=><li key={i} className={styles.signalRow}>
                <h3>{shortSleeveName(row.label)}</h3><p>{allocationLabel(row.allocation_display,metadata)}</p>
                <p className={styles.secondary}>{text.priceThrough}: {fmt.date(row.price_as_of!)}</p>
                <details><summary>{text.details}</summary><p>{sleeveName(row.label)}</p><FundDetails parts={row.allocation_display!} metadata={metadata}/></details>
              </li>)}</ul>
            </details>}
            {shownPreview?.preview_caption && <p className={styles.secondary}>{fmt.text(shownPreview.preview_caption)}</p>}
          </details>
        </section>
      </div>
    </>)}
    <HoldingsPerformance compact refreshVersion={refreshVersion}/>
    {value?.has_default && <>
      <section><h2>{text.whatToDo}</h2>{!value.has_holdings ? <p className="signal-warning"><Link href="/rebalance-holdings/">{text.noHoldings}</Link></p> : !currentComplete ? <p>{actionMessage}</p> : <>
        {value.action_notice && <p>{text.actionNotices[value.action_notice]}</p>}
        {value.actions.length > 0 && <div className={`signal-table-scroll ${styles.actions}`}>
          <table aria-label={text.whatToDo}>
            <thead><tr><th>{text.fund}</th><th>{text.securityNumber}</th><th>{text.buy}</th><th>{text.aboveTarget}</th></tr></thead>
            <tbody>{value.actions.map(row => <tr key={row.id}>
              <td>{fundName(row.id, row.fund)}{row.moved_here.length > 0 && <small className={styles.secondary}>
                {text.movedHere.replace("{sleeves}", () => row.moved_here.map(modelCaption).join(", "))}
              </small>}</td>
              <td>{row.id.split(":")[1] ?? text.noSecurityNumber}</td>
              <td>{row.direction === "buy" ? row.amount_text : text.dash}</td>
              <td>{row.direction === "over" ? row.amount_text : text.dash}</td>
            </tr>)}</tbody>
          </table>
        </div>}
        {value.pot_total !== null && <p>{text.potTotal.replace("{amount}", fmt.number(value.pot_total, true))}</p>}
        {value.comparison && <details><summary>{text.fullComparison}</summary><div className="signal-table-scroll today-sleeve-table"><table aria-label={text.fullComparison}><thead><tr><th>{text.fund}</th><th>{text.securityNumber}</th><th>{text.target}</th><th>{text.now}</th><th>{text.gap}</th><th>{text.priceDate}</th></tr></thead><tbody>
          {value.comparison.map(row => <tr key={row.id}><td>{fundName(row.id, row.Fund)}</td><td>{row.id.split(":")[1] ?? text.noSecurityNumber}</td><td>{row["Target %"] === null ? text.dash : fmt.percent(row["Target %"])}</td><td>{row["Actual %"] === null ? text.dash : fmt.percent(row["Actual %"])}</td><td>{row["Gap (₪)"] === null ? text.cannotPrice : fmt.number(row["Gap (₪)"], true)}</td><td>{row.price_as_of && !row.price_fresh ? fmt.date(row.price_as_of) : text.dash}</td></tr>)}
        </tbody></table></div></details>}</>}</section>
      {!!value.estimates?.length && <section><h2>{text.estimatedTrades}</h2><p>{text.estimateRecording}</p>
        <div className="signal-table-scroll"><table aria-label={text.estimatedTrades}>
          <thead><tr><th>{text.fund}</th><th>{text.securityNumber}</th><th>{text.buy}</th><th>{text.aboveTarget}</th><th>{text.priceDate}</th></tr></thead>
          <tbody>{value.estimates.map(row=><tr key={row.id}>
            <td>{fundName(row.id,row.fund)}</td><td>{row.id.split(":")[1] ?? text.noSecurityNumber}</td>
            <td>{row.direction==="buy" ? row.amount_text : text.dash}</td><td>{row.direction==="over" ? row.amount_text : text.dash}</td>
            <td>{row.price_as_of && <div>{text.estimateLabel.replace("{date}",fmt.date(row.price_as_of))}</div>}
              {row.reason_code && <div>{text.estimateReasons[row.reason_code]}</div>}</td>
          </tr>)}</tbody>
        </table></div>
      </section>}
      {value.signals.some(row => /^(Century Momentum|Inflation Compass)/.test(row.label ?? "")) && <StrategyHealth automatic compact savedScope={savedScope} deviceResults deferLoad={!scopeReady} refreshVersion={refreshVersion} beforeRefresh={beforeRefresh} />}
      <HistorySources sleeves={value.public_sleeves} />
      {value.warnings.map((warning, i) => <p key={i} className="signal-source-note">{warning}</p>)}
      <footer>{text.footer}</footer>
    </>}
  </main>;
}

function ScopedToday({userId}:{userId:string|null}) {
  const [portfolio,setPortfolio]=useState(()=>userId ? activePortfolio(userId) : null);
  const [ready,setReady]=useState(!userId), [checking,setChecking]=useState(!!userId);
  const [refreshVersion,setRefreshVersion]=useState(0), [scopeError,setScopeError]=useState("");
  const alive=useRef(true), scopeRef=useRef(portfolio);
  function applyScope(next:string|null){
    if(scopeRef.current!==next){scopeRef.current=next;setRefreshVersion(0);}
    setPortfolio(next);
  }
  async function checkPortfolio() {
    if (!userId) return null;
    try {
      const response=await authorizedResponse("/api/portfolios");
      if(!response.ok) throw new DisplayFailure(await httpFailure(response));
      let next;
      try {const list=await response.json();if(!alive.current)return null;next=syncPortfolio(userId,list);}
      catch {throw new DisplayFailure(text.portfolioInvalid);}
      applyScope(next);return next;
    } catch(failure) {throw new DisplayFailure(text.portfolioFailure.replace("{reason}",failureReason(failure)));}
  }
  useEffect(()=>{
    alive.current=true;
    const update=()=>{if(userId)applyScope(activePortfolio(userId));};
    if(userId){activateDeviceUser(userId);void checkPortfolio().catch(failure=>{if(alive.current)setScopeError(failureReason(failure));}).finally(()=>{if(alive.current){setReady(true);setChecking(false);}});}
    window.addEventListener(scopeEvent,update); window.addEventListener("storage",update);
    return ()=>{alive.current=false;window.removeEventListener(scopeEvent,update);window.removeEventListener("storage",update);};
  },[]);
  async function refreshAll() {
    setChecking(true);setScopeError("");
    try { await checkPortfolio();if(alive.current){setReady(true);setRefreshVersion(v=>v+1);} }
    catch (failure) {if(alive.current)setScopeError(failureReason(failure));}
    finally {if(alive.current)setChecking(false);}
  }
  return <TodayView key={portfolio ?? "unverified"} userId={userId} portfolio={portfolio} scopeReady={ready}
    metadataBusy={checking} refreshVersion={refreshVersion} mainRefresh={()=>void refreshAll()} scopeError={scopeError} beforeRefresh={async()=>{
      try {const next=await checkPortfolio();setScopeError("");return alive.current && next===portfolio;}
      catch(failure){if(alive.current)setScopeError(failureReason(failure));return false;}
    }}/>
}

export default function TodayPage() {
  const userId=useContext(SignedInUserContext);
  return <ScopedToday key={userId ?? "signed-out"} userId={userId}/>;
}
