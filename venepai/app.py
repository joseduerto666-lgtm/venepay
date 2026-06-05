import io
import csv
import os
import sqlite3
from datetime import datetime
import qrcode

from flask import Flask, render_template, request, redirect, url_for, session, flash, Response
from config import SECRET_KEY, DB_PATH
from services.pago_movil import PagoMovilProcessor
from utils.bancos import BANCOS_VENEZUELA
from utils.currency import calcular_monto_ves
from utils.database import (
    registrar_pago,
    init_db,
    get_total_fondos,
    agregar_fondos,
    reducir_fondos,
    verificar_admin,
    registrar_usuario,
    verificar_usuario,
    verificar_username_existente,
    get_user_balance,
    get_total_balance_usuarios,
    get_total_usuarios,
    agregar_fondos_usuario,
    get_usuario_por_email,
    get_usuario_por_username,
    get_all_usuarios,
    set_usuario_blocked,
    is_user_blocked,
    get_usuario_por_telefono,
    transferir_dinero,
    verificar_email_existente,
    get_admin_balance,
    agregar_fondos_admin,
    reducir_fondos_admin,
    get_admin_data,
    cambiar_contraseña_admin,
    get_conn,
    guardar_datos_pago_usuario,
    get_datos_pago_usuario,
)

app = Flask(__name__, template_folder='templates')
app.secret_key = SECRET_KEY  # use env var in production

# Inicializar la base de datos
init_db()

@app.route('/')
def index():
    if not session.get('user'):
        return redirect(url_for('login'))
    user_balance = get_user_balance(session['user'])
    return render_template('index.html', user_balance=user_balance, bancos=BANCOS_VENEZUELA)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = verificar_usuario(username, password)
        if user:
            session['user'] = user[1]  # username
            return redirect(url_for('index'))
        blocked_user = get_usuario_por_username(username)
        if blocked_user and blocked_user.get('blocked'):
            flash('Cuenta bloqueada. Contacta al administrador.')
        else:
            flash('Credenciales incorrectas')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        cedula = request.form.get('cedula', '').strip().upper()
        telefono = request.form.get('telefono', '').strip()

        if not username or not email or not password or not cedula or not telefono:
            flash('Todos los campos son obligatorios.')
            return render_template('register.html')

        # Verificar duplicado
        if verificar_username_existente(username) or verificar_email_existente(email):
            flash('El usuario o el correo ya existe.')
            return render_template('register.html')

        # Validar cédula y teléfono antes de crear usuario
        procesador = PagoMovilProcessor(banco_comercio="0102", telefono_comercio="04121112233")
        ok, msg_val = procesador.validar_datos_destino(telefono, cedula)
        if not ok:
            flash(f'Datos inválidos: {msg_val}')
            return render_template('register.html')

        creado = registrar_usuario(username, password, email, cedula or None, telefono or None)
        if creado:
            flash('Registro exitoso. Ya puedes iniciar sesión.')
            return redirect(url_for('login'))
        else:
            flash('No se pudo crear el usuario, intenta con otro nombre/correo.')
            return render_template('register.html')

    return render_template('register.html')

@app.route('/transfer', methods=['GET', 'POST'])
def transfer():
    if not session.get('user'):
        return redirect(url_for('login'))
    
    user_balance = get_user_balance(session['user'])
    
    if request.method == 'POST':
        destinatario_email = request.form['destinatario_email']
        monto = float(request.form['monto'])
        
        success, message = transferir_dinero(session['user'], destinatario_email, monto)
        
        if success:
            user_balance = get_user_balance(session['user'])
            return render_template('transfer.html', message=message, success=True, user_balance=user_balance)
        else:
            return render_template('transfer.html', message=message, success=False, user_balance=user_balance)
    
    return render_template('transfer.html', user_balance=user_balance)

@app.route('/user/logout')
def user_logout():
    session.pop('user', None)
    return redirect(url_for('login'))

