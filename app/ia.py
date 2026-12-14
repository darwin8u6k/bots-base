from google import genai
from google.genai import types
from app.config import GEMINI_API_KEY

client = genai.Client(api_key=GEMINI_API_KEY)


def generar_respuesta(mensaje_usuario: str, instrucciones_sistema: str) -> str:
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=mensaje_usuario,
            config=types.GenerateContentConfig(
                system_instruction=instrucciones_sistema,
                temperature=0.4,
            ),
        )
        return response.text or "Disculpa, no pude procesar tu mensaje. ¿Me lo repites?"
    except Exception as e:
        print(f"Error llamando a Gemini: {e}")
        return "En este momento tenemos un inconveniente técnico. Escríbenos de nuevo en un minuto."