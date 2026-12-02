-- Schema de la base de datos SQLite para Aula de Finanzas.
-- Idempotente: usa CREATE TABLE IF NOT EXISTS y ALTER TABLE ADD COLUMN protegido.
-- Ejecutado automáticamente al arrancar la app (ver app/main.py lifespan).

-- Usuarios
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    pw TEXT NOT NULL,
    name TEXT NOT NULL,
    country TEXT,
    accepted_terms_at TEXT,
    created TEXT,
    sub_status TEXT DEFAULT 'none',
    ends_at TEXT,
    sub_id TEXT,
    alumni_sub_id TEXT,
    -- Columnas del programa de referidos (agregadas en v9)
    ref_code TEXT,
    referred_by TEXT,
    course_completed_at TEXT,
    alumni_until TEXT,
    ref_window_until TEXT,
    admin_suspended INTEGER NOT NULL DEFAULT 0
);

-- Progreso de exámenes
CREATE TABLE IF NOT EXISTS progress (
    user_id INTEGER,
    key TEXT,
    score INTEGER,
    at TEXT,
    PRIMARY KEY(user_id, key)
);

-- Posición dentro de cada lección (avatar, paso actual, etc.)
CREATE TABLE IF NOT EXISTS lesson_pos (
    user_id INTEGER,
    key TEXT,
    step INTEGER,
    sent INTEGER,
    reach INTEGER,
    done INTEGER,
    at TEXT,
    PRIMARY KEY(user_id, key)
);

-- Certificados verificables
CREATE TABLE IF NOT EXISTS certs (
    code TEXT PRIMARY KEY,
    user_id INTEGER,
    scope TEXT,
    name TEXT,
    issued TEXT,
    UNIQUE(user_id, scope)
);

-- Comisiones del programa de referidos
CREATE TABLE IF NOT EXISTS commissions (
    id INTEGER PRIMARY KEY,
    referrer_id INTEGER,
    referred_id INTEGER,
    invoice_id TEXT UNIQUE,
    amount INTEGER,
    currency TEXT,
    status TEXT DEFAULT 'pendiente',
    created TEXT
);

-- Indices útiles
CREATE UNIQUE INDEX IF NOT EXISTS ux_ref ON users(ref_code);
CREATE INDEX IF NOT EXISTS idx_users_referred_by ON users(referred_by);
CREATE INDEX IF NOT EXISTS idx_progress_user ON progress(user_id);
CREATE INDEX IF NOT EXISTS idx_lesson_pos_user ON lesson_pos(user_id);
CREATE INDEX IF NOT EXISTS idx_certs_user ON certs(user_id);
CREATE INDEX IF NOT EXISTS idx_comms_referrer ON commissions(referrer_id);
CREATE INDEX IF NOT EXISTS idx_comms_referred ON commissions(referred_id);
CREATE INDEX IF NOT EXISTS idx_comms_status ON commissions(status);

-- CMS visual: borradores y versión publicada de la landing
CREATE TABLE IF NOT EXISTS site_content (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  draft_json TEXT NOT NULL,
  published_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS site_editors (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  created_by TEXT
);

-- Control de intentos de autenticación (ventana móvil por IP hasheada).
CREATE TABLE IF NOT EXISTS auth_attempts (
    id INTEGER PRIMARY KEY,
    ip_hash TEXT NOT NULL,
    attempted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_attempts_ip_time ON auth_attempts(ip_hash, attempted_at);

-- Idempotencia para pagos/refunds recibidos por webhook.
CREATE TABLE IF NOT EXISTS processed_events (
    event_key TEXT PRIMARY KEY,
    processed_at TEXT NOT NULL
);

-- Pagos manuales y cripto (PayPal capturado y Binance USDT).
-- PayPal queda registrado aquí tras la captura servidor-a-servidor;
-- Binance USDT nace como 'pendiente' y el admin la aprueba tras verificar el TXID.
CREATE TABLE IF NOT EXISTS pending_payments (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    method TEXT NOT NULL,                       -- 'paypal' | 'binance'
    kind TEXT NOT NULL DEFAULT 'subscription',  -- 'subscription' | 'alumni'
    amount INTEGER NOT NULL,                    -- en centavos (2900 = 29.00 USD)
    currency TEXT NOT NULL DEFAULT 'USD',
    reference TEXT UNIQUE,                      -- id interno (BIN-xxxx / PP-xxxx)
    external_id TEXT,                           -- orderID de PayPal o TXID de Binance
    status TEXT NOT NULL DEFAULT 'pendiente',   -- pendiente | aprobada | rechazada
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    reviewed_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_pp_user ON pending_payments(user_id);
CREATE INDEX IF NOT EXISTS idx_pp_status ON pending_payments(status);
CREATE INDEX IF NOT EXISTS idx_pp_method ON pending_payments(method);

-- Solicitudes de retiro de comisiones del programa de referidos.
-- El referidor solicita el pago cuando su saldo pendiente >= REFERRAL_MIN_PAYOUT.
-- Las comisiones incluidas pasan a status='solicitado'; al aprobar, a 'pagada'.
CREATE TABLE IF NOT EXISTS payout_requests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,                    -- en centavos, suma al momento de solicitar
    currency TEXT NOT NULL DEFAULT 'USD',
    status TEXT NOT NULL DEFAULT 'solicitado',  -- solicitado | procesado | rechazado
    method_note TEXT,                           -- cómo pagó el admin (p.ej. "PayPal a x@y")
    created_at TEXT NOT NULL,
    processed_at TEXT,
    processed_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_pr_user ON payout_requests(user_id);
CREATE INDEX IF NOT EXISTS idx_pr_status ON payout_requests(status);
