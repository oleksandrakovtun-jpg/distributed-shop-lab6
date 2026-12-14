import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
import boto3
from flask import Flask, jsonify, request
import pymysql
import requests

app = Flask(__name__)

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "admin")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "shop")

WAREHOUSE_URL = os.getenv("WAREHOUSE_URL", "http://127.0.0.1:8081").rstrip("/")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8082").rstrip("/")
S3_BUCKET = os.getenv("S3_BUCKET", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
USE_2PC = os.getenv("USE_2PC", "1") == "1"

PRODUCT_PRICES = {"p1": 1000}
s3_client = boto3.client("s3", region_name=AWS_REGION) if S3_BUCKET else None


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
                CREATE TABLE IF NOT EXISTS orders (
                    order_id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(64) NOT NULL,
                    product_id VARCHAR(64) NOT NULL,
                    qty INT NOT NULL,
                    amount INT NOT NULL,
                    status VARCHAR(16) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tx_log (
                    tx_id VARCHAR(64) PRIMARY KEY,
                    state VARCHAR(16) NOT NULL,
                    wh_done TINYINT(1) NOT NULL DEFAULT 0,
                    bank_done TINYINT(1) NOT NULL DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                )
            """)
    finally:
        conn.close()


def save_receipt_to_s3(order_id, user_id, product_id, qty, total_amount):
    if not s3_client or not S3_BUCKET:
        return
    payload = {
        "order_id": order_id,
        "user": user_id,
        "product": product_id,
        "qty": qty,
        "total_amount": total_amount,
        "status": "CONFIRMED",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    s3_client.put_object(
        Bucket=S3_BUCKET,
        Key=f"receipts/{order_id}.json",
        Body=json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


def deliver_decision(tx_id, decision, wh_done, bank_done):
    endpoint = "commit" if decision == "COMMIT" else "abort"
    if not wh_done:
        try:
            r = requests.post(f"{WAREHOUSE_URL}/tx/{tx_id}/{endpoint}", timeout=5)
            if r.ok:
                wh_done = 1
                print(f"[2PC] tx={tx_id} warehouse {endpoint} ACK: {r.text}", flush=True)
        except requests.RequestException as e:
            print(f"[2PC] tx={tx_id} warehouse {endpoint} failed: {e}", flush=True)

    if not bank_done:
        try:
            r = requests.post(f"{BANK_URL}/tx/{tx_id}/{endpoint}", timeout=5)
            if r.ok:
                bank_done = 1
                print(f"[2PC] tx={tx_id} bank {endpoint} ACK: {r.text}", flush=True)
        except requests.RequestException as e:
            print(f"[2PC] tx={tx_id} bank {endpoint} failed: {e}", flush=True)

    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tx_log SET wh_done=%s, bank_done=%s WHERE tx_id=%s",
                (wh_done, bank_done, tx_id),
            )
    finally:
        conn.close()


def recover_on_startup():
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tx_id, state, wh_done, bank_done
                FROM tx_log
                WHERE state='STARTED' OR wh_done=0 OR bank_done=0
                """
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    for row in rows:
        tx_id = row["tx_id"]
        state = row["state"]
        if state == "STARTED":
            print(f"[RECOVERY] tx={tx_id} found in STARTED -> ABORT", flush=True)
            conn = get_conn(autocommit=False)
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE tx_log SET state='ABORT' WHERE tx_id=%s", (tx_id,))
                    cur.execute("UPDATE orders SET status='FAILED' WHERE order_id=%s", (tx_id,))
                conn.commit()
            finally:
                conn.close()
            deliver_decision(tx_id, "ABORT", 0, 0)
        elif state == "COMMIT":
            conn = get_conn(autocommit=True)
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE orders SET status='CONFIRMED' WHERE order_id=%s", (tx_id,))
                    cur.execute(
                        "SELECT user_id, product_id, qty, amount FROM orders WHERE order_id=%s",
                        (tx_id,),
                    )
                    order = cur.fetchone()
            finally:
                conn.close()
            if order:
                save_receipt_to_s3(
                    tx_id, order["user_id"], order["product_id"], order["qty"], order["amount"]
                )
            deliver_decision(tx_id, "COMMIT", row["wh_done"], row["bank_done"])
        elif state == "ABORT":
            deliver_decision(tx_id, "ABORT", row["wh_done"], row["bank_done"])


def retry_loop():
    while True:
        time.sleep(5)
        try:
            conn = get_conn(autocommit=True)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT tx_id, state, wh_done, bank_done
                        FROM tx_log
                        WHERE state IN ('COMMIT', 'ABORT') AND (wh_done=0 OR bank_done=0)
                        """
                    )
                    rows = cur.fetchall()
            finally:
                conn.close()
            for row in rows:
                deliver_decision(row["tx_id"], row["state"], row["wh_done"], row["bank_done"])
        except Exception as e:
            print(f"[RETRY] error: {e}", flush=True)


def create_order_level1(order_id, user_id, product_id, qty):
    try:
        r_wh = requests.post(
            f"{WAREHOUSE_URL}/reserve",
            json={"product": product_id, "qty": qty},
            timeout=5,
        )
    except requests.RequestException:
        return jsonify({"error": "service_unavailable"}), 503

    if r_wh.status_code == 409:
        conn = get_conn(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO orders (order_id, user_id, product_id, qty, amount, status)
                    VALUES (%s, %s, %s, %s, %s, 'FAILED')
                    """,
                    (order_id, user_id, product_id, qty, PRODUCT_PRICES.get(product_id, 1000) * qty),
                )
        finally:
            conn.close()
        return jsonify({"error": "out_of_stock"}), 409
    if not r_wh.ok:
        return jsonify({"error": "service_unavailable"}), 503

    amount = int(r_wh.json().get("price", PRODUCT_PRICES.get(product_id, 1000))) * qty
    try:
        r_bank = requests.post(
            f"{BANK_URL}/charge",
            json={"user": user_id, "amount": amount},
            timeout=5,
        )
    except requests.RequestException:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=5)
        return jsonify({"error": "service_unavailable"}), 503

    if r_bank.status_code == 402:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=5)
        conn = get_conn(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO orders (order_id, user_id, product_id, qty, amount, status)
                    VALUES (%s, %s, %s, %s, %s, 'FAILED')
                    """,
                    (order_id, user_id, product_id, qty, amount),
                )
        finally:
            conn.close()
        return jsonify({"error": "insufficient_funds"}), 402
    if not r_bank.ok:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=5)
        return jsonify({"error": "service_unavailable"}), 503

    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO orders (order_id, user_id, product_id, qty, amount, status)
                VALUES (%s, %s, %s, %s, %s, 'CONFIRMED')
                """,
                (order_id, user_id, product_id, qty, amount),
            )
    finally:
        conn.close()

    save_receipt_to_s3(order_id, user_id, product_id, qty, amount)
    return jsonify({"order_id": order_id, "status": "CONFIRMED"}), 201


