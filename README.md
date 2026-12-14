# Distributed Shop (Lab 6 — 2PC & Cloud Storage in AWS)

Розподілений інтернет-магазин із трьох сервісів (`shop`, `warehouse`, `bank`) на окремих інстансах AWS EC2, хмарною БД Amazon RDS (MySQL) та сховищем Amazon S3. Реалізовано Рівень 1 (атомарний конкурентний доступ). Код також містить додатковий режим 2PC (USE_2PC=1), у роботі він не демонструється.

## Розгортання
1. Оновіть змінні AWS Learner Lab у терміналі.
2. Запустіть `./deploy/up.sh` з `REPO_URL` та `DB_PASS`, потім `source deploy/env.sh`.
3. Перевірте `curl -s http://$SHOP_IP:8080/state`.
