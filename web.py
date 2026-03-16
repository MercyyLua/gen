import os
import json
import sqlite3
import secrets
from functools import wraps
from datetime import date

from flask import (
    Flask, redirect, request, session,
    jsonify, render_template_string, url_for
)
import requests

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", secrets.token_hex(32))

# ── Config ──────────────────────────────────────────────────
DB_PATH            = os.getenv("DB_PATH", "steam_bot.db")
CLIENT_ID          = os.getenv("DISCORD_CLIENT_ID", "")
CLIENT_SECRET      = os.getenv("DISCORD_CLIENT_SECRET", "")
REDIRECT_URI       = os.getenv("REDIRECT_URI", "http://localhost:5000/callback")
STAFF_ROLE_IDS     = [
    int(x) for x in os.getenv("STAFF_ROLE_IDS", "1471515890225774663,1474815528538472538,1471918887934361690").split(",") if x.strip()
]
GUILD_ID           = int(os.getenv("GUILD_ID", "0"))
DISCORD_API        = "https://discord.com/api/v10"

# ── DB helpers ───────────────────────────────────────────────
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def get_stock():
    with db() as con:
        return [dict(r) for r in con.execute("SELECT username, password, games FROM stock").fetchall()]

def get_game_counts():
    counts = {}
    for acc in get_stock():
        for g in acc["games"].split(","):
            g = g.strip()
            if g:
                counts[g] = counts.get(g, 0) + 1
    return dict(sorted(counts.items(), key=lambda x: x[0].lower()))

def get_stats():
    with db() as con:
        total     = con.execute("SELECT COUNT(*) FROM stock").fetchone()[0]
        reported  = con.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
        total_gens= con.execute("SELECT COUNT(*) FROM gens").fetchone()[0]
        today_gens= con.execute("SELECT COUNT(*) FROM gens WHERE day=?", (date.today().isoformat(),)).fetchone()[0]
        referrals = con.execute("SELECT COUNT(*) FROM referrals").fetchone()[0]
    return {
        "total": total,
        "reported": reported,
        "available": total - reported,
        "total_gens": total_gens,
        "today_gens": today_gens,
        "referrals": referrals,
    }

def get_referral_code(user_id: int):
    with db() as con:
        row = con.execute("SELECT code FROM referrals WHERE owner_id=?", (user_id,)).fetchone()
        return row["code"] if row else None

def create_referral_code(user_id: int):
    import random
    code = "".join(str(random.randint(0, 9)) for _ in range(8))
    with db() as con:
        con.execute("INSERT OR IGNORE INTO referrals VALUES (?,?)", (user_id, code))
    return get_referral_code(user_id)

def get_user_stats(user_id: int):
    with db() as con:
        used_today = con.execute(
            "SELECT COUNT(*) FROM gens WHERE user_id=? AND day=?",
            (user_id, date.today().isoformat())
        ).fetchone()[0]
        total_gens = con.execute(
            "SELECT COUNT(*) FROM gens WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        has_referral = con.execute(
            "SELECT 1 FROM referral_uses WHERE user_id=?", (user_id,)
        ).fetchone() is not None
    return {"used_today": used_today, "total_gens": total_gens, "has_referral": has_referral}

# ── Discord OAuth ────────────────────────────────────────────
def exchange_code(code):
    r = requests.post(f"{DISCORD_API}/oauth2/token", data={
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
    }, headers={"Content-Type": "application/x-www-form-urlencoded"})
    return r.json() if r.ok else None

def get_discord_user(token):
    r = requests.get(f"{DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {token}"})
    return r.json() if r.ok else None

def get_member_roles(user_id):
    bot_token = os.getenv("TOKEN", "")
    if not bot_token or not GUILD_ID:
        return []
    r = requests.get(
        f"{DISCORD_API}/guilds/{GUILD_ID}/members/{user_id}",
        headers={"Authorization": f"Bot {bot_token}"}
    )
    if r.ok:
        return [int(rid) for rid in r.json().get("roles", [])]
    return []

def is_staff(user_id):
    roles = get_member_roles(user_id)
    return any(rid in STAFF_ROLE_IDS for rid in roles)

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect("/")
        return f(*args, **kwargs)
    return decorated

def staff_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect("/")
        if not session.get("is_staff"):
            return jsonify({"error": "Staff only"}), 403
        return f(*args, **kwargs)
    return decorated

