"""Voice commands and touch share the actual cooking card."""

import json

import pytest

from roomkit_assistant.cards.tools import CardCommand, parse_card
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.recipe_tools import NAME, RecipeTools
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.main_window import MainWindow

pytest.importorskip("roomkit_tools.recipe")

DISH = dict(
    title="Lemon linguine",
    servings=2,
    ingredients=["180 g linguine", "1 lemon", "30 g Parmesan", "1 tbsp olive oil"],
    steps=["Boil the pasta.", "Toss with lemon and cheese.", "Season and serve."],
)


async def cook(engine, action, **args):
    return json.loads(await engine._handle_tool_call(NAME, dict(action=action, **args)))


@pytest.fixture
async def window(qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    win._header.assistant.click()
    engine = win._engine
    try:
        tools = await engine._setup_tools({})
        definitions = {t["name"]: t["parameters"].get("properties", {}) for t in tools.builtin}
        assert NAME in SESSION_TOOLS and NAME in definitions
        assert "recipe" not in definitions["show_card"]["type"]["enum"]
        assert "checklist" not in definitions["show_card"]["type"]["enum"]
        assert all(isinstance(f["type"], str) for f in definitions[NAME].values())
        engine._set_state(EngineState.ACTIVE)
        yield win
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_taps_navigation_ingredients_and_dismissal(window):
    engine = window._engine
    history = []
    engine.tool_started.connect(lambda call: history.append(call.arguments_json))
    engine.tool_finished.connect(lambda result: history.append(result.text))
    first = await cook(engine, "create", **DISH, step=0)
    deck = window.assistant_mode.home.carousel
    card = deck.cards["card:recipe"]
    assert first["step"] == first["page"] == 1 and card.current and not card.back.isEnabled()
    assert first["current_step"] == card.summary()
    card.forward.click()
    assert card.page == 1 and card.data.step == 2
    food = await cook(engine, "ingredients", steps=[], title="", servings=0, step=0)
    assert food["step"] == 2 and food["showing_ingredients"] and food["pages"] == 2
    assert food["ingredients"] == DISH["ingredients"] and food["servings"] == 2
    card.forward.click()
    assert card.summary() == "1 tbsp olive oil" and not card.grab().isNull()
    card.dismiss.click()
    progress = await cook(engine, "status")
    assert progress["display"] == "dismissed" and progress["page"] == 2
    assert "card:recipe" not in deck.cards
    assert (await cook(engine, "show"))["page"] == 2
    assert deck.cards["card:recipe"] is card
    assert (await cook(engine, "resume"))["current_step"] == DISH["steps"][1]
    card.switch.click()
    assert (await cook(engine, "status"))["showing_ingredients"]
    card.switch.click()
    assert card.page == 1
    assert (await cook(engine, "next"))["last_step"]
    assert not card.forward.isEnabled()
    card.activate()
    assert (await cook(engine, "next"))["step"] == 3
    assert (await cook(engine, "previous", **DISH))["step"] == 2
    assert (await cook(engine, "go_to", step=1))["step"] == 1
    assert (await cook(engine, "previous"))["step"] == 1
    assert all(
        item not in str(history) for item in [DISH["title"], *DISH["ingredients"], *DISH["steps"]]
    )


async def test_invalid_commands_and_expiry(window):
    engine = window._engine
    snapshots = window.assistant_mode.snapshots
    missing = await cook(engine, "status", steps=[], title="", step=0)
    assert missing["display"] == "missing" and "create once" in missing["instruction"]
    assert "error" not in missing
    assert (await cook(engine, "next"))["retryable"] is False
    await cook(engine, "create", **DISH)
    await cook(engine, "next")
    assert (await cook(engine, "go_to", step=4))["error"]
    assert (await cook(engine, "create", title="Missing steps"))["error"]
    assert (await cook(engine, "next", unknown="ignored?"))["error"]
    assert "recipe" not in snapshots.control(CardCommand("recipe", "status"))
    with pytest.raises(ValueError):
        parse_card({"type": "recipe", "action": "read"})
    failed = await engine._handle_tool_call("show_card", {"type": "recipe", "data": DISH})
    assert "manage_recipe" in failed
    assert (await cook(engine, "status"))["step"] == 2
    snapshots._deadlines["recipe"] = 0
    assert (await cook(engine, "show"))["retryable"] is False
    assert "card:recipe" not in window.assistant_mode.home.carousel.cards


async def test_voice_only_state_is_bound_to_one_session():
    engine = Engine()
    try:
        await engine._setup_tools({"disabled_tools": '["show_card"]'})
        engine._set_state(EngineState.ACTIVE)
        assert (await cook(engine, "create", **DISH))["display"] == "disabled"
        assert (await cook(engine, "next"))["step"] == 2
        first = engine._services.recipe
        engine._room_id = "separate"
        assert (await cook(engine, "status"))["error"]
        await engine._setup_tools({"disabled_tools": '["show_card"]'})
        assert (await cook(engine, "status"))["error"]
        assert "error" in await first.call(NAME, {"action": "status"})
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


@pytest.mark.parametrize("case", ["off", "joined", "event", "legacy"])
async def test_unavailable_recipe_tool(case, monkeypatch):
    engine = Engine()
    settings = {}
    if case == "off":
        settings["disabled_tools"] = json.dumps([NAME])
    if case == "joined":
        engine._call_apps = [("app", "call")]
    if case == "event":
        engine._event_started = True
    if case == "legacy":
        monkeypatch.setattr(RecipeTools, "create", lambda *_: None)
    try:
        tools = await engine._setup_tools(settings)
        assert NAME not in {t["name"] for t in tools.builtin}
        engine._set_state(EngineState.ACTIVE)
        assert (await cook(engine, "create", **DISH))["error"]
        result = await engine._handle_tool_call(
            "show_card", {"type": "recipe", "data": {"title": "Tea", "steps": ["Steep."]}}
        )
        assert ("error" not in json.loads(result)) == (case == "legacy")
    finally:
        engine._call_apps = []
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()
