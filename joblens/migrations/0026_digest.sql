-- 0026: the email digest of new jobs (DR-047, 2026-12-09). Nullable columns on users only; no row is rewritten.
--   * digest: NULL (off, the default), 'daily' or 'weekly'. Opt-in from Account, signed-in users only.
--   * digest_sent_at: when the last digest went out; the next one lists jobs newer than this.
--   * digest_token: a random token for the one-click unsubscribe link (List-Unsubscribe, RFC 8058). Not a secret
--     that grants anything else: it can only turn the digest off.
ALTER TABLE users ADD COLUMN digest TEXT;
ALTER TABLE users ADD COLUMN digest_sent_at TEXT;
ALTER TABLE users ADD COLUMN digest_token TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_digest_token ON users(digest_token) WHERE digest_token IS NOT NULL;
