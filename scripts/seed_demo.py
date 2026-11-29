from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from sqlalchemy import delete, select

from app.config import get_settings
from app.models import (
    AnalysisResult,
    Application,
    ApplicationStatus,
    Document,
    DocumentType,
    DocumentVerification,
    ExtractedProfile,
    Job,
    JobStatus,
    User,
    UserRole,
    WorkflowRun,
    WorkflowStepLog,
)
from app.security.auth import hash_password

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "data" / "fixtures" / "demo_dataset.json"

DEMO_ADMIN_EMAIL = "demo.admin@example.test"
DEMO_ADMIN_PASSWORD = "DemoAdmin!2026"
DEMO_CANDIDATE_PASSWORD = "DemoCandidate!2026"
DISCLAIMER = "DOCUMENT FICTIF - NON VALABLE - USAGE PEDAGOGIQUE UNIQUEMENT"


def load_dataset() -> dict[str, Any]:
    with DATASET_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


def validate_dataset(dataset: dict[str, Any]) -> None:
    jobs = dataset.get("jobs", [])
    candidates = dataset.get("candidates", [])
    if len(jobs) < 2:
        raise ValueError("Le jeu de démonstration doit contenir au moins deux offres.")
    if len(candidates) < 5:
        raise ValueError("Le jeu de démonstration doit contenir au moins cinq candidats.")

    job_keys = {job.get("key") for job in jobs}
    candidate_keys: set[str] = set()
    for candidate in candidates:
        key = candidate.get("key")
        if not key or key in candidate_keys:
            raise ValueError(f"Clé de candidat absente ou dupliquée: {key!r}")
        candidate_keys.add(key)
        if candidate.get("job_key") not in job_keys:
            raise ValueError(f"Offre inconnue pour le candidat {key}.")
        for required in ("cv", "diploma", "cin_reference", "birth_date"):
            if not candidate.get(required):
                raise ValueError(f"Champ {required!r} manquant pour {key}.")
        if not candidate["cv"].get("education") or not candidate["cv"].get("skills"):
            raise ValueError(f"Le CV de {key} doit contenir formation et compétences.")
        if not candidate["cv"].get("experiences"):
            raise ValueError(f"Le CV de {key} doit contenir au moins une expérience.")
        if not candidate["diploma"].get("title") or not candidate["diploma"].get("graduation_year"):
            raise ValueError(f"Le diplôme de {key} est incomplet.")

    mismatches = [
        candidate for candidate in candidates
        if candidate.get("expected_document_check") == "mismatch"
    ]
    if not mismatches:
        raise ValueError("Le jeu doit contenir au moins une incohérence documentaire.")
    for candidate in mismatches:
        discrepancy = candidate.get("expected_discrepancy", {})
        if not discrepancy.get("cv_value") or not discrepancy.get("document_value"):
            raise ValueError("L'incohérence volontaire doit être explicitement documentée.")
        if discrepancy["cv_value"].casefold() == discrepancy["document_value"].casefold():
            raise ValueError("L'incohérence déclarée ne présente pas deux valeurs différentes.")


def _render_pdf(title: str, entries: list[tuple[str, str]]) -> bytes:
    buffer = BytesIO()
    base = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DemoTitle", parent=base["Title"], fontName="Helvetica-Bold",
        fontSize=16, leading=20, alignment=TA_CENTER, textColor=colors.HexColor("#26364A"),
        spaceAfter=10,
    )
    notice_style = ParagraphStyle(
        "DemoNotice", parent=base["BodyText"], fontName="Helvetica-Bold",
        fontSize=9, leading=12, alignment=TA_CENTER,
        textColor=colors.HexColor("#9B2C2C"), spaceAfter=14,
    )
    label_style = ParagraphStyle(
        "DemoLabel", parent=base["BodyText"], fontName="Helvetica-Bold",
        fontSize=9, leading=12, spaceBefore=5, spaceAfter=2,
    )
    value_style = ParagraphStyle(
        "DemoValue", parent=base["BodyText"], fontName="Helvetica",
        fontSize=9, leading=13, spaceAfter=3,
    )
    story = [
        Paragraph(escape(title), title_style),
        Paragraph(escape(DISCLAIMER), notice_style),
    ]
    for label, value in entries:
        story.append(Paragraph(escape(label), label_style))
        story.append(Paragraph(escape(value).replace("\n", "<br/>"), value_style))
        story.append(Spacer(1, 3))
    document = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=1.8 * cm, leftMargin=1.8 * cm,
        topMargin=1.6 * cm, bottomMargin=1.6 * cm,
        title=title, author="Agentic AI Recruitment - dataset fictif",
    )
    document.build(story)
    return buffer.getvalue()


