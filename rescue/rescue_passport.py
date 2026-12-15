from datetime import datetime, timezone

from rescue.location_confidence import calculate_location_confidence


def generate_rescue_passport(i):
    verified = bool(i.get("location_verified"))
    verification_status = i.get("verification_status") or (
        "Verified" if verified else "Pending Verification"
    )
    return {
        "passport_id": f"RRQ-{i['id']}",
        "incident_id": i["id"],
        "created_at": i.get("created_at"),
        "updated_at": i.get("updated_at") or i.get("created_at"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "data_source": i.get("source") or "Unknown",
        "location": {
            "latitude": i.get("latitude"),
            "longitude": i.get("longitude"),
            "gps_accuracy": i.get("gps_accuracy"),
            "road_name": i.get("road_name"),
            "travel_direction": i.get("travel_direction") or i.get("direction"),
            "carriageway": i.get("carriageway"),
            "kilometre_marker": i.get("kilometre_marker"),
            "landmark": i.get("landmark"),
            "access_point": i.get("access_point"),
            "source": i.get("location_source") or "not_captured",
            "verification_status": verification_status,
            "verified": verified,
        },
        "location_completeness": calculate_location_confidence(i),
        "verification_history": i.get("verification_history", []),
        "location_history": i.get("location_history", []),
        "incident": {
            "user_name": i.get("user_name"),
            "description": i.get("description"),
            "status": i.get("status"),
        },
        "response": i.get("response"),
    }
