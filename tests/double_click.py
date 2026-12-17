"""Сценарій 1.3: користувач u1 двічі натискає «Купити» майже одночасно."""
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

SHOP = sys.argv[1].rstrip("/")


def click(_):
    reply = requests.post(
        f"{SHOP}/orders",
        json={"user": "u1", "product": "p1", "qty": 1},
        timeout=20,
    )
    return reply.status_code, reply.json()


with ThreadPoolExecutor(max_workers=2) as pool:
    for outcome in pool.map(click, range(2)):
        print(outcome)
