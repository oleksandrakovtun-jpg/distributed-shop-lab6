import sys
from concurrent.futures import ThreadPoolExecutor
import requests

SHOP_URL = sys.argv[1].rstrip("/")


def buy_u1(_):
    r = requests.post(
        f"{SHOP_URL}/orders",
        json={"user": "u1", "product": "p1", "qty": 1},
        timeout=20,
    )
    return r.status_code, r.json()


with ThreadPoolExecutor(max_workers=2) as ex:
    results = list(ex.map(buy_u1, range(2)))

for code, body in results:
    print((code, body))