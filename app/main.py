"""Aula de Finanzas: registro, pago por suscripcion, curso por niveles con examen,
certificado verificable, programa de referidos con ventana de 30 dias, estado alumni
(renovacion $10/mes) y panel de administracion."""
import hashlib, hmac, io, json, os, random, secrets, sqlite3, sys, re
# Import robusto: funciona tanto si se lanza como `uvicorn app.main:app`
# (desde la raiz del proyecto) como `uvicorn main:app` (desde app/).
try:
    from app.db import get_db, init_db
except ImportError:
    from db import get_db, init_db
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from html import escape
from html.parser import HTMLParser

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None

BASE = Path(__file__).parent
DB = os.getenv("DB_PATH", "aula.db")
APP_URL = os.getenv("APP_URL", "http://localhost:8000")
LS_KEY = os.getenv("LEMONSQUEEZY_API_KEY", "")
LS_STORE = os.getenv("LEMONSQUEEZY_STORE_ID", "")
LS_VARIANT = os.getenv("LEMONSQUEEZY_VARIANT_ID", "")
LS_ALUMNI_VARIANT = os.getenv("LEMONSQUEEZY_ALUMNI_VARIANT_ID", "")
LS_HOOK = os.getenv("LEMONSQUEEZY_WEBHOOK_SECRET", "")
# --- Pasarelas activas (PayPal + Binance USDT) ---
PAYPAL_CID = os.getenv("PAYPAL_CLIENT_ID", "")
PAYPAL_SECRET = os.getenv("PAYPAL_APP_SECRET", "")
PAYPAL_MODE = os.getenv("PAYPAL_MODE", "live")
PAYPAL_BASE = "https://api-m.sandbox.paypal.com" if PAYPAL_MODE == "sandbox" else "https://api-m.paypal.com"
USDT_ADDRESS = os.getenv("USDT_TRC20_ADDRESS", "").strip()
USDT_NETWORK = os.getenv("USDT_NETWORK_LABEL", "TRC20 (Tron)")
SUB_USD = float(os.getenv("SUBSCRIPTION_USD", "29"))
ALUMNI_USD = float(os.getenv("ALUMNI_USD", "10"))
PRICE = os.getenv("PRICE_LABEL", f"{SUB_USD:g} USD / mes")
ALUMNI_PRICE = os.getenv("ALUMNI_PRICE_LABEL", f"{ALUMNI_USD:g} USD / mes")
DEV = os.getenv("DEV_MODE") == "1"
if DEV and os.getenv("ENVIRONMENT", "production").lower() == "production":
    raise RuntimeError("DEV_MODE=1 no esta permitido en produccion")
REF_FIXED = float(os.getenv("REFERRAL_FIXED", "20"))
REF_PCT = float(os.getenv("REFERRAL_PCT", "69"))
REF_MONTHS = int(os.getenv("REFERRAL_MONTHS", "1"))
REF_MIN = os.getenv("REFERRAL_MIN_PAYOUT", "60")
REF_WINDOW_DAYS = int(os.getenv("REFERRAL_WINDOW_DAYS", "30"))
CONTACT = os.getenv("CONTACT_EMAIL", "")
# Datos comerciales y legales con defaults razonables: ya NO bloquean el pago.
BUSINESS_NAME = os.getenv("BUSINESS_NAME", "Aula de Finanzas")
BUSINESS_COUNTRY = os.getenv("BUSINESS_COUNTRY", "Nicaragua")
BUSINESS_ADDRESS = os.getenv("BUSINESS_ADDRESS", "Managua, Nicaragua")
GOVERNING_LAW = os.getenv("GOVERNING_LAW", "Leyes de la Republica de Nicaragua")
REFUND_POLICY = os.getenv("REFUND_POLICY",
    "Por ser servicio digital ya entregado, el acceso es inmediato tras el pago y no admite reembolso. "
    "Si tienes un problema con tu pago, escribe al correo de contacto.")
LEGAL_READY = all((CONTACT, BUSINESS_NAME, BUSINESS_COUNTRY, BUSINESS_ADDRESS, GOVERNING_LAW, REFUND_POLICY))
# Para poder cobrar basta con UN metodo de pago configurado (PayPal o Binance USDT).
LS_READY = all((LS_KEY, LS_STORE, LS_VARIANT, LS_HOOK))
PAYPAL_READY = bool(PAYPAL_CID) and bool(PAYPAL_SECRET)
BINANCE_READY = bool(USDT_ADDRESS)
PAYMENTS_READY = PAYPAL_READY or BINANCE_READY or LS_READY
ADMINS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
PASS_RATIO, EXAM_SIZE, LESSONS_PER_MODULE = 0.8, 6, 10
FONTS = BASE / "static" / "fonts"
ADS = BASE / "static" / "ads"
ADS.mkdir(parents=True, exist_ok=True)
MEDIA_DIR = Path(os.getenv("UPLOAD_DIR", str(BASE / "uploads"))).resolve()
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
AD_USER = MEDIA_DIR / "ads"
AD_USER.mkdir(parents=True, exist_ok=True)


def _ensure_default_ads():
    """Genera placeholders PNG para ad1..ad4 si no existen.
    El admin puede sobreescribirlos via /admin/anuncios."""
    if Image is None:
        return
    existing = {p.stem for p in ADS.glob("*.png")} | {p.stem for p in AD_USER.glob("*.png")}
    defaults = {
        "ad1": ("Aprende finanzas", "paso a paso", (242, 193, 78)),
        "ad2": ("100 clases", "100% online", (78, 194, 242)),
        "ad3": ("Certificado", "verificable", (78, 242, 154)),
        "ad4": ("Programa de", "referidos", (194, 78, 242)),
    }
    for name, (l1, l2, color) in defaults.items():
        if name in existing:
            continue
        try:
            img = Image.new("RGB", (1080, 1080), (20, 30, 40))
            d = ImageDraw.Draw(img)
            d.rectangle([0, 0, 1080, 200], fill=color)
            try:
                font_b = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 90)
                font_s = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 40)
            except Exception:
                font_b = font_s = ImageFont.load_default()
            d.text((60, 60), "AF", fill=(20, 30, 40), font=font_b)
            d.text((140, 400), l1, fill=color, font=font_b)
            d.text((140, 530), l2, fill=color, font=font_b)
            d.rectangle([0, 900, 1080, 1080], fill=(40, 50, 60))
            d.text((60, 950), "Aula de Finanzas", fill=(200, 206, 212), font=font_s)
            img.save(str(ADS / f"{name}.png"), optimize=True)
        except Exception:
            pass

_ensure_default_ads()


def ad_images():
    out = {}
    if ADS.exists():
        for p in sorted(ADS.glob("*.png")):
            out[p.stem] = p
    for p in sorted(AD_USER.glob("*.png")):
        out[p.stem] = p
    return list(out.items())

def ad_path(name):
    if not name.replace("_", "").isalnum():
        return None
    up = AD_USER / f"{name}.png"
    if up.exists(): return up
    sp = ADS / f"{name}.png"
    if sp.exists(): return sp
    return None

def public_url(request: Request) -> str:
    """URL publica base del deploy, derivada del request (Render proxy) o de APP_URL.
    En Render el proxy inyecta X-Forwarded-Proto y X-Forwarded-Host."""
    if APP_URL and "localhost" not in APP_URL.lower():
        return APP_URL.rstrip("/")
    host = (request.headers.get("x-forwarded-host")
            or request.headers.get("host")
            or (request.url.hostname or "localhost"))
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    if ":" in host and not host.startswith("["):
        host = host.split(":", 1)[0]
    return f"{scheme}://{host}"

from contextlib import asynccontextmanager

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _migrate_columns()
    init_db()
    yield

SECRET_KEY = os.getenv("SECRET_KEY", "")
if len(SECRET_KEY) < 32:
    raise RuntimeError("SECRET_KEY debe estar configurada y tener al menos 32 caracteres aleatorios")

app = FastAPI(title="Aula de Finanzas", lifespan=_lifespan)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, same_site="lax",
                   https_only=os.getenv("HTTPS_ONLY", "1") == "1", max_age=60 * 60 * 24 * 14)

