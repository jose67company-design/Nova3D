bl_info = {
    "name": "Nova3D MCP Panel",
    "author": "Nova3D",
    "version": (1, 2, 0),
    "blender": (5, 1, 0),
    "location": "Barra superior > MCP Panel",
    "description": "Servidor MCP dentro de Nova3D para conectar una IA",
    "category": "System",
}

import contextlib
import io
import json
import queue
import secrets
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bpy

PUERTO = 8765
tareas = queue.Queue()
estado = {"server": None, "token": secrets.token_urlsafe(24)}

HERRAMIENTAS = [
    {"name": "ver_escena",
     "description": "Lista los objetos de la escena de Nova3D (Blender).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ejecutar_python",
     "description": "Ejecuta codigo Python (bpy) dentro de Nova3D y devuelve lo que imprima.",
     "inputSchema": {"type": "object",
                     "properties": {"codigo": {"type": "string"}},
                     "required": ["codigo"]}},
]


def usar_herramienta(nombre, args):
    # Corre en el hilo principal de Blender
    if nombre == "ver_escena":
        return "\n".join(
            "%s (%s) en %s" % (o.name, o.type, [round(v, 2) for v in o.location])
            for o in bpy.context.scene.objects) or "Escena vacia"
    if nombre == "ejecutar_python":
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            exec(args["codigo"], {"bpy": bpy, "__name__": "__main__"})
        bpy.ops.ed.undo_push(message="Nova3D IA")
        return salida.getvalue() or "Listo"
    raise ValueError("Herramienta desconocida: " + nombre)


def procesar():
    while not tareas.empty():
        nombre, args, resultado, listo = tareas.get()
        try:
            resultado["texto"] = usar_herramienta(nombre, args)
        except Exception:
            resultado["texto"] = traceback.format_exc()
            resultado["error"] = True
        listo.set()
    return 0.2 if estado["server"] else None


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
        resultado, listo = {}, threading.Event()
        tareas.put((params.get("name", ""), params.get("arguments") or {},
                    resultado, listo))
        if not listo.wait(60):
            resultado = {"texto": "Nova3D tardo demasiado", "error": True}
        base["result"] = {
            "content": [{"type": "text", "text": resultado["texto"]}],
            "isError": resultado.get("error", False)}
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

    def do_POST(self):
        if not secrets.compare_digest(self.path.encode(),
                                      ("/mcp/" + estado["token"]).encode()):
            return self.enviar(404)
        try:
            largo = int(self.headers.get("Content-Length", 0))
            mensaje = json.loads(self.rfile.read(largo))
            if "id" not in mensaje:
                return self.enviar(202)
            self.enviar(200, responder(mensaje))
        except (ValueError, AttributeError):
            self.enviar(400)

    def do_GET(self):
        self.enviar(405)

    def log_message(self, *args):
        pass


def apagar():
    if estado["server"]:
        estado["server"].shutdown()
        estado["server"].server_close()
        estado["server"] = None


class N3D_OT_servidor(bpy.types.Operator):
    bl_idname = "nova3d.servidor"
    bl_label = "Encender / apagar MCP"

    def execute(self, context):
        if estado["server"]:
            apagar()
        else:
            try:
                estado["server"] = ThreadingHTTPServer(("127.0.0.1", PUERTO), Manejador)
            except OSError as e:
                self.report({"ERROR"}, "No se pudo abrir el puerto: %s" % e)
                return {"CANCELLED"}
            threading.Thread(target=estado["server"].serve_forever, daemon=True).start()
            bpy.app.timers.register(procesar, persistent=True)
        return {"FINISHED"}


class N3D_OT_copiar(bpy.types.Operator):
    bl_idname = "nova3d.copiar_url"
    bl_label = "Copiar URL"

    def execute(self, context):
        base = context.window_manager.n3d_tunel.strip().rstrip("/")
        if not base.startswith("https://"):
            self.report({"ERROR"}, "Pega primero la direccion https del tunel")
            return {"CANCELLED"}
        context.window_manager.clipboard = base + "/mcp/" + estado["token"]
        self.report({"INFO"}, "URL copiada. No la compartas")
        return {"FINISHED"}


class N3D_OT_nueva(bpy.types.Operator):
    bl_idname = "nova3d.nueva_url"
    bl_label = "Nueva clave de URL"

    def execute(self, context):
        estado["token"] = secrets.token_urlsafe(24)
        return {"FINISHED"}


class N3D_OT_panel(bpy.types.Operator):
    bl_idname = "nova3d.panel"
    bl_label = "MCP Panel"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=420)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        col = self.layout.column()
        encendido = estado["server"] is not None
        col.label(text="Nova3D MCP Server")
        col.operator("nova3d.servidor",
                     text="Encendido (tocar para apagar)" if encendido else "Encender",
                     depress=encendido)
        col.label(text="Puerto local: %d" % PUERTO)
        col.separator()
        col.label(text="Direccion del tunel (https://...):")
        col.prop(context.window_manager, "n3d_tunel", text="")
        col.operator("nova3d.copiar_url")
        col.operator("nova3d.nueva_url")


def boton(self, context):
    if context.region.alignment != "RIGHT":
        self.layout.operator("nova3d.panel", icon="PLUGIN")


CLASES = (N3D_OT_servidor, N3D_OT_copiar, N3D_OT_nueva, N3D_OT_panel)


def register():
    for c in CLASES:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.n3d_tunel = bpy.props.StringProperty()
    bpy.types.TOPBAR_HT_upper_bar.append(boton)


def unregister():
    apagar()
    bpy.types.TOPBAR_HT_upper_bar.remove(boton)
    del bpy.types.WindowManager.n3d_tunel
    for c in reversed(CLASES):
        bpy.utils.unregister_class(c)