@app.route('/procesar', methods=['POST'])
def procesar():
    if not session.get('user'):
        return redirect(url_for('login'))
    try:
        monto_ves = float(request.form['monto_ves'])
        # prefer form inputs; fallback to stored user payment data
        cod_banco = request.form.get('cod_banco')
        cedula = request.form.get('cedula')
        telefono = request.form.get('telefono')

        stored = get_datos_pago_usuario(session['user'])
        if stored:
            if not cedula:
                cedula = stored.get('cedula')
            if not telefono:
                telefono = stored.get('telefono_pago')
            if not cod_banco:
                cod_banco = stored.get('banco_codigo')

        if cedula:
            cedula = cedula.upper()

        # Verificar balance del usuario
        user_balance = get_user_balance(session['user'])
        if user_balance < monto_ves:
            return render_template('index.html', message="Fondos insuficientes en tu cuenta.", success=False, user_balance=user_balance, bancos=BANCOS_VENEZUELA)

        if not cod_banco or cod_banco not in BANCOS_VENEZUELA:
            return render_template('index.html', message="Código de banco no reconocido.", success=False, user_balance=user_balance, bancos=BANCOS_VENEZUELA)

        nombre_banco = BANCOS_VENEZUELA[cod_banco]

        # Validate destination data via PagoMovilProcessor
        procesador = PagoMovilProcessor(banco_comercio="0102", telefono_comercio="04121112233")
        ok, msg_val = procesador.validar_datos_destino(telefono or '', cedula or '')
        if not ok:
            return render_template('index.html', message=f"Validación datos destino: {msg_val}", success=False, user_balance=user_balance, bancos=BANCOS_VENEZUELA)

        # Reducir balance del usuario y acreditar al receptor si es un usuario registrado
        # Nota: En un sistema real, esto debería ser atómico y manejado con transacciones.
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT balance FROM usuarios WHERE username = ?", (session['user'],))
        current_balance = cursor.fetchone()[0]
        if current_balance < monto_ves:
            conn.close()
            return render_template('index.html', message="Fondos insuficientes en tu cuenta.", success=False, user_balance=user_balance, bancos=BANCOS_VENEZUELA)

        cursor.execute("UPDATE usuarios SET balance = balance - ? WHERE username = ?", (monto_ves, session['user']))

        # Si el teléfono destino pertenece a otro usuario registrado, acreditamos su saldo.
        receptor = get_usuario_por_telefono(telefono)
        if receptor:
            cursor.execute("UPDATE usuarios SET balance = balance + ? WHERE telefono_pago = ?", (monto_ves, telefono))

        conn.commit()
        conn.close()

        respuesta = procesador.enviar_pago(monto_ves, cedula, telefono, cod_banco)

        datos_transaccion = {
            "cedula": cedula,
            "destino": telefono,
            "banco": nombre_banco,
            "monto_usd": 0,
            "monto_ves": monto_ves,
            "tasa": 0,
            "referencia": respuesta["referencia"],
            "fecha": respuesta["fecha"]
        }

        # Registrar quien inició la operación
        datos_transaccion["usuario"] = session.get('user')
        final_ref = registrar_pago(datos_transaccion)
        message = f"Pago exitoso de {monto_ves} VES al {nombre_banco}. Ref: {final_ref}"
        user_balance = get_user_balance(session['user'])
        # build qr url for the payment
        qr_src = url_for('qr_pago', telefono=telefono, monto_ves=monto_ves, referencia=final_ref, banco=cod_banco)
        return render_template('index.html', message=message, success=True, user_balance=user_balance, bancos=BANCOS_VENEZUELA, qr_src=qr_src)

    except Exception as e:
        user_balance = get_user_balance(session['user'])
        return render_template('index.html', message=f"Error: {str(e)}", success=False, user_balance=user_balance, bancos=BANCOS_VENEZUELA)


