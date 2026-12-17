Server deployment checklist for EcoView

1) Pull latest code to server
   git pull origin main

2) Create virtualenv and install requirements
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt

3) Create/copy .env file
   cp .env.example .env
   Edit .env with real secrets and DB URLs

4) Create DBs and user (example PostgreSQL)
   sudo -u postgres createuser -P ecotec_deploy_user
   sudo -u postgres createdb -O ecotec_deploy_user ecoview_db
   sudo -u postgres createdb -O ecotec_deploy_user ecoview_pavimentos

5) Run migrations
   export DJANGO_SETTINGS_MODULE=config.settings
   python manage.py migrate --database=default
   python manage.py migrate --database=brise
   python manage.py migrate --database=pavimentos

5.1) Sync users/groups and seed RFID cards
   python scripts/sync_authorized_users.py
   python scripts/seed_ic_cards.py --dry-run
   python scripts/seed_ic_cards.py

6) Collect static
   python manage.py collectstatic --noinput
   The Django admin CSS/JS are served from STATIC_ROOT (`staticfiles/` by default).
   Nginx must map `/static/` to `/var/www/ecoview/staticfiles/`, not the source
   `static/` directory.

7) Configure Gunicorn systemd unit
   Copy deploy/gunicorn.service -> /etc/systemd/system/gunicorn-ecoview.service
   systemctl daemon-reload
   systemctl enable --now gunicorn-ecoview

8) Configure nginx
   Copy deploy/nginx_ecoview.conf -> /etc/nginx/sites-available/ecoview
   ln -s /etc/nginx/sites-available/ecoview /etc/nginx/sites-enabled/
   nginx -t
   systemctl restart nginx

9) Check logs and test endpoint
   tail -f /var/www/ecoview/logs/django.log
   curl -X GET http://127.0.0.1:8000/api/latest/

10) Import historical weekly balances and spreadsheet rules
   Copy `RFID.xlsx` to `/tmp/RFID.xlsx`, then run:
   cd /home/ubuntu/ecoview/EcoView
   source /home/ubuntu/ecoview/venv/bin/activate
   python manage.py migrate --database=default
   python manage.py importar_historico_semanal --xlsx /tmp/RFID.xlsx --dry-run
   Review the identity mapping and counts before applying:
   python manage.py importar_historico_semanal --xlsx /tmp/RFID.xlsx

   This dedicated importer does not create users or change passwords. It imports
   immutable weekly snapshots, schedule/calendar/justification rules, and
   reassigns matching cards and their point records to the existing account.
   Existing snapshots are preserved; conflicting values abort the transaction.
   If dry-run reports a missing/ambiguous identity or an account without a
   usable password, stop and resolve the account first; do not run the import.

10.1) Associate duplicate logins with the canonical person account
   Preview exact-name duplicate accounts whose canonical login ends in `_ic`
   or `_pós`:
   python manage.py vincular_logins_pessoa
   Review every proposed `alias -> canonical login` association. The command
   keeps all accounts active, moves cards, point records, weekly closures,
   schedules, and justifications to the canonical login, and makes both logins
   use the canonical person's point history. If any weekly closures collide or
   a group has zero/multiple canonical logins, it aborts without changes.
   Apply only after reviewing the preview:
   python manage.py vincular_logins_pessoa --apply

11) Schedule weekly closing
   sudo cp deploy/ecoview-close-weekly.service /etc/systemd/system/
   sudo cp deploy/ecoview-close-weekly.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now ecoview-close-weekly.timer
   systemctl list-timers ecoview-close-weekly.timer

   The timer runs every Monday at 03:05 UTC (00:05 in São Paulo), closes
   abandoned entries, then closes all completed weeks missing after each user's
   latest snapshot. `Persistent=true` lets it catch up after downtime.

Tip:
- If login on the server says the user is not in an authorized group, re-run `python scripts/sync_authorized_users.py`.
- If RFID cards/users are missing, run `python scripts/seed_ic_cards.py --dry-run` first, then `python scripts/seed_ic_cards.py` to create the UID bindings. For new users needing web access, prefer the administrator form in EcoView, which sets a temporary password and forces its change at first login.
- Do not use `importar_planilha_ponto --xlsx` to import weekly history; use the dedicated `importar_historico_semanal` command above.
- If Django admin appears unstyled, verify `STATIC_ROOT`, run `python manage.py collectstatic --noinput`, and ensure Nginx's `/static/` alias points to that directory.

Notes:
 - This is a minimal guide. Adjust user/paths/ports for your setup. Secure secrets using a secrets manager if possible.
