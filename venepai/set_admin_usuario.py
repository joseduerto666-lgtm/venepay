import sqlite3
import os

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pagos_vzla.db')

def main():
    print('Using DB:', DB)
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("UPDATE transacciones SET usuario='admin' WHERE usuario IS NULL AND cedula='ADMIN'")
    conn.commit()
    cur.execute("SELECT COUNT(*) FROM transacciones WHERE usuario IS NULL OR usuario = ''")
    remaining = cur.fetchone()[0]
    print('Remaining null usuario:', remaining)
    cur.execute("SELECT id, cedula, telefono_destino, usuario FROM transacciones ORDER BY id DESC LIMIT 20")
    for r in cur.fetchall():
        print(r)
    conn.close()

if __name__ == '__main__':
    main()
