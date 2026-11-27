from __future__ import annotations

import datetime
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]
    serialization = None  # type: ignore[assignment]


class SQLiteGovernanceStore:
    """SQLite WAL persistence for RFC-0002 node keys, nonces, grants, DPoP JTIs, receipts, and AuditEscrow."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            if self._db_path != ":memory:":
                try:
                    self._conn.execute("PRAGMA journal_mode=WAL;")
                    self._conn.execute("PRAGMA busy_timeout=5000;")
                except sqlite3.OperationalError:
                    pass
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS node_keys (
                    key_id TEXT PRIMARY KEY,
                    secret_hex TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS issued_nonces (
                    nonce TEXT PRIMARY KEY,
                    resource_uri TEXT NOT NULL,
                    policy_jcs_sha256 TEXT NOT NULL,
                    expires_ts REAL NOT NULL,
                    used_at TEXT
                );
                CREATE TABLE IF NOT EXISTS policy_grants (
                    grant_id TEXT PRIMARY KEY,
                    subject_pseudonym TEXT NOT NULL,
                    access_layer TEXT NOT NULL,
                    loa TEXT NOT NULL,
                    resource_uri TEXT NOT NULL,
                    policy_jcs_sha256 TEXT NOT NULL,
                    dpv_purpose TEXT NOT NULL DEFAULT '',
                    ephemeral_pub_hex TEXT NOT NULL,
                    cnf_jkt TEXT NOT NULL,
                    max_queries INTEGER NOT NULL,
                    used_queries INTEGER NOT NULL DEFAULT 0,
                    expires_ts REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    grant_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS used_dpop_jtis (
                    jti TEXT PRIMARY KEY,
                    expires_ts REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_id TEXT UNIQUE NOT NULL,
                    grant_id TEXT NOT NULL,
                    actor_pseudonym TEXT NOT NULL,
                    prev_receipt_hash TEXT NOT NULL,
                    receipt_hash TEXT NOT NULL,
                    receipt_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_escrow (
                    escrow_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_id TEXT NOT NULL REFERENCES audit_events(receipt_id) ON DELETE CASCADE,
                    alg TEXT NOT NULL,
                    epk TEXT NOT NULL,
                    nonce TEXT NOT NULL,
                    ciphertext TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def get_or_create_node_key(self) -> Any:
        if Ed25519PrivateKey is None or serialization is None:
            raise RuntimeError("cryptography>=42.0.0 is required for RFC-0002 node signing")
        with self._lock:
            row = self._conn.execute("SELECT secret_hex FROM node_keys WHERE key_id = 'node_ed25519'").fetchone()
            if row is not None:
                return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(row["secret_hex"]))
            priv = Ed25519PrivateKey.generate()
            raw_hex = priv.private_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PrivateFormat.Raw,
                encryption_algorithm=serialization.NoEncryption(),
            ).hex()
            now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO node_keys (key_id, secret_hex, created_at) VALUES ('node_ed25519', ?, ?)",
                    (raw_hex, now_iso),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            return priv

    def get_or_create_epoch_key(self) -> bytes:
        with self._lock:
            row = self._conn.execute("SELECT secret_hex FROM node_keys WHERE key_id = 'epoch_hmac'").fetchone()
            if row is not None:
                return bytes.fromhex(row["secret_hex"])
            raw = os.urandom(32)
            now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO node_keys (key_id, secret_hex, created_at) VALUES ('epoch_hmac', ?, ?)",
                    (raw.hex(), now_iso),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            return raw

    def save_nonce(self, nonce: str, resource_uri: str, policy_hash: str, ttl_seconds: int = 600) -> None:
        exp_ts = time.time() + max(30, ttl_seconds)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO issued_nonces (nonce, resource_uri, policy_jcs_sha256, expires_ts, used_at) VALUES (?, ?, ?, ?, NULL)",
                    (nonce, resource_uri, policy_hash, exp_ts),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def consume_nonce(self, nonce: str, resource_uri: str = "", policy_hash: str = "") -> None:
        now_ts = time.time()
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT resource_uri, policy_jcs_sha256, expires_ts, used_at FROM issued_nonces WHERE nonce = ?",
                    (nonce,),
                ).fetchone()
                if row is None:
                    raise ValueError("Unknown or expired server challenge nonce")
                if row["used_at"] is not None:
                    raise ValueError("Challenge nonce already consumed (replay rejected)")
                if now_ts > float(row["expires_ts"]):
                    raise ValueError("Challenge nonce expired")
                if row["resource_uri"] and resource_uri and row["resource_uri"] != resource_uri:
                    raise ValueError("Challenge nonce resource_uri mismatch")
                if row["policy_jcs_sha256"] and policy_hash and row["policy_jcs_sha256"] != policy_hash:
                    raise ValueError("Challenge nonce policy_jcs_sha256 mismatch")
                cur = self._conn.execute(
                    "UPDATE issued_nonces SET used_at = ? WHERE nonce = ? AND used_at IS NULL",
                    (now_iso, nonce),
                )
                if cur.rowcount != 1:
                    raise ValueError("Challenge nonce race condition / replay rejected")
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def save_grant(self, grant: Dict[str, Any], subject_pseudonym: str) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO policy_grants (
                        grant_id, subject_pseudonym, access_layer, loa, resource_uri,
                        policy_jcs_sha256, dpv_purpose, ephemeral_pub_hex, cnf_jkt,
                        max_queries, used_queries, expires_ts, revoked, grant_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        grant["grant_id"],
                        subject_pseudonym,
                        grant["access_layer"],
                        grant["loa"],
                        grant.get("resource_uri") or "",
                        grant["policy_jcs_sha256"],
                        grant.get("dpv_purpose") or "",
                        grant["ephemeral_pub_hex"],
                        grant["cnf_jkt"],
                        int(grant["max_queries"]),
                        int(grant.get("used_queries") or 0),
                        float(grant["expires_ts"]),
                        1 if grant.get("revoked") else 0,
                        json.dumps(grant),
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def consume_grant(self, grant_id: str, required_layer: str, resource_uri: str = "") -> Optional[Dict[str, Any]]:
        now_ts = time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT * FROM policy_grants WHERE grant_id = ?",
                    (grant_id,),
                ).fetchone()
                if row is None or int(row["revoked"]) != 0 or now_ts > float(row["expires_ts"]):
                    self._conn.execute("ROLLBACK")
                    return None
                if int(row["used_queries"]) >= int(row["max_queries"]):
                    self._conn.execute("ROLLBACK")
                    return None
                if row["resource_uri"] and resource_uri and row["resource_uri"] != resource_uri:
                    self._conn.execute("ROLLBACK")
                    raise PermissionError(f"Grant bound to resource '{row['resource_uri']}', cannot access '{resource_uri}'")
                self._conn.execute(
                    "UPDATE policy_grants SET used_queries = used_queries + 1 WHERE grant_id = ?",
                    (grant_id,),
                )
                self._conn.execute("COMMIT")
                return json.loads(row["grant_json"])
            except Exception:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
                raise

    def record_dpop_jti(self, jti: str, ttl_seconds: int = 120) -> None:
        now_ts = time.time()
        exp_ts = now_ts + ttl_seconds
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM used_dpop_jtis WHERE expires_ts < ?", (now_ts,))
                row = self._conn.execute("SELECT jti FROM used_dpop_jtis WHERE jti = ?", (jti,)).fetchone()
                if row is not None:
                    raise ValueError("Replayed DPoP jti rejected")
                self._conn.execute("INSERT INTO used_dpop_jtis (jti, expires_ts) VALUES (?, ?)", (jti, exp_ts))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def append_receipt_and_escrow(
        self,
        sign_fn: Any,
        unsigned_receipt: Dict[str, Any],
        actor_pseudonym: str,
        escrow_env: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        import hashlib

        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            node_priv = self.get_or_create_node_key()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                last = self._conn.execute("SELECT seq, receipt_hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
                prev_hash = last["receipt_hash"] if last is not None else "genesis"
                next_seq = (int(last["seq"]) + 1) if last is not None else 1
                payload = dict(unsigned_receipt)
                payload.setdefault("receipt_id", f"rcpt_{next_seq:06d}")
                payload["prev_receipt_hash"] = prev_hash
                signed = sign_fn(payload, node_priv)
                raw = json.dumps(signed, separators=(",", ":")).encode("utf-8")
                rcpt_hash = "sha256:" + hashlib.sha256(raw).hexdigest()
                self._conn.execute(
                    """
                    INSERT INTO audit_events (receipt_id, grant_id, actor_pseudonym, prev_receipt_hash, receipt_hash, receipt_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (signed["receipt_id"], signed["grant_id"], actor_pseudonym, prev_hash, rcpt_hash, raw.decode("utf-8"), now_iso),
                )
                if escrow_env is not None:
                    self._conn.execute(
                        "INSERT INTO audit_escrow (receipt_id, alg, epk, nonce, ciphertext, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (signed["receipt_id"], escrow_env["alg"], escrow_env["epk"], escrow_env["nonce"], escrow_env["ciphertext"], now_iso),
                    )
                self._conn.execute("COMMIT")
                return signed
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