def _cv_entries(candidate: dict[str, Any]) -> list[tuple[str, str]]:
    cv = candidate["cv"]
    entries = [
        ("Identité", f"Prénom: {candidate['first_name']} | Nom: {candidate['last_name']}"),
        ("Contact fictif", f"Email: {candidate['email']} | Téléphone: {candidate['phone']}"),
        ("Titre professionnel", cv["headline"]),
        ("Résumé professionnel", cv["summary"]),
        ("Formation", " ; ".join(cv["education"])),
        ("Diplômes déclarés", " ; ".join(cv["diplomas"])),
    ]
    for index, experience in enumerate(cv["experiences"], start=1):
        entries.append((
            f"Expérience professionnelle {index}",
            f"Poste: {experience['position']} | Employeur: {experience['employer']} | "
            f"Durée: {experience['duration_months']} mois | "
            f"Description: {experience['description']}",
        ))
    for index, project in enumerate(cv.get("projects", []), start=1):
        entries.append((
            f"Projet {index}",
            f"Nom: {project['name']} | Description: {project['description']} | "
            f"Technologies: {', '.join(project.get('technologies', []))}",
        ))
    entries.extend([
        ("Compétences", ", ".join(cv.get("skills", []))),
        ("Certifications", ", ".join(cv.get("certifications", [])) or "Aucune déclarée"),
        ("Langues", ", ".join(cv.get("languages", []))),
        (
            "Contributions professionnelles",
            " ; ".join(cv.get("contributions", [])) or "Non renseignées",
        ),
    ])
    return entries


def _diploma_entries(candidate: dict[str, Any]) -> list[tuple[str, str]]:
    diploma = candidate["diploma"]
    return [
        ("Référence fictive", diploma["reference"]),
        ("Titulaire", f"{candidate['first_name']} {candidate['last_name']}"),
        ("Intitulé du diplôme", diploma["title"]),
        ("Établissement", diploma["institution"]),
        ("Année d'obtention", str(diploma["graduation_year"])),
        ("Mention", "Attestation créée uniquement pour tester le parcours académique."),
        (
            "Avertissement",
            "Ce document ne reproduit aucun diplôme officiel et n'a aucune valeur administrative.",
        ),
    ]


def _cin_entries(candidate: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        ("Référence fictive", candidate["cin_reference"]),
        ("Nom", candidate["last_name"]),
        ("Prénom", candidate["first_name"]),
        ("Date de naissance fictive", candidate["birth_date"]),
        (
            "Avertissement",
            "Document d'identité synthétique. Il ne reproduit aucun modèle officiel "
            "et ne contient aucun numéro national réel.",
        ),
    ]


def _write_document(
    candidate_key: str, document_name: str, title: str, entries: list[tuple[str, str]]
) -> tuple[Path, int]:
    upload_root = Path(get_settings().upload_dir).resolve()
    target_dir = (upload_root / "demo_dataset" / candidate_key).resolve()
    if upload_root not in target_dir.parents:
        raise ValueError("Le chemin de génération du document sort de UPLOAD_DIR.")
    target_dir.mkdir(parents=True, exist_ok=True)
    target = (target_dir / f"{document_name}.pdf").resolve()
    if target_dir not in target.parents:
        raise ValueError("Nom de document invalide.")
    content = _render_pdf(title, entries)
    target.write_bytes(content)
    return target, len(content)


def _upsert_user(
    db: Any,
    *,
    first_name: str,
    last_name: str,
    email: str,
    phone: str | None,
    role: UserRole,
    password_hash: str,
) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            first_name=first_name, last_name=last_name, email=email,
            password_hash=password_hash, role=role, phone=phone, is_demo=True,
        )
        db.add(user)
    else:
        user.first_name = first_name
        user.last_name = last_name
        user.password_hash = password_hash
        user.role = role
        user.phone = phone
        user.is_demo = True
    db.flush()
    return user


def _upsert_job(db: Any, job_data: dict[str, Any]) -> Job:
    job = db.scalar(
        select(Job).where(Job.title == job_data["title"], Job.is_demo.is_(True))
    )
    if job is None:
        job = Job(title=job_data["title"], description=job_data["description"], is_demo=True)
        db.add(job)
    for field in (
        "title", "description", "required_degree", "required_experience_years",
        "required_skills", "preferred_skills", "required_certifications",
        "languages", "location", "other_requirements",
    ):
        setattr(job, field, job_data[field])
    job.status = JobStatus.PUBLISHED
    job.published_at = job.published_at or datetime.now(UTC)
    job.closed_at = None
    job.is_demo = True
    db.flush()
    return job


