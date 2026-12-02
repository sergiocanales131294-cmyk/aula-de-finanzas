"""
Wrapper de base de datos para Aula de Finanzas.

USO (en app/main.py):
    from app.db import get_db
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1")
        row = cur.fetchone()

Funciona en:
- LOCAL: SQLite en archivo (DB_PATH, por defecto "aula.db" o /data/aula.db en Docker)
- FLY.IO / RENDER / CUALQUIER NUBE: SQLite en volumen persistente

No requiere Turso. El SQLite de siempre, pero el path es /data/aula.db que
es donde Fly.io monta el volumen persistente de 1GB.

Compatibilidad total con sqlite3 estándar: row_factory, executescript, etc.
"""
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.getenv("DB_PATH", "/data/aula.db")


def _ensure_dir():
    """Asegura que el directorio del archivo SQLite exista."""
    d = os.path.dirname(DB_PATH)
    if d:
        os.makedirs(d, exist_ok=True)


@contextmanager
def get_db():
    """
    Context manager que devuelve una conexión SQLite.

    El contexto cierra la conexión automáticamente al salir (con commit si
    no hubo excepción). Compatible con el patrón `with closing(db()) as c:`
    que ya usa main.py: ahí `db()` devuelve la conexión y se cierra con
    closing(). Aquí reemplazamos `closing(db())` por `get_db()`.

    Ejemplo:
        with get_db() as c:
            c.execute("UPDATE users SET ...", (...))
            c.commit()  # opcional: get_db() hace commit automático
    """
    _ensure_dir()
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # WAL mode para mejor concurrencia (multi-worker safe en Fly.io)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.OperationalError:
        pass
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(schema_sql_path="app/schema.sql"):
    """
    Crea las tablas si no existen (idempotente).
    Llamar al arranque de la app (en lifespan) para crear todo automáticamente.
    """
    if not os.path.exists(schema_sql_path):
        # Buscar relativo al archivo actual
        here = os.path.dirname(os.path.abspath(__file__))
        schema_sql_path = os.path.join(here, "schema.sql")
    with get_db() as conn:
        with open(schema_sql_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()


if __name__ == "__main__":
    # Test rápido: python -m app.db
    with get_db() as c:
        cur = c.execute("SELECT 1 AS test")
        print("OK ->", cur.fetchone()["test"], "DB:", DB_PATH)
