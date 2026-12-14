import sys
import time
from concurrent.futures import ThreadPoolExecutor
import requests

SHOP_URL = sys.argv[1].rstrip("/")


def buy(user_num):
    t0 = time.perf_counter()
    try:
        r = requests.post(
            f"{SHOP_URL}/orders",
            json={"user": f"u{user_num}", "product": "p1", "qty": 1},
            timeout=20,
        )
        return r.status_code, time.perf_counter() - t0, r.text
    except Exception as e:
        return 0, time.perf_counter() - t0, str(e)


requests.post(f"{SHOP_URL}/admin/reset", timeout=10).raise_for_status()
with ThreadPoolExecutor(max_workers=20) as ex:
    results = list(ex.map(buy, range(1, 21)))

codes = {}
times = []
for code, dt, _ in results:
    codes[code] = codes.get(code, 0) + 1
    times.append(dt)

print("Коди відповідей:", codes)
print(f"Середній час одного замовлення: {sum(times)/len(times):.3f} c")