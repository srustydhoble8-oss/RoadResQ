import sys
import math
import json
import os
import hashlib
import hmac
import csv
import io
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
from flask import Flask,g,request,jsonify,send_from_directory,Response
from sqlalchemy import select
from backend.auth import install_auth
from backend.account_provisioning import admin_blueprint
from backend.database import initialize_database,get_connection,get_ranked_hospitals,get_incident_by_id,log_event
from backend.models import Ambulance,AuditLog,Incident,IncidentLocation,IncidentStatusHistory,IncidentVerification,ResponseLog,User
from backend.orm import SessionLocal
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
        "auth.login","auth.logout","ambulance_location",
        "partner_ambulance_location","partner_ambulance_availability"
    }:
        return None
    if not isinstance(request.get_json(silent=True),dict):
        return jsonify(error="A JSON object payload is required"),400

app.register_blueprint(admin_blueprint)

def valid_coordinate_pair(latitude,longitude):
    if isinstance(latitude,bool) or isinstance(longitude,bool):
        return False
    try:
        latitude=float(latitude);longitude=float(longitude)
    except (TypeError,ValueError):
        return False
    return math.isfinite(latitude) and math.isfinite(longitude) and -90<=latitude<=90 and -180<=longitude<=180

LOCATION_SOURCE_ALIASES={
    "browser_gps":"browser_gps",
    "browser geolocation":"browser_gps",
    "manual_map":"manual_map",
    "manual map selection":"manual_map",
    "manual_coordinates":"manual_coordinates",
    "user entered":"manual_coordinates",
    "gps or manual map pin":"unknown",
    "simulated":"simulated",
    "not_captured":"not_captured",
    "not captured":"not_captured",
    "cleared":"cleared",
    "user cleared location":"cleared",
    "unknown":"unknown",
}
LOCATION_VERIFICATION_STATUSES={
    "Pending Verification",
    "Verified",
    "Rejected",
    "Requires Correction",
}

def normalize_location_source(value,has_coordinates):
    if value is None or value=="":
        return "manual_coordinates" if has_coordinates else "not_captured"
    if not isinstance(value,str):
        return None
    source=LOCATION_SOURCE_ALIASES.get(value.strip().lower())
    if source is None:
        return None
    if source in {"browser_gps","manual_map","manual_coordinates"} and not has_coordinates:
        return None
    if source in {"not_captured","cleared"} and has_coordinates:
        return None
    return source

def current_verification_status(db,incident):
    latest=db.scalar(
        select(IncidentVerification)
        .where(IncidentVerification.incident_id==incident.id)
        .order_by(IncidentVerification.id.desc())
        .limit(1)
    )
    if latest:
        return latest.verification_status
    return "Verified" if incident.location_verified or incident.status=="Verified" else "Pending Verification"

def record_location_verification(db,incident,verification_status,notes,actor_id):
    current=current_verification_status(db,incident)
    transitions={
        "Pending Verification":LOCATION_VERIFICATION_STATUSES,
        "Verified":{"Verified","Pending Verification","Rejected","Requires Correction"},
        "Rejected":{"Rejected","Pending Verification"},
        "Requires Correction":{"Requires Correction","Pending Verification","Rejected"},
    }
    if verification_status not in transitions[current]:
        return f"Cannot change location verification from {current} to {verification_status}"
    if verification_status=="Verified" and not valid_coordinate_pair(incident.latitude,incident.longitude):
        return "Cannot verify a location without valid saved coordinates"
    if verification_status in {"Rejected","Requires Correction"} and not notes:
        return f"Notes are required when marking a location {verification_status.lower()}"

    previous_incident_status=incident.status
    incident.location_verified=verification_status=="Verified"
    if incident.status in {"Pending Verification","Verified"}:
        incident.status="Verified" if verification_status=="Verified" else "Pending Verification"
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    incident.updated_at=now
    db.add(
        IncidentVerification(
            incident_id=incident.id,
            verification_status=verification_status,
            verifier_id=actor_id,
            verified_at=now,
            notes=notes or None,
        )
    )
    db.add(
        AuditLog(
            actor_id=actor_id,
            action="incident_location_verification_changed",
            entity_type="incident",
            entity_id=str(incident.id),
            details_json=json.dumps({"verification_status":verification_status}),
        )
    )
    if incident.status!=previous_incident_status:
        db.add(
            IncidentStatusHistory(
                incident_id=incident.id,
                status=incident.status,
                changed_at=now,
                changed_by=actor_id,
                reason=f"Location verification changed to {verification_status}.",
            )
        )
    db.add(
        ResponseLog(
            incident_id=incident.id,
            event=f"Location verification changed to {verification_status}",
            timestamp=now.isoformat(),
            source="Authorized user",
        )
    )
    return None

def format_timestamp(value):
    return value.isoformat() if isinstance(value,datetime) else value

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
    d=request.get_json(silent=True) or {}
    name=d.get("user_name");desc=d.get("description")
    if not isinstance(name,str) or not name.strip() or not isinstance(desc,str) or not desc.strip():
        return jsonify(error="Name and description are required"),400
    name=name.strip();desc=desc.strip()
    if len(name)>160 or len(desc)>5000:
        return jsonify(error="Name must be at most 160 characters and description at most 5000 characters"),400
    raw_lat=d.get("latitude");raw_lon=d.get("longitude")
    try:
        if isinstance(raw_lat,bool) or isinstance(raw_lon,bool):raise ValueError
        lat=None if raw_lat is None else float(raw_lat);lon=None if raw_lon is None else float(raw_lon)
        if (lat is None)!=(lon is None):raise ValueError
        if lat is not None and not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
    except (TypeError,ValueError):return jsonify(error="Invalid or incomplete GPS coordinates"),400
    location_source=normalize_location_source(d.get("location_source"),lat is not None)
    if location_source is None:
        return jsonify(error="location_source must accurately identify GPS, manual, simulated, or uncaptured location data"),400
    accuracy=d.get("gps_accuracy")
    if isinstance(accuracy,bool):
        return jsonify(error="GPS accuracy must be a finite non-negative number"),400
    try:
        accuracy=None if accuracy is None else float(accuracy)
        if accuracy is not None and (not math.isfinite(accuracy) or accuracy<0):return jsonify(error="GPS accuracy must be a finite non-negative number"),400
    except (TypeError,ValueError):return jsonify(error="GPS accuracy must be numeric"),400
    if accuracy is not None and location_source!="browser_gps":
        return jsonify(error="GPS accuracy may only be supplied for a browser GPS location"),400
    people_count=d.get("people_count")
    if people_count in ("",None):
        people_count=None
    elif isinstance(people_count,bool) or not isinstance(people_count,int) or people_count<0:
        return jsonify(error="people_count must be a non-negative integer"),400
    created_at=datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal.begin() as db:
        incident=Incident(
            user_name=name,
            description=desc,
            road_name=str(d.get("road_name") or "Unknown").strip(),
            direction=str(d.get("direction") or d.get("travel_direction") or "Unknown").strip(),
            travel_direction=str(d.get("travel_direction") or d.get("direction") or "Unknown").strip(),
            carriageway=str(d.get("carriageway") or "Unknown").strip(),
            landmark=str(d.get("landmark") or "").strip(),
            kilometre_marker=str(d.get("kilometre_marker") or "").strip(),
            access_point=str(d.get("access_point") or "").strip(),
            latitude=lat,
            longitude=lon,
            gps_accuracy=accuracy,
            location_source=location_source,
            location_verified=False,
            status="Pending Verification",
            people_count=people_count,
            additional_location_notes=str(d.get("additional_location_notes") or "").strip(),
            source=str(d.get("source") or "Web application").strip(),
            created_at=created_at,
            updated_at=created_at,
        )
        db.add(incident)
        db.flush()
        db.add(
            IncidentVerification(
                incident_id=incident.id,
                verification_status="Pending Verification",
                notes="Incident created; location is awaiting verification.",
            )
        )
        db.add(
            IncidentStatusHistory(
                incident_id=incident.id,
                status="Pending Verification",
                changed_by=g.current_user["id"],
                reason="Incident created.",
            )
        )
        db.add(
            AuditLog(
                actor_id=g.current_user["id"],
                action="incident_created",
                entity_type="incident",
                entity_id=str(incident.id),
                details_json=json.dumps({"location_source":location_source}),
            )
        )
        db.add(ResponseLog(incident_id=incident.id,event="Incident created",timestamp=created_at.isoformat(),source="Authorized user"))
        if lat is not None:
            db.add(
                IncidentLocation(
                    incident_id=incident.id,
                    latitude=lat,
                    longitude=lon,
                    accuracy=accuracy,
                    source=location_source,
                    recorded_by=g.current_user["id"],
                )
            )
            db.add(ResponseLog(incident_id=incident.id,event="Incident location captured",timestamp=created_at.isoformat(),source=location_source))
        id=incident.id
    return jsonify(message="Rescue Passport created",incident_id=id),201

