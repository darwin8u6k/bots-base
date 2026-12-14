import importlib
import time
import requests
from fastapi import FastAPI, Request
from app.config import (
    API_TOKEN,
    API_URL,
    BOT_ACTIVO,
    ID_INSTANCE,
    MINUTOS_SILENCIO_HUMANO,
    SEGUNDOS_MAX_ANTIGUEDAD,
)
from app.ia import generar_respuesta

app = FastAPI(title="Motor Base de Chatbots")

bot_modulo = importlib.import_module(f"bots.{BOT_ACTIVO}")

# Guarda {chat_id: timestamp_hasta_cuando_silenciar}
chats_silenciados: dict[str, float] = {}


def enviar_whatsapp(chat_id: str, texto: str) -> None:
    url = f"{API_URL}/waInstance{ID_INSTANCE}/sendMessage/{API_TOKEN}"
    payload = {"chatId": chat_id, "message": texto}
    try:
        resp = requests.post(url, json=payload, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        print(f"Error enviando mensaje por Green API: {e}")


def esta_silenciado_por_humano(chat_id: str) -> bool:
    hasta = chats_silenciados.get(chat_id)
    if not hasta:
        return False
    if time.time() < hasta:
        return True
    # Si ya pasó el tiempo de silencio, limpiamos el registro
    del chats_silenciados[chat_id]
    return False


@app.get("/")
def estado_servidor():
    return {"status": "online", "bot_activo": bot_modulo.NOMBRE_BOT}


@app.post("/webhook")
async def recibir_webhook(request: Request):
    data = await request.json()
    tipo_webhook = data.get("typeWebhook")

    sender_data = data.get("senderData", {})
    chat_id = sender_data.get("chatId", "")

    if not chat_id or chat_id.endswith("@g.us"):
        return {"status": "ignored_group"}

    # 1. Si el dueño/humano envía un mensaje a un chat, silenciamos el bot ahí un rato
    if tipo_webhook == "outgoingMessageReceived":
        chats_silenciados[chat_id] = time.time() + (MINUTOS_SILENCIO_HUMANO * 60)
        print(f"[Silencio humano] {chat_id} pausado por {MINUTOS_SILENCIO_HUMANO} min")
        return {"status": "human_takeover_recorded"}

    if tipo_webhook != "incomingMessageReceived":
        return {"status": "ignored_event"}

    # 2. Ignorar mensajes viejos o acumulados de cola
    timestamp_msg = data.get("timestamp")
    if timestamp_msg:
        antiguedad = time.time() - float(timestamp_msg)
        if antiguedad > SEGUNDOS_MAX_ANTIGUEDAD:
            print(f"[Mensaje viejo ignorado] {chat_id} (antigüedad: {int(antiguedad)}s)")
            return {"status": "ignored_old_message"}

    # 3. Revisar si el humano tomó este chat recientemente
    if esta_silenciado_por_humano(chat_id):
        print(f"[Ignorado por silencio humano] {chat_id}")
        return {"status": "ignored_human_active"}

    # 4. Filtro de lista blanca si está configurada en el bot
    permitidos = getattr(bot_modulo, "CHATS_PERMITIDOS", set())
    if permitidos and chat_id not in permitidos:
        print(f"[Ignorado chat no autorizado] {chat_id}")
        return {"status": "ignored_chat"}

    # 5. Filtro de lista negra si está configurada en el bot
    restringidos = getattr(bot_modulo, "CHATS_RESTRINGIDOS", set())
    if restringidos and chat_id in restringidos:
        print(f"[Ignorado chat restringido] {chat_id}")
        return {"status": "ignored_chat"}

    message_data = data.get("messageData", {})
    if message_data.get("typeMessage") == "textMessage":
        texto_recibido = message_data.get("textMessageData", {}).get("textMessage", "")
        print(f"[{bot_modulo.NOMBRE_BOT}] {chat_id}: {texto_recibido}")

        respuesta = generar_respuesta(texto_recibido, bot_modulo.INSTRUCCIONES_SISTEMA)
        enviar_whatsapp(chat_id, respuesta)

    return {"status": "ok"}