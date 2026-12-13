import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.append(str(BASE_DIR.parent))

from detection.detection_logic import detect_potential_crash
from flask import Flask, request, jsonify, send_from_directory
from database import (
    initialize_database,
    create_incident,
    get_all_incidents,
    update_incident_status
)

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

@app.route("/api/incidents", methods=["GET"])
def fetch_incidents():
    incidents = get_all_incidents()
    return jsonify(incidents)

@app.route("/api/incidents", methods=["POST"])
def add_incident():
    data = request.get_json(silent=True) or {}
    user_name = str(data.get("user_name", "")).strip()
    description = str(data.get("description", "")).strip()
    latitude = data.get("latitude")
    longitude = data.get("longitude")

    if not user_name or not description:
        return jsonify({"error": "Name and description are required."}), 400

    incident_id = create_incident(user_name, description, latitude, longitude)
    return jsonify({
        "message": "Incident saved successfully.",
        "incident_id": incident_id,
        "status": "Pending Verification"
    }), 201

# --- DAY 2 KA NAYA API ROUTE ---
@app.route("/api/incidents/<int:incident_id>/status", methods=["PATCH"])
def change_incident_status(incident_id):
    data = request.get_json(silent=True) or {}
    status = data.get("status", "")
    updated = update_incident_status(incident_id, status)

    if not updated:
        return jsonify({
            "error": "Invalid status or incident not found."
        }), 400

    return jsonify({
        "message": "Incident status updated.",
        "incident_id": incident_id,
        "status": status
    })
# --- DAY 3 KA NAYA SIMULATION API ---
@app.route("/api/simulate-crash", methods=["POST"])
def simulate_crash():
    data = request.get_json(silent=True) or {}
    try:
        acceleration = float(data.get("acceleration", 0))
        rotation = float(data.get("rotation", 0))
        speed_change = float(data.get("speed_change", 0))
    except ValueError:
        return jsonify({"error": "Please enter valid numbers."}), 400

    result = detect_potential_crash(acceleration, rotation, speed_change)
    return jsonify(result)

if __name__ == "__main__":
    app.run(debug=True)
