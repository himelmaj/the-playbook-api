from datetime import datetime
from enum import StrEnum

from sqlalchemy import Column, DateTime, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class SortField(StrEnum):
    ID = "id"
    TITLE = "title"
    SUCCESS_RATE = "success_rate"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class PlayStep(SQLModel):
    number: int = Field(ge=1, description="Sequential step number starting at 1.")
    text: str = Field(description="Step instructions from the book.")


class PlayCalloutTable(SQLModel):
    headers: list[str] = Field(description="Column headers of the embedded table.")
    rows: list[list[str]] = Field(description="Rows of the embedded table.")


class PlayCallout(SQLModel):
    type: str = Field(description="Callout type such as NOTE or CAUTION.")
    after_step: int | None = Field(
        default=None,
        description="Step number immediately preceding this callout.",
    )
    text: str = Field(description="Callout text content.")
    table: PlayCalloutTable | None = Field(
        default=None,
        description="Optional structured table embedded inside the callout.",
    )


class PlayExtraSection(SQLModel):
    heading: str = Field(description="Section title such as WHY DOES THIS WORK?.")
    text: str = Field(default="", description="Section prose content.")
    items: list[str] | None = Field(default=None, description="Optional bullet list.")
    visual_description: str | None = Field(
        default=None,
        description="Description of an accompanying diagram or illustration.",
    )


class PlayFootnote(SQLModel):
    marker: str = Field(description="Footnote marker symbol.")
    text: str = Field(description="Footnote text.")


class PlayBase(SQLModel):
    slug: str = Field(
        index=True,
        unique=True,
        max_length=160,
        description="URL-friendly unique play slug.",
    )
    title: str = Field(index=True, max_length=255, description="Play title.")
    category: str | None = Field(
        default=None,
        index=True,
        max_length=120,
        description="Book section/category name.",
    )
    category_subtitle: str | None = Field(
        default=None,
        max_length=120,
        description="Book section subtitle.",
    )
    pages: list[int] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Book page numbers where this play appears.",
    )
    success_rate: float | None = Field(
        default=None,
        index=True,
        ge=0.0,
        le=100.0,
        description=(
            "Normalized numeric success rate percentage (0-100), or null for non-numeric jokes."
        ),
    )
    success_rate_raw: str = Field(
        max_length=160,
        description="Exact success rate string printed in the book.",
    )
    attracts: str = Field(sa_type=Text, description="Target audience listed in the play header.")
    requirements: str = Field(
        sa_type=Text,
        description="Props or prerequisites listed in the play header.",
    )
    prep_time: str = Field(max_length=255, description="Preparation time listed in the play.")
    bummers: list[str] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Drawbacks listed in the play header.",
    )
    steps: list[PlayStep] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Ordered steps to execute the play.",
    )
    callouts: list[PlayCallout] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Optional NOTE, CAUTION, or generator callout boxes.",
    )
    extra_sections: list[PlayExtraSection] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Optional supplementary sections such as WHY DOES THIS WORK?.",
    )
    footnotes: list[PlayFootnote] = Field(
        default_factory=list,
        sa_type=JSONB,
        description="Optional footnotes referenced in the play text.",
    )


class Play(PlayBase, table=True):
    __tablename__ = "plays"
    __table_args__ = (Index("ix_plays_category_success_rate", "category", "success_rate"),)

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
    )
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime(timezone=True),
            server_default=func.now(),
            onupdate=func.now(),
            nullable=False,
        ),
    )


class PlayPublic(PlayBase):
    id: int = Field(description="Numeric play identifier.")


class PaginationMeta(SQLModel):
    page: int = Field(ge=1, description="Current 1-based page number.")
    per_page: int = Field(ge=1, description="Maximum items returned per page.")
    total: int = Field(ge=0, description="Total number of plays matching the query.")
    total_pages: int = Field(ge=0, description="Total number of available pages.")
    has_next: bool = Field(description="Whether a subsequent page exists.")
    has_prev: bool = Field(description="Whether a previous page exists.")


class PaginatedPlays(SQLModel):
    data: list[PlayPublic] = Field(description="Plays on the current page.")
    meta: PaginationMeta = Field(description="Pagination metadata.")


class CategorySummary(SQLModel):
    category: str = Field(description="Category name.")
    category_subtitle: str | None = Field(default=None, description="Category subtitle.")
    play_count: int = Field(ge=0, description="Number of plays in this category.")
    avg_success_rate: float | None = Field(
        default=None,
        description="Average numeric success rate across plays in this category.",
    )


class PlayRankItem(SQLModel):
    id: int = Field(description="Numeric play identifier.")
    slug: str = Field(description="Unique play slug.")
    title: str = Field(description="Play title.")
    category: str | None = Field(default=None, description="Category name.")
    success_rate: float = Field(description="Numeric success rate percentage.")
    success_rate_raw: str = Field(description="Original success rate string.")


class PlaybookStats(SQLModel):
    total_plays: int = Field(ge=0, description="Total number of plays stored.")
    numeric_rate_count: int = Field(ge=0, description="Plays with a numeric success_rate.")
    non_numeric_rate_count: int = Field(ge=0, description="Plays with a non-numeric joke rate.")
    avg_success_rate: float | None = Field(default=None, description="Mean numeric success_rate.")
    min_success_rate: float | None = Field(default=None, description="Lowest numeric success_rate.")
    max_success_rate: float | None = Field(
        default=None,
        description="Highest numeric success_rate.",
    )
    top_plays: list[PlayRankItem] = Field(description="Top 5 plays by highest success_rate.")
    lowest_plays: list[PlayRankItem] = Field(description="Bottom 5 plays by lowest success_rate.")
    categories: list[CategorySummary] = Field(description="Summary grouped by category.")


class HealthResponse(SQLModel):
    status: str = Field(description="Overall service status.")
    version: str = Field(description="Application semantic version.")
    api_version: str = Field(description="Major API contract version.")
    database: str = Field(description="PostgreSQL connectivity status.")
    cache: str = Field(description="Redis cache connectivity status.")


class ErrorResponse(SQLModel):
    detail: str = Field(description="Human-readable error description.")
    status: int = Field(description="HTTP status code.")
    path: str = Field(description="Request path that triggered the error.")
