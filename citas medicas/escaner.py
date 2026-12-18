import argparse
import json
import os
import tkinter as tk
from getpass import getpass
from tkinter import messagebox
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import cv2
from pyzbar.pyzbar import ZBarSymbol, decode


def validar_en_servidor(servidor, clave, codigo):
    peticion = Request(
        servidor.rstrip("/") + "/api/recepcion/validar",
        data=json.dumps({"codigo": codigo}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    peticion.add_unredirected_header("Authorization", f"Bearer {clave}")

    try:
        try:
            respuesta = urlopen(peticion, timeout=5)
        except HTTPError as error:
            # Flask devuelve JSON también para QR desconocido o reutilizado.
            respuesta = error
        with respuesta:
            resultado = json.load(respuesta)

        if isinstance(resultado, dict) and "mensaje" in resultado:
            return resultado
    except (OSError, ValueError):
        pass

    return {"mensaje": "No se pudo confirmar la respuesta del servidor."}


def mostrar_resultado(ventana, resultado):
    cita = resultado.get("cita")
    if not cita:
        messagebox.showwarning("Validación", resultado["mensaje"], parent=ventana)
        return

    detalle = (
        f"Nombre: {cita['nombre']}\n"
        f"Edad: {cita['edad']} años\n"
        f"Carnet: {cita['ci']}\n"
        f"Cita: {cita['fecha']}\n"
        f"Médico: {cita['medico']}\n"
        f"Especialidad: {cita['especialidad']}"
    )
    messagebox.showinfo("Llegada registrada", detalle, parent=ventana)


def main():
    parser = argparse.ArgumentParser(description="Escáner de citas médicas")
    parser.add_argument("--servidor", default="http://127.0.0.1:5000")
    parser.add_argument("--camara", type=int, default=0)
    args = parser.parse_args()

    clave = os.environ.get("RECEPCION_CLAVE") or getpass("Clave de recepción: ")
    if not clave or not clave.isascii() or not clave.isprintable():
        parser.error("La clave debe tener caracteres ASCII imprimibles.")

    ventana = tk.Tk()
    ventana.withdraw()
    camara = cv2.VideoCapture(args.camara)
    activa = True
    titulo = "Recepcion - Escaner QR"

    try:
        if not camara.isOpened():
            messagebox.showerror(
                "Cámara no disponible",
                "Revisa los permisos o prueba con --camara 1.",
                parent=ventana,
            )
            return

        while True:
            ok, cuadro = camara.read()
            if not ok:
                messagebox.showerror("Cámara", "No se pudo leer la imagen.", parent=ventana)
                break

            codigos = set()
            if activa:
                grises = cv2.cvtColor(cuadro, cv2.COLOR_BGR2GRAY)
                codigos = {
                    qr.data.decode("utf-8", errors="replace")
                    for qr in decode(grises, symbols=[ZBarSymbol.QRCODE])
                }

            texto = "Acerca el QR | Q: salir" if activa else "R: otro QR | Q: salir"
            if len(codigos) > 1:
                texto = "Deja un solo QR visible | Q: salir"
            cv2.putText(
                cuadro, texto, (10, 30), cv2.FONT_HERSHEY_SIMPLEX,
                0.65, (0, 255, 0), 2,
            )
            cv2.imshow(titulo, cuadro)

            tecla = cv2.waitKey(30) & 0xFF
            if tecla in (ord("q"), 27) or cv2.getWindowProperty(titulo, cv2.WND_PROP_VISIBLE) < 1:
                break
            if tecla == ord("r"):
                activa = True

            if activa and len(codigos) == 1:
                activa = False
                resultado = validar_en_servidor(args.servidor, clave, codigos.pop())
                mostrar_resultado(ventana, resultado)
    finally:
        camara.release()
        cv2.destroyAllWindows()
        ventana.destroy()


if __name__ == "__main__":
    main()
