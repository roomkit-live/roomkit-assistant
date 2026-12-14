"""Bounded, plain display data. Only the application supplies buttons and actions."""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _line(value: object) -> object:
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def _optional_line(value: object) -> object:
    # A model may send blank text or null for a field it could have omitted.
    return "" if value is None else _line(value)


_LABEL_LIMIT = 96
_DETAIL_LIMIT = 240
type Label = Annotated[str, Field(min_length=1, max_length=_LABEL_LIMIT), BeforeValidator(_line)]
type Detail = Annotated[str, Field(min_length=1, max_length=_DETAIL_LIMIT), BeforeValidator(_line)]
type OptionalLabel = Annotated[
    str, Field(max_length=_LABEL_LIMIT), BeforeValidator(_optional_line)
]
type OptionalDetail = Annotated[
    str, Field(max_length=_DETAIL_LIMIT), BeforeValidator(_optional_line)
]


class CorrectableCardError(ValueError):
    """A rejected payload that can be repaired without repeating the underlying action."""

    instruction: ClassVar[str]


class Data(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)


class Snapshot(Data):
    """One stable display slot per kind. Never take a carousel key from a model."""

    kind: ClassVar[str]
    usage: ClassVar[str]
    source: OptionalLabel = ""

    @property
    def id(self) -> str:
        return self.kind

    def result(self) -> dict[str, str]:
        return {"id": self.id, "display": "Assistant mode"}


class Row(Data):
    label: Label
    value: OptionalLabel = ""
    detail: OptionalDetail = ""


class Rows(Snapshot):
    title: Label
    items: list[Row] = Field(max_length=18)
