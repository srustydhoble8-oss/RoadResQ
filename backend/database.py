import sqlite3
import os
from pathlib import Path
from datetime import datetime

DB_PATH=Path(os.environ.get("ROADRESQ_DB_PATH",Path(__file__).parent/"roadresq.db"))
def get_connection():
    c=sqlite3.connect(DB_PATH);c.row_factory=sqlite3.Row;c.execute("PRAGMA foreign_keys=ON");return c

def migrate_columns():
    additions={"travel_direction":"TEXT","kilometre_marker":"TEXT","access_point":"TEXT","gps_accuracy":"REAL","location_source":"TEXT","location_verified":"INTEGER DEFAULT 0","people_count":"INTEGER","additional_location_notes":"TEXT","source":"TEXT"}
    c=get_connection()
    cols={r[1] for r in c.execute("PRAGMA table_info(incidents)").fetchall()}
    for k,v in additions.items():
        if k not in cols:c.execute(f"ALTER TABLE incidents ADD COLUMN {k} {v}")
    ambulance_cols={r[1] for r in c.execute("PRAGMA table_info(ambulances)").fetchall()}
    for k,v in {"latitude":"REAL","longitude":"REAL","last_update":"TIMESTAMP","equipment_category":"TEXT","driver_name":"TEXT"}.items():
        if k not in ambulance_cols:c.execute(f"ALTER TABLE ambulances ADD COLUMN {k} {v}")
    for k,v in {
        "provider":"TEXT","service_region":"TEXT","availability_status":"TEXT",
        "data_source":"TEXT","connection_status":"TEXT","partner_id":"TEXT",
        "api_key_hash":"TEXT","stale_after_minutes":"INTEGER",
        "availability_updated_at":"TEXT","last_authenticated_at":"TEXT"
    }.items():
        if k not in ambulance_cols:c.execute(f"ALTER TABLE ambulances ADD COLUMN {k} {v}")
    hospital_cols={r[1] for r in c.execute("PRAGMA table_info(hospitals)").fetchall()}
    for k,v in {
        "address":"TEXT","phone":"TEXT","website":"TEXT","source":"TEXT",
        "source_id":"TEXT","last_fetched":"TEXT","verification_status":"TEXT",
        "capability_status":"TEXT","availability_status":"TEXT","is_demo":"INTEGER DEFAULT 0",
        "facility_category":"TEXT"
    }.items():
        if k not in hospital_cols:c.execute(f"ALTER TABLE hospitals ADD COLUMN {k} {v}")
    c.commit();c.close()

