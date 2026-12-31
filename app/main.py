"""print-screen: "impresora virtual" para pruebas — se instala en la PC que
tiene pantalla (a diferencia de print-agent, que corre headless en la
Raspberry Pi y sí habla con hardware real por SMB/RAW/LPR).

Expone EL MISMO contrato público que print-agent (POST /print, GET
/printers, GET /health) para que cualquier sistema (Ruta80G, horno-ruta80,
caja-ruta80, etc.) pueda apuntar su `print_agent_url` acá en vez de al
agente real, sin cambiar una sola línea de código de negocio — pasar de
"impresora física" a "impresora virtual" es solo cambiar esa URL.

En vez de imprimir, cada trabajo se guarda y se muestra en la pantalla
dedicada de esa impresora (/pantalla/<nombre>), tipo KDS, donde se puede
aceptar/completar cada comanda.

Tres capas de autenticación:
1) Usuarios (HTTP Basic, dos roles — ver app/users.py):
   - **admin**: Configuración (impresoras, clientes/tokens, usuarios) +
     pantallas de comandas.
   - **estandar**: solo pantallas de comandas (ver/aceptar/completar).
   El primer usuario se crea en /setup (primer arranque), siempre admin.
2) Clientes de impresión (POST /print): Bearer token por sistema. Si no
   hay clientes configurados, el endpoint queda abierto en la red local.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime
from typing import Any

import qrcode
import qrcode.image.svg
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from . import clients, store, ui, users

app = FastAPI(title="print-screen", version="2.0.0", docs_url="/docs")
_basic = HTTPBasic(auto_error=False)


def _authenticate(creds: HTTPBasicCredentials | None) -> dict | None:
    if creds is None:
        return None
    return users.authenticate(creds.username, creds.password)


def require_user(creds: HTTPBasicCredentials | None = Depends(_basic)) -> dict:
    if not users.exists_any():
        raise HTTPException(status_code=401, detail="Todavía no hay usuarios — entra a /setup")
    user = _authenticate(creds)
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado",
                            headers={"WWW-Authenticate": "Basic"})
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["rol"] != "admin":
        raise HTTPException(status_code=403, detail="Se requiere rol administrador")
    return user


class PrintJob(BaseModel):
    printer: str | None = None
    copies: int | None = 1
    blocks: list[Any] | None = None
    raw: dict[str, Any] | None = None
    source: str | None = None
    model_config = {"extra": "ignore"}


def _resolve_source(authorization: str | None, explicit: str | None) -> str:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if clients.has_clients():
        name = clients.resolve(token)
        if not name:
            raise HTTPException(status_code=401, detail="Token inválido o ausente")
        return name
    return (explicit or "").strip() or "anónimo"


# ---------- Mismo contrato público que print-agent (sin cambios) ----------
@app.post("/print", status_code=202)
def print_endpoint(job: PrintJob, authorization: str | None = Header(default=None)) -> dict:
    if not job.blocks and not job.raw:
        raise HTTPException(status_code=400, detail="Falta 'blocks' o 'raw'")
    source = _resolve_source(authorization, job.source)
    printer_name = (job.printer or "").strip() or "(por defecto)"
    if job.blocks:
        blocks = job.blocks
    elif job.raw and "text" in job.raw:
        blocks = [{"type": "text", "text": job.raw["text"]}]
    else:
        blocks = [{"type": "text", "text": "[contenido binario ESC/POS crudo — sin vista previa]"}]
    store.record_ticket(printer_name, blocks, job.copies or 1, source)
    job_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return {"accepted": True, "job_id": job_id, "printer": printer_name, "source": source}


class PrintImageJob(BaseModel):
    printer: str | None = None
    copies: int | None = 1
    image_base64: str
    source: str | None = None
    model_config = {"extra": "ignore"}


@app.post("/print-image", status_code=202)
def print_image_endpoint(job: PrintImageJob, authorization: str | None = Header(default=None)) -> dict:
    """Mismo contrato que /print-image del print-agent (26 sep 2026): una
    imagen PNG/JPG en base64 (cupón con logo, ticket del sorteo). Aquí se
    guarda como un bloque "image" para verla en pantalla (11 nov 2026: los
    tickets del sorteo no se podían ver en el servidor de prueba)."""
    import base64
    try:
        datos = base64.b64decode(job.image_base64, validate=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="image_base64 no válido")
    if len(datos) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Imagen demasiado grande")
    tipo = "image/jpeg" if datos[:2] == b"\xff\xd8" else "image/png"
    source = _resolve_source(authorization, job.source)
    printer_name = (job.printer or "").strip() or "(por defecto)"
    store.record_ticket(printer_name, [{"type": "image", "mime": tipo, "data": job.image_base64}], job.copies or 1, source)
    job_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return {"accepted": True, "job_id": job_id, "printer": printer_name, "source": source}


@app.get("/printers")
def list_printer_names() -> dict:
    names = store.list_printers()
    return {"default": names[0] if names else "", "printers": names}


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "printers": store.list_printers()}


@app.get("/_qr.svg")
def qr_svg(data: str) -> Response:
    """Genera un QR real (SVG) a partir de los datos crudos de un bloque
    tipo "qr" — antes la pantalla solo mostraba el texto plano del dato
    (nunca un código escaneable), pedido explícito del usuario para poder
    ver realmente cómo sale un comprobante de prueba. Público (sin auth):
    mismo criterio que /printers y /health, no expone nada sensible que la
    propia pantalla del ticket no muestre ya."""
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return Response(content=buf.getvalue(), media_type="image/svg+xml")


# ---------- Primer arranque: crear el primer usuario (admin) ----------
@app.get("/setup", response_class=HTMLResponse)
def setup_page():
    if users.exists_any():
        return RedirectResponse("/")
    return ui.SETUP_PAGE


@app.post("/api/setup")
def api_setup(payload: dict) -> dict:
    if users.exists_any():
        raise HTTPException(status_code=409, detail="Ya existe al menos un usuario.")
    try:
        users.create(str((payload or {}).get("username", "")),
                    str((payload or {}).get("password", "")), rol="admin")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True}


def _check_pantalla_access(user: dict, name: str) -> None:
    """Un estándar ASIGNADO a una impresora solo puede ver/operar esa — ni
    por la interfaz ni llamando la API directo. Sin asignación (o admin),
    puede ver todas."""
    asignada = user.get("impresora")
    if user["rol"] != "admin" and asignada and asignada != name:
        raise HTTPException(status_code=403, detail=f"Tu usuario solo tiene acceso a la pantalla '{asignada}'")


# ---------- Área operativa: cualquier usuario autenticado ----------
@app.get("/", response_class=HTMLResponse)
def home(creds: HTTPBasicCredentials | None = Depends(_basic)):
    if not users.exists_any():
        return RedirectResponse("/setup")
    user = _authenticate(creds)
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado",
                            headers={"WWW-Authenticate": "Basic"})
    if user["rol"] != "admin" and user.get("impresora"):
        return RedirectResponse(f"/pantalla/{user['impresora']}")
    return ui.home_page(store.list_printers(), is_admin=(user["rol"] == "admin"))


@app.get("/pantalla/{name}", response_class=HTMLResponse)
def pantalla(name: str, user: dict = Depends(require_user)) -> str:
    _check_pantalla_access(user, name)
    store.ensure_printer(name)
    return ui.pantalla_page(name, show_volver=not (user["rol"] != "admin" and user.get("impresora")))


@app.get("/api/state")
def api_state(_: dict = Depends(require_admin)) -> dict:
    return store.snapshot()


@app.get("/api/state/{name}")
def api_state_one(name: str, user: dict = Depends(require_user)) -> dict:
    _check_pantalla_access(user, name)
    return {"name": name, "history": store.get_history(name)}


@app.post("/api/tickets/{name}/{ticket_id}/estado")
def api_set_estado(name: str, ticket_id: str, payload: dict, user: dict = Depends(require_user)) -> dict:
    _check_pantalla_access(user, name)
    estado = str((payload or {}).get("estado", ""))
    try:
        ok = store.set_estado(name, ticket_id, estado)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ok:
        raise HTTPException(status_code=404, detail="Ticket no encontrado")
    return {"ok": True}


@app.post("/api/tickets/{name}/limpiar")
def api_limpiar(name: str, payload: dict, user: dict = Depends(require_user)) -> dict:
    _check_pantalla_access(user, name)
    ids = (payload or {}).get("ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="Elige qué tickets limpiar")
    return {"borrados": store.borrar_tickets(name, [str(i) for i in ids])}


# ---------- Configuración: solo admin ----------
@app.get("/configuracion", response_class=HTMLResponse)
def configuracion(_: dict = Depends(require_admin)) -> str:
    return ui.CONFIGURACION_PAGE


@app.post("/api/printers")
def api_add_printer(payload: dict, _: dict = Depends(require_admin)) -> dict:
    name = str((payload or {}).get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=400, detail="Falta el nombre")
    store.ensure_printer(name)
    return {"printers": store.list_printers()}


@app.delete("/api/printers/{name}")
def api_delete_printer(name: str, _: dict = Depends(require_admin)) -> dict:
    store.remove_printer(name)
    return {"printers": store.list_printers()}


@app.post("/api/printers/{name}/clear")
def api_clear_history(name: str, _: dict = Depends(require_admin)) -> dict:
    store.clear_history(name)
    return {"ok": True}


@app.post("/api/test")
def api_test(payload: dict, _: dict = Depends(require_admin)) -> dict:
    name = str((payload or {}).get("printer", "")).strip()
    if not name:
        raise HTTPException(status_code=400, detail="Falta el nombre de la impresora")
    store.record_ticket(name, _sample_blocks(name), 1, "prueba")
    return {"ok": True}


def _sample_blocks(printer_name: str) -> list:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return [
        {"type": "text", "text": "TICKET DE PRUEBA", "align": "center", "bold": True, "size": "double"},
        {"type": "text", "text": "print-screen", "align": "center"},
        {"type": "line", "char": "="},
        {"type": "text", "text": f"Impresora: {printer_name}"},
        {"type": "text", "text": f"Fecha:     {now}"},
        {"type": "line"},
        {"type": "row", "left": "2 x Articulo de ejemplo", "right": "20.00", "bold": True},
        {"type": "row", "left": "1 x Otro articulo", "right": "5.50"},
        {"type": "line"},
        {"type": "row", "left": "TOTAL", "right": "25.50", "bold": True},
        {"type": "text", "text": "Acentos: ñ á é í ó ú ¿? ¡!"},
        {"type": "qr", "data": "https://print-screen.local/prueba", "size": 6},
        {"type": "feed", "lines": 1},
        {"type": "text", "text": "Configuracion correcta :)", "align": "center"},
        {"type": "cut"},
    ]


# ---------- Clientes / tokens: solo admin ----------
@app.get("/api/clients")
def api_list_clients(_: dict = Depends(require_admin)) -> dict:
    return {"clients": clients.public()}


@app.post("/api/clients")
def api_save_client(payload: dict, _: dict = Depends(require_admin)) -> dict:
    try:
        clients.save(str((payload or {}).get("name", "")), str((payload or {}).get("token", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"clients": clients.public()}


@app.delete("/api/clients/{name}")
def api_delete_client(name: str, _: dict = Depends(require_admin)) -> dict:
    clients.delete(name)
    return {"clients": clients.public()}


# ---------- Usuarios: solo admin ----------
@app.get("/api/users")
def api_list_users(_: dict = Depends(require_admin)) -> dict:
    return {"users": users.list_users()}


@app.post("/api/users")
def api_create_user(payload: dict, _: dict = Depends(require_admin)) -> dict:
    try:
        u = users.create(
            str((payload or {}).get("username", "")),
            str((payload or {}).get("password", "")),
            rol=str((payload or {}).get("rol", "estandar")),
            nombre=str((payload or {}).get("nombre", "")),
            impresora=(payload or {}).get("impresora") or None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"user": u}


@app.delete("/api/users/{user_id}")
def api_delete_user(user_id: str, _: dict = Depends(require_admin)) -> dict:
    try:
        users.delete(user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"users": users.list_users()}


@app.on_event("startup")
def _startup() -> None:
    for name in store.load_config():
        store.ensure_printer(name)
