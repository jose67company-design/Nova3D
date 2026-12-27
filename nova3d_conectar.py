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


# --- Controles Nova3D: clic derecho + WASD ---
from mathutils import Euler, Vector

DIRECCIONES = {"W": (0, 0, -1), "S": (0, 0, 1), "A": (-1, 0, 0),
               "D": (1, 0, 0), "E": (0, 1, 0), "Q": (0, -1, 0)}


class N3D_OT_volar(bpy.types.Operator):
    bl_idname = "nova3d.volar"
    bl_label = "Volar con WASD"

    def invoke(self, context, event):
        if not context.region_data or context.region.type != "WINDOW":
            return {"PASS_THROUGH"}
        self.teclas = set()
        self.usado = False
        self.recorrido = 0
        wm = context.window_manager
        self.reloj = wm.event_timer_add(1 / 60, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        vista = context.region_data
        if event.type in {"RIGHTMOUSE", "ESC", "WINDOW_DEACTIVATE"} and (
                event.value != "PRESS" or event.type != "RIGHTMOUSE"):
            context.window_manager.event_timer_remove(self.reloj)
            if not self.usado and event.type == "RIGHTMOUSE":
                menu = {"OBJECT": "VIEW3D_MT_object_context_menu",
                        "EDIT_MESH": "VIEW3D_MT_edit_mesh_context_menu"}.get(context.mode)
                if menu:
                    bpy.ops.wm.call_menu(name=menu)
            return {"FINISHED"}
        if event.type in DIRECCIONES:
            if event.value == "PRESS":
                self.teclas.add(event.type)
                self.empezar(vista)
            elif event.value == "RELEASE":
                self.teclas.discard(event.type)
        elif event.type == "MOUSEMOVE":
            dx = event.mouse_x - event.mouse_prev_x
            dy = event.mouse_y - event.mouse_prev_y
            self.recorrido += abs(dx) + abs(dy)
            if self.recorrido > 10:
                self.empezar(vista)
                ojo = vista.view_location + vista.view_rotation @ Vector(
                    (0, 0, vista.view_distance))
                giro = vista.view_rotation.to_euler()
                giro = Euler((max(0.01, min(3.13, giro.x + dy * 0.004)), 0,
                              giro.z - dx * 0.004))
                vista.view_rotation = giro.to_quaternion()
                vista.view_location = ojo - vista.view_rotation @ Vector(
                    (0, 0, vista.view_distance))
        elif event.type == "TIMER" and self.teclas:
            paso = Vector((0, 0, 0))
            for t in self.teclas:
                paso += Vector(DIRECCIONES[t])
            rapidez = max(vista.view_distance, 2) * (0.03 if event.shift else 0.012)
            vista.view_location += vista.view_rotation @ paso * rapidez
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def empezar(self, vista):
        self.usado = True
        if vista.view_perspective != "PERSP":
            vista.view_perspective = "PERSP"


bpy.utils.register_class(N3D_OT_volar)
atajos = bpy.context.window_manager.keyconfigs.addon
if atajos:
    for nombre in ("Object Mode", "Mesh"):
        km = atajos.keymaps.new(name=nombre, space_type="EMPTY")
        km.keymap_items.new("nova3d.volar", "RIGHTMOUSE", "PRESS")
