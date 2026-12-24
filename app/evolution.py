import httpx

from app.config import (
    API_TOKEN,
    API_URL,
    EVOLUTION_API_KEY,
    EVOLUTION_API_URL,
    EVOLUTION_SEND_ENABLED,
    ID_INSTANCE,
)


def _normalizar_chat_id_greenapi(remote_jid: str) -> str:
    if "@" in remote_jid:
        numero, dominio = remote_jid.split("@", 1)
        if dominio == "g.us":
            return f"{numero}@g.us"
        return f"{numero}@c.us"
    return f"{remote_jid}@c.us"


def enviar_texto_whatsapp(instance: str, remote_jid: str, texto: str) -> bool:
    if not EVOLUTION_SEND_ENABLED:
        return False

    texto_limpio = (texto or "").strip()
    if not texto_limpio or not remote_jid or remote_jid.endswith("@g.us"):
        return False

    numero = remote_jid.split("@")[0]
    evo_error: Exception | None = None

    # Ruta principal: Evolution API
    if EVOLUTION_API_URL and EVOLUTION_API_KEY:
        url = f"{EVOLUTION_API_URL.rstrip('/')}/message/sendText/{instance}"
        headers = {
            "apikey": EVOLUTION_API_KEY,
            "Content-Type": "application/json; charset=utf-8",
        }
        payload = {
            "number": numero,
            "text": texto_limpio,
        }
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
            return True
        except httpx.HTTPError as exc:
            evo_error = exc

    # Respaldo automático: Green API
    if API_URL and ID_INSTANCE and API_TOKEN and "greenapi.com" in API_URL:
        url = f"{API_URL.rstrip('/')}/waInstance{ID_INSTANCE}/sendMessage/{API_TOKEN}"
        payload = {
            "chatId": _normalizar_chat_id_greenapi(remote_jid),
            "message": texto_limpio,
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
        return True

    if evo_error is not None:
        raise evo_error

    return False