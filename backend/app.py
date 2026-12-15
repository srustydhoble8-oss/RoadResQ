import sys
import math
import json
import os
import hashlib
import urllib.parse
import urllib.request
import urllib.error
import secrets
import time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from alembic import command
from alembic.config import Config
BASE_DIR=Path(__file__).resolve().parent
sys.path.append(str(BASE_DIR.parent))
from flask import Flask,request,jsonify,send_from_directory
from backend.auth import install_auth
from backend.account_provisioning import admin_blueprint
from backend.database import initialize_database,get_connection,get_ranked_hospitals,get_incident_by_id,update_incident_location_fields,verify_incident_location,log_event
from detection.detection_logic import detect_potential_crash
from backend.rate_limit import limiter
from backend.openapi import OPENAPI_SPEC
from rescue.rescue_passport import generate_rescue_passport

FRONTEND=BASE_DIR.parent/"frontend"
app=Flask(__name__,static_folder=str(FRONTEND),static_url_path="/static")
production=os.environ.get("ROADRESQ_ENV","development").lower()=="production"
rate_limit_storage=os.environ.get("RATELIMIT_STORAGE_URI","memory://")
if production and rate_limit_storage.startswith("memory://"):
    raise RuntimeError("Configure a shared RATELIMIT_STORAGE_URI for production.")
secret_key=os.environ.get("FLASK_SECRET_KEY")
if production and not secret_key:
    raise RuntimeError("FLASK_SECRET_KEY must be configured in production.")
