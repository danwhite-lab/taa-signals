import { activePortfolio, resultKey, readDeviceResult, saveDeviceResult, type ResultScope } from "./device-results";
// Device-only, account/portfolio-scoped display snapshots. Never used by calculations or APIs.
export type SavedToday<T> = { version: 1; loadedAt: string; result: T };
export const todayStorageKey = (userId: string) => resultKey({userId, portfolio:activePortfolio(userId) ?? "unverified"}, "today");
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const array = (value: unknown): value is unknown[] => Array.isArray(value);

// Partial responses may be displayed, but only completeToday may authorize a
// device save. Check the fields used by the renderer before showing any rows.
export function displayableToday(value: unknown): boolean {
  const nullableString = (part: unknown) => part == null || typeof part === "string";
  const allocations = (parts: unknown) => array(parts) && parts.every(part=>object(part) && typeof part.name === "string");
  return object(value) && typeof value.has_default === "boolean" && typeof value.has_holdings === "boolean"
    && nullableString(value.caption) && nullableString(value.latest_caption) && typeof value.stale === "boolean"
    && ["changed","unchanged","unavailable"].includes(String(value.monthly_action))
    && array(value.issues) && value.issues.every(key=>typeof key === "string")
    && array(value.warnings) && value.warnings.every(warning=>typeof warning === "string")
    && array(value.public_sleeves) && value.public_sleeves.every(object)
    && array(value.signals) && value.signals.every(row=>object(row) && nullableString(row.label)
      && nullableString(row.status) && nullableString(row.error_code) && nullableString(row.regime)
      && ["ok","check_data","not_ready","unavailable"].includes(String(row.status_code)) && allocations(row.holding_display))
    && array(value.previews) && value.previews.every(row=>object(row) && nullableString(row.label)
      && nullableString(row.reason) && nullableString(row.price_as_of)
      && (row.allocation_display === undefined || allocations(row.allocation_display)))
    && array(value.actions) && value.actions.every(row=>object(row) && typeof row.id === "string"
      && typeof row.fund === "string" && typeof row.amount_text === "string" && array(row.moved_here))
    && (value.estimates === undefined || (array(value.estimates) && value.estimates.every(row=>object(row)
      && typeof row.id === "string" && typeof row.fund === "string" && nullableString(row.amount_text)
      && nullableString(row.price_as_of) && nullableString(row.reason_code)
      && [null,"buy","over"].includes(row.direction as string | null)
      && (row.amount_text == null
        ? ["no_published_price","portfolio_unpriced","fx_unavailable"].includes(String(row.reason_code))
        : typeof row.price_as_of === "string" && row.reason_code == null && ["buy","over"].includes(String(row.direction))))))
    && (value.comparison === null || (array(value.comparison) && value.comparison.every(row=>object(row)
      && typeof row.id === "string" && typeof row.Fund === "string")));
}

export function completeToday(value: unknown): boolean {
  if(object(value) && value.estimates !== undefined && (!array(value.estimates) || value.estimates.length)) return false;
  if (!object(value) || value.has_default !== true || typeof value.has_holdings !== "boolean"
      || typeof value.caption !== "string" || typeof value.latest_caption !== "string"
      || (value.comparison !== null && !array(value.comparison))
      || typeof value.stale !== "boolean" || !["changed", "unchanged"].includes(String(value.monthly_action))
      || !array(value.issues) || value.issues.length || !array(value.signals) || !value.signals.length
      || !array(value.actions) || !array(value.previews) || !array(value.warnings) || !array(value.public_sleeves)) return false;
  if (!value.warnings.every(warning => typeof warning === "string")) return false;
  if (!value.signals.every(row => object(row) && row.status_code === "ok" && !row.error_code
      && typeof row.label === "string" && array(row.holding_display) && row.holding_display.length > 0
      && row.holding_display.every(part => object(part) && typeof part.name === "string"))) return false;
  if (!value.actions.every(row => object(row) && typeof row.id === "string" && typeof row.fund === "string"
      && typeof row.amount_text === "string" && ["buy", "over"].includes(String(row.direction))
      && array(row.moved_here) && row.moved_here.every(name => typeof name === "string"))) return false;
  if (value.has_holdings && (!array(value.comparison) || ["cannot_price", "valuation_failed"].includes(String(value.action_notice)))) return false;
  return true;
}

export function readSavedToday<T>(userId: string | null): SavedToday<T> | null {
  const portfolio = userId ? activePortfolio(userId) : null;
  return readDeviceResult<T>(userId && portfolio ? {userId,portfolio} : undefined, "today", completeToday);
}

export function saveToday<T>(userId: string | null, result: T): string | null {
  const portfolio = userId ? activePortfolio(userId) : null;
  return saveDeviceResult(userId && portfolio ? {userId,portfolio} : undefined, "today", result, completeToday);
}

// A preview can be displayed even when the official signal or holdings are
// incomplete. Only require a well-formed response and a row for each sleeve.
export function displayablePreview(value: unknown): boolean {
  return displayableToday(value) && object(value) && value.has_default === true
    && array(value.previews) && value.previews.length > 0 && array(value.signals)
    && value.previews.length === value.signals.length
    && value.previews.every((row, i) => {
      const signal = (value.signals as unknown[])[i];
      return object(row) && object(signal) && row.label === signal.label
        && (row.error_code == null || typeof row.error_code === "string")
        && (row.change == null || row.change === "yes" || row.change === "no")
        && (row.kind == null || ["always_held", "daily_signals", "no_preview"].includes(String(row.kind)));
    });
}

export function completePreview(value: unknown): boolean {
  if (!displayablePreview(value) || !object(value) || !array(value.previews)) return false;
  return value.previews.every(row => object(row) && !row.error_code &&
    (["always_held", "daily_signals", "no_preview"].includes(String(row.kind)) ||
     (array(row.allocation_display) && row.allocation_display.length > 0 && typeof row.price_as_of === "string")));
}

export function savePreview<T>(scope: ResultScope | undefined, result: T): string {
  return saveDeviceResult(scope, "preview", result, completePreview) ?? new Date().toISOString();
}

export function loadedTodayTime(stamp: string): string {
  return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(stamp));
}

export function loadedBeforeToday(stamp: string): boolean {
  const saved = new Date(stamp), now = new Date();
  return new Date(saved.getFullYear(), saved.getMonth(), saved.getDate()).getTime()
    < new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
}
