from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.database import get_ranked_hospitals
from backend.models import Base, Hospital


def test_hospital_query_uses_orm_and_returns_plain_records(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'orm.db'}")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(
                Hospital(
                    name="TEST ONLY Facility",
                    distance_km=4.5,
                    eta_mins=8,
                    capability="Unknown",
                    availability="Unknown",
                    last_updated="2026-12-14 00:00:00",
                    latitude=21.1,
                    longitude=79.1,
                    source="TEST ONLY",
                    source_id="TEST/1",
                    verification_status="Unverified",
                    capability_status="Unknown",
                    availability_status="Unknown",
                    is_demo=False,
                    facility_category="Hospital",
                )
            )
            session.commit()

        records = get_ranked_hospitals(session_factory=lambda: Session(engine))
        assert len(records) == 1
        assert records[0]["name"] == "TEST ONLY Facility"
        assert records[0]["distance_km"] == 4.5
        assert records[0]["recommendation_tag"] == "UNKNOWN CAPABILITY"
        assert "_sa_instance_state" not in records[0]
    finally:
        engine.dispose()
