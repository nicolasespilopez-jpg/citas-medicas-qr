import io
import os
import re
import secrets
import sqlite3
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import qrcode
from flask import (
    Flask, abort, g, jsonify, redirect, render_template,
    request, send_file, session, url_for,
)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.config.update(MAX_CONTENT_LENGTH=16_384, SESSION_COOKIE_SAMESITE="Lax")

CARPETA = Path(__file__).resolve().parent
BASE_DATOS = CARPETA / "citas.sqlite3"
ZONA = ZoneInfo(os.environ.get("HOSPITAL_ZONA", "America/La_Paz"))
CLAVE_RECEPCION = os.environ.get("RECEPCION_CLAVE", "")
FORMATO_QR = re.compile(r"CITA1:[a-f0-9]{32}")

MEDICOS = [
    (1, "Dra. Ana Rojas", "Medicina general"),
    (2, "Dr. Luis Mejías", "Cardiología"),
    (3, "Dra. Elena Márquez", "Pediatría"),
]

DETALLE_CITA = """
    SELECT c.nombre, c.edad, c.ci, h.inicio, m.nombre AS medico, m.especialidad
    FROM citas c
    JOIN horarios h ON h.id = c.horario_id
    JOIN medicos m ON m.id = h.medico_id
    WHERE c.codigo = ?
"""