@app.route('/qr_generar', methods=['GET', 'POST'])
def qr_generar():
    if not session.get('user'):
        return redirect(url_for('login'))
    datos = get_datos_pago_usuario(session['user']) or {}
    qr_src = None
    if request.method == 'POST':
        monto_ves = request.form.get('monto_ves', '').strip()
        referencia = request.form.get('referencia', '').strip() or f"QR-{int(datetime.utcnow().timestamp())}"
        cedula = request.form.get('cedula', datos.get('cedula', '')).strip().upper()
        telefono = request.form.get('telefono', datos.get('telefono_pago', '')).strip()
        banco = request.form.get('banco', datos.get('banco_codigo', ''))
        qr_src = url_for('qr_pago', telefono=telefono, monto_ves=monto_ves, referencia=referencia, banco=banco, cedula=cedula)
    return render_template('qr_generar.html', datos=datos, bancos=BANCOS_VENEZUELA, qr_src=qr_src)


@app.route('/scan_qr')
def scan_qr():
    if not session.get('user'):
        return redirect(url_for('login'))
    return render_template('qr_scan.html')

@app.route('/reporte')
def reporte():
    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    page_size = 20
    offset = (page - 1) * page_size

    if session.get('admin'):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM transacciones")
        total_count = cursor.fetchone()[0] or 0
        cursor.execute("SELECT * FROM transacciones ORDER BY id DESC LIMIT ? OFFSET ?", (page_size, offset))
        rows = cursor.fetchall()
        transacciones = [dict(r) for r in rows]
        conn.close()
    elif session.get('user'):
        username = session['user']
        datos_usuario = get_datos_pago_usuario(username) or {}
        telefono_usuario = datos_usuario.get('telefono_pago')
        cedula_usuario = datos_usuario.get('cedula')
        email_usuario = datos_usuario.get('email')

        conditions = ["usuario = ?"]
        params = [username]
        if telefono_usuario:
            conditions.append("telefono_destino = ?")
            params.append(telefono_usuario)
        if cedula_usuario:
            conditions.append("cedula = ?")
            params.append(cedula_usuario)
        if email_usuario:
            conditions.append("telefono_destino = ?")
            params.append(email_usuario)

        where_clause = " OR ".join(conditions)

        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(*) FROM transacciones WHERE {where_clause}", tuple(params))
        total_count = cursor.fetchone()[0] or 0
        cursor.execute(
            f"SELECT * FROM transacciones WHERE {where_clause} ORDER BY id DESC LIMIT ? OFFSET ?",
            tuple(params + [page_size, offset]),
        )
        rows = cursor.fetchall()
        transacciones = [dict(r) for r in rows]
        conn.close()
    else:
        return redirect(url_for('login'))

    total_pages = max(1, (total_count + page_size - 1) // page_size)
    prev_page = page - 1 if page > 1 else None
    next_page = page + 1 if page < total_pages else None

    return render_template(
        'reporte.html',
        transacciones=transacciones,
        page=page,
        total_pages=total_pages,
        prev_page=prev_page,
        next_page=next_page,
        total_count=total_count,
        page_size=page_size,
    )


@app.route('/qr_pago')
def qr_pago():
    # Generate a PNG QR code for a payment payload
    telefono = request.args.get('telefono', '')
    monto_ves = request.args.get('monto_ves', '')
    referencia = request.args.get('referencia', '')
    banco = request.args.get('banco', '')
    cedula = request.args.get('cedula', '')

    # payload can be a custom URI recognized by mobile app or a simple data string
    payload = f"venepay://pay?phone={telefono}&amount={monto_ves}&ref={referencia}&bank={banco}&id={cedula}"

    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return Response(buf.getvalue(), mimetype='image/png')


@app.route('/reporte/export')
def reporte_export():
    if not session.get('user') and not session.get('admin'):
        return redirect(url_for('login'))

    if session.get('admin'):
        query = "SELECT * FROM transacciones ORDER BY id DESC"
        params = ()
    else:
        username = session['user']
        datos_usuario = get_datos_pago_usuario(username) or {}
        telefono_usuario = datos_usuario.get('telefono_pago')
        cedula_usuario = datos_usuario.get('cedula')
        email_usuario = datos_usuario.get('email')

        conditions = ["usuario = ?"]
        params = [username]
        if telefono_usuario:
            conditions.append("telefono_destino = ?")
            params.append(telefono_usuario)
        if cedula_usuario:
            conditions.append("cedula = ?")
            params.append(cedula_usuario)
        if email_usuario:
            conditions.append("telefono_destino = ?")
            params.append(email_usuario)

        where_clause = " OR ".join(conditions)
        query = f"SELECT * FROM transacciones WHERE {where_clause} ORDER BY id DESC"

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "cedula", "telefono_destino", "banco_nombre", "monto_usd", "monto_ves", "tasa_bcv", "usuario", "referencia", "fecha", "estatus"])
    for row in rows:
        r = dict(row)
        writer.writerow([
            r.get('id'),
            r.get('cedula'),
            r.get('telefono_destino'),
            r.get('banco_nombre'),
            r.get('monto_usd'),
            r.get('monto_ves'),
            r.get('tasa_bcv'),
            r.get('usuario'),
            r.get('referencia'),
            r.get('fecha'),
            r.get('estatus'),
        ])

    response = Response(output.getvalue(), mimetype='text/csv')
    response.headers.set('Content-Disposition', 'attachment', filename='reporte_transacciones.csv')
    return response


