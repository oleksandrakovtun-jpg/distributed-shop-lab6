# Distributed Shop — Lab 6 (Level 1)

Розподілений інтернет-магазин у хмарі AWS: три незалежні Flask-сервіси на окремих EC2, база даних Amazon RDS MySQL та сховище квитанцій Amazon S3.

**Курс:** «Розподілені бази даних та хмарні сховища», Харківський національний університет імені В.Н. Каразіна  
**Виконала:** Ковтун Олександра, КС-32 · **Рівень:** 1 (атомарний конкурентний доступ)

## Архітектура

| Сервіс | Порт | EC2 | База даних |
|---|---|---|---|
| Магазин (`shop`) | 8080 | t3.micro | `shop` (замовлення) |
| Склад (`warehouse`) | 8081 | t3.micro | `warehouse` (товари, залишки) |
| Банк (`bank`) | 8082 | t3.micro | `bank` (рахунки) |
| Квитанції | — | S3 | `receipts/<order_id>.json`, `backups/` |

Усі БД розташовані в одному екземплярі RDS MySQL (Single-AZ, без публічного доступу). Доступ між сервісами обмежено Security Group: склад і банк приймають запити лише від магазину.

## Логіка замовлення (Рівень 1)

1. Магазин викликає `POST /reserve` на складі: `UPDATE ... SET stock = stock - qty WHERE id=? AND stock >= qty` (атомарно; при `rowcount = 0` → 409).
2. Магазин викликає `POST /charge` у банку: `UPDATE ... SET balance = balance - amount WHERE user_id=? AND balance >= amount` (при `rowcount = 0` → 402).
3. Якщо банк відмовив — магазин викликає `POST /release` (компенсація), замовлення = `FAILED`.
4. Успіх — замовлення `CONFIRMED`, квитанція зберігається в S3.

> У коді є додатковий режим 2PC (`USE_2PC=1`), у Рівні 1 він вимкнений (`USE_2PC=0` за замовчуванням в `up.sh`).

## Структура

```
services/{shop,warehouse,bank}/   app.py + requirements.txt
deploy/up.sh                      створення всієї інфраструктури
deploy/down.sh                    видалення всіх ресурсів
deploy/backup.sh                  резервна копія БД (mysqldump → S3)
tests/load_sale.py                20 покупок на 10 одиниць товару
tests/double_click.py             подвійне натискання одного користувача
tests/verify_state.py             перевірка інваріантів
```

## Розгортання

У AWS CloudShell (Learner Lab запущено):

```bash
git clone https://github.com/oleksandrakovtun-jpg/distributed-shop-lab6.git
cd distributed-shop-lab6 && chmod +x deploy/*.sh
export REPO_URL=https://github.com/oleksandrakovtun-jpg/distributed-shop-lab6.git
export DB_PASS='<your-password>'
./deploy/up.sh
source deploy/env.sh
curl -s http://$SHOP_IP:8080/state
```

## Сценарії перевірки

```bash
curl -X POST http://$SHOP_IP:8080/admin/reset                 # початковий стан
curl -X POST http://$SHOP_IP:8080/orders -H 'Content-Type: application/json' \
     -d '{"user":"u1","product":"p1","qty":1}'                # 1.1
python3 tests/load_sale.py  http://$SHOP_IP:8080              # 1.2
python3 tests/verify_state.py http://$SHOP_IP:8080
python3 tests/double_click.py http://$SHOP_IP:8080            # 1.3
./deploy/backup.sh                                            # резервна копія в S3
./deploy/down.sh                                              # видалення ресурсів
```

## Безпека

Ключі `.pem`, змінні середовища та стан розгортання (`deploy/state.json`, `deploy/env.sh`) виключені через `.gitignore`. Пароль БД передається лише змінною `DB_PASS`.
