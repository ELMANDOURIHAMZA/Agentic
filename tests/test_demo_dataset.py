import json
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.models import (
    Application,
    ApplicationStatus,
    Document,
    Job,
    User,
    UserRole,
)
from scripts.seed_demo import seed_demo, validate_dataset

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "data" / "fixtures" / "demo_dataset.json"


def test_academic_demo_dataset_has_required_volume_and_documents() -> None:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert len(dataset["jobs"]) == 2
    assert len(dataset["candidates"]) == 5
    assert all(candidate.get("cv") for candidate in dataset["candidates"])
    assert all(candidate.get("diploma") for candidate in dataset["candidates"])
    assert all(candidate.get("cin_reference") for candidate in dataset["candidates"])
    assert len(dataset["candidates"]) * 3 == 15

    validate_dataset(dataset)


def test_dataset_contains_one_explicit_diploma_mismatch() -> None:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    mismatches = [
        candidate
        for candidate in dataset["candidates"]
        if candidate["expected_document_check"] == "mismatch"
    ]

    assert len(mismatches) == 1
    discrepancy = mismatches[0]["expected_discrepancy"]
    assert discrepancy["cv_value"] == "Master en Data Science"
    assert discrepancy["document_value"] == "Licence en Informatique"


def test_seed_demo_creates_five_pending_applications_and_fifteen_pdfs() -> None:
    seed_demo()
    seed_demo()  # Le script doit pouvoir être relancé sans créer de doublons.

    with SessionLocal() as db:
        jobs = list(db.scalars(select(Job).where(Job.is_demo.is_(True))))
        candidates = list(
            db.scalars(
                select(User).where(
                    User.is_demo.is_(True),
                    User.role == UserRole.CANDIDATE,
                )
            )
        )
        applications = list(db.scalars(select(Application)))
        documents = list(db.scalars(select(Document)))

        assert len(jobs) == 2
        assert len(candidates) == 5
        assert len(applications) == 5
        assert all(item.status == ApplicationStatus.PENDING for item in applications)
        assert len(documents) == 15
        assert {item.document_type.value for item in documents} == {"CV", "DIPLOMA", "CIN"}

        for document in documents:
            path = Path(document.stored_path)
            assert path.is_file()
            assert path.read_bytes().startswith(b"%PDF-")