@app.route("/api/incidents/<int:id>")
def incident_detail(id):
    i=get_incident_by_id(id);return jsonify(i) if i else (jsonify(error="Incident not found"),404)

@app.route("/api/incidents/<int:id>",methods=["PATCH"])
def update_incident(id):
    d=request.get_json(silent=True) or {}
    allowed={"user_name","description"}
    unknown=set(d)-allowed
    if unknown:return jsonify(error="Location and incident-detail corrections must use their dedicated fields"),400
    fields={}
    for field,max_length in (("user_name",160),("description",5000)):
        if field in d:
            if not isinstance(d[field],str) or not d[field].strip() or len(d[field].strip())>max_length:
                return jsonify(error=f"{field} must be non-empty text of at most {max_length} characters"),400
            fields[field]=d[field].strip()
    if not fields:return jsonify(error="No valid incident fields supplied"),400
    with SessionLocal.begin() as db:
        incident=db.get(Incident,id)
        if incident is None:return jsonify(error="Incident not found"),404
        for field,value in fields.items():setattr(incident,field,value)
        incident.updated_at=datetime.now(timezone.utc).replace(tzinfo=None)
        db.add(
            AuditLog(
                actor_id=g.current_user["id"],
                action="incident_details_updated",
                entity_type="incident",
                entity_id=str(id),
                details_json=json.dumps({"changed_fields":sorted(fields)}),
            )
        )
        db.add(ResponseLog(incident_id=id,event="Incident details updated",timestamp=datetime_now(),source="Authorized user"))
    return jsonify(message="Incident updated",incident=get_incident_by_id(id))

@app.route("/api/incidents/<int:id>/passport")
def passport(id):
    i=get_incident_by_id(id)
    if not i:return jsonify(error="Incident not found"),404
    with SessionLocal() as db:
        verification_rows=db.execute(
            select(IncidentVerification,User.display_name)
            .outerjoin(User,User.id==IncidentVerification.verifier_id)
            .where(IncidentVerification.incident_id==id)
            .order_by(IncidentVerification.id.desc())
            .limit(50)
        ).all()
        location_rows=db.scalars(
            select(IncidentLocation)
            .where(IncidentLocation.incident_id==id)
            .order_by(IncidentLocation.id.desc())
            .limit(50)
        ).all()
        current_status=(
            verification_rows[0][0].verification_status
            if verification_rows
            else ("Verified" if i.get("location_verified") or i.get("status")=="Verified" else "Pending Verification")
        )
        i["verification_status"]=current_status
        i["verification_history"]=[
            {
                "status":row.verification_status,
                "verified_at":format_timestamp(row.verified_at),
                "verifier_id":row.verifier_id,
                "verifier_name":verifier_name,
                "notes":row.notes,
            }
            for row,verifier_name in verification_rows
        ]
        i["location_history"]=[
            {
                "latitude":row.latitude,
                "longitude":row.longitude,
                "gps_accuracy":row.accuracy,
                "source":row.source,
                "captured_at":format_timestamp(row.captured_at),
                "recorded_by":row.recorded_by,
            }
            for row in location_rows
        ]
    result=generate_rescue_passport(i)
    c=get_connection()
    hospital=c.execute("SELECT id,name,capability,availability FROM hospitals WHERE id=?",(i.get("assigned_hospital_id"),)).fetchone() if i.get("assigned_hospital_id") else None
    ambulance=c.execute("SELECT id,code,type,status FROM ambulances WHERE id=?",(i.get("assigned_ambulance_id"),)).fetchone() if i.get("assigned_ambulance_id") else None
    notification=c.execute("SELECT * FROM hospital_notifications WHERE incident_id=? ORDER BY id DESC LIMIT 1",(id,)).fetchone()
    timeline=[dict(r) for r in c.execute("""
        SELECT id event_id,incident_id,event,timestamp,source,
               previous_status,new_status,responsible_actor_id,
               related_resource_type,related_resource_id
        FROM response_logs WHERE incident_id=? ORDER BY id
    """,(id,))]
    c.close()
    result["response"]={"hospital":dict(hospital) if hospital else None,"ambulance":dict(ambulance) if ambulance else None,"notification":dict(notification) if notification else None,"timeline":timeline}
    return jsonify(result)

@app.route("/api/incidents/<int:id>/location",methods=["PATCH"])
def location(id):
    d=request.get_json(silent=True) or {}
    allowed={"road_name","travel_direction","direction","carriageway","kilometre_marker","landmark","access_point","gps_accuracy","location_source","people_count","additional_location_notes","latitude","longitude"}
    unknown=set(d)-allowed
    if unknown:return jsonify(error=f"Unsupported location fields: {', '.join(sorted(unknown))}"),400
    fields=dict(d)
    if ("latitude" in fields)!=("longitude" in fields):
        return jsonify(error="GPS updates must include both latitude and longitude"),400
    if "gps_accuracy" in fields and fields["gps_accuracy"] is not None:
        if isinstance(fields["gps_accuracy"],bool):
            return jsonify(error="GPS accuracy must be a finite non-negative number"),400
        try:
            fields["gps_accuracy"]=float(fields["gps_accuracy"])
            if not math.isfinite(fields["gps_accuracy"]) or fields["gps_accuracy"]<0:return jsonify(error="GPS accuracy must be a finite non-negative number"),400
        except (TypeError,ValueError):return jsonify(error="GPS accuracy must be non-negative"),400
    if "travel_direction" not in fields and "direction" in fields:fields["travel_direction"]=fields.pop("direction")
    if "latitude" in fields or "longitude" in fields:
        lat=fields.get("latitude");lon=fields.get("longitude")
        try:
            if isinstance(lat,bool) or isinstance(lon,bool):raise ValueError
            lat=None if lat is None else float(lat);lon=None if lon is None else float(lon)
            if (lat is None)!=(lon is None):return jsonify(error="GPS coordinates must include both latitude and longitude"),400
            if lat is not None and not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
            if "latitude" in fields:fields["latitude"]=lat
            if "longitude" in fields:fields["longitude"]=lon
        except (TypeError,ValueError):return jsonify(error="Invalid GPS coordinates"),400
    text_fields={"road_name":160,"travel_direction":80,"carriageway":80,"kilometre_marker":80,"landmark":500,"access_point":500,"additional_location_notes":2000}
    for field,max_length in text_fields.items():
        if field in fields:
            if not isinstance(fields[field],str):return jsonify(error=f"{field} must be text"),400
            fields[field]=fields[field].strip()
            if len(fields[field])>max_length:return jsonify(error=f"{field} must be {max_length} characters or fewer"),400
    if "people_count" in fields and fields["people_count"] is not None:
        if isinstance(fields["people_count"],bool) or not isinstance(fields["people_count"],int) or fields["people_count"]<0:
            return jsonify(error="people_count must be a non-negative integer"),400

    with SessionLocal.begin() as db:
        incident=db.get(Incident,id)
        if incident is None:return jsonify(error="Incident not found"),404
        candidate_lat=fields.get("latitude",incident.latitude)
        candidate_lon=fields.get("longitude",incident.longitude)
        has_coordinates=valid_coordinate_pair(candidate_lat,candidate_lon)
        if (candidate_lat is not None or candidate_lon is not None) and not has_coordinates:
            return jsonify(error="Correct the saved location with a complete, valid coordinate pair"),400
        coordinate_changed=("latitude" in fields or "longitude" in fields) and (
            candidate_lat!=incident.latitude or candidate_lon!=incident.longitude
        )
        requested_source=fields.get("location_source")
        source_was_supplied="location_source" in d
        if requested_source is None and coordinate_changed:
            requested_source="cleared" if candidate_lat is None and candidate_lon is None else "manual_coordinates"
        elif requested_source is None:
            requested_source=incident.location_source or "unknown"
        normalized_source=normalize_location_source(
            requested_source,
            has_coordinates,
        )
        if normalized_source is None:
            return jsonify(error="location_source does not match the saved coordinate state"),400
        fields["location_source"]=normalized_source
        if coordinate_changed and "gps_accuracy" not in fields:
            fields["gps_accuracy"]=None
        if source_was_supplied and normalized_source!="browser_gps" and "gps_accuracy" not in d:
            fields["gps_accuracy"]=None
        if "gps_accuracy" in fields and fields["gps_accuracy"] is not None and normalized_source!="browser_gps":
            return jsonify(error="GPS accuracy may only be supplied for a browser GPS location"),400
        changed_fields=[]
        for field,value in fields.items():
            if getattr(incident,field)!=value:
                setattr(incident,field,value)
                changed_fields.append(field)
        if not changed_fields:
            return jsonify(message="Location is unchanged",incident=get_incident_by_id(id))

        now=datetime.now(timezone.utc).replace(tzinfo=None)
        incident.updated_at=now
        db.add(
            IncidentLocation(
                incident_id=id,
                latitude=incident.latitude,
                longitude=incident.longitude,
                accuracy=incident.gps_accuracy,
                source=incident.location_source or "unknown",
                captured_at=now,
                recorded_by=g.current_user["id"],
            )
        )
        verification=current_verification_status(db,incident)
        if verification!="Pending Verification":
            incident.location_verified=False
            if incident.status=="Verified":incident.status="Pending Verification"
            db.add(
                IncidentVerification(
                    incident_id=id,
                    verification_status="Pending Verification",
                    verifier_id=g.current_user["id"],
                    verified_at=now,
                    notes="Location information changed; verification is required again.",
                )
            )
            if incident.status=="Pending Verification":
                db.add(
                    IncidentStatusHistory(
                        incident_id=id,
                        status="Pending Verification",
                        changed_at=now,
                        changed_by=g.current_user["id"],
                        reason="Location information changed; verification is required again.",
                    )
                )
        db.add(
            AuditLog(
                actor_id=g.current_user["id"],
                action="incident_location_updated",
                entity_type="incident",
                entity_id=str(id),
                details_json=json.dumps({"changed_fields":sorted(changed_fields),"location_source":incident.location_source}),
            )
        )
        db.add(
            ResponseLog(
                incident_id=id,
                event="Incident location information updated",
                timestamp=now.isoformat(),
                source="Authorized user",
            )
        )
    return jsonify(message="Location updated",incident=get_incident_by_id(id))

