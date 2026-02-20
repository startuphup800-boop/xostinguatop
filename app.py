from flask import Flask, render_template, request, redirect, session, url_for, flash
import sqlite3
from datetime import datetime, timedelta
import random
import string

import os

APP_SECRET = os.environ.get("APP_SECRET", "change-me-please")

DB_PATH = os.environ.get("DB_PATH")
if not DB_PATH:
    # Default locations for hosts with persistent volumes
    if os.path.isdir("/data"):
        DB_PATH = "/data/app.db"          # Railway volume recommended
    elif os.path.isdir("/var/data"):
        DB_PATH = "/var/data/app.db"      # Render persistent disk (optional)
    else:
        DB_PATH = "app.db"

# Ensure directory exists (important for /data or /var/data)
_db_dir = os.path.dirname(DB_PATH)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)

ADMIN_LOGIN = os.environ.get("ADMIN_LOGIN", "BOSS")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "1234")

# курс примерный (можешь менять)
UAH_TO_RUB = 2.0

app = Flask(__name__)
app.secret_key = APP_SECRET


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con



def ensure_server_columns():
    """Add missing columns for FileZilla credentials in existing DB."""
    with db() as con:
        cols = set()
        cur = con.execute("PRAGMA table_info(servers)")
        for r in cur.fetchall():
            # sqlite row can be tuple or Row
            name = r[1] if isinstance(r, (tuple, list)) else r["name"]
            cols.add(name)

        def add_col(name, ddl):
            if name not in cols:
                con.execute(f"ALTER TABLE servers ADD COLUMN {ddl}")

        add_col("ftp_user", "ftp_user TEXT")
        add_col("ftp_pass", "ftp_pass TEXT")
        add_col("ftp_port", "ftp_port INTEGER NOT NULL DEFAULT 21")
        con.commit()

