
import os
import uuid
import sqlite3
from pathlib import Path

import requests
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="PokéScan API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

Path("uploads").mkdir(exist_ok=True)

app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")


def db():
    return sqlite3.connect("pokescan.db")


with db() as conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS collection (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            set_name TEXT,
            image TEXT,
            price REAL DEFAULT 0
        )
    """)


@app.get("/")
def home():
    return {
        "app": "PokéScan",
        "status": "online",
        "version": "1.0"
    }


@app.post("/api/upload")
async def upload_image(file: UploadFile = File(...)):
    if file.content_type not in [
        "image/jpeg",
        "image/png",
        "image/webp"
    ]:
        raise HTTPException(400, "Nieprawidłowy format zdjęcia")

    data = await file.read()

    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(413, "Zdjęcie jest za duże")

    ext = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp"
    }[file.content_type]

    filename = str(uuid.uuid4()) + ext
    path = Path("uploads") / filename
    path.write_bytes(data)

    return {
        "success": True,
        "image": f"/uploads/{filename}",
        "message": "Zdjęcie zapisane"
    }


@app.get("/api/search")
def search_cards(name: str):
    try:
        response = requests.get(
            "https://api.pokemontcg.io/v2/cards",
            params={"q": f'name:"{name}"', "pageSize": 20},
            timeout=15
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        raise HTTPException(502, "Nie udało się pobrać kart")


class Card(BaseModel):
    name: str
    set_name: str = ""
    image: str = ""
    price: float = 0


@app.post("/api/collection")
def add_card(card: Card):
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO collection (name, set_name, image, price) VALUES (?, ?, ?, ?)",
            (card.name, card.set_name, card.image, card.price)
        )
        return {"success": True, "id": cursor.lastrowid}


@app.get("/api/collection")
def get_collection():
    with db() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM collection ORDER BY id DESC"
        ).fetchall()

        cards = [dict(row) for row in rows]

    return {
        "cards": cards,
        "count": len(cards),
        "total_value": sum(card["price"] for card in cards)
    }


@app.delete("/api/collection/{card_id}")
def delete_card(card_id: int):
    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM collection WHERE id = ?",
            (card_id,)
        )

        if cursor.rowcount == 0:
            raise HTTPException(404, "Nie znaleziono karty")

    return {"success": True}
