import pytest

from app.agents.document_verification import (
    DocumentVerificationAgent,
    DocumentVerificationInput,
    VerificationExtractionOut,
    _cv_year,
)
from app.agents.matching import (
    DEFAULT_MATCHING_WEIGHTS,
    MatchingAgent,
    MatchingAgentError,
    MatchingInput,
    SemanticCriterionOut,
    SemanticEvaluationOut,
)
from app.schemas.agent_outputs import (
    DeclaredIdentityOut,
    DocumentVerificationOut,
    ExtractedProfileOut,
    StructuredRequirementsOut,
)


def _profile() -> ExtractedProfileOut:
    return ExtractedProfileOut(
        education=[
            "Master Data Science - Institut Numérique de Casablanca - 2022-2024"
        ],
        diplomas=["Master en Data Science obtenu en 2024"],
        skills=["Python", "SQL", "FastAPI"],
        languages=["Français"],
        declared_identity=DeclaredIdentityOut(
            first_name="Lina",
            last_name="Ait Omar",
        ),
    )


def _verification_extraction(
    *,
    title: str = "Master en Data Science",
    institution: str = (
        "Institut Numérique de Casablanca (établissement fictif pour ce scénario)"
    ),
    year: int = 2024,
) -> VerificationExtractionOut:
    return VerificationExtractionOut(
        first_name="Lina",
        last_name="Ait Omar",
        diploma_title=title,
        institution=institution,
        graduation_year=year,
    )


def _matching_input() -> MatchingInput:
    return MatchingInput(
        requirements=StructuredRequirementsOut(
            required_degree="Master en Data Science",
            minimum_experience_years=0,
            required_skills=["Python"],
            preferred_skills=["FastAPI"],
            languages=["Français"],
        ),
        profile=ExtractedProfileOut(
            education=["Master en Data Science"],
            diplomas=["Master en Data Science"],
            skills=["Python", "FastAPI", "SQL"],
            languages=["Français"],
            declared_identity=DeclaredIdentityOut(
                first_name="Hamza",
                last_name="El Mandouri",
            ),
        ),
        document_verification=DocumentVerificationOut(
            diploma_info={"title": "Master en Data Science"},
            cin_info={"first_name": "Hamza", "last_name": "El Mandouri"},
            compliance_level=100,
        ),
    )


def _matching_agent() -> MatchingAgent:
    agent = MatchingAgent.__new__(MatchingAgent)
    agent._weights = DEFAULT_MATCHING_WEIGHTS.copy()
    return agent


def _all_match_semantics() -> SemanticEvaluationOut:
    return SemanticEvaluationOut(
        criteria=[
            SemanticCriterionOut(
                name="degree",
                verdict="match",
                justification="Le diplôme déclaré correspond.",
                evidence=["Master en Data Science"],
            ),
            SemanticCriterionOut(
                name="required_skill:Python",
                verdict="match",
                justification="Python est déclaré.",
                evidence=["Python"],
            ),
            SemanticCriterionOut(
                name="preferred_skill:FastAPI",
                verdict="match",
                justification="FastAPI est déclaré.",
                evidence=["FastAPI"],
            ),
            SemanticCriterionOut(
                name="language:Français",
                verdict="match",
                justification="Le français est déclaré.",
                evidence=["Français"],
            ),
        ]
    )


def test_degree_is_optional_in_structured_job_requirements() -> None:
    result = StructuredRequirementsOut(minimum_experience_years=0)
    explicit_empty = StructuredRequirementsOut(
        required_degree="   ",
        minimum_experience_years=0,
    )

    assert result.required_degree == ""
    assert explicit_empty.required_degree == ""


def test_cv_year_uses_end_of_education_period() -> None:
    profile = ExtractedProfileOut(
        education=["Master Data Science - 2022-2024"],
        diplomas=["Master en Data Science"],
    )

    assert _cv_year(profile) == 2024


def test_document_verification_accepts_consistent_title_institution_and_year() -> None:
    data = DocumentVerificationInput(
        diploma_text="Document diplôme fictif",
        cin_text="Document identité fictif",
        cv_profile=_profile(),
    )
    result = DocumentVerificationAgent(llm_client=None)._compare(
        data, _verification_extraction()
    )

    assert result.compliance_level == 100
    assert result.inconsistencies == []


def test_document_verification_flags_diploma_title_and_institution_mismatch() -> None:
    data = DocumentVerificationInput(
        diploma_text="Document diplôme fictif",
        cin_text="Document identité fictif",
        cv_profile=_profile(),
    )
    result = DocumentVerificationAgent(llm_client=None)._compare(
        data,
        _verification_extraction(
            title="Licence en Informatique",
            institution="Institut Atlas de Rabat",
        ),
    )

    fields = {item.field for item in result.inconsistencies}
    assert "intitulé du diplôme" in fields
    assert "établissement" in fields
    assert "année de diplôme" not in fields


def test_matching_uses_explicit_criterion_ids_and_keeps_languages_separate() -> None:
    result = _matching_agent()._calculate(_matching_input(), _all_match_semantics())

    assert result.global_score == 100
    assert result.matching_skills == ["Python", "FastAPI"]
    assert result.missing_skills == []
    assert "Français" not in result.matching_skills


