import { useEffect, useState } from "react";
import { api } from "./api.js";
import { fromPaise, rupees, toPaise } from "./money.js";

const PREVIEW_DELAY_MS = 300;

// toISOString() is in UTC, which in India is still "yesterday" before 5:30 am.
function localToday() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

// Big groups: start from everyone or no one, then tick the exceptions.
// Defined outside AddExpense: a component defined inside another is a new
// type on every render, so React would rebuild its buttons each keystroke.
function AllOrNone({ onAll, onNone }) {
  return (
    <span className="all-none small">
      <button type="button" className="link" onClick={onAll}>All</button>
      <button type="button" className="link" onClick={onNone}>None</button>
    </span>
  );
}

function newItem(memberIds) {
  return { name: "", price: "", user_ids: memberIds };
}

// Two ways to split:
// - Equal: tick who shared it.
// - Items: one row per item with its own sharers (the Kried bill). Enter the
//   total actually paid: tax, tips and discounts are spread in proportion.
// The shares shown come from the server's preview endpoint, the same code
// that saves them, so the preview can't disagree with what's stored.
export default function AddExpense({ groupId, members, me, onSaved, onCancel, onError }) {
  const everyone = members.map((m) => m.id);
  const [description, setDescription] = useState("");
  const [total, setTotal] = useState("");
  const [payerId, setPayerId] = useState(me.id);
  const [spentOn, setSpentOn] = useState(localToday);
  const [merchant, setMerchant] = useState("");
  const [mode, setMode] = useState("equal");
  const [sharerIds, setSharerIds] = useState(everyone);
  const [items, setItems] = useState([newItem(everyone)]);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const split = { total, mode, sharer_ids: sharerIds, items };
  // Only for display ("items add up to ₹X"); the server does the real split.
  const itemsPaise = items.map((item) => toPaise(item.price));
  const itemsComplete = itemsPaise.every((p) => p !== null) && items.every((i) => i.user_ids.length);
  const itemsSubtotal = itemsComplete ? fromPaise(itemsPaise.reduce((a, b) => a + b, 0)) : null;
  const ready = toPaise(total) !== null && (mode === "equal" ? sharerIds.length > 0 : itemsComplete);

  // Ask the server for shares shortly after the user stops typing.
  useEffect(() => {
    if (!ready) {
      setPreview(null);
      return undefined;
    }
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const data = await api("POST", `/groups/${groupId}/expenses/preview`, split);
        if (!cancelled) {
          setPreview(data.shares);
          setError("");
        }
      } catch (e) {
        if (!cancelled) {
          setPreview(null);
          setError(e.message);
        }
        onError(e);
      }
    }, PREVIEW_DELAY_MS);
    // A newer edit cancels the old request's result, so an older, slower
    // response can't overwrite a newer preview.
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // JSON.stringify: re-run when the contents change, not the object identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupId, ready, JSON.stringify(split)]);

  function toggle(list, id) {
    return list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
  }

  function updateItem(index, changes) {
    setItems(items.map((item, i) => (i === index ? { ...item, ...changes } : item)));
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      await api("POST", `/groups/${groupId}/expenses`, {
        ...split,
        description,
        payer_id: Number(payerId),
        spent_on: spentOn || null,
        merchant: merchant || null,
      });
      onSaved();
    } catch (e) {
      setError(e.message);
      onError(e);
    } finally {
      setSaving(false);
    }
  }

  const nameOf = Object.fromEntries(members.map((m) => [m.id, m.name]));

  return (
    <form onSubmit={save} className="stack">
      <h2>Add an expense</h2>
      <div className="grid">
        <label>
          What was it?
          <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Dinner at Kried" required />
        </label>
        <label>
          Total paid (₹)
          <input value={total} onChange={(e) => setTotal(e.target.value)} placeholder="1774.50" inputMode="decimal" required />
        </label>
        <label>
          Paid by
          <select value={payerId} onChange={(e) => setPayerId(e.target.value)}>
            {members.map((m) => (
              <option key={m.id} value={m.id}>{m.name}</option>
            ))}
          </select>
        </label>
        <label>
          Date
          <input type="date" value={spentOn} onChange={(e) => setSpentOn(e.target.value)} />
        </label>
        <label>
          Where (optional)
          <input value={merchant} onChange={(e) => setMerchant(e.target.value)} placeholder="Kried" maxLength={255} />
        </label>
      </div>

      <div className="tabs" role="tablist">
        <button type="button" className={mode === "equal" ? "active" : ""} onClick={() => setMode("equal")}>Split equally</button>
        <button type="button" className={mode === "items" ? "active" : ""} onClick={() => setMode("items")}>Split by item</button>
      </div>

      {mode === "equal" ? (
        <fieldset>
          <legend>Shared by</legend>
          <AllOrNone onAll={() => setSharerIds(everyone)} onNone={() => setSharerIds([])} />
          {members.map((m) => (
            <label key={m.id} className="check">
              <input type="checkbox" checked={sharerIds.includes(m.id)} onChange={() => setSharerIds(toggle(sharerIds, m.id))} />
              {m.name}
            </label>
          ))}
        </fieldset>
      ) : (
        <fieldset>
          <legend>Items (prices before tax)</legend>
          {items.map((item, index) => (
            <div key={index} className="item">
              <div className="row">
                <input value={item.name} onChange={(e) => updateItem(index, { name: e.target.value })} placeholder="Item" />
                <input value={item.price} onChange={(e) => updateItem(index, { price: e.target.value })} placeholder="Price" inputMode="decimal" className="amount" />
                {items.length > 1 && (
                  <button type="button" className="link" onClick={() => setItems(items.filter((_, i) => i !== index))}>Remove</button>
                )}
              </div>
              <div className="row small">
                <AllOrNone onAll={() => updateItem(index, { user_ids: everyone })} onNone={() => updateItem(index, { user_ids: [] })} />
                {members.map((m) => (
                  <label key={m.id} className="check">
                    <input type="checkbox" checked={item.user_ids.includes(m.id)} onChange={() => updateItem(index, { user_ids: toggle(item.user_ids, m.id) })} />
                    {m.name}
                  </label>
                ))}
              </div>
            </div>
          ))}
          <div className="row spread">
            <button type="button" className="secondary" onClick={() => setItems([...items, newItem(everyone)])}>Add item</button>
            {itemsSubtotal && <span className="muted small">Items add up to {rupees(itemsSubtotal)}</span>}
          </div>
        </fieldset>
      )}

      {preview && (
        <div className="preview">
          <strong>Shares</strong>
          <ul className="list">
            {preview.map((s) => (
              <li key={s.user_id}>{nameOf[s.user_id]} {rupees(s.amount)}</li>
            ))}
          </ul>
        </div>
      )}
      {error && <p className="error">{error}</p>}

      <div className="row">
        <button type="submit" disabled={!ready || saving}>{saving ? "Saving…" : "Save expense"}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
