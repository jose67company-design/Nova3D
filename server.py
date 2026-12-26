"""Puente MCP: Claude -> este servidor (Render) <- Nova3D."""
import json
import os
import queue
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLAVE = os.environ.get("NOVA3D_TOKEN", "")
if len(CLAVE) < 16:
    raise SystemExit("Falta NOVA3D_TOKEN (minimo 16 caracteres)")

ordenes = queue.Queue()
pendientes = {}  # id -> (evento, resultado)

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


def pedir_a_nova3d(nombre, args):
    numero = uuid.uuid4().hex
    evento, resultado = threading.Event(), {}
    pendientes[numero] = (evento, resultado)
    ordenes.put({"id": numero, "nombre": nombre, "args": args})
    if not evento.wait(60):
        resultado.update(texto="Nova3D no responde. Abre la app y conecta.",
                         error=True)
    pendientes.pop(numero, None)
    return resultado


def responder(mensaje):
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
        r = pedir_a_nova3d(params.get("name", ""), params.get("arguments") or {})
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

    def es(self, ruta):
        return secrets.compare_digest(self.path.encode(),
                                      ("/%s/%s" % (ruta, CLAVE)).encode())

    def leer(self):
        largo = int(self.headers.get("Content-Length", 0))
        if largo > 1_000_000:
            raise ValueError("Demasiado grande")
        return json.loads(self.rfile.read(largo))

    def do_GET(self):
        if self.path == "/":
            return self.enviar(200, {"ok": True})
        if self.es("poll"):
            try:
                return self.enviar(200, ordenes.get(timeout=25))
            except queue.Empty:
                return self.enviar(204)
        self.enviar(405 if self.es("mcp") else 404)

    def do_POST(self):
        try:
            if self.es("mcp"):
                mensaje = self.leer()
                if "id" not in mensaje:
                    return self.enviar(202)
                return self.enviar(200, responder(mensaje))
            if self.es("result"):
                datos = self.leer()
                if datos.get("id") in pendientes:
                    evento, resultado = pendientes[datos["id"]]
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
