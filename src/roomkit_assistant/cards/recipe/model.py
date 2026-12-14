"""One instruction per page. No countdown is implied by a duration in a step."""

from pydantic import Field

from roomkit_assistant.cards.schema import Detail, Label, Snapshot


class Recipe(Snapshot):
    kind = "recipe"
    usage = "title, steps (short instructions with ingredient quantities)."
    title: Label
    steps: list[Detail] = Field(min_length=1, max_length=24)


class ManagedRecipe(Recipe):
    """Only the recipe tool can supply a validated position and ingredient list."""

    servings: int | None = Field(ge=1, le=1000)
    ingredients: list[Label] = Field(max_length=24)
    step: int = Field(ge=1, le=24)
    showing_ingredients: bool
