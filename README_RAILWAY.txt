RAILWAY DEPLOY (Flask + SQLite, persistent)

1) Upload this project to GitHub (new repo).
2) Railway -> New Project -> Deploy from GitHub Repo -> pick your repo.
3) Add a Volume so the database survives restarts:
   - Project -> Settings -> Volumes -> Add Volume
   - Mount path: /data
4) Set Variables (Project -> Variables):
   - DB_PATH=/data/app.db
   - APP_SECRET=put_a_long_random_secret_here
   - ADMIN_LOGIN=BOSS
   - ADMIN_PASSWORD=change_this
5) Start Command:
   Railway usually auto-detects Procfile. If it asks, use:
   gunicorn app:app --bind 0.0.0.0:$PORT

Notes:
- If you skip the volume, Railway may wipe the filesystem and you will lose data after redeploy/restart.
- You can later switch to Postgres if you want multi-instance scaling.

