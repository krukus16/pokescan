
import os
import re
import uuid
import sqlite3
import requests
import pytesseract

from PIL import Image, ImageOps, ImageEnhance
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# =========================
# USTAWIENIA
# =========================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "pokescan.db")
INDEX_PATH = os.path.join(BASE_DIR, "index.html")

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = FastAPI(title="PokéScan", version="3.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount(
    "/uploads",
    StaticFiles(directory=UPLOAD_DIR),
    name="uploads"
)

# =========================
# BAZA DANYCH
# =========================

def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_database():
    with get_connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                set_name TEXT DEFAULT '',
                image TEXT DEFAULT '',
                price REAL DEFAULT 0
            )
        """)


init_database()

# =========================
# MODELE
# =========================

class CollectionCard(BaseModel):
    name: str
    set_name: str = ""
    image: str = ""
    price: float = 0


# =========================
# STRONA GŁÓWNA
# =========================

@app.get("/")
def home():
    if not os.path.exists(INDEX_PATH):
        raise HTTPException(
            status_code=500,
            detail="Nie znaleziono pliku index.html"
        )

    return FileResponse(INDEX_PATH)


@app.get("/api/status")
def status():
    return {
        "success": True,
        "app": "PokéScan",
        "version": "3.0",
        "status": "online"
    }


# =========================
# ZAPIS ZDJĘCIA
# =========================

def save_image(file: UploadFile):
    extension = os.path.splitext(file.filename or "")[1].lower()

    if extension not in [".jpg", ".jpeg", ".png", ".webp"]:
        extension = ".jpg"

    filename = str(uuid.uuid4()) + extension
    filepath = os.path.join(UPLOAD_DIR, filename)

    with open(filepath, "wb") as image_file:
        image_file.write(file.file.read())

    return filename, filepath


@app.post("/api/upload")
def upload_image(file: UploadFile = File(...)):
    filename, filepath = save_image(file)

    return {
        "success": True,
        "image": "/uploads/" + filename,
        "message": "Zdjęcie zapisane"
    }


# =========================
# ROZPOZNAWANIE KART
# =========================

def read_card_text(filepath):
    image = Image.open(filepath)
    image = ImageOps.exif_transpose(image)
    image = image.convert("L")

    image = ImageEnhance.Contrast(image).enhance(2)
    image = image.resize(
        (image.width * 2, image.height * 2)
    )

    text = pytesseract.image_to_string(
        image,
        lang="eng",
        config="--psm 6"
    )

    return text


def search_pokemon_card(name):
    try:
        response = requests.get(
            "https://api.pokemontcg.io/v2/cards",
            params={
                "q": f'name:"{name}"',
                "pageSize": 5
            },
            timeout=15
        )

        response.raise_for_status()
        data = response.json().get("data", [])

        results = []

        for card in data:
            images = card.get("images", {})
            card_set = card.get("set", {})

            results.append({
                "id": card.get("id"),
                "name": card.get("name", "Unknown"),
                "set_name": card_set.get("name", ""),
                "image": images.get("large") or images.get("small", ""),
                "price": None
            })

        return results

    except requests.RequestException:
        return []


@app.post("/api/scan")
def scan_card(file: UploadFile = File(...)):
    filename, filepath = save_image(file)

    try:
        ocr_text = read_card_text(filepath)
    except Exception:
        return {
            "success": False,
            "message": "Nie udało się odczytać zdjęcia",
            "image": "/uploads/" + filename,
            "cards": []
        }

    lines = [
        re.sub(r"[^a-zA-Z0-9 '\-]", "", line).strip()
        for line in ocr_text.splitlines()
    ]

    candidates = []

    for line in lines:
        if len(line) >= 3 and line.lower() not in [
            "pokemon",
            "basic",
            "stage",
            "trainer"
        ]:
            candidates.append(line)

    cards = []

    for candidate in candidates[:8]:
        cards = search_pokemon_card(candidate)

        if cards:
            break

    return {
        "success": True,
        "detected_name": cards[0]["name"] if cards else None,
        "ocr_text": ocr_text,
        "image": "/uploads/" + filename,
        "cards": cards,
        "message": "Znaleziono możliwe karty" if cards else "Nie rozpoznano karty"
    }


# =========================
# WYSZUKIWANIE
# =========================

@app.get("/api/search")
def search_cards(name: str):
    if not name.strip():
        return {"success": True, "cards": []}

    cards = search_pokemon_card(name.strip())

    return {
        "success": True,
        "cards": cards
    }


# =========================
# KOLEKCJA
# =========================

@app.post("/api/collection")
def add_to_collection(card: CollectionCard):
    if not card.name.strip():
        raise HTTPException(
            status_code=400,
            detail="Nazwa karty jest wymagana"
        )

    with get_connection() as db:
        cursor = db.execute(
            """
            INSERT INTO cards (name, set_name, image, price)
            VALUES (?, ?, ?, ?)
            """,
            (
                card.name,
                card.set_name,
                card.image,
                card.price
            )
        )

        card_id = cursor.lastrowid

    return {
        "success": True,
        "id": card_id
    }


@app.get("/api/collection")
def get_collection():
    with get_connection() as db:
        rows = db.execute(
            "SELECT * FROM cards ORDER BY id DESC"
        ).fetchall()

    cards = [dict(row) for row in rows]

    total_value = sum(
        float(card["price"] or 0)
        for card in cards
    )

    return {
        "success": True,
        "cards": cards,
        "count": len(cards),
        "total_value": round(total_value, 2)
    }


@app.delete("/api/collection/{card_id}")
def delete_card(card_id: int):
    with get_connection() as db:
        cursor = db.execute(
            "DELETE FROM cards WHERE id = ?",
            (card_id,)
        )

        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Nie znaleziono karty"
            )

    return {
        "success": True,
        "message": "Karta usunięta"
    }
