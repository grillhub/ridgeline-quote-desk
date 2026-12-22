"""Validated data structures. Output models match the required JSON layout."""

from datetime import date
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MatchMethod = Literal["ridgeline_part_number", "cross_reference", "description", "llm"]
Quantity = Optional[Union[int, float]]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Product(Strict):
    """Catalogue row. Prices are deliberately not loaded: this system never handles them."""
    part_number: str = Field(pattern=r"^RL\d{6}$")
    description: str = Field(min_length=1)
    category: str
    unit: str
    status: Literal["active", "discontinued"]
    replaced_by: Optional[str] = None


class CrossReference(Strict):
    competitor: str
    competitor_part_number: str = Field(min_length=1)
    ridgeline_part_number: str
    notes: str = ""
    last_verified: Optional[date] = None


class Customer(Strict):
    customer_id: str
    name: str


class RawLine(Strict):
    """One requested item as extracted, before matching."""
    as_written: str = Field(min_length=1)
    text: str = ""                      # description with quantity and part number removed
    part_number: Optional[str] = None
    quantity: Quantity = None
    unit: Optional[str] = None
    remark: str = ""                    # notes column or bracketed comment
    flags: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RawRfq(Strict):
    rfq_id: str
    identity_text: str = ""             # text that may name the customer
    sender_domain: Optional[str] = None
    rfq_date: Optional[date] = None
    lines: list[RawLine] = Field(default_factory=list)
    non_item_rows: list[str] = Field(default_factory=list)


class DraftLine(Strict):
    line: int = Field(ge=1)
    as_written: str = Field(min_length=1)
    quantity: Quantity = None
    unit: Optional[str] = None
    ridgeline_part_number: Optional[str] = Field(default=None, pattern=r"^RL\d{6}$")
    match_method: Optional[MatchMethod] = None
    confidence: float = Field(ge=0, le=1)
    needs_review: bool
    flags: list[str] = Field(default_factory=list)
    note: Optional[str] = None

    @field_validator("quantity")
    @classmethod
    def positive(cls, v):
        if v is not None and v <= 0:
            raise ValueError("quantity must be positive")
        return v

    @model_validator(mode="after")
    def consistent(self):
        if (self.ridgeline_part_number is None) != (self.match_method is None):
            raise ValueError("part number and match method must be set together")
        if self.ridgeline_part_number is None and not self.needs_review:
            raise ValueError("an unmatched line must be reviewed")
        return self


class DraftRfq(Strict):
    rfq_id: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    lines: list[DraftLine] = Field(min_length=1)
    non_item_rows: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def numbered(self):
        if [x.line for x in self.lines] != list(range(1, len(self.lines) + 1)):
            raise ValueError("lines must be numbered 1, 2, 3...")
        return self