# ── Routes ───────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template_string(INDEX_HTML, user=session.get("user"))

@app.route("/login")
def login():
    scope = "identify guilds.members.read"
    return redirect(
        f"https://discord.com/oauth2/authorize"
        f"?client_id={CLIENT_ID}"
        f"&redirect_uri={REDIRECT_URI}"
        f"&response_type=code"
        f"&scope={scope.replace(' ', '%20')}"
    )

@app.route("/callback")
def callback():
    code = request.args.get("code")
    if not code:
        return redirect("/")
    token_data = exchange_code(code)
    if not token_data or "access_token" not in token_data:
        return redirect("/?error=auth")
    user = get_discord_user(token_data["access_token"])
    if not user:
        return redirect("/?error=user")
    user_id = int(user["id"])
    staff   = is_staff(user_id)
    session["user"] = {
        "id":       user_id,
        "username": user.get("username", "Unknown"),
        "avatar":   f"https://cdn.discordapp.com/avatars/{user['id']}/{user.get('avatar')}.png"
                    if user.get("avatar") else f"https://cdn.discordapp.com/embed/avatars/0.png",
        "global_name": user.get("global_name") or user.get("username"),
    }
    session["is_staff"] = staff
    return redirect("/dashboard")

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")

@app.route("/dashboard")
@login_required
def dashboard():
    return render_template_string(DASHBOARD_HTML,
        user=session["user"],
        is_staff=session.get("is_staff", False)
    )

# ── API endpoints ─────────────────────────────────────────────
@app.route("/api/games")
def api_games():
    return jsonify(get_game_counts())

@app.route("/api/stats")
def api_stats():
    return jsonify(get_stats())

@app.route("/api/me")
@login_required
def api_me():
    uid   = session["user"]["id"]
    stats = get_user_stats(uid)
    code  = get_referral_code(uid)
    return jsonify({**session["user"], **stats, "referral_code": code})

@app.route("/api/referral/create", methods=["POST"])
@login_required
def api_referral_create():
    uid  = session["user"]["id"]
    code = create_referral_code(uid)
    return jsonify({"code": code})

@app.route("/api/referral/redeem", methods=["POST"])
@login_required
def api_referral_redeem():
    uid  = session["user"]["id"]
    code = request.json.get("code", "").strip()
    if not code.isdigit() or len(code) != 8:
        return jsonify({"error": "Invalid code format"}), 400
    with db() as con:
        row = con.execute("SELECT owner_id FROM referrals WHERE code=?", (code,)).fetchone()
        if not row:
            return jsonify({"error": "Code not found"}), 404
        if row["owner_id"] == uid:
            return jsonify({"error": "Can't redeem your own code"}), 400
        already = con.execute("SELECT 1 FROM referral_uses WHERE user_id=?", (uid,)).fetchone()
        if already:
            return jsonify({"error": "Already redeemed a referral code"}), 400
        con.execute("INSERT OR IGNORE INTO referral_uses VALUES (?)", (uid,))
    return jsonify({"success": True})

# Staff API
@app.route("/api/staff/stock")
@staff_required
def api_staff_stock():
    stock = get_stock()
    return jsonify(stock)

@app.route("/api/staff/remove", methods=["POST"])
@staff_required
def api_staff_remove():
    creds = request.json.get("account", "")
    with db() as con:
        parts = creds.split(":", 1)
        if len(parts) == 2:
            con.execute("DELETE FROM stock WHERE username=? AND password=?", (parts[0], parts[1]))
    return jsonify({"success": True})

@app.route("/api/staff/reports")
@staff_required
def api_staff_reports():
    with db() as con:
        rows = con.execute("SELECT account, reason FROM reports").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/staff/clear_report", methods=["POST"])
@staff_required
def api_staff_clear_report():
    account = request.json.get("account", "")
    with db() as con:
        con.execute("DELETE FROM reports WHERE account=?", (account,))
    return jsonify({"success": True})

@app.route("/api/staff/download")
@staff_required
def api_staff_download():
    stock = get_stock()
    lines = [f"{a['username']}:{a['password']} – {a['games']}" for a in stock]
    from flask import Response
    return Response(
        "\n".join(lines),
        mimetype="text/plain",
        headers={"Content-Disposition": "attachment; filename=stock.txt"}
    )

