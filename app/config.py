import os
from dotenv import load_dotenv

load_dotenv()

ID_INSTANCE = os.getenv("ID_INSTANCE", "")
API_TOKEN = os.getenv("API_TOKEN", "")
API_URL = os.getenv("API_URL", "https://7107.api.greenapi.com")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
BOT_ACTIVO = os.getenv("BOT_ACTIVO", "burger_guarico")

# Evolution API
EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_SEND_ENABLED = os.getenv("EVOLUTION_SEND_ENABLED", "false").lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Seguridad Webhook y Monitoreo Telegram
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# Tasa automática (con caché y respaldo manual)
TASA_API_URL = os.getenv("TASA_API_URL", "")
TASA_CACHE_SEGUNDOS = int(os.getenv("TASA_CACHE_SEGUNDOS", "3600"))

# Ajustes internos del motor
SEGUNDOS_MAX_ANTIGUEDAD = int(os.getenv("SEGUNDOS_MAX_ANTIGUEDAD", "120"))
MINUTOS_SILENCIO_HUMANO = int(os.getenv("MINUTOS_SILENCIO_HUMANO", "30"))
HORAS_TTL_MEMORIA = int(os.getenv("HORAS_TTL_MEMORIA", "24"))

# Matriz de planes SaaS (Basic / Plus / Pro)
PLAN_FEATURES: dict[str, set[str]] = {
    "basic": set(),
    "plus": {"ai"},
    "pro": {"ai", "sheets", "alerts", "human_silence", "anti_spam", "dedup_orders"},
}

TENANTS = {
    "burger_guarico": {
        "plan": os.getenv("BURGER_GUARICO_PLAN", "pro").lower(),
        "spreadsheet_name": "Pedidos - Burger Guárico (Plantilla Bot)",
        "worksheet_name": "Pedidos",
        "prefijo_ticket": "BG",
        "admin_jid": os.getenv("BURGER_GUARICO_ADMIN_JID", ""),
        "validacion_pago_manual": True,
        "tasa_bs": float(os.getenv("BURGER_GUARICO_TASA_BS", "0") or 0),
        "tasa_api_url": os.getenv("BURGER_GUARICO_TASA_API_URL", TASA_API_URL),
        "costo_delivery_usd": float(os.getenv("BURGER_GUARICO_DELIVERY_USD", "1.5") or 1.5),
        "delivery_gratis": False,
        "zona_horaria": "America/Caracas",
        "horario_texto": "Martes a Domingo de 5:00 PM a 11:00 PM",
        "dias_abiertos": [1, 2, 3, 4, 5, 6],  # 0=Lunes ... 6=Domingo
        "hora_apertura": 17,  # 5:00 PM
        "hora_cierre": 23,    # 11:00 PM
    },
}


def get_tenant(instance: str | None) -> dict:
    if instance and instance in TENANTS:
        return TENANTS[instance]
    return TENANTS["burger_guarico"]


def tenant_has_feature(tenant: dict, feature: str) -> bool:
    plan = str(tenant.get("plan", "basic")).lower()
    features = PLAN_FEATURES.get(plan, set())
    return feature in features


def get_tenant_delivery_usd(tenant: dict) -> float:
    if tenant.get("delivery_gratis"):
        return 0.0
    try:
        return max(0.0, float(tenant.get("costo_delivery_usd", 0.0) or 0.0))
    except (TypeError, ValueError):
        return 0.0