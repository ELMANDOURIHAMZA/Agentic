import logging
import re
import unicodedata
from pathlib import Path

from pydantic import BaseModel, Field

from app.schemas.agent_outputs import (
    DocumentVerificationOut,
    ExtractedProfileOut,
    InconsistencyOut,
)
from app.services.llm import LLMClient, LLMError

logger = logging.getLogger(__name__)
_PROMPT = (Path(__file__).parent / "prompts" / "document_verification_agent.txt").read_text(
    encoding="utf-8"
)
_MASKED = "[masqué]"
_YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}\b")
_DEGREE_LEVELS = {
    "doctorat",
    "doctorate",
    "phd",
    "master",
    "msc",
    "maitrise",
    "licence",
    "license",
    "bachelor",
    "bsc",
    "ingenieur",
    "engineering",
    "dut",
    "bts",
    "deug",
}
_GENERIC_TOKENS = {
    "a",
    "au",
    "aux",
    "avec",
    "ce",
    "dans",
    "de",
    "des",
    "du",
    "en",
    "et",
    "etablissement",
    "fictif",
    "la",
    "le",
    "les",
    "obtenu",
    "obtenue",
    "pour",
    "scénario",
    "scenario",
    "universite",
    "university",
    "institut",
    "institution",
    "annee",
    "diplome",
    "diploma",
}


class DocumentVerificationInput(BaseModel):
    diploma_text: str | None = Field(default=None, max_length=100_000)
    cin_text: str | None = Field(default=None, max_length=100_000)
    cv_profile: ExtractedProfileOut
    diploma_read_error: str | None = Field(default=None, max_length=300)
    cin_read_error: str | None = Field(default=None, max_length=300)


class VerificationExtractionOut(BaseModel):
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    birth_date: str | None = Field(default=None, max_length=30)
    cin_number: str | None = Field(default=None, max_length=100)
    diploma_title: str | None = Field(default=None, max_length=300)
    institution: str | None = Field(default=None, max_length=300)
    graduation_year: int | None = Field(default=None, ge=1900, le=2100)


class DocumentVerificationAgentError(RuntimeError):
    """Erreur explicite de l'agent de vérification documentaire."""