@app.route('/mi_reporte')
def mi_reporte():
    return redirect(url_for('reporte'))


@app.route('/transaccion/<int:tx_id>')
def transaccion_detalle(tx_id):
    # Mostrar detalle de una transacción, sólo para el propietario o admin
    import sqlite3 as _sqlite
    conn = _sqlite.connect(DB_PATH)
    conn.row_factory = _sqlite.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM transacciones WHERE id = ?", (tx_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return "Transacción no encontrada", 404
    trans = dict(row)
    # acceso: admin o dueño
    if session.get('admin'):
        return render_template('transaccion_detalle.html', transaccion=trans)

    if session.get('user'):
        datos_usuario = get_datos_pago_usuario(session['user']) or {}
        if trans.get('usuario') == session['user']:
            return render_template('transaccion_detalle.html', transaccion=trans)
        if trans.get('telefono_destino') and datos_usuario.get('telefono_pago') and trans.get('telefono_destino') == datos_usuario.get('telefono_pago'):
            return render_template('transaccion_detalle.html', transaccion=trans)
        if trans.get('cedula') and datos_usuario.get('cedula') and trans.get('cedula') == datos_usuario.get('cedula'):
            return render_template('transaccion_detalle.html', transaccion=trans)
        if trans.get('telefono_destino') and datos_usuario.get('email') and trans.get('telefono_destino') == datos_usuario.get('email'):
            return render_template('transaccion_detalle.html', transaccion=trans)

    return "Acceso denegado", 403


@app.route('/usuario/datos_pago', methods=['GET', 'POST'])
def usuario_datos_pago():
    if not session.get('user'):
        return redirect(url_for('login'))
    if request.method == 'POST':
        cedula = request.form.get('cedula', '').strip().upper()
        telefono = request.form.get('telefono', '').strip()
        banco_codigo = request.form.get('banco_codigo')

        # basic validation
        procesador = PagoMovilProcessor(banco_comercio="0102", telefono_comercio="04121112233")
        ok, msg = procesador.validar_datos_destino(telefono or '', cedula or '')
        if not ok:
            flash(f"Datos de pago inválidos: {msg}")
            return redirect(url_for('usuario_datos_pago'))

        if banco_codigo not in BANCOS_VENEZUELA:
            flash('Banco no reconocido')
            return redirect(url_for('usuario_datos_pago'))

        guardar_datos_pago_usuario(session['user'], cedula, telefono, banco_codigo)
        flash('Datos de Pago Móvil guardados')
        return redirect(url_for('index'))

    datos = get_datos_pago_usuario(session['user'])
    return render_template('datos_pago.html', datos=datos, bancos=BANCOS_VENEZUELA)