def init_db():
    with db() as con:
        cur = con.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users(
            login TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            balance REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'UAH'
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS servers(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            login TEXT NOT NULL,
            ip TEXT NOT NULL,
            plan_gb INTEGER NOT NULL,
            exp_date TEXT NOT NULL,     -- dd.mm.yyyy
            is_on INTEGER NOT NULL DEFAULT 0,
            ftp_user TEXT,
            ftp_pass TEXT,
            ftp_port INTEGER NOT NULL DEFAULT 21,
            FOREIGN KEY(login) REFERENCES users(login)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS topups(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            login TEXT NOT NULL,
            amount REAL NOT NULL,
            method TEXT NOT NULL,       -- STARS/CARD
            status TEXT NOT NULL DEFAULT 'PENDING',
            created_at TEXT NOT NULL,
            FOREIGN KEY(login) REFERENCES users(login)
        )
        """)
        cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('break_enabled','0')")
        cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('break_until','')")
        # create admin account
        cur.execute("INSERT OR IGNORE INTO users(login,password,balance,currency) VALUES(?,?,0,'UAH')",
                    (ADMIN_LOGIN, ADMIN_PASSWORD))
        con.commit()

    # If DB existed before we added FTP columns, ensure they exist.
    ensure_server_columns()


def get_setting(key, default=""):
    with db() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with db() as con:
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))
        con.commit()



def price_convert(amount_uah: float, currency: str) -> float:
    """Конвертация цен (в базе цены в UAH)."""
    if currency == "RUB":
        return round(amount_uah * UAH_TO_RUB, 2)
    return round(amount_uah, 2)


def money_str(amount: float, currency: str) -> str:
    return f"{amount:.2f} {currency}"


def random_ip():
    return f"51.57.{random.randint(10, 250)}.{random.randint(10, 250)}"

def gen_ftp_pass(n: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(n))


def get_or_create_ftp_credentials(login_: str, sid: int):
    with db() as con:
        row = con.execute("SELECT id, ip, ftp_user, ftp_pass, ftp_port FROM servers WHERE id=? AND login=?",
                          (sid, login_)).fetchone()
        if not row:
            return None
        ftp_user = row["ftp_user"] or f"{login_}_srv{sid}"
        ftp_pass = row["ftp_pass"] or gen_ftp_pass()
        ftp_port = row["ftp_port"] or 21
        con.execute("UPDATE servers SET ftp_user=?, ftp_pass=?, ftp_port=? WHERE id=?",
                    (ftp_user, ftp_pass, ftp_port, sid))
        con.commit()
        return {"host": row["ip"], "port": ftp_port, "login": ftp_user, "password": ftp_pass}


def is_break_active():
    if get_setting("break_enabled", "0") != "1":
        return False
    until = get_setting("break_until", "")
    if not until:
        return True
    try:
        until_dt = datetime.strptime(until, "%d.%m.%Y %H:%M:%S")
        if datetime.now() >= until_dt:
            set_setting("break_enabled", "0")
            set_setting("break_until", "")
            return False
    except Exception:
        # if format is broken, still treat as active
        return True
    return True


@app.before_request
def gate_break():
    # allow admin to login even during break if you want:
    # if request.endpoint in ("login", "static"):
    #     return
    if request.endpoint in ("static", "login", "logout"):
        return
    if is_break_active():
        return render_template("break.html", until=get_setting("break_until", ""))


@app.route("/", methods=["GET"])
def index():
    if "user" in session:
        return redirect(url_for("main"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_ = (request.form.get("login") or "").strip()
        password_ = (request.form.get("password") or "").strip()
        with db() as con:
            row = con.execute("SELECT login FROM users WHERE login=? AND password=?", (login_, password_)).fetchone()
        if row:
            session["user"] = login_
            return redirect(url_for("main"))
        flash("Неверный логин или пароль", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("login"))


@app.route("/main")
def main():
    if "user" not in session:
        return redirect(url_for("login"))

    login_ = session["user"]
    with db() as con:
        user = con.execute("SELECT login, balance, currency FROM users WHERE login=?", (login_,)).fetchone()
        servers = con.execute("""
            SELECT id, ip, plan_gb, exp_date, is_on
            FROM servers WHERE login=?
            ORDER BY id DESC
        """, (login_,)).fetchall()

    return render_template(
        "main.html",
        user=user,
        servers=servers,
        is_admin=(login_ == ADMIN_LOGIN),
    )


@app.route("/server/<int:sid>/toggle", methods=["POST"])
def toggle_server(sid: int):
    if "user" not in session:
        return redirect(url_for("login"))
    login_ = session["user"]
    with db() as con:
        row = con.execute("SELECT id, is_on FROM servers WHERE id=? AND login=?", (sid, login_)).fetchone()
        if not row:
            flash("Сервер не найден", "error")
            return redirect(url_for("main"))
        new_state = 0 if row["is_on"] else 1
        con.execute("UPDATE servers SET is_on=? WHERE id=?", (new_state, sid))
        con.commit()
    flash("✅ Сервер включен!" if new_state else "⛔ Сервер выключен!", "ok")
    return redirect(url_for("main"))


@app.route("/profile", methods=["GET", "POST"])
def profile():
    if "user" not in session:
        return redirect(url_for("login"))
    login_ = session["user"]
    with db() as con:
        user = con.execute("SELECT login, balance, currency FROM users WHERE login=?", (login_,)).fetchone()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "currency":
            cur = request.form.get("currency", "UAH")
            with db() as con:
                con.execute("UPDATE users SET currency=? WHERE login=?", (cur, login_))
                con.commit()
            flash("Валюта обновлена", "ok")
            return redirect(url_for("profile"))

        if action == "topup":
            try:
                amount = float(request.form.get("amount", "0").strip())
            except Exception:
                amount = 0
            method = request.form.get("method", "STARS")
            if amount <= 0:
                flash("Сумма должна быть больше 0", "error")
                return redirect(url_for("profile"))
            with db() as con:
                con.execute("""
                    INSERT INTO topups(login, amount, method, status, created_at)
                    VALUES(?,?,?,?,?)
                """, (login_, amount, method, "PENDING", datetime.now().strftime("%d.%m.%Y %H:%M:%S")))
                con.commit()
            flash(f"Заявка создана ✅ Обратитесь к администратору в Telegram: https://t.me/giftmca\nНапишите: Мой логин - {login_} и сумма - {amount}. Оплатите и отправьте чек/скрин.", "ok")
            return redirect(url_for("profile"))

    return render_template("profile.html", user=user)


@app.route("/admin", methods=["GET"])
def admin():
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))

    with db() as con:
        users = con.execute("SELECT login, balance, currency FROM users ORDER BY login").fetchall()
        servers = con.execute("SELECT id, login, ip, plan_gb, exp_date, is_on FROM servers ORDER BY id DESC LIMIT 100").fetchall()
        topups = con.execute("SELECT id, login, amount, method, status, created_at FROM topups ORDER BY id DESC LIMIT 100").fetchall()

    return render_template("admin.html", users=users, servers=servers, topups=topups,
                           break_enabled=get_setting("break_enabled", "0"),
                           break_until=get_setting("break_until", ""))


@app.route("/admin/create_user", methods=["POST"])
def admin_create_user():
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))
    login_ = (request.form.get("login") or "").strip()
    password_ = (request.form.get("password") or "").strip()
    if not login_ or not password_:
        flash("Заполните логин и пароль", "error")
        return redirect(url_for("admin"))
    with db() as con:
        try:
            con.execute("INSERT INTO users(login,password,balance,currency) VALUES(?,?,0,'UAH')", (login_, password_))
            con.commit()
            flash("Аккаунт создан", "ok")
        except sqlite3.IntegrityError:
            flash("Такой логин уже существует", "error")
    return redirect(url_for("admin"))


@app.route("/admin/give_server", methods=["POST"])
def admin_give_server():
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))
    login_ = (request.form.get("login") or "").strip()
    plan_gb = int(request.form.get("plan_gb", "5"))
    exp_date = (request.form.get("exp_date") or "").strip()
    if not login_ or not exp_date:
        flash("Заполните логин и дату", "error")
        return redirect(url_for("admin"))
    with db() as con:
        u = con.execute("SELECT login FROM users WHERE login=?", (login_,)).fetchone()
        if not u:
            flash("Пользователь не найден", "error")
            return redirect(url_for("admin"))
        con.execute("INSERT INTO servers(login,ip,plan_gb,exp_date,is_on) VALUES(?,?,?,?,0)",
                    (login_, random_ip(), plan_gb, exp_date))
        con.commit()
    flash("Сервер выдан", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/add_balance", methods=["POST"])
def admin_add_balance():
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))
    login_ = (request.form.get("login") or "").strip()
    try:
        amount = float((request.form.get("amount") or "0").strip())
    except Exception:
        amount = 0
    if not login_ or amount == 0:
        flash("Заполните логин и сумму", "error")
        return redirect(url_for("admin"))
    with db() as con:
        u = con.execute("SELECT login FROM users WHERE login=?", (login_,)).fetchone()
        if not u:
            flash("Пользователь не найден", "error")
            return redirect(url_for("admin"))
        con.execute("UPDATE users SET balance = balance + ? WHERE login=?", (amount, login_))
        con.commit()
    flash("Баланс обновлен", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/break", methods=["POST"])
def admin_break():
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))
    action = request.form.get("action")
    if action == "on":
        try:
            minutes = int((request.form.get("minutes") or "30").strip())
        except Exception:
            minutes = 30
        until_dt = datetime.now() + timedelta(minutes=minutes)
        set_setting("break_enabled", "1")
        set_setting("break_until", until_dt.strftime("%d.%m.%Y %H:%M:%S"))
        flash("Тех перерыв включен", "ok")
    else:
        set_setting("break_enabled", "0")
        set_setting("break_until", "")
        flash("Тех перерыв выключен", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/topup/<int:tid>/set", methods=["POST"])
def admin_topup_set(tid: int):
    if session.get("user") != ADMIN_LOGIN:
        return redirect(url_for("main"))
    decision = request.form.get("decision")
    with db() as con:
        row = con.execute("SELECT id, login, amount, status FROM topups WHERE id=?", (tid,)).fetchone()
        if not row:
            flash("Заявка не найдена", "error")
            return redirect(url_for("admin"))
        if row["status"] != "PENDING":
            flash("Заявка уже обработана", "error")
            return redirect(url_for("admin"))
        if decision == "approve":
            con.execute("UPDATE users SET balance = balance + ? WHERE login=?", (row["amount"], row["login"]))
            con.execute("UPDATE topups SET status='APPROVED' WHERE id=?", (tid,))
            con.commit()
            flash("Заявка подтверждена (+баланс)", "ok")
        else:
            con.execute("UPDATE topups SET status='DENIED' WHERE id=?", (tid,))
            con.commit()
            flash("Заявка отклонена", "ok")
    return redirect(url_for("admin"))




@app.route("/server/<int:sid>/manage", methods=["GET"])
def manage_server(sid: int):
    if "user" not in session:
        return redirect(url_for("login"))
    login_ = session["user"]
    tab = (request.args.get("tab") or "pay").strip().lower()

    with db() as con:
        user = con.execute("SELECT login, balance, currency FROM users WHERE login=?", (login_,)).fetchone()
        server = con.execute("""
            SELECT id, ip, plan_gb, exp_date, is_on
            FROM servers WHERE id=? AND login=?
        """, (sid, login_)).fetchone()

    if not server:
        flash("Сервер не найден", "error")
        return redirect(url_for("main"))

    currency = user["currency"]

    plans = [
        {"days": 15, "price": price_convert(45, currency)},
        {"days": 30, "price": price_convert(75, currency)},
        {"days": 360, "price": price_convert(350, currency)},
    ]

    # Persist FTP creds per server so they survive restarts.
    filezilla = get_or_create_ftp_credentials(login_, sid)

    return render_template(
        "manage.html",
        user=user,
        server=server,
        tab=tab,
        plans=plans,
        filezilla=filezilla,
    )


@app.route("/server/<int:sid>/pay", methods=["POST"])
def pay_server(sid: int):
    if "user" not in session:
        return redirect(url_for("login"))
    login_ = session["user"]

    try:
        days = int((request.form.get("days") or "0").strip())
    except Exception:
        days = 0

    base_prices_uah = {15: 45, 30: 75, 360: 350}
    if days not in base_prices_uah:
        flash("Выберите срок", "error")
        return redirect(url_for("manage_server", sid=sid, tab="pay"))

    with db() as con:
        user = con.execute("SELECT login, balance, currency FROM users WHERE login=?", (login_,)).fetchone()
        server = con.execute("SELECT id, exp_date FROM servers WHERE id=? AND login=?", (sid, login_)).fetchone()
        if not server:
            flash("Сервер не найден", "error")
            return redirect(url_for("main"))

        currency = user["currency"]
        price = price_convert(base_prices_uah[days], currency)

        if float(user["balance"]) < float(price):
            flash("Недостаточно средств", "error")
            return redirect(url_for("manage_server", sid=sid, tab="pay"))

        try:
            exp_dt = datetime.strptime(server["exp_date"], "%d.%m.%Y")
        except Exception:
            exp_dt = datetime.now()

        now = datetime.now()
        start_dt = exp_dt if exp_dt > now else now
        new_exp = start_dt + timedelta(days=days)

        con.execute("UPDATE users SET balance = balance - ? WHERE login=?", (price, login_))
        con.execute("UPDATE servers SET exp_date=? WHERE id=?", (new_exp.strftime("%d.%m.%Y"), sid))
        con.commit()

    flash("✅ Оплата прошла успешно! Срок продлён.", "ok")
    return redirect(url_for("manage_server", sid=sid, tab="pay"))

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
