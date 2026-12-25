// Money arrives from the API as strings like "372.00" or "-10.00". These
// helpers work in whole paise (integers), never JavaScript floats:
// 0.1 + 0.2 === 0.30000000000000004. Shares themselves are always computed
// by the server; this file only checks input and formats amounts.

const MONEY_PATTERN = /^\d+(\.\d{1,2})?$/;

/** "12.5" -> 1250, or null if it isn't a positive amount with at most 2 decimals. */
export function toPaise(text) {
  const value = String(text).trim();
  if (!MONEY_PATTERN.test(value)) return null;
  const [rupees, fraction = ""] = value.split(".");
  const paise = Number(rupees) * 100 + Number(fraction.padEnd(2, "0"));
  return paise > 0 && Number.isSafeInteger(paise) ? paise : null;
}

/** 1250 -> "12.50" */
export function fromPaise(paise) {
  const sign = paise < 0 ? "-" : "";
  const abs = Math.abs(paise);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, "0")}`;
}

/** "-10.00" -> "₹10.00" (the sign is shown in words elsewhere). */
export function rupees(amount) {
  return `₹${String(amount).replace(/^-/, "")}`;
}

/** A signed balance string in words, like the backend's describe_balance. */
export function describeBalance(amount) {
  const value = String(amount);
  if (/^-?0+(\.0+)?$/.test(value)) return "is settled up";
  return value.startsWith("-") ? `owes ${rupees(value)}` : `is owed ${rupees(value)}`;
}