@app.route('/admin/reporte_usuario', methods=['GET', 'POST'])
def admin_reporte_usuario():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    transacciones = []
    if request.method == 'POST':
        usuario_email = request.form.get('usuario_email', '').strip().lower()
        if usuario_email:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM transacciones WHERE usuario = ? OR telefono_destino = ? ORDER BY id DESC", (usuario_email, usuario_email))
            rows = cursor.fetchall()
            transacciones = [dict(r) for r in rows]
            conn.close()
    return render_template('reporte.html', transacciones=transacciones)

@app.route('/admin/init_db')
def init_db_route():
    if not session.get('admin'):
        return "Acceso denegado", 403
    try:
        init_db()
        return "Base de datos inicializada correctamente"
    except Exception as e:
        return f"Error: {str(e)}", 500

@app.route('/admin', methods=['GET', 'POST'])
def admin():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if verificar_admin(username, password):
            session['admin'] = True
            return redirect(url_for('admin_panel'))
        else:
            flash('Credenciales incorrectas')
    return render_template('admin_login.html')

@app.route('/admin/panel')
def admin_panel():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    total_fondos = get_total_fondos()
    admin_balance = get_admin_balance()
    total_usuarios = get_total_usuarios()
    saldo_usuarios = get_total_balance_usuarios()
    return render_template(
        'admin_panel.html',
        total_fondos=total_fondos,
        admin_balance=admin_balance,
        total_usuarios=total_usuarios,
        saldo_usuarios=saldo_usuarios,
    )


@app.route('/admin/usuarios')
def admin_usuarios():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    usuarios = get_all_usuarios()
    return render_template('admin_users.html', usuarios=usuarios)


@app.route('/admin/usuario/<username>')
def admin_usuario_detalle(username):
    if not session.get('admin'):
        return redirect(url_for('admin'))
    usuario = get_usuario_por_username(username)
    if not usuario:
        return "Usuario no encontrado", 404
    return render_template('admin_user_detail.html', usuario=usuario)


@app.route('/admin/usuario/<username>/toggle', methods=['POST'])
def admin_usuario_toggle(username):
    if not session.get('admin'):
        return redirect(url_for('admin'))
    usuario = get_usuario_por_username(username)
    if not usuario:
        flash('Usuario no encontrado.')
        return redirect(url_for('admin_usuarios'))
    nuevo_estado = 0 if usuario.get('blocked') else 1
    set_usuario_blocked(username, nuevo_estado)
    flash('Usuario bloqueado.' if nuevo_estado else 'Usuario desbloqueado.')
    return redirect(url_for('admin_usuario_detalle', username=username))

