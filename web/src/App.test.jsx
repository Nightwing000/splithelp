// @vitest-environment jsdom
// Renders the real components against a fake API to catch wiring bugs:
// sign-in state, the group page, and the add-expense preview.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App.jsx";

const ME = { id: 1, name: "Ishan", email: "ishan@example.com" };
const GROUP = {
  id: 1,
  name: "Goa Trip",
  members: [ME, { id: 2, name: "Alex", email: "alex@example.com" }],
};

let requests;

function respond(routes) {
  requests = [];
  global.fetch = vi.fn(async (url, options = {}) => {
    const key = `${options.method || "GET"} ${url}`;
    requests.push({ key, body: options.body && JSON.parse(options.body) });
    const [status, body] = routes[key] ?? [404, { detail: "Not found." }];
    return { ok: status < 400, status, json: async () => body };
  });
}

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test("signed-out users see the sign-in page", async () => {
  respond({
    "GET /api/me": [401, { detail: "Please sign in." }],
    "GET /api/config": [200, { google_client_id: "", dev_login: true }],
  });

  render(<App />);

  expect(await screen.findByText("Developer sign-in (local only)")).toBeTruthy();
});

test("group page shows balances in words, and the item preview comes from the server", async () => {
  window.location.hash = "#/groups/1";
  respond({
    "GET /api/me": [200, ME],
    "GET /api/groups/1": [200, GROUP],
    "GET /api/groups/1/balances": [
      200,
      {
        balances: [
          { user_id: 1, amount: "10.00" },
          { user_id: 2, amount: "-10.00" },
        ],
        suggested_payments: [{ from_id: 2, to_id: 1, amount: "10.00" }],
      },
    ],
    "GET /api/groups/1/expenses": [200, []],
    "POST /api/groups/1/expenses/preview": [
      200,
      { shares: [{ user_id: 1, amount: "10.33" }, { user_id: 2, amount: "20.67" }] },
    ],
  });

  render(<App />);

  expect(await screen.findByText("Alex owes ₹10.00")).toBeTruthy();
  expect(screen.getByText("Ishan is owed ₹10.00")).toBeTruthy();
  expect(screen.getByText("Alex pays Ishan ₹10.00")).toBeTruthy();

  fireEvent.click(screen.getByText("Add an expense"));
  fireEvent.click(screen.getByText("Split by item"));
  fireEvent.change(screen.getByPlaceholderText("1774.50"), { target: { value: "31" } });
  fireEvent.change(screen.getByPlaceholderText("Price"), { target: { value: "30" } });

  expect(await screen.findByText("Alex ₹20.67")).toBeTruthy();
  // "None" unticks everyone on that item; the preview waits for a sharer.
  fireEvent.click(screen.getAllByText("None")[0]);
  expect(screen.getByText("Save expense").disabled).toBe(true);
  fireEvent.click(screen.getAllByText("All")[0]);
  expect(screen.getByText("Items add up to ₹30.00")).toBeTruthy();
  await waitFor(() => expect(screen.getByText("Save expense").disabled).toBe(false));
  const preview = requests.find((r) => r.key === "POST /api/groups/1/expenses/preview");
  // Money goes to the server as strings, exactly as typed.
  expect(preview.body).toMatchObject({ total: "31", mode: "items", items: [{ price: "30", user_ids: [1, 2] }] });
});

test("an expired session sends you back to sign in", async () => {
  respond({
    "GET /api/me": [200, ME],
    "GET /api/groups": [401, { detail: "Please sign in." }],
    "GET /api/config": [200, { google_client_id: "", dev_login: true }],
  });

  render(<App />);

  await waitFor(() => expect(screen.getByText("Developer sign-in (local only)")).toBeTruthy());
});
