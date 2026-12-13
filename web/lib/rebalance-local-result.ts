import { activePortfolio, readDeviceResult, resultKey, type ResultScope } from "./device-results";

// Only page snapshots are stored, never generated plans, confirmations or drafts.
// The shared prefix gives these the same sign-out/portfolio invalidation as Today.
const section = "rebalance-v1";
const scope = (userId: string): ResultScope => ({userId, portfolio:activePortfolio(userId) ?? "unverified"});
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every(part => typeof part === "string");

export function completeRebalance(value: unknown): boolean {
  if (!object(value) || value.ready !== true || value.partial !== false || !strings(value.errors) || value.errors.length
      || !strings(value.blocked) || value.blocked.length || !strings(value.held_blocked) || value.held_blocked.length
      || !Number.isInteger(value.workspace_revision) || typeof value.account_hash !== "string" || !value.account_hash
      || !object(value.account) || typeof value.account.cash_ils !== "string" || !Number.isInteger(value.account.revision)
      || !["proportional", "biggest_gap_first"].includes(String(value.allocation_mode))
      || (value.portfolio_id !== null && typeof value.portfolio_id !== "string")
      || !Array.isArray(value.portfolios) || !value.portfolios.every(p => object(p) && typeof p.id === "string" && typeof p.name === "string")
      || !object(value.instruments) || !object(value.quotes) || !object(value.fx)
      || !Array.isArray(value.rows) || !Array.isArray(value.comparison) || !Array.isArray(value.signals) || !value.signals.every(object)
      || typeof value.total_display !== "string" || typeof value.full_total_display !== "string"
      || typeof value.overweight !== "boolean" || typeof value.source_settings !== "string") return false;
  const instruments = value.instruments;
  return (value.portfolio_id === null || value.portfolios.some(p => p.id === value.portfolio_id))
    && Object.values(instruments).every(item => object(item) && ["id", "identifier", "market", "currency", "label"].every(key => typeof item[key] === "string"))
    && Object.values(value.quotes).every(object)
    && value.rows.every(row => object(row) && typeof row.Security === "string" && object(instruments[row.Security])
      && typeof row.Fund === "string" && typeof row.Units === "string" && typeof row.Currency === "string")
    && value.comparison.every(row => object(row) && typeof row.id === "string" && typeof row.Fund === "string"
      && typeof row.Status === "string" && typeof row.target_display === "string" && typeof row.actual_display === "string")
    && (value.stale === undefined || strings(value.stale) && value.stale.every(id => object(instruments[id])))
    && ["replacement_review", "sell_review", "target_funds", "target_diagnostics"].every(key => value[key] === undefined || Array.isArray(value[key]) && value[key].every(object))
    && (value.targets === undefined || object(value.targets)) && (value.other_fx === undefined || object(value.other_fx) && Object.values(value.other_fx).every(object));
}

export function readSavedRebalance<T>(userId: string | null) {
  return readDeviceResult<T>(userId ? scope(userId) : undefined, section, completeRebalance);
}

export function saveRebalance<T>(userId: string | null, result: T, portfolioScope = userId ? activePortfolio(userId) : null): string | null {
  if (!completeRebalance(result)) return null;
  const loadedAt = new Date().toISOString();
  // A first visit to Rebalance need not wait for Today's portfolio metadata.
  // Until available, keep its view in the user's unverified portfolio scope.
  if (userId && activePortfolio(userId) === portfolioScope) try {
    localStorage.setItem(resultKey({userId,portfolio:portfolioScope ?? "unverified"}, section), JSON.stringify({version:1,loadedAt,result}));
  } catch { /* Optional device storage. */ }
  return loadedAt;
}

export function clearSavedRebalance(userId: string | null) {
  if (userId) try { localStorage.removeItem(resultKey(scope(userId), section)); } catch { /* Optional device storage. */ }
}
