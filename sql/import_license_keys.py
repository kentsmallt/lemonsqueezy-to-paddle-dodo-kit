#!/usr/bin/env python3
"""Import exported Lemon Squeezy license keys into the license key bridge (SQLite or PostgreSQL).

Zero dependencies for SQLite. PostgreSQL uses psycopg (v3) or psycopg2 if installed.

Examples:
  python3 sql/import_license_keys.py --db bridge.sqlite --license-keys examples/license_keys.csv
  python3 sql/import_license_keys.py --db bridge.sqlite --license-keys keys.json --instances instances.json
  python3 sql/import_license_keys.py --postgres "$DATABASE_URL" --license-keys keys.json --dry-run

The import is idempotent: re-running it updates existing rows by key string.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

SCHEMA = Path(__file__).with_name("license_key_bridge.sql")
VALID_STATUSES = {"inactive", "active", "expired", "disabled"}


def _norm(k: str) -> str:
    return str(k).strip().lower().replace(" ", "_").replace("-", "_")


def _flatten(rec: Any) -> dict[str, Any]:
    if not isinstance(rec, dict):
        raise ValueError("record is not an object")
    if isinstance(rec.get("attributes"), dict):
        out = {_norm(k): v for k, v in rec["attributes"].items()}
        if "id" in rec:
            out.setdefault("id", rec["id"])
        return out
    return {_norm(k): v for k, v in rec.items()}


def load_records(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return []
    if path.suffix.lower() == ".json" or raw.lstrip()[:1] in "[{":
        doc = json.loads(raw)
        if isinstance(doc, dict) and "data" in doc:
            doc = doc["data"] if isinstance(doc["data"], list) else ([doc["data"]] if doc["data"] else [])
        if isinstance(doc, dict):
            doc = [doc]
        return [_flatten(r) for r in doc]
    return [{_norm(k): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k} for row in csv.DictReader(io.StringIO(raw))]


def _bool(v: Any) -> int:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v != 0)
    return int(str(v or "").strip().lower() in {"1", "true", "yes", "t"})


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(float(str(v)))
    except ValueError:
        return None


def _text(v: Any) -> str | None:
    if v is None or v == "":
        return None
    return str(v)


def to_bridge_row(r: dict[str, Any]) -> dict[str, Any] | None:
    key = str(r.get("key") or "").strip()
    if not key:
        return None
    disabled = _bool(r.get("disabled"))
    status = str(r.get("status") or "").strip().lower()
    if status not in VALID_STATUSES:
        status = "disabled" if disabled else "inactive"
    if status == "disabled":
        disabled = 1
    count = _int(r.get("instances_count"))
    if count is None:
        count = _int(r.get("activation_usage")) or 0
    return {
        "license_key": key,
        "ls_license_key_id": _text(r.get("id")),
        "ls_store_id": _text(r.get("store_id")),
        "ls_customer_id": _text(r.get("customer_id")),
        "ls_order_id": _text(r.get("order_id")),
        "ls_order_item_id": _text(r.get("order_item_id")),
        "ls_product_id": _text(r.get("product_id")),
        "customer_email": _text(r.get("user_email") or r.get("customer_email") or r.get("email")),
        "customer_name": _text(r.get("user_name") or r.get("customer_name") or r.get("name")),
        "status": status,
        "disabled": disabled,
        "activation_limit": _int(r.get("activation_limit")),
        "instances_count": count,
        "expires_at": _text(r.get("expires_at")),
        "ls_created_at": _text(r.get("created_at")),
    }


def to_instance_row(r: dict[str, Any], id_to_key: dict[str, str]) -> dict[str, Any] | None:
    iid = _text(r.get("id") or r.get("instance_id"))
    key = _text(r.get("key") or r.get("license_key"))
    if not key:
        lk_id = _text(r.get("license_key_id"))
        key = id_to_key.get(lk_id or "")
    if not iid or not key:
        return None
    return {
        "instance_id": iid,
        "license_key": key,
        "instance_name": _text(r.get("name") or r.get("instance_name")),
        "activated_at": _text(r.get("created_at") or r.get("activated_at")),
        "deactivated_at": _text(r.get("deactivated_at")),
    }


KEY_COLS = [
    "license_key", "ls_license_key_id", "ls_store_id", "ls_customer_id", "ls_order_id", "ls_order_item_id",
    "ls_product_id", "customer_email", "customer_name", "status", "disabled", "activation_limit",
    "instances_count", "expires_at", "ls_created_at",
]
INST_COLS = ["instance_id", "license_key", "instance_name", "activated_at", "deactivated_at"]


def upsert_sql(table: str, cols: list[str], conflict: str, placeholder: str) -> str:
    updates = ", ".join(c + " = excluded." + c for c in cols if c != conflict)
    return (
        "INSERT INTO " + table + " (" + ", ".join(cols) + ") VALUES (" + ", ".join([placeholder] * len(cols)) + ") "
        "ON CONFLICT (" + conflict + ") DO UPDATE SET " + updates + ", updated_at = CURRENT_TIMESTAMP"
        if table == "license_key_bridge"
        else "INSERT INTO " + table + " (" + ", ".join(cols) + ") VALUES (" + ", ".join([placeholder] * len(cols)) + ") "
        "ON CONFLICT (" + conflict + ") DO UPDATE SET " + updates
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import Lemon Squeezy license keys into the license key bridge.")
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--db", help="SQLite database file (created if missing)")
    target.add_argument("--postgres", help="PostgreSQL connection URL (needs psycopg or psycopg2)")
    ap.add_argument("--license-keys", required=True, help="License keys export (.json or .csv)")
    ap.add_argument("--instances", help="Optional license key instances export (.json or .csv)")
    ap.add_argument("--dry-run", action="store_true", help="Parse and report without writing")
    args = ap.parse_args(argv)

    try:
        keys = load_records(Path(args.license_keys))
        instances = load_records(Path(args.instances)) if args.instances else []
    except (OSError, ValueError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2

    rows: list[dict[str, Any]] = []
    skipped = 0
    seen: set[str] = set()
    duplicates = 0
    id_to_key: dict[str, str] = {}
    for r in keys:
        row = to_bridge_row(r)
        if row is None:
            skipped += 1
            continue
        if row["ls_license_key_id"]:
            id_to_key[row["ls_license_key_id"]] = row["license_key"]
        if row["license_key"] in seen:
            duplicates += 1
            continue
        seen.add(row["license_key"])
        rows.append(row)

    inst_rows = []
    inst_skipped = 0
    for r in instances:
        ir = to_instance_row(r, id_to_key)
        if ir is None or ir["license_key"] not in seen:
            inst_skipped += 1
            continue
        inst_rows.append(ir)

    summary = {
        "keys_read": len(keys),
        "keys_imported": len(rows),
        "keys_skipped_missing_key_string": skipped,
        "duplicate_key_strings_skipped": duplicates,
        "instances_imported": len(inst_rows),
        "instances_skipped": inst_skipped,
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        print(json.dumps(summary, indent=2))
        return 0

    schema = SCHEMA.read_text(encoding="utf-8")
    if args.db:
        conn = sqlite3.connect(args.db)
        ph = "?"
    else:
        try:
            import psycopg  # type: ignore
            conn = psycopg.connect(args.postgres)
        except ImportError:
            try:
                import psycopg2  # type: ignore
                conn = psycopg2.connect(args.postgres)
            except ImportError:
                print("error: install psycopg or psycopg2 for PostgreSQL, or use --db for SQLite", file=sys.stderr)
                return 2
        ph = "%s"
    try:
        cur = conn.cursor()
        if args.db:
            cur.execute("PRAGMA foreign_keys = ON")
            conn.executescript(schema)
        else:
            cur.execute(schema)
        for row in rows:
            cur.execute(upsert_sql("license_key_bridge", KEY_COLS, "license_key", ph), [row[c] for c in KEY_COLS])
        for row in inst_rows:
            cur.execute(upsert_sql("license_key_bridge_instances", INST_COLS, "instance_id", ph), [row[c] for c in INST_COLS])
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM license_key_bridge")
        summary["bridge_total_keys"] = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM license_key_bridge_valid")
        summary["bridge_valid_keys"] = cur.fetchone()[0]
    finally:
        conn.close()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
