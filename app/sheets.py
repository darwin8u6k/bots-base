from datetime import datetime
import os
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _get_worksheet(spreadsheet_name: str, worksheet_name: str = "Pedidos"):
    creds_path = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    creds = Credentials.from_service_account_file(creds_path, scopes=SCOPES)
    client = gspread.authorize(creds)
    return client.open(spreadsheet_name).worksheet(worksheet_name)


def registrar_pedido(
    spreadsheet_name: str,
    cliente: str,
    telefono: str,
    pedido: str,
    tipo_entrega: str,
    direccion: str,
    total: float,
    metodo_pago: str,
    estado: str = "Pendiente",
    worksheet_name: str = "Pedidos",
    prefijo_ticket: str = "BG",
) -> tuple[int, str]:
    sheet = _get_worksheet(spreadsheet_name, worksheet_name)
    col_b = sheet.col_values(2)
    proxima_fila = max(len(col_b) + 1, 8)
    ticket_id = f"{prefijo_ticket}-{proxima_fila:03d}"

    ahora = datetime.now()
    fila = [
        ahora.strftime("%Y-%m-%d"),
        ahora.strftime("%H:%M"),
        cliente,
        telefono,
        f"[{ticket_id}] {pedido}",
        tipo_entrega,
        direccion,
        float(total),
        metodo_pago,
        estado,
    ]

    sheet.update(f"B{proxima_fila}:K{proxima_fila}", [fila])
    return proxima_fila, ticket_id