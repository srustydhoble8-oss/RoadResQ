
from flask import Flask, request, jsonify, send_from_directory
from pathlib import Path

from database import (
    initialize_database,
    create_incident,
    get_all_incidents
)

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"

app = Flask(
    __name__,
    static_folder=str(FRONTEND_DIR),
    static_url_path="/static"
)

initialize_database()


@app.route("/")
def home():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/api/incidents", methods=["POST"])
def add_incident():
    data = request.get_json(silent=True) or {}

    user_name = str(data.get("user_name", "")).strip()
    description = str(data.get("description", "")).strip()

    if not user_name or not description:
        return jsonify({
            "error": "Name and incident description are required."
        }), 400

    latitude = data.get("latitude")
    longitude = data.get("longitude")

    try:
        if latitude is not None:
            latitude = float(latitude)
            if not -90 <= latitude <= 90:
                raise ValueError()

        if longitude is not None:
            longitude = float(longitude)
            if not -180 <= longitude <= 180:
                raise ValueError()

    except (ValueError, TypeError):
        return jsonify({"error": "Invalid coordinates."}), 400

    incident_id = create_incident(
        user_name,
        description,
        latitude,
        longitude
    )

    return jsonify({
        "message": "Incident report saved successfully.",
        "incident_id": incident_id,
        "status": "Pending Verification"
    }), 201


@app.route("/api/incidents", methods=["GET"])
def list_incidents():
    return jsonify(get_all_incidents())


if __name__ == "__main__":
    app.run(debug=True, port=5000)
