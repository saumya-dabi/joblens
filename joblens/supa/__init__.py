"""Durable copy of signed-in users' data in Supabase Postgres (Plan A, spec section 6).

- `config`: DSNs for the admin (migrations) and `joblens_sync` (the app) roles, from SUPABASE_* settings.
- `crypto`: the Fernet box that seals sensitive columns before they leave the server.
- `remote`: the `Remote` interface the push/restore code talks to, plus `FakeRemote` for tests.

Nothing here imports psycopg at module import time; the Postgres Remote imports it lazily, so the API process
never loads it.
"""
