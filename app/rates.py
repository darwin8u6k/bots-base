from decimal import Decimal, ROUND_HALF_UP
import time
import httpx

from app.config import TASA_API_URL, TASA_CACHE_SEGUNDOS

_cache_tasa: dict[str, tuple[float, float]] = {}


def _extraer_tasa(data: object) -> float | None:
    if not isinstance(data, dict):
        return None
    candidatos = [
        data.get("promedio"),
        data.get("rate"),
        data.get("price"),
        data.get("valor"),
        data.get("current", {}).get("usd") if isinstance(data.get("current"), dict) else None,
        data.get("tasas", {}).get("USD") if isinstance(data.get("tasas"), dict) else None,
    ]
    for c in candidatos:
        if isinstance(c, (int, float)) and not isinstance(c, bool) and c > 0:
            return float(c)
    return None


def obtener_tasa_bs(tenant: dict) -> float:
    """Obtiene la tasa Bs./USD con caché TTL y respaldo a la tasa del tenant."""
    tasa_fallback = float(tenant.get("tasa_bs") or 0.0)
    url = (tenant.get("tasa_api_url") or TASA_API_URL or "").strip()
    cache_key = url or f"tenant:{tenant.get('spreadsheet_name', 'default')}"

    ahora = time.time()
    cached = _cache_tasa.get(cache_key)
    if cached:
        valor_cache, expira_en = cached
        if ahora < expira_en:
            return valor_cache

    if url:
        try:
            with httpx.Client(timeout=6.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
                tasa_nueva = _extraer_tasa(resp.json())

            if tasa_nueva is not None:
                _cache_tasa[cache_key] = (tasa_nueva, ahora + TASA_CACHE_SEGUNDOS)
                return tasa_nueva
        except Exception as exc:
            print(f"[TASA AUTO FALLO] Usando respaldo: {exc}")

    if cached:
        return cached[0]
    return tasa_fallback


def calcular_totales(
    subtotal_usd: float,
    tipo_entrega: str,
    costo_delivery_usd: float,
    tasa_bs: float,
) -> dict:
    subtotal = Decimal(str(subtotal_usd or 0))
    es_delivery = tipo_entrega.strip().lower() == "delivery"
    delivery = Decimal(str(costo_delivery_usd or 0)) if es_delivery else Decimal("0")

    total_usd = (subtotal + delivery).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    tasa = Decimal(str(tasa_bs or 0))
    total_bs = (
        (total_usd * tasa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if tasa > 0
        else None
    )

    return {
        "delivery_usd": float(delivery),
        "total_usd": float(total_usd),
        "tasa_bs": float(tasa),
        "total_bs": float(total_bs) if total_bs is not None else None,
    }