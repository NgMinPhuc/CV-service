"""Application configuration via environment variables (pydantic-settings)."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Tokyo (original deployment, Amazon Rerank) and Sydney (new account is SCP-locked there,
# self-hosted rerank, ADR-0008). Other regions lack the model set we rely on.
ALLOWED_AWS_REGIONS = frozenset({"ap-northeast-1", "ap-southeast-2"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    grpc_port: int = Field(default=8104, alias="GRPC_PORT")
    database_url: str = Field(
        default="postgresql://cv_app:dev_cv_pw@localhost:5432/cv",
        alias="DATABASE_URL",
    )
    identity_grpc_addr: str = Field(default="localhost:8101", alias="IDENTITY_GRPC_ADDR")
    ai_grpc_addr: str = Field(default="localhost:8103", alias="AI_GRPC_ADDR")
    ai_embed_timeout_seconds: float = Field(default=30.0, alias="AI_EMBED_TIMEOUT_SECONDS")
    skills_taxonomy_path: Path = Field(
        default=Path("taxonomy/skills.yaml"),
        alias="SKILLS_TAXONOMY_PATH",
    )
    migrations_dir: Path = Field(
        default=Path("migrations"),
        alias="MIGRATIONS_DIR",
    )

    # Support both CV_ENCRYPTION_KEY (compose.yaml) and CV_ENC_KEY (Plan 001).
    cv_encryption_key: str = Field(
        default="dev-insecure-32-byte-key-replace",
        validation_alias=AliasChoices("CV_ENCRYPTION_KEY", "CV_ENC_KEY"),
    )

    # AWS Bedrock (L4 Claude, unified CLAUDE_FAST_MODEL_ID) and G2 Guardrails.
    aws_region: str = Field(default="ap-northeast-1", alias="AWS_REGION")
    claude_fast_model_id: str = Field(
        default="global.anthropic.claude-haiku-4-5-20251001-v1:0",
        validation_alias=AliasChoices("CLAUDE_FAST_MODEL_ID", "BEDROCK_MODEL_ID"),
    )
    bedrock_guardrail_id: str = Field(default="", alias="BEDROCK_GUARDRAIL_ID")
    bedrock_guardrail_version: str = Field(default="1", alias="BEDROCK_GUARDRAIL_VERSION")
    llm_max_cost_usd: float = Field(default=0.25, alias="LLM_MAX_COST_USD")
    llm_input_price_per_1k_usd: float = Field(
        default=0.0001, alias="LLM_INPUT_PRICE_PER_1K_USD"
    )
    llm_output_price_per_1k_usd: float = Field(
        default=0.0005, alias="LLM_OUTPUT_PRICE_PER_1K_USD"
    )

    # Env-level cost cap (NFR4): checked before every L4 call, enforced per UTC day.
    llm_daily_budget_usd: float = Field(default=5.0, alias="LLM_DAILY_BUDGET_USD")
    suggest_daily_limit_per_user: int = Field(default=10, alias="SUGGEST_DAILY_LIMIT_PER_USER")

    # Jev (G2 output guard)
    jev_api_url: str = Field(default="", alias="JEV_API_URL")
    jev_api_key: str = Field(default="", alias="JEV_API_KEY")
    jev_timeout_seconds: float = Field(default=15.0, alias="JEV_TIMEOUT_SECONDS")

    # Feature flags for deterministic fakes in dev/test
    ai_fake: bool = Field(default=False, alias="AI_FAKE")
    llm_fake: bool = Field(default=False, alias="LLM_FAKE")
    guard_fake: bool = Field(default=False, alias="GUARD_FAKE")

    # Observability
    otel_exporter_otlp_endpoint: str = Field(default="", alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    otel_service_name: str = Field(default="cv-service", alias="OTEL_SERVICE_NAME")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Parsing / payload limits
    max_cv_file_bytes: int = Field(default=5 * 1024 * 1024, alias="MAX_CV_FILE_BYTES")
    max_cv_text_chars: int = Field(default=50_000, alias="MAX_CV_TEXT_CHARS")
    max_jd_text_chars: int = Field(default=30_000, alias="MAX_JD_TEXT_CHARS")
    embedding_dimension: int = Field(default=512, alias="EMBEDDING_DIMENSION")
    jwt_expected_issuer: str = Field(default="", alias="JWT_EXPECTED_ISSUER")
    jwt_expected_audience: str = Field(default="", alias="JWT_EXPECTED_AUDIENCE")

    @property
    def bedrock_model_id(self) -> str:
        return self.claude_fast_model_id

    @model_validator(mode="after")
    def _validate_bedrock_region_and_profiles(self) -> Settings:
        if self.aws_region.strip() not in ALLOWED_AWS_REGIONS:
            raise ValueError(
                f"AWS_REGION must be one of {sorted(ALLOWED_AWS_REGIONS)}, "
                f"got {self.aws_region!r}"
            )
        lower = self.claude_fast_model_id.strip().lower()
        if lower.startswith(("us.", "eu.")):
            raise ValueError(
                f"CLAUDE_FAST_MODEL_ID={self.claude_fast_model_id!r} uses a forbidden "
                "cross-region prefix (only jp., au., apac., global., or bare in-region "
                "model IDs are allowed)"
            )
        return self
