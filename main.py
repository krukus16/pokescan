import os
import re
import sqlite3
import uuid
import requests
import pytesseract

from PIL import Image
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="PokéScan")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs("uploads", exist_ok=True)

def db():
    conn = sqlite3.connect("pokescan.db")
    conn.row_factory = sqlite3.Row
    return conn

with db() as conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            set_name TEXT DEFAULT '',
            image TEXT DEFAULT '',
            price REAL DEFAULT 0
        )
    """)

class Card(BaseModel):
    name: str
    set_name: str = ""
    image: str = ""
    price: float = 0

@app.get("/")
def home():
    return {"app": "PokéScan", "status": "online", "version": "2.0"}

@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    if file.content_type not in ["image/jpeg", "image/png", "image/webp"]:
        raise HTTPException(400, "Nieprawidłowy format zdjęcia")

    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "Zdjęcie jest za duże")

    filename = str(uuid.uuid4()) + ".jpg"
    path = os.path.join("uploads", filename)

    with open(path, "wb") as f:
        f.write(data)

    return {"success": True, "image": "/" + path}

@app.post("/api/scan")
async def scan(file: UploadFile = File(...)):
    if file.content_type not in ["image/jpeg", "image/png", "image/webp"]:
        raise HTTPException(400, "Nieprawidłowy format zdjęcia")

    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "Zdjęcie jest za duże")

    filename = str(uuid.uuid4()) + ".jpg"
    path = os.path.join("uploads", filename)

    with open(path, "wb") as f:
        f.write(data)

    try:
        image = Image.open(path).convert("RGB")
        raw_text = pytesseract.image_to_string(image, lang="eng")
    except Exception as e:
        raise HTTPException(500, "Nie udało się odczytać zdjęcia")

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    results = []
    detected_name = None

    for line in lines[:8]:
        candidate = re.sub(r"\s+\d+\s*HP.*$", "", line, flags=re.I)
        candidate = re.sub(r"[^a-zA-Z0-9 &'’-]", "", candidate).strip()

        if len(candidate) < 3:
            continue

        try:
            response = requests.get(
                "https://api.pokemontcg.io/v2/cards",
                params={"q": f'name:"{candidate}"', "pageSize": 10},
                timeout=15
            )
            response.raise_for_status()
            cards = response.json().get("data", [])

            if cards:
                detected_name = candidate
                results = cards
                break
        except requests.RequestException:
            continue

    formatted = []

    for card in results:
        prices = card.get("cardmarket", {}).get("prices", {})
        price = prices.get("averageSellPrice")

        if price is None:
            tcg = card.get("tcgplayer", {}).get("prices", {})
            for value in tcg.values():
                if value.get("market") is not None:
                    price = value["market"]
                    break

        formatted.append({
            "id": card.get("id"),
            "name": card.get("name"),
            "set_name": card.get("set", {}).get("name", ""),
            "number": card.get("number", ""),
            "image": card.get("images", {}).get("large", ""),
            "price": price
        })

    return {
        "success": True,
        "detected_name": detected_name,
        "ocr_text": raw_text,
        "image": "/" + path,
        "cards": formatted,
        "message": "Znaleziono karty" if formatted else "Nie rozpoznano karty"
    }

@app.get("/api/search")
def search(name: str):
    try:
        response = requests.get(
            "https://api.pokemontcg.io/v2/cards",
            params={"q": f'name:"{name}"', "pageSize": 20},
            timeout=15
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        raise HTTPException(502, "Błąd wyszukiwania kart")

@app.post("/api/collection")
def add_card(card: Card):
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO cards (name, set_name, image, price) VALUES (?, ?, ?, ?)",
            (card.name, card.set_name, card.image, card.price)
        )
        return {"success": True, "id": cursor.lastrowid}

@app.get("/api/collection")
def collection():
    with db() as conn:
        cards = [dict(row) for row in conn.execute("SELECT * FROM cards")]
    return {
        "cards": cards,
        "count": len(cards),
        "total_value": round(sum(c["price"] for c in cards), 2)
    }

@app.delete("/api/collection/{card_id}")
def delete_card(card_id: int):
    with db() as conn:
        cursor = conn.execute("DELETE FROM cards WHERE id = ?", (card_id,))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Nie znaleziono karty")
    return {"success": True}