def conexion():
    if "db" not in g:
        g.db = sqlite3.connect(BASE_DATOS, timeout=5)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def cerrar_conexion(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def utc(fecha):
    return fecha.astimezone(timezone.utc).isoformat(timespec="seconds")


@app.template_filter("fecha_local")
def fecha_local(valor):
    fecha = datetime.fromisoformat(valor).astimezone(ZONA)
    return fecha.strftime("%d/%m/%Y a las %H:%M")


def inicializar():
    db = conexion()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS medicos (
            id INTEGER PRIMARY KEY,
            nombre TEXT NOT NULL,
            especialidad TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS horarios (
            id INTEGER PRIMARY KEY,
            medico_id INTEGER NOT NULL REFERENCES medicos(id),
            inicio TEXT NOT NULL,
            UNIQUE (medico_id, inicio)
        );

        CREATE TABLE IF NOT EXISTS citas (
            codigo TEXT PRIMARY KEY NOT NULL,
            horario_id INTEGER NOT NULL UNIQUE REFERENCES horarios(id),
            nombre TEXT NOT NULL,
            edad INTEGER NOT NULL CHECK (edad BETWEEN 0 AND 120),
            ci TEXT NOT NULL,
            telefono TEXT NOT NULL,
            motivo TEXT NOT NULL,
            validada_en TEXT,
            CHECK (telefono <> '' OR motivo <> '')
        );
    """)

    hoy = datetime.now(ZONA).date()
    turnos = [
        (medico_id, utc(datetime.combine(hoy + timedelta(days=dia), hora, ZONA)))
        for medico_id, _, _ in MEDICOS
        for dia in range(1, 8)
        for hora in (time(8), time(8, 30), time(9), time(10))
    ]

    # Agrega los turnos de prueba sin borrar reservas anteriores.
    with db:
        db.executemany("INSERT OR IGNORE INTO medicos VALUES (?, ?, ?)", MEDICOS)
        db.executemany(
            "INSERT OR IGNORE INTO horarios (medico_id, inicio) VALUES (?, ?)",
            turnos,
        )


def coincide(a, b):
    return bool(a) and secrets.compare_digest(a.encode(), b.encode())


@app.context_processor
def preparar_formulario():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return {"csrf": session["csrf"]}


@app.before_request
def proteger_formularios():
    if request.method == "POST" and request.endpoint != "api_validar":
        if not coincide(session.get("csrf", ""), request.form.get("csrf", "")):
            abort(400, "Vuelve a abrir el formulario e inténtalo de nuevo.")


@app.after_request
def evitar_cache(respuesta):
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@app.route("/", methods=["GET", "POST"])
def portal():
    db = conexion()
    error = None
    estado = 200
    datos = {
        campo: request.form.get(campo, "").strip()
        for campo in ("nombre", "ci", "telefono", "motivo")
    }
    edad = request.form.get("edad", type=int)
    medico_id = request.form.get("medico_id", type=int)
    horario_id = request.form.get("horario_id", type=int)

    if request.method == "POST":
        if not (0 < len(datos["nombre"]) <= 120 and 0 < len(datos["ci"]) <= 30):
            error = "Completa el nombre y el carnet."
        elif edad is None or not 0 <= edad <= 120:
            error = "Ingresa una edad entera entre 0 y 120."
        elif not (datos["telefono"] or datos["motivo"]):
            error = "Ingresa un teléfono o motivo de consulta."
        elif len(datos["telefono"]) > 40 or len(datos["motivo"]) > 250:
            error = "El teléfono o el motivo supera la longitud permitida."
        elif any(x is None or not 0 < x < 2**63 for x in (medico_id, horario_id)):
            error = "Selecciona un médico y un horario."

        if error:
            estado = 400
        else:
            codigo = "CITA1:" + secrets.token_hex(16)

            # La base de datos decide quién obtiene el turno si hay simultaneidad.
            with db:
                reserva = db.execute("""
                    INSERT INTO citas
                        (codigo, horario_id, nombre, edad, ci, telefono, motivo)
                    SELECT ?, id, ?, ?, ?, ?, ? FROM horarios
                    WHERE id = ? AND medico_id = ? AND inicio > ?
                    ON CONFLICT(horario_id) DO NOTHING
                """, (
                    codigo, datos["nombre"], edad, datos["ci"],
                    datos["telefono"], datos["motivo"],
                    horario_id, medico_id, utc(datetime.now(timezone.utc)),
                ))

            if reserva.rowcount == 1:
                session["cita"] = codigo
                return redirect(url_for("confirmacion"), code=303)

            error = "El horario ya no está disponible. Selecciona otro."
            estado = 409

    medicos = db.execute("SELECT * FROM medicos ORDER BY especialidad").fetchall()
    turnos = db.execute("""
        SELECT h.id, h.medico_id, h.inicio, m.nombre AS medico
        FROM horarios h
        JOIN medicos m ON m.id = h.medico_id
        LEFT JOIN citas c ON c.horario_id = h.id
        WHERE c.horario_id IS NULL AND h.inicio > ?
        ORDER BY h.inicio
    """, (utc(datetime.now(timezone.utc)),)).fetchall()

    return render_template(
        "index.html", vista="portal", error=error, datos=datos, edad=edad,
        medicos=medicos, turnos=turnos, medico_id=medico_id,
    ), estado


@app.get("/confirmacion")
def confirmacion():
    codigo = session.get("cita")
    cita = conexion().execute(DETALLE_CITA, (codigo,)).fetchone()
    if cita is None:
        return redirect(url_for("portal"))
    return render_template("index.html", vista="confirmacion", cita=cita, codigo=codigo)


@app.get("/qr")
def imagen_qr():
    codigo = session.get("cita")
    if not codigo:
        abort(404)

    # El PNG lleva el ID aleatorio de la cita. Los datos quedan en SQLite.
    png = io.BytesIO()
    qrcode.make(codigo, box_size=10, border=4).save(png, format="PNG")
    png.seek(0)
    return send_file(
        png, mimetype="image/png", download_name="cita-qr.png",
        as_attachment=request.args.get("descargar") == "1",
    )


def validar_codigo(codigo):
    codigo = codigo.strip() if isinstance(codigo, str) else ""
    desconocido = {"mensaje": "El QR no existe o no pertenece al sistema."}
    if not FORMATO_QR.fullmatch(codigo):
        return desconocido, 404

    db = conexion()
    # Solo la primera validación puede cambiar la fecha de llegada.
    with db:
        registro = db.execute("""
            UPDATE citas SET validada_en = ?
            WHERE codigo = ? AND validada_en IS NULL
        """, (utc(datetime.now(timezone.utc)), codigo))
        cita = db.execute(DETALLE_CITA, (codigo,)).fetchone()

    if cita is None:
        return desconocido, 404
    if registro.rowcount == 0:
        return {"mensaje": "Este QR ya fue utilizado."}, 409

    tarjeta = dict(cita)
    tarjeta["fecha"] = fecha_local(tarjeta.pop("inicio"))
    return {"mensaje": "Llegada registrada.", "cita": tarjeta}, 200


@app.route("/recepcion", methods=["GET", "POST"])
def recepcion():
    if not CLAVE_RECEPCION:
        return render_template(
            "index.html", vista="recepcion", error="Configura RECEPCION_CLAVE en Flask.",
        ), 503

    if request.method == "POST":
        if session.get("recepcion"):
            resultado, estado = validar_codigo(request.form.get("codigo"))
            return render_template(
                "index.html", vista="recepcion", resultado=resultado,
            ), estado

        if coincide(CLAVE_RECEPCION, request.form.get("clave", "")):
            session["recepcion"] = True
            session.pop("csrf", None)
            return redirect(url_for("recepcion"), code=303)

        return render_template(
            "index.html", vista="recepcion", error="Clave incorrecta.",
        ), 401

    return render_template("index.html", vista="recepcion")


@app.post("/recepcion/salir")
def salir():
    session.pop("recepcion", None)
    session.pop("csrf", None)
    return redirect(url_for("recepcion"), code=303)


@app.post("/api/recepcion/validar")
def api_validar():
    if not CLAVE_RECEPCION or not coincide(
        f"Bearer {CLAVE_RECEPCION}", request.headers.get("Authorization", ""),
    ):
        return jsonify(mensaje="Clave de recepción incorrecta o sin configurar."), 401

    datos = request.get_json(silent=True)
    if not isinstance(datos, dict) or not isinstance(datos.get("codigo"), str):
        return jsonify(mensaje="Envía el código como texto dentro de un JSON."), 400

    resultado, estado = validar_codigo(datos["codigo"])
    return jsonify(resultado), estado


with app.app_context():
    inicializar()

if __name__ == "__main__":
    app.run()
