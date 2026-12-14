import sys
import requests

SHOP_URL = sys.argv[1].rstrip("/")
state = requests.get(f"{SHOP_URL}/state", timeout=10).json()
print("GET /state:", state)

stock = state["stock"]["p1"]
balances = state["balances"]
orders = state["orders"]
prepared_wh = state["prepared"]["warehouse"]
prepared_bank = state["prepared"]["bank"]

assert stock >= 0, f"Від'ємний залишок: {stock}"
assert orders["PENDING"] == 0, f"Є PENDING замовлення: {orders}"
assert prepared_wh == 0 and prepared_bank == 0, f"Є PREPARED транзакції: {state['prepared']}"

for u, bal in balances.items():
    assert bal >= 0, f"Від'ємний баланс {u}: {bal}"

total_spent = sum(1500 - bal for bal in balances.values())
assert total_spent == orders["CONFIRMED"] * 1000, (
    f"Списано {total_spent}, а CONFIRMED*1000 = {orders['CONFIRMED']*1000}"
)
assert stock + orders["CONFIRMED"] == 10, (
    f"Порушено інваріант: stock({stock}) + confirmed({orders['CONFIRMED']}) != 10"
)
print("УСІ ПЕРЕВІРКИ РОЗДІЛУ 8 ПРОЙДЕНО УСПІШНО!")