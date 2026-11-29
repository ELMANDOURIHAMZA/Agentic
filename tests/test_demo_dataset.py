import json
from pathlib import Path

from scripts.seed_demo import validate_dataset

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
        candidate for candidate in dataset["candidates"]
        if candidate["expected_document_check"] == "mismatch"
    ]

    assert len(mismatches) == 1
    discrepancy = mismatches[0]["expected_discrepancy"]
    assert discrepancy["cv_value"] == "Master en Data Science"
    assert discrepancy["document_value"] == "Licence en Informatique"
