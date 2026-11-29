from app.agents.cv_extraction import CVExtractionAgent, CVExtractionInput
from app.agents.document_verification import DocumentVerificationAgent, DocumentVerificationInput
from app.agents.matching import MatchingAgent, MatchingInput
from app.agents.report import ReportAgent, ReportInput
from app.schemas.agent_outputs import (
    DocumentVerificationOut,
    ExtractedProfileOut,
    InconsistencyOut,
    MatchingOut,
    ReportOut,
    StructuredRequirementsOut,
)


class RecordingLLM:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def generate_structured(self, prompt, input_data, schema):
        self.requests.append(str(input_data))
        if schema.__name__ == "SemanticEvaluationOut":
            return schema(criteria=[])
        if schema.__name__ == "DiplomaFactsOut":
            return schema(
                diploma_title="Master informatique",
                institution="Université fictive",
                graduation_year=2022,
            )
        if schema.__name__ == "ExtractedProfileOut":
            return schema()
        if schema is ReportOut:
            return ReportOut(conclusion="Rapport factuel et neutre.")
        raise AssertionError(f"Unexpected schema: {schema.__name__}")


def _sensitive_test_data():
    requirements = StructuredRequirementsOut(
        required_degree="",
        minimum_experience_years=0,
    )
    profile = ExtractedProfileOut(
        education=["Master informatique 2022"],
        diplomas=["Master informatique 2022"],
        declared_identity={
            "first_name": "Nadia",
            "last_name": "Bennani",
            "birth_date": "1998-04-12",
        },
    )
    verification = DocumentVerificationOut(
        diploma_info={
            "holder_first_name": "Meriem",
            "holder_last_name": "Bennani",
            "title": "Master informatique",
        },
        cin_info={
            "first_name": "Nadia",
            "last_name": "Bennani",
            "birth_date": "[masqué]",
            "cin_number": "****1234",
        },
        inconsistencies=[
            InconsistencyOut(
                field="prénom du titulaire du diplôme",
                cv_value="Nadia",
                document_value="Meriem",
                severity="high",
            )
        ],
        compliance_level=50,
    )
    return requirements, profile, verification


def test_matching_llm_receives_no_candidate_identity() -> None:
    requirements, profile, verification = _sensitive_test_data()
    llm = RecordingLLM()

    MatchingAgent(llm).run(
        MatchingInput(
            requirements=requirements,
            profile=profile,
            document_verification=verification,
        )
    )

    request = llm.requests[0]
    for value in ("Nadia", "Bennani", "Meriem", "1998-04-12", "1234"):
        assert value not in request
    assert '"compliance_level": 50' in request


def test_report_llm_receives_redacted_identity_but_admin_report_keeps_inconsistency() -> None:
    requirements, profile, verification = _sensitive_test_data()
    llm = RecordingLLM()
    matching = MatchingOut(global_score=50, criteria=[])

    report = ReportAgent(llm).run(
        ReportInput(
            requirements=requirements,
            profile=profile,
            document_verification=verification,
            matching=matching,
        )
    )

    request = llm.requests[0]
    for value in ("Nadia", "Bennani", "Meriem", "1998-04-12", "1234"):
        assert value not in request
    assert "[identité masquée]" in request
    assert any("Nadia / Meriem" in item for item in report.inconsistencies)
    assert "[identité masquée]" in llm.requests[0]


def test_cv_extraction_redacts_candidate_identity_and_contact_data(llm_env) -> None:
    llm = RecordingLLM()
    CVExtractionAgent(llm).run(
        CVExtractionInput(
            cv_text=(
                "Nadia Bennani\nEmail: nadia.private@example.test\n"
                "Téléphone: +212 612 345 678\nDate de naissance: 12/04/1998\n"
                "Gender: Female\nAge: 29\nNationality: Moroccan\n"
                "Marital status: Married\nPhoto: portrait.jpg\n"
                "Compétences: Python, SQL"
            ),
            personal_data_to_redact=["Nadia", "Bennani", "Nadia Bennani"],
        )
    )
    request = llm.requests[-1]
    for value in (
        "Nadia",
        "Bennani",
        "nadia.private@example.test",
        "+212 612 345 678",
        "12/04/1998",
        "Female",
        "29",
        "Moroccan",
        "Married",
        "portrait.jpg",
    ):
        assert value not in request
    assert "Python" in request


def test_cv_header_identity_is_extracted_locally_and_never_sent_to_groq(llm_env) -> None:
    llm = RecordingLLM()
    profile = CVExtractionAgent(llm).run(
        CVExtractionInput(cv_text="CURRICULUM VITAE\nNadia Bennani\nCompétences : Python, SQL")
    )
    request = llm.requests[-1]
    assert "Nadia" not in request and "Bennani" not in request
    assert profile.declared_identity.first_name == "Nadia"
    assert profile.declared_identity.last_name == "Bennani"


def test_document_verification_never_sends_cin_or_holder_identity_to_groq(llm_env) -> None:
    llm = RecordingLLM()
    profile = ExtractedProfileOut(
        education=["Master informatique 2022"],
        diplomas=["Master informatique 2022"],
        declared_identity={"first_name": "Nadia", "last_name": "Bennani"},
    )
    DocumentVerificationAgent(llm).run(
        DocumentVerificationInput(
            diploma_text=(
                "Prénom : Meriem\nNom : Bennani\n"
                "a obtenu le diplôme : Master informatique\n"
                "Établissement : Université fictive\nAnnée d'obtention : 2022"
            ),
            cin_text=(
                "Prénom : Nadia\nNom : Bennani\nDate de naissance : 12/04/1998\nN° CIN : ZZ123456"
            ),
            cv_profile=profile,
        )
    )
    request = llm.requests[-1]
    for value in ("Nadia", "Meriem", "Bennani", "12/04/1998", "ZZ123456"):
        assert value not in request
    assert "[Contenu confidentiel traité localement" in request
