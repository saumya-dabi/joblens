-- 0014: an unlinked sign-in method stays unlinked (Plan A, task A4 fix, ruling RA4-I1; DR-021).
--   identities has no email column, so after POST /auth/unlink/{provider} the next sign-in with that provider
--   account would miss its identity, fall back to the verified-email match (EMAIL_LINKING) and quietly recreate the
--   identity on the same user. store.unlink_identity therefore records a tombstone per identity it removes; a
--   sign-in whose (provider, subject) has a tombstone and no identity is refused (store.UnlinkedIdentity, 409).
--   store.link_identity (the signed-in owner adding it again) deletes the tombstone; deleting the user cascades.
-- A new, empty table: nothing existing is rewritten.

CREATE TABLE identity_unlinks (
    provider TEXT NOT NULL,           -- google | github | linkedin
    subject TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,  -- who removed it
    unlinked_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    PRIMARY KEY (provider, subject)
);
