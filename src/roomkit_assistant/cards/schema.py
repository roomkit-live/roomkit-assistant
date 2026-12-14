"""Bounded, plain display data. Only the application supplies buttons and actions."""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _line(value: object) -> object:
    if isinstance(value, str):
        return " ".join(value.split())
    return value


type Label = Annotated[str, Field(min_length=1, max_length=96), BeforeValidator(_line)]
type Detail = Annotated[str, Field(min_length=1, max_length=240), BeforeValidator(_line)]


class Data(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)


class Snapshot(Data):
    """One stable display slot per kind. Never take a carousel key from a model."""

    kind: ClassVar[str]
    usage: ClassVar[str]
    source: Label = ""

    @property
    def id(self) -> str:
        return self.kind

    def result(self) -> dict[str, str]:
        return {"id": self.id, "display": "Assistant mode"}


class Row(Data):
    label: Label
    value: Label = ""
    detail: Detail = ""


class Rows(Snapshot):
    title: Label
    items: list[Row] = Field(max_length=18)
