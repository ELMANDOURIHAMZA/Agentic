import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.config import get_settings
from app.schemas.agent_outputs import (
    DocumentVerificationOut,
    ExtractedProfileOut,
    MatchingCriterionOut,
    MatchingOut,
    StructuredRequirementsOut,
)
from app.services.llm import LLMClient, LLMError

logger = logging.getLogger(__name__)
_PROMPT = (Path(__file__).parent / "prompts" / "matching_agent.txt").read_text(encoding="utf-8")

DEFAULT_MATCHING_WEIGHTS = {
    "required_skills": 40.0,
    "experience": 20.0,
    "degree": 15.0,
    "preferred_skills": 10.0,
    "languages": 5.0,
    "documents": 10.0,
}


def validate_matching_weights(weights: dict[str, float] = DEFAULT_MATCHING_WEIGHTS) -> None:
    if round(sum(weights.values()), 6) != 100:
        raise ValueError("Les pondérations du matching doivent totaliser 100.")


def configured_matching_weights() -> dict[str, float]:
    settings = get_settings()
    weights = {
        "required_skills": settings.matching_required_skills_weight,
        "experience": settings.matching_experience_weight,
        "degree": settings.matching_degree_weight,
        "preferred_skills": settings.matching_preferred_skills_weight,
        "languages": settings.matching_languages_weight,
        "documents": settings.matching_documents_weight,
    }
    validate_matching_weights(weights)
    return weights


class MatchingInput(BaseModel):
    requirements: StructuredRequirementsOut
    profile: ExtractedProfileOut
    document_verification: DocumentVerificationOut


Verdict = Literal["match", "partiel", "absent"]


