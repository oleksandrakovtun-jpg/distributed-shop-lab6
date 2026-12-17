"""Магазин: оркестрація замовлення «склад → банк → квитанція в S3» (Рівень 1)."""
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import boto3
import pymysql
import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

DB = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "admin"),
    "password": os.getenv("DB_PASSWORD", ""),
}
DB_NAME = os.getenv("DB_NAME", "shop")

WAREHOUSE_URL = os.getenv("WAREHOUSE_URL", "http://127.0.0.1:8081").rstrip("/")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8082").rstrip("/")
S3_BUCKET = os.getenv("S3_BUCKET", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
HTTP_TIMEOUT = 5
DEFAULT_PRICE = 1000

s3 = boto3.client("s3", region_name=AWS_REGION) if S3_BUCKET else None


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
            """CREATE TABLE IF NOT EXISTS orders (
                   order_id VARCHAR(64) PRIMARY KEY,
                   user_id VARCHAR(64) NOT NULL,
                   product_id VARCHAR(64) NOT NULL,
                   qty INT NOT NULL,
                   amount INT NOT NULL,
                   status VARCHAR(16) NOT NULL,
                   created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"""
        )


def record_order(order, status):
    with connect() as cur:
        cur.execute(
            """INSERT INTO orders (order_id, user_id, product_id, qty, amount, status)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (order["id"], order["user"], order["product"], order["qty"], order["amount"], status),
        )


def store_receipt(order):
    """Чек підтвердженого замовлення: receipts/<order_id>.json у бакеті S3."""
    if s3 is None:
        return
    receipt = {
        "order_id": order["id"],
        "user": order["user"],
        "product": order["product"],
        "qty": order["qty"],
        "total_amount": order["amount"],
        "status": "CONFIRMED",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=f"receipts/{order['id']}.json",
        Body=json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


def fail(error, code):
    return jsonify({"error": error}), code


def give_back_stock(order):
    """Компенсація резервування; збій повернення не повинен ламати відповідь клієнту."""
    try:
        requests.post(
            f"{WAREHOUSE_URL}/release",
            json={"product": order["product"], "qty": order["qty"]},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        app.logger.error("release failed for %s: %s", order["id"], exc)


def place_order(order):
    # Крок 1: резервування на складі
    try:
        stock_reply = requests.post(
            f"{WAREHOUSE_URL}/reserve",
            json={"product": order["product"], "qty": order["qty"]},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException:
        return fail("service_unavailable", 503)

    if stock_reply.status_code == 409:
        order["amount"] = DEFAULT_PRICE * order["qty"]
        record_order(order, "FAILED")
        return fail("out_of_stock", 409)
    if not stock_reply.ok:
        return fail("service_unavailable", 503)

    order["amount"] = int(stock_reply.json().get("price", DEFAULT_PRICE)) * order["qty"]

    # Крок 2: списання коштів у банку
    try:
        bank_reply = requests.post(
            f"{BANK_URL}/charge",
            json={"user": order["user"], "amount": order["amount"]},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException:
        give_back_stock(order)
        return fail("service_unavailable", 503)

    if bank_reply.status_code == 402:
        give_back_stock(order)
        record_order(order, "FAILED")
        return fail("insufficient_funds", 402)
    if not bank_reply.ok:
        give_back_stock(order)
        return fail("service_unavailable", 503)

    # Крок 3: підтвердження та квитанція
    record_order(order, "CONFIRMED")
    store_receipt(order)
    return jsonify({"order_id": order["id"], "status": "CONFIRMED"}), 201


@app.post("/orders")
def create_order():
    body = request.get_json(force=True)
    order = {
        "id": str(uuid.uuid4()),
        "user": body["user"],
        "product": body.get("product", "p1"),
        "qty": int(body.get("qty", 1)),
        "amount": 0,
    }
    return place_order(order)


@app.get("/orders/<order_id>")
def get_order(order_id):
    with connect() as cur:
        cur.execute(
            """SELECT order_id, user_id AS user, product_id AS product, qty, status
               FROM orders WHERE order_id = %s""",
            (order_id,),
        )
        row = cur.fetchone()
    if row is None:
        return fail("not_found", 404)
    return jsonify(row)


@app.get("/state")
def system_state():
    stock = requests.get(f"{WAREHOUSE_URL}/state", timeout=HTTP_TIMEOUT).json()["stock"]
    balances = requests.get(f"{BANK_URL}/state", timeout=HTTP_TIMEOUT).json()["balances"]
    orders = {"CONFIRMED": 0, "FAILED": 0, "PENDING": 0}
    with connect() as cur:
        cur.execute("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status")
        for row in cur.fetchall():
            orders[row["status"]] = row["cnt"]
    return jsonify({"stock": stock, "balances": balances, "orders": orders})


@app.post("/admin/reset")
def admin_reset():
    for url in (WAREHOUSE_URL, BANK_URL):
        requests.post(f"{url}/reset", timeout=HTTP_TIMEOUT).raise_for_status()
    with connect() as cur:
        cur.execute("DELETE FROM orders")
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    prepare_database()
    app.run(host="0.0.0.0", port=8080)