def test_missing_matching_criterion_is_explicitly_scored_zero() -> None:
    semantics = _all_match_semantics().model_copy(
        update={
            "criteria": [
                item
                for item in _all_match_semantics().criteria
                if item.name != "required_skill:Python"
            ]
        }
    )
    result = _matching_agent()._calculate(_matching_input(), semantics)

    required_skill = next(
        item for item in result.criteria if item.name == "required_skills"
    )
    assert required_skill.score == 0
    assert result.missing_skills == ["Python"]


def test_matching_rejects_unknown_or_duplicate_criterion_ids() -> None:
    agent = _matching_agent()
    data = _matching_input()
    expected = _all_match_semantics()
    unknown = expected.model_copy(
        update={
            "criteria": [
                *expected.criteria,
                SemanticCriterionOut(name="experience", verdict="match"),
            ]
        }
    )
    duplicate = expected.model_copy(
        update={"criteria": [*expected.criteria, expected.criteria[0]]}
    )

    with pytest.raises(MatchingAgentError, match="inattendu"):
        agent._calculate(data, unknown)
    with pytest.raises(MatchingAgentError, match="dupliqué"):
        agent._calculate(data, duplicate)


def test_matching_rejects_evidence_from_an_unrelated_skill() -> None:
    semantics = _all_match_semantics().model_copy(
        update={
            "criteria": [
                item.model_copy(update={"evidence": ["SQL"]})
                if item.name == "required_skill:Python"
                else item
                for item in _all_match_semantics().criteria
            ]
        }
    )
    result = _matching_agent()._calculate(_matching_input(), semantics)

    assert result.missing_skills == ["Python"]


def test_matching_request_does_not_send_candidate_identity_to_llm() -> None:
    class CaptureLLM:
        input_data = ""

        def generate_structured(self, prompt, input_data, output_model):
            self.input_data = input_data
            return SemanticEvaluationOut(criteria=[])

    llm = CaptureLLM()
    agent = _matching_agent()
    agent._llm_client = llm
    agent.run(_matching_input())

    assert "Hamza" not in llm.input_data
    assert "El Mandouri" not in llm.input_data
    assert "cin_info" not in llm.input_data


def test_admin_detail_displays_extracted_experiences_and_diploma() -> None:
    from fastapi.testclient import TestClient

    from app.db import SessionLocal
    from app.main import app
    from app.models import (
        Application,
        ApplicationStatus,
        DocumentVerification,
        ExtractedProfile,
        Job,
        JobStatus,
        User,
        UserRole,
    )
    from app.security.auth import hash_password
    from tests.helpers import _admin, _login

    with SessionLocal() as db:
        job = Job(
            title="Offre académique",
            description="Offre créée pour vérifier l'affichage du profil extrait.",
            status=JobStatus.PUBLISHED,
        )
        candidate = User(
            first_name="Lina",
            last_name="Ait Omar",
            email="academic-view@example.test",
            password_hash=hash_password("StrongPassword!123"),
            role=UserRole.CANDIDATE,
        )
        db.add_all([job, candidate])
        db.flush()
        application = Application(
            candidate_id=candidate.id,
            job_id=job.id,
            status=ApplicationStatus.COMPLETED,
        )
        db.add(application)
        db.flush()
        db.add(
            ExtractedProfile(
                application_id=application.id,
                data={
                    "education": ["Master Data Science - Institut Numérique de Casablanca"],
                    "diplomas": ["Master en Data Science obtenu en 2024"],
                    "experiences": [
                        {
                            "position": "Data Analyst junior",
                            "employer": "DataWay (entreprise fictive)",
                            "duration_months": 24,
                        }
                    ],
                },
            )
        )
        db.add(
            DocumentVerification(
                application_id=application.id,
                data={
                    "compliance_level": 80,
                    "diploma_info": {
                        "title": "Licence en Informatique",
                        "institution": "Institut Numérique de Casablanca",
                        "graduation_year": "2024",
                    },
                    "inconsistencies": [],
                },
            )
        )
        application_id = application.id
        db.commit()

    client = TestClient(app)
    _login(client, _admin())
    response = client.get(f"/admin/applications/{application_id}")

    assert response.status_code == 200
    assert "Formation déclarée" in response.text
    assert "Master Data Science" in response.text
    assert "Data Analyst junior" in response.text
    assert "DataWay (entreprise fictive)" in response.text
    assert "Licence en Informatique" in response.text
    assert "Institut Numérique de Casablanca" in response.text


def test_missing_cv_institution_is_reported_as_unverifiable() -> None:
    profile = ExtractedProfileOut(
        education=["Master en Data Science obtenu en 2024"],
        diplomas=["Master en Data Science obtenu en 2024"],
        declared_identity=DeclaredIdentityOut(
            first_name="Lina",
            last_name="Ait Omar",
        ),
    )
    data = DocumentVerificationInput(
        diploma_text="Document diplôme fictif",
        cin_text="Document identité fictif",
        cv_profile=profile,
    )
    result = DocumentVerificationAgent(llm_client=None)._compare(
        data, _verification_extraction()
    )

    institution_issue = next(
        item for item in result.inconsistencies if item.field == "établissement"
    )
    assert institution_issue.severity == "low"
    assert institution_issue.cv_value == "Non renseigné"
