# citas-medicas-qr
# Sistema de citas médicas con QR

## 1. Instalar el proyecto

Abre una terminal en la carpeta del proyecto, donde está `app.py`.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 2. Configurar la clave de Recepción

Ejecuta este comando por separado:

```bash
read -rsp "Escribe tu clave de Recepción: " RECEPCION_CLAVE
```

Escribe una clave y pulsa Enter. La terminal oculta los caracteres. Cuando vuelva
el símbolo `$`, ejecuta:

```bash
export RECEPCION_CLAVE
```

## 3. Encender la página

```bash
python -m flask --app app run --host 0.0.0.0 --port 5001
```

En GitHub Codespaces, abre **Puertos → 5001 → Dirección reenviada**.
Si ejecutas el proyecto en tu equipo, abre `http://127.0.0.1:5001/`.

Para entrar en **Recepción**, usa la clave que elegiste en el paso 2.
Para apagar Flask, pulsa **Ctrl+C** en la terminal.
