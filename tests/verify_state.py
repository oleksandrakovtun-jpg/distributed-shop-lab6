"""Перевірка інваріантів системи після сценарію (виконується після reset + навантаження)."""
import sys

import requests

SHOP = sys.argv[1].rstrip("/")
INITIAL_STOCK = 10
PRICE = 1000
INITIAL_BALANCE = 1500

state = requests.get(f"{SHOP}/state", timeout=10).json()
print("GET /state:", state)

stock = state["stock"]["p1"]
balances = state["balances"]
orders = state["orders"]
confirmed = orders["CONFIRMED"]
spent = sum(INITIAL_BALANCE - value for value in balances.values())

checks = [
    (stock >= 0, f"залишок товару від'ємний: {stock}"),
    (orders["PENDING"] == 0, f"є замовлення в статусі PENDING: {orders}"),
    (all(v >= 0 for v in balances.values()), "є від'ємний баланс покупця"),
    (spent == confirmed * PRICE, f"списано {spent}, очікувалось {confirmed * PRICE}"),
    (
        stock + confirmed == INITIAL_STOCK,
        f"порушено баланс товару: stock({stock}) + підтверджено({confirmed}) != {INITIAL_STOCK}",
    ),
]

problems = [text for ok, text in checks if not ok]
if problems:
    for text in problems:
        print("ПОМИЛКА:", text)
    sys.exit(1)
print("Усі перевірки пройдено успішно.")
