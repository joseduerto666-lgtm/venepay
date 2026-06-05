import sqlite3
import os
from datetime import datetime

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pagos_vzla.db')
print('Using DB:', DB)
conn = sqlite3.connect(DB)
cur = conn.cursor()

# Check columns
cur.execute("PRAGMA table_info(transacciones)")
cols = [r[1] for r in cur.fetchall()]
print('Existing columns:', cols)
if 'usuario' not in cols:
    print("Adding 'usuario' column...")
    cur.execute("ALTER TABLE transacciones ADD COLUMN usuario TEXT")
    conn.commit()
    cur.execute("PRAGMA table_info(transacciones)")
    cols = [r[1] for r in cur.fetchall()]
    print('Columns after alter:', cols)
else:
    print("'usuario' column already present")

# Count null usuario
cur.execute("SELECT COUNT(*) FROM transacciones WHERE usuario IS NULL OR usuario = ''")
null_before = cur.fetchone()[0]
print('Null usuario before population:', null_before)

# Try to populate usuario by matching telefono_destino to usuarios.email
print('Populating usuario from usuarios.email where possible...')
cur.execute("UPDATE transacciones SET usuario = (SELECT username FROM usuarios WHERE usuarios.email = transacciones.telefono_destino) WHERE (usuario IS NULL OR usuario = '') AND EXISTS(SELECT 1 FROM usuarios WHERE usuarios.email = transacciones.telefono_destino)")
conn.commit()

cur.execute("SELECT COUNT(*) FROM transacciones WHERE usuario IS NULL OR usuario = ''")
null_after = cur.fetchone()[0]
print('Null usuario after population:', null_after)

# Show sample updated rows
cur.execute("SELECT id, cedula, telefono_destino, usuario FROM transacciones ORDER BY id DESC LIMIT 20")
rows = cur.fetchall()
for r in rows:
    print(r)

conn.close()
print('Migration completed at', datetime.now().isoformat())

# Assign admin to remaining ADMIN transactions
conn = sqlite3.connect(DB)
cur = conn.cursor()
cur.execute("UPDATE transacciones SET usuario='admin' WHERE usuario IS NULL AND cedula='ADMIN'")
conn.commit()
cur.execute("SELECT COUNT(*) FROM transacciones WHERE usuario IS NULL OR usuario = ''")
remaining = cur.fetchone()[0]
print('Remaining null usuario after admin assign:', remaining)
cur.execute("SELECT id, cedula, telefono_destino, usuario FROM transacciones ORDER BY id DESC LIMIT 20")
for r in cur.fetchall():
    print(r)
conn.close()
