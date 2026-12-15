import math


def calculate_location_confidence(i):
    score=0;reasons=[]
    try:
        latitude=float(i.get("latitude"))
        longitude=float(i.get("longitude"))
        coordinates_valid=(
            math.isfinite(latitude)
            and math.isfinite(longitude)
            and -90<=latitude<=90
            and -180<=longitude<=180
        )
    except (TypeError,ValueError):
        coordinates_valid=False
    if coordinates_valid:score+=30;reasons.append("Coordinates available")
    else:reasons.append("Valid coordinate pair missing")
    accuracy=i.get("gps_accuracy")
    try:
        accuracy=float(accuracy)
        if math.isfinite(accuracy) and accuracy>=0:
            score+=25 if accuracy<=20 else 15 if accuracy<=100 else 5
        else:
            reasons.append("GPS accuracy unavailable or invalid")
    except (TypeError,ValueError):
        if accuracy is not None:
            reasons.append("GPS accuracy unavailable or invalid")
    for key,points,text in [("road_name",15,"Road name provided"),("travel_direction",10,"Travel direction provided"),("carriageway",5,"Carriageway provided"),("landmark",5,"Landmark provided"),("kilometre_marker",5,"Kilometre marker provided"),("access_point",5,"Access point provided")]:
        if i.get(key):score+=points;reasons.append(text)
    return {"score":min(score,100),"label":"High completeness" if score>=75 else "Moderate completeness" if score>=45 else "Low completeness","reasons":reasons,"verified":bool(i.get("location_verified")),"note":"Project-defined completeness indicator, not validated accuracy."}