def _normalized(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", without_accents.casefold()).strip()


def _significant_tokens(value: str) -> set[str]:
    return {
        token
        for token in _normalized(value).split()
        if token not in _GENERIC_TOKENS
        and not token.isdigit()
        and not _YEAR_PATTERN.fullmatch(token)
    }


def _degree_level(value: str) -> set[str]:
    return _significant_tokens(value) & _DEGREE_LEVELS


def _text_matches(left: str, right: str, *, threshold: float = 0.6) -> bool:
    left_tokens = _significant_tokens(left)
    right_tokens = _significant_tokens(right)
    if not left_tokens or not right_tokens:
        return False
    left_levels = left_tokens & _DEGREE_LEVELS
    right_levels = right_tokens & _DEGREE_LEVELS
    if left_levels and right_levels and left_levels.isdisjoint(right_levels):
        return False
    overlap = len(left_tokens & right_tokens)
    return overlap / min(len(left_tokens), len(right_tokens)) >= threshold


def _name_matches(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    return set(_normalized(left).split()) == set(_normalized(right).split())


def _mask_number(value: str | None) -> str:
    if not value:
        return _MASKED
    compact = re.sub(r"\s+", "", value)
    return f"****{compact[-4:]}" if len(compact) >= 4 else _MASKED


def _cv_diploma_values(profile: ExtractedProfileOut) -> list[str]:
    return [value for value in profile.diplomas if value.strip()] or [
        value for value in profile.education if value.strip()
    ]


def _cv_institution_values(profile: ExtractedProfileOut) -> list[str]:
    institutions: list[str] = []
    for education in profile.education:
        parts = re.split(r"\s+(?:-|–|—)\s+", education)
        for part in parts:
            tokens = _significant_tokens(part)
            if tokens and not (tokens & _DEGREE_LEVELS):
                institutions.append(part.strip())
    return institutions


def _cv_year(profile: ExtractedProfileOut) -> int | None:
    sources = profile.diplomas or profile.education
    years = [
        int(match.group(0))
        for value in sources
        for match in _YEAR_PATTERN.finditer(value)
    ]
    if not years and profile.diplomas:
        years = [
            int(match.group(0))
            for value in profile.education
            for match in _YEAR_PATTERN.finditer(value)
        ]
    return max(years) if years else None


def _degree_title_severity(cv_values: list[str], document_value: str | None) -> str:
    if not document_value:
        return "medium"
    document_levels = _degree_level(document_value)
    for value in cv_values:
        cv_levels = _degree_level(value)
        if cv_levels and document_levels and cv_levels.isdisjoint(document_levels):
            return "high"
    return "medium"


def _append_comparison(
    inconsistencies: list[InconsistencyOut],
    *,
    field: str,
    cv_values: list[str],
    document_value: str | None,
    severity: str = "medium",
    penalty: float = 20,
) -> float:
    if not document_value or not cv_values:
        inconsistencies.append(
            InconsistencyOut(
                field=field,
                cv_value=cv_values[0] if cv_values else "Non renseigné",
                document_value=document_value or "Non renseigné",
                severity="low",
            )
        )
        return 10
    if any(_text_matches(value, document_value) for value in cv_values):
        return 0
    inconsistencies.append(
        InconsistencyOut(
            field=field,
            cv_value=cv_values[0],
            document_value=document_value,
            severity=severity,
        )
    )
    return penalty


class DocumentVerificationAgent:
    """Extrait les justificatifs puis compare les champs vérifiables au CV.

    La comparaison est déterministe : identité, intitulé/niveau du diplôme,
    établissement et année d'obtention. Les champs absents sont signalés comme
    non vérifiables ; ils ne sont pas présentés comme des incohérences avérées.
    """

    def __init__(self, llm_client: LLMClient) -> None:
        self._llm_client = llm_client

    def run(self, data: DocumentVerificationInput) -> DocumentVerificationOut:
        if not data.diploma_text and not data.diploma_read_error:
            data.diploma_read_error = "Document vide."
        if not data.cin_text and not data.cin_read_error:
            data.cin_read_error = "Document vide."
        input_data = (
            "<document_diplome>\n"
            f"{data.diploma_text or '[document indisponible]'}\n"
            "</document_diplome>\n"
            "<document_cin>\n"
            f"{data.cin_text or '[document indisponible]'}\n"
            "</document_cin>"
        )
        try:
            extracted = self._llm_client.generate_structured(
                _PROMPT, input_data, VerificationExtractionOut
            )
        except (LLMError, ValueError, TypeError) as exc:
            logger.error("DocumentVerificationAgent échoué: %s", type(exc).__name__)
            raise DocumentVerificationAgentError(
                "L'extraction des justificatifs a échoué."
            ) from exc
        return self._compare(data, extracted)

    def _compare(
        self, data: DocumentVerificationInput, extracted: VerificationExtractionOut
    ) -> DocumentVerificationOut:
        inconsistencies: list[InconsistencyOut] = []
        compliance = 100.0
        diploma_info = {
            "title": extracted.diploma_title or "",
            "institution": extracted.institution or "",
            "graduation_year": str(extracted.graduation_year or ""),
        }
        cin_info = {
            "first_name": extracted.first_name or "",
            "last_name": extracted.last_name or "",
            "birth_date": _MASKED if extracted.birth_date else "",
            "cin_number": _mask_number(extracted.cin_number),
        }
        if data.diploma_read_error:
            inconsistencies.append(
                InconsistencyOut(
                    field="diplome",
                    cv_value="Non vérifiable",
                    document_value="Document illisible ou vide",
                    severity="low",
                )
            )
            compliance -= 50
        if data.cin_read_error:
            inconsistencies.append(
                InconsistencyOut(
                    field="CIN",
                    cv_value="Non vérifiable",
                    document_value="Document illisible ou vide",
                    severity="low",
                )
            )
            compliance -= 50

        cv_identity = data.cv_profile.declared_identity
        for field, cv_value, document_value in (
            ("prénom", cv_identity.first_name, extracted.first_name),
            ("nom", cv_identity.last_name, extracted.last_name),
        ):
            if data.cin_read_error:
                continue
            if not cv_value or not document_value:
                inconsistencies.append(self._missing(field, cv_value, document_value))
                compliance -= 10
            elif not _name_matches(cv_value, document_value):
                severity = (
                    "medium"
                    if set(_normalized(cv_value).split()) & set(_normalized(document_value).split())
                    else "high"
                )
                inconsistencies.append(
                    InconsistencyOut(
                        field=field,
                        cv_value=cv_value,
                        document_value=document_value,
                        severity=severity,
                    )
                )
                compliance -= 30 if severity == "medium" else 50

        if not data.diploma_read_error:
            diploma_values = _cv_diploma_values(data.cv_profile)
            compliance -= _append_comparison(
                inconsistencies,
                field="intitulé du diplôme",
                cv_values=diploma_values,
                document_value=extracted.diploma_title,
                severity=_degree_title_severity(
                    diploma_values, extracted.diploma_title
                ),
                penalty=35,
            )
            institution_values = _cv_institution_values(data.cv_profile)
            compliance -= _append_comparison(
                inconsistencies,
                field="établissement",
                cv_values=institution_values,
                document_value=extracted.institution,
                severity="medium",
                penalty=20,
            )

            cv_year = _cv_year(data.cv_profile)
            if cv_year is None or extracted.graduation_year is None:
                inconsistencies.append(
                    self._missing("année de diplôme", cv_year, extracted.graduation_year)
                )
                compliance -= 10
            elif cv_year != extracted.graduation_year:
                gap = abs(cv_year - extracted.graduation_year)
                severity = "high" if gap >= 5 else "medium"
                inconsistencies.append(
                    InconsistencyOut(
                        field="année de diplôme",
                        cv_value=str(cv_year),
                        document_value=str(extracted.graduation_year),
                        severity=severity,
                    )
                )
                compliance -= 35 if severity == "high" else 20

        return DocumentVerificationOut(
            diploma_info=diploma_info,
            cin_info=cin_info,
            inconsistencies=inconsistencies,
            compliance_level=max(0, compliance),
        )

    @staticmethod
    def _missing(field: str, cv_value: object, document_value: object) -> InconsistencyOut:
        return InconsistencyOut(
            field=field,
            cv_value="Non renseigné" if cv_value is None else str(cv_value),
            document_value="Non renseigné" if document_value is None else str(document_value),
            severity="low",
        )