@app.middleware("http")
async def security_headers_and_csrf(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path != "/webhooks/lemonsqueezy":
        source = request.headers.get("origin") or request.headers.get("referer")
        if not source or urlsplit(source).netloc.lower() != request.headers.get("host", "").lower():
            return JSONResponse({"detail": "Solicitud de origen no permitido"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    return response
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
app.mount("/media", StaticFiles(directory=MEDIA_DIR), name="media")
tpl = Jinja2Templates(directory=BASE / "templates")
CURSO = json.loads((BASE / "content" / "curso.json").read_text("utf-8"))["modules"]


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

_MIGRATION_COLS = ("ref_code TEXT", "referred_by TEXT", "course_completed_at TEXT",
                   "alumni_until TEXT", "ref_window_until TEXT", "admin_suspended INTEGER NOT NULL DEFAULT 0",
                   "alumni_sub_id TEXT")

def _migrate_columns():
    try:
        with get_db() as c:
            for col in _MIGRATION_COLS:
                try:
                    c.execute(f"ALTER TABLE users ADD COLUMN {col}")
                except sqlite3.OperationalError:
                    pass
    except sqlite3.OperationalError:
        pass


def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

def parse_dt(s):
    if not s: return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))

def remember_ref(request):
    code = (request.query_params.get("ref") or "").strip().upper()[:20]
    if code.replace("_", "").isalnum(): request.session["ref"] = code

def asset_v():
    return int(max(f.stat().st_mtime for f in (BASE / "static").iterdir() if f.is_file()))

def auth_attempt_key(request):
    host = request.client.host if request.client else "unknown"
    return hashlib.sha256(host.encode("utf-8", "ignore")).hexdigest()

def auth_is_limited(request, record=False):
    key = auth_attempt_key(request)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat(timespec="seconds")
    with get_db() as c:
        c.execute("DELETE FROM auth_attempts WHERE attempted_at < ?", (cutoff,))
        count = c.execute("SELECT COUNT(*) FROM auth_attempts WHERE ip_hash=? AND attempted_at>=?", (key, cutoff)).fetchone()[0]
        if record:
            c.execute("INSERT INTO auth_attempts(ip_hash,attempted_at) VALUES(?,?)", (key, now()))
        return count >= 10

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def check_pw(pw, stored):
    salt, _ = stored.split("$")
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(salt)), stored)

def current_user(request):
    uid = request.session.get("uid")
    if not uid: return None
    with get_db() as c:
        return c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def is_admin(u): return bool(u) and u["email"] in ADMINS

def can_open(u, done, m, l): return is_admin(u) or lesson_open(done, m, l)

def done_keys(uid):
    with get_db() as c:
        return {r["key"] for r in c.execute("SELECT key FROM progress WHERE user_id=?", (uid,))}

