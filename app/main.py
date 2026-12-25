from collections import defaultdict, deque
from datetime import datetime
import hashlib
import hmac
import json
import re
import time
import traceback
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import (
    MINUTOS_SILENCIO_HUMANO,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TENANTS,
    WEBHOOK_SECRET,
    get_tenant,
    get_tenant_delivery_usd,
    tenant_has_feature,
)
from app.evolution import enviar_texto_whatsapp
from app.ia import generar_respuesta
from app.rates import calcular_totales, obtener_tasa_bs
from app.sheets import registrar_pedido
import bots.burger_guarico

app = FastAPI()

RATE_LIMIT_MAX = 8
RATE_LIMIT_WINDOW_SEC = 60
user_timestamps: dict[str, deque[float]] = defaultdict(deque)

seen_message_ids: deque[str] = deque(maxlen=2000)
seen_message_set: set[str] = set()

silencio_humano_hasta: dict[str, float] = {}

PEDIDO_DEDUP_WINDOW_SEC = 600
pedidos_recientes: dict[str, float] = {}

TELEGRAM_COOLDOWN_SEC = 300
ultima_alerta_telegram: dict[str, float] = {}


def _notificar_telegram(instance: str, mensaje: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    ahora = time.time()
    ultimo = ultima_alerta_telegram.get(instance, 0.0)
    if (ahora - ultimo) < TELEGRAM_COOLDOWN_SEC:
        return
    ultima_alerta_telegram[instance] = ahora

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        with httpx.Client(timeout=8.0) as client:
            client.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": mensaje})
    except Exception as exc:
        print(f"[ERROR TELEGRAM] {exc}")


def _clave_chat(instance: str, remote_jid: str) -> str:
    return f"{instance}:{remote_jid}"


def is_rate_limited(key: str, now: float | None = None) -> bool:
    ts = now if now is not None else time.time()
    q = user_timestamps[key]
    while q and (ts - q[0]) > RATE_LIMIT_WINDOW_SEC:
        q.popleft()
    if len(q) >= RATE_LIMIT_MAX:
        return True
    q.append(ts)
    return False


def is_duplicate_message(msg_id: str | None) -> bool:
    if not msg_id:
        return False
    if msg_id in seen_message_set:
        return True
    if len(seen_message_ids) == seen_message_ids.maxlen:
        oldest = seen_message_ids.popleft()
        seen_message_set.discard(oldest)
    seen_message_ids.append(msg_id)
    seen_message_set.add(msg_id)
    return False


def _en_silencio_humano(instance: str, remote_jid: str) -> bool:
    key = _clave_chat(instance, remote_jid)
    hasta = silencio_humano_hasta.get(key)
    if not hasta:
        return False
    if time.time() < hasta:
        return True
    silencio_humano_hasta.pop(key, None)
    return False


def _activar_silencio_humano(instance: str, remote_jid: str) -> None:
    key = _clave_chat(instance, remote_jid)
    silencio_humano_hasta[key] = time.time() + (MINUTOS_SILENCIO_HUMANO * 60)


def _es_pedido_duplicado(instance: str, remote_jid: str, pedido_texto: str) -> bool:
    ahora = time.time()
    expirados = [
        h for h, ts in pedidos_recientes.items() if (ahora - ts) > PEDIDO_DEDUP_WINDOW_SEC
    ]
    for h in expirados:
        pedidos_recientes.pop(h, None)

    firma = f"{instance}:{remote_jid}:{pedido_texto.lower().strip()}"
    digest = hashlib.sha256(firma.encode("utf-8")).hexdigest()
    if digest in pedidos_recientes:
        return True
    pedidos_recientes[digest] = ahora
    return False


def _normalizar_jid(jid: str) -> str:
    if "@" not in jid:
        return jid
    numero, dominio = jid.split("@", 1)
    if dominio in ("s.whatsapp.net", "c.us"):
        return f"{numero}@c.us"
    return jid


def _jid_en_conjunto(remote_jid: str, conjunto: set[str]) -> bool:
    if not conjunto:
        return False
    normalizado = _normalizar_jid(remote_jid)
    return remote_jid in conjunto or normalizado in conjunto


def _esta_abierto(tenant: dict) -> bool:
    tz_name = tenant.get("zona_horaria", "America/Caracas")
    try:
        ahora = datetime.now(ZoneInfo(tz_name))
    except Exception:
        ahora = datetime.now()

    dias_abiertos = tenant.get("dias_abiertos", [0, 1, 2, 3, 4, 5, 6])
    apertura = int(tenant.get("hora_apertura", 0))
    cierre = int(tenant.get("hora_cierre", 24))
    return (ahora.weekday() in dias_abiertos) and (apertura <= ahora.hour < cierre)


def _construir_instrucciones(
    instrucciones_base: str, tenant: dict, abierto: bool, tasa_bs: float
) -> str:
    horario = tenant.get("horario_texto", "")
    delivery = get_tenant_delivery_usd(tenant)
    validacion_manual = tenant.get("validacion_pago_manual", True)

    estado_horario = (
        "🟢 *¡Estamos abiertos!* Listos para preparar tu pedido."
        if abierto
        else "🌙 *Ahorita estamos cerrados*, pero igual te anoto tu pre-pedido para tenerlo listo."
    )

    tasa_txt = (
        f"{tasa_bs:.2f} Bs./USD (calculada en código; úsala exactamente así si piden bolívares)."
        if tasa_bs > 0
        else "no configurada (indica que consultarás la tasa al confirmar)."
    )

    extras = f"""
Estilo y formato en WhatsApp (aplícalo siempre):
- Tono cálido, cercano y con sabor local (sin exagerar ni sonar robótico). Usa emojis naturales para que dé ganas de pedir 🍔🔥.
- Bienvenida: saluda con alegría, preséntate como el asistente de Burger Guárico y antoja un poco antes de mostrar opciones.
- Horario: preséntalo siempre ordenado y bonito, por ejemplo:
  🕒 *Horario:* {horario}
  {estado_horario}
- Datos del pedido: NUNCA los pidas todos en un bloque pegado. Pídelos en viñetas limpias y con espacio:
  • 👤 *Nombre*
  • 🛵 *Entrega* (Delivery o Retiro en local)
  • 📍 *Dirección* (si es delivery)
  • 💳 *Método de pago*
- Delivery referencial: ${delivery:.2f} (súmalo solo si piden Delivery y consultan el total antes de confirmar).
- Tasa de referencia actual: {tasa_txt}
- Fotos / Pago Móvil: si mandan capture, revisa monto, referencia y banco; si se ve borroso, pide otra foto con buena onda.
- Validación de pago: {"el equipo humano revisará manualmente el pago." if validacion_manual else "confirma los datos recibidos."}
- Soporte: si piden encargado o reportan un problema grave, añade al final en una línea aparte: [SOPORTE_HUMANO]
""".strip()
    return f"{instrucciones_base}\n\n{extras}"

def _extraer_detalle_pedido(
    respuesta_ia: str,
    telefono: str,
    texto_usuario: str,
) -> tuple[str, str | None, bool]:
    requiere_soporte = "[SOPORTE_HUMANO]" in respuesta_ia
    texto = respuesta_ia.replace("[SOPORTE_HUMANO]", "").strip()

    if "[PEDIDO_CONFIRMADO]" in texto:
        partes = texto.split("[PEDIDO_CONFIRMADO]", 1)
        limpia = partes[0].strip()
        detalle = partes[1].strip()
        detalle = re.sub(
            r"^```(?:json)?\s*|\s*```$", "", detalle, flags=re.IGNORECASE
        ).strip()

        match = re.search(r"\{.*\}", detalle, flags=re.DOTALL)
        if match:
            candidato = match.group(0)
            try:
                data_pedido = json.loads(candidato)
                data_pedido.setdefault("telefono", telefono)
                return limpia, json.dumps(data_pedido, ensure_ascii=False), requiere_soporte
            except json.JSONDecodeError:
                return limpia, candidato, requiere_soporte
        return limpia, detalle or texto_usuario, requiere_soporte

    if re.search(r"\bpedido\s+confirmado\b", texto, flags=re.IGNORECASE):
        fallback = json.dumps(
            {
                "cliente": "",
                "telefono": telefono,
                "items": texto_usuario,
                "tipo_entrega": "",
                "direccion": "",
                "subtotal": 0,
                "pago": "",
                "nota": "confirmado_sin_marcador",
            },
            ensure_ascii=False,
        )
        return texto, fallback, requiere_soporte

    return texto, None, requiere_soporte


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "tenants": {
            name: cfg.get("plan", "basic") for name, cfg in TENANTS.items()
        },
    }