# ── HTML Templates ────────────────────────────────────────────
INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Crimson Gen</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@400;700;800&family=DM+Sans:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  :root {
    --crimson: #dc143c;
    --crimson-dim: #9b0e2a;
    --bg: #080a0e;
    --surface: #0d1117;
    --surface2: #161b22;
    --border: rgba(220,20,60,0.15);
    --text: #e6edf3;
    --muted: #7d8590;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: 'DM Sans', sans-serif;
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }
  .bg-grid {
    position: fixed; inset: 0; z-index: 0;
    background-image:
      linear-gradient(rgba(220,20,60,0.03) 1px, transparent 1px),
      linear-gradient(90deg, rgba(220,20,60,0.03) 1px, transparent 1px);
    background-size: 40px 40px;
  }
  .glow {
    position: fixed;
    width: 600px; height: 600px;
    background: radial-gradient(circle, rgba(220,20,60,0.12) 0%, transparent 70%);
    top: -200px; left: 50%; transform: translateX(-50%);
    pointer-events: none; z-index: 0;
  }
  .container {
    position: relative; z-index: 1;
    text-align: center;
    padding: 40px 20px;
    max-width: 480px;
    width: 100%;
  }
  .badge {
    display: inline-flex; align-items: center; gap: 6px;
    background: rgba(220,20,60,0.1);
    border: 1px solid var(--border);
    color: var(--crimson);
    font-size: 11px;
    font-family: 'Syne', sans-serif;
    font-weight: 700;
    letter-spacing: 0.15em;
    text-transform: uppercase;
    padding: 5px 12px;
    border-radius: 20px;
    margin-bottom: 28px;
  }
  .badge::before {
    content: '';
    width: 6px; height: 6px;
    background: var(--crimson);
    border-radius: 50%;
    animation: pulse 2s infinite;
  }
  h1 {
    font-family: 'Syne', sans-serif;
    font-size: clamp(42px, 8vw, 72px);
    font-weight: 800;
    line-height: 1;
    letter-spacing: -0.03em;
    margin-bottom: 16px;
  }
  h1 span {
    color: var(--crimson);
    display: block;
  }
  .subtitle {
    color: var(--muted);
    font-size: 15px;
    font-weight: 300;
    line-height: 1.6;
    margin-bottom: 40px;
    max-width: 360px;
    margin-left: auto; margin-right: auto;
  }
  .btn {
    display: inline-flex; align-items: center; gap: 10px;
    background: #5865F2;
    color: #fff;
    padding: 14px 28px;
    border-radius: 10px;
    text-decoration: none;
    font-family: 'Syne', sans-serif;
    font-weight: 700;
    font-size: 14px;
    letter-spacing: 0.02em;
    transition: all 0.2s;
    border: none; cursor: pointer;
  }
  .btn:hover {
    transform: translateY(-2px);
    box-shadow: 0 12px 32px rgba(88,101,242,0.4);
    background: #6875f5;
  }
  .btn svg { width: 18px; height: 18px; }
  .stats {
    display: flex; gap: 32px; justify-content: center;
    margin-top: 52px;
    padding-top: 32px;
    border-top: 1px solid var(--border);
  }
  .stat { text-align: center; }
  .stat-num {
    font-family: 'Syne', sans-serif;
    font-size: 28px; font-weight: 800;
    color: var(--crimson);
  }
  .stat-label { font-size: 11px; color: var(--muted); margin-top: 3px; text-transform: uppercase; letter-spacing: 0.1em; }
  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.5; transform: scale(0.8); }
  }
  .error-msg { color: var(--crimson); font-size: 13px; margin-top: 16px; }
</style>
</head>
<body>
<div class="bg-grid"></div>
<div class="glow"></div>
<div class="container">
  <div class="badge">🎮 Steam Account Generator</div>
  <h1>Crimson<span>Gen</span></h1>
  <p class="subtitle">Access thousands of Steam accounts. Connect your Discord to get started and claim your referral code.</p>
  {% if not user %}
  <a class="btn" href="/login">
    <svg viewBox="0 0 24 24" fill="currentColor"><path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057.1 18.082.11 18.104.128 18.12a19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.03z"/></svg>
    Connect with Discord
  </a>
  {% else %}
  <a class="btn" href="/dashboard">Go to Dashboard →</a>
  {% endif %}
  {% if request.args.get('error') %}
  <p class="error-msg">⚠️ Authentication failed. Please try again.</p>
  {% endif %}
  <div class="stats" id="stats">
    <div class="stat"><div class="stat-num" id="s-available">–</div><div class="stat-label">Accounts</div></div>
    <div class="stat"><div class="stat-num" id="s-games">–</div><div class="stat-label">Games</div></div>
    <div class="stat"><div class="stat-num" id="s-gens">–</div><div class="stat-label">Total Gens</div></div>
  </div>
