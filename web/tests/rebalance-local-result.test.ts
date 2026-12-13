import {afterEach,expect,it,vi} from "vitest";
import {completeRebalance,readSavedRebalance,saveRebalance,clearSavedRebalance} from "../lib/rebalance-local-result";
import {activateDeviceUser,syncPortfolio} from "../lib/device-results";

const state={workspace_revision:1,account:{revision:0,cash_ils:"5"},account_hash:"hash",portfolio_id:"p",
  portfolios:[{id:"p",name:"Portfolio"}],allocation_mode:"proportional",rows:[],instruments:{},quotes:{},fx:{},
  comparison:[],signals:[],total_display:"₪5",full_total_display:"₪5",source_settings:"Sources",
  ready:true,partial:false,blocked:[],held_blocked:[],errors:[],overweight:false};
afterEach(()=>{localStorage.clear();vi.restoreAllMocks();});

it("saves a complete page without needing a visit to Today, isolated by account",()=>{
  expect(completeRebalance(state)).toBe(true);
  expect(saveRebalance("a",state)).toBeTruthy();
  expect(readSavedRebalance("a")?.result).toEqual(state);
  expect(readSavedRebalance("b")).toBeNull();
  expect(readSavedRebalance(null)).toBeNull();
  clearSavedRebalance("a");expect(readSavedRebalance("a")).toBeNull();
});

it("does not overwrite a successful snapshot with a partial, failed or structurally incomplete result",()=>{
  saveRebalance("a",state);const before=JSON.stringify(readSavedRebalance("a"));
  for(const change of [{ready:false},{partial:true},{errors:["Unavailable"]},{blocked:["US:GLD"]},
    {held_blocked:["US:GLD"]},{rows:[{Security:"missing"}]},{comparison:[{}]},{signals:[null]},{account:{}},{fx:null},{portfolios:[]}]){
    expect(saveRebalance("a",{...state,...change})).toBeNull();
    expect(JSON.stringify(readSavedRebalance("a"))).toBe(before);
  }
});

it("clears Rebalance on sign-out, account switch and portfolio revision changes just like Today",()=>{
  activateDeviceUser("a");saveRebalance("a",state);activateDeviceUser(null);
  expect(readSavedRebalance("a")).toBeNull();
  activateDeviceUser("a");saveRebalance("a",state);activateDeviceUser("b");
  expect(readSavedRebalance("a")).toBeNull();
  const portfolios=[{id:"p",is_default:true,updated_at:"one",payload:{}}];
  const oldScope=syncPortfolio("b",portfolios);saveRebalance("b",state);
  syncPortfolio("b",[{...portfolios[0],updated_at:"two"}]);
  expect(readSavedRebalance("b")).toBeNull();
  saveRebalance("b",state,oldScope);
  expect(readSavedRebalance("b")).toBeNull();
});

it("treats corrupt JSON, old schemas and invalid dates as a cache miss",()=>{
  saveRebalance("a",state);const key=Object.keys(localStorage)[0];
  for(const value of ["broken",JSON.stringify({version:0,result:state,loadedAt:new Date().toISOString()}),
    JSON.stringify({version:1,result:state,loadedAt:"invalid"}),
    JSON.stringify({version:1,result:{...state,rows:null},loadedAt:new Date().toISOString()})]){
    localStorage.setItem(key,value);expect(readSavedRebalance("a")).toBeNull();
  }
});

it("allows the page to work when device storage is blocked",()=>{
  vi.spyOn(Storage.prototype,"getItem").mockImplementation(()=>{throw new Error("blocked");});
  vi.spyOn(Storage.prototype,"setItem").mockImplementation(()=>{throw new Error("blocked");});
  expect(readSavedRebalance("a")).toBeNull();
  expect(saveRebalance("a",state)).toBeTruthy();
  expect(()=>clearSavedRebalance("a")).not.toThrow();
});