@app.route("/api/incidents/<int:id>/verify-location",methods=["POST"])
def verify_location(id):
    d=request.get_json(silent=True) or {}
    if "verification_status" in d and "verified" in d:
        return jsonify(error="Supply verification_status or verified, not both"),400
    if "verification_status" in d:
        next_status=d["verification_status"]
    elif "verified" in d and isinstance(d["verified"],bool):
        next_status="Verified" if d["verified"] else "Pending Verification"
    else:
        return jsonify(error="A boolean verified value or verification_status is required"),400
    if next_status not in LOCATION_VERIFICATION_STATUSES:
        return jsonify(error="Invalid location verification status"),400
    notes=d.get("notes","")
    if not isinstance(notes,str) or len(notes)>1000:
        return jsonify(error="Verification notes must be 1000 characters or fewer"),400
    notes=notes.strip()
    with SessionLocal.begin() as db:
        incident=db.get(Incident,id)
        if incident is None:return jsonify(error="Incident not found"),404
        error=record_location_verification(db,incident,next_status,notes,g.current_user["id"])
        if error:return jsonify(error=error),409 if error.startswith("Cannot change") else 400
    return jsonify(passport=passport(id).get_json())

@app.route("/api/incidents/<int:id>/timeline")
def timeline(id):
    if not get_incident_by_id(id):return jsonify(error="Incident not found"),404
    c=get_connection()
    r=[dict(x) for x in c.execute("""
        SELECT id event_id,incident_id,event,timestamp,source,
               previous_status,new_status,responsible_actor_id,
               related_resource_type,related_resource_id
        FROM response_logs WHERE incident_id=? ORDER BY id
    """,(id,))]
    c.close()
    return jsonify(events=r)

