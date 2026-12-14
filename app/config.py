import os
from dotenv import load_dotenv

load_dotenv()

ID_INSTANCE = os.getenv("ID_INSTANCE", "")
API_TOKEN = os.getenv("API_TOKEN", "")
API_URL = os.getenv("API_URL", "https://7107.api.greenapi.com")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
BOT_ACTIVO = os.getenv("BOT_ACTIVO", "burger_guarico")

# Ajustes internos del motor
SEGUNDOS_MAX_ANTIGUEDAD = int(os.getenv("SEGUNDOS_MAX_ANTIGUEDAD", "120"))
MINUTOS_SILENCIO_HUMANO = int(os.getenv("MINUTOS_SILENCIO_HUMANO", "30"))