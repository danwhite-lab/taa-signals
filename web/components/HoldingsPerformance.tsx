"use client";

import { useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { authorizedResponse } from "../lib/api";
import { SignedInUserContext } from "./AuthGate";
import * as fmt from "../lib/format";
import words from "../content/performance.json";
import styles from "./holdings-performance.module.css";

type Period = {since:string;gain_ils:number;return:number|null;annualised:number|null;net_flow_ils:number};
type Summary = {started:boolean;unavailable?:string;as_of?:string;value_ils?:number;overall?:Period;this_month?:(Period & {since_date:string})|null;last_trade?:Period|null;
  holdings?:{id:string;label:string;value_ils:number;price_date:string|null;overall:Period;this_month?:Period|null;last_trade:Period|null}[]};
type Reply = {performance:Summary;account_hash:string;workspace_revision:number};
const money=(value:number|undefined)=>value===undefined ? words.unknown : words.money.replace("{value}",fmt.number(value,true));
const percent=(value:number|null|undefined)=>value==null ? words.unknown : fmt.percent(value);
const signedChange=(value:number,formatted:string)=> {
  if(!Number.isFinite(value))return words.unknown;
  if(!/[1-9]/.test(formatted))return formatted.replace(/[-−]/, '');
  const unsigned=formatted.replace(/[-−]/, '');
  return value > 0 ? `+${unsigned}` : value < 0 ? `−${unsigned}` : unsigned;
};
function ChangeFigure({value,formatted,emphasis=false}:{
  value:number;formatted:string;emphasis?:boolean;
}) {
  const display=signedChange(value,formatted);
  const tone=display.startsWith('+') ? styles.positive : display.startsWith('−') ? styles.negative : styles.neutral;
  return <span className={emphasis ? `${tone} ${styles.changePercent}` : tone}>{display}</span>;
}
function ChangeValues({item,summary=false}:{item:Period;summary?:boolean}) {
  return <><ChangeFigure value={item.gain_ils} formatted={money(item.gain_ils)}/>
    {item.return != null && <>{summary ? ' (' : ' · '}<ChangeFigure value={item.return} formatted={percent(item.return)} emphasis/>{summary && ')'}</>}</>;
}
const monthFormat = new Intl.DateTimeFormat('en-GB', {timeZone:'Asia/Jerusalem',year:'numeric',month:'2-digit'});
function currentMonth() {
  const parts = monthFormat.formatToParts(new Date(Date.now()));
  return `${parts.find(p=>p.type==='year')?.value}-${parts.find(p=>p.type==='month')?.value}`;
}

export default function HoldingsPerformance({compact=false,accountHash,refreshVersion=0,disabled=false,onUpdated,onBusyChange}:{
  compact?:boolean;accountHash?:string;refreshVersion?:number;disabled?:boolean;onUpdated?:()=>Promise<void>;onBusyChange?:(busy:boolean)=>void;
}) {
  const userId=useContext(SignedInUserContext);
  const [reply,setReply]=useState<Reply|null>(null),[error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const alive=useRef(true),flight=useRef(false),seen=useRef(refreshVersion);
  async function call(body?:unknown){
    const response=await authorizedResponse('/api/holdings-performance',body===undefined ? {} : {method:'POST',body:JSON.stringify(body)});
    if(!response.ok)throw new Error(response.status===409 ? words.conflict : words.error);
    const next=await response.json() as Reply;
    if(typeof next.performance?.started!=="boolean" || typeof next.account_hash!=="string")throw new Error(words.error);
    return next;
  }
  useEffect(()=>{
    let active=true;alive.current=true;setError("");
    if(userId)void call().then(next=>{if(active && alive.current)setReply(next);}).catch(()=>{if(active && alive.current)setError(words.error);});
    return()=>{active=false;alive.current=false;};
  },[userId,accountHash]);
  async function run(action:"start"|"refresh"){
    if(!reply || disabled || flight.current)return;
    if(action==='start' && reply.performance.started && !window.confirm(words.restartConfirm))return;
    flight.current=true;setBusy(true);onBusyChange?.(true);setError("");
    try {
      const next=await call({account_hash:reply.account_hash,action,confirm_restart:action==='start' && reply.performance.started});
      if(alive.current){setReply(next);await onUpdated?.();}
    } catch(failure){if(alive.current)setError(failure instanceof Error ? failure.message : words.error);}
    finally{flight.current=false;if(alive.current)setBusy(false);onBusyChange?.(false);}
  }
  useEffect(()=>{
    if(reply && !flight.current && refreshVersion>seen.current){seen.current=refreshVersion;if(reply.performance.started && !reply.performance.unavailable)void run('refresh');}
  },[refreshVersion,reply?.account_hash,busy]);
  const value=reply?.performance;
  const overall = value?.started && !value.unavailable ? value.overall : undefined;
  const savedMonth = value?.this_month;
  const month = savedMonth?.since_date.slice(0,7) === currentMonth() ? savedMonth : null;
  const lastTrade = value?.last_trade;
  const showLastTradeColumn = value?.holdings?.some(row => row.last_trade != null);
  const gain = (item:Period) => money(item.gain_ils) + (item.return == null ? '' : ` · ${percent(item.return)}`);
  function period(item:Period|undefined|null,title:string){return <article><h3>{title}</h3>{item ? <>
    <strong>{money(item.gain_ils)} · {percent(item.return)}</strong><p>{words.since.replace('{date}',fmt.date(item.since))}</p>
  </> : <p>{words.noTrade}</p>}</article>;}
  return <section id="my-performance" className={`${styles.panel} ${compact ? styles.compact : ''}`} aria-label={words.title}>
    <h2>{words.title}</h2>
    {busy && <p role="status">{words.working}</p>}{error && <p role="alert">{error}</p>}
    {!reply && userId && !error && <p role="status">{words.loading}</p>}
    {value?.unavailable && <p role="alert">{words.unavailable}</p>}
    {value && !value.started && <p>{words.empty}</p>}
    {overall && (compact ? <>
      {value?.as_of && <p>{words.asOf.replace('{date}',fmt.date(value.as_of))}</p>}
      <p>{words.value}: <strong>{money(value?.value_ils)}</strong></p>
      <div className={styles.cards}>{period(overall,words.overall)}{period(lastTrade,words.lastTrade)}</div>
    </> : <>
      <dl className={styles.overview}>
        {value?.value_ils != null && <div className={styles.accountValue}>
          <dt>{words.accountValue}</dt><dd>{money(value.value_ils)}</dd>
        </div>}
        <div className={styles.change}>
          <dt>{words.gainSince.replace('{date}',fmt.date(overall.since))}</dt><dd><ChangeValues item={overall} summary/></dd>
        </div>
        {month && <div className={styles.change}>
          <dt>{words.thisMonth} <small>({words.monthSince.replace('{date}',fmt.date(month.since_date))})</small></dt>
          <dd><ChangeValues item={month} summary/></dd>
        </div>}
        {value?.as_of && <div className={styles.updated}>
          <dt>{words.lastUpdated}</dt><dd>{fmt.date(value.as_of)}</dd>
        </div>}
      </dl>
      <div className={styles.tableScroll}><table className={styles.table} aria-label={words.table}>
        <thead><tr><th>{words.holding}</th><th className={styles.numeric}>{words.value}</th><th className={styles.numeric}>{words.overall}</th><th className={styles.numeric}>{words.thisMonth}</th>{showLastTradeColumn && <th className={styles.numeric}>{words.lastTrade}</th>}<th>{words.priceDate}</th></tr></thead>
        <tbody>{value?.holdings?.map(row=><tr key={row.id}><td>{row.label}</td><td className={styles.numeric}>{money(row.value_ils)}</td>
          <td className={styles.numeric}><ChangeValues item={row.overall}/></td><td className={styles.numeric}>{month && row.this_month ? <ChangeValues item={row.this_month}/> : <span className={styles.neutral}>{words.unknown}</span>}</td>{showLastTradeColumn && <td className={styles.numeric}>{row.last_trade ? <ChangeValues item={row.last_trade}/> : <span className={styles.neutral}>{words.unknown}</span>}</td>}
          <td>{row.price_date ? fmt.date(row.price_date) : words.unknown}</td></tr>)}</tbody>
      </table></div>
    </>)}
    {compact ? <Link href="/rebalance-holdings/#my-performance">{words.details}</Link> : <>
      <details><summary>{words.howItWorks}</summary>
        <p>{words.intro}</p><p>{words.method}</p><p>{words.monthHelp}</p><p>{words.prices}</p><p>{words.trades}</p>
        {overall && <dl className={styles.summary}>
          {overall.annualised != null && <div><dt>{words.annualised}</dt><dd>{percent(overall.annualised)}</dd></div>}
          {lastTrade && <div><dt>{words.lastTrade}: {fmt.date(lastTrade.since)}</dt><dd>{gain(lastTrade)}</dd></div>}
          <div><dt>{words.netFlow}</dt><dd>{money(overall.net_flow_ils)}</dd></div>
        </dl>}
        {overall && overall.annualised == null && <p>{words.annualWait}</p>}
      </details>
      {disabled && <p>{words.unsaved}</p>}
      <div className={styles.controls}>
        {!value?.started && <button className="btn btn-primary" disabled={!reply||busy||disabled} onClick={()=>void run('start')}>{words.start}</button>}
        {value?.started && <button className="btn btn-secondary" disabled={busy||disabled} onClick={()=>void run('start')}>{words.restart}</button>}
      </div>
    </>}
  </section>;
}
