"use client";

import { useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { authorizedResponse } from "../lib/api";
import { SignedInUserContext } from "./AuthGate";
import * as fmt from "../lib/format";
import words from "../content/performance.json";
import styles from "./holdings-performance.module.css";

type Period = {since:string;gain_ils:number;return:number|null;annualised:number|null;net_flow_ils:number};
type Summary = {started:boolean;unavailable?:string;as_of?:string;value_ils?:number;overall?:Period;last_trade?:Period|null;
  holdings?:{id:string;label:string;value_ils:number;price_date:string|null;overall:Period;last_trade:Period|null}[]};
type Reply = {performance:Summary;account_hash:string;workspace_revision:number};
const money=(value:number|undefined)=>value===undefined ? words.unknown : words.money.replace("{value}",fmt.number(value,true));
const percent=(value:number|null|undefined)=>value==null ? words.unknown : fmt.percent(value);

export default function HoldingsPerformance({compact=false,accountHash,refreshVersion=0,disabled=false,onUpdated,onBusyChange}:{
  compact?:boolean;accountHash?:string;refreshVersion?:number;disabled?:boolean;onUpdated?:()=>Promise<void>;onBusyChange?:(busy:boolean)=>void;
}) {
  const userId=useContext(SignedInUserContext);
  const [reply,setReply]=useState<Reply|null>(null),[error,setError]=useState("");
  const [busy,setBusy]=useState(false),[amount,setAmount]=useState(""),[direction,setDirection]=useState("deposit");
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
  async function run(action:string){
    if(!reply || disabled || flight.current)return;
    if(action==='start' && reply.performance.started && !window.confirm(words.restartConfirm))return;
    const value=Number(amount);
    if(action==='flow' && (!Number.isFinite(value) || value<=0)){setError(words.flowInvalid);return;}
    flight.current=true;setBusy(true);onBusyChange?.(true);setError("");
    try {
      const next=await call({account_hash:reply.account_hash,action,confirm_restart:action==='start' && reply.performance.started,
        amount_ils:action==='flow' ? String(direction==='withdrawal' ? -value : value) : '0'});
      if(alive.current){setReply(next);setAmount("");await onUpdated?.();}
    } catch(failure){if(alive.current)setError(failure instanceof Error ? failure.message : words.error);}
    finally{flight.current=false;if(alive.current)setBusy(false);onBusyChange?.(false);}
  }
  useEffect(()=>{
    if(reply && !flight.current && refreshVersion>seen.current){seen.current=refreshVersion;if(reply.performance.started && !reply.performance.unavailable)void run('refresh');}
  },[refreshVersion,reply?.account_hash,busy]);
  const value=reply?.performance;
  const show=!!(value?.started && !value.unavailable && value.overall);
  function period(item:Period|undefined|null,title:string){return <article><h3>{title}</h3>{item ? <>
    <strong>{money(item.gain_ils)} · {percent(item.return)}</strong><p>{words.since.replace('{date}',fmt.date(item.since))}</p>
    {!compact && <dl><dt>{words.netFlow}</dt><dd>{money(item.net_flow_ils)}</dd><dt>{words.annualised}</dt><dd>{percent(item.annualised)}</dd></dl>}
  </> : <p>{words.noTrade}</p>}</article>;}
  return <section id="my-performance" className={`${styles.panel} ${compact ? styles.compact : ''}`} aria-label={words.title}>
    <h2>{words.title}</h2>
    {!compact && <p>{words.intro}</p>}
    {busy && <p role="status">{words.working}</p>}{error && <p role="alert">{error}</p>}
    {!reply && userId && !error && <p role="status">{words.loading}</p>}
    {value?.unavailable && <p role="alert">{words.unavailable}</p>}
    {value && !value.started && <p>{words.empty}</p>}
    {show && <>
      {value.as_of && <p>{words.asOf.replace('{date}',fmt.date(value.as_of))}</p>}
      <p>{words.value}: <strong>{money(value.value_ils)}</strong></p>
      <div className={styles.cards}>{period(value.overall,words.overall)}{period(value.last_trade,words.lastTrade)}</div>
      {!compact && <><p>{words.method}</p><p>{words.annualWait}</p><p>{words.prices}</p>
        <div className={styles.tableScroll}><table className={styles.table} aria-label={words.table}>
          <thead><tr><th>{words.holding}</th><th>{words.value}</th><th>{words.overall}</th><th>{words.lastTrade}</th><th>{words.priceDate}</th></tr></thead>
          <tbody>{value.holdings?.map(row=><tr key={row.id}><td>{row.label}</td><td>{money(row.value_ils)}</td>
            <td>{money(row.overall.gain_ils)} · {percent(row.overall.return)}</td><td>{row.last_trade ? `${money(row.last_trade.gain_ils)} · ${percent(row.last_trade.return)}` : words.unknown}</td>
            <td>{row.price_date ? fmt.date(row.price_date) : words.unknown}</td></tr>)}</tbody>
        </table></div></>}
    </>}
    {compact ? <Link href="/rebalance-holdings/#my-performance">{words.details}</Link> : <>
      <p>{words.trades}</p>{disabled && <p>{words.unsaved}</p>}
      <div className={styles.controls}>
        {!value?.started && <button className="btn btn-primary" disabled={!reply||busy||disabled} onClick={()=>void run('start')}>{words.start}</button>}
        {value?.started && <><button className="btn btn-secondary" disabled={busy||disabled||!!value.unavailable} onClick={()=>void run('refresh')}>{words.refresh}</button>
          <button className="btn btn-secondary" disabled={busy||disabled} onClick={()=>void run('start')}>{words.restart}</button></>}
      </div>
      {show && <details><summary>{words.flowTitle}</summary><p>{words.flowHelp}</p>
        <div className={styles.controls}><label>{words.flowTitle}<select value={direction} disabled={busy||disabled} onChange={event=>setDirection(event.target.value)}>
          <option value="deposit">{words.deposit}</option><option value="withdrawal">{words.withdrawal}</option></select></label>
          <label>{words.amount}<input value={amount} inputMode="decimal" disabled={busy||disabled} onChange={event=>setAmount(event.target.value)}/></label>
          <button className="btn btn-secondary" disabled={busy||disabled} onClick={()=>void run('flow')}>{words.recordFlow}</button></div>
      </details>}
    </>}
  </section>;
}