def initialize_database():
    c=get_connection()
    c.execute("CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY AUTOINCREMENT,user_name TEXT NOT NULL,description TEXT NOT NULL,road_name TEXT NOT NULL,direction TEXT NOT NULL,carriageway TEXT NOT NULL,landmark TEXT NOT NULL,latitude REAL,longitude REAL,assigned_hospital_id INTEGER,assigned_ambulance_id INTEGER,hospital_ack TEXT DEFAULT 'Not Notified',status TEXT DEFAULT 'Pending Verification',created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    c.execute("CREATE TABLE IF NOT EXISTS hospitals(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,distance_km REAL NOT NULL,eta_mins INTEGER NOT NULL,capability TEXT NOT NULL,availability TEXT NOT NULL,last_updated TEXT NOT NULL,latitude REAL,longitude REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS ambulances(id INTEGER PRIMARY KEY AUTOINCREMENT,code TEXT NOT NULL,type TEXT NOT NULL,location TEXT NOT NULL,latitude REAL,longitude REAL,eta_to_scene INTEGER NOT NULL,status TEXT DEFAULT 'Available',last_update TIMESTAMP)")
    c.execute("CREATE TABLE IF NOT EXISTS response_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,incident_id INTEGER NOT NULL,event TEXT NOT NULL,timestamp TEXT NOT NULL,source TEXT DEFAULT 'System')")
    c.execute("CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY AUTOINCREMENT,device_id TEXT UNIQUE NOT NULL,name TEXT NOT NULL,status TEXT DEFAULT 'Unknown',last_seen TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS device_telemetry(id INTEGER PRIMARY KEY AUTOINCREMENT,device_id TEXT NOT NULL,payload TEXT NOT NULL,received_at TEXT NOT NULL)")
    c.execute("""
        CREATE TABLE IF NOT EXISTS ambulance_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ambulance_id INTEGER NOT NULL,
            latitude REAL,
            longitude REAL,
            accuracy REAL,
            recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS hospital_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id INTEGER NOT NULL,
            hospital_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'Prepared',
            preparedness TEXT,
            prepared_at TIMESTAMP,
            sent_at TIMESTAMP,
            acknowledged_at TIMESTAMP,
            acknowledgement_mode TEXT,
            notification_data TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS hospital_discovery_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            radius_km REAL NOT NULL,
            payload TEXT NOT NULL,
            fetched_at TIMESTAMP NOT NULL
        )
    """)
    log_cols={r[1] for r in c.execute("PRAGMA table_info(response_logs)").fetchall()}
    if "source" not in log_cols:c.execute("ALTER TABLE response_logs ADD COLUMN source TEXT DEFAULT 'System'")
    # Remove legacy hardcoded operational resources without deleting incident history.
    demo_hospital_ids=[r[0] for r in c.execute("""
        SELECT id FROM hospitals
        WHERE name LIKE 'Hospital A:%' OR name LIKE 'Hospital B:%' OR name LIKE 'Hospital C:%'
    """).fetchall()]
    if demo_hospital_ids:
        placeholders=",".join("?" for _ in demo_hospital_ids)
        c.execute(f"UPDATE incidents SET assigned_hospital_id=NULL WHERE assigned_hospital_id IN ({placeholders})",demo_hospital_ids)
        c.execute(f"DELETE FROM hospitals WHERE id IN ({placeholders})",demo_hospital_ids)
    demo_ambulance_ids=[r[0] for r in c.execute("SELECT id FROM ambulances WHERE code LIKE 'AMB-108-%'").fetchall()]
    if demo_ambulance_ids:
        placeholders=",".join("?" for _ in demo_ambulance_ids)
        c.execute(f"UPDATE incidents SET assigned_ambulance_id=NULL WHERE assigned_ambulance_id IN ({placeholders})",demo_ambulance_ids)
        c.execute(f"DELETE FROM ambulances WHERE id IN ({placeholders})",demo_ambulance_ids)
    c.commit();c.close();migrate_columns()
    c=get_connection()
    c.execute("CREATE INDEX IF NOT EXISTS idx_hospital_source_id ON hospitals(source_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_ambulance_partner ON ambulances(partner_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_ambulance_location_latest ON ambulance_locations(ambulance_id,recorded_at)")
    c.commit();c.close()

def log_event(incident_id,event,source="System"):
    c=get_connection();c.execute("INSERT INTO response_logs(incident_id,event,timestamp,source) VALUES(?,?,?,?)",(incident_id,event,datetime.now().strftime("%Y-%m-%d %H:%M:%S"),source));c.commit();c.close()

def get_connection_rows(query,args=()):
    c=get_connection();rows=[dict(r) for r in c.execute(query,args).fetchall()];c.close();return rows

def get_ranked_hospitals(session_factory=None):
    from sqlalchemy import select
    from backend.models import Hospital
    if session_factory is None:
        from backend.orm import SessionLocal
        session_factory=SessionLocal

    with session_factory() as session:
        rows=session.scalars(select(Hospital)).all()
        hospitals=[
            {column.name:getattr(hospital,column.name) for column in Hospital.__table__.columns}
            for hospital in rows
        ]
    hospitals=[h for h in hospitals if not (h.get("is_demo") or h.get("source")=="Demo")]
    for h in hospitals:
        cap=str(h.get("capability_status") or h.get("capability") or "Unknown").lower()
        avail=str(h.get("availability_status") or h.get("availability") or "Unknown").lower()
        distance=float(h.get("distance_km") or 0)
        score=0
        score += 50 if "verified" in cap else 0
        score += -100 if "unavailable" in avail else 40 if "available" in avail else 0
        score -= distance*2
        h["match_score"]=round(score,1)
        h["recommendation_tag"]="UNAVAILABLE" if "unavailable" in avail else "VERIFIED" if "verified" in str(h.get("verification_status","")).lower() and "verified" in cap else "UNKNOWN CAPABILITY"
        h["data_is_illustrative"]=False
    return sorted(hospitals,key=lambda h:h["match_score"],reverse=True)

def get_incident_by_id(id):
    c=get_connection();r=c.execute("SELECT * FROM incidents WHERE id=?",(id,)).fetchone();c.close();return dict(r) if r else None

def update_incident_location_fields(id,fields):
    if not fields:return False
    c=get_connection();allowed={r[1] for r in c.execute("PRAGMA table_info(incidents)").fetchall()}
    fields={k:v for k,v in fields.items() if k in allowed and k not in ("id","created_at")}
    if not fields:c.close();return False
    c.execute(f"UPDATE incidents SET {', '.join(k+' = ?' for k in fields)} WHERE id=?",list(fields.values())+[id]);c.commit();updated=c.execute("SELECT changes()").fetchone()[0]>0;c.close();return bool(updated)

def verify_incident_location(id,verified=True):
    c=get_connection();r=c.execute("UPDATE incidents SET location_verified=? WHERE id=?", (1 if verified else 0,id));c.commit();updated=r.rowcount>0;c.close();return updated
