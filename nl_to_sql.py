from __future__ import annotations

import os
import re
from pathlib import Path
from collections.abc import Sequence
from typing import NamedTuple

from psycopg_pool import ConnectionPool

from knowledge_base import KnowledgeItem
from retrieval import retrieve_context
from sql_validation import validate_read_only_sql

SCHEMA_PATH = Path(__file__).resolve().parent / "init" / "01_schema.sql"
ENV_PATH = Path(__file__).resolve().parent / ".env"
READ_ONLY_DB_USER = "splitter_readonly"
DATABASE_NAME = "expense_splitter"
# Defaults; GEMINI_PRIMARY_MODEL / GEMINI_FALLBACK_MODEL in .env override them
# without a code change (the primary returned 503 on every live call once).
PRIMARY_MODEL = "gemini-flash-latest"
# Separate free-tier quota bucket (500 RPD vs 20 RPD on the primary).
FALLBACK_MODEL = "gemini-flash-lite-latest"
# 429: primary quota used up. 503: primary overloaded ("high demand").
# 504: our REQUEST_TIMEOUT_MS is sent to the server as a deadline, and an
# overloaded model reports missing it this way. All are temporary and
# specific to the primary model, so the fallback can still succeed. Other
# errors (bad key, bad request) would fail there too.
FALLBACK_STATUS_CODES = {429, 503, 504}
# The SDK has no timeout by default; an overloaded model once held a single
# request for over 3 minutes. Worst case with the fallback is 2x this.
REQUEST_TIMEOUT_MS = 20_000
PROMPT_INSTRUCTIONS = """You are a PostgreSQL expert generating SQL for an expense-splitting application.
Return exactly one read-only PostgreSQL statement and nothing else.
Use only tables, columns, and relationships present in the supplied context.
Do not invent schema elements.
Treat literal values in examples as placeholders and use values from the user's question.
Never alias a computed value with the name of an existing schema column; for example, name ABS(net_balance) amount_to_pay, not amount_owed.
Group and person names in the question (such as "Goa Trip" or "Alex") are values: filter on Groups.name and Users.name, joining to get the ids.
"Owe" and "owed" questions are about net balances; use the net balance calculation from the context.
To find a specific expense ("the fireworks expense"), match words in Expenses.description with ILIKE; for where or when, use Expenses.merchant and Expenses.spent_on.
If the question cannot be answered from the supplied context, return exactly CANNOT_ANSWER."""


class LLMUnavailableError(RuntimeError):
    """Raised when the language model cannot produce a response."""


def _load_schema() -> str:
    with SCHEMA_PATH.open("r", encoding="utf-8") as f:
        return f.read()


def _format_retrieved_context(items: Sequence[KnowledgeItem]) -> str:
    sections = []
    headings = {
        "schema": "Relevant schema",
        "rule": "Relevant business rules",
        "example": "Relevant SQL examples",
    }
    for kind, heading in headings.items():
        matching_items = [item for item in items if item["kind"] == kind]
        if matching_items:
            entries = [
                f"[{item['id']}]\n{item['content']}"
                for item in matching_items
            ]
            sections.append(f"{heading}:\n" + "\n\n".join(entries))
    return "\n\n".join(sections)


def build_prompt(
    question: str,
    context: Sequence[KnowledgeItem] | None = None,
) -> str:
    if not context:
        context_text = _load_schema()
        context_heading = "Schema"
    else:
        context_text = _format_retrieved_context(context)
        context_heading = "Relevant retrieved context"

    return f"""{PROMPT_INSTRUCTIONS}

{context_heading}:
{context_text}

Question: {question}

SQL:"""


def _extract_sql(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(sql)?", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"```$", "", text).strip()
    return text


def generate_sql(question: str) -> str:
    context = retrieve_context(question)
    prompt = build_prompt(question, context)
    return _extract_sql(generate_text(prompt))


def generate_text(prompt: str) -> str:
    """Send one prompt to Gemini, falling back to the lite model on a 429,
    503, or timeout.

    Any Gemini API or network failure is re-raised as LLMUnavailableError so
    callers never depend on provider-specific exception types.
    """
    import httpx
    from google import genai
    from google.genai import errors
    from dotenv import load_dotenv

    load_dotenv(dotenv_path=ENV_PATH)
    # "or": a blank "GEMINI_PRIMARY_MODEL=" line must not select model "".
    primary_model = os.environ.get("GEMINI_PRIMARY_MODEL") or PRIMARY_MODEL
    fallback_model = os.environ.get("GEMINI_FALLBACK_MODEL") or FALLBACK_MODEL
    client = genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options={"timeout": REQUEST_TIMEOUT_MS},
    )
    try:
        try:
            response = client.models.generate_content(
                model=primary_model,
                contents=prompt,
            )
        except (errors.APIError, httpx.TimeoutException) as exc:
            # Timeouts are not APIErrors: the SDK raises httpx's own exception.
            if isinstance(exc, errors.APIError) and exc.code not in FALLBACK_STATUS_CODES:
                raise
            print(f"{primary_model} failed ({type(exc).__name__}); retrying with {fallback_model}")
            response = client.models.generate_content(
                model=fallback_model,
                contents=prompt,
            )
    # TransportError covers timeouts and connection failures (e.g. offline).
    except (errors.APIError, httpx.TransportError) as exc:
        raise LLMUnavailableError(f"Gemini request failed: {exc!r}") from exc
    return response.text


def get_read_only_pool() -> ConnectionPool:
    """Build the pool `ask()` should actually be called with.

    Connects as splitter_readonly, never the write-capable repository role --
    repository writes must keep using their own separately injected pool.
    """
    from dotenv import load_dotenv

    load_dotenv(dotenv_path=ENV_PATH)
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    password = os.environ["POSTGRES_READONLY_PASSWORD"]
    conninfo = (
        f"host={host} port={port} dbname={DATABASE_NAME} "
        f"user={READ_ONLY_DB_USER} password={password}"
    )
    return ConnectionPool(conninfo, open=True)


class QueryResult(NamedTuple):
    sql: str
    rows: list[dict] | None


def run_query(pool, question: str, user_id: int | None = None) -> QueryResult:
    """Generate, validate and run SQL; return the SQL alongside the rows.

    The phrasing step needs the SQL to know what computed labels mean
    (e.g. that amount_to_pay is ABS(net_balance) for negative balances).

    user_id is the person asking. Row-level security on splitter_readonly
    (scripts/setup_read_only_role.py) only shows rows from that user's
    groups. Without it, the read-only role sees no rows at all.
    """
    sql = validate_read_only_sql(generate_sql(question))
    with pool.connection() as conn:
        with conn.cursor() as cur:
            if user_id is not None:
                # is_local=true: the setting ends with this transaction, so a
                # pooled connection never carries one user's id into the
                # next user's query.
                cur.execute(
                    "SELECT set_config('app.user_id', %s, true)", (str(user_id),)
                )
            cur.execute(sql)
            if cur.description is None:
                return QueryResult(sql, None)
            columns = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
            return QueryResult(sql, [dict(zip(columns, row)) for row in rows])


def ask(pool, question: str, user_id: int | None = None) -> list[dict] | None:
    return run_query(pool, question, user_id).rows
