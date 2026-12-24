import base64
from collections import defaultdict, deque
import re
import time

from google import genai
from google.genai import types

from app.config import GEMINI_API_KEY, HORAS_TTL_MEMORIA

client = genai.Client(api_key=GEMINI_API_KEY)

MAX_TURNS = 6
TTL_SEGUNDOS = HORAS_TTL_MEMORIA * 3600

chat_histories: dict[str, deque[types.Content]] = defaultdict(
    lambda: deque(maxlen=MAX_TURNS * 2)
)
chat_last_seen: dict[str, float] = {}

MODELO_PRINCIPAL = "gemini-3.5-flash-lite"
REINTENTOS_TEMPORALES = 2


def _sanitizar_salida(texto: str) -> str:
    limpio = re.sub(r"\[PEDIDO_CONFIRMADO\]", "", texto, flags=re.IGNORECASE)
    return limpio.strip()


def _es_error_temporal(exc: Exception) -> bool:
    msg = str(exc).upper()
    return any(
        token in msg
        for token in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "HIGH DEMAND")
    )


def _clave_chat(instance: str, remote_jid: str | None) -> str:
    return f"{instance}:{remote_jid or 'default'}"


def _limpiar_si_expiro(key: str, ahora: float) -> None:
    ultimo = chat_last_seen.get(key)
    if ultimo is not None and (ahora - ultimo) > TTL_SEGUNDOS:
        chat_histories[key].clear()


def generar_respuesta(
    mensaje_usuario: str,
    instrucciones_sistema: str,
    instance: str = "burger_guarico",
    remote_jid: str | None = None,
    imagen_base64: str | None = None,
    imagen_mime: str = "image/jpeg",
) -> str:
    ahora = time.time()
    key = _clave_chat(instance, remote_jid)
    _limpiar_si_expiro(key, ahora)

    historial_previo = list(chat_histories[key])

    parts: list[types.Part] = []
    if imagen_base64:
        try:
            img_bytes = base64.b64decode(imagen_base64)
            parts.append(types.Part.from_bytes(data=img_bytes, mime_type=imagen_mime))
        except Exception as exc:
            print(f"[ERROR IMAGEN] No se pudo decodificar base64: {exc}")

    texto_prompt = mensaje_usuario.strip() or "El cliente envió esta imagen."
    parts.append(types.Part.from_text(text=texto_prompt))

    turno_usuario = types.Content(role="user", parts=parts)
    contents = historial_previo + [turno_usuario]

    config = types.GenerateContentConfig(
        system_instruction=instrucciones_sistema,
        temperature=0.4,
    )

    ultimo_error: Exception | None = None

    for intento in range(REINTENTOS_TEMPORALES + 1):
        try:
            response = client.models.generate_content(
                model=MODELO_PRINCIPAL,
                contents=contents,
                config=config,
            )

            texto_respuesta = (response.text or "").strip()
            if not texto_respuesta:
                return "Disculpa, no pude procesar tu mensaje. ¿Me lo repites?"

            turno_guardado = types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            f"[Imagen enviada] {texto_prompt}"
                            if imagen_base64
                            else texto_prompt
                        )
                    )
                ],
            )
            chat_histories[key].append(turno_guardado)
            chat_histories[key].append(
                types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=texto_respuesta)],
                )
            )
            chat_last_seen[key] = ahora

            return texto_respuesta
        except Exception as exc:
            ultimo_error = exc
            if intento < REINTENTOS_TEMPORALES and _es_error_temporal(exc):
                espera = 1.0 * (intento + 1)
                print(f"[REINTENTO IA] intento {intento + 1} tras {espera}s: {exc}")
                time.sleep(espera)
                continue
            break

    print(f"Error llamando a Gemini: {ultimo_error}")
    return "En este momento tenemos un inconveniente técnico. Escríbenos de nuevo en un minuto."