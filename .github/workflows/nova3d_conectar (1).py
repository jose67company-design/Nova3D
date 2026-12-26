"""Conecta Nova3D con tu servidor de Render. Abrir en Scripting y Run Script."""
import contextlib
import io
import json
import queue
import ssl
import threading
import time
import traceback
import urllib.request

import bpy

SERVIDOR = "https://blender-2.onrender.com"
ordenes = queue.Queue()
estado = {"parar": None, "texto": "Desconectado"}


def pedir(ruta, datos=None):
    contexto = ssl.create_default_context()
    try:
        import certifi
        contexto.load_verify_locations(certifi.where())
    except ImportError:
        pass
    cuerpo = json.dumps(datos).encode() if datos else None
    solicitud = urllib.request.Request(SERVIDOR + ruta, data=cuerpo,
                                       headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(solicitud, timeout=90, context=contexto) as r:
        texto = r.read()
        return json.loads(texto) if texto else None


def escuchar(clave, parar):
    estado["texto"] = "Conectando (puede tardar 1 minuto)"
    while not parar.is_set():
        try:
            pedir("/")
            orden = pedir("/poll/" + clave)
            estado["texto"] = "Conectado"
            if orden and not parar.is_set():
                ordenes.put((clave, orden))
        except Exception as e:
            estado["texto"] = "Error: %s" % e
            time.sleep(5)


def hacer(nombre, args):
    if nombre == "ver_escena":
        return "\n".join(
            "%s (%s) en %s" % (o.name, o.type, [round(v, 2) for v in o.location])
            for o in bpy.context.scene.objects) or "Escena vacia"
    if nombre == "ejecutar_python":
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            exec(args["codigo"], {"bpy": bpy, "__name__": "__main__"})
        bpy.ops.ed.undo_push(message="Claude")
        return salida.getvalue() or "Listo"
    raise ValueError("Herramienta desconocida")


def procesar():
    while not ordenes.empty():
        clave, orden = ordenes.get()
        respuesta = {"id": orden["id"]}
        try:
            respuesta["texto"] = hacer(orden["nombre"], orden["args"])
        except Exception:
            respuesta.update(texto=traceback.format_exc(), error=True)
        try:
            pedir("/result/" + clave, respuesta)
        except Exception:
            traceback.print_exc()
    return 0.3 if estado["parar"] else None


class N3D_OT_conectar(bpy.types.Operator):
    bl_idname = "nova3d.conectar"
    bl_label = "Conectar / desconectar"

    def execute(self, context):
        if estado["parar"]:
            estado["parar"].set()
            estado.update(parar=None, texto="Desconectado")
            return {"FINISHED"}
        clave = context.window_manager.n3d_clave.strip()
        if not bpy.app.online_access or len(clave) < 16:
            self.report({"ERROR"}, "Activa Online Access y escribe tu clave")
            return {"CANCELLED"}
        estado["parar"] = threading.Event()
        threading.Thread(target=escuchar, args=(clave, estado["parar"]),
                         daemon=True).start()
        bpy.app.timers.register(procesar, persistent=True)
        return {"FINISHED"}


class N3D_OT_url(bpy.types.Operator):
    bl_idname = "nova3d.url_claude"
    bl_label = "Copiar URL para Claude"

    def execute(self, context):
        context.window_manager.clipboard = (
            SERVIDOR + "/mcp/" + context.window_manager.n3d_clave.strip())
        self.report({"INFO"}, "Copiada. No la compartas")
        return {"FINISHED"}


class N3D_OT_mcp(bpy.types.Operator):
    bl_idname = "nova3d.mcp"
    bl_label = "MCP Panel"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=420)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        col = self.layout.column()
        col.prop(context.window_manager, "n3d_clave")
        col.operator("nova3d.conectar", depress=estado["parar"] is not None)
        col.label(text=estado["texto"][:60])
        col.operator("nova3d.url_claude")


def boton(self, context):
    if context.region.alignment != "RIGHT":
        self.layout.operator("nova3d.mcp", icon="PLUGIN")


bpy.types.WindowManager.n3d_clave = bpy.props.StringProperty(
    name="Clave", subtype="PASSWORD")
for clase in (N3D_OT_conectar, N3D_OT_url, N3D_OT_mcp):
    bpy.utils.register_class(clase)
bpy.types.TOPBAR_HT_upper_bar.append(boton)
