from app.agents.cv_extraction import CVExtractionAgent, CVExtractionInput
from app.services.benchmark import _privacy_safe_extraction
from app.services.llm import LLMClient
from tests.llm_fakes import FakeLLM


def test_benchmark_payload_does_not_persist_cv_identity(llm_env) -> None:
    extracted = CVExtractionAgent(LLMClient(transport=FakeLLM())).run(
        CVExtractionInput(
            cv_text="Nadia Bennani\nCompétences : Python, SQL",
        )
    )
    payload = _privacy_safe_extraction(extracted)

    assert payload["declared_identity"] == {
        "first_name": None,
        "last_name": None,
        "birth_date": None,
    }
    assert "Nadia" not in str(payload)
    assert "Bennani" not in str(payload)