</div>
<script>
fetch('/api/stats').then(r=>r.json()).then(d=>{
  document.getElementById('s-available').textContent = d.available.toLocaleString();
  document.getElementById('s-gens').textContent = d.total_gens.toLocaleString();
}).catch(()=>{});
fetch('/api/games').then(r=>r.json()).then(d=>{
  document.getElementById('s-games').textContent = Object.keys(d).length.toLocaleString();
}).catch(()=>{});
</script>
</body>
</html>"""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Crimson Gen — Dashboard</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@400;700;800&family=DM+Sans:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  :root {
    --crimson: #dc143c;
    --bg: #080a0e;
    --surface: #0d1117;
    --surface2: #161b22;
    --surface3: #1c2333;
    --border: rgba(255,255,255,0.06);
    --border-red: rgba(220,20,60,0.2);
    --text: #e6edf3;
    --muted: #7d8590;
    --green: #3fb950;
    --yellow: #d29922;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font-family: 'DM Sans', sans-serif; min-height: 100vh; }

  /* Layout */
  .layout { display: flex; min-height: 100vh; }
  .sidebar {
    width: 240px; background: var(--surface);
    border-right: 1px solid var(--border);
    padding: 24px 16px;
    display: flex; flex-direction: column;
    position: fixed; top: 0; left: 0; height: 100vh;
    z-index: 100;
  }
  .main { margin-left: 240px; padding: 32px; flex: 1; max-width: calc(100vw - 240px); }

  /* Sidebar */
  .logo {
    font-family: 'Syne', sans-serif;
    font-weight: 800; font-size: 20px;
    color: var(--crimson);
    padding: 0 8px 24px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 16px;
  }
  .nav-item {
    display: flex; align-items: center; gap: 10px;
    padding: 9px 12px;
    border-radius: 8px;
    color: var(--muted);
    font-size: 14px; font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
    border: none; background: none; width: 100%; text-align: left;
  }
  .nav-item:hover, .nav-item.active {
    background: var(--surface2);
    color: var(--text);
  }
  .nav-item.active { color: var(--crimson); }
  .nav-icon { width: 16px; text-align: center; }
  .sidebar-bottom { margin-top: auto; }
  .user-card {
    display: flex; align-items: center; gap: 10px;
    padding: 10px 12px;
    background: var(--surface2);
    border-radius: 10px;
    margin-bottom: 8px;
  }
  .user-card img { width: 32px; height: 32px; border-radius: 50%; }
  .user-card-name { font-size: 13px; font-weight: 500; }
  .user-card-role { font-size: 11px; color: var(--muted); }
  .badge-staff {
    background: rgba(220,20,60,0.15);
    color: var(--crimson);
    font-size: 9px; font-weight: 700;
    letter-spacing: 0.1em;
    padding: 2px 6px; border-radius: 4px;
    text-transform: uppercase;
  }
  .logout-btn {
    display: block; width: 100%; text-align: center;
    padding: 8px; border-radius: 8px;
    background: none; border: 1px solid var(--border);
    color: var(--muted); font-size: 13px; cursor: pointer;
    text-decoration: none;
    transition: all 0.15s;
  }
  .logout-btn:hover { border-color: var(--crimson); color: var(--crimson); }

  /* Pages */
  .page { display: none; }
  .page.active { display: block; }
  .page-title {
    font-family: 'Syne', sans-serif;
    font-size: 26px; font-weight: 800;
    margin-bottom: 6px;
  }
  .page-sub { color: var(--muted); font-size: 14px; margin-bottom: 28px; }

  /* Cards */
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
  }
  .card-title { font-family: 'Syne', sans-serif; font-size: 13px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 8px; }
  .card-value { font-family: 'Syne', sans-serif; font-size: 36px; font-weight: 800; }
  .card-value.red { color: var(--crimson); }
  .card-value.green { color: var(--green); }
  .grid-4 { display: grid; grid-template-columns: repeat(4,1fr); gap: 16px; margin-bottom: 24px; }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }

  /* Tables */
  .table-wrap {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
  }
  .table-header {
    padding: 16px 20px;
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
  }
  .table-header-title { font-family: 'Syne', sans-serif; font-weight: 700; font-size: 14px; }
  table { width: 100%; border-collapse: collapse; }
  th {
    text-align: left; padding: 12px 20px;
    font-size: 11px; font-weight: 700;
    color: var(--muted); text-transform: uppercase;
    letter-spacing: 0.08em;
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
  }
  td { padding: 12px 20px; font-size: 13px; border-bottom: 1px solid var(--border); }
  tr:last-child td { border-bottom: none; }
  tr:hover td { background: var(--surface2); }
  .pill {
    display: inline-block; padding: 2px 8px;
    border-radius: 20px; font-size: 11px; font-weight: 600;
  }
  .pill-green { background: rgba(63,185,80,0.15); color: var(--green); }
  .pill-red { background: rgba(220,20,60,0.15); color: var(--crimson); }

  /* Referral */
  .referral-box {
    background: var(--surface2);
    border: 1px solid var(--border-red);
    border-radius: 12px;
    padding: 24px;
    text-align: center;
    margin-bottom: 24px;
  }
  .referral-code {
    font-family: 'Syne', sans-serif;
    font-size: 42px; font-weight: 800;
    letter-spacing: 0.2em;
    color: var(--crimson);
    margin: 12px 0;
  }
  .referral-hint { color: var(--muted); font-size: 13px; }
  .btn {
    display: inline-flex; align-items: center; gap: 8px;
    padding: 10px 20px; border-radius: 8px;
    font-family: 'Syne', sans-serif;
    font-weight: 700; font-size: 13px;
    cursor: pointer; border: none; transition: all 0.15s;
  }
  .btn-red { background: var(--crimson); color: #fff; }
  .btn-red:hover { background: #b01030; }
  .btn-outline {
    background: none;
    border: 1px solid var(--border);
    color: var(--text);
  }
  .btn-outline:hover { border-color: var(--crimson); color: var(--crimson); }
  .btn-discord { background: #5865F2; color: #fff; }
  .btn-discord:hover { background: #4752c4; }
  .input {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    padding: 10px 14px;
    font-size: 14px;
    font-family: 'DM Sans', sans-serif;
    width: 100%;
    outline: none;
    transition: border-color 0.15s;
  }
  .input:focus { border-color: var(--crimson); }
  .input-row { display: flex; gap: 10px; margin-top: 16px; }

  /* Search */
  .search-input {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    padding: 8px 14px;
    font-size: 13px;
    font-family: 'DM Sans', sans-serif;
    outline: none;
    width: 200px;
  }
  .search-input:focus { border-color: var(--crimson); }

  /* Toast */
  .toast {
    position: fixed; bottom: 24px; right: 24px;
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 18px;
    font-size: 13px;
    z-index: 9999;
    opacity: 0; transform: translateY(10px);
    transition: all 0.3s;
    pointer-events: none;
  }
  .toast.show { opacity: 1; transform: translateY(0); }
  .toast.success { border-color: var(--green); }
  .toast.error { border-color: var(--crimson); }

  /* Games grid */
  .games-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    gap: 10px;
    max-height: 400px; overflow-y: auto;
  }
  .game-chip {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 12px;
    display: flex; justify-content: space-between; align-items: center;
  }
  .game-chip-count {
    background: rgba(220,20,60,0.15);
    color: var(--crimson);
    font-weight: 700; font-size: 11px;
    padding: 2px 7px; border-radius: 10px;
  }
  .section-gap { margin-bottom: 24px; }

  /* Scrollbar */
  ::-webkit-scrollbar { width: 6px; }
  ::-webkit-scrollbar-track { background: var(--surface); }
  ::-webkit-scrollbar-thumb { background: var(--surface3); border-radius: 3px; }
  ::-webkit-scrollbar-thumb:hover { background: var(--crimson); }

  @media (max-width: 900px) {
    .grid-4 { grid-template-columns: 1fr 1fr; }
    .sidebar { width: 200px; }
    .main { margin-left: 200px; }
  }
</style>
</head>
<body>
<div class="layout">
  <!-- Sidebar -->
  <aside class="sidebar">
    <div class="logo">⚙ Crimson Gen</div>
    <nav>
      <button class="nav-item active" onclick="nav('overview')"><span class="nav-icon">📊</span> Overview</button>
      <button class="nav-item" onclick="nav('games')"><span class="nav-icon">🎮</span> Games</button>
      <button class="nav-item" onclick="nav('referral')"><span class="nav-icon">🎁</span> Referral</button>
      {% if is_staff %}
      <div style="height:1px;background:var(--border);margin:12px 0;"></div>
      <div style="font-size:10px;color:var(--muted);padding:4px 12px;letter-spacing:0.1em;text-transform:uppercase;font-weight:700;">Staff</div>
      <button class="nav-item" onclick="nav('stock')"><span class="nav-icon">📦</span> Stock</button>
      <button class="nav-item" onclick="nav('reports')"><span class="nav-icon">🚨</span> Reports</button>
      {% endif %}
    </nav>
    <div class="sidebar-bottom">
      <div class="user-card">
        <img src="{{ user.avatar }}" alt="">
        <div>
          <div class="user-card-name">{{ user.global_name }}</div>
          <div class="user-card-role">{% if is_staff %}<span class="badge-staff">Staff</span>{% else %}Member{% endif %}</div>
        </div>
      </div>
      <a href="/logout" class="logout-btn">Sign Out</a>
    </div>
  </aside>

  <!-- Main -->
  <main class="main">

    <!-- Overview -->
    <div class="page active" id="page-overview">
      <div class="page-title">Overview</div>
      <div class="page-sub">Welcome back, {{ user.global_name }}.</div>
      <div class="grid-4" id="stat-cards">
        <div class="card"><div class="card-title">Available</div><div class="card-value green" id="ov-available">–</div></div>
        <div class="card"><div class="card-title">Reported</div><div class="card-value red" id="ov-reported">–</div></div>
        <div class="card"><div class="card-title">Total Gens</div><div class="card-value" id="ov-gens">–</div></div>
        <div class="card"><div class="card-title">Today's Gens</div><div class="card-value red" id="ov-today">–</div></div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">Your Stats</div>
          <div style="margin-top:12px;">
            <div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border);font-size:14px;">
              <span style="color:var(--muted)">Gens Today</span>
              <span id="my-today">–</span>
            </div>
            <div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border);font-size:14px;">
              <span style="color:var(--muted)">Total Gens</span>
              <span id="my-total">–</span>
            </div>
            <div style="display:flex;justify-content:space-between;padding:8px 0;font-size:14px;">
              <span style="color:var(--muted)">Referral Bonus</span>
              <span id="my-ref">–</span>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-title">Quick Links</div>
          <div style="margin-top:12px;display:flex;flex-direction:column;gap:8px;">
            <button class="btn btn-outline" style="justify-content:center;width:100%" onclick="nav('games')">🎮 Browse Available Games</button>
            <button class="btn btn-outline" style="justify-content:center;width:100%" onclick="nav('referral')">🎁 Get Referral Code</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Games -->
    <div class="page" id="page-games">
      <div class="page-title">Games</div>
      <div class="page-sub">All games currently available in stock.</div>
      <div class="table-wrap section-gap">
        <div class="table-header">
          <div class="table-header-title">Available Games <span id="game-count" style="color:var(--muted);font-weight:400;font-size:13px;"></span></div>
          <input class="search-input" placeholder="Search games..." oninput="filterGames(this.value)">
        </div>
        <div style="padding:16px;" id="games-grid-wrap">
          <div class="games-grid" id="games-grid">
            <div style="color:var(--muted);font-size:13px;padding:20px;">Loading...</div>
          </div>
        </div>
      </div>
    </div>

    <!-- Referral -->
    <div class="page" id="page-referral">
      <div class="page-title">Referral</div>
      <div class="page-sub">Share your code for +1 daily gen. Redeem someone else's for the same bonus.</div>
      <div class="referral-box" id="ref-box">
        <div style="color:var(--muted);font-size:13px;">Loading...</div>
      </div>
      <div class="card">
        <div class="card-title">Redeem a Code</div>
        <p style="font-size:13px;color:var(--muted);margin-top:8px;">Enter a friend's referral code to get +1 daily gen.</p>
        <div class="input-row">
          <input class="input" id="redeem-input" placeholder="12345678" maxlength="8" style="letter-spacing:0.2em;font-family:'Syne',sans-serif;font-size:18px;font-weight:700;">
          <button class="btn btn-red" onclick="redeemCode()">Redeem</button>
        </div>
      </div>
    </div>

    <!-- Stock (Staff) -->
    <div class="page" id="page-stock">
      <div class="page-title">Stock Management</div>
      <div class="page-sub">View, search, and remove accounts from stock.</div>
      <div style="display:flex;gap:12px;margin-bottom:20px;">
        <a href="/api/staff/download" class="btn btn-outline">⬇ Download stock.txt</a>
      </div>
      <div class="table-wrap">
        <div class="table-header">
          <div class="table-header-title">All Accounts <span id="stock-count" style="color:var(--muted);font-weight:400;font-size:13px;"></span></div>
          <input class="search-input" placeholder="Search accounts..." oninput="filterStock(this.value)">
        </div>
        <table>
          <thead><tr><th>Credentials</th><th>Games</th><th>Action</th></tr></thead>
          <tbody id="stock-table"><tr><td colspan="3" style="color:var(--muted);text-align:center;padding:24px;">Loading...</td></tr></tbody>
        </table>
      </div>
    </div>

    <!-- Reports (Staff) -->
    <div class="page" id="page-reports">
      <div class="page-title">Reports</div>
      <div class="page-sub">Accounts reported as invalid by users.</div>
      <div class="table-wrap">
        <div class="table-header">
          <div class="table-header-title">Reported Accounts</div>
        </div>
        <table>
          <thead><tr><th>Account</th><th>Reason</th><th>Action</th></tr></thead>
          <tbody id="reports-table"><tr><td colspan="3" style="color:var(--muted);text-align:center;padding:24px;">Loading...</td></tr></tbody>
        </table>
      </div>
    </div>

  </main>
</div>

<div class="toast" id="toast"></div>

<script>
const IS_STAFF = {{ 'true' if is_staff else 'false' }};
let allGames = {};
let allStock = [];

function nav(page) {
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  document.getElementById('page-' + page).classList.add('active');
  document.querySelectorAll('.nav-item').forEach(n => {
    if (n.getAttribute('onclick') === `nav('${page}')`) n.classList.add('active');
  });
  if (page === 'games') loadGames();
  if (page === 'referral') loadReferral();
  if (page === 'stock' && IS_STAFF) loadStock();
  if (page === 'reports' && IS_STAFF) loadReports();
}

function toast(msg, type='success') {
  const t = document.getElementById('toast');
  t.textContent = (type === 'success' ? '✅ ' : '❌ ') + msg;
  t.className = 'toast show ' + type;
  setTimeout(() => t.classList.remove('show'), 3000);
}

// Overview
async function loadOverview() {
  const [stats, me] = await Promise.all([
    fetch('/api/stats').then(r=>r.json()),
    fetch('/api/me').then(r=>r.json()),
  ]);
  document.getElementById('ov-available').textContent = stats.available.toLocaleString();
  document.getElementById('ov-reported').textContent  = stats.reported.toLocaleString();
  document.getElementById('ov-gens').textContent      = stats.total_gens.toLocaleString();
  document.getElementById('ov-today').textContent     = stats.today_gens.toLocaleString();
  document.getElementById('my-today').textContent     = me.used_today;
  document.getElementById('my-total').textContent     = me.total_gens;
  document.getElementById('my-ref').innerHTML = me.has_referral
    ? '<span class="pill pill-green">Active +1</span>'
    : '<span class="pill">None</span>';
}

// Games
async function loadGames() {
  const data = await fetch('/api/games').then(r=>r.json());
  allGames = data;
  renderGames(data);
}

function renderGames(data) {
  const grid = document.getElementById('games-grid');
  const entries = Object.entries(data);
  document.getElementById('game-count').textContent = `(${entries.length})`;
  if (!entries.length) { grid.innerHTML = '<div style="color:var(--muted);padding:20px;font-size:13px;">No games in stock.</div>'; return; }
  grid.innerHTML = entries.map(([g, c]) =>
    `<div class="game-chip"><span>${g}</span><span class="game-chip-count">${c}</span></div>`
  ).join('');
}

function filterGames(q) {
  const filtered = {};
  for (const [g,c] of Object.entries(allGames)) {
    if (g.toLowerCase().includes(q.toLowerCase())) filtered[g] = c;
  }
  renderGames(filtered);
}

// Referral
async function loadReferral() {
  const me = await fetch('/api/me').then(r=>r.json());
  const box = document.getElementById('ref-box');
  if (me.referral_code) {
    box.innerHTML = `
      <div style="color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:0.1em;">Your Referral Code</div>
      <div class="referral-code">${me.referral_code}</div>
      <div class="referral-hint">Share this code with friends. Each person who redeems it gets +1 daily gen.</div>
      <button class="btn btn-outline" style="margin-top:16px;" onclick="copyCode('${me.referral_code}')">📋 Copy Code</button>
    `;
  } else {
    box.innerHTML = `
      <div style="color:var(--muted);font-size:13px;margin-bottom:16px;">You don't have a referral code yet.</div>
      <button class="btn btn-red" onclick="createCode()">Generate Referral Code</button>
    `;
  }
}

async function createCode() {
  const r = await fetch('/api/referral/create', {method:'POST'});
  if (r.ok) { loadReferral(); toast('Referral code created!'); }
  else toast('Failed to create code.', 'error');
}

function copyCode(code) {
  navigator.clipboard.writeText(code).then(() => toast('Code copied!'));
}

async function redeemCode() {
  const code = document.getElementById('redeem-input').value.trim();
  if (code.length !== 8) { toast('Code must be 8 digits.', 'error'); return; }
  const r = await fetch('/api/referral/redeem', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({code})
  });
  const d = await r.json();
  if (r.ok) { toast('Referral redeemed! +1 daily gen added.'); loadOverview(); }
  else toast(d.error || 'Failed to redeem.', 'error');
}

// Stock (Staff)
async function loadStock() {
  allStock = await fetch('/api/staff/stock').then(r=>r.json());
  document.getElementById('stock-count').textContent = `(${allStock.length})`;
  renderStock(allStock);
}

function renderStock(data) {
  const tbody = document.getElementById('stock-table');
  if (!data.length) { tbody.innerHTML = '<tr><td colspan="3" style="color:var(--muted);text-align:center;padding:24px;">No accounts.</td></tr>'; return; }
  tbody.innerHTML = data.map(a => `
    <tr>
      <td><code style="font-size:12px;">${a.username}:${a.password}</code></td>
      <td style="color:var(--muted);font-size:12px;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${a.games}">${a.games}</td>
      <td><button class="btn btn-outline" style="padding:5px 12px;font-size:12px;" onclick="removeAccount('${a.username}:${a.password}')">Remove</button></td>
    </tr>
  `).join('');
}

function filterStock(q) {
  const f = allStock.filter(a =>
    a.username.toLowerCase().includes(q.toLowerCase()) ||
    a.games.toLowerCase().includes(q.toLowerCase())
  );
  renderStock(f);
}

async function removeAccount(creds) {
  if (!confirm(`Remove ${creds}?`)) return;
  const r = await fetch('/api/staff/remove', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({account: creds})
  });
  if (r.ok) { toast('Account removed.'); loadStock(); loadOverview(); }
  else toast('Failed.', 'error');
}

// Reports (Staff)
async function loadReports() {
  const data = await fetch('/api/staff/reports').then(r=>r.json());
  const tbody = document.getElementById('reports-table');
  if (!data.length) { tbody.innerHTML = '<tr><td colspan="3" style="color:var(--muted);text-align:center;padding:24px;">No reports.</td></tr>'; return; }
  tbody.innerHTML = data.map(r => `
    <tr>
      <td><code style="font-size:12px;">${r.account}</code></td>
      <td style="color:var(--muted);font-size:13px;">${r.reason}</td>
      <td><button class="btn btn-outline" style="padding:5px 12px;font-size:12px;" onclick="clearReport('${r.account}')">Clear</button></td>
    </tr>
  `).join('');
}

async function clearReport(account) {
  const r = await fetch('/api/staff/clear_report', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({account})
  });
  if (r.ok) { toast('Report cleared.'); loadReports(); }
  else toast('Failed.', 'error');
}

// Init
loadOverview();
</script>
</body>
</html>"""

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
