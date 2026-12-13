
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "roadresq.db"


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    connection = get_connection()

    connection.execute("""
        CREATE TABLE IF NOT EXISTS incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_name TEXT NOT NULL,
            description TEXT NOT NULL,
            latitude REAL,
            longitude REAL,
            status TEXT DEFAULT 'Pending Verification',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    connection.commit()
    connection.close()


def create_incident(user_name, description, latitude, longitude):
    connection = get_connection()

    cursor = connection.execute("""
        INSERT INTO incidents
        (user_name, description, latitude, longitude)
        VALUES (?, ?, ?, ?)
    """, (user_name, description, latitude, longitude))

    connection.commit()
    incident_id = cursor.lastrowid
    connection.close()

    return incident_id


def get_all_incidents():
    connection = get_connection()

    incidents = connection.execute("""
        SELECT * FROM incidents
        ORDER BY id DESC
    """).fetchall()

    connection.close()

    return [dict(incident) for incident in incidents]