@app.post("/webhook/evolution")
async def webhook_evolution(request: Request):
    # Bypass temporal para pruebas locales en Evolution Manager.
    # Cambiar a False antes de desplegar en VPS / producción.
    skip_auth = True
    if WEBHOOK_SECRET and not skip_auth:
        provided = (
            request.headers.get("x-webhook-secret")
            or request.headers.get("apikey")
            or ""
        ).strip()
        if not hmac.compare_digest(provided, WEBHOOK_SECRET.strip()):
            return JSONResponse(status_code=401, content={"status": "unauthorized"})

    raw_body = await request.body()
    if not raw_body:
        return {"status": "empty"}

    try:
        payload = json.loads(raw_body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return JSONResponse(
            status_code=200,
            content={"status": "invalid_json"},
            media_type="application/json; charset=utf-8",
        )

    if not isinstance(payload, dict):
        return JSONResponse(
            status_code=200,
            content={"status": "invalid_payload"},
            media_type="application/json; charset=utf-8",
        )

    event = (payload.get("event") or "").lower()
    raw_data = payload.get("data")
    if isinstance(raw_data, list):
        data = raw_data[0] if (raw_data and isinstance(raw_data[0], dict)) else {}
    elif isinstance(raw_data, dict):
        data = raw_data
    else:
        data = {}

    instance = (
        payload.get("instance")
        or data.get("instance")
        or "burger_guarico"
    )
    tenant = get_tenant(instance)

    if event == "connection.update":
        estado = (data.get("state") or "").lower()
        if estado in ("close", "loggedout", "refused") and tenant_has_feature(tenant, "alerts"):
            _notificar_telegram(
                instance,
                f"⚠️ WhatsApp desconectado en instancia: {instance}\nEstado: {estado}\nRevisa Evolution API para re-escanear QR si hace falta.",
            )
        return {"status": "connection_update_received", "state": estado}

    key = data.get("key") if isinstance(data.get("key"), dict) else {}
    remote_jid = str(key.get("remoteJid") or "")
    msg_id = key.get("id")

    if key.get("fromMe") or remote_jid.endswith("@g.us"):
        return {"status": "ignored"}

    if _jid_en_conjunto(remote_jid, bots.burger_guarico.CHATS_RESTRINGIDOS):
        return {"status": "restricted"}
    if bots.burger_guarico.CHATS_PERMITIDOS and not _jid_en_conjunto(
        remote_jid, bots.burger_guarico.CHATS_PERMITIDOS
    ):
        return {"status": "not_allowed"}

    if is_duplicate_message(msg_id):
        return {"status": "duplicate"}

    if tenant_has_feature(tenant, "human_silence") and _en_silencio_humano(instance, remote_jid):
        return {"status": "human_silence"}

    chat_key = _clave_chat(instance, remote_jid)
    if remote_jid and tenant_has_feature(tenant, "anti_spam") and is_rate_limited(chat_key):
        msg_limite = "Estoy procesando tus mensajes anteriores, escríbeme en un momento."
        try:
            enviar_texto_whatsapp(instance, remote_jid, msg_limite)
        except Exception as exc:
            print(f"[ERROR EVOLUTION] [{instance}] {remote_jid}: {exc}")
        return JSONResponse(
            content={
                "status": "rate_limited",
                "from": remote_jid.split("@")[0],
                "respuesta": msg_limite,
            },
            media_type="application/json; charset=utf-8",
        )

    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    telefono = remote_jid.split("@")[0]

    if not tenant_has_feature(tenant, "ai"):
        return JSONResponse(
            content={
                "status": "basic_plan_no_ai",
                "instance": instance,
                "from": telefono,
                "plan": tenant.get("plan", "basic"),
            },
            media_type="application/json; charset=utf-8",
        )

    if "audioMessage" in message:
        msg_audio = (
            "¡Disculpa! Por ahora no puedo escuchar notas de audio 😅. "
            "¿Me escribes tu pedido por texto, por favor?"
        )
        try:
            enviar_texto_whatsapp(instance, remote_jid, msg_audio)
        except Exception as exc:
            print(f"[ERROR EVOLUTION] [{instance}] {telefono}: {exc}")
        return JSONResponse(
            content={
                "status": "audio_rejected",
                "from": telefono,
                "respuesta": msg_audio,
            },
            media_type="application/json; charset=utf-8",
        )

    imagen_base64 = None
    imagen_mime = "image/jpeg"
    caption = ""
    if "imageMessage" in message and isinstance(message.get("imageMessage"), dict):
        img_msg = message.get("imageMessage") or {}
        caption = (img_msg.get("caption") or "").strip()
        imagen_mime = img_msg.get("mimetype") or "image/jpeg"
        imagen_base64 = (
            img_msg.get("base64")
            or data.get("base64")
            or payload.get("base64")
        )

    ext_msg = message.get("extendedTextMessage") if isinstance(message.get("extendedTextMessage"), dict) else {}
    texto = (
        message.get("conversation")
        or ext_msg.get("text")
        or caption
        or ""
    ).strip()

    if not texto and not imagen_base64:
        return {"status": "empty"}

    abierto = _esta_abierto(tenant)
    tasa_bs = obtener_tasa_bs(tenant)
    instrucciones = _construir_instrucciones(
        bots.burger_guarico.INSTRUCCIONES_SISTEMA, tenant, abierto, tasa_bs
    )

    try:
        respuesta_ia = generar_respuesta(
            mensaje_usuario=texto,
            instrucciones_sistema=instrucciones,
            instance=instance,
            remote_jid=remote_jid,
            imagen_base64=imagen_base64,
            imagen_mime=imagen_mime,
        )
    except Exception as exc:
        print(f"[ERROR IA] [{instance}] {telefono}: {exc}")
        msg_error = "Tuve un inconveniente momentáneo, por favor intenta de nuevo."
        try:
            enviar_texto_whatsapp(instance, remote_jid, msg_error)
        except Exception as send_exc:
            print(f"[ERROR EVOLUTION] [{instance}] {telefono}: {send_exc}")
        return JSONResponse(
            status_code=200,
            content={
                "status": "error_ia",
                "from": telefono,
                "respuesta": msg_error,
            },
            media_type="application/json; charset=utf-8",
        )

    respuesta_limpia, detalle_pedido, requiere_soporte = _extraer_detalle_pedido(
        respuesta_ia=respuesta_ia,
        telefono=telefono,
        texto_usuario=texto,
    )
    pedido_registrado = False
    ticket_id = None
    admin_jid = tenant.get("admin_jid", "")
    delivery_usd = get_tenant_delivery_usd(tenant)

    if detalle_pedido is not None:
        try:
            spreadsheet_name = str(tenant.get("spreadsheet_name"))
            worksheet_name = str(tenant.get("worksheet_name", "Pedidos"))
            prefijo_ticket = str(tenant.get("prefijo_ticket", "BG"))

            try:
                datos = (
                    json.loads(detalle_pedido)
                    if isinstance(detalle_pedido, str)
                    else dict(detalle_pedido)
                )
            except json.JSONDecodeError:
                datos = {"items": str(detalle_pedido)}

            pedido_str = str(
                datos.get("items") or datos.get("pedido") or texto
            ).strip()

            duplicado = (
                tenant_has_feature(tenant, "dedup_orders")
                and _es_pedido_duplicado(instance, remote_jid, pedido_str)
            )

            if duplicado:
                print(f"[PEDIDO DUPLICADO IGNORADO] [{instance}] {telefono}: {pedido_str}")
            else:
                cliente_val = str(datos.get("cliente") or "Sin nombre").strip()
                direccion_val = str(datos.get("direccion") or "").strip()
                tipo_entrega_val = str(
                    datos.get("tipo_entrega")
                    or ("Delivery" if direccion_val else "Retiro en local")
                ).strip()
                pago_val = str(
                    datos.get("pago") or datos.get("metodo_pago") or "Por confirmar"
                ).strip()

                total_raw = datos.get("subtotal", datos.get("total", 0))
                try:
                    subtotal_val = float(total_raw or 0)
                except (TypeError, ValueError):
                    subtotal_val = 0.0

                totales = calcular_totales(
                    subtotal_usd=subtotal_val,
                    tipo_entrega=tipo_entrega_val,
                    costo_delivery_usd=delivery_usd,
                    tasa_bs=tasa_bs,
                )
                total_val = totales["total_usd"]
                total_bs = totales["total_bs"]

                estado_val = (
                    "Pendiente"
                    if abierto
                    else "Pre-pedido (Fuera de horario)"
                )

                if tenant_has_feature(tenant, "sheets"):
                    _, ticket_id = registrar_pedido(
                        spreadsheet_name=spreadsheet_name,
                        cliente=cliente_val,
                        telefono=str(datos.get("telefono") or telefono).strip(),
                        pedido=pedido_str,
                        tipo_entrega=tipo_entrega_val,
                        direccion=direccion_val or "No especificada",
                        total=total_val,
                        metodo_pago=pago_val,
                        estado=estado_val,
                        worksheet_name=worksheet_name,
                        prefijo_ticket=prefijo_ticket,
                    )
                    pedido_registrado = True

                linea_bs = (
                    f"\n💵 Total ref.: *${total_val:.2f}* | Bs. *{total_bs:.2f}* (tasa {tasa_bs:.2f})"
                    if total_bs is not None
                    else f"\n💵 Total ref.: *${total_val:.2f}*"
                )
                if ticket_id:
                    respuesta_limpia = (
                        f"{respuesta_limpia}{linea_bs}\n"
                        f"🧾 Ticket de orden: *#{ticket_id}*"
                    )
                else:
                    respuesta_limpia = f"{respuesta_limpia}{linea_bs}"

                if admin_jid and tenant_has_feature(tenant, "alerts"):
                    bs_admin = f" (Bs. {total_bs:.2f})" if total_bs is not None else ""
                    ticket_txt = f" #{ticket_id}" if ticket_id else ""
                    alerta = (
                        f"🚨 *Nuevo {'Pedido' if abierto else 'Pre-pedido'}{ticket_txt}*\n"
                        f"Cliente: {cliente_val}\n"
                        f"Pedido: {pedido_str}\n"
                        f"Entrega: {tipo_entrega_val} ({direccion_val or 'Local'})\n"
                        f"Total: ${total_val:.2f}{bs_admin} | Pago: {pago_val}\n"
                        f"Chat: https://wa.me/{telefono}"
                    )
                    try:
                        enviar_texto_whatsapp(instance, admin_jid, alerta)
                    except Exception as exc:
                        print(f"[ERROR ALERTA ADMIN] {exc}")

                if tenant_has_feature(tenant, "human_silence"):
                    _activar_silencio_humano(instance, remote_jid)

        except Exception as exc:
            print(f"[ERROR SHEETS] [{instance}] {telefono}: {exc}")
            traceback.print_exc()

    elif requiere_soporte:
        if admin_jid and tenant_has_feature(tenant, "alerts"):
            alerta_soporte = (
                f"⚠️ *Solicitud de atención humana*\n"
                f"Cliente: https://wa.me/{telefono}\n"
                f"Último mensaje: {texto}"
            )
            try:
                enviar_texto_whatsapp(instance, admin_jid, alerta_soporte)
            except Exception as exc:
                print(f"[ERROR ALERTA SOPORTE] {exc}")
        if tenant_has_feature(tenant, "human_silence"):
            _activar_silencio_humano(instance, remote_jid)

    enviado_whatsapp = False
    try:
        enviado_whatsapp = enviar_texto_whatsapp(
            instance=instance,
            remote_jid=remote_jid,
            texto=respuesta_limpia,
        )
    except Exception as exc:
        print(f"[ERROR EVOLUTION] [{instance}] {telefono}: {exc}")
        traceback.print_exc()

    print(f"[{instance}] {telefono}: {respuesta_limpia}")

    return JSONResponse(
        content={
            "status": "ok",
            "instance": instance,
            "from": telefono,
            "plan": tenant.get("plan", "basic"),
            "ticket_id": ticket_id,
            "pedido_registrado": pedido_registrado,
            "enviado_whatsapp": enviado_whatsapp,
        },
        media_type="application/json; charset=utf-8",
    )