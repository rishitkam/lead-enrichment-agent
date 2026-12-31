"""Schemas: what the LLM must return, and what the pipeline writes out."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    """Base for LLM schemas. Groq strict mode needs closed objects, no defaults."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def plain_punctuation(cls, value: Any) -> Any:
        """Replace the non-breaking hyphens and spaces that gpt-oss tends to emit."""
        if isinstance(value, str):
            return value.replace("\u2011", "-").replace("\u202f", " ").replace("\u00a0", " ").strip()
        return value


class ExtractedPerson(StrictModel):
    name: str = Field(description="Full name exactly as written in the source")
    role: str | None = Field(description="Job title as written, or null")
    relationship: Literal["works_here", "customer_testimonial", "investor", "other"] = Field(
        description="Relation to the company. Someone credited under a quote praising the "
        "product is customer_testimonial, even if no employer is shown"
    )
    linkedin_url: str | None = Field(description="Profile URL present in the source, or null")


class LeadershipExtraction(StrictModel):
    leadership: list[ExtractedPerson]


class CompanyExtraction(StrictModel):
    company_name: str
    company_overview: str = Field(description="Exactly two concise sentences on what they do")
    target_audience: str = Field(description="Who the product is built for (ICP)")
    leadership: list[ExtractedPerson] = Field(
        description="Founders, executives and team members of this company only"
    )
    evidence_quality: float = Field(
        description="0.0 to 1.0: how well the source text supports these answers"
    )


Source = Literal["website", "search"]


class Leader(BaseModel):
    name: str
    role: str | None = None
    linkedin_url: str | None = None
    source: Source = "website"
    linkedin_source: Source | None = None


class Usage(BaseModel):
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    search_calls: int = 0
    estimated_llm_cost_usd: float = 0.0


class LeadRecord(BaseModel):
    domain: str
    status: Literal["success", "partial", "failed"] = "failed"
    company_name: str | None = None
    company_overview: str | None = None
    target_audience: str | None = None
    contact_points: list[str] = Field(default_factory=list)
    leadership: list[Leader] = Field(default_factory=list)
    data_confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    pages_crawled: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
