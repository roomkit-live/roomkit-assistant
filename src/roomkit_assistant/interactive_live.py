"""Adapt the native UI tool contract to Gemini Live function declarations."""

from __future__ import annotations

from roomkit_assistant.view_assets import image_catalogue

QUESTION_HINT = (
    "For one choice question send question, options (strings), submit_label in the user's "
    "language and optionally asset. The app builds the complete form. Omit components. "
    "For other layouts send components instead. "
)


def live_parameters(schema: dict) -> dict:
    """Gemini Live drops $ref and keeps only one anyOf branch. Describe all
    component kinds in one object, leaving validation to the native session.
    """
    definitions = schema["$defs"]
    fields: dict[str, dict] = {}
    kinds: dict[str, str] = {}
    row_limits: dict[str, int] = {}
    for variant in definitions["UiComponent"]["anyOf"]:
        properties = variant["properties"]
        kind = properties["kind"]["const"]
        keys = []
        for key, spec in properties.items():
            if key == "kind":
                continue
            if key != "id":
                keys.append(key if key in variant["required"] else f"{key}?")
            if key == "items":
                row_limits[kind] = spec["maxItems"]
            fields[key] = spec
        kinds[kind] = f"{kind}({', '.join(keys)})"

    fields["kind"] = {
        "type": "string",
        "enum": list(kinds),
        "description": "Only include id, kind and the listed fields (? optional). "
        + ", ".join(kinds.values()),
    }
    # Both kinds use UiFact rows with different limits. Inline their icons and
    # the tabs too, since the provider drops references at every nesting level.
    fact = definitions["UiFact"]
    icons = [icon["const"] for icon in definitions["UiIcon"]["anyOf"]]
    fields["items"] = {
        **fields["items"],
        "description": "Up to " + " or ".join(f"{n} {kind}" for kind, n in row_limits.items()),
        "maxItems": max(row_limits.values()),
        "items": {
            **fact,
            "properties": {**fact["properties"], "icon": {"type": "string", "enum": icons}},
        },
    }
    fields["tabs"] = {**fields["tabs"], "items": definitions["UiTab"]}
    photos = image_catalogue()
    if photos:
        fields["asset"] = {**fields["asset"], "enum": list(photos)}
    component = {"type": "object", "properties": fields, "required": ["kind", "id"]}
    components = {**schema["properties"]["components"], "items": component}
    # Live cannot express the two mutually exclusive argument shapes. Keep
    # revision mandatory on update and let the adapter distinguish the forms.
    properties = {
        "question": {"type": "string", "description": "One short question, up to 128 bytes."},
        "options": fields["options"],
        "submit_label": {"type": "string", "description": "Localized action, e.g. Next."},
    }
    if photos:
        properties["asset"] = fields["asset"]
    return {
        "type": "object",
        "properties": {**properties, **schema["properties"], "components": components},
        "required": [key for key in schema["required"] if key != "components"],
    }


def live_arguments(name: str, arguments: dict) -> dict:
    """Supply the mechanical parts of a single-question page before Rust validation."""
    from roomkit_tools import InvalidInputError

    if name not in ("show_ui", "update_ui") or "question" not in arguments:
        return arguments
    args = arguments.copy()
    if "components" in args and args.pop("components") != []:
        raise InvalidInputError("Use question and options alone or components alone.")
    if name == "update_ui":
        if args.get("replace", True) is not True:
            raise InvalidInputError("A question replaces the view. Set replace=true.")
        args["replace"] = True
    # Separate bindings even when consecutive questions use the same options.
    revision = args.get("revision", 0)
    if type(revision) is not int or not 0 <= revision < 2**64:
        raise InvalidInputError("Use the current integer revision.")
    field = f"answer_{revision}"
    nodes: list[dict] = []
    asset = args.pop("asset", None)
    if isinstance(asset, str) and (caption := image_catalogue().get(asset)):
        nodes.append({"kind": "image", "id": "cover", "asset": asset, "description": caption})
    nodes.append(
        {
            "kind": "choice_picker",
            "id": field,
            "label": args.pop("question"),
            "options": args.pop("options", []),
        }
    )
    nodes.append(
        {
            "kind": "button",
            "id": "next",
            "label": args.pop("submit_label", "Next"),
            "fields": [field],
        }
    )
    return {**args, "components": nodes}
