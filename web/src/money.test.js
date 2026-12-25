import { describe, expect, test } from "vitest";
import { describeBalance, fromPaise, rupees, toPaise } from "./money.js";

describe("toPaise", () => {
  test.each([
    ["100", 10000],
    ["12.5", 1250],
    ["0.01", 1],
    [" 33.34 ", 3334],
  ])("%s -> %i", (text, paise) => expect(toPaise(text)).toBe(paise));

  test.each(["", "0", "0.00", "-5", "10.005", "1,250", "abc", "1e3"])("rejects %s", (text) =>
    expect(toPaise(text)).toBeNull(),
  );
});

test("fromPaise", () => {
  expect(fromPaise(1250)).toBe("12.50");
  expect(fromPaise(5)).toBe("0.05");
  expect(fromPaise(-1000)).toBe("-10.00");
});

test("describeBalance never shows a minus sign", () => {
  expect(describeBalance("-10.00")).toBe("owes ₹10.00");
  expect(describeBalance("20.00")).toBe("is owed ₹20.00");
  expect(describeBalance("0.00")).toBe("is settled up");
  expect(rupees("-3.00")).toBe("₹3.00");
});
