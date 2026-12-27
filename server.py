"""Puente MCP: Claude -> este servidor (Render) <- Nova3D."""
import json
import os
import queue
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORMATO = re.compile(r"^/(mcp|poll|result)/([A-Za-z0-9_-]{32,64})$")
MAXIMO = 100
usuarios = {}  # clave -> {"cola", "visto"}
pendientes = {}  # (clave, id) -> (evento, resultado)
candado = threading.Lock()


def usuario(clave):
    with candado:
        ahora = time.time()
        for k in [k for k, u in usuarios.items() if ahora - u["visto"] > 120]:
            del usuarios[k]
        if clave not in usuarios:
            if len(usuarios) >= MAXIMO:
                return None
            usuarios[clave] = {"cola": queue.Queue(), "visto": ahora}
        usuarios[clave]["visto"] = ahora
        return usuarios[clave]


HERRAMIENTAS = [
    {"name": "ver_escena",
     "description": "Lista los objetos de la escena de Nova3D (Blender).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ejecutar_python",
     "description": "Ejecuta Python (bpy) en Nova3D y devuelve lo que imprima.",
     "inputSchema": {"type": "object",
                     "properties": {"codigo": {"type": "string"}},
                     "required": ["codigo"]}},
]


def pedir_a_nova3d(clave, nombre, args):
    persona = usuarios.get(clave)
    if not persona or time.time() - persona["visto"] > 90:
        return {"texto": "Nova3D no conectado. Abre MCP Panel y conecta.",
                "error": True}
    numero = uuid.uuid4().hex
    evento, resultado = threading.Event(), {}
    pendientes[(clave, numero)] = (evento, resultado)
    persona["cola"].put({"id": numero, "nombre": nombre, "args": args})
    if not evento.wait(60):
        resultado.update(texto="Nova3D no responde.", error=True)
    pendientes.pop((clave, numero), None)
    return resultado


def responder(clave, mensaje):
    metodo = mensaje.get("method")
    params = mensaje.get("params") or {}
    base = {"jsonrpc": "2.0", "id": mensaje.get("id")}
    if metodo == "initialize":
        base["result"] = {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "Nova3D", "version": "1.0.0"}}
    elif metodo == "ping":
        base["result"] = {}
    elif metodo == "tools/list":
        base["result"] = {"tools": HERRAMIENTAS}
    elif metodo == "tools/call":
        r = pedir_a_nova3d(clave, params.get("name", ""), params.get("arguments") or {})
        base["result"] = {
            "content": [{"type": "text", "text": r.get("texto", "")}],
            "isError": r.get("error", False)}
    else:
        base["error"] = {"code": -32601, "message": "Metodo no soportado"}
    return base


class Manejador(BaseHTTPRequestHandler):
    def enviar(self, codigo, datos=None):
        cuerpo = json.dumps(datos).encode() if datos is not None else b""
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def leer(self):
        largo = int(self.headers.get("Content-Length", 0))
        if largo > 1_000_000:
            raise ValueError("Demasiado grande")
        return json.loads(self.rfile.read(largo))

    def do_GET(self):
        if self.path == "/":
            return self.enviar(200, {"ok": True})
        m = FORMATO.match(self.path)
        if not m or m[1] != "poll":
            return self.enviar(405 if m and m[1] == "mcp" else 404)
        persona = usuario(m[2])
        if not persona:
            return self.enviar(503)
        try:
            self.enviar(200, persona["cola"].get(timeout=25))
        except queue.Empty:
            self.enviar(204)

    def do_POST(self):
        m = FORMATO.match(self.path)
        try:
            if m and m[1] == "mcp":
                mensaje = self.leer()
                if "id" not in mensaje:
                    return self.enviar(202)
                return self.enviar(200, responder(m[2], mensaje))
            if m and m[1] == "result":
                datos = self.leer()
                espera = pendientes.get((m[2], datos.get("id")))
                if espera:
                    evento, resultado = espera
                    resultado.update(texto=datos.get("texto", ""),
                                     error=datos.get("error", False))
                    evento.set()
                return self.enviar(200, {"ok": True})
            self.enviar(404)
        except (ValueError, AttributeError, TypeError):
            self.enviar(400)

    def log_message(self, *args):
        pass  # no guardar la clave en los registros


if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 10000))
    ThreadingHTTPServer(("0.0.0.0", puerto), Manejador).serve_forever()
