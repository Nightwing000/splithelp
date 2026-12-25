import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import GroupList from "./GroupList.jsx";
import GroupPage from "./GroupPage.jsx";
import SignIn from "./SignIn.jsx";

// The open group lives in the URL hash (#/groups/3), so refreshing the page
// or using the back button keeps you where you were. No router library needed.
function groupIdFromHash() {
  const match = window.location.hash.match(/^#\/groups\/(\d+)$/);
  return match ? Number(match[1]) : null;
}

export default function App() {
  const [user, setUser] = useState(undefined); // undefined = still checking
  const [groupId, setGroupId] = useState(groupIdFromHash);

  useEffect(() => {
    api("GET", "/me").then(setUser, () => setUser(null));
    const onHash = () => setGroupId(groupIdFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Any request can find the session expired; send the user back to sign in.
  const onError = useCallback((error) => {
    if (error.status === 401) setUser(null);
  }, []);

  async function signOut() {
    await api("POST", "/auth/logout");
    window.location.hash = "";
    setUser(null);
  }

  if (user === undefined) return <p className="center muted">Loading…</p>;
  if (user === null) return <SignIn onSignedIn={setUser} />;

  return (
    <div className="app">
      <header className="topbar">
        <a href="#/" className="brand">SplitHelp</a>
        <span className="muted">{user.name}</span>
        <button className="link" onClick={signOut}>Sign out</button>
      </header>
      <main>
        {groupId === null ? (
          <GroupList onError={onError} />
        ) : (
          <GroupPage key={groupId} groupId={groupId} me={user} onError={onError} />
        )}
      </main>
    </div>
  );
}