def create_order_2pc(tx_id, user_id, product_id, qty):
    amount = PRODUCT_PRICES.get(product_id, 1000) * qty
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO tx_log (tx_id, state) VALUES (%s, 'STARTED')", (tx_id,))
            cur.execute(
                """
                INSERT INTO orders (order_id, user_id, product_id, qty, amount, status)
                VALUES (%s, %s, %s, %s, %s, 'PENDING')
                """,
                (tx_id, user_id, product_id, qty, amount),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    print(f"[2PC] tx={tx_id} STARTED user={user_id} product={product_id} qty={qty}", flush=True)

    wh_vote, wh_reason = "NO", "service_unavailable"
    bank_vote, bank_reason = "NO", "service_unavailable"
    unavailable = False

    try:
        wh_body = requests.post(
            f"{WAREHOUSE_URL}/tx/{tx_id}/prepare",
            json={"product": product_id, "qty": qty},
            timeout=5,
        ).json()
        wh_vote = wh_body.get("vote", "NO")
        wh_reason = wh_body.get("reason", "")
    except requests.RequestException:
        unavailable = True

    try:
        bank_body = requests.post(
            f"{BANK_URL}/tx/{tx_id}/prepare",
            json={"user": user_id, "amount": amount},
            timeout=5,
        ).json()
        bank_vote = bank_body.get("vote", "NO")
        bank_reason = bank_body.get("reason", "")
    except requests.RequestException:
        unavailable = True

    print(
        f"[2PC] tx={tx_id} votes: warehouse={wh_vote} ({wh_reason}), bank={bank_vote} ({bank_reason})",
        flush=True,
    )

    decision = "COMMIT" if (wh_vote == "YES" and bank_vote == "YES") else "ABORT"
    delay = int(os.getenv("DECISION_DELAY", "0"))
    if delay > 0 and decision == "COMMIT":
        print(f"[2PC] tx={tx_id} sleeping DECISION_DELAY={delay}s before decision...", flush=True)
        time.sleep(delay)

    order_status = "CONFIRMED" if decision == "COMMIT" else "FAILED"
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE tx_log SET state=%s WHERE tx_id=%s", (decision, tx_id))
            cur.execute("UPDATE orders SET status=%s WHERE order_id=%s", (order_status, tx_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    print(f"[2PC] tx={tx_id} DECISION={decision}", flush=True)

    if decision == "COMMIT":
        save_receipt_to_s3(tx_id, user_id, product_id, qty, amount)

    deliver_decision(tx_id, decision, 0, 0)

    if decision == "COMMIT":
        return jsonify({"order_id": tx_id, "status": "CONFIRMED"}), 201
    if unavailable:
        return jsonify({"error": "service_unavailable"}), 503
    if wh_reason == "out_of_stock":
        return jsonify({"error": "out_of_stock"}), 409
    if bank_reason == "insufficient_funds":
        return jsonify({"error": "insufficient_funds"}), 402
    return jsonify({"error": "aborted"}), 409


@app.post("/orders")
def create_order():
    data = request.get_json(force=True)
    user_id = data["user"]
    product_id = data.get("product", "p1")
    qty = int(data.get("qty", 1))
    order_id = str(uuid.uuid4())
    if USE_2PC:
        return create_order_2pc(order_id, user_id, product_id, qty)
    return create_order_level1(order_id, user_id, product_id, qty)


@app.get("/orders/<order_id>")
def get_order(order_id):
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT order_id, user_id, product_id, qty, status FROM orders WHERE order_id=%s",
                (order_id,),
            )
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "not_found"}), 404
            return jsonify(row), 200
    finally:
        conn.close()


@app.get("/state")
def get_state():
    wh = requests.get(f"{WAREHOUSE_URL}/state", timeout=5).json()
    bank = requests.get(f"{BANK_URL}/state", timeout=5).json()
    conn = get_conn(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status")
            orders = {"CONFIRMED": 0, "FAILED": 0, "PENDING": 0}
            for r in cur.fetchall():
                orders[r["status"]] = r["cnt"]
    finally:
        conn.close()

    return jsonify({
        "stock": wh.get("stock", {}),
        "balances": bank.get("balances", {}),
        "orders": orders,
        "prepared": {
            "warehouse": wh.get("prepared", 0),
            "bank": bank.get("prepared", 0),
        },
    }), 200


@app.post("/admin/reset")
def admin_reset():
    requests.post(f"{WAREHOUSE_URL}/reset", timeout=5).raise_for_status()
    requests.post(f"{BANK_URL}/reset", timeout=5).raise_for_status()
    conn = get_conn(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM orders")
            cur.execute("DELETE FROM tx_log")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    init_db()
    recover_on_startup()
    threading.Thread(target=retry_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=8080, threaded=True)