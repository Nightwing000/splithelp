import { useEffect, useState } from "react";
import { api } from "./api.js";

export default function GroupList({ onError }) {
  const [groups, setGroups] = useState(null);
  const [name, setName] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api("GET", "/groups").then(setGroups, onError);
  }, [onError]);

  async function createGroup(event) {
    event.preventDefault();
    try {
      const group = await api("POST", "/groups", { name });
      window.location.hash = `#/groups/${group.id}`;
    } catch (e) {
      setError(e.message);
      onError(e);
    }
  }

  return (
    <>
      <h1>Your groups</h1>
      {groups === null ? (
        <p className="muted">Loading…</p>
      ) : groups.length === 0 ? (
        <p className="muted">No groups yet. Create one below.</p>
      ) : (
        <ul className="list card">
          {groups.map((group) => (
            <li key={group.id}>
              <a href={`#/groups/${group.id}`}>{group.name}</a>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={createGroup} className="row card">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New group name" maxLength={100} required />
        <button type="submit">Create group</button>
      </form>
      {error && <p className="error">{error}</p>}
    </>
  );
}
