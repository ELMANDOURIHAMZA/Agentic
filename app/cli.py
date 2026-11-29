import argparse
import os
from getpass import getpass

from sqlalchemy import select


def create_admin() -> int:
    from app.db import SessionLocal
    from app.models import User, UserRole
    from app.security.auth import hash_password, validate_email, validate_password_strength

    email = os.getenv("ADMIN_EMAIL") or input("Admin email: ").strip().lower()
    password = os.getenv("ADMIN_PASSWORD") or getpass("Admin password: ")
    if not validate_email(email) or not validate_password_strength(password):
        print("Email or password does not meet the requirements.")
        return 1
    db = SessionLocal()
    try:
        if db.scalar(select(User).where(User.email == email)) is not None:
            print("Unable to create administrator.")
            return 1
        db.add(
            User(
                first_name="Admin",
                last_name="User",
                email=email,
                password_hash=hash_password(password),
                role=UserRole.ADMIN,
            )
        )
        db.commit()
    finally:
        db.close()
    print("Administrator created.")
    return 0


def seed() -> int:
    from app.db import SessionLocal
    from app.seed import SeedError, seed_demo

    db = SessionLocal()
    try:
        report = seed_demo(db)
    except SeedError as exc:
        print(exc)
        return 1
    finally:
        db.close()
    print(
        f"Seed terminé : {report.users} utilisateur(s), {report.jobs} offre(s), "
        f"{report.applications} candidature(s), {report.documents} document(s) créés."
    )
    return 0


def generate_fixtures() -> int:
    from pathlib import Path

    from app.seed import write_fixtures

    files = write_fixtures(Path("data/fixtures"))
    print(f"{len(files)} document(s) fictif(s) écrit(s) dans data/fixtures.")
    return 0


def generate_encryption_key() -> int:
    from cryptography.fernet import Fernet

    print(Fernet.generate_key().decode("ascii"))
    print("Copiez cette clé dans DOCUMENT_ENCRYPTION_KEY de votre fichier .env.")
    print(
        "Conservez une sauvegarde sécurisée de cette clé : sans elle, "
        "les documents chiffrés sont irrécupérables."
    )
    return 0


def encrypt_existing_documents() -> int:
    from app.db import SessionLocal
    from app.models import Document, ImportedCandidateProfile
    from app.services.document_crypto import encrypt_document_bytes, encrypt_file_in_place
    from app.services.document_reader import resolve_upload_path

    # Fail fast if the key is absent or malformed, even if every file is already encrypted.
    encrypt_document_bytes(b"document-key-check")
    with SessionLocal() as db:
        documents = set(db.scalars(select(Document.stored_path)))
        profiles = list(db.scalars(select(ImportedCandidateProfile)))
        paths = documents | {profile.stored_path for profile in profiles}
        sanitized_profiles = 0
        for profile in profiles:
            changed = profile.extracted_text is not None
            profile.extracted_text = None
            provenance = dict(profile.provenance or {})
            extraction = provenance.get("extraction")
            if isinstance(extraction, dict):
                extraction = dict(extraction)
                identity = extraction.get("declared_identity")
                if isinstance(identity, dict):
                    extraction["declared_identity"] = {
                        "first_name": None,
                        "last_name": None,
                        "birth_date": None,
                    }
                    changed = True
                provenance["extraction"] = extraction
            profile.provenance = provenance
            sanitized_profiles += int(changed)
        db.commit()

    converted = 0
    errors = 0
    for stored_path in sorted(paths):
        try:
            path = resolve_upload_path(stored_path)
            converted += int(encrypt_file_in_place(path))
        except Exception as exc:
            errors += 1
            print(f"Échec de chiffrement pour {stored_path}: {type(exc).__name__}")
    already_encrypted = len(paths) - converted - errors
    print(
        f"Documents convertis : {converted}; déjà chiffrés : {already_encrypted}; "
        f"profils importés assainis : {sanitized_profiles}; erreurs : {errors}."
    )
    return 1 if errors else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "create-admin",
            "seed-demo",
            "generate-fixtures",
            "generate-encryption-key",
            "encrypt-existing-documents",
        ],
    )
    args = parser.parse_args()
    if args.command == "create-admin":
        return create_admin()
    if args.command == "seed-demo":
        return seed()
    if args.command == "generate-fixtures":
        return generate_fixtures()
    if args.command == "generate-encryption-key":
        return generate_encryption_key()
    if args.command == "encrypt-existing-documents":
        return encrypt_existing_documents()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