app.config.update(
    SECRET_KEY=secret_key or secrets.token_urlsafe(48),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=production or os.environ.get("SESSION_COOKIE_SECURE","").lower() in {"1","true","yes"},
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
limiter.init_app(app)
initialize_database()
if os.environ.get("ROADRESQ_AUTO_MIGRATE","1").lower() not in {"0","false","no"}:
    command.upgrade(Config(str(BASE_DIR.parent/"alembic.ini")),"head")
install_auth(app)

@app.before_request
def validate_api_write_payload():
    if not request.path.startswith("/api/") or request.method in {"GET","HEAD","OPTIONS"}:
        return None
    if request.endpoint in {
        "auth.login","auth.logout","ambulance_location","register_partner_ambulance",
        "partner_ambulance_location","partner_ambulance_availability"
    }:
        return None
    if not isinstance(request.get_json(silent=True),dict):
        return jsonify(error="A JSON object payload is required"),400

app.register_blueprint(admin_blueprint)

def valid_coordinate_pair(latitude,longitude):
    try:
        latitude=float(latitude);longitude=float(longitude)
    except (TypeError,ValueError):
        return False
    return math.isfinite(latitude) and math.isfinite(longitude) and -90<=latitude<=90 and -180<=longitude<=180

def fetch_overpass_data(query):
    request_data=urllib.parse.urlencode({"data":query}).encode("utf-8")
    req=urllib.request.Request(
        "https://overpass-api.de/api/interpreter",
        data=request_data,
        headers={"User-Agent":"RoadResQ/1.0 emergency coordination prototype"},
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req,timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if attempt or exc.code not in {408,429,500,502,503,504}:
                raise
        except (urllib.error.URLError,TimeoutError,OSError):
            if attempt:
                raise
        time.sleep(0.5)

@app.route("/")
def home():return send_from_directory(FRONTEND,"index.html")

@app.route("/api/dashboard-data")
def dashboard():
    c=get_connection()
    incidents=[dict(r) for r in c.execute("SELECT i.*,h.name hospital_name,a.code ambulance_code FROM incidents i LEFT JOIN hospitals h ON i.assigned_hospital_id=h.id LEFT JOIN ambulances a ON i.assigned_ambulance_id=a.id ORDER BY i.id DESC").fetchall()]
    for i in incidents:i["timeline"]=[dict(r) for r in c.execute("SELECT event,timestamp,source FROM response_logs WHERE incident_id=? ORDER BY id",(i["id"],))]
    ambulances=[dict(r) for r in c.execute("""SELECT id,code,type,location,latitude,longitude,eta_to_scene,status,last_update,
        equipment_category,provider,service_region,availability_status,data_source,connection_status,partner_id,
        stale_after_minutes,availability_updated_at,last_authenticated_at FROM ambulances""").fetchall()];c.close()
    location_conn=get_connection()
    for ambulance in ambulances:
        loc=location_conn.execute("SELECT latitude,longitude,accuracy,recorded_at FROM ambulance_locations WHERE ambulance_id=? ORDER BY id DESC LIMIT 1",(ambulance["id"],)).fetchone()
        ambulance["last_location"]=dict(loc) if loc else None
        if loc is None:
            ambulance["last_location_source"]="Not connected"
    location_conn.close()
    now=datetime.now()
    def is_fresh(value,minutes):
        if not value:return False
        try:return now-datetime.fromisoformat(str(value).replace("Z",""))<=timedelta(minutes=minutes)
        except (TypeError,ValueError):return False
    operational=[];connected=available=offline=stale_gps=0
    for ambulance in ambulances:
        is_test=str(ambulance.get("partner_id") or "").upper().startswith("TEST-") or str(ambulance.get("code") or "").upper().startswith("TEST-")
        ambulance["resource_class"]="Test resource" if is_test else "Partner resource"
        gps=ambulance.get("last_location")
        gps_fresh=bool(gps and is_fresh(gps.get("recorded_at"),int(ambulance.get("stale_after_minutes") or 15)))
        auth_fresh=is_fresh(ambulance.get("last_authenticated_at"),int(ambulance.get("stale_after_minutes") or 15))
        availability_fresh=is_fresh(ambulance.get("availability_updated_at"),int(ambulance.get("stale_after_minutes") or 15))
        ambulance["tracking_status"]="Fresh" if gps_fresh else "Stale" if gps else "Location unavailable"
        ambulance["gps_fresh"]=gps_fresh
        ambulance["availability_verified_fresh"]=availability_fresh and auth_fresh
        ambulance["availability_status"]=(ambulance.get("availability_status") or "Unknown") if availability_fresh and auth_fresh else "Unknown (stale or unverified)"
        ambulance["connection_status"]="Connected" if auth_fresh and not is_test else "Stale" if ambulance.get("connection_status")=="Connected" else "Unconnected"
        if not is_test:
            operational.append(ambulance)
            if auth_fresh and gps_fresh:connected+=1
            if not (auth_fresh and gps_fresh) or str(ambulance.get("status") or "").lower() in {"offline","unavailable"}:offline+=1
            if not gps_fresh and gps:stale_gps+=1
            if auth_fresh and availability_fresh and gps_fresh and ambulance.get("availability_status")=="Available":available+=1
    c=get_connection()
    registered_resources=len(operational)
    test_resources=len(ambulances)-registered_resources
    cache_row=c.execute("SELECT payload,fetched_at FROM hospital_discovery_cache ORDER BY id DESC LIMIT 1").fetchone()
    nearby=0;last_facility_update=None
    if cache_row:
        last_facility_update=cache_row["fetched_at"]
        try:
            cached_payload=json.loads(cache_row["payload"])
            cache_age=now-datetime.fromisoformat(str(cache_row["fetched_at"]))
            ttl=timedelta(minutes=15) if not cached_payload.get("facilities") else timedelta(hours=6)
            nearby=len(cached_payload.get("facilities",[])) if cache_age<=ttl else 0
        except (ValueError,TypeError):nearby=0
    registered=c.execute("SELECT COUNT(DISTINCT source_id) FROM hospitals WHERE COALESCE(is_demo,0)=0 AND source_id IS NOT NULL").fetchone()[0]
    verified=c.execute("SELECT COUNT(DISTINCT source_id) FROM hospitals WHERE COALESCE(is_demo,0)=0 AND verification_status='Verified' AND source_id IS NOT NULL").fetchone()[0]
    if registered==0:registered=c.execute("SELECT COUNT(*) FROM hospitals WHERE COALESCE(is_demo,0)=0").fetchone()[0]
    last_ambulance_update=c.execute("SELECT MAX(last_authenticated_at) FROM ambulances WHERE partner_id NOT LIKE 'TEST-%'").fetchone()[0]
    c.close()
    return jsonify({
        "incidents":incidents,"ranked_hospitals":get_ranked_hospitals(),"ambulances":ambulances,
        "metrics":{"registered_facilities":registered,"nearby_facilities":nearby,"verified_facilities":verified,"registered_ambulance_resources":registered_resources,"test_ambulance_resources":test_resources,"connected_ambulances":connected,"available_ambulances":available,"offline_ambulances":offline,"stale_gps_resources":stale_gps,"last_data_update":last_facility_update or last_ambulance_update,"live_ambulance_network":connected>0},
        "live_ambulance_network":connected>0
    })

@app.route("/api/incidents",methods=["POST"])
def create_incident():
    d=request.get_json(silent=True) or {};name=str(d.get("user_name","")).strip();desc=str(d.get("description","")).strip()
    if not name or not desc:return jsonify(error="Name and description are required"),400
    lat=d.get("latitude");lon=d.get("longitude")
    try:
        lat=None if lat is None else float(lat);lon=None if lon is None else float(lon)
        if (lat is None)!=(lon is None):raise ValueError
        if lat is not None and not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
    except (TypeError,ValueError):return jsonify(error="Invalid or incomplete GPS coordinates"),400
    accuracy=d.get("gps_accuracy")
    try:
        accuracy=None if accuracy is None else float(accuracy)
        if accuracy is not None and (not math.isfinite(accuracy) or accuracy<0):return jsonify(error="GPS accuracy must be a finite non-negative number"),400
    except (TypeError,ValueError):return jsonify(error="GPS accuracy must be numeric"),400
    c=get_connection();cur=c.execute("""
        INSERT INTO incidents(
            user_name,description,road_name,direction,travel_direction,carriageway,
            landmark,kilometre_marker,access_point,latitude,longitude,gps_accuracy,
            location_source,people_count,additional_location_notes,source
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """,(
        name,desc,str(d.get("road_name","Unknown")).strip(),
        str(d.get("direction","Unknown")).strip(),
        str(d.get("travel_direction",d.get("direction","Unknown"))).strip(),
        str(d.get("carriageway","Unknown")).strip(),str(d.get("landmark","")).strip(),
        str(d.get("kilometre_marker","")).strip(),str(d.get("access_point","")).strip(),
        lat,lon,accuracy,str(d.get("location_source","User entered")).strip(),
        d.get("people_count"),str(d.get("additional_location_notes","")).strip(),
        str(d.get("source","Web application")).strip()
    ))
    id=cur.lastrowid;c.commit();c.close()
    log_event(id,"Incident created","System")
    if lat is not None:
        log_event(id,"GPS or manual location captured","User")
    log_event(id,"Rescue Passport generated","System")
    return jsonify(message="Rescue Passport created",incident_id=id),201

@app.route("/api/incidents/<int:id>")
def incident_detail(id):
    i=get_incident_by_id(id);return jsonify(i) if i else (jsonify(error="Incident not found"),404)

@app.route("/api/incidents/<int:id>",methods=["PATCH"])
def update_incident(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {}
    allowed={"user_name","description","road_name","direction","travel_direction","carriageway","landmark","kilometre_marker","access_point","people_count","additional_location_notes"}
    fields={k:v for k,v in d.items() if k in allowed}
    if not fields:return jsonify(error="No valid incident fields supplied"),400
    c=get_connection()
    cols={r[1] for r in c.execute("PRAGMA table_info(incidents)").fetchall()}
    fields={k:v for k,v in fields.items() if k in cols}
    c.execute(f"UPDATE incidents SET {', '.join(k+'=?' for k in fields)} WHERE id=?",list(fields.values())+[id])
    c.commit();c.close()
    log_event(id,"Incident details updated","Authorized user")
    return jsonify(message="Incident updated",incident=get_incident_by_id(id))

@app.route("/api/incidents/<int:id>/passport")
def passport(id):
    i=get_incident_by_id(id)
    if not i:return jsonify(error="Incident not found"),404
    result=generate_rescue_passport(i)
    c=get_connection()
    hospital=c.execute("SELECT id,name,capability,availability FROM hospitals WHERE id=?",(i.get("assigned_hospital_id"),)).fetchone() if i.get("assigned_hospital_id") else None
    ambulance=c.execute("SELECT id,code,type,status FROM ambulances WHERE id=?",(i.get("assigned_ambulance_id"),)).fetchone() if i.get("assigned_ambulance_id") else None
    notification=c.execute("SELECT * FROM hospital_notifications WHERE incident_id=? ORDER BY id DESC LIMIT 1",(id,)).fetchone()
    timeline=[dict(r) for r in c.execute("SELECT event,timestamp,source FROM response_logs WHERE incident_id=? ORDER BY id",(id,))]
    c.close()
    result["response"]={"hospital":dict(hospital) if hospital else None,"ambulance":dict(ambulance) if ambulance else None,"notification":dict(notification) if notification else None,"timeline":timeline}
    return jsonify(result)

@app.route("/api/incidents/<int:id>/location",methods=["PATCH"])
def location(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {};allowed={"road_name","travel_direction","direction","carriageway","kilometre_marker","landmark","access_point","gps_accuracy","location_source","people_count","additional_location_notes","latitude","longitude"}
    fields={k:v for k,v in d.items() if k in allowed}
    if ("latitude" in fields)!=("longitude" in fields):
        return jsonify(error="GPS updates must include both latitude and longitude"),400
    if "gps_accuracy" in fields and fields["gps_accuracy"] is not None:
        try:
            fields["gps_accuracy"]=float(fields["gps_accuracy"])
            if not math.isfinite(fields["gps_accuracy"]) or fields["gps_accuracy"]<0:return jsonify(error="GPS accuracy must be a finite non-negative number"),400
        except (TypeError,ValueError):return jsonify(error="GPS accuracy must be non-negative"),400
    if "travel_direction" not in fields and "direction" in fields:fields["travel_direction"]=fields.pop("direction")
    if "latitude" in fields or "longitude" in fields:
        lat=fields.get("latitude");lon=fields.get("longitude")
        try:
            lat=None if lat is None else float(lat);lon=None if lon is None else float(lon)
            if (lat is None)!=(lon is None):return jsonify(error="GPS coordinates must include both latitude and longitude"),400
            if lat is not None and not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
            if "latitude" in fields:fields["latitude"]=lat
            if "longitude" in fields:fields["longitude"]=lon
        except (TypeError,ValueError):return jsonify(error="Invalid GPS coordinates"),400
    if not update_incident_location_fields(id,fields):return jsonify(error="No valid location fields supplied"),400
    saved_incident=get_incident_by_id(id)
    if "latitude" in fields and "longitude" in fields and valid_coordinate_pair(saved_incident.get("latitude"),saved_incident.get("longitude")):
        log_event(id,"GPS or manual location captured","User")
    else:
        log_event(id,"Location details captured","User")
    return jsonify(message="Location updated",incident=get_incident_by_id(id))

@app.route("/api/incidents/<int:id>/verify-location",methods=["POST"])
def verify_location(id):
    incident=get_incident_by_id(id)
    if not incident:return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {}
    value=d.get("verified",True)
    if not isinstance(value,bool):return jsonify(error="verified must be a boolean"),400
    verified=value
    if verified and not valid_coordinate_pair(incident.get("latitude"),incident.get("longitude")):
        return jsonify(error="Cannot verify a location without valid saved coordinates"),400
    next_status="Verified" if verified else ("Pending Verification" if incident.get("status")=="Verified" else incident.get("status"))
    c=get_connection()
    c.execute("UPDATE incidents SET location_verified=?,status=? WHERE id=?",(1 if verified else 0,next_status,id))
    c.commit();c.close()
    log_event(id,"Location verified" if verified else "Location verification removed","Authorized user")
    return jsonify(passport=generate_rescue_passport(get_incident_by_id(id)))

@app.route("/api/incidents/<int:id>/timeline")
def timeline(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    c=get_connection();r=[dict(x) for x in c.execute("SELECT event,timestamp,source FROM response_logs WHERE incident_id=? ORDER BY id",(id,))];c.close();return jsonify(events=r)

@app.route("/api/incidents/<int:id>/status",methods=["PATCH"])
def status(id):
    d=request.get_json(silent=True) or {};allowed={"Pending Verification","Verified","Response Assigned","Resolved"}
    if d.get("status") not in allowed:return jsonify(error="Invalid incident status"),400
    c=get_connection();r=c.execute("UPDATE incidents SET status=? WHERE id=?",(d["status"],id));c.commit();c.close()
    if r.rowcount==0:return jsonify(error="Incident not found"),404
    if d["status"]=="Resolved":
        c=get_connection();assigned=c.execute("SELECT assigned_ambulance_id FROM incidents WHERE id=?",(id,)).fetchone()
        if assigned and assigned["assigned_ambulance_id"]:c.execute("UPDATE ambulances SET status='Available',last_update=datetime('now') WHERE id=?",(assigned["assigned_ambulance_id"],))
        c.commit();c.close()
    log_event(id,f"Incident status updated to {d['status']}","Authorized user");return jsonify(status=d["status"])

@app.route("/api/hospitals/nearby")
@limiter.limit("30 per minute")
def nearby_hospitals():
    try:
        latitude=float(request.args.get("latitude",""))
        longitude=float(request.args.get("longitude",""))
        radius=float(request.args.get("radius_km","10"))
    except (TypeError,ValueError):
        return jsonify(error="latitude and longitude are required numeric values"),400
    if not valid_coordinate_pair(latitude,longitude):
        return jsonify(error="Invalid coordinates"),400
    if not math.isfinite(radius) or radius<=0 or radius>50:
        return jsonify(error="radius_km must be between 0 and 50"),400
    c=get_connection()
    cache=c.execute("""
        SELECT payload,fetched_at FROM hospital_discovery_cache
        WHERE ABS(latitude-?)<0.01 AND ABS(longitude-?)<0.01
          AND ABS(radius_km-?)<0.1
        ORDER BY id DESC LIMIT 1
    """,(latitude,longitude,radius)).fetchone()
    if cache:
        try:
            age=datetime.now()-datetime.fromisoformat(str(cache["fetched_at"]))
            cached_payload=json.loads(cache["payload"])
            cache_ttl=timedelta(minutes=15) if not cached_payload.get("facilities") else timedelta(hours=6)
            if age<cache_ttl:
                c.close()
                payload=cached_payload
                payload["cache"]="Hit";payload["retrieved_at"]=cache["fetched_at"]
                return jsonify(payload)
        except (TypeError,ValueError,json.JSONDecodeError):pass
    c.close()

    radius_m=int(radius*1000)
    query=f"""[out:json][timeout:25];(
      nwr["amenity"="hospital"](around:{radius_m},{latitude},{longitude});
      nwr["healthcare"="hospital"](around:{radius_m},{latitude},{longitude});
    );out center tags;"""
    try:
        osm=fetch_overpass_data(query)
    except urllib.error.HTTPError as exc:
        return jsonify(error="OpenStreetMap facility source returned an HTTP error",source="OpenStreetMap/Overpass",status=exc.code),503
    except TimeoutError:
        return jsonify(error="OpenStreetMap facility search timed out",source="OpenStreetMap/Overpass"),503
    except urllib.error.URLError as exc:
        if isinstance(exc.reason,TimeoutError):
            return jsonify(error="OpenStreetMap facility search timed out",source="OpenStreetMap/Overpass"),503
        return jsonify(error="OpenStreetMap facility source unavailable",source="OpenStreetMap/Overpass",details=str(exc)),503
    except OSError:
        return jsonify(error="OpenStreetMap facility source unavailable",source="OpenStreetMap/Overpass"),503
    except (json.JSONDecodeError,UnicodeDecodeError):
        return jsonify(error="OpenStreetMap facility source returned invalid data",source="OpenStreetMap/Overpass"),502
    if not isinstance(osm,dict) or not isinstance(osm.get("elements"),list):
        return jsonify(error="OpenStreetMap facility source returned invalid data",source="OpenStreetMap/Overpass"),502

    def haversine(lat1,lon1,lat2,lon2):
        p1,p2,p3,p4=map(math.radians,[lat1,lon1,lat2,lon2])
        dlat=p3-p1;dlon=p4-p2
        a=math.sin(dlat/2)**2+math.cos(p1)*math.cos(p3)*math.sin(dlon/2)**2
        return 6371*2*math.asin(math.sqrt(a))
    facilities=[];seen=set();physical_seen=set();now=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for element in osm.get("elements",[]):
        tags=element.get("tags") or {}
        lat=element.get("lat")
        lon=element.get("lon")
        if lat is None or lon is None:
            center=element.get("center") or {}
            lat=center.get("lat");lon=center.get("lon")
        if lat is None or lon is None:continue
        try:
            lat=float(lat);lon=float(lon)
            if not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:continue
        except (TypeError,ValueError):continue
        source_id=f"{element.get('type','node')}/{element.get('id','unknown')}"
        if source_id in seen:continue
        seen.add(source_id)
        distance=round(haversine(latitude,longitude,lat,lon),2)
        name=tags.get("name") or tags.get("official_name") or "Not available"
        physical_key=(name.strip().casefold(),round(lat,5),round(lon,5))
        if physical_key in physical_seen:continue
        physical_seen.add(physical_key)
        address_parts=[tags.get("addr:housenumber"),tags.get("addr:street"),tags.get("addr:suburb"),tags.get("addr:city"),tags.get("addr:postcode")]
        address=", ".join(v for v in address_parts if v) or "Not available"
        phone=tags.get("phone") or tags.get("contact:phone") or "Not available"
        website=tags.get("website") or tags.get("contact:website") or "Not available"
        facility={
            "name":name,"latitude":lat,"longitude":lon,"address":address,
            "facility_category":"Hospital",
            "phone":phone,"website":website,"distance_km":distance,
            "eta_mins":round(distance/45*60) if distance else 0,
            "source":"OpenStreetMap/Overpass","source_id":source_id,
            "last_fetched":now,"verification_status":"Unverified",
            "capability_status":"Unknown","availability_status":"Unknown",
            "emergency_service":"Unknown","is_demo":0
        }
        facilities.append(facility)
        c=get_connection()
        existing=c.execute("SELECT id FROM hospitals WHERE source_id=?",(source_id,)).fetchone()
        if existing:
            c.execute("""UPDATE hospitals SET name=?,distance_km=?,eta_mins=?,capability=?,availability=?,
                last_updated=?,latitude=?,longitude=?,address=?,phone=?,website=?,source=?,
                source_id=?,last_fetched=?,verification_status='Unverified',
                capability_status='Unknown',availability_status='Unknown',is_demo=0,facility_category=?
                WHERE id=?""",(
                    name,distance,facility["eta_mins"],"Facility discovered - clinical capability requires verification",
                    "Availability unknown",now,lat,lon,address,phone,website,
                    "OpenStreetMap/Overpass",source_id,now,"Hospital",existing["id"]
                ))
        else:
            c.execute("""INSERT INTO hospitals(
                name,distance_km,eta_mins,capability,availability,last_updated,latitude,longitude,
                address,phone,website,source,source_id,last_fetched,verification_status,
                capability_status,availability_status,is_demo,facility_category
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(
                name,distance,facility["eta_mins"],
                "Facility discovered - clinical capability requires verification","Availability unknown",
                now,lat,lon,address,phone,website,"OpenStreetMap/Overpass",
                source_id,now,"Unverified","Unknown","Unknown",0,"Hospital"
            ))
        c.commit();c.close()
    facilities.sort(key=lambda h:h["distance_km"])
    payload={"source":"OpenStreetMap/Overpass","retrieved_at":now,"radius_km":radius,
             "latitude":latitude,"longitude":longitude,"facilities":facilities,"count":len(facilities),
             "cache":"Miss","notice":"Facility presence only. Clinical trauma capabilities and live availability are unknown."}
    c=get_connection()
    c.execute("INSERT INTO hospital_discovery_cache(latitude,longitude,radius_km,payload,fetched_at) VALUES(?,?,?,?,?)",(latitude,longitude,radius,json.dumps(payload),now))
    c.commit();c.close()
    return jsonify(payload)

@app.route("/api/incidents/<int:id>/hospital-matches")
def hospital_matches(id):
    incident=get_incident_by_id(id)
    if not incident:return jsonify(error="Incident not found"),404
    incident_lat=incident.get("latitude");incident_lon=incident.get("longitude")
    if not valid_coordinate_pair(incident_lat,incident_lon):
        return jsonify(error="Select or capture a valid incident location before hospital discovery",incident_id=id),400
    c=get_connection()
    hospitals=[dict(r) for r in c.execute("SELECT * FROM hospitals WHERE COALESCE(is_demo,0)=0").fetchall()]
    c.close()
    for hospital in hospitals:
        if hospital.get("latitude") is None or hospital.get("longitude") is None:continue
        lat1,lon1,lat2,lon2=map(math.radians,[float(incident_lat),float(incident_lon),float(hospital["latitude"]),float(hospital["longitude"])])
        dlat=lat2-lat1;dlon=lon2-lon1
        a=math.sin(dlat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
        distance=6371*2*math.asin(math.sqrt(a))
        hospital["distance_km"]=round(distance,2)
        hospital["eta_mins"]=round(distance/45*60)
        verification=str(hospital.get("verification_status") or "Unverified")
        capability=str(hospital.get("capability_status") or "Unknown")
        availability=str(hospital.get("availability_status") or "Unknown")
        hospital["recommendation_explanation"]=[
            f"Distance: {hospital['distance_km']} km",
            f"Clinical capability: {capability}",
            f"Live availability: {availability}",
            "Facility presence verified only by OpenStreetMap" if verification!="Verified" else "Facility verification recorded"
        ]
        score=-distance*2
        if verification=="Verified":score+=50
        if capability=="Verified":score+=50
        if availability=="Available":score+=40
        hospital["match_score"]=round(score,1)
        hospital["distance_source"]="Calculated from facility and incident coordinates"
    hospitals=[h for h in hospitals if h.get("latitude") is not None]
    hospitals.sort(key=lambda h:h["distance_km"])
    return jsonify({"demonstration":False,"incident_id":id,"source":"OpenStreetMap/Overpass or authorized persisted facility data","hospitals":hospitals})

@app.route("/api/incidents/<int:id>/dispatch",methods=["POST"])
def dispatch(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True)
    try:
        if isinstance(d.get("hospital_id"),bool) or isinstance(d.get("ambulance_id"),bool):raise ValueError
        hospital_id=int(d["hospital_id"]);ambulance_id=int(d["ambulance_id"])
        if hospital_id<1 or ambulance_id<1:raise ValueError
    except (KeyError,TypeError,ValueError):
        return jsonify(error="hospital_id and ambulance_id must be positive integers"),400
    c=get_connection()
    try:
        c.execute("BEGIN IMMEDIATE")
        incident=c.execute("SELECT id FROM incidents WHERE id=?",(id,)).fetchone()
        if not incident:
            c.rollback();return jsonify(error="Incident not found"),404
        hospital=c.execute("SELECT id,name FROM hospitals WHERE id=?",(hospital_id,)).fetchone()
        ambulance=c.execute("SELECT id,code,status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
        if not hospital or not ambulance:
            c.rollback();return jsonify(error="Select valid hospital and ambulance"),400
        if ambulance["status"]!="Available":
            c.rollback();return jsonify(error="Ambulance is not available"),409
        c.execute("UPDATE incidents SET assigned_hospital_id=?,assigned_ambulance_id=?,status='Response Assigned' WHERE id=?",(hospital_id,ambulance_id,id))
        c.execute("UPDATE ambulances SET status='Assigned' WHERE id=? AND status='Available'",(ambulance_id,))
        if c.execute("SELECT changes()").fetchone()[0]!=1:
            c.rollback();return jsonify(error="Ambulance is no longer available"),409
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    log_event(id,f"{ambulance['code']} assigned and {hospital['name']} selected","Dispatcher")
    return jsonify(message="Assignment recorded")

@app.route("/api/incidents/<int:id>/hospital-selection",methods=["POST"])
def select_hospital(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {}
    c=get_connection();h=c.execute("SELECT id,name FROM hospitals WHERE id=?",(d.get("hospital_id"),)).fetchone()
    if not h:c.close();return jsonify(error="Hospital not found"),404
    c.execute("UPDATE incidents SET assigned_hospital_id=? WHERE id=?",(h["id"],id));c.commit();c.close()
    log_event(id,f"Hospital candidate {h['name']} selected locally","Dispatcher")
    return jsonify(message="Hospital selection recorded locally",hospital=h["name"])

@app.route("/api/incidents/<int:id>/assign-ambulance",methods=["POST"])
def assign_ambulance(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {}
    ambulance_id=d.get("ambulance_id");hospital_id=d.get("hospital_id")
    c=get_connection()
    ambulance=c.execute("SELECT id,code,status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
    if not ambulance:return jsonify(error="Ambulance not found"),404
    if ambulance["status"]!="Available":return jsonify(error="Ambulance is not available"),409
    hospital=None
    if hospital_id is not None:
        hospital=c.execute("SELECT id,name FROM hospitals WHERE id=?",(hospital_id,)).fetchone()
        if not hospital:c.close();return jsonify(error="Hospital not found"),404
    c.execute("UPDATE incidents SET assigned_ambulance_id=?,assigned_hospital_id=COALESCE(?,assigned_hospital_id),status='Response Assigned' WHERE id=?",(ambulance_id,hospital_id,id))
    c.execute("UPDATE ambulances SET status='Assigned',last_update=datetime('now') WHERE id=?",(ambulance_id,))
    c.commit();c.close()
    log_event(id,f"Ambulance {ambulance['code']} assigned locally","Dispatcher")
    if hospital:log_event(id,f"Hospital candidate {hospital['name']} selected locally","Dispatcher")
    return jsonify(message="Ambulance assignment recorded in local database",incident_id=id,ambulance_id=ambulance_id)

@app.route("/api/partners/ambulances/register",methods=["POST"])
def register_partner_ambulance():
    d=request.get_json(silent=True) or {}
    admin_token=os.getenv("PARTNER_ADMIN_TOKEN")
    if not admin_token:
        return jsonify(error="Partner registration is disabled until PARTNER_ADMIN_TOKEN is configured"),503
    if request.headers.get("X-Admin-Token")!=admin_token:
        return jsonify(error="Partner admin authentication required"),401
    if not isinstance(d,dict):
        return jsonify(error="A JSON object payload is required"),400
    provider=str(d.get("provider","")).strip()
    vehicle_type=str(d.get("vehicle_type","")).strip()
    if not provider or not vehicle_type:
        return jsonify(error="provider and vehicle_type are required"),400
    partner_id=str(d.get("partner_id") or f"PARTNER-{datetime.now().strftime('%Y%m%d%H%M%S')}")
    raw_key=str(d.get("test_key") or hashlib.sha256(os.urandom(32)).hexdigest())
    key_hash=hashlib.sha256(raw_key.encode()).hexdigest()
    c=get_connection()
    cur=c.execute("""
        INSERT INTO ambulances(
            code,type,location,eta_to_scene,status,provider,service_region,
            equipment_category,availability_status,data_source,connection_status,
            partner_id,api_key_hash,last_update,stale_after_minutes,availability_updated_at,last_authenticated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """,(
        str(d.get("code") or f"{partner_id}-AMB"),
        vehicle_type,str(d.get("service_region","Not available")),15,"Offline",
        provider,str(d.get("service_region","Not available")),
        str(d.get("equipment_category","Unknown")),"Unknown","Authenticated partner API",
        "Registered",partner_id,key_hash,None,int(d.get("stale_after_minutes") or 15),None,None
    ))
    ambulance_id=cur.lastrowid;c.commit();c.close()
    return jsonify(message="Partner ambulance registered; availability and location are unverified until authenticated updates arrive",ambulance_id=ambulance_id,partner_id=partner_id,test_key=raw_key),201

def authenticate_partner():
    raw=request.headers.get("X-Partner-Key","")
    if not raw:return None
    key_hash=hashlib.sha256(raw.encode()).hexdigest()
    c=get_connection();r=c.execute("SELECT * FROM ambulances WHERE api_key_hash=?",(key_hash,)).fetchone();c.close()
    return dict(r) if r else None

@app.route("/api/partners/ambulances/location",methods=["POST"])
def partner_ambulance_location():
    partner=authenticate_partner()
    if not partner:return jsonify(error="Valid X-Partner-Key credential required"),401
    d=request.get_json(silent=True)
    if not isinstance(d,dict):return jsonify(error="A JSON object payload is required"),400
    try:
        lat=float(d["latitude"]);lon=float(d["longitude"])
        accuracy=None if d.get("accuracy") is None else float(d["accuracy"])
        if not -90<=lat<=90 or not -180<=lon<=180:return jsonify(error="Invalid coordinates"),400
        if accuracy is not None and (not math.isfinite(accuracy) or accuracy<0):return jsonify(error="accuracy must be a finite non-negative number"),400
    except (KeyError,TypeError,ValueError):return jsonify(error="latitude and longitude are required numeric values"),400
    c=get_connection()
    c.execute("INSERT INTO ambulance_locations(ambulance_id,latitude,longitude,accuracy,recorded_at) VALUES(?,?,?,?,datetime('now'))",(partner["id"],lat,lon,accuracy))
    c.execute("UPDATE ambulances SET latitude=?,longitude=?,last_update=datetime('now'),last_authenticated_at=datetime('now'),connection_status='Connected' WHERE id=?",(lat,lon,partner["id"]))
    c.commit();c.close()
    return jsonify(message="Authenticated partner location recorded",ambulance_id=partner["id"],recorded_at=datetime_now()),202

@app.route("/api/partners/ambulances/<int:ambulance_id>/availability",methods=["PATCH"])
def partner_ambulance_availability(ambulance_id):
    partner=authenticate_partner()
    if not partner or partner["id"]!=ambulance_id:return jsonify(error="Valid partner credential required"),401
    d=request.get_json(silent=True)
    if not isinstance(d,dict):return jsonify(error="A JSON object payload is required"),400
    status=d.get("availability_status")
    allowed={"Available","Unavailable","Offline"}
    if status not in allowed:return jsonify(error="availability_status must be Available, Unavailable or Offline"),400
    c=get_connection()
    c.execute("UPDATE ambulances SET availability_status=?,status=?,last_update=datetime('now'),availability_updated_at=datetime('now'),last_authenticated_at=datetime('now'),connection_status='Connected' WHERE id=?",(status,status,ambulance_id))
    c.commit();c.close()
    return jsonify(message="Partner availability recorded",availability_status=status)

@app.route("/api/ambulances/nearby")
def nearby_ambulances():
    lat=request.args.get("latitude");lon=request.args.get("longitude")
    try:
        lat=float(lat);lon=float(lon);radius=float(request.args.get("radius_km","25"))
    except (TypeError,ValueError):return jsonify(error="latitude and longitude are required"),400
    if not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
    if not math.isfinite(radius) or radius<=0 or radius>100:return jsonify(error="radius_km must be between 0 and 100"),400
    c=get_connection();rows=[dict(r) for r in c.execute("""SELECT id,code,type,provider,service_region,equipment_category,status,
        availability_status,connection_status,latitude,longitude,last_update,stale_after_minutes
        FROM ambulances WHERE connection_status='Connected' AND latitude IS NOT NULL AND longitude IS NOT NULL
        AND UPPER(COALESCE(partner_id,'')) NOT LIKE 'TEST-%'
        AND UPPER(COALESCE(code,'')) NOT LIKE 'TEST-%'""").fetchall()]
    c.close();results=[]
    for r in rows:
        if not valid_coordinate_pair(r["latitude"],r["longitude"]):continue
        p1,lon1,p2,lon2=map(math.radians,[lat,lon,float(r["latitude"]),float(r["longitude"])])
        dlat=p2-p1;dlon=lon2-lon1
        a=math.sin(dlat/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dlon/2)**2
        distance=6371*2*math.asin(math.sqrt(a))
        if distance<=radius:
            stale=True
            if r.get("last_update"):
                try:
                    age=datetime.now()-datetime.fromisoformat(str(r["last_update"]).replace("Z",""))
                    stale=age>timedelta(minutes=int(r.get("stale_after_minutes") or 15))
                except (TypeError,ValueError):stale=True
            r["distance_km"]=round(distance,2);r["tracking_status"]="Stale" if stale else "Fresh";results.append(r)
    results.sort(key=lambda r:r["distance_km"])
    return jsonify({"source":"Authenticated partner resources","live_network":bool(results),"count":len(results),"ambulances":results})

@app.route("/api/ambulances/location",methods=["POST"])
def ambulance_location():
    return jsonify(error="Use authenticated /api/partners/ambulances/location"),401

@app.route("/api/ambulances/<int:ambulance_id>/status",methods=["PATCH"])
def ambulance_status(ambulance_id):
    d=request.get_json(silent=True) or {};allowed={"Available","Assigned","En Route","Arrived at Incident","Transporting","At Hospital","Completed","Offline"}
    status=d.get("status")
    if status not in allowed:return jsonify(error="Invalid ambulance status"),400
    c=get_connection();r=c.execute("UPDATE ambulances SET status=?,last_update=datetime('now') WHERE id=?",(status,ambulance_id))
    c.commit();c.close()
    if r.rowcount==0:return jsonify(error="Ambulance not found"),404
    return jsonify(message="Ambulance status recorded",status=status)

@app.route("/api/ambulances/<int:ambulance_id>/location")
def get_ambulance_location(ambulance_id):
    c=get_connection();r=c.execute("SELECT latitude,longitude,accuracy,recorded_at FROM ambulance_locations WHERE ambulance_id=? ORDER BY id DESC LIMIT 1",(ambulance_id,)).fetchone();ambulance=c.execute("""SELECT id,code,type,provider,service_region,equipment_category,status,
        availability_status,connection_status,last_update,stale_after_minutes FROM ambulances WHERE id=?""",(ambulance_id,)).fetchone();c.close()
    if not ambulance:return jsonify(error="Ambulance not found"),404
    location=dict(r) if r else {"latitude":None,"longitude":None,"accuracy":None,"recorded_at":None}
    return jsonify({"location":location,"ambulance":dict(ambulance) if ambulance else None})

@app.route("/api/ambulances/<int:ambulance_id>/tracking")
def get_ambulance_tracking(ambulance_id):
    return get_ambulance_location(ambulance_id)

@app.route("/api/incidents/<int:id>/notifications",methods=["POST"])
def prepare_notification(id):
    incident=get_incident_by_id(id)
    if not incident:return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {};hospital_id=d.get("hospital_id") or incident.get("assigned_hospital_id")
    c=get_connection()
    hospital=c.execute("SELECT id,name FROM hospitals WHERE id=?",(hospital_id,)).fetchone() if hospital_id else None
    if not hospital:c.close();return jsonify(error="Hospital not found"),404
    packet={
        "incident_id":id,"passport_id":f"RRQ-{id}","location":{"latitude":incident.get("latitude"),"longitude":incident.get("longitude"),"road_name":incident.get("road_name"),"landmark":incident.get("landmark")} ,
        "people_count":incident.get("people_count"),"description":incident.get("description"),
        "assigned_ambulance_id":incident.get("assigned_ambulance_id"),
        "hospital":dict(hospital),"mode":"Local simulation only"
    }
    cur=c.execute("""
        INSERT INTO hospital_notifications(
            incident_id,hospital_id,status,prepared_at,sent_at,acknowledgement_mode,notification_data
        ) VALUES(?,?,?,?,?,?,?)
    """,(id,hospital_id,"Prepared",datetime_now(),datetime_now(),"Simulated",json.dumps(packet)))
    notification_id=cur.lastrowid
    c.execute("UPDATE incidents SET assigned_hospital_id=? WHERE id=?",(hospital_id,id))
    c.commit();c.close()
    log_event(id,f"Hospital pre-arrival notification prepared for {hospital['name']} (local simulation)","System")
    return jsonify(message="Pre-arrival notification prepared in local database",notification_id=notification_id,packet=packet),201

def datetime_now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

@app.route("/api/incidents/<int:id>/acknowledgements",methods=["POST"])
def simulated_acknowledgement(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    d=request.get_json(silent=True) or {};readiness=d.get("preparedness","Preparation In Progress")
    c=get_connection()
    notification=c.execute("SELECT id FROM hospital_notifications WHERE incident_id=? ORDER BY id DESC LIMIT 1",(id,)).fetchone()
    if not notification:c.close();return jsonify(error="Prepare a notification first"),409
    c.execute("""
        UPDATE hospital_notifications
        SET status='Acknowledged',preparedness=?,acknowledged_at=?,acknowledgement_mode='Simulated hospital acknowledgement'
        WHERE id=?
    """,(readiness,datetime_now(),notification["id"]))
    c.commit();c.close()
    log_event(id,"Simulated hospital acknowledgement recorded","Hospital simulation")
    return jsonify(message="Simulated acknowledgement recorded",acknowledged=True,preparedness=readiness)

@app.route("/api/incidents/<int:id>/resolve",methods=["PATCH"])
def resolve(id):
    c=get_connection();i=c.execute("SELECT assigned_ambulance_id FROM incidents WHERE id=?",(id,)).fetchone()
    if not i:c.close();return jsonify(error="Incident not found"),404
    c.execute("UPDATE incidents SET status='Resolved' WHERE id=?",(id,))
    if i["assigned_ambulance_id"]:c.execute("UPDATE ambulances SET status='Available' WHERE id=?",(i["assigned_ambulance_id"],))
    c.commit();c.close();log_event(id,"Incident resolved","Authorized user");return jsonify(message="Incident resolved")

@app.route("/api/incidents/<int:id>/ack",methods=["PATCH"])
def hospital_ack(id):
    d=request.get_json(silent=True) or {}
    return simulated_acknowledgement(id)

@app.route("/api/hospitals")
def hospitals():return jsonify(get_ranked_hospitals())
@app.route("/api/hospitals/<int:hospital_id>/verification",methods=["PATCH"])
def verify_hospital(hospital_id):
    d=request.get_json(silent=True) or {}
    allowed_verification={"Verified","Unverified","Outdated","Unknown"}
    allowed_capability={"Verified","Unknown","Unavailable"}
    verification=d.get("verification_status")
    capability=d.get("capability_status")
    if verification not in allowed_verification:return jsonify(error="Invalid verification_status"),400
    if capability is not None and capability not in allowed_capability:return jsonify(error="Invalid capability_status"),400
    c=get_connection()
    h=c.execute("SELECT id FROM hospitals WHERE id=?",(hospital_id,)).fetchone()
    if not h:c.close();return jsonify(error="Hospital not found"),404
    fields=["verification_status=?","last_fetched=datetime('now')"]
    values=[verification]
    if capability is not None:
        fields.append("capability_status=?");values.append(capability)
    values.append(hospital_id)
    c.execute("UPDATE hospitals SET "+",".join(fields)+" WHERE id=?",values)
    c.commit();c.close()
    log_event(0,f"Hospital {hospital_id} verification recorded: {verification}","Authorized responder")
    return jsonify(message="Hospital verification recorded",hospital_id=hospital_id,verification_status=verification,capability_status=capability)
@app.route("/api/ambulances")
def ambulances():
    c=get_connection();r=[dict(x) for x in c.execute("""SELECT id,code,type,provider,service_region,equipment_category,status,
        availability_status,connection_status,last_update FROM ambulances""").fetchall()];c.close();return jsonify(r)

@app.route("/api/simulate-crash",methods=["POST"])
def simulate():
    d=request.get_json(silent=True) or {}
    try:r=detect_potential_crash(float(d.get("acceleration",0)),float(d.get("rotation",0)),float(d.get("speed_change",0)))
    except (TypeError,ValueError):return jsonify(error="Sensor values must be numeric"),400
    return jsonify(r)

@app.route("/api/devices/register",methods=["POST"])
def register_device():
    d=request.get_json(silent=True) or {};device=str(d.get("device_id","")).strip();name=str(d.get("name","")).strip()
    if not device or not name:return jsonify(error="Device ID and name are required"),400
    c=get_connection();cursor=c.execute("INSERT OR IGNORE INTO devices(device_id,name,status,last_seen) VALUES(?,?,?,?)",(device,name,"Registered","Never seen"))
    if cursor.rowcount==0:c.close();return jsonify(error="Device already exists"),409
    c.commit();c.close();return jsonify(message="Device registered"),201
@app.route("/api/devices")
def devices():
    c=get_connection();r=[dict(x) for x in c.execute("SELECT * FROM devices").fetchall()];c.close();return jsonify(r)
@app.route("/api/devices/telemetry",methods=["POST"])
def telemetry():
    d=request.get_json(silent=True) or {};device=str(d.get("device_id","")).strip()
    if not device:return jsonify(error="device_id is required"),400
    c=get_connection()
    registered=c.execute("SELECT device_id FROM devices WHERE device_id=?",(device,)).fetchone()
    if not registered:c.close();return jsonify(error="Device is not registered"),404
    c.execute("INSERT INTO device_telemetry(device_id,payload,received_at) VALUES(?,?,datetime('now'))",(device,json.dumps(d)))
    c.execute("UPDATE devices SET status='Connected',last_seen=datetime('now') WHERE device_id=?",(device,))
    c.commit();c.close();return jsonify(message="Telemetry received"),202

@app.route("/api/analytics/overview")
def analytics():
    data=dashboard().get_json()
    incidents=data["incidents"];metrics=data["metrics"]
    statuses={}
    for incident in incidents:statuses[incident["status"]]=statuses.get(incident["status"],0)+1
    return jsonify(
        total_incidents=len(incidents),
        statuses=[{"status":status,"count":count} for status,count in statuses.items()],
        hospitals=metrics["registered_facilities"],
        available_ambulances=metrics["available_ambulances"],
        registered_ambulance_resources=metrics["registered_ambulance_resources"],
        connected_ambulances=metrics["connected_ambulances"],
        offline_ambulances=metrics["offline_ambulances"]
    )

@app.route("/api/v1/health")
def health():
    return jsonify(status="ok")

@app.route("/api/v1/openapi.json")
def openapi_document():
    return jsonify(OPENAPI_SPEC)

@app.route("/api/v1/incidents")
def v1_incidents():
    try:
        page=int(request.args.get("page","1"))
        per_page=int(request.args.get("per_page","25"))
    except (TypeError,ValueError):
        return jsonify(error="page and per_page must be integers"),400
    if page<1 or per_page<1 or per_page>100:
        return jsonify(error="page must be positive and per_page must be between 1 and 100"),400
    c=get_connection()
    total=c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    rows=[dict(row) for row in c.execute("""SELECT i.*,h.name AS hospital_name,a.code AS ambulance_code
        FROM incidents i LEFT JOIN hospitals h ON i.assigned_hospital_id=h.id
        LEFT JOIN ambulances a ON i.assigned_ambulance_id=a.id
        ORDER BY i.id DESC LIMIT ? OFFSET ?""",(per_page,(page-1)*per_page)).fetchall()]
    c.close()
    return jsonify(data=rows,pagination={"page":page,"per_page":per_page,"total":total,"pages":(total+per_page-1)//per_page})


VERSIONED_ROUTE_ALIASES = (
    ("/api/v1/dashboard", "dashboard", ["GET"]),
    ("/api/v1/incidents", "create_incident", ["POST"]),
    ("/api/v1/incidents/<int:id>", "incident_detail", ["GET"]),
    ("/api/v1/incidents/<int:id>", "update_incident", ["PATCH"]),
    ("/api/v1/incidents/<int:id>/passport", "passport", ["GET"]),
    ("/api/v1/incidents/<int:id>/location", "location", ["PATCH"]),
    ("/api/v1/incidents/<int:id>/verify-location", "verify_location", ["POST"]),
    ("/api/v1/incidents/<int:id>/timeline", "timeline", ["GET"]),
    ("/api/v1/incidents/<int:id>/status", "status", ["PATCH"]),
    ("/api/v1/facilities/nearby", "nearby_hospitals", ["GET"]),
    ("/api/v1/incidents/<int:id>/facility-matches", "hospital_matches", ["GET"]),
    ("/api/v1/incidents/<int:id>/hospital-selection", "select_hospital", ["POST"]),
    ("/api/v1/incidents/<int:id>/assignments/ambulance", "assign_ambulance", ["POST"]),
    ("/api/v1/incidents/<int:id>/notifications", "prepare_notification", ["POST"]),
    ("/api/v1/incidents/<int:id>/acknowledgements", "simulated_acknowledgement", ["POST"]),
    ("/api/v1/ambulances/nearby", "nearby_ambulances", ["GET"]),
    ("/api/v1/ambulances/<int:ambulance_id>/status", "ambulance_status", ["PATCH"]),
    ("/api/v1/ambulances/<int:ambulance_id>/tracking", "get_ambulance_tracking", ["GET"]),
    ("/api/v1/hospitals", "hospitals", ["GET"]),
    ("/api/v1/hospitals/<int:hospital_id>/verification", "verify_hospital", ["PATCH"]),
    ("/api/v1/ambulances", "ambulances", ["GET"]),
    ("/api/v1/devices", "devices", ["GET"]),
    ("/api/v1/devices/register", "register_device", ["POST"]),
    ("/api/v1/devices/telemetry", "telemetry", ["POST"]),
    ("/api/v1/analytics/overview", "analytics", ["GET"]),
)

for rule, endpoint, methods in VERSIONED_ROUTE_ALIASES:
    app.add_url_rule(rule,endpoint=endpoint,view_func=app.view_functions[endpoint],methods=methods)

if __name__=="__main__":app.run(debug=not production)
