# СтратМонитор

Внутренняя система университета для мониторинга стратегического плана. ДСК ведёт план и принимает отчёты. Исполнители представляют результаты и подтверждающие документы, а руководство видит сводные показатели и выгрузки. Система также включает календарь, обсуждение мероприятий, справочник контактов и журнал аудита.

## Роли

| Роль | Доступ |
| --- | --- |
| ДСК | Управление планом, назначениями и периодами, проверка отчётов, присвоение статусов, импорт, выгрузки, важные номера и журнал аудита. |
| Руководство | Просмотр плана, отчётов и доказательств, чат и выгрузки. |
| ИТ-администратор | Пользователи, департаменты, периоды, важные номера, аудит и чтение данных плана. |
| Руководитель департамента | Отчёты своего департамента и назначение ответственных сотрудников. |
| Сотрудник департамента | Просмотр мероприятий департамента и работа с отчётами, в которых сотрудник назначен ответственным. |
| Должностное лицо | Отчёты по персональным назначениям. |

Наблюдатели видят назначенные им мероприятия и их материалы. Личные события календаря доступны только владельцу.

## Структура

- `config/` — конфигурация Django, маршруты и загрузка `.env`.
- `apps/plan/`, `apps/reports/` — план, единое правило видимости, сроки, отчёты и подтверждения.
- `apps/analytics/`, `apps/exports/`, `apps/imports/` — расчёты, выгрузки и импорт таблиц.
- `apps/core/`, `apps/notifications/` — общие компоненты, очередь, напоминания и рассылка.
- `templates/`, `frontend/`, `static/dist/` — шаблоны Django, Alpine.js, Tailwind CSS и Chart.js, результаты сборки.
- `storage/private/` — подтверждения, исходные файлы импорта и выгрузки. Доступ к подтверждениям и выгрузкам выдаёт Django.
- `docs/SPEC.md` — спецификация системы.

## Локальный запуск

Используйте существующие `.venv` с Python 3.14 и `node_modules`, если они подготовлены. Для установки на машине с доступом к сети выполните:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
```

Создайте локальный файл настроек и сгенерируйте ключ Django:

```sh
cp .env.example .env
.venv/bin/python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'
```

Вставьте полученное значение в `SECRET_KEY` в `.env`. Явно задайте `DEBUG=True` и оставьте `POSTGRES_DB` пустым для локальной SQLite. Путь по умолчанию — `db.sqlite3`, при необходимости задайте `SQLITE_PATH`. Команда `manage.py test` работает и без локального `.env`.

```sh
npm run build
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
.venv/bin/python manage.py runserver
```

Откройте `http://127.0.0.1:8000/`. Пароль всех демонстрационных аккаунтов — `Password123`.

| Роль | Вход |
| --- | --- |
| ДСК | `dsk@stratmonitor.test` |
| Руководство | `leader@stratmonitor.test` |
| ИТ-администратор | `admin@stratmonitor.test` |
| Руководитель департамента | `head.science@stratmonitor.test` |
| Сотрудник департамента | `staff.science@stratmonitor.test` |
| Должностное лицо | `rector@stratmonitor.test` |

Для восстановления демонстрационных записей используйте `seed_demo --reset` в выбранной локальной базе. На PostgreSQL восстановление требует `DEBUG=True`. Миграции сами не создают демонстрационные аккаунты.

```sh
.venv/bin/python manage.py test
.venv/bin/python manage.py makemigrations --check
npm run build
```

По умолчанию тесты используют SQLite. Для проверки PostgreSQL укажите отдельную базу для разработки и пользователя с правом создания тестовой базы. В `POSTGRES_HOST` можно указать каталог Unix-сокета.

```sh
TEST_DB=postgres POSTGRES_DB=stratmonitor_dev .venv/bin/python manage.py test
```

Для проверки поиска кириллицы используйте тестовый экземпляр PostgreSQL с локалью `C` и кодировкой UTF-8.

## Очередь и расписание

Для выгрузок и отправки почты запустите рабочий процесс отдельно от веб-приложения:

```sh
.venv/bin/python manage.py run_worker
```

Тесты используют `JOBS_EAGER=True`. Для локальной разработки этот режим можно включить в `.env`. В рабочей среде оставьте `JOBS_EAGER=False`.

При обновлении до фазы 4 рабочий процесс пропускает ранее поставленные в очередь письма без идентификаторов получателя и источника. При необходимости запросите новую ссылку установки пароля. Старые дайджесты и личные напоминания без связей с источниками скрываются.

После обновления с добавлением версий учётных данных пользователи должны войти заново. Для ранее отправленных ссылок установки пароля администратор может запросить новые.

