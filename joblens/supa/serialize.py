"""Build remote Supabase rows from local SQLite state (Plan A Task A7).

Sensitive fields (resume text, parsed profile JSON, job snapshots, JD text, AI results)
are sealed into the `enc` column with the Supabase crypto box.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from cryptography.fernet import Fernet

from joblens.supa import crypto


def snapshot(conn: sqlite3.Connection, tbl: str, key: str, box: Fernet) -> dict[str, Any] | None:
    """Build the remote row for (tbl, key), or None if the row is deleted / not signed-in."""
    cur = conn.cursor()

    if tbl == "users":
        # remote last_seen_at is NOT NULL; users not seen since 0013 have NULL locally (audit SA-5)
        cur.execute(
            """
            SELECT uid, email, display_name, created_at, COALESCE(last_seen_at, created_at)
            FROM users
            WHERE uid = ?;
            """,
            (key,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "uid": row[0],
            "email": row[1],
            "display_name": row[2],
            "created_at": row[3],
            "last_seen_at": row[4],
        }

    if tbl == "identities":
        if "|" not in key:
            return None
        provider, subject = key.split("|", 1)
        cur.execute(
            """
            SELECT i.provider, i.subject, u.uid
            FROM identities i
            JOIN users u ON u.id = i.user_id
            WHERE i.provider = ? AND i.subject = ?;
            """,
            (provider, subject),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "provider": row[0],
            "subject": row[1],
            "user_uid": row[2],
        }

    if tbl == "identity_unlinks":
        if "|" not in key:
            return None
        provider, subject = key.split("|", 1)
        cur.execute(
            """
            SELECT iu.provider, iu.subject, u.uid, iu.unlinked_at
            FROM identity_unlinks iu
            JOIN users u ON u.id = iu.user_id
            WHERE iu.provider = ? AND iu.subject = ?;
            """,
            (provider, subject),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "provider": row[0],
            "subject": row[1],
            "user_uid": row[2],
            "unlinked_at": row[3],
        }

    if tbl == "profiles":
        cur.execute(
            """
            SELECT p.uid, u.uid, p.resume_sha256, p.parser, p.llm_status, p.created_at, p.updated_at,
                   p.resume_text, p.profile_json, p.preferences_json
            FROM profiles p
            JOIN users u ON u.id = p.user_id
            WHERE p.uid = ? AND p.user_id IS NOT NULL;
            """,
            (key,),
        )
        row = cur.fetchone()
        if not row:
            return None
        enc = crypto.seal(
            box,
            {
                "resume_text": row[7],
                "profile_json": row[8],
                "preferences_json": row[9],
            },
        )
        return {
            "uid": row[0],
            "user_uid": row[1],
            "resume_sha256": row[2],
            "parser": row[3],
            "llm_status": row[4],
            "created_at": row[5],
            "updated_at": row[6],
            "enc": enc,
        }

    if tbl == "saved_jobs":
        cur.execute(
            """
            SELECT s.uid, u.uid, s.status, s.updated_at, s.note,
                   j.id, j.title, j.company_name, j.location_raw, j.apply_url, j.closed_at
            FROM saved_jobs s
            JOIN users u ON u.id = s.user_id
            LEFT JOIN jobs j ON j.id = s.job_id
            WHERE s.uid = ? AND s.user_id IS NOT NULL;
            """,
            (key,),
        )
        row = cur.fetchone()
        if not row:
            return None

        job_id = row[5]
        job_closed = bool(row[10])
        source_keys: list[list[str]] = []
        if job_id is not None:
            cur.execute(
                """
                SELECT source_id, external_id
                FROM job_sources
                WHERE job_id = ?
                ORDER BY source_id, external_id;
                """,
                (job_id,),
            )
            source_keys = [[sk[0], sk[1]] for sk in cur.fetchall()]
            if not source_keys:  # a restore placeholder: its original keys (audit SA-11, migration 0018)
                kept = cur.execute(
                    "SELECT source_keys, job_closed FROM restored_job_keys WHERE job_id = ?;", (job_id,)
                ).fetchone()
                if kept:
                    source_keys = [[str(a), str(b)] for a, b in json.loads(kept[0])]
                    if kept[1] is not None:  # the remote flag; the placeholder itself is always closed (0019)
                        job_closed = bool(kept[1])

        enc = crypto.seal(
            box,
            {
                "note": row[4],
                "title": row[6],
                "company": row[7],
                "location": row[8],
                "apply_url": row[9],
                "source_keys": source_keys,
                "job_closed": job_closed,
            },
        )
        return {
            "uid": row[0],
            "user_uid": row[1],
            "status": row[2],
            "updated_at": row[3],
            "enc": enc,
        }

    if tbl == "user_jobs":
        cur.execute(
            """
            SELECT uj.uid, u.uid, uj.via, uj.platform, uj.external_ref, uj.added_at,
                   j.title, j.company_name, j.location_raw, j.apply_url, j.description_text
            FROM user_jobs uj
            JOIN users u ON u.id = uj.user_id
            LEFT JOIN jobs j ON j.id = uj.job_id
            WHERE uj.uid = ? AND uj.user_id IS NOT NULL;
            """,
            (key,),
        )
        row = cur.fetchone()
        if not row:
            return None
        enc = crypto.seal(
            box,
            {
                "title": row[6],
                "company": row[7],
                "location": row[8],
                "apply_url": row[9],
                "description_text": row[10],
                "external_ref": row[4],
            },
        )
        return {
            "uid": row[0],
            "user_uid": row[1],
            "via": row[2],
            "platform": row[3],
            "added_at": row[5],
            "enc": enc,
        }

    if tbl == "fit_reports":
        cur.execute(
            """
            SELECT fr.id, u.uid, fr.status, fr.created_at, fr.finished_at,
                   fr.title, fr.company, fr.source_url, fr.jd_text, fr.stage2_json, fr.result_json
            FROM fit_reports fr
            JOIN users u ON u.id = fr.user_id
            WHERE fr.id = ? AND fr.user_id IS NOT NULL;
            """,
            (key,),
        )
        row = cur.fetchone()
        if not row:
            return None
        enc = crypto.seal(
            box,
            {
                "title": row[5],
                "company": row[6],
                "source_url": row[7],
                "jd_text": row[8],
                "stage2_json": row[9],
                "result_json": row[10],
            },
        )
        return {
            "id": row[0],
            "user_uid": row[1],
            "status": row[2],
            "created_at": row[3],
            "finished_at": row[4],
            "enc": enc,
        }

    raise ValueError(f"unknown sync outbox table: {tbl}")
