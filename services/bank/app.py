"""Банк: рахунки покупців і атомарне списання коштів (Рівень 1)."""
import os
from contextlib import contextmanager

import pymysql
from flask import Flask, jsonify, request

app = Flask(__name__)

DB = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "admin"),
    "password": os.getenv("DB_PASSWORD", ""),
}
DB_NAME = os.getenv("DB_NAME", "bank")

CUSTOMERS = [f"u{n}" for n in range(1, 21)]
START_BALANCE = 1500


@contextmanager
def connect(database=DB_NAME):
    conn = pymysql.connect(
        **DB,
        database=database,
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )
    try:
        with conn.cursor() as cur:
            yield cur
    finally:
        conn.close()


def prepare_database():
    with connect(database=None) as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}`")
    with connect() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS accounts (
                   user_id VARCHAR(64) PRIMARY KEY,
                   balance INT NOT NULL)"""
        )
        cur.executemany(
            "INSERT IGNORE INTO accounts (user_id, balance) VALUES (%s, %s)",
            [(u, START_BALANCE) for u in CUSTOMERS],
        )


@app.post("/reset")
def reset():
    with connect() as cur:
        cur.executemany(
            """INSERT INTO accounts (user_id, balance) VALUES (%s, %s)
               ON DUPLICATE KEY UPDATE balance = VALUES(balance)""",
            [(u, START_BALANCE) for u in CUSTOMERS],
        )
    return jsonify({"status": "ok"})


@app.get("/state")
def state():
    with connect() as cur:
        cur.execute("SELECT user_id, balance FROM accounts")
        balances = {row["user_id"]: row["balance"] for row in cur.fetchall()}
    return jsonify({"balances": balances})


@app.post("/charge")
def charge():
    """Списання одним UPDATE: умова balance >= amount не дає піти в мінус."""
    body = request.get_json(force=True)
    amount = int(body["amount"])
    with connect() as cur:
        cur.execute(
            "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
            (amount, body["user"], amount),
        )
        charged = cur.rowcount > 0
    if not charged:
        return jsonify({"error": "insufficient_funds"}), 402
    return jsonify({"status": "charged"})


if __name__ == "__main__":
    prepare_database()
    app.run(host="0.0.0.0", port=8082)