class SemanticCriterionOut(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    verdict: Verdict
    justification: str = Field(default="", max_length=1000)
    evidence: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return value.strip()


class SemanticEvaluationOut(BaseModel):
    criteria: list[SemanticCriterionOut] = Field(default_factory=list, max_length=200)


class MatchingAgentError(RuntimeError):
    """Erreur explicite de l'agent de matching."""


# Unification des variantes arabes courantes (alef, ya, ta marbuta) et suppression du tatweel.
_ARABIC_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ـ": None})
_DEGREE_LEVELS = {
    "doctorat",
    "doctorate",
    "phd",
    "master",
    "msc",
    "licence",
    "license",
    "bachelor",
    "bsc",
    "ingenieur",
    "dut",
    "bts",
    "deug",
}
_GENERIC_TOKENS = {
    "a", "au", "aux", "avec", "de", "des", "du", "en", "et", "la", "le", "les",
    "ou", "pour", "domaine", "equivalent", "degree", "qualification",
}


def _norm(value: str) -> str:
    """Normalise un texte multilingue (français, anglais, arabe) pour comparer sans accent."""
    decomposed = unicodedata.normalize("NFKD", value)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    plain = plain.translate(_ARABIC_FOLD).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w+#.]+|_", " ", plain)).strip()


def _profile_sources(profile: ExtractedProfileOut, kind: str) -> list[str]:
    if kind == "degree":
        return [*profile.education, *profile.diplomas]
    if kind == "language":
        return list(profile.languages)
    values = [*profile.skills, *profile.certifications]
    values.extend(profile.professional_contributions)
    values.extend(
        technology
        for project in profile.projects
        for technology in project.technologies
    )
    values.extend(
        text
        for project in profile.projects
        for text in (project.name, project.description)
        if text
    )
    values.extend(
        text
        for experience in profile.experiences
        for text in (experience.position,)
        if text
    )
    return values


def _evidence_supports(
    evidence: str, sources: list[str], *, kind: str, required_value: str
) -> bool:
    normalized_evidence = _norm(evidence)
    if not normalized_evidence or not any(
        normalized_evidence in _norm(source) for source in sources
    ):
        return False

    evidence_tokens = set(normalized_evidence.split())
    required_tokens = {
        token
        for token in _norm(required_value).split()
        if token not in _GENERIC_TOKENS
    }
    if not required_tokens:
        return True
    if kind == "degree":
        expected_levels = required_tokens & _DEGREE_LEVELS
        if expected_levels:
            return bool(expected_levels & evidence_tokens)
        return bool(required_tokens & evidence_tokens)
    return required_tokens.issubset(evidence_tokens)


def _verdict_score(verdict: Verdict) -> float:
    return {"match": 100.0, "partiel": 50.0, "absent": 0.0}[verdict]


class MatchingAgent:
    def __init__(self, llm_client: LLMClient) -> None:
        self._llm_client = llm_client
        self._weights = configured_matching_weights()

    def run(self, data: MatchingInput) -> MatchingOut:
        safe_profile = data.profile.model_copy(
            update={
                "declared_identity": data.profile.declared_identity.model_copy(
                    update={"first_name": None, "last_name": None, "birth_date": None}
                )
            }
        )
        safe_verification = {
            "diploma_info": data.document_verification.diploma_info,
            "compliance_level": data.document_verification.compliance_level,
        }
        request = (
            f"<exigences>\n{data.requirements.model_dump_json()}\n</exigences>\n"
            f"<profil_non_fiable>\n{safe_profile.model_dump_json(exclude_none=True)}\n"
            "</profil_non_fiable>\n"
            f"<verification>\n{json.dumps(safe_verification, ensure_ascii=False)}\n</verification>"
        )
        try:
            semantic = self._llm_client.generate_structured(_PROMPT, request, SemanticEvaluationOut)
        except (LLMError, ValueError, TypeError) as exc:
            logger.error("MatchingAgent échoué: %s", type(exc).__name__)
            raise MatchingAgentError("L'évaluation du matching a échoué.") from exc
        return self._calculate(data, semantic)

    @staticmethod
    def _expected_semantic_criteria(
        requirements: StructuredRequirementsOut,
    ) -> dict[str, tuple[str, str]]:
        expected: dict[str, tuple[str, str]] = {}
        if requirements.required_degree.strip():
            expected["degree"] = ("degree", requirements.required_degree)
        for value in requirements.required_skills:
            expected[f"required_skill:{value}"] = ("skill", value)
        for value in requirements.preferred_skills:
            expected[f"preferred_skill:{value}"] = ("skill", value)
        for value in requirements.languages:
            expected[f"language:{value}"] = ("language", value)
        return expected

    def _index_evaluations(
        self, requirements: StructuredRequirementsOut, profile: ExtractedProfileOut,
        semantic: SemanticEvaluationOut,
    ) -> dict[str, SemanticCriterionOut]:
        expected = self._expected_semantic_criteria(requirements)
        evaluations: dict[str, SemanticCriterionOut] = {}
        for item in semantic.criteria:
            key = item.name
            if key not in expected:
                raise MatchingAgentError(
                    f"Identifiant de critère inattendu : {key!r}."
                )
            if key in evaluations:
                raise MatchingAgentError(
                    f"Identifiant de critère dupliqué : {key!r}."
                )
            kind, required_value = expected[key]
            evaluations[key] = self._verified(item, profile, kind, required_value)

        for key in expected.keys() - evaluations.keys():
            evaluations[key] = SemanticCriterionOut(
                name=key,
                verdict="absent",
                justification="Critère non évalué par l'agent ; score nul appliqué.",
                evidence=[],
            )
        return evaluations

    def _calculate(self, data: MatchingInput, semantic: SemanticEvaluationOut) -> MatchingOut:
        evaluations = self._index_evaluations(data.requirements, data.profile, semantic)
        active = self._active_criteria(data.requirements)
        active_total = sum(self._weights[name] for name in active)
        details: list[MatchingCriterionOut] = []
        weighted_score = 0.0
        matching: list[str] = []
        missing: list[str] = []

        for criterion in active:
            score, justification, evidence = self._criterion_score(
                criterion, data, evaluations, matching, missing
            )
            effective_weight = self._weights[criterion] / active_total * 100
            details.append(
                MatchingCriterionOut(
                    name=criterion,
                    score=score,
                    weight=effective_weight,
                    justification=justification,
                    evidence=evidence,
                )
            )
            weighted_score += score * effective_weight / 100
        return MatchingOut(
            global_score=round(max(0.0, min(100.0, weighted_score)), 1),
            criteria=details,
            matching_skills=list(dict.fromkeys(matching)),
            missing_skills=list(dict.fromkeys(missing)),
        )

    @staticmethod
    def _active_criteria(requirements: StructuredRequirementsOut) -> list[str]:
        active = ["documents"]
        if requirements.required_skills:
            active.append("required_skills")
        if requirements.minimum_experience_years > 0:
            active.append("experience")
        if requirements.required_degree.strip():
            active.append("degree")
        if requirements.preferred_skills:
            active.append("preferred_skills")
        if requirements.languages:
            active.append("languages")
        return active

    @staticmethod
    def _verified(
        item: SemanticCriterionOut,
        profile: ExtractedProfileOut,
        kind: str,
        required_value: str,
    ) -> SemanticCriterionOut:
        if item.verdict == "absent":
            return item
        sources = _profile_sources(profile, kind)
        if not item.evidence or any(
            not _evidence_supports(
                evidence, sources, kind=kind, required_value=required_value
            )
            for evidence in item.evidence
        ):
            return item.model_copy(update={"verdict": "absent", "evidence": []})
        return item

    def _criterion_score(
        self,
        criterion: str,
        data: MatchingInput,
        evaluations: dict[str, SemanticCriterionOut],
        matching: list[str],
        missing: list[str],
    ) -> tuple[float, str, list[str]]:
        if criterion == "documents":
            return (
                data.document_verification.compliance_level,
                "Conformité documentaire déterministe.",
                [],
            )
        if criterion == "experience":
            years = sum(item.duration_months for item in data.profile.experiences) / 12
            required = data.requirements.minimum_experience_years
            return (
                min(100.0, years / required * 100),
                f"{years:.1f} année(s) pour {required:.1f} exigée(s).",
                [],
            )
        if criterion == "degree":
            return self._aggregate("degree", evaluations)
        if criterion == "languages":
            return self._aggregate_items(
                "language", data.requirements.languages, evaluations, matching, missing
            )
        if criterion == "required_skills":
            return self._aggregate_items(
                "required_skill",
                data.requirements.required_skills,
                evaluations,
                matching,
                missing,
            )
        return self._aggregate_items(
            "preferred_skill",
            data.requirements.preferred_skills,
            evaluations,
            matching,
            missing,
        )

    @staticmethod
    def _aggregate(
        name: str, evaluations: dict[str, SemanticCriterionOut]
    ) -> tuple[float, str, list[str]]:
        item = evaluations.get(name)
        if item is None:
            return 0.0, "Aucune évaluation vérifiable.", []
        return _verdict_score(item.verdict), item.justification, item.evidence

    def _aggregate_items(
        self,
        prefix: str,
        values: list[str],
        evaluations: dict[str, SemanticCriterionOut],
        matching: list[str],
        missing: list[str],
    ) -> tuple[float, str, list[str]]:
        scores: list[float] = []
        evidence: list[str] = []
        for value in values:
            item = evaluations.get(f"{prefix}:{value}")
            score = _verdict_score(item.verdict) if item else 0.0
            scores.append(score)
            if score:
                if prefix in {"required_skill", "preferred_skill"}:
                    matching.append(value)
                evidence.extend(item.evidence if item else [])
            elif prefix in {"required_skill", "preferred_skill"}:
                missing.append(value)
        return sum(scores) / len(scores), "Moyenne des verdicts par élément.", evidence