def _reset_application_analysis(db: Any, application_id: int) -> None:
    run_ids = select(WorkflowRun.id).where(WorkflowRun.application_id == application_id)
    db.execute(delete(WorkflowStepLog).where(WorkflowStepLog.workflow_run_id.in_(run_ids)))
    db.execute(delete(WorkflowRun).where(WorkflowRun.application_id == application_id))
    db.execute(delete(AnalysisResult).where(AnalysisResult.application_id == application_id))
    db.execute(delete(DocumentVerification).where(
        DocumentVerification.application_id == application_id
    ))
    db.execute(delete(ExtractedProfile).where(
        ExtractedProfile.application_id == application_id
    ))


def _upsert_documents(db: Any, application: Application, candidate: dict[str, Any]) -> None:
    existing_docs = list(db.scalars(
        select(Document).where(Document.application_id == application.id)
    ))
    documents_by_type: dict[DocumentType, Document] = {}
    for document in existing_docs:
        if document.document_type in documents_by_type:
            db.delete(document)
        else:
            documents_by_type[document.document_type] = document

    definitions = [
        (
            DocumentType.CV, "cv", "CV fictif",
            _cv_entries(candidate),
        ),
        (
            DocumentType.DIPLOMA, "diploma", "Diplôme fictif",
            _diploma_entries(candidate),
        ),
        (
            DocumentType.CIN, "cin", "Document d'identité fictif",
            _cin_entries(candidate),
        ),
    ]
    for document_type, filename, title, entries in definitions:
        path, size = _write_document(candidate["key"], filename, title, entries)
        document = documents_by_type.get(document_type)
        if document is None:
            document = Document(
                application_id=application.id,
                document_type=document_type,
                stored_path=str(path),
                original_name=path.name,
                mime_type="application/pdf",
                size_bytes=size,
            )
            db.add(document)
        else:
            document.stored_path = str(path)
            document.original_name = path.name
            document.mime_type = "application/pdf"
            document.size_bytes = size


def seed_demo() -> None:
    from app.db import SessionLocal

    dataset = load_dataset()
    validate_dataset(dataset)
    admin_hash = hash_password(DEMO_ADMIN_PASSWORD)
    candidate_hash = hash_password(DEMO_CANDIDATE_PASSWORD)

    with SessionLocal() as db:
        try:
            _upsert_user(
                db, first_name="Demo", last_name="Administrator",
                email=DEMO_ADMIN_EMAIL, phone=None, role=UserRole.ADMIN,
                password_hash=admin_hash,
            )
            jobs = {item["key"]: _upsert_job(db, item) for item in dataset["jobs"]}
            for item in dataset["candidates"]:
                candidate = _upsert_user(
                    db,
                    first_name=item["first_name"],
                    last_name=item["last_name"],
                    email=item["email"],
                    phone=item.get("phone"),
                    role=UserRole.CANDIDATE,
                    password_hash=candidate_hash,
                )
                job = jobs[item["job_key"]]
                application = db.scalar(
                    select(Application).where(
                        Application.candidate_id == candidate.id,
                        Application.job_id == job.id,
                    )
                )
                if application is None:
                    application = Application(
                        candidate_id=candidate.id,
                        job_id=job.id,
                        status=ApplicationStatus.PENDING,
                    )
                    db.add(application)
                    db.flush()
                else:
                    _reset_application_analysis(db, application.id)
                    application.status = ApplicationStatus.PENDING
                    application.error_message = None
                _upsert_documents(db, application, item)
            db.commit()
        except Exception:
            db.rollback()
            raise

    document_count = len(dataset["candidates"]) * 3
    print("Jeu de démonstration créé ou mis à jour.")
    print(f"Offres publiées : {len(dataset['jobs'])}")
    print(f"Candidats et candidatures en attente : {len(dataset['candidates'])}")
    print(f"Documents PDF fictifs générés : {document_count}")
    print(f"Administrateur : {DEMO_ADMIN_EMAIL}")
    print(f"Mot de passe administrateur : {DEMO_ADMIN_PASSWORD}")
    print(f"Mot de passe commun des candidats : {DEMO_CANDIDATE_PASSWORD}")
    print("Aucun agent IA n'a été lancé. Les candidatures restent PENDING.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Génère les offres, profils et documents fictifs du mini-projet."
    )
    parser.add_argument(
        "--check-only", action="store_true",
        help="Valide le jeu JSON sans se connecter à PostgreSQL ni générer les PDF.",
    )
    args = parser.parse_args()
    try:
        dataset = load_dataset()
        validate_dataset(dataset)
        if args.check_only:
            print(
                f"Dataset valide : {len(dataset['jobs'])} offres, "
                f"{len(dataset['candidates'])} candidats, "
                f"{len(dataset['candidates']) * 3} documents à générer."
            )
            return 0
        seed_demo()
    except Exception as exc:
        print(f"Erreur de préparation du dataset : {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
