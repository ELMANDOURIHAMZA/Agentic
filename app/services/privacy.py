"""Heuristic local redaction before sending CV/diploma text to an external LLM.

This is defence in depth, not a guarantee of anonymisation. Use synthetic
documents for demonstrations and review data flows before production use.
"""

from __future__ import annotations

import re

_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_MOROCCAN_PHONE = re.compile(r"(?<!\w)(?:\+212|00212|0)(?:[\s().-]*\d){9}(?!\w)")
_GENERIC_PHONE = re.compile(r"(?<!\w)\+?\d[\d .()/-]{8,}\d(?!\w)")
_ID_NUMBER = re.compile(r"(?i)(?<![\w])[A-Z]{1,3}[ -]?\d{5,12}(?![\w])")
_ADDRESS_LINE = re.compile(
    r"(?im)^\s*(?:adresse(?: personnelle)?|address|domicile|العنوان)\s*[:：-].*$"
)
_IDENTITY_LINE = re.compile(
    r"(?im)^\s*(?:nom(?: de famille)?|pr[ée]nom|full\s+name|first\s+name|"
    r"last\s+name|surname|given\s+name|candidate\s+name|titulaire(?:\s+du\s+dipl[ôo]me)?|"
    r"holder|email|e-mail|courriel|t[ée]l[ée]phone|phone|mobile|date\s+de\s+naissance|"
    r"birth\s+date|dob|n[°ºo]?\s*cin|cin\s*(?:number|no\.?|n[°ºo])?|"
    r"national\s+id(?:entity)?|id\s+number|nationality|nationalit[eé]|gender|genre|sexe|sex|"
    r"age|âge|marital\s+status|family\s+status|civil\s+status|situation\s+familiale|état\s+civil|"
    r"photo|photograph|profile\s+photo|رقم البطاقة الوطنية|تاريخ الميلاد|الجنس|العمر|الجنسية|"
    r"الحالة الاجتماعية|الحالة العائلية|الصورة الشخصية|صورة شخصية|"
    r"الاسم الشخصي|الإسم الشخصي|الاسم العائلي|اسم العائلة)\s*[:：-].*$"
)


def redact_personal_data(text: str, known_values: list[str] | tuple[str, ...] = ()) -> str:
    """Remove common contact/identity patterns and caller-supplied known names."""
    redacted = text
    values = {value.strip() for value in known_values if value and value.strip()}
    for value in sorted(values, key=len, reverse=True):
        pattern = rf"(?<!\w){re.escape(value)}(?!\w)"
        redacted = re.sub(pattern, "[IDENTITE MASQUEE]", redacted, flags=re.IGNORECASE)
    redacted = _IDENTITY_LINE.sub("[LIGNE PERSONNELLE MASQUEE]", redacted)
    redacted = _ADDRESS_LINE.sub("[ADRESSE MASQUEE]", redacted)
    redacted = _EMAIL.sub("[EMAIL MASQUE]", redacted)
    redacted = _URL.sub("[LIEN MASQUE]", redacted)
    redacted = _MOROCCAN_PHONE.sub("[TELEPHONE MASQUE]", redacted)
    redacted = _GENERIC_PHONE.sub("[TELEPHONE MASQUE]", redacted)
    redacted = _ID_NUMBER.sub("[IDENTIFIANT MASQUE]", redacted)
    return redacted


def extract_cv_identity(text: str) -> tuple[str, str] | None:
    """Best-effort local extraction of a CV header name; never calls an LLM."""
    fields: dict[str, str] = {}
    labels = {
        "first": re.compile(
            r"^\s*(?:pr[eé]nom|first\s+name|given\s+name)\s*[:：-]\s*(.+)$",
            re.IGNORECASE,
        ),
        "last": re.compile(
            r"^\s*(?:nom|last\s+name|surname|family\s+name)\s*[:：-]\s*(.+)$",
            re.IGNORECASE,
        ),
        "full": re.compile(
            r"^\s*(?:nom\s+complet|full\s+name)\s*[:：-]\s*(.+)$",
            re.IGNORECASE,
        ),
    }
    for line in text.splitlines()[:20]:
        for key, pattern in labels.items():
            match = pattern.match(line.strip())
            if match and match.group(1).strip():
                fields.setdefault(key, match.group(1).strip())
    if fields.get("first") and fields.get("last"):
        return fields["first"], fields["last"]
    if fields.get("full"):
        tokens = fields["full"].split()
        if len(tokens) >= 2:
            return tokens[0], " ".join(tokens[1:])

    headings = {
        "cv",
        "curriculum",
        "vitae",
        "resume",
        "résumé",
        "profil",
        "profile",
        "contact",
        "skills",
        "compétences",
        "competences",
        "experience",
        "expérience",
        "education",
        "formation",
        "développeur",
        "développeuse",
        "developer",
        "engineer",
        "ingénieur",
        "ingénieure",
        "analyst",
        "analyste",
        "manager",
        "data",
        "backend",
        "frontend",
        "software",
        "professional",
        "summary",
        "master",
        "licence",
        "bachelor",
        "doctorat",
        "phd",
        "université",
        "universite",
        "university",
        "school",
        "diplôme",
        "diplome",
        "attestation",
        "in",
        "of",
    }
    for line in text.splitlines()[:8]:
        tokens = [token.strip(".,;:|()[]{}") for token in line.strip().split()]
        candidate_tokens: list[str] = []
        for token in tokens:
            if token.casefold() in headings:
                break
            if (
                not token
                or not any(char.isalpha() for char in token)
                or any(char.isdigit() for char in token)
                or not re.fullmatch(r"[\w'’.-]+", token, flags=re.UNICODE)
            ):
                break
            candidate_tokens.append(token)
        if 2 <= len(candidate_tokens) <= 4:
            return candidate_tokens[0], " ".join(candidate_tokens[1:])
    return None