Пример crontab для Cronie. Укажите каталог установки и запускайте команды от пользователя приложения. Если cron не поддерживает `CRON_TZ`, настройте часовой пояс планировщика сервера на `Asia/Almaty`.

```cron
CRON_TZ=Asia/Almaty
0 9 * * * cd /srv/stratmonitor && .venv/bin/python manage.py deadline_reminders
*/5 * * * * cd /srv/stratmonitor && .venv/bin/python manage.py personal_reminders
30 8 * * 1 cd /srv/stratmonitor && .venv/bin/python manage.py weekly_digest
```

`NotificationChannels` в первой версии использует уведомления в приложении и электронную почту. Пользователь может отключить необязательные письма в профиле. Напоминания за день до срока, в день срока и при просрочке доставляются независимо от этой настройки. Интеграция с Telegram относится к последующим версиям.

## Не входит в v1

- Интеграция с Telegram.
- Единый вход и интеграция с каталогом пользователей (SSO/LDAP).
- Двухфакторная аутентификация (2FA).
- Электронная цифровая подпись (ЭЦП).

## Рабочая среда

Размещайте приложение, PostgreSQL, приватное хранилище и резервные копии на территории Казахстана в соответствии с требованиями к размещению персональных данных из Закона РК «О персональных данных и их защите».

1. Настройте PostgreSQL через параметры `POSTGRES_*` из `.env.example`. При `DEBUG=False` SQLite требует явного параметра `ALLOW_SQLITE_IN_PRODUCTION=True`. Задайте `DEBUG=False`, уникальный сгенерированный `SECRET_KEY`, домен в `ALLOWED_HOSTS`, HTTPS-адрес в `PUBLIC_BASE_URL` для ссылок в письмах и доверенный HTTPS-источник в `CSRF_TRUSTED_ORIGINS`. По умолчанию `DEBUG=False`. В этом режиме приложение откажется запускаться, если ключ отсутствует, содержит менее 50 символов или является шаблоном либо ключом для разработки. Настройте SMTP и ограничьте права на файл `.env`.
2. Завершайте TLS в nginx. Django с `DEBUG=False` перенаправляет HTTP на HTTPS, устанавливает `SESSION_COOKIE_SECURE=True` и `CSRF_COOKIE_SECURE=True` и отправляет HSTS на HTTPS. За nginx включите `TRUST_PROXY_HTTPS=True` и `TRUST_PROXY_CLIENT_IP=True`, если nginx перезаписывает соответствующие заголовки. Сессии используют `django.contrib.sessions.backends.db`, `HttpOnly` и `SameSite=Lax`. Браузер хранит идентификатор, данные сессии остаются в БД.
3. Установите Gunicorn на сервере отдельно от закреплённого набора зависимостей (`pip install gunicorn` в серверном виртуальном окружении). Соберите клиентские файлы, выполните миграции, соберите статику в каталог nginx и проверьте конфигурацию.

   ```sh
   npm run build
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py collectstatic --noinput
   .venv/bin/python manage.py check --deploy
   .venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000
   ```

4. Настройте nginx на выдачу только собранной статики по `/static/`. Все остальные маршруты обслуживает Gunicorn. Каталог `storage/` остаётся вне корня сайта, а права записи в `storage/private/` принадлежат пользователю приложения.

   Первый запрос по ссылке установки пароля содержит токен в URL. Отключите журнал доступа для всего префикса `/accounts/set-password/` или удаляйте URL из соответствующих записей на каждом прокси. Если включено журналирование запросов Gunicorn, примените к нему ту же фильтрацию.

   ```nginx
   # В контексте server, чтобы заголовки наследовались обеими прокси-локациями.
   proxy_set_header Host $host;
   proxy_set_header X-Forwarded-Proto $scheme;
   proxy_set_header X-Real-IP $remote_addr;
   client_max_body_size 64m;

   location /static/ {
       alias /srv/stratmonitor/staticfiles/;
   }
   location /storage/ {
       return 404;
   }
   location ^~ /accounts/set-password/ {
       access_log off;
       proxy_pass http://127.0.0.1:8000;
   }
   location / {
       proxy_pass http://127.0.0.1:8000;
   }
   ```

5. Запустите обработчик очереди через systemd и установите crontab выше. Счётчики ограничений запросов общие для веб-процессов и хранятся в БД. Обработчик очереди удаляет истёкшие счётчики.

   ```systemd
   [Unit]
   Description=StratMonitor queue worker
   After=network.target

   [Service]
   User=stratmonitor
   WorkingDirectory=/srv/stratmonitor
   ExecStart=/srv/stratmonitor/.venv/bin/python manage.py run_worker
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   ```

6. Ежедневно резервируйте PostgreSQL и `storage/private/`. Храните копии с ограниченным доступом и регулярно проверяйте восстановление БД и файлов вместе.
