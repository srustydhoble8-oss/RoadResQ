def calculate_location_confidence(i):
    score=0;reasons=[]
    if i.get("latitude") is not None and i.get("longitude") is not None:score+=30;reasons.append("GPS coordinates available")
    else:reasons.append("GPS coordinates missing")
    accuracy=i.get("gps_accuracy")
    if accuracy is not None:
        score+=25 if accuracy<=20 else 15 if accuracy<=100 else 5
    for key,points,text in [("road_name",15,"Road name provided"),("travel_direction",10,"Travel direction provided"),("carriageway",5,"Carriageway provided"),("landmark",5,"Landmark provided"),("kilometre_marker",5,"Kilometre marker provided"),("access_point",5,"Access point provided")]:
        if i.get(key):score+=points;reasons.append(text)
    return {"score":min(score,100),"label":"High completeness" if score>=75 else "Moderate completeness" if score>=45 else "Low completeness","reasons":reasons,"verified":bool(i.get("location_verified")),"note":"Project-defined completeness indicator, not validated accuracy."}