@app.route("/api/incidents/<int:id>/status",methods=["PATCH"])
def status(id):
    d=request.get_json(silent=True) or {};allowed={"Pending Verification","Verified","Response Assigned","Resolved"}
    allowed={"Pending Verification","Verified","Response Assigned","En Route","At Scene","Transporting","At Hospital","Resolved","Cancelled"}
    if d.get("status") not in allowed:return jsonify(error="Invalid incident status"),400
    if d["status"] in {"Pending Verification","Verified"}:
        notes=d.get("notes","")
        if not isinstance(notes,str) or len(notes)>1000:
            return jsonify(error="Verification notes must be 1000 characters or fewer"),400
        with SessionLocal.begin() as db:
            incident=db.get(Incident,id)
            if incident is None:return jsonify(error="Incident not found"),404
            error=record_location_verification(db,incident,d["status"],notes.strip(),g.current_user["id"])
            if error:return jsonify(error=error),409 if error.startswith("Cannot change") else 400
            current_status=incident.status
        return jsonify(status=current_status,verification_status=d["status"])
    c=get_connection()
    incident_row=c.execute("SELECT status,assigned_ambulance_id FROM incidents WHERE id=?",(id,)).fetchone()
    if not incident_row:c.close();return jsonify(error="Incident not found"),404
    previous_status=incident_row["status"]
    transitions={
        "Pending Verification":{"Verified","Cancelled","Pending Verification"},
        "Verified":{"Response Assigned","Resolved","Cancelled","Verified"},
        "Response Assigned":{"En Route","At Scene","Transporting","At Hospital","Resolved","Cancelled","Verified","Response Assigned"},
        "En Route":{"At Scene","Transporting","At Hospital","Resolved","Cancelled"},
        "At Scene":{"Transporting","At Hospital","Resolved","Cancelled"},
        "Transporting":{"At Hospital","Resolved","Cancelled"},
        "At Hospital":{"Resolved","Cancelled"},
        "Resolved":set(),
        "Cancelled":set(),
    }
    if d["status"] not in transitions.get(previous_status or "Pending Verification",set()):
        c.close();return jsonify(error=f"Invalid incident transition from {previous_status or 'Pending Verification'} to {d['status']}"),409
    if previous_status=="Resolved" and d["status"]=="Resolved":c.close();return jsonify(error="Incident is already resolved"),409
    r=c.execute("UPDATE incidents SET status=?,updated_at=datetime('now') WHERE id=?",(d["status"],id));c.commit();c.close()
    if r.rowcount==0:return jsonify(error="Incident not found"),404
    if d["status"]=="Resolved":
        c=get_connection();assigned=c.execute("SELECT assigned_ambulance_id FROM incidents WHERE id=?",(id,)).fetchone()
        if assigned and assigned["assigned_ambulance_id"]:
            c.execute("UPDATE ambulances SET status='Available',availability_status='Available',availability_updated_at=datetime('now'),last_update=datetime('now') WHERE id=?",(assigned["assigned_ambulance_id"],))
            c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                         VALUES(?,?,?,?,?,?)""",(id,assigned["assigned_ambulance_id"],"Completed",datetime_now(),g.current_user["id"],"Incident completed"))
        c.commit();c.close()
    log_event(id,f"Incident status updated to {d['status']}","Authorized user")
    with SessionLocal.begin() as db:
        append_workflow_event(db,id,f"Incident status changed to {d['status']}","Authorized user",
                              g.current_user["id"],previous_status,d["status"],"incident",id)
    return jsonify(status=d["status"])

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
        ambulance=c.execute("SELECT id,code,status,availability_status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
        if not hospital or not ambulance:
            c.rollback();return jsonify(error="Select valid hospital and ambulance"),400
        if ambulance["status"]!="Available" or ambulance["availability_status"] not in {None,"Available"}:
            c.rollback();return jsonify(error="Ambulance is not available"),409
        conflicting=c.execute("""SELECT id FROM incidents
                                 WHERE assigned_ambulance_id=? AND id!=? AND status!='Resolved'
                                 LIMIT 1""",(ambulance_id,id)).fetchone()
        if conflicting:
            c.rollback();return jsonify(error="Ambulance is already assigned to another active incident"),409
        previous=c.execute("SELECT assigned_ambulance_id,status FROM incidents WHERE id=?",(id,)).fetchone()
        previous_ambulance_id=previous["assigned_ambulance_id"]
        c.execute("UPDATE incidents SET assigned_hospital_id=?,assigned_ambulance_id=?,status='Response Assigned' WHERE id=?",(hospital_id,ambulance_id,id))
        c.execute("UPDATE ambulances SET status='Assigned',availability_status='Unavailable',availability_updated_at=datetime('now') WHERE id=? AND status='Available'",(ambulance_id,))
        if c.execute("SELECT changes()").fetchone()[0]!=1:
            c.rollback();return jsonify(error="Ambulance is no longer available"),409
        c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                     VALUES(?,?,?,?,?,?)""",(id,ambulance_id,"Assigned",datetime_now(),g.current_user["id"],"Incident dispatch assignment"))
        if previous_ambulance_id and previous_ambulance_id!=ambulance_id:
            c.execute("""UPDATE ambulances SET status='Available',availability_status='Available',availability_updated_at=datetime('now')
                         WHERE id=? AND NOT EXISTS (
                           SELECT 1 FROM incidents WHERE assigned_ambulance_id=? AND id!=? AND status!='Resolved'
                         )""",(previous_ambulance_id,previous_ambulance_id,id))
            c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                         VALUES(?,?,?,?,?,?)""",(id,previous_ambulance_id,"Reassigned",datetime_now(),g.current_user["id"],"Safe reassignment"))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    log_event(id,f"{ambulance['code']} assigned and {hospital['name']} selected","Authorized dispatcher")
    with SessionLocal.begin() as db:
        append_workflow_event(db,id,f"Ambulance {ambulance['code']} assigned",
                              "Authorized dispatcher",g.current_user["id"],None,"Response Assigned","ambulance",ambulance_id)
        db.add(AuditLog(actor_id=g.current_user["id"],action="ambulance_assigned",entity_type="incident",
                        entity_id=str(id),details_json=json.dumps({"ambulance_id":ambulance_id,"hospital_id":hospital_id})))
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
    ambulance=c.execute("SELECT id,code,status,availability_status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
    if not ambulance:return jsonify(error="Ambulance not found"),404
    if ambulance["status"]!="Available" or ambulance["availability_status"] not in {None,"Available"}:
        c.close();return jsonify(error="Ambulance is not available"),409
    conflicting=c.execute("""SELECT id FROM incidents
                             WHERE assigned_ambulance_id=? AND id!=? AND status!='Resolved'
                             LIMIT 1""",(ambulance_id,id)).fetchone()
    if conflicting:
        c.close();return jsonify(error="Ambulance is already assigned to another active incident"),409
    hospital=None
    if hospital_id is not None:
        hospital=c.execute("SELECT id,name FROM hospitals WHERE id=?",(hospital_id,)).fetchone()
        if not hospital:c.close();return jsonify(error="Hospital not found"),404
    previous=c.execute("SELECT assigned_ambulance_id FROM incidents WHERE id=?",(id,)).fetchone()
    previous_ambulance_id=previous["assigned_ambulance_id"] if previous else None
    c.execute("UPDATE incidents SET assigned_ambulance_id=?,assigned_hospital_id=COALESCE(?,assigned_hospital_id),status='Response Assigned' WHERE id=?",(ambulance_id,hospital_id,id))
    c.execute("UPDATE ambulances SET status='Assigned',availability_status='Unavailable',last_update=datetime('now'),availability_updated_at=datetime('now') WHERE id=?",(ambulance_id,))
    c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                 VALUES(?,?,?,?,?,?)""",(id,ambulance_id,"Assigned",datetime_now(),g.current_user["id"],"Ambulance assignment"))
    if previous_ambulance_id and previous_ambulance_id!=ambulance_id:
        c.execute("""UPDATE ambulances SET status='Available',availability_status='Available',availability_updated_at=datetime('now')
                     WHERE id=? AND NOT EXISTS (
                       SELECT 1 FROM incidents WHERE assigned_ambulance_id=? AND id!=? AND status!='Resolved'
                     )""",(previous_ambulance_id,previous_ambulance_id,id))
        c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                     VALUES(?,?,?,?,?,?)""",(id,previous_ambulance_id,"Reassigned",datetime_now(),g.current_user["id"],"Safe reassignment"))
    c.commit();c.close()
    log_event(id,f"Ambulance {ambulance['code']} assigned locally","Dispatcher")
    with SessionLocal.begin() as db:
        append_workflow_event(db,id,f"Ambulance {ambulance['code']} assigned","Authorized dispatcher",
                              g.current_user["id"],None,"Response Assigned","ambulance",ambulance_id)
        db.add(AuditLog(actor_id=g.current_user["id"],action="ambulance_assigned",entity_type="incident",
                        entity_id=str(id),details_json=json.dumps({"ambulance_id":ambulance_id,"hospital_id":hospital_id})))
    if hospital:log_event(id,f"Hospital candidate {hospital['name']} selected locally","Dispatcher")
    return jsonify(message="Ambulance assignment recorded in local database",incident_id=id,ambulance_id=ambulance_id)

def organization_resource_ids(resource_type):
    c=get_connection()
    try:
        rows=c.execute("""
            SELECT DISTINCT l.resource_id
            FROM organization_resource_links l
            JOIN organization_members m ON m.organization_id=l.organization_id
            WHERE m.user_id=? AND l.resource_type=? AND m.member_role=?
        """,(g.current_user["id"],resource_type,resource_type+"_partner")).fetchall()
        return [row["resource_id"] for row in rows]
    finally:
        c.close()

def append_workflow_event(db,incident_id,event,source,actor_id,previous_status=None,new_status=None,resource_type=None,resource_id=None):
    db.add(ResponseLog(
        incident_id=incident_id,
        event=event,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        source=source,
        responsible_actor_id=actor_id,
        previous_status=previous_status,
        new_status=new_status,
        related_resource_type=resource_type,
        related_resource_id=str(resource_id) if resource_id is not None else None,
    ))

@app.route("/api/v1/partners/hospital/dashboard")
def hospital_partner_dashboard():
    hospital_ids=organization_resource_ids("hospital")
    if not hospital_ids:
        return jsonify(hospitals=[],notifications=[],message="No hospital facility is linked to this partner account")
    placeholders=",".join("?" for _ in hospital_ids)
    c=get_connection()
    hospitals=[dict(r) for r in c.execute(f"SELECT * FROM hospitals WHERE id IN ({placeholders})",hospital_ids).fetchall()]
    notifications=[dict(r) for r in c.execute(f"""
        SELECT n.*,i.status incident_status,i.description incident_description,i.road_name,
               i.latitude incident_latitude,i.longitude incident_longitude,i.people_count
        FROM hospital_notifications n
        JOIN incidents i ON i.id=n.incident_id
        WHERE n.hospital_id IN ({placeholders})
        ORDER BY n.id DESC
    """,hospital_ids).fetchall()]
    c.close()
    c_profile=get_connection()
    organizations=[dict(r) for r in c_profile.execute("""
        SELECT o.* FROM organizations o
        JOIN organization_members m ON m.organization_id=o.id
        WHERE m.user_id=? AND o.organization_type='hospital'
        ORDER BY o.name
    """,(g.current_user["id"],)).fetchall()]
    c_profile.close()
    return jsonify(profile={"id":g.current_user["id"],"name":g.current_user["display_name"],"email":g.current_user["email"]},
                   organizations=organizations,hospitals=hospitals,notifications=notifications,
                   simulation_notice="Notifications are local simulation records; no external hospital message was sent.")

@app.route("/api/v1/partners/hospital/notifications/<int:notification_id>/acknowledge",methods=["POST"])
def hospital_partner_ack(notification_id):
    d=request.get_json(silent=True) or {}
    readiness=d.get("preparedness","Ready")
    allowed={"Ready","Preparing","Limited","Not Available"}
    if readiness not in allowed:
        return jsonify(error="preparedness must be Ready, Preparing, Limited or Not Available"),400
    ids=set(organization_resource_ids("hospital"))
    c=get_connection()
    notification=c.execute("SELECT * FROM hospital_notifications WHERE id=?",(notification_id,)).fetchone()
    if not notification:
        c.close();return jsonify(error="Notification not found"),404
    if notification["hospital_id"] not in ids:
        c.close();return jsonify(error="This notification is not addressed to your facility"),403
    if notification["status"] not in {"Prepared","Sent"}:
        c.close();return jsonify(error="Notification cannot be acknowledged from its current state"),409
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("""
        UPDATE hospital_notifications
        SET status='Acknowledged',preparedness=?,acknowledged_at=?,acknowledgement_mode='Hospital partner acknowledgement',
            updated_at=?
        WHERE id=?
    """,(readiness,now,now,notification_id))
    c.execute("UPDATE incidents SET hospital_ack='Acknowledged' WHERE id=?",(notification["incident_id"],))
    facility_availability="Available" if readiness=="Ready" else "Limited" if readiness=="Limited" else "Unavailable" if readiness=="Not Available" else "Unknown"
    c.execute("UPDATE hospitals SET availability_status=?,last_updated=? WHERE id=?",(facility_availability,now.isoformat(),notification["hospital_id"]))
    c.commit();c.close()
    with SessionLocal.begin() as db:
        append_workflow_event(db,notification["incident_id"],f"Hospital notification acknowledged; readiness: {readiness}",
                              "Hospital partner",g.current_user["id"],notification["status"],"Acknowledged","hospital",notification["hospital_id"])
    return jsonify(message="Hospital notification acknowledged",notification_id=notification_id,preparedness=readiness)

@app.route("/api/v1/partners/hospital/notifications/<int:notification_id>/decline",methods=["POST"])
def hospital_partner_decline(notification_id):
    d=request.get_json(silent=True) or {}
    reason=d.get("reason")
    if not isinstance(reason,str) or not reason.strip():
        return jsonify(error="A decline reason is required"),400
    reason=reason.strip()
    ids=set(organization_resource_ids("hospital"))
    c=get_connection()
    notification=c.execute("SELECT * FROM hospital_notifications WHERE id=?",(notification_id,)).fetchone()
    if not notification:
        c.close();return jsonify(error="Notification not found"),404
    if notification["hospital_id"] not in ids:
        c.close();return jsonify(error="This notification is not addressed to your facility"),403
    if notification["status"] not in {"Prepared","Sent"}:
        c.close();return jsonify(error="Notification cannot be declined from its current state"),409
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("""
        UPDATE hospital_notifications
        SET status='Declined',decline_reason=?,declined_at=?,preparedness='Not Available',updated_at=?
        WHERE id=?
    """,(reason,now,now,notification_id))
    c.commit();c.close()
    with SessionLocal.begin() as db:
        append_workflow_event(db,notification["incident_id"],"Hospital notification declined",
                              "Hospital partner",g.current_user["id"],notification["status"],"Declined","hospital",notification["hospital_id"])
    return jsonify(message="Hospital notification declined",notification_id=notification_id,reason=reason)

@app.route("/api/v1/partners/hospital/notifications/<int:notification_id>/readiness",methods=["PATCH"])
def hospital_partner_readiness(notification_id):
    d=request.get_json(silent=True) or {}
    readiness=d.get("preparedness")
    allowed={"Ready","Preparing","Limited","Not Available"}
    if readiness not in allowed:
        return jsonify(error="preparedness must be Ready, Preparing, Limited or Not Available"),400
    ids=set(organization_resource_ids("hospital"))
    c=get_connection()
    notification=c.execute("SELECT * FROM hospital_notifications WHERE id=?",(notification_id,)).fetchone()
    if not notification:
        c.close();return jsonify(error="Notification not found"),404
    if notification["hospital_id"] not in ids:
        c.close();return jsonify(error="This notification is not addressed to your facility"),403
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("UPDATE hospital_notifications SET preparedness=?,updated_at=? WHERE id=?",(readiness,now,notification_id))
    facility_availability="Available" if readiness=="Ready" else "Limited" if readiness=="Limited" else "Unavailable" if readiness=="Not Available" else "Unknown"
    c.execute("UPDATE hospitals SET availability_status=?,last_updated=? WHERE id=?",(facility_availability,now.isoformat(),notification["hospital_id"]))
    c.commit();c.close()
    return jsonify(message="Readiness status updated",notification_id=notification_id,preparedness=readiness)

@app.route("/api/v1/partners/ambulance/dashboard")
def ambulance_partner_dashboard():
    ambulance_ids=organization_resource_ids("ambulance")
    if not ambulance_ids:
        return jsonify(ambulances=[],incidents=[],assignments=[],message="No ambulance resource is linked to this partner account")
    placeholders=",".join("?" for _ in ambulance_ids)
    c=get_connection()
    ambulances=[dict(r) for r in c.execute(f"SELECT * FROM ambulances WHERE id IN ({placeholders})",ambulance_ids).fetchall()]
    incidents=[dict(r) for r in c.execute(f"""
        SELECT i.* FROM incidents i
        WHERE i.assigned_ambulance_id IN ({placeholders})
        ORDER BY i.id DESC
    """,ambulance_ids).fetchall()]
    assignments=[dict(r) for r in c.execute(f"""
        SELECT * FROM ambulance_assignments
        WHERE ambulance_id IN ({placeholders})
        ORDER BY id DESC
    """,ambulance_ids).fetchall()]
    c.close()
    c_profile=get_connection()
    organizations=[dict(r) for r in c_profile.execute("""
        SELECT o.* FROM organizations o
        JOIN organization_members m ON m.organization_id=o.id
        WHERE m.user_id=? AND o.organization_type='ambulance'
        ORDER BY o.name
    """,(g.current_user["id"],)).fetchall()]
    c_profile.close()
    return jsonify(profile={"id":g.current_user["id"],"name":g.current_user["display_name"],"email":g.current_user["email"]},
                   organizations=organizations,ambulances=ambulances,incidents=incidents,assignments=assignments)

@app.route("/api/v1/partners/ambulance/<int:ambulance_id>/availability",methods=["PATCH"])
def ambulance_partner_availability(ambulance_id):
    if ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    d=request.get_json(silent=True) or {}
    status=d.get("availability_status")
    if status not in {"Available","Unavailable","Offline","Unknown"}:
        return jsonify(error="Invalid availability status"),400
    c=get_connection()
    ambulance=c.execute("SELECT status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
    if not ambulance:
        c.close();return jsonify(error="Ambulance not found"),404
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("""UPDATE ambulances SET availability_status=?,availability_updated_at=?,last_authenticated_at=?,
                 connection_status='Connected',last_update=? WHERE id=?""",(status,now.isoformat(),now.isoformat(),now,ambulance_id))
    c.commit();c.close()
    with SessionLocal.begin() as db:
        ambulance=db.get(Ambulance,ambulance_id)
        if ambulance:
            db.add(AuditLog(actor_id=g.current_user["id"],action="ambulance_availability_updated",entity_type="ambulance",entity_id=str(ambulance_id),details_json=json.dumps({"availability_status":status})))
    return jsonify(message="Availability updated",availability_status=status)

@app.route("/api/v1/partners/ambulance/<int:ambulance_id>/location",methods=["POST"])
def ambulance_partner_location(ambulance_id):
    if ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    d=request.get_json(silent=True) or {}
    if not valid_coordinate_pair(d.get("latitude"),d.get("longitude")):
        return jsonify(error="A valid latitude and longitude pair is required"),400
    accuracy=d.get("accuracy")
    if accuracy is not None:
        if isinstance(accuracy,bool):return jsonify(error="accuracy must be non-negative"),400
        accuracy=float(accuracy)
        if not math.isfinite(accuracy) or accuracy<0:return jsonify(error="accuracy must be non-negative"),400
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c=get_connection()
    if not c.execute("SELECT id FROM ambulances WHERE id=?",(ambulance_id,)).fetchone():
        c.close();return jsonify(error="Ambulance not found"),404
    c.execute("INSERT INTO ambulance_locations(ambulance_id,latitude,longitude,accuracy,recorded_at) VALUES(?,?,?,?,?)",(ambulance_id,float(d["latitude"]),float(d["longitude"]),accuracy,now))
    c.execute("""UPDATE ambulances SET latitude=?,longitude=?,last_update=?,last_authenticated_at=?,
                 connection_status='Connected' WHERE id=?""",(float(d["latitude"]),float(d["longitude"]),now,now.isoformat(),ambulance_id))
    c.commit();c.close()
    return jsonify(message="Ambulance location recorded",ambulance_id=ambulance_id,recorded_at=now.isoformat())

@app.route("/api/v1/partners/ambulance/<int:ambulance_id>/status",methods=["PATCH"])
def ambulance_partner_status(ambulance_id):
    if ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    d=request.get_json(silent=True) or {}
    status=d.get("status")
    allowed={"Available","Assigned","En Route","Arrived at Incident","At Scene","Transporting","At Hospital","Offline","Unknown","Cancelled"}
    if status not in allowed:
        return jsonify(error="Invalid ambulance response status"),400
    c=get_connection()
    ambulance=c.execute("SELECT status FROM ambulances WHERE id=?",(ambulance_id,)).fetchone()
    if not ambulance:
        c.close();return jsonify(error="Ambulance not found"),404
    previous=ambulance["status"] or "Unknown"
    normalized_status="At Scene" if status=="Arrived at Incident" else status
    allowed_transitions={
        "Unknown":{"Assigned","Available","Offline","Unknown"},
        "Available":{"Assigned","En Route","Arrived at Incident","At Scene","Offline","Unknown","Available"},
        "Assigned":{"En Route","Arrived at Incident","At Scene","Offline","Cancelled"},
        "En Route":{"Arrived at Incident","At Scene","Offline","Cancelled"},
        "At Scene":{"Transporting","At Hospital","Offline","Cancelled"},
        "Transporting":{"At Hospital","Offline","Cancelled"},
        "At Hospital":{"Available","Offline","Unknown"},
        "Offline":{"Available","Unknown","Offline"},
        "Cancelled":{"Available","Offline","Unknown"},
    }
    if normalized_status not in allowed_transitions.get(previous,{"Unknown"}):
        c.close();return jsonify(error=f"Invalid ambulance transition from {previous} to {normalized_status}"),409
    incident=c.execute("SELECT assigned_ambulance_id,assigned_hospital_id,id FROM incidents WHERE assigned_ambulance_id=? ORDER BY id DESC LIMIT 1",(ambulance_id,)).fetchone()
    incident_id=incident["id"] if incident else None
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("UPDATE ambulances SET status=?,last_update=? WHERE id=?",(normalized_status,now,ambulance_id))
    c.execute("""INSERT INTO ambulance_status_history(ambulance_id,incident_id,previous_status,new_status,changed_at,changed_by)
                 VALUES(?,?,?,?,?,?)""",(ambulance_id,incident_id,previous,normalized_status,now,g.current_user["id"]))
    c.commit();c.close()
    if incident_id:
        incident_status={"At Scene":"Response Assigned","Transporting":"Transporting","At Hospital":"At Hospital","Cancelled":"Verified","Available":"Resolved"}.get(normalized_status)
        with SessionLocal.begin() as db:
            append_workflow_event(db,incident_id,f"Ambulance response status changed to {normalized_status}",
                                  "Ambulance partner",g.current_user["id"],previous,normalized_status,"ambulance",ambulance_id)
            if incident_status and incident_status!="Resolved":
                incident=db.get(Incident,incident_id)
                if incident:
                    incident.status=incident_status
                    incident.updated_at=now
    return jsonify(message="Response status updated",status=normalized_status)

@app.route("/api/v1/partners/ambulance/<int:ambulance_id>/assignments/<int:incident_id>/accept",methods=["POST"])
def ambulance_partner_accept_assignment(ambulance_id, incident_id):
    if ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    c=get_connection()
    incident=c.execute("SELECT id,status,assigned_ambulance_id FROM incidents WHERE id=?",(incident_id,)).fetchone()
    if not incident:
        c.close();return jsonify(error="Incident not found"),404
    if incident["assigned_ambulance_id"]!=ambulance_id:
        c.close();return jsonify(error="This ambulance is not assigned to the incident"),409
    assignment=c.execute("""
        SELECT status FROM ambulance_assignments
        WHERE incident_id=? AND ambulance_id=? AND status IN ('Assigned','Accepted','Rejected','Cancelled')
        ORDER BY id DESC LIMIT 1
    """,(incident_id,ambulance_id)).fetchone()
    if not assignment or assignment["status"]!="Assigned":
        c.close();return jsonify(error="Assignment is not pending acceptance"),409
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                 VALUES(?,?,?,?,?,?)""",(incident_id,ambulance_id,"Accepted",now,g.current_user["id"],"Assignment accepted"))
    c.execute("UPDATE incidents SET status='Response Assigned',updated_at=? WHERE id=?",(now,incident_id))
    c.execute("UPDATE ambulances SET status='Assigned',availability_status='Unavailable',availability_updated_at=? WHERE id=?",(now.isoformat(),ambulance_id))
    c.commit();c.close()
    with SessionLocal.begin() as db:
        append_workflow_event(db,incident_id,"Ambulance assignment accepted","Ambulance partner",
                              g.current_user["id"],"Assigned","Accepted","ambulance",ambulance_id)
    return jsonify(message="Assignment accepted",assignment_status="Accepted")

