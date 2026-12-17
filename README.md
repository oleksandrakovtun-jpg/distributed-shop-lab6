# Distributed Shop (Lab 6, Level 1)

Інтернет-магазин із трьох незалежних сервісів у AWS: **Магазин** (8080), **Склад** (8081) і **Банк** (8082) працюють на окремих EC2, кожен зі своєю базою в одному екземплярі Amazon RDS MySQL. Квитанції підтверджених замовлень зберігаються в Amazon S3 (`receipts/<order_id>.json`). Реалізовано **Рівень 1** — коректна робота за конкурентних запитів без двофазного підтвердження.

## Як оформлюється замовлення

1. Магазин викликає `POST /reserve` на Складі — один `UPDATE ... WHERE stock >= qty`; якщо рядок не змінено, відповідь `409 out_of_stock`.
2. Магазин викликає `POST /charge` у Банку — один `UPDATE ... WHERE balance >= amount`; якщо рядок не змінено, відповідь `402 insufficient_funds`.
3. Якщо Банк відмовив, Магазин повертає товар викликом `POST /release` і записує замовлення як `FAILED`.
4. Успіх: замовлення `CONFIRMED`, чек у S3, відповідь `201`.

Змінна `NAIVE_MODE=1` на Складі вмикає навмисно некоректне резервування (читання, пауза 0,2 с, запис) для демонстрації втрачених оновлень.

## Структура

```
services/shop/        Магазин: /orders, /orders/<id>, /state, /admin/reset
services/warehouse/   Склад: /reserve, /release, /state, /reset
services/bank/        Банк: /charge, /state, /reset
deploy/up.sh          створення всієї інфраструктури (EC2, RDS, S3, Security Groups)
deploy/down.sh        видалення всіх ресурсів
deploy/backup.sh      резервна копія БД у S3 (запускається на інстансі магазину)
tests/                load_sale.py, double_click.py, verify_state.py
```

## Розгортання (AWS CloudShell, Learner Lab)

```bash
git clone https://github.com/oleksandrakovtun-jpg/distributed-shop-lab6.git
cd distributed-shop-lab6 && chmod +x deploy/*.sh
export REPO_URL=https://github.com/oleksandrakovtun-jpg/distributed-shop-lab6.git
export DB_PASS='<your-password>'
./deploy/up.sh && source deploy/env.sh
curl -s http://$SHOP_IP:8080/state
```

## Сценарії

```bash
python3 tests/load_sale.py   http://$SHOP_IP:8080   # 20 покупців, 10 одиниць товару
python3 tests/verify_state.py http://$SHOP_IP:8080  # перевірка інваріантів
python3 tests/double_click.py http://$SHOP_IP:8080  # подвійне натискання u1
./deploy/down.sh                                    # видалення ресурсів
```

Секрети (`*.pem`, `deploy/state.json`, `deploy/env.sh`, `.env`) виключено через `.gitignore`; пароль БД передається лише змінною `DB_PASS`.