@app.route('/admin/distribuir_fondos', methods=['POST'])
def distribuir_fondos():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    try:
        usuario_email = request.form['usuario_email']
        monto_usd = float(request.form['monto_usd'])
        
        # Verificar que el usuario existe
        if not verificar_email_existente(usuario_email):
            flash(f"El correo {usuario_email} no está registrado.")
            return redirect(url_for('admin_panel'))
        
        _, tasa = calcular_monto_ves(1)  # Obtener la tasa actual
        monto_ves = monto_usd * tasa
        
        # Agregar fondos al balance del usuario
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("UPDATE usuarios SET balance = balance + ? WHERE email = ?", (monto_ves, usuario_email))
        conn.commit()
        conn.close()
        
        # Registrar como transacción administrativa
        datos_transaccion = {
            "cedula": "ADMIN",
            "destino": usuario_email,
            "banco": "ADMIN",
            "monto_usd": monto_usd,
            "monto_ves": monto_ves,
            "tasa": tasa,
            "referencia": f"ADMIN-{usuario_email}",
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        final_ref = registrar_pago(datos_transaccion)
        
        flash(f"Fondos distribuidos exitosamente: {monto_ves} VES a {usuario_email} (Ref: {final_ref})")
    except Exception as e:
        flash(f"Error: {str(e)}")
    return redirect(url_for('admin_panel'))

@app.route('/admin/agregar_saldo_usuario', methods=['POST'])
def agregar_saldo_usuario():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    try:
        usuario_email = request.form['usuario_email'].strip().lower()
        monto_ves = float(request.form['monto_ves'])
        if monto_ves <= 0:
            flash('El monto debe ser mayor a 0.')
            return redirect(url_for('admin_panel'))

        usuario = get_usuario_por_email(usuario_email)
        if not usuario:
            flash(f"El correo {usuario_email} no está registrado.")
            return redirect(url_for('admin_panel'))

        if agregar_fondos_usuario(usuario_email, monto_ves):
            datos_transaccion = {
                "cedula": "ADMIN",
                "destino": usuario_email,
                "banco": "ADMIN",
                "monto_usd": 0,
                "monto_ves": monto_ves,
                "tasa": 0,
                "referencia": f"ADMIN-USER-{usuario_email}",
                "fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            final_ref = registrar_pago(datos_transaccion)
            flash(f"Saldo agregado exitosamente: {monto_ves} VES al usuario {usuario[0]} ({usuario_email}) (Ref: {final_ref})")
        else:
            flash('No se pudo actualizar el saldo del usuario.')
    except Exception as e:
        flash(f"Error: {str(e)}")
    return redirect(url_for('admin_panel'))

@app.route('/admin/agregar_fondos_admin', methods=['POST'])
def agregar_fondos_admin_route():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    try:
        monto_ves = float(request.form['monto_ves'])
        
        agregar_fondos_admin(monto_ves)
        
        # Registrar como transacción administrativa
        datos_transaccion = {
            "cedula": "ADMIN",
            "destino": "ADMIN",
            "banco": "ADMIN",
            "monto_usd": 0,
            "monto_ves": monto_ves,
            "tasa": 0,
            "referencia": f"ADMIN-FUND-{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        final_ref = registrar_pago(datos_transaccion)
        
        flash(f"Fondos agregados exitosamente a cuenta admin: {monto_ves} VES (Ref: {final_ref})")
    except Exception as e:
        flash(f"Error: {str(e)}")
    return redirect(url_for('admin_panel'))

@app.route('/admin/cambiar_contrasena', methods=['GET', 'POST'])
def cambiar_contraseña():
    if not session.get('admin'):
        return redirect(url_for('admin'))
    
    if request.method == 'POST':
        telefono = request.form['telefono']
        email = request.form['email']
        nueva_password = request.form['nueva_password']
        
        if cambiar_contraseña_admin(nueva_password, telefono, email):
            flash("Contraseña cambiada exitosamente")
            return redirect(url_for('admin_panel'))
        else:
            flash("Teléfono o email incorrectos")
    
    telefono_actual, email_actual = get_admin_data()
    # Usa plantilla sin tilde para evitar problemas de encoding/rutas en deployment
    return render_template('cambiar_contrasena.html', telefono_actual=telefono_actual, email_actual=email_actual)

@app.route('/admin/logout')
def logout():
    session.pop('admin', None)
    return redirect(url_for('index'))

@app.errorhandler(500)
def internal_server_error(e):
    import traceback
    traceback.print_exc()
    return render_template('error.html', message=str(e)), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    # En local habilitar debug siempre para desarrollo; en producción poner FLASK_DEBUG=0
    debug = True
    app.run(host='0.0.0.0', port=port, debug=debug)