@app.route("/api/v1/partners/ambulance/<int:ambulance_id>/assignments/<int:incident_id>/reject",methods=["POST"])
def ambulance_partner_reject_assignment(ambulance_id, incident_id):
    if ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    d=request.get_json(silent=True) or {}
    reason=d.get("reason")
    if not isinstance(reason,str) or not reason.strip():
        return jsonify(error="A rejection reason is required"),400
    reason=reason.strip()
    c=get_connection()
    incident=c.execute("SELECT id,status,assigned_ambulance_id FROM incidents WHERE id=?",(incident_id,)).fetchone()
    if not incident:
        c.close();return jsonify(error="Incident not found"),404
    if incident["assigned_ambulance_id"]!=ambulance_id:
        c.close();return jsonify(error="This ambulance is not assigned to the incident"),409
    assignment=c.execute("""
        SELECT status FROM ambulance_assignments
        WHERE incident_id=? AND ambulance_id=? AND status IN ('Assigned','Accepted','Rejected','Cancelled')
        ORDER BY id DESC LIMIT 1
    """,(incident_id,ambulance_id)).fetchone()
    if not assignment or assignment["status"]!="Assigned":
        c.close();return jsonify(error="Assignment is not pending rejection"),409
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                 VALUES(?,?,?,?,?,?)""",(incident_id,ambulance_id,"Rejected",now,g.current_user["id"],reason))
    c.execute("UPDATE incidents SET assigned_ambulance_id=NULL,status='Verified',updated_at=? WHERE id=?",(now,incident_id))
    c.execute("UPDATE ambulances SET status='Available',availability_status='Available',availability_updated_at=? WHERE id=?",(now.isoformat(),ambulance_id))
    c.commit();c.close()
    with SessionLocal.begin() as db:
        append_workflow_event(db,incident_id,"Ambulance assignment rejected","Ambulance partner",
                              g.current_user["id"],"Assigned","Rejected","ambulance",ambulance_id)
    return jsonify(message="Assignment rejected",assignment_status="Rejected",reason=reason)

@app.route("/api/partners/ambulances/register",methods=["POST"])
def register_partner_ambulance():
    d=request.get_json(silent=True) or {}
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
    with SessionLocal.begin() as db:
        db.add(AuditLog(
            actor_id=g.current_user["id"],
            action="ambulance_partner_resource_registered",
            entity_type="ambulance",
            entity_id=str(ambulance_id),
            details_json=json.dumps({"partner_id":partner_id}),
        ))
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
        if not math.isfinite(lat) or not math.isfinite(lon):return jsonify(error="Invalid coordinates"),400
        if not valid_coordinate_pair(lat,lon):return jsonify(error="Invalid coordinates"),400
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
    if "ambulance_partner" in g.current_user["roles"] and ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
    c=get_connection();r=c.execute("UPDATE ambulances SET status=?,last_update=datetime('now') WHERE id=?",(status,ambulance_id))
    c.commit();c.close()
    if r.rowcount==0:return jsonify(error="Ambulance not found"),404
    return jsonify(message="Ambulance status recorded",status=status)

@app.route("/api/ambulances/<int:ambulance_id>/location")
def get_ambulance_location(ambulance_id):
    if "ambulance_partner" in g.current_user["roles"] and ambulance_id not in set(organization_resource_ids("ambulance")):
        return jsonify(error="This ambulance is not linked to your partner account"),403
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
    existing=c.execute("""
        SELECT id,status FROM hospital_notifications
        WHERE incident_id=? AND hospital_id=? AND status IN ('Prepared','Sent','Acknowledged')
        ORDER BY id DESC LIMIT 1
    """,(id,hospital_id)).fetchone()
    if existing:c.close();return jsonify(error="An active notification already exists for this facility",notification_id=existing["id"]),409
    packet={
        "incident_id":id,"passport_id":f"RRQ-{id}","location":{"latitude":incident.get("latitude"),"longitude":incident.get("longitude"),"road_name":incident.get("road_name"),"landmark":incident.get("landmark")} ,
        "people_count":incident.get("people_count"),"description":incident.get("description"),
        "assigned_ambulance_id":incident.get("assigned_ambulance_id"),
        "hospital":dict(hospital),"mode":"Local simulation only"
    }
    cur=c.execute("""
        INSERT INTO hospital_notifications(
            incident_id,hospital_id,status,prepared_at,sent_at,acknowledgement_mode,notification_data,expires_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?)
    """,(id,hospital_id,"Prepared",datetime_now(),None,"Internal simulation - no external message sent",json.dumps(packet),
         (datetime.now(timezone.utc)+timedelta(hours=2)).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
         datetime_now()))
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
    allowed_readiness={"Ready","Preparing","Limited","Not Available","Preparation In Progress"}
    if readiness not in allowed_readiness:return jsonify(error="Invalid preparedness status"),400
    ids=set(organization_resource_ids("hospital"))
    c=get_connection()
    notification=c.execute("SELECT id,hospital_id,status FROM hospital_notifications WHERE incident_id=? ORDER BY id DESC LIMIT 1",(id,)).fetchone()
    if not notification:c.close();return jsonify(error="Prepare a notification first"),409
    if notification["hospital_id"] not in ids:c.close();return jsonify(error="This notification is not addressed to your facility"),403
    if notification["status"] not in {"Prepared","Sent"}:c.close();return jsonify(error="Notification is not in an acknowledgement-eligible state"),409
    c.execute("""
        UPDATE hospital_notifications
        SET status='Acknowledged',preparedness=?,acknowledged_at=?,acknowledgement_mode='Internal simulation acknowledged by hospital partner',updated_at=?
        WHERE id=?
    """,(readiness,datetime_now(),datetime_now(),notification["id"]))
    c.commit();c.close()
    log_event(id,"Simulated hospital acknowledgement recorded","Hospital simulation")
    with SessionLocal.begin() as db:
        append_workflow_event(db,id,"Hospital notification acknowledged","Hospital partner",g.current_user["id"],
                              "Prepared","Acknowledged","hospital",notification["hospital_id"])
    return jsonify(message="Simulated acknowledgement recorded",acknowledged=True,preparedness=readiness)

@app.route("/api/incidents/<int:id>/resolve",methods=["PATCH"])
def resolve(id):
    c=get_connection();i=c.execute("SELECT assigned_ambulance_id,status FROM incidents WHERE id=?",(id,)).fetchone()
    if not i:c.close();return jsonify(error="Incident not found"),404
    if i["status"]=="Resolved":c.close();return jsonify(error="Incident is already resolved"),409
    c.execute("UPDATE incidents SET status='Resolved',updated_at=datetime('now') WHERE id=?",(id,))
    if i["assigned_ambulance_id"]:
        c.execute("UPDATE ambulances SET status='Available',availability_status='Available',availability_updated_at=datetime('now'),last_update=datetime('now') WHERE id=?",(i["assigned_ambulance_id"],))
        c.execute("""INSERT INTO ambulance_assignments(incident_id,ambulance_id,status,changed_at,changed_by,reason)
                     VALUES(?,?,?,?,?,?)""",(id,i["assigned_ambulance_id"],"Completed",datetime_now(),g.current_user["id"],"Incident resolved"))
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
    raw_key=str(d.get("device_key") or secrets.token_urlsafe(32))
    key_hash=hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    c=get_connection();cursor=c.execute("INSERT OR IGNORE INTO devices(device_id,name,status,last_seen,api_key_hash,device_type,integration_type) VALUES(?,?,?,?,?,?,?)",(device,name,"Registered","Never seen",key_hash,str(d.get("device_type","ESP32")),"Hardware" if d.get("integration_type")!="simulation" else "Software simulation"))
    if cursor.rowcount==0:c.close();return jsonify(error="Device already exists"),409
    c.commit();c.close()
    with SessionLocal.begin() as db:
        db.add(AuditLog(actor_id=g.current_user["id"],action="device_registered",entity_type="device",entity_id=device,details_json=json.dumps({"integration_type":"Hardware" if d.get("integration_type")!="simulation" else "Software simulation"})))
    return jsonify(message="Device registered",device_id=device,device_key=raw_key,classification="Hardware" if d.get("integration_type")!="simulation" else "Software simulation"),201
@app.route("/api/devices")
def devices():
    c=get_connection();r=[dict(x) for x in c.execute("SELECT * FROM devices").fetchall()]
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    for device in r:
        last_seen=device.get("last_seen")
        stale=True
        if last_seen and last_seen!="Never seen":
            try:
                seen=datetime.fromisoformat(str(last_seen).replace("Z",""))
                if seen.tzinfo is not None:seen=seen.replace(tzinfo=None)
                stale=now-seen>timedelta(minutes=15)
            except (TypeError,ValueError):stale=True
        device["connection_status"]="Stale" if stale else "Online"
        device["health_status"]=device.get("health_status") or ("No telemetry" if last_seen=="Never seen" else "Unknown")
        device["last_error"]=device.get("last_error")
    c.close();return jsonify(r)
@app.route("/api/devices/telemetry",methods=["POST"])
def telemetry():
    d=request.get_json(silent=True)
    if not isinstance(d,dict):return jsonify(error="A JSON telemetry object is required"),400
    device=str(d.get("device_id","")).strip()
    if not device:return jsonify(error="device_id is required"),400
    raw_key=request.headers.get("X-Device-Key","")
    identity=getattr(g,"current_user",None)
    session_authorized=bool(identity and identity["roles"].intersection({"administrator","responder"}))
    c=get_connection()
    registered=c.execute("SELECT device_id,api_key_hash FROM devices WHERE device_id=?",(device,)).fetchone()
    if not registered:c.close();return jsonify(error="Device is not registered"),404
    if not session_authorized:
        key_hash=hashlib.sha256(raw_key.encode("utf-8")).hexdigest() if raw_key else ""
        if not registered["api_key_hash"] or not hmac.compare_digest(registered["api_key_hash"],key_hash):
            c.close();return jsonify(error="Valid X-Device-Key credential required"),401
    numeric_ranges={
        "latitude":(-90,90),"longitude":(-180,180),"gps_accuracy":(0,100000),
        "accelerometer_x":(-1000,1000),"accelerometer_y":(-1000,1000),"accelerometer_z":(-1000,1000),
        "gyroscope_x":(-1000,1000),"gyroscope_y":(-1000,1000),"gyroscope_z":(-1000,1000),
        "speed_change":(-500,500),
    }
    for field,(minimum,maximum) in numeric_ranges.items():
        if field in d:
            value=d[field]
            if isinstance(value,bool):return jsonify(error=f"{field} must be numeric"),400
            try:value=float(value)
            except (TypeError,ValueError):return jsonify(error=f"{field} must be numeric"),400
            if not math.isfinite(value) or value<minimum or value>maximum:
                return jsonify(error=f"{field} must be between {minimum} and {maximum}"),400
    incident_id=d.get("incident_id")
    if incident_id is not None:
        if isinstance(incident_id,bool):
            c.close();return jsonify(error="incident_id must be a positive integer"),400
        try:incident_id=int(incident_id)
        except (TypeError,ValueError):
            c.close();return jsonify(error="incident_id must be a positive integer"),400
        if incident_id<1 or not c.execute("SELECT id FROM incidents WHERE id=?",(incident_id,)).fetchone():
            c.close();return jsonify(error="Referenced incident not found"),404
    if d.get("error"):
        error_text=str(d["error"]).strip()[:500]
        c.execute("UPDATE devices SET last_error=? WHERE device_id=?",(error_text,device))
    else:
        c.execute("UPDATE devices SET last_error=NULL WHERE device_id=?",(device,))
    payload=dict(d)
    payload["verified_accident"]=bool(d.get("verified_accident") is True)
    payload["detection_classification"]="Unverified detection" if d.get("verified_accident") is not True else "Human-confirmed accident"
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    validation_status="Human-confirmed" if d.get("verified_accident") is True else "Unverified"
    c.execute("INSERT INTO device_telemetry(device_id,payload,received_at,incident_id,validation_status) VALUES(?,?,?,?,?)",(device,json.dumps(payload),now,incident_id,validation_status))
    c.execute("UPDATE devices SET status='Connected',connection_status='Online',health_status='Receiving telemetry',last_seen=? WHERE device_id=?",(now,device))
    c.commit();c.close();return jsonify(message="Telemetry received"),202

@app.route("/api/v1/devices/<device_id>/telemetry")
@app.route("/api/devices/<device_id>/telemetry")
def device_telemetry_history(device_id):
    c=get_connection()
    device=c.execute("SELECT * FROM devices WHERE device_id=?",(device_id,)).fetchone()
    if not device:
        c.close();return jsonify(error="Device not found"),404
    rows=[dict(r) for r in c.execute("""
        SELECT id,device_id,payload,received_at,incident_id,validation_status
        FROM device_telemetry WHERE device_id=? ORDER BY id DESC LIMIT 100
    """,(device_id,)).fetchall()]
    c.close()
    for row in rows:
        try:row["payload"]=json.loads(row["payload"])
        except (TypeError,ValueError):row["payload"]={}
    return jsonify(device=dict(device),telemetry=rows)

@app.route("/api/analytics/overview")
def analytics():
    data=dashboard().get_json()
    incidents=data["incidents"];metrics=data["metrics"]
    date_from=request.args.get("date_from","").strip()
    date_to=request.args.get("date_to","").strip()
    road_filter=request.args.get("road","").strip().lower()
    if date_from:
        try:datetime.strptime(date_from,"%Y-%m-%d")
        except ValueError:return jsonify(error="date_from must use YYYY-MM-DD"),400
    if date_to:
        try:datetime.strptime(date_to,"%Y-%m-%d")
        except ValueError:return jsonify(error="date_to must use YYYY-MM-DD"),400
    if date_from or date_to or road_filter:
        incidents=[
            incident for incident in incidents
            if (not date_from or str(incident.get("created_at") or "")[:10]>=date_from)
            and (not date_to or str(incident.get("created_at") or "")[:10]<=date_to)
            and (not road_filter or road_filter in str(incident.get("road_name") or "").lower())
        ]
    statuses={}
    for incident in incidents:statuses[incident["status"]]=statuses.get(incident["status"],0)+1
    by_road={}
    by_month={}
    by_hour={}
    categories={}
    hotspots={}
    geographic=[]
    for incident in incidents:
        road=str(incident.get("road_name") or "Unknown").strip() or "Unknown"
        by_road[road]=by_road.get(road,0)+1
        created=str(incident.get("created_at") or "")
        month=created[:7] if len(created)>=7 else "Unknown"
        by_month[month]=by_month.get(month,0)+1
        hour="Unknown"
        try:
            hour=f"{int(created[11:13]):02d}:00" if len(created)>=13 else "Unknown"
        except (TypeError,ValueError):
            hour="Unknown"
        by_hour[hour]=by_hour.get(hour,0)+1
        description=str(incident.get("description") or "").lower()
        category="Collision" if "collision" in description or "crash" in description or "accident" in description else "Other / Unclassified"
        categories[category]=categories.get(category,0)+1
        lat=incident.get("latitude");lon=incident.get("longitude")
        if lat is not None and lon is not None:
            key=f"{round(float(lat),4)},{round(float(lon),4)}"
            hotspots[key]=hotspots.get(key,0)+1
            geographic.append({"incident_id":incident["id"],"latitude":lat,"longitude":lon})
    repeated=[{"latitude":float(key.split(",")[0]),"longitude":float(key.split(",")[1]),"count":count}
              for key,count in hotspots.items() if count>1]
    return jsonify(
        total_incidents=len(incidents),
        statuses=[{"status":status,"count":count} for status,count in statuses.items()],
        hospitals=metrics["registered_facilities"],
        available_ambulances=metrics["available_ambulances"],
        registered_ambulance_resources=metrics["registered_ambulance_resources"],
        connected_ambulances=metrics["connected_ambulances"],
        offline_ambulances=metrics["offline_ambulances"],
        incidents_by_road=[{"road":road,"count":count} for road,count in sorted(by_road.items(),key=lambda item:(-item[1],item[0]))],
        incidents_by_month=[{"month":month,"count":count} for month,count in sorted(by_month.items())],
        incidents_by_hour=[{"hour":hour,"count":count} for hour,count in sorted(by_hour.items())],
        incident_categories=[{"category":category,"count":count} for category,count in sorted(categories.items(),key=lambda item:(-item[1],item[0]))],
        repeated_locations=repeated,
        geographic_incidents=geographic,
        facility_coverage={"registered_facilities":metrics["registered_facilities"],"nearby_facilities":metrics["nearby_facilities"],"verified_facilities":metrics["verified_facilities"]},
        data_notice="All figures are derived from saved database records. Category labels are conservative text classifications, not predictive detection.",
        predictive_claim=False
    )

@app.route("/api/v1/analytics/report.csv")
@app.route("/api/analytics/report.csv")
def analytics_report():
    date_from=request.args.get("date_from","").strip()
    date_to=request.args.get("date_to","").strip()
    road_filter=request.args.get("road","").strip().lower()
    conditions=[];args=[]
    if date_from:
        conditions.append("substr(created_at,1,10)>=?")
        args.append(date_from)
    if date_to:
        conditions.append("substr(created_at,1,10)<=?")
        args.append(date_to)
    if road_filter:
        conditions.append("lower(COALESCE(road_name,'')) LIKE ?")
        args.append(f"%{road_filter}%")
    where=f" WHERE {' AND '.join(conditions)}" if conditions else ""
    c=get_connection()
    rows=[dict(r) for r in c.execute("""
        SELECT id,created_at,status,road_name,direction,latitude,longitude,
               location_source,location_verified,source
        FROM incidents"""+where+"""
        ORDER BY id
    """,args).fetchall()]
    c.close()
    output=io.StringIO()
    writer=csv.DictWriter(output,fieldnames=["id","created_at","status","road_name","direction","latitude","longitude","location_source","location_verified","source"])
    writer.writeheader()
    writer.writerows(rows)
    return Response(output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=roadresq-incidents.csv"})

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
