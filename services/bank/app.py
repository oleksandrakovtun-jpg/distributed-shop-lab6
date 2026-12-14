import os
from flask import Flask, jsonify, request
import pymysql

app = Flask(__name__)

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "admin")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "bank")


def get_conn(autocommit=True, db=DB_NAME):
    return pymysql.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASSWORD,
        database=db,
        autocommit=autocommit,
        cursorclass=pymysql.cursors.DictCursor,
    )


def init_db():
    conn = get_conn(autocommit=True, db=None)
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}`")
    finally:
        conn.close()

    conn = get_conn(autocommit=True, db=DB_NAME)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    user_id VARCHAR(64) PRIMARY KEY,
                    balance INT NOT NULL
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tx_records (
                    tx_id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(64) NOT NULL,
                    amount INT NOT NULL,
                    state VARCHAR(16) NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                )
            """)
            for i in range(1, 21):
                cur.execute(
                    "INSERT IGNORE INTO accounts (user_id, balance) VALUES (%s, 1500)",
                    (f"u{i}",),
                )
    finally:
        conn.close()


@app.post("/reset")
def reset():
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tx_records")
            for i in range(1, 21):
                cur.execute(
                    """
                    INSERT INTO accounts (user_id, balance) VALUES (%s, 1500)
                    ON DUPLICATE KEY UPDATE balance=1500
                    """,
                    (f"u{i}",),
                )
        conn.commit()
        return jsonify({"status": "ok"}), 200
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/state")
def state():
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, balance FROM accounts")
            balances = {r["user_id"]: r["balance"] for r in cur.fetchall()}
            cur.execute("SELECT COUNT(*) AS cnt FROM tx_records WHERE state='PREPARED'")
            prepared = cur.fetchone()["cnt"]
        return jsonify({"balances": balances, "prepared": prepared}), 200
    finally:
        conn.close()


@app.post("/charge")
def charge():
    data = request.get_json(force=True)
    user_id = data["user"]
    amount = int(data["amount"])
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = balance - %s WHERE user_id=%s AND balance >= %s",
                (amount, user_id, amount),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "insufficient_funds"}), 402
        return jsonify({"status": "charged"}), 200
    finally:
        conn.close()


@app.post("/tx/<tx_id>/prepare")
def tx_prepare(tx_id):
    data = request.get_json(force=True)
    user_id = data["user"]
    amount = int(data["amount"])

    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM tx_records WHERE tx_id=%s", (tx_id,))
            existing = cur.fetchone()
            if existing:
                conn.commit()
                if existing["state"] in ("PREPARED", "COMMITTED"):
                    return jsonify({"vote": "YES"}), 200
                return jsonify({"vote": "NO", "reason": "already_aborted"}), 200

            cur.execute(
                "UPDATE accounts SET balance = balance - %s WHERE user_id=%s AND balance >= %s",
                (amount, user_id, amount),
            )
            if cur.rowcount == 0:
                conn.rollback()
                return jsonify({"vote": "NO", "reason": "insufficient_funds"}), 200

            inserted = cur.execute(
                """
                INSERT IGNORE INTO tx_records (tx_id, user_id, amount, state)
                VALUES (%s, %s, %s, 'PREPARED')
                """,
                (tx_id, user_id, amount),
            )
            if inserted == 0:
                cur.execute(
                    "UPDATE accounts SET balance = balance + %s WHERE user_id=%s",
                    (amount, user_id),
                )
                cur.execute("SELECT state FROM tx_records WHERE tx_id=%s", (tx_id,))
                st = cur.fetchone()["state"]
                conn.commit()
                if st in ("PREPARED", "COMMITTED"):
                    return jsonify({"vote": "YES"}), 200
                return jsonify({"vote": "NO", "reason": "already_aborted"}), 200

            conn.commit()
            return jsonify({"vote": "YES"}), 200
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/tx/<tx_id>/commit")
def tx_commit(tx_id):
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM tx_records WHERE tx_id=%s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                conn.rollback()
                return jsonify({"error": "tx_not_found"}), 404
            if row["state"] == "PREPARED":
                cur.execute(
                    "UPDATE tx_records SET state='COMMITTED' WHERE tx_id=%s",
                    (tx_id,),
                )
                conn.commit()
                return jsonify({"state": "COMMITTED"}), 200
            conn.commit()
            return jsonify({"state": row["state"]}), 200
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/tx/<tx_id>/abort")
def tx_abort(tx_id):
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, amount, state FROM tx_records WHERE tx_id=%s FOR UPDATE",
                (tx_id,),
            )
            row = cur.fetchone()
            if not row:
                cur.execute(
                    """
                    INSERT IGNORE INTO tx_records (tx_id, user_id, amount, state)
                    VALUES (%s, '', 0, 'ABORTED')
                    """,
                    (tx_id,),
                )
                conn.commit()
                return jsonify({"state": "ABORTED"}), 200
            if row["state"] == "PREPARED":
                cur.execute(
                    "UPDATE accounts SET balance = balance + %s WHERE user_id=%s",
                    (row["amount"], row["user_id"]),
                )
                cur.execute(
                    "UPDATE tx_records SET state='ABORTED' WHERE tx_id=%s",
                    (tx_id,),
                )
                conn.commit()
                return jsonify({"state": "ABORTED"}), 200
            conn.commit()
            return jsonify({"state": row["state"]}), 200
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/tx/<tx_id>")
def tx_get(tx_id):
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM tx_records WHERE tx_id=%s", (tx_id,))
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "tx_not_found"}), 404
            return jsonify({"state": row["state"]}), 200
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8082)