class _BoardSanitizer(HTMLParser):
    ALLOWED = {"div", "span"}
    CLASSES = {"big", "coins", "bars"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag not in self.ALLOWED: return
        clean = []
        for key, value in attrs:
            if key == "class" and value in self.CLASSES:
                clean.append(f'class="{escape(value, quote=True)}"')
            elif key == "style" and tag == "div":
                rules = []
                for rule in (value or "").split(";"):
                    if ":" not in rule: continue
                    prop, val = [x.strip().lower() for x in rule.split(":", 1)]
                    if prop == "width" and re.fullmatch(r"(?:100|[0-9]{1,2})(?:\.[0-9]+)?%", val):
                        rules.append(f"width:{val}")
                    elif prop == "background" and re.fullmatch(r"#[0-9a-f]{3}(?:[0-9a-f]{3})?", val):
                        rules.append(f"background:{val}")
                if rules: clean.append(f'style="{escape(";".join(rules), quote=True)}"')
        self.parts.append("<" + tag + (" " + " ".join(clean) if clean else "") + ">")
    def handle_endtag(self, tag):
        if tag in self.ALLOWED: self.parts.append(f"</{tag}>")
    def handle_data(self, data): self.parts.append(escape(data))

def sanitize_board(value):
    parser = _BoardSanitizer()
    parser.feed(str(value or ""))
    parser.close()
    return "".join(parser.parts)

def lesson_data(m, l):
    if not (1 <= int(m) <= len(CURSO) and 1 <= int(l) <= LESSONS_PER_MODULE):
        return None
    p = BASE / "content" / f"m{m:02d}" / f"l{l:02d}.json"
    if not p.exists(): return None
    try:
        data = json.loads(p.read_text("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("steps"), list): return None
        for step in data["steps"]:
            if isinstance(step, dict):
                step["board"] = sanitize_board(step.get("board", ""))
        video = str(data.get("video_url", ""))
        data["video_url"] = video if video.startswith("https://") else ""
        return data
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None

def module_done(done, m): return all(f"{m}-{i}" in done for i in range(1, LESSONS_PER_MODULE + 1))
def module_open(done, m): return m == 1 or module_done(done, m - 1)
def lesson_open(done, m, l): return module_open(done, m) and (l == 1 or f"{m}-{l-1}" in done)

def course_complete(u):
    return bool(u) and bool(u["course_completed_at"])

def window_active(u):
    t = parse_dt(u["ref_window_until"]) if u else None
    return bool(t) and t > datetime.now(timezone.utc)

def alumni_active(u):
    t = parse_dt(u["alumni_until"]) if u else None
    return bool(t) and t > datetime.now(timezone.utc)

def is_active(u):
    if is_admin(u): return True
    if u["admin_suspended"]: return False
    if alumni_active(u): return True
    if u["sub_status"] in ("active", "on_trial"): return True
    if u["sub_status"] == "cancelled" and u["ends_at"]:
        t = parse_dt(u["ends_at"])
        if t and t > datetime.now(timezone.utc): return True
    if course_complete(u) and window_active(u): return True
    return False

def ref_eligible(u):
    if is_admin(u): return True
    if not u or not course_complete(u): return False
    return window_active(u) or alumni_active(u) or is_active(u)

def ref_window_state(u):
    t = parse_dt(u["ref_window_until"]) if u and u["ref_window_until"] else None
    if not t: return "none", None
    return ("active" if t > datetime.now(timezone.utc) else "expired"), t.isoformat()

def make_ref_code(uid): return f"AUFN_{uid:05d}"

def ensure_ref_code(u):
    if not u or u["ref_code"]: return u["ref_code"]
    code = make_ref_code(u["id"])
    with get_db() as c:
        c.execute("UPDATE users SET ref_code=? WHERE id=? AND ref_code IS NULL", (code, u["id"]))
        c.commit()
    return code

DEFAULT_SITE_CONTENT = {
    "hero_title": "Aprende a gestionar tu dinero con criterio y estructura",
    "hero_subtitle": "Un programa practico de educacion financiera, paso a paso y a tu ritmo.",
    "hero_cta": "Adquirir el curso",
    "announcement": "Formacion financiera practica, desde las bases hasta la planificacion patrimonial.",
    "about_title": "Aprende a tomar mejores decisiones financieras",
    "about_text": "Estudia con una ruta organizada, ejercicios y evaluaciones para comprobar lo aprendido.",
    "image_url": "",
    "theme_accent": "#c69b45",
    "custom_sections": []
}

def site_content(published=True):
    try:
        with get_db() as c:
            row = c.execute("SELECT draft_json,published_json FROM site_content WHERE id=1").fetchone()
        if row:
            return json.loads(row["published_json"] if published else row["draft_json"])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return DEFAULT_SITE_CONTENT.copy()

def is_editor(u):
    if not u: return False
    if is_admin(u): return True
    try:
        with get_db() as c:
            return bool(c.execute("SELECT 1 FROM site_editors WHERE email=?", (u["email"],)).fetchone())
    except sqlite3.OperationalError:
        return False

def render(request, name, **ctx):
    u = current_user(request)
    return tpl.TemplateResponse(request, name, {
        "user": u, "price": PRICE, "alumni_price": ALUMNI_PRICE, "dev": DEV, "asset_v": asset_v(),
        "ref_text": f"{REF_FIXED:g} USD" if REF_FIXED > 0 else f"{REF_PCT:g}%",
        "ref_when": ("por la primera suscripcion de cada persona que se registre con tu enlace" if REF_MONTHS == 1
                     else f"por cada uno de los primeros {REF_MONTHS} pagos de cada persona que se registre con tu enlace"),
        "ref_months": REF_MONTHS, "ref_min": REF_MIN, "ref_window_days": REF_WINDOW_DAYS, "contact": CONTACT,
        "business_name": BUSINESS_NAME, "business_country": BUSINESS_COUNTRY,
        "business_address": BUSINESS_ADDRESS, "governing_law": GOVERNING_LAW,
        "refund_policy": REFUND_POLICY, "legal_ready": LEGAL_READY, "payments_ready": PAYMENTS_READY,
        "paypal_ready": PAYPAL_READY, "binance_ready": BINANCE_READY, "paypal_cid": PAYPAL_CID,
        "sub_usd": f"{SUB_USD:g}", "alumni_usd": f"{ALUMNI_USD:g}", "usdt_network": USDT_NETWORK,
        "adm": is_admin(u), "editorok": is_editor(u), "refok": ref_eligible(u), "site": site_content(True), **ctx})

def gate(request):
    u = current_user(request)
    if not u: return None, RedirectResponse("/login", 303)
    if not is_active(u): return u, RedirectResponse("/suscribirse", 303)
    return u, None

def admin_only(u):
    return u if is_admin(u) else None


# ---------- paginas publicas ----------
@app.get("/")
def home(request: Request):
    remember_ref(request)
    return render(request, "home.html", modules=CURSO, n=LESSONS_PER_MODULE, preview=True)

@app.get("/muestra")
def preview(request: Request):
    data = lesson_data(1, 1)
    if not data:
        return render(request, "muestra_no_disponible.html")
    sample = dict(data)
    sample["steps"] = list(data.get("steps", []))[:4]
    sample["questions"] = []
    sample["video_url"] = ""
    return render(request, "leccion.html", m=1, l=1, lesson=sample,
                  mod=CURSO[0], pos=None, preview=True)

@app.get("/terminos")
def terms(request: Request): return render(request, "terminos.html")

@app.get("/privacidad")
def privacy(request: Request): return render(request, "privacidad.html")

@app.get("/healthz")
def healthz():
    try:
        with get_db() as c:
            c.execute("SELECT 1").fetchone()
        return {"status": "ok", "database": "ok"}
    except sqlite3.Error:
        return JSONResponse({"status": "degraded", "database": "error"}, status_code=503)

@app.get("/verificar/{code}")
def verify(request: Request, code: str):
    with get_db() as c:
        r = c.execute("SELECT * FROM certs WHERE code=?", (code.upper(),)).fetchone()
    return render(request, "verificar.html", cert=r)


# ---------- registro, login, pago ----------
@app.get("/registro")
def register_form(request: Request):
    remember_ref(request)
    return render(request, "registro.html", error=None)

@app.post("/registro")
def register(request: Request, name: str = Form(...), email: str = Form(...), country: str = Form(...),
             password: str = Form(...), password2: str = Form(...), terms: str = Form(None)):
    if auth_is_limited(request): raise HTTPException(429, "Demasiados intentos. Espera 15 minutos e intenta de nuevo.")
    auth_is_limited(request, record=True)
    email = email.strip().lower()
    err = None
    if len(name.strip()) < 3: err = "Escribe tu nombre completo."
    elif not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254: err = "Correo no valido."
    elif len(password) < 10 or len(password) > 128: err = "La contrasena debe tener entre 10 y 128 caracteres."
    elif password != password2: err = "Las contrasenas no coinciden."
    elif not terms: err = "Debes aceptar los terminos y la politica de privacidad."
    if err: return render(request, "registro.html", error=err)
    ref = (request.session.get("ref") or "").upper()
    try:
        with get_db() as c:
            if ref and not c.execute("SELECT 1 FROM users WHERE ref_code=?", (ref,)).fetchone(): ref = ""
            cur = c.execute("INSERT INTO users(email,pw,name,country,accepted_terms_at,created,referred_by) VALUES(?,?,?,?,?,?,?)",
                            (email, hash_pw(password), name.strip(), country.strip(), now(), now(), ref or None))
            c.commit()
            request.session.clear()
            request.session["uid"] = cur.lastrowid
    except sqlite3.IntegrityError:
        return render(request, "registro.html", error="Ese correo ya esta registrado. Inicia sesion.")
    return RedirectResponse("/suscribirse", 303)

@app.get("/login")
def login_form(request: Request): return render(request, "login.html", error=None)

@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    if auth_is_limited(request): raise HTTPException(429, "Demasiados intentos. Espera 15 minutos.")
    with get_db() as c:
        u = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone()
    if len(password) > 128 or not u or not check_pw(password, u["pw"]):
        auth_is_limited(request, record=True)
        return render(request, "login.html", error="Correo o contrasena incorrectos.")
    if u["admin_suspended"] and not is_admin(u):
        return render(request, "login.html", error="La cuenta esta temporalmente suspendida. Contacta con soporte.")
    with get_db() as c:
        c.execute("DELETE FROM auth_attempts WHERE ip_hash=?", (auth_attempt_key(request),))
    request.session.clear(); request.session["uid"] = u["id"]
    return RedirectResponse("/curso", 303)

@app.post("/salir")
def logout(request: Request):
    request.session.clear(); return RedirectResponse("/", 303)

@app.get("/suscribirse")
def subscribe(request: Request):
    u = current_user(request)
    if not u: return RedirectResponse("/registro", 303)
    if is_active(u): return RedirectResponse("/curso", 303)
    missing_legal = []
    if not CONTACT: missing_legal.append("CONTACT_EMAIL")
    if not BUSINESS_NAME: missing_legal.append("BUSINESS_NAME")
    if not BUSINESS_COUNTRY: missing_legal.append("BUSINESS_COUNTRY")
    if not BUSINESS_ADDRESS: missing_legal.append("BUSINESS_ADDRESS")
    if not GOVERNING_LAW: missing_legal.append("GOVERNING_LAW")
    if not REFUND_POLICY: missing_legal.append("REFUND_POLICY")
    methods_ok = []
    if PAYPAL_READY: methods_ok.append("PayPal")
    if BINANCE_READY: methods_ok.append("Binance USDT")
    diag = {
        "legal_ok": LEGAL_READY, "missing_legal": missing_legal,
        "paypal_ok": PAYPAL_READY, "binance_ok": BINANCE_READY,
        "methods_ok": methods_ok, "any_method": bool(methods_ok),
    }
    return render(request, "suscribirse.html", modules=CURSO, n=LESSONS_PER_MODULE,
                  completed=course_complete(u), alumni_variant_ok=bool(LS_ALUMNI_VARIANT),
                  enviado=request.query_params.get("enviado") == "1",
                  retiro=request.query_params.get("retiro") == "1", diag=diag)

@app.post("/pagar")
def pay(request: Request):
    u = current_user(request)
    if not u: return RedirectResponse("/login", 303)
    return RedirectResponse("/suscribirse", 303)


# ---------- helpers de pago ----------
_PP_TOKEN = ["", 0]

def amount_for_kind(kind):
    return ALUMNI_USD if kind == "alumni" else SUB_USD

def paypal_token():
    import time
    t, exp = _PP_TOKEN
    if t and exp > time.time() + 60:
        return t
    auth = httpx.BasicAuth(PAYPAL_CID, PAYPAL_SECRET)
    r = httpx.post(f"{PAYPAL_BASE}/v1/oauth2/token",
                   data={"grant_type": "client_credentials"}, auth=auth, timeout=15)
    r.raise_for_status()
    d = r.json()
    _PP_TOKEN[0] = d["access_token"]
    _PP_TOKEN[1] = time.time() + int(d.get("expires_in", 3600))
    return d["access_token"]

def paypal_create_order(amount_usd):
    token = paypal_token()
    body = {"intent": "CAPTURE",
            "purchase_units": [{"amount": {"currency_code": "USD", "value": f"{amount_usd:.2f}"}}]}
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    r = httpx.post(f"{PAYPAL_BASE}/v2/checkout/orders", json=body, headers=h, timeout=20)
    r.raise_for_status()
    return r.json()["id"]

def paypal_capture(order_id):
    token = paypal_token()
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    r = httpx.post(f"{PAYPAL_BASE}/v2/checkout/orders/{order_id}/capture", headers=h, timeout=20)
    if r.status_code >= 400:
        g = httpx.get(f"{PAYPAL_BASE}/v2/checkout/orders/{order_id}", headers=h, timeout=20)
        if g.status_code == 200 and g.json().get("status") == "COMPLETED":
            return g.json()
        r.raise_for_status()
    return r.json()

def paypal_capture_ok(data, amount_usd):
    if not data or data.get("status") != "COMPLETED":
        return False
    try:
        pu = data["purchase_units"][0]["payments"]["captures"][0]
        return pu.get("status") == "COMPLETED" and abs(float(pu["amount"]["value"]) - amount_usd) < 0.01
    except (KeyError, ValueError, TypeError, IndexError):
        return False

def new_payment_ref(prefix):
    return f"{prefix}-{secrets.token_hex(5).upper()}"

def grant_access(uid, amount_usd, kind="subscription", invoice_id=None):
    with get_db() as c:
        if kind == "alumni":
            cur = c.execute("SELECT alumni_until FROM users WHERE id=?", (uid,)).fetchone()
            t0 = parse_dt(cur["alumni_until"]) if cur and cur["alumni_until"] else datetime.now(timezone.utc)
            base_t = max(t0, datetime.now(timezone.utc))
            c.execute("UPDATE users SET alumni_until=? WHERE id=?",
                      ((base_t + timedelta(days=30)).isoformat(timespec="seconds"), uid))
        else:
            ends = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
            current = c.execute("SELECT id, referred_by, sub_status FROM users WHERE id=?", (uid,)).fetchone()
            if current and current["sub_status"] not in ("cancelled", "paused"):
                c.execute("UPDATE users SET sub_status='active', ends_at=? WHERE id=?", (ends, uid))
            if current and current["referred_by"] and invoice_id:
                ref = c.execute("SELECT id FROM users WHERE ref_code=?", (current["referred_by"],)).fetchone()
                n = c.execute("SELECT COUNT(*) FROM commissions WHERE referred_id=? AND status!='reversada'",
                              (uid,)).fetchone()[0]
                base = int(round(amount_usd * 100))
                amt = min(int(REF_FIXED * 100), base * 80 // 100) if REF_FIXED > 0 else int(base * REF_PCT / 100)
                if ref and ref["id"] != uid and n < REF_MONTHS and amt > 0:
                    c.execute("INSERT OR IGNORE INTO commissions(referrer_id,referred_id,invoice_id,amount,currency,created) VALUES(?,?,?,?,?,?)",
                              (ref["id"], uid, invoice_id, amt, "USD", now()))
        c.commit()

def require_payable(u, kind):
    if not u: raise HTTPException(401, "Debes iniciar sesion.")
    if kind == "alumni":
        if not (course_complete(u) or is_admin(u)): raise HTTPException(403, "La renovacion alumni es solo para graduados.")
        if alumni_active(u): raise HTTPException(409, "Tu acceso alumni ya esta activo.")
    else:
        if is_active(u): raise HTTPException(409, "Ya tienes acceso activo.")


# ---------- PayPal ----------
@app.post("/api/paypal/orden")
async def paypal_order(request: Request):
    u = current_user(request)
    if not u: raise HTTPException(401, "Debes iniciar sesion.")
    if not PAYPAL_READY:
        raise HTTPException(503, "PayPal todavia no esta configurado. Contacta con soporte.")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Peticion invalida.")
    kind = "alumni" if body.get("kind") == "alumni" else "subscription"
    require_payable(u, kind)
    try:
        order_id = paypal_create_order(amount_for_kind(kind))
    except httpx.HTTPError:
        raise HTTPException(502, "No se pudo iniciar el pago con PayPal.")
    return {"orderID": order_id, "kind": kind}

@app.post("/api/paypal/capturar")
async def paypal_capture_endpoint(request: Request):
    u = current_user(request)
    if not u: raise HTTPException(401, "Debes iniciar sesion.")
    if not PAYPAL_READY:
        raise HTTPException(503, "PayPal todavia no esta configurado.")
    try:
        body = await request.json()
        order_id = str(body.get("orderID") or "")
        kind = "alumni" if body.get("kind") == "alumni" else "subscription"
    except Exception:
        raise HTTPException(400, "Peticion invalida.")
    if not order_id: raise HTTPException(400, "Falta el identificador de la orden.")
    require_payable(u, kind)
    amt = amount_for_kind(kind)
    try:
        data = paypal_capture(order_id)
    except httpx.HTTPError:
        raise HTTPException(502, "No se pudo confirmar el pago con PayPal.")
    if not paypal_capture_ok(data, amt):
        raise HTTPException(402, "El pago no se completo o el monto no coincide.")
    inv = f"PP-{order_id}"
    redir = "/referidos" if kind == "alumni" else "/curso"
    with get_db() as c:
        existing = c.execute("SELECT status FROM pending_payments WHERE reference=?", (inv,)).fetchone()
        if existing and existing["status"] == "aprobada":
            return {"ok": True, "redirect": redir, "duplicate": True}
        c.execute("INSERT OR IGNORE INTO pending_payments(user_id,method,kind,amount,currency,reference,external_id,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (u["id"], "paypal", kind, int(round(amt * 100)), "USD", inv, order_id, "aprobada", now()))
        c.commit()
    grant_access(u["id"], amt, kind, invoice_id=inv)
    return {"ok": True, "redirect": redir}


# ---------- Binance USDT ----------
@app.post("/pagar/binance/crear")
def binance_create(request: Request, kind: str = Form("subscription")):
    u = current_user(request)
    if not u: return RedirectResponse("/login", 303)
    if not BINANCE_READY:
        raise HTTPException(503, "El pago con USDT todavia no esta configurado.")
    kind = "alumni" if kind == "alumni" else "subscription"
    require_payable(u, kind)
    ref = new_payment_ref("BIN")
    amt = amount_for_kind(kind)
    with get_db() as c:
        c.execute("INSERT INTO pending_payments(user_id,method,kind,amount,currency,reference,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (u["id"], "binance", kind, int(round(amt * 100)), "USD", ref, "pendiente", now()))
        c.commit()
    return RedirectResponse(f"/pagar/binance/{ref}", 303)

@app.get("/pagar/binance/{ref}")
def binance_page(request: Request, ref: str):
    u = current_user(request)
    if not u: return RedirectResponse("/login", 303)
    with get_db() as c:
        row = c.execute("SELECT * FROM pending_payments WHERE reference=?", (ref,)).fetchone()
    if not row or row["user_id"] != u["id"] or row["method"] != "binance":
        raise HTTPException(404, "Orden de pago no encontrada.")
    amt_usd = row["amount"] / 100
    return render(request, "pagar_binance.html", row=row, amt_usd=f"{amt_usd:g}",
                  usdt_address=USDT_ADDRESS, usdt_network=USDT_NETWORK)

@app.post("/pagar/binance/{ref}/confirmar")
async def binance_confirm(request: Request, ref: str):
    u = current_user(request)
    if not u: return RedirectResponse("/login", 303)
    try:
        body = await request.json()
        txid = str(body.get("txid") or "").strip()
    except Exception:
        txid = ""
    if len(txid) < 8 or len(txid) > 120:
        return JSONResponse({"ok": False, "detail": "Introduce el hash (TXID) de la transaccion en Binance."}, 400)
    with get_db() as c:
        row = c.execute("SELECT * FROM pending_payments WHERE reference=?", (ref,)).fetchone()
        if not row or row["user_id"] != u["id"]:
            raise HTTPException(404, "Orden no encontrada.")
        if row["status"] != "pendiente":
            return JSONResponse({"ok": False, "detail": "Esta orden ya fue enviada o revisada."}, 409)
        c.execute("UPDATE pending_payments SET external_id=?, status='pendiente' WHERE id=?", (txid, row["id"]))
        c.commit()
    return {"ok": True, "redirect": "/suscribirse?enviado=1"}

@app.get("/pagar/binance/qr/{ref}.png")
def binance_qr(request: Request, ref: str):
    if not USDT_ADDRESS: raise HTTPException(503, "USDT no configurado")
    try:
        import qrcode
    except ImportError:
        raise HTTPException(503, "Generador de QR no disponible")
    with get_db() as c:
        row = c.execute("SELECT 1 FROM pending_payments WHERE reference=?", (ref,)).fetchone()
    if not row: raise HTTPException(404)
    img = qrcode.make(USDT_ADDRESS)
    buf = io.BytesIO(); img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


@app.post("/webhooks/lemonsqueezy")
async def webhook(request: Request):
    raw = await request.body()
    if not LS_HOOK:
        raise HTTPException(503, "Webhook no configurado")
    good = hmac.new(LS_HOOK.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get("X-Signature", ""), good):
        raise HTTPException(401, "firma invalida")
    try:
        p = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "payload invalido")
    try:
        ev = p["meta"]["event_name"]
        a = p["data"]["attributes"]
        custom = p["meta"].get("custom_data") or {}
        uid_raw = custom.get("user_id") if isinstance(custom, dict) else None
        uid = int(uid_raw) if uid_raw is not None else None
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "estructura de webhook invalida")
    variant = str(a.get("variant_id") or "")
    if ev in {"subscription_payment_success", "subscription_payment_refunded"}:
        event_key = f"{ev}:{p['data'].get('id', '')}"
        if event_key.endswith(":"):
            raise HTTPException(400, "evento sin identificador")
        with get_db() as c:
            inserted = c.execute("INSERT OR IGNORE INTO processed_events(event_key,processed_at) VALUES(?,?)",
                                 (event_key, now())).rowcount
        if not inserted:
            return {"ok": True, "duplicate": True}
    is_alumni = bool(LS_ALUMNI_VARIANT) and variant == LS_ALUMNI_VARIANT

    if ev in {"subscription_created", "subscription_updated", "subscription_cancelled", "subscription_resumed",
              "subscription_expired", "subscription_paused", "subscription_unpaused"} and uid:
        with get_db() as c:
            if is_alumni:
                current = c.execute("SELECT alumni_until FROM users WHERE id=?", (int(uid),)).fetchone()
                if ev == "subscription_created":
                    c.execute("UPDATE users SET alumni_sub_id=?, alumni_until=? WHERE id=?",
                              (str(p["data"]["id"]), a.get("renews_at") or a.get("ends_at"), int(uid)))
                elif ev in {"subscription_cancelled", "subscription_expired"}:
                    end = a.get("ends_at") or (current["alumni_until"] if current else None)
                    c.execute("UPDATE users SET alumni_sub_id=?, alumni_until=? WHERE id=?",
                              (str(p["data"]["id"]), end, int(uid)))
                elif ev == "subscription_paused" and (a.get("pause") or {}).get("mode") == "void":
                    c.execute("UPDATE users SET alumni_sub_id=?, alumni_until=? WHERE id=?",
                              (str(p["data"]["id"]), now(), int(uid)))
                else:
                    c.execute("UPDATE users SET alumni_sub_id=?, alumni_until=? WHERE id=?",
                              (str(p["data"]["id"]), a.get("renews_at") or a.get("ends_at") or (current["alumni_until"] if current else None), int(uid)))
            else:
                c.execute("UPDATE users SET sub_status=?, ends_at=?, sub_id=? WHERE id=?",
                          (a.get("status", "none"), a.get("ends_at"), str(p["data"]["id"]), int(uid)))
            c.commit()

    if ev == "subscription_payment_success" and uid:
        inv = str(p["data"]["id"])
        base = int(a.get("subtotal_usd") or a.get("subtotal") or 0)
        if is_alumni:
            with get_db() as c:
                cur = c.execute("SELECT alumni_until FROM users WHERE id=?", (int(uid),)).fetchone()
                t0 = parse_dt(cur["alumni_until"]) if cur and cur["alumni_until"] else datetime.now(timezone.utc)
                base_t = max(t0, datetime.now(timezone.utc))
                c.execute("UPDATE users SET alumni_until=? WHERE id=?",
                          ((base_t + timedelta(days=30)).isoformat(timespec="seconds"), int(uid)))
                c.commit()
        else:
            with get_db() as c:
                current = c.execute("SELECT id, referred_by, sub_status FROM users WHERE id=?", (int(uid),)).fetchone()
                if current and current["sub_status"] not in ("cancelled", "paused"):
                    c.execute("UPDATE users SET sub_status='active' WHERE id=?", (int(uid),))
                u = current
                if u and u["referred_by"]:
                    ref = c.execute("SELECT id FROM users WHERE ref_code=?", (u["referred_by"],)).fetchone()
                    n = c.execute("SELECT COUNT(*) FROM commissions WHERE referred_id=? AND status!='reversada'",
                                  (u["id"],)).fetchone()[0]
                    amt = min(int(REF_FIXED * 100), base * 80 // 100) if REF_FIXED > 0 else int(base * REF_PCT / 100)
                    if ref and ref["id"] != u["id"] and n < REF_MONTHS and amt > 0 and a.get("status") in (None, "paid"):
                        c.execute("INSERT OR IGNORE INTO commissions(referrer_id,referred_id,invoice_id,amount,currency,created) VALUES(?,?,?,?,?,?)",
                                  (ref["id"], u["id"], inv, amt, a.get("currency", "USD"), now()))
                c.commit()

    if ev == "subscription_payment_refunded":
        with get_db() as c:
            c.execute("UPDATE commissions SET status='reversada' WHERE invoice_id=?", (str(p["data"]["id"]),))
            c.commit()
    return {"ok": True}

if DEV:
    @app.get("/dev/activar")
    def dev_activate(request: Request):
        u = current_user(request)
        if u:
            with get_db() as c:
                c.execute("UPDATE users SET sub_status='active' WHERE id=?", (u["id"],)); c.commit()
        return RedirectResponse("/curso", 303)

    @app.get("/dev/alumni")
    def dev_alumni(request: Request):
        u = current_user(request)
        if u:
            t = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
            with get_db() as c:
                c.execute("UPDATE users SET alumni_until=? WHERE id=?", (t, u["id"])); c.commit()
        return RedirectResponse("/referidos", 303)

    @app.get("/dev/completar")
    def dev_complete(request: Request):
        u = current_user(request)
        if u:
            with get_db() as c:
                for m in CURSO:
                    for i in range(1, LESSONS_PER_MODULE + 1):
                        c.execute("INSERT OR REPLACE INTO progress(user_id,key,score,at) VALUES(?,?,?,?)",
                                  (u["id"], f"{m['n']}-{i}", 90, now()))
                c.commit()
        return RedirectResponse("/certificado/final", 303)


# ---------- curso ----------
@app.get("/curso")
def dashboard(request: Request):
    u, redir = gate(request)
    if redir: return redir
    done = done_keys(u["id"])
    adm = is_admin(u)
    mods = []
    for m in CURSO:
        n = m["n"]
        lessons = []
        for i in range(1, LESSONS_PER_MODULE + 1):
            has = lesson_data(n, i) is not None
            state = "done" if f"{n}-{i}" in done else ("open" if can_open(u, done, n, i) and has else
                    ("soon" if can_open(u, done, n, i) and not has else "locked"))
            title = m["lessons"][i - 1] if i <= len(m["lessons"]) else f"Clase {i}"
            lessons.append({"i": i, "title": title, "state": state})
        mods.append({**m, "open": adm or module_open(done, n), "done": module_done(done, n),
                     "count": sum(1 for x in lessons if x["state"] == "done"), "lessons": lessons})
    return render(request, "curso.html", mods=mods, n=LESSONS_PER_MODULE,
                  all_done=all(x["done"] for x in mods), admin=adm, has_final_cert=bool(u["course_completed_at"]))

@app.get("/leccion/{m}/{l}")
def lesson(request: Request, m: int, l: int):
    u, redir = gate(request)
    if redir: return redir
    data = lesson_data(m, l)
    if not data or not can_open(u, done_keys(u["id"]), m, l): return RedirectResponse("/curso", 303)
    mod = CURSO[m - 1]
    with get_db() as c:
        r = c.execute("SELECT step,sent,reach,done FROM lesson_pos WHERE user_id=? AND key=?", (u["id"], f"{m}-{l}")).fetchone()
    return render(request, "leccion.html", m=m, l=l, lesson=data, mod=mod, pos=dict(r) if r else None)

@app.post("/api/posicion/{m}/{l}")
async def save_position(request: Request, m: int, l: int):
    u = current_user(request)
    if not u or not is_active(u) or not lesson_data(m, l) or not can_open(u, done_keys(u["id"]), m, l):
        raise HTTPException(403)
    try:
        b = await request.json()
        step, sent, reach = (max(0, min(int(b.get(k, 0)), 60)) for k in ("step", "sent", "reach"))
    except Exception:
        raise HTTPException(400)
    with get_db() as c:
        c.execute("INSERT OR REPLACE INTO lesson_pos VALUES(?,?,?,?,?,?,?)",
                  (u["id"], f"{m}-{l}", step, sent, reach, 1 if b.get("done") else 0, now()))
        c.commit()
    return {"ok": True}

@app.get("/api/examen/{m}/{l}")
def exam(request: Request, m: int, l: int):
    u = current_user(request)
    data = lesson_data(m, l)
    if not u or not is_active(u) or not data or not can_open(u, done_keys(u["id"]), m, l):
        raise HTTPException(403)
    qs = random.sample(data["questions"], min(EXAM_SIZE, len(data["questions"])))
    request.session[f"exam-{m}-{l}"] = [q["id"] for q in qs]
    out = [{"id": q["id"], "q": q["q"], "options": random.sample(q["options"], len(q["options"]))} for q in qs]
    return {"questions": out, "pass_pct": int(PASS_RATIO * 100)}

@app.post("/api/examen/{m}/{l}")
async def grade(request: Request, m: int, l: int):
    u = current_user(request)
    data = lesson_data(m, l)
    ids = request.session.get(f"exam-{m}-{l}")
    if not u or not is_active(u) or not data or not ids or not can_open(u, done_keys(u["id"]), m, l):
        raise HTTPException(403)
    answers = (await request.json()).get("answers", {})
    bank = {q["id"]: q for q in data["questions"]}
    review, ok = [], 0
    for qid in ids:
        q = bank[qid]
        good = answers.get(qid) == q["answer"]
        ok += good
        review.append({"id": qid, "correct": good, "explanation": q.get("explanation", "")})
    pct = round(ok / len(ids) * 100)
    passed = pct >= PASS_RATIO * 100
    if passed:
        with get_db() as c:
            c.execute("INSERT OR REPLACE INTO progress(user_id,key,score,at) VALUES(?,?,?,?)", (u["id"], f"{m}-{l}", pct, now()))
            c.commit()
    request.session.pop(f"exam-{m}-{l}", None)
    return {"score": pct, "passed": passed, "review": review}


# ---------- programa de referidos ----------
@app.get("/referidos")
def referrals(request: Request):
    u, redir = gate(request)
    if redir: return redir
    eligible = ref_eligible(u)
    code = u["ref_code"]
    stats, link = None, ""
    wstate, wdeadline = ref_window_state(u)
    if code:
        with get_db() as c:
            reg = c.execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (code,)).fetchone()[0]
            act = c.execute("SELECT COUNT(*) FROM users WHERE referred_by=? AND sub_status IN ('active','on_trial')", (code,)).fetchone()[0]
            rows = c.execute("SELECT status, COALESCE(SUM(amount),0) s FROM commissions WHERE referrer_id=? GROUP BY status", (u["id"],)).fetchall()
            open_req = c.execute("SELECT id,amount,created_at,status FROM payout_requests WHERE user_id=? AND status='solicitado' ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
            last_req = c.execute("SELECT id,amount,status,processed_at,method_note FROM payout_requests WHERE user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
        sums = {r["status"]: r["s"] for r in rows}
        stats = {"reg": reg, "act": act, "pend": sums.get("pendiente", 0),
                 "paid": sums.get("pagada", 0), "req": sums.get("solicitado", 0)}
        link = f"{public_url(request)}/?ref={code}"
    return render(request, "referidos.html", eligible=eligible, code=code, stats=stats, link=link,
                  wstate=wstate, wdeadline=wdeadline, alumni_active=alumni_active(u),
                  alumni_until=u["alumni_until"], approved=len(done_keys(u["id"])),
                  total=len(CURSO) * LESSONS_PER_MODULE, alumni_variant_ok=bool(LS_ALUMNI_VARIANT),
                  ref_min=float(REF_MIN), open_req=open_req, last_req=last_req)

@app.post("/referidos/activar")
def activate_referral(request: Request):
    u, redir = gate(request)
    if redir: return redir
    if (is_admin(u) or course_complete(u)) and not u["ref_code"]:
        ensure_ref_code(u)
    return RedirectResponse("/referidos", 303)

@app.get("/referidos/herramientas")
def tools(request: Request):
    u, redir = gate(request)
    if redir: return redir
    if not ref_eligible(u) or not u["ref_code"]:
        return RedirectResponse("/referidos", 303)
    ensure_ref_code(u)
    images = [name for name, _p in ad_images()]
    return render(request, "herramientas.html", images=images, code=u["ref_code"],
                  link=f"{public_url(request)}/?ref={u['ref_code']}")

@app.get("/referidos/imagen/{name}.png")
def referral_image(request: Request, name: str):
    u = current_user(request)
    if not u or not ref_eligible(u) or not u["ref_code"]:
        raise HTTPException(403)
    if Image is None: raise HTTPException(500, "Pillow no instalado")
    base = ad_path(name)
    if not base: raise HTTPException(404)
    try:
        img = Image.open(base).convert("RGBA")
    except Exception:
        raise HTTPException(500)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    W, H = img.size
    banner_h = max(160, H // 6)
    draw.rectangle([0, H - banner_h, W, H], fill=(20, 30, 40, 215))
    draw.rectangle([0, H - banner_h, W, H - banner_h + 4], fill=(242, 193, 78, 255))
    def font(path, size):
        candidates = [
            str(FONTS / path),
            f"/usr/share/fonts/truetype/dejavu/{path}",
            f"/usr/share/fonts/dejavu/{path}",
        ]
        for c in candidates:
            try: return ImageFont.truetype(c, size)
            except Exception: pass
        try: return ImageFont.load_default(size=size)
        except Exception: return ImageFont.load_default()
    f_label = font("DejaVuSans.ttf", max(22, W // 40))
    f_code = font("DejaVuSans-Bold.ttf", max(60, W // 14))
    f_link = font("DejaVuSans.ttf", max(24, W // 36))
    code = u["ref_code"]
    link = f"{public_url(request)}/?ref={code}"
    pad = max(30, W // 30)
    y = H - banner_h + 18
    draw.text((pad, y), "ESTUDIANTE VERIFICADO", font=f_label, fill=(242, 193, 78, 255))
    draw.text((pad, y + 32), code, font=f_code, fill=(255, 255, 255, 255))
    draw.text((pad, y + 32 + f_code.size + 14), "Comparte tu enlace:", font=f_label, fill=(200, 206, 212, 255))
    draw.text((pad, y + 32 + f_code.size + 44), link, font=f_link, fill=(255, 255, 255, 255))
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


# ---------- certificados ----------
@app.get("/certificado/{scope}")
def certificate(request: Request, scope: str):
    u, redir = gate(request)
    if redir: return redir
    done = done_keys(u["id"])
    if scope == "final":
        ok = all(module_done(done, m["n"]) for m in CURSO); title = "Curso completo de Finanzas"
    elif scope.isdigit() and 1 <= int(scope) <= len(CURSO):
        ok = module_done(done, int(scope)); title = f"Modulo {scope}: {CURSO[int(scope)-1]['title']}"
    else: raise HTTPException(404)
    if not ok: return RedirectResponse("/curso", 303)
    with get_db() as c:
        r = c.execute("SELECT * FROM certs WHERE user_id=? AND scope=?", (u["id"], scope)).fetchone()
        if not r:
            code = secrets.token_hex(5).upper()
            c.execute("INSERT INTO certs VALUES(?,?,?,?,?)", (code, u["id"], scope, u["name"], now()))
            if scope == "final" and not u["course_completed_at"]:
                deadline = (datetime.now(timezone.utc) + timedelta(days=REF_WINDOW_DAYS)).isoformat(timespec="seconds")
                refcode = u["ref_code"] or make_ref_code(u["id"])
                c.execute("UPDATE users SET course_completed_at=?, ref_window_until=?, ref_code=? WHERE id=?",
                          (now(), deadline, refcode, u["id"]))
            c.commit()
            r = c.execute("SELECT * FROM certs WHERE code=?", (code,)).fetchone()
    return render(request, "certificado.html", cert=r, title=title, verify=f"{public_url(request)}/verificar/{r['code']}")


# ---------- panel de administracion ----------
@app.get("/admin/panel")
def admin_panel(request: Request):
    u = current_user(request)
    if not admin_only(u): return RedirectResponse("/curso", 303)
    with get_db() as c:
        users = c.execute("SELECT id,name,email,country,sub_status,ends_at,alumni_until,course_completed_at,ref_window_until,ref_code,referred_by,created,admin_suspended FROM users ORDER BY id DESC").fetchall()
        comms = c.execute("""SELECT cm.*, ru.name AS ref_name, rd.name AS referred_name
                             FROM commissions cm LEFT JOIN users ru ON ru.id=cm.referrer_id
                             LEFT JOIN users rd ON rd.id=cm.referred_id ORDER BY cm.created DESC""").fetchall()
        certs = c.execute("SELECT ce.*, us.name AS user_name FROM certs ce LEFT JOIN users us ON us.id=ce.user_id ORDER BY ce.issued DESC").fetchall()
        pays = c.execute("""SELECT pp.*, us.name AS user_name, us.email AS user_email
                            FROM pending_payments pp LEFT JOIN users us ON us.id=pp.user_id
                            ORDER BY pp.created_at DESC""").fetchall()
        retiros = c.execute("""SELECT pr.*, us.name AS user_name, us.email AS user_email, us.ref_code
                               FROM payout_requests pr LEFT JOIN users us ON us.id=pr.user_id
                               ORDER BY pr.created_at DESC""").fetchall()
        stats = {
            "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "active": c.execute("SELECT COUNT(*) FROM users WHERE sub_status IN ('active','on_trial') AND admin_suspended=0").fetchone()[0],
            "alumni": c.execute("SELECT COUNT(*) FROM users WHERE alumni_until IS NOT NULL").fetchone()[0],
            "graduated": c.execute("SELECT COUNT(*) FROM users WHERE course_completed_at IS NOT NULL").fetchone()[0],
            "pend": c.execute("SELECT COALESCE(SUM(amount),0) FROM commissions WHERE status='pendiente'").fetchone()[0],
            "paid": c.execute("SELECT COALESCE(SUM(amount),0) FROM commissions WHERE status='pagada'").fetchone()[0],
            "pay_pend": c.execute("SELECT COUNT(*) FROM pending_payments WHERE status='pendiente'").fetchone()[0],
            "ret_pend": c.execute("SELECT COUNT(*) FROM payout_requests WHERE status='solicitado'").fetchone()[0],
        }
    return render(request, "admin_panel.html", users=users, comms=comms, certs=certs, pays=pays, retiros=retiros, stats=stats)

@app.post("/admin/comision/{cid}/pagar")
def admin_pay_commission(request: Request, cid: int):
    u = current_user(request)
    if not admin_only(u): raise HTTPException(403)
    with get_db() as c:
        c.execute("UPDATE commissions SET status='pagada' WHERE id=? AND status='pendiente'", (cid,))
        c.commit()
    return RedirectResponse("/admin/panel#comisiones", 303)

@app.post("/admin/usuario/{uid}/suspender")
def admin_toggle_user_suspension(request: Request, uid: int):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    if admin["id"] == uid: raise HTTPException(400, "No puedes suspender tu propia cuenta.")
    with get_db() as c:
        row = c.execute("SELECT admin_suspended FROM users WHERE id=?", (uid,)).fetchone()
        if not row: raise HTTPException(404, "Usuario no encontrado.")
        c.execute("UPDATE users SET admin_suspended=? WHERE id=?", (0 if row["admin_suspended"] else 1, uid))
    return RedirectResponse("/admin/panel#usuarios", 303)

@app.post("/admin/pago/{pid}/aprobar")
def admin_approve_payment(request: Request, pid: int):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    with get_db() as c:
        row = c.execute("SELECT * FROM pending_payments WHERE id=?", (pid,)).fetchone()
        if not row: raise HTTPException(404, "Pago no encontrado.")
        if row["status"] != "pendiente":
            return RedirectResponse("/admin/panel#pagos", 303)
        c.execute("UPDATE pending_payments SET status='aprobada', reviewed_at=?, reviewed_by=? WHERE id=?",
                  (now(), admin["email"], pid))
        c.commit()
    grant_access(row["user_id"], row["amount"] / 100, row["kind"],
                 invoice_id=f"BIN-{row['reference']}" if row["kind"] == "subscription" else None)
    return RedirectResponse("/admin/panel#pagos", 303)

@app.post("/admin/pago/{pid}/rechazar")
def admin_reject_payment(request: Request, pid: int):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    with get_db() as c:
        row = c.execute("SELECT * FROM pending_payments WHERE id=?", (pid,)).fetchone()
        if not row: raise HTTPException(404, "Pago no encontrado.")
        if row["status"] == "pendiente":
            c.execute("UPDATE pending_payments SET status='rechazada', reviewed_at=?, reviewed_by=? WHERE id=?",
                      (now(), admin["email"], pid))
            c.commit()
    return RedirectResponse("/admin/panel#pagos", 303)


# ---------- anuncios publicitarios ----------
@app.get("/admin/anuncios")
def admin_ads(request: Request):
    admin = current_user(request)
    if not is_admin(admin): return RedirectResponse("/login", 303)
    imgs = ad_images()
    rows = []
    for name, path in imgs:
        rows.append({"name": name, "editable": path.parent == AD_USER})
    return render(request, "admin_anuncios.html", images=rows, csrf=cms_csrf(request))

@app.post("/admin/anuncios/subir")
async def admin_ads_upload(request: Request, csrf: str = Form(...), image: UploadFile = File(...),
                           label: str = Form("")):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    if Image is None: raise HTTPException(503, "Pillow no disponible")
    raw = await image.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "La imagen supera el limite de 8 MB.")
    try:
        source = Image.open(io.BytesIO(raw))
        if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > 20_000_000:
            raise ValueError
        source.load()
        img = source.convert("RGBA")
    except Exception:
        raise HTTPException(400, "Archivo no valido. Usa JPG, PNG o WEBP.")
    label = re.sub(r"[^a-zA-Z0-9_]", "", (label or "").strip().lower())[:24]
    name = (label or ("ad_" + secrets.token_hex(4)))
    target = AD_USER / f"{name}.png"
    img.save(target, format="PNG", optimize=True)
    return RedirectResponse("/admin/anuncios?subido=1", 303)

@app.post("/admin/anuncios/{name}/borrar")
def admin_ads_delete(request: Request, name: str, csrf: str = Form(...)):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    if not name.replace("_", "").isalnum():
        raise HTTPException(400, "Nombre no valido.")
    target = AD_USER / f"{name}.png"
    if target.exists():
        target.unlink()
    return RedirectResponse("/admin/anuncios?borrado=1", 303)


# ---------- retiros de comisiones ----------
@app.post("/referidos/retirar")
def referral_withdraw(request: Request):
    u, redir = gate(request)
    if redir: return redir
    if not ref_eligible(u) or not u["ref_code"]:
        raise HTTPException(403, "El programa de referidos no esta disponible para tu cuenta.")
    min_cents = int(round(float(REF_MIN) * 100))
    with get_db() as c:
        pend = c.execute("SELECT COALESCE(SUM(amount),0) FROM commissions WHERE referrer_id=? AND status='pendiente'",
                         (u["id"],)).fetchone()[0]
        open_req = c.execute("SELECT 1 FROM payout_requests WHERE user_id=? AND status='solicitado'", (u["id"],)).fetchone()
        if open_req:
            raise HTTPException(409, "Ya tienes una solicitud de retiro en revision.")
        if pend < min_cents:
            raise HTTPException(406, f"Necesitas al menos {REF_MIN} USD para retirar. Saldo pendiente: {pend/100:.2f} USD.")
        c.execute("INSERT INTO payout_requests(user_id,amount,currency,status,created_at) VALUES(?,?,?,?,?)",
                  (u["id"], pend, "USD", "solicitado", now()))
        c.execute("UPDATE commissions SET status='solicitado' WHERE referrer_id=? AND status='pendiente'", (u["id"],))
        c.commit()
    return RedirectResponse("/referidos?retiro=1", 303)

@app.post("/admin/retiro/{rid}/aprobar")
def admin_approve_payout(request: Request, rid: int, method_note: str = Form("")):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    with get_db() as c:
        row = c.execute("SELECT * FROM payout_requests WHERE id=?", (rid,)).fetchone()
        if not row: raise HTTPException(404, "Solicitud no encontrada.")
        if row["status"] != "solicitado":
            return RedirectResponse("/admin/panel#retiros", 303)
        c.execute("UPDATE payout_requests SET status='procesado', method_note=?, processed_at=?, processed_by=? WHERE id=?",
                  (method_note.strip()[:200] or "Procesado", now(), admin["email"], rid))
        c.execute("UPDATE commissions SET status='pagada' WHERE referrer_id=? AND status='solicitado'", (row["user_id"],))
        c.commit()
    return RedirectResponse("/admin/panel#retiros", 303)

@app.post("/admin/retiro/{rid}/rechazar")
def admin_reject_payout(request: Request, rid: int):
    admin = current_user(request)
    if not is_admin(admin): raise HTTPException(403)
    with get_db() as c:
        row = c.execute("SELECT * FROM payout_requests WHERE id=?", (rid,)).fetchone()
        if not row: raise HTTPException(404, "Solicitud no encontrada.")
        if row["status"] == "solicitado":
            c.execute("UPDATE payout_requests SET status='rechazado', processed_at=?, processed_by=? WHERE id=?",
                      (now(), admin["email"], rid))
            c.execute("UPDATE commissions SET status='pendiente' WHERE referrer_id=? AND status='solicitado'", (row["user_id"],))
            c.commit()
    return RedirectResponse("/admin/panel#retiros", 303)


# ---------- CMS / editor visual ----------
def cms_csrf(request):
    token = request.session.get("cms_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["cms_csrf"] = token
    return token

def check_cms_csrf(request, token):
    expected = request.session.get("cms_csrf", "")
    if not expected or not token or not hmac.compare_digest(expected, token):
        raise HTTPException(403, "Formulario vencido. Recarga la pagina.")

@app.get("/admin/editor")
def cms_editor(request: Request):
    u = current_user(request)
    if not is_editor(u): return RedirectResponse("/login", 303)
    draft = site_content(False)
    with get_db() as c:
        editors = c.execute("SELECT email,created_at FROM site_editors ORDER BY email").fetchall() if is_admin(u) else []
    return render(request, "admin_editor.html", draft=draft, csrf=cms_csrf(request), editors=editors,
                  can_manage_editors=is_admin(u), published=site_content(True))

@app.post("/admin/editor/guardar")
def cms_save(request: Request, csrf: str = Form(...), hero_title: str = Form(...),
             hero_subtitle: str = Form(...), hero_cta: str = Form(...), announcement: str = Form(""),
             about_title: str = Form(...), about_text: str = Form(...), image_url: str = Form(""),
             theme_accent: str = Form("#c69b45"), sections_json: str = Form("[]")):
    u = current_user(request)
    if not is_editor(u): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    image_url = image_url.strip()
    if image_url and not (image_url.startswith("https://") or image_url.startswith("/static/") or image_url.startswith("/media/")):
        raise HTTPException(400, "La imagen debe usar HTTPS o una ruta /static/ o /media/ local.")
    try:
        if len(sections_json) > 20000: raise ValueError
        raw_sections = json.loads(sections_json or "[]")
        if not isinstance(raw_sections, list) or len(raw_sections) > 8:
            raise ValueError
        custom_sections = []
        for sec in raw_sections:
            if not isinstance(sec, dict): raise ValueError
            sec_image = str(sec.get("image_url", "")).strip()
            sec_button_url = str(sec.get("button_url", "")).strip()
            if sec_image and not (sec_image.startswith("https://") or sec_image.startswith("/static/") or sec_image.startswith("/media/")): raise ValueError
            if sec_button_url and not (sec_button_url.startswith("https://") or (sec_button_url.startswith("/") and not sec_button_url.startswith("//") and "\\" not in sec_button_url)): raise ValueError
            custom_sections.append({
                "title": str(sec.get("title", "")).strip()[:120],
                "text": str(sec.get("text", "")).strip()[:1200],
                "image_url": sec_image[:500],
                "button_text": str(sec.get("button_text", "")).strip()[:60],
                "button_url": sec_button_url[:500]
            })
        if any(not x["title"] or not x["text"] for x in custom_sections): raise ValueError
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, "Las secciones nuevas no tienen un formato valido.")
    if not re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", theme_accent):
        theme_accent = "#c69b45"
    draft = {"hero_title": hero_title.strip()[:180], "hero_subtitle": hero_subtitle.strip()[:400],
             "hero_cta": hero_cta.strip()[:60], "announcement": announcement.strip()[:220],
             "about_title": about_title.strip()[:180], "about_text": about_text.strip()[:700],
             "image_url": image_url[:500], "theme_accent": theme_accent,
             "custom_sections": custom_sections}
    if not draft["hero_title"] or not draft["about_title"]: raise HTTPException(400, "Completa los titulos obligatorios.")
    raw = json.dumps(draft, ensure_ascii=False)
    with get_db() as c:
        c.execute("INSERT INTO site_content(id,draft_json,published_json,updated_at) VALUES(1,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET draft_json=excluded.draft_json,updated_at=excluded.updated_at",
                  (raw, json.dumps(DEFAULT_SITE_CONTENT, ensure_ascii=False), now()))
    return RedirectResponse("/admin/editor?guardado=1", 303)

@app.post("/admin/editor/subir-imagen")
async def cms_upload_image(request: Request, csrf: str = Form(...), image: UploadFile = File(...)):
    u = current_user(request)
    if not is_editor(u): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    raw = await image.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(413, "La imagen supera el limite de 5 MB.")
    if Image is None: raise HTTPException(503, "El procesador de imagenes no esta disponible.")
    try:
        source = Image.open(io.BytesIO(raw))
        if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > 20_000_000:
            raise ValueError
        source.load()
        cleaned = source.convert("RGB")
        filename = secrets.token_hex(16) + ".webp"
        cleaned.save(MEDIA_DIR / filename, format="WEBP", quality=86, method=6)
    except Exception:
        raise HTTPException(400, "Archivo de imagen no valido. Usa JPG, PNG o WEBP.")
    draft = site_content(False)
    draft["image_url"] = f"/media/{filename}"
    raw_draft = json.dumps(draft, ensure_ascii=False)
    with get_db() as c:
        c.execute("INSERT INTO site_content(id,draft_json,published_json,updated_at) VALUES(1,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET draft_json=excluded.draft_json,updated_at=excluded.updated_at",
                  (raw_draft, json.dumps(DEFAULT_SITE_CONTENT, ensure_ascii=False), now()))
    return RedirectResponse("/admin/editor?imagen=1", 303)

@app.post("/admin/editor/publicar")
def cms_publish(request: Request, csrf: str = Form(...)):
    u = current_user(request)
    if not is_editor(u): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    with get_db() as c:
        row = c.execute("SELECT draft_json FROM site_content WHERE id=1").fetchone()
        if not row: raise HTTPException(400, "Primero guarda un borrador.")
        c.execute("UPDATE site_content SET published_json=?,updated_at=? WHERE id=1", (row["draft_json"], now()))
    return RedirectResponse("/admin/editor?publicado=1", 303)

@app.post("/admin/editores/agregar")
def cms_add_editor(request: Request, csrf: str = Form(...), email: str = Form(...)):
    u = current_user(request)
    if not is_admin(u): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    email = email.strip().lower()
    if "@" not in email or len(email) > 254: raise HTTPException(400, "Correo no valido.")
    with get_db() as c:
        if not c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise HTTPException(400, "La persona debe registrarse primero como usuario.")
        c.execute("INSERT OR IGNORE INTO site_editors(email,created_at,created_by) VALUES(?,?,?)",
                  (email, now(), u["email"]))
    return RedirectResponse("/admin/editor#editores", 303)

@app.post("/admin/editores/quitar")
def cms_remove_editor(request: Request, csrf: str = Form(...), email: str = Form(...)):
    u = current_user(request)
    if not is_admin(u): raise HTTPException(403)
    check_cms_csrf(request, csrf)
    email = email.strip().lower()
    if email not in ADMINS:
        with get_db() as c: c.execute("DELETE FROM site_editors WHERE email=?", (email,))
    return RedirectResponse("/admin/editor#editores", 303)
