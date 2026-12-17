"""Склад: залишки товарів, резервування та повернення (Рівень 1)."""
import os
import time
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
DB_NAME = os.getenv("DB_NAME", "warehouse")
# Демонстраційний режим: некоректне «прочитати – перевірити – записати» (сценарій 1.2А)
NAIVE_MODE = os.getenv("NAIVE_MODE", "0") == "1"
NAIVE_PAUSE = 0.2

START_PRODUCT = ("p1", "Зарядна станція", 1000, 10)


@contextmanager
def connect(database=DB_NAME):
    """З'єднання з autocommit: кожна команда UPDATE виконується окремою транзакцією."""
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
            """CREATE TABLE IF NOT EXISTS products (
                   id VARCHAR(64) PRIMARY KEY,
                   name VARCHAR(255) NOT NULL,
                   price INT NOT NULL,
                   stock INT NOT NULL)"""
        )
        cur.execute(
            "INSERT IGNORE INTO products (id, name, price, stock) VALUES (%s, %s, %s, %s)",
            START_PRODUCT,
        )


def out_of_stock():
    return jsonify({"error": "out_of_stock"}), 409


@app.post("/reset")
def reset():
    with connect() as cur:
        cur.execute(
            """INSERT INTO products (id, name, price, stock) VALUES (%s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE price = VALUES(price), stock = VALUES(stock)""",
            START_PRODUCT,
        )
    return jsonify({"status": "ok"})


@app.get("/state")
def state():
    with connect() as cur:
        cur.execute("SELECT id, stock FROM products")
        stock = {row["id"]: row["stock"] for row in cur.fetchall()}
    return jsonify({"stock": stock})


def reserve_naive(cur, product, qty):
    """Некоректна версія: між перевіркою і записом інші запити встигають змінити залишок."""
    cur.execute("SELECT price, stock FROM products WHERE id = %s", (product,))
    row = cur.fetchone()
    if row is None or row["stock"] < qty:
        return None
    time.sleep(NAIVE_PAUSE)
    cur.execute("UPDATE products SET stock = %s WHERE id = %s", (row["stock"] - qty, product))
    return row["price"]


def reserve_atomic(cur, product, qty):
    """Перевірка й зменшення залишку виконуються однією командою UPDATE."""
    cur.execute(
        "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s",
        (qty, product, qty),
    )
    if cur.rowcount == 0:
        return None
    cur.execute("SELECT price FROM products WHERE id = %s", (product,))
    return cur.fetchone()["price"]


@app.post("/reserve")
def reserve():
    body = request.get_json(force=True)
    product, qty = body["product"], int(body["qty"])
    with connect() as cur:
        price = (reserve_naive if NAIVE_MODE else reserve_atomic)(cur, product, qty)
    if price is None:
        return out_of_stock()
    return jsonify({"status": "reserved", "price": price})


@app.post("/release")
def release():
    """Компенсація: повертає раніше зарезервований товар на склад."""
    body = request.get_json(force=True)
    with connect() as cur:
        cur.execute(
            "UPDATE products SET stock = stock + %s WHERE id = %s",
            (int(body["qty"]), body["product"]),
        )
    return jsonify({"status": "released"})


if __name__ == "__main__":
    prepare_database()
    app.run(host="0.0.0.0", port=8081)
