import logging
from pathlib import Path

from pydantic import BaseModel, Field

from app.agents.normalization import normalize_skills
from app.schemas.agent_outputs import ExtractedProfileOut
from app.services.llm import LLMClient, LLMError
from app.services.privacy import extract_cv_identity, redact_personal_data

logger = logging.getLogger(__name__)
_PROMPT = (Path(__file__).parent / "prompts" / "cv_extraction_agent.txt").read_text(
    encoding="utf-8"
)
_MAX_CV_TEXT = 20_000


class CVExtractionInput(BaseModel):
    cv_text: str = Field(min_length=1, max_length=100_000)
    personal_data_to_redact: list[str] = Field(default_factory=list, max_length=20)


class CVExtractionAgentError(RuntimeError):
    """Erreur explicite de l'agent d'extraction du CV."""


class CVExtractionAgent:
    def __init__(self, llm_client: LLMClient, max_text_length: int = _MAX_CV_TEXT) -> None:
        if max_text_length < 1:
            raise ValueError("La limite du texte CV doit être positive.")
        self._llm_client = llm_client
        self._max_text_length = max_text_length

    def run(self, data: CVExtractionInput) -> ExtractedProfileOut:
        local_identity = extract_cv_identity(data.cv_text)
        personal_values = list(data.personal_data_to_redact)
        if local_identity:
            personal_values.extend([*local_identity, " ".join(local_identity)])
        text = redact_personal_data(data.cv_text.strip(), personal_values)
        if not text.strip():
            raise CVExtractionAgentError(
                "Le CV ne contient aucun contenu exploitable après masquage."
            )
        if len(text) > self._max_text_length:
            logger.warning(
                "CV tronqué avant extraction: longueur=%d limite=%d",
                len(text),
                self._max_text_length,
            )
            text = text[: self._max_text_length]
        input_data = f"<cv_non_fiable>\n{text}\n</cv_non_fiable>"
        try:
            result = self._llm_client.generate_structured(_PROMPT, input_data, ExtractedProfileOut)
            values = result.model_dump()
            values["skills"] = normalize_skills(values["skills"])
            if local_identity:
                values["declared_identity"] = {
                    "first_name": local_identity[0],
                    "last_name": local_identity[1],
                    "birth_date": None,
                }
            else:
                values["declared_identity"] = {
                    "first_name": None,
                    "last_name": None,
                    "birth_date": None,
                }
            return ExtractedProfileOut.model_validate(values)
        except (LLMError, ValueError, TypeError) as exc:
            logger.error("CVExtractionAgent échoué: %s", type(exc).__name__)
            raise CVExtractionAgentError("L'extraction du CV a échoué.") from exc


def max_cv_text_length() -> int:
    return _MAX_CV_TEXT
