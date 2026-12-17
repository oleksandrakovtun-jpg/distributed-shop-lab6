"""Сценарій 1.2: 20 покупців (u1–u20) одночасно купують 10 одиниць товару p1."""
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

SHOP = sys.argv[1].rstrip("/")
BUYERS = 20


def purchase(n):
    started = time.perf_counter()
    try:
        reply = requests.post(
            f"{SHOP}/orders",
            json={"user": f"u{n}", "product": "p1", "qty": 1},
            timeout=20,
        )
        status = reply.status_code
    except requests.RequestException:
        status = 0
    return status, time.perf_counter() - started


requests.post(f"{SHOP}/admin/reset", timeout=10).raise_for_status()

with ThreadPoolExecutor(max_workers=BUYERS) as pool:
    outcomes = list(pool.map(purchase, range(1, BUYERS + 1)))

by_status = {}
for status, _ in outcomes:
    by_status[status] = by_status.get(status, 0) + 1
average = sum(spent for _, spent in outcomes) / len(outcomes)

print("Статуси відповідей:", by_status)
print(f"Середній час замовлення: {average:.3f} c")
