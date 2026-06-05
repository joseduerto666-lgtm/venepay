import sqlite3
import uuid
import time
import logging
from datetime import datetime
from config import DB_PATH


logger = logging.getLogger('venepay.database')


def get_conn():
    """Return a SQLite connection with a longer timeout and thread support."""
    # timeout sets the busy timeout; check_same_thread=False allows multithreaded access
    return sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)

def init_db():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transacciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cedula TEXT NOT NULL,
            telefono_destino TEXT NOT NULL,
            banco_nombre TEXT,
            monto_usd REAL,
            monto_ves REAL,
            tasa_bcv REAL,
            usuario TEXT,
            referencia TEXT UNIQUE,
            fecha TEXT,
            estatus TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS fondos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monto_ves REAL NOT NULL,
            fecha TEXT,
            descripcion TEXT
        )
    ''')
    # Create admin table without dropping existing data
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS admin (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            balance REAL DEFAULT 0,
            telefono TEXT,
            email TEXT
        )
    ''')

    # Add missing columns if they are not present
    cursor.execute("PRAGMA table_info(admin)")
    admin_columns = [col[1] for col in cursor.fetchall()]
    if 'balance' not in admin_columns:
        cursor.execute("ALTER TABLE admin ADD COLUMN balance REAL DEFAULT 0")
    if 'telefono' not in admin_columns:
        cursor.execute("ALTER TABLE admin ADD COLUMN telefono TEXT")
    if 'email' not in admin_columns:
        cursor.execute("ALTER TABLE admin ADD COLUMN email TEXT")

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            balance REAL DEFAULT 0,
            fecha_registro TEXT
        )
    ''')
    # Ensure users have payment fields
    cursor.execute("PRAGMA table_info(usuarios)")
    user_columns = [col[1] for col in cursor.fetchall()]
    if 'cedula' not in user_columns:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN cedula TEXT")
    if 'telefono_pago' not in user_columns:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN telefono_pago TEXT")
    if 'banco_codigo' not in user_columns:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN banco_codigo TEXT")
    if 'blocked' not in user_columns:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN blocked INTEGER DEFAULT 0")
    # Insert default admin if not exists
    cursor.execute("INSERT OR IGNORE INTO admin (id, username, password, balance, telefono, email) VALUES (1, 'admin', 'admin123', 0, '+584241234567', 'admin@venepay.com')")
    # Update to ensure latest values
    cursor.execute("UPDATE admin SET password = 'admin123', telefono = '+584241234567', email = 'admin@venepay.com' WHERE username = 'admin'")
    
    conn.commit()
    conn.close()

def registrar_pago(datos):
    conn = get_conn()
    cursor = conn.cursor()
    # Accept optional 'usuario' field; default to None
    usuario = datos.get('usuario') if isinstance(datos, dict) else None
    query = '''
        INSERT INTO transacciones (cedula, telefono_destino, banco_nombre, monto_usd, monto_ves, tasa_bcv, referencia, fecha, estatus, usuario)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    '''

    referencia_base = datos.get('referencia')
    referencia = referencia_base
    max_attempts = 5
    attempt = 0
    while attempt < max_attempts:
        try:
            cursor.execute(query, (
                datos['cedula'], datos['destino'], datos['banco'],
                datos.get('monto_usd', 0), datos.get('monto_ves', 0), datos.get('tasa', 0),
                referencia, datos['fecha'], 'APROBADO', usuario
            ))
            conn.commit()
            break
        except sqlite3.IntegrityError as e:
            # If unique constraint on referencia, try a new referencia variant
            if 'UNIQUE constraint failed: transacciones.referencia' in str(e):
                attempt += 1
                # append a short uuid fragment and log the collision
                new_ref = f"{referencia_base}-{uuid.uuid4().hex[:6]}"
                logger.warning("Referencia collision: %s -> %s (attempt %d)", referencia_base, new_ref, attempt)
                referencia = new_ref
                continue
            else:
                conn.close()
                raise
        except sqlite3.OperationalError as e:
            # handle 'database is locked'
            if 'database is locked' in str(e).lower():
                attempt += 1
                logger.warning('Database locked on insert, retrying (attempt %d)', attempt)
                time.sleep(0.2 * attempt)
                continue
            else:
                conn.close()
                raise
    else:
        conn.close()
        raise sqlite3.IntegrityError(f"Could not insert transaccion after {max_attempts} attempts due to duplicate referencia")

    conn.close()
    # Return the final referencia used
    return referencia

def get_total_fondos():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT SUM(monto_ves) FROM fondos")
    total = cursor.fetchone()[0] or 0
    conn.close()
    return total

def agregar_fondos(monto_ves, descripcion):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO fondos (monto_ves, fecha, descripcion) VALUES (?, ?, ?)",
                   (monto_ves, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), descripcion))
    conn.commit()
    conn.close()

def reducir_fondos(monto_ves):
    total = get_total_fondos()
    if total >= monto_ves:
        # Simplemente agregamos una entrada negativa para reducir
        agregar_fondos(-monto_ves, "Pago realizado")
        return True
    return False

def verificar_admin(username, password):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE username = ? AND password = ?", (username, password))
    user = cursor.fetchone()
    conn.close()
    return user is not None

def registrar_usuario(username, password, email, cedula=None, telefono=None):
    conn = get_conn()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO usuarios (username, password, email, balance, fecha_registro, cedula, telefono_pago) VALUES (?, ?, ?, 0, ?, ?, ?)",
            (username, password, email, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), cedula, telefono),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()

def get_user_balance(username):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM usuarios WHERE username = ?", (username,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else 0


def guardar_datos_pago_usuario(username, cedula, telefono, banco_codigo):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET cedula = ?, telefono_pago = ?, banco_codigo = ? WHERE username = ?",
                   (cedula, telefono, banco_codigo, username))
    conn.commit()
    affected = cursor.rowcount
    conn.close()
    return affected > 0


def get_datos_pago_usuario(username):
    conn = get_conn()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT cedula, telefono_pago, banco_codigo, email FROM usuarios WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_all_usuarios():
    conn = get_conn()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT username, email, balance, fecha_registro, cedula, telefono_pago, banco_codigo, COALESCE(blocked, 0) AS blocked FROM usuarios WHERE username != 'admin' ORDER BY username")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_usuario_por_username(username):
    conn = get_conn()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT username, email, balance, fecha_registro, cedula, telefono_pago, banco_codigo, COALESCE(blocked, 0) AS blocked FROM usuarios WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def set_usuario_blocked(username, blocked):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET blocked = ? WHERE username = ?", (1 if blocked else 0, username))
    conn.commit()
    affected = cursor.rowcount
    conn.close()
    return affected > 0

def is_user_blocked(username):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT blocked FROM usuarios WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return bool(row[0]) if row else False

def get_total_balance_usuarios():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT SUM(balance) FROM usuarios")
    total = cursor.fetchone()[0] or 0
    conn.close()
    return total

def get_total_usuarios():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM usuarios")
    total = cursor.fetchone()[0] or 0
    conn.close()
    return total

def agregar_fondos_usuario(email, monto_ves):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET balance = balance + ? WHERE email = ?", (monto_ves, email))
    conn.commit()
    affected = cursor.rowcount
    conn.close()
    return affected > 0

def transferir_dinero(remitente_username, destinatario_email, monto):
    conn = get_conn()
    cursor = conn.cursor()
    
    # Verificar balance del remitente
    cursor.execute("SELECT balance FROM usuarios WHERE username = ?", (remitente_username,))
    remitente_balance = cursor.fetchone()
    if not remitente_balance or remitente_balance[0] < monto:
        conn.close()
        return False, "Fondos insuficientes"
    
    # Verificar que el destinatario existe
    cursor.execute("SELECT username FROM usuarios WHERE email = ?", (destinatario_email,))
    destinatario = cursor.fetchone()
    if not destinatario:
        conn.close()
        return False, "Correo electrónico no registrado"
    
    # Realizar la transferencia
    cursor.execute("UPDATE usuarios SET balance = balance - ? WHERE username = ?", (monto, remitente_username))
    cursor.execute("UPDATE usuarios SET balance = balance + ? WHERE email = ?", (monto, destinatario_email))
    conn.commit()

    # Registrar la transacción usando registrar_pago para evitar colisiones en referencia
    referencia_base = f"TRANSFER-{remitente_username}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    datos_transaccion = {
        'cedula': remitente_username,
        'destino': destinatario_email,
        'banco': 'Transferencia',
        'monto_usd': 0,
        'monto_ves': monto,
        'tasa': 0,
        'referencia': referencia_base,
        'fecha': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        'usuario': remitente_username,
    }
    try:
        final_ref = registrar_pago(datos_transaccion)
    except Exception as e:
        # registrar_pago falló; log and return error while balances are already ajustados
        logger.exception('Error registrando transaccion de transferencia: %s', e)
        conn.close()
        return False, f"Transferencia realizada pero fallo al registrar transacción: {e}"

    conn.close()
    return True, f"Transferencia exitosa a {destinatario[0]} (Ref: {final_ref})"

def verificar_email_existente(email):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE email = ?", (email,))
    user = cursor.fetchone()
    conn.close()
    return user is not None

def get_usuario_por_email(email):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT username, email, balance FROM usuarios WHERE email = ?", (email,))
    user = cursor.fetchone()
    conn.close()
    return user

def get_email_por_username(username):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT email FROM usuarios WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None

def get_usuario_por_telefono(telefono):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT username, email, balance FROM usuarios WHERE telefono_pago = ?", (telefono,))
    user = cursor.fetchone()
    conn.close()
    return user

def get_usuario_por_email(email):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT username, email, balance FROM usuarios WHERE email = ?", (email,))
    user = cursor.fetchone()
    conn.close()
    return user

def verificar_username_existente(username):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE username = ?", (username,))
    user = cursor.fetchone()
    conn.close()
    return user is not None

def verificar_usuario(username, password):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE username = ? AND password = ? AND (blocked IS NULL OR blocked = 0)", (username, password))
    user = cursor.fetchone()
    conn.close()
    return user

def get_admin_balance():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM admin WHERE username = 'admin'")
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else 0

def agregar_fondos_admin(monto_ves):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE admin SET balance = balance + ? WHERE username = 'admin'", (monto_ves,))
    conn.commit()
    conn.close()

    # Registrar también en tabla fondos para que el total_fondos refleje lo agregado
    agregar_fondos(monto_ves, 'Recarga admin')


def reducir_fondos_admin(monto_ves):
    balance = get_admin_balance()
    if balance >= monto_ves:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("UPDATE admin SET balance = balance - ? WHERE username = 'admin'", (monto_ves,))
        conn.commit()
        conn.close()
        return True
    return False

def get_admin_data():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT telefono, email FROM admin WHERE username = 'admin'")
    result = cursor.fetchone()
    conn.close()
    return result if result else (None, None)

def cambiar_contraseña_admin(nueva_password, telefono, email):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT telefono, email FROM admin WHERE username = 'admin'")
    data = cursor.fetchone()
    if data and data[0] == telefono and data[1] == email:
        cursor.execute("UPDATE admin SET password = ? WHERE username = 'admin'", (nueva_password,))
        conn.commit()
        conn.close()
        return True
    conn.close()
    return False