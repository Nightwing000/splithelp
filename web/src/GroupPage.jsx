import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import AddExpense from "./AddExpense.jsx";
import { describeBalance, rupees, toPaise } from "./money.js";

export default function GroupPage({ groupId, me, onError }) {
  const [group, setGroup] = useState(null);
  const [balances, setBalances] = useState(null);
  const [expenses, setExpenses] = useState([]);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    try {
      const base = `/groups/${groupId}`;
      const [details, balanceData, expenseData] = await Promise.all([
        api("GET", base),
        api("GET", `${base}/balances`),
        api("GET", `${base}/expenses`),
      ]);
      setGroup(details);
      setBalances(balanceData);
      setExpenses(expenseData);
      setError("");
    } catch (e) {
      setError(e.message);
      onError(e);
    }
  }, [groupId, onError]);

  useEffect(() => {
    load();
  }, [load]);

  if (!group) return error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>;

  // Former members can still appear in balances and expenses.
  const names = Object.fromEntries(group.members.map((m) => [m.id, m.name]));
  const nameOf = (id) => names[id] ?? `Former member #${id}`;

  return (
    <>
      <p><a href="#/">← All groups</a></p>
      <h1>{group.name}</h1>

      <section className="card">
        <h2>Balances</h2>
        <ul className="list">
          {balances.balances.map((b) => (
            <li key={b.user_id} className={b.amount.startsWith("-") ? "owes" : ""}>
              {nameOf(b.user_id)} {describeBalance(b.amount)}
            </li>
          ))}
        </ul>
        {balances.suggested_payments.length > 0 ? (
          <>
            <h3>Suggested payments</h3>
            <ul className="list">
              {balances.suggested_payments.map((p) => (
                <li key={`${p.from_id}-${p.to_id}`}>
                  {nameOf(p.from_id)} pays {nameOf(p.to_id)} {rupees(p.amount)}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="muted">Nothing to settle.</p>
        )}
      </section>

      <section className="card">
        {adding ? (
          <AddExpense
            groupId={groupId}
            members={group.members}
            me={me}
            onSaved={() => {
              setAdding(false);
              load();
            }}
            onCancel={() => setAdding(false)}
            onError={onError}
          />
        ) : (
          <button onClick={() => setAdding(true)}>Add an expense</button>
        )}
      </section>

      <Settle groupId={groupId} members={group.members} me={me} onSaved={load} onError={onError} />
      <Ask groupId={groupId} onError={onError} />

      <section className="card">
        <h2>Expenses</h2>
        {expenses.length === 0 && <p className="muted">No expenses yet.</p>}
        <ul className="list expenses">
          {expenses.map((e) => (
            <li key={e.id}>
              <div className="row spread">
                <strong>{e.description}</strong>
                <span>{rupees(e.total)}</span>
              </div>
              <div className="muted small">
                {e.spent_on}
                {e.merchant && ` · ${e.merchant}`} · paid by {e.paid.map((p) => nameOf(p.user_id)).join(", ")}
              </div>
              {!e.is_settlement && (
                <div className="small">
                  {e.shares.map((s) => `${nameOf(s.user_id)} ${rupees(s.amount)}`).join(" · ")}
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>

      <Members groupId={groupId} members={group.members} onSaved={load} onError={onError} />
      {error && <p className="error">{error}</p>}
    </>
  );
}

function Settle({ groupId, members, me, onSaved, onError }) {
  const others = members.filter((m) => m.id !== me.id);
  const [recipientId, setRecipientId] = useState(others[0]?.id ?? "");
  const [amount, setAmount] = useState("");
  const [message, setMessage] = useState("");

  if (others.length === 0) return null;

  async function submit(event) {
    event.preventDefault();
    if (toPaise(amount) === null) return setMessage("Enter an amount like 250 or 99.50.");
    try {
      await api("POST", `/groups/${groupId}/settlements`, { recipient_id: Number(recipientId), amount });
      setAmount("");
      setMessage("Recorded.");
      onSaved();
    } catch (e) {
      setMessage(e.message);
      onError(e);
    }
  }

  return (
    <section className="card">
      <h2>Settle up</h2>
      <form onSubmit={submit} className="row">
        <span>I paid</span>
        <select value={recipientId} onChange={(e) => setRecipientId(e.target.value)}>
          {others.map((m) => (
            <option key={m.id} value={m.id}>{m.name}</option>
          ))}
        </select>
        <input value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="Amount" inputMode="decimal" className="amount" />
        <button type="submit">Record</button>
      </form>
      {message && <p className="small">{message}</p>}
    </section>
  );
}

function Ask({ groupId, onError }) {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setAnswer("");
    try {
      setAnswer((await api("POST", `/groups/${groupId}/ask`, { question })).answer);
    } catch (e) {
      setAnswer(e.message);
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <h2>Ask a question</h2>
      <form onSubmit={submit} className="row">
        <input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="How much do I owe?" required />
        <button type="submit" disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
      </form>
      {answer && <p className="answer">{answer}</p>}
    </section>
  );
}

function Members({ groupId, members, onSaved, onError }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [count, setCount] = useState("5");
  const [message, setMessage] = useState("");

  async function submit(event) {
    event.preventDefault();
    try {
      const person = await api("POST", `/groups/${groupId}/members`, { name, email: email || null });
      setName("");
      setEmail("");
      setMessage(
        person.email
          ? `Added ${person.name}. They can sign in with Google using ${person.email}.`
          : `Added ${person.name}. Without an email they can't sign in, but can share expenses.`,
      );
      onSaved();
    } catch (e) {
      setMessage(e.message);
      onError(e);
    }
  }

  // For a big table where you don't need names: "Member 1", "Member 2", ...
  async function addNumbered(event) {
    event.preventDefault();
    try {
      const added = await api("POST", `/groups/${groupId}/members/numbered`, { count: Number(count) });
      setMessage(`Added ${added.map((m) => m.name).join(", ")}.`);
      onSaved();
    } catch (e) {
      setMessage(e.message);
      onError(e);
    }
  }

  return (
    <section className="card">
      <h2>Members</h2>
      <p>{members.map((m) => m.name).join(", ")}</p>
      <form onSubmit={submit} className="row">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" maxLength={100} />
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Email (optional, to sign in)" />
        <button type="submit">Add member</button>
      </form>
      <form onSubmit={addNumbered} className="row numbered">
        <span className="muted small">Or add</span>
        <input type="number" min="1" max="50" value={count} onChange={(e) => setCount(e.target.value)} className="count" />
        <span className="muted small">numbered members</span>
        <button type="submit" className="secondary">Add</button>
      </form>
      {message && <p className="small">{message}</p>}
    </section>
  );
}
