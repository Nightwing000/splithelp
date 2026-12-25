# SplitHelp

A web app for splitting group expenses. Sign in with Google, add expenses
(split equally or item by item), see who owes whom, and ask questions about
your groups in plain English:

```
What was each person's share of the fireworks expense in the Diwali Crackers group?
→ For the fireworks expense in the Diwali Crackers group, Ishan's share is
  ₹1664.00, rahul's share is ₹584.00, krish's share is ₹584.00, jaffer's share
  is ₹584.00, and sush's share is ₹584.00.
```

Questions are answered by an LLM (Gemini) that writes SQL. The SQL is
validated, then run against PostgreSQL under a read-only role, and the answer
is checked against the database before it is shown.

## How it works

See [arch.md](arch.md) for the full diagram.

**The web app** is a React frontend ([web/](web/)) talking to a FastAPI JSON
backend ([api.py](api.py)). Routes are thin; the rules live in
[expense_service.py](expense_service.py), which checks group membership on
every call.

- **Sign-in:** Google sends the browser a signed ID token. The server verifies
  it ([auth.py](auth.py)) and sets an httpOnly, SameSite=Lax session cookie.
  Accounts are matched on Google's permanent account id (`google_sub`); email
  is only used once, to link someone a friend added to a group by email.
- **Money is sent as strings** (`"372.00"`), never as JavaScript numbers,
  which are floats.
- **Members don't need an email.** With one, they can sign in later and see
  the group. Without one (just a name, or a numbered "Member 4" for a big
  table), they share expenses but can't sign in.
- **The add-expense preview comes from the server**, from the same code that
  saves the expense, so the preview can't disagree with what's stored.

**Recording money is deterministic.** Shares are computed by plain code
([splitting.py](splitting.py)), never by the LLM.

- Equal splits are allocated in whole cents, so 100.00 between three people is
  stored as 33.34 / 33.33 / 33.33.
- Itemized bills split each item between the people who shared it, then scale
  everyone to the total actually paid. That spreads tax and discounts in
  proportion, and the shares still add up exactly.
- All amounts are in one currency (₹). Supporting several would need
  exchange rates.
- A settlement is stored as an expense the payer paid and the recipient owes,
  which moves both balances without a separate table.
- PostgreSQL enforces that every expense balances (total paid = total split),
  using a deferred constraint trigger ([init/01_schema.sql](init/01_schema.sql)).

**Answering questions is read-only and checked at every step.**

1. **Retrieval** ([retrieval.py](retrieval.py), [knowledge_base.py](knowledge_base.py)):
   schema descriptions, business rules (such as "a negative balance means the
   user owes money"), and trusted question→SQL examples are selected by
   keyword scoring and put into the prompt. This is a lightweight form of RAG
   with no embeddings.
2. **Generation** ([nl_to_sql.py](nl_to_sql.py)): Gemini writes one SQL query.
   It falls back to a second model on rate limits, overload (503/504) and
   timeouts.
3. **Validation** ([sql_validation.py](sql_validation.py)): the SQL is parsed
   into an AST with sqlglot and must be:
   - a single `SELECT`,
   - using only allowlisted tables, columns and functions.

   Anything else is rejected before it reaches the database.
4. **Execution:** the query runs as `splitter_readonly`, a role that can only
   `SELECT` the allowed columns, with a 5-second `statement_timeout`.
   **Row-level security** limits it to the asker's own groups: each query's
   transaction sets `app.user_id`, and Postgres policies hide every other
   group's rows. With no user set, it sees nothing. Column grants also stop
   `SELECT *` from reading hidden columns such as `google_sub`.
5. **Answering** ([response_formatting.py](response_formatting.py)):
   - Empty and single-value results are formatted in code, without the LLM.
   - Balances are converted to "owes X" / "is owed X" in code, so the LLM never
     has to interpret a sign.
   - Every number in the LLM's answer must appear in the query results. If one
     doesn't, the plain results are shown instead.

## Running it

Requirements: Python 3.9+, Node 20 and Docker.

```bash
pip install -r requirements.txt
cp .env.example .env                       # then fill in the values
docker compose up -d                       # PostgreSQL with the schema
python scripts/apply_migrations.py         # schema changes for older databases
python scripts/setup_read_only_role.py     # read-only role, column grants, row-level security
python scripts/setup_read_only_role.py --verify
python scripts/seed_demo.py                # optional demo group
```

**Google sign-in:** create an OAuth client ID in Google Cloud Console (type
"Web application", authorized JavaScript origins `http://localhost:5173` and
`http://localhost:8000`) and put it in `GOOGLE_CLIENT_ID`. To try the app
without Google, set `SPLITHELP_DEV_LOGIN=true` and sign in with a seeded email
such as `ishan@example.com` (local development only).

**Development** (two terminals; the page reloads as you edit):

```bash
uvicorn api:create_production_app --factory --reload --port 8000
cd web && npm install && npm run dev       # open http://localhost:5173
```

**One server:** `cd web && npm run build`, then run uvicorn without
`--reload` and open http://localhost:8000. The API serves the built app.

## Tests

```bash
pytest                    # backend
cd web && npm test        # frontend helpers
```

The tests that need the Docker database skip automatically when
it isn't running, so CI (GitHub Actions) runs the rest on every push. Tests
never call Gemini; a fake client stands in for it.

## Known limitations

- **Item names aren't stored.** An itemized expense saves each person's
  share, not the item list.
- **No editing or deleting expenses** from the web app yet. A mistake is fixed
  by adding a correcting expense or settlement.
- **Single machine:** it runs locally; there is no deployment setup.
- **Phrasing slips:** the LLM's wording can still slip, for example by
  mentioning a column name. The numbers are checked, but the prose isn't.
- **Spelled-out numbers** ("two people") are not covered by the number check.
- **"We" can be read as "I":** the asker's name is added to every question, so
  "what did *we* spend" may be filtered to the asker's own payments.
