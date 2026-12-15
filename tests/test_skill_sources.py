"""A source is a draft until Add or Save. Activation remains a separate choice."""

import asyncio
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from roomkit_assistant import skill_git, skill_manager
from roomkit_assistant.settings import load_setting
from roomkit_assistant.widgets.settings.panel import SettingsPanel


@pytest.fixture
def skills(qtbot):
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.resize(panel.minimumSize())
    panel.show()
    panel.activateWindow()
    panel._navigate("integrations")
    integrations = panel.page("integrations")
    integrations.tabs.bar.setCurrentIndex(2)
    qtbot.waitExposed(panel)
    return integrations.skills


def _folder(root, name):
    path = root / name
    path.mkdir()
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Instructions.\n---\nSummarize a document.\n"
    )
    return path


def test_add_from_browse_returns_to_skills_and_keeps_activation_explicit(
    skills, qapp, monkeypatch, tmp_path
):
    panel = skills.window()
    tab = skills._my_skills_tab
    skills.sources_link.click()
    skills.sources.empty.button.click()
    editor = skills.editor
    assert qapp.activeModalWidget() is editor
    assert editor.save.text() == "Add source"
    path = _folder(tmp_path, "notes")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(path))
    editor.browse.click()
    assert editor.name.placeholderText() == "notes"
    assert json.loads(skills.get_sources_json()) == []
    QTest.keyClick(editor.save, Qt.Key_Return)
    qapp.processEvents()
    assert panel.isVisible() and skills.editor is None and skills.views.currentIndex() == 0
    assert tab._feedback.isVisible() and "notes" in tab._feedback.text()
    [card] = tab._cards
    assert card.name == "notes" and not card.checkbox.isChecked()
    assert not json.loads(skills.get_enabled_json())
    assert json.loads(skills.get_sources_json())[0]["path"] == str(path.resolve())
    card.checkbox.click()
    panel._done_button.click()
    assert json.loads(load_setting("enabled_skills")) == ["notes"]
    assert json.loads(load_setting("skill_sources"))[0]["label"] == "notes"


def test_invalid_and_duplicate_folders_stay_in_editor_and_cancel_discards_draft(skills, tmp_path):
    tab = skills._my_skills_tab
    tab.empty.button.click()
    editor = skills.editor
    editor.name.setText("Incomplete")
    for path in ("", str(tmp_path / "missing")):
        editor.path.setText(path)
        editor.save.click()
        assert editor.isVisible() and editor.feedback.isVisible()
        assert not skills._sources
    editor.cancel.click()
    assert not skills.sources.rows and skills.editor is None
    tab.empty.button.click()
    skills.editor.path.setText(str(tmp_path))
    skills.editor.save.click()
    assert "No skills found" in tab._feedback.text() and tab.refresh_button.isVisible()
    _folder(tmp_path, "notes")
    tab.refresh_button.click()
    assert len(tab._cards) == 1
    tab.add_source.click()
    skills.editor.path.setText(str(tmp_path) + "/.")
    skills.editor.save.click()
    assert "already" in skills.editor.feedback.text()
    QTest.keyClick(skills.editor, Qt.Key_Escape)
    assert skills.editor is None and skills.window().isVisible()
    assert len(skills.sources.rows) == 1


def test_new_skills_are_visible_despite_prior_filters_and_edits_keep_source_indices(
    skills, tmp_path
):
    tab = skills._my_skills_tab
    for name in ("first", "second"):
        skills._add_source()
        skills.editor.path.setText(str(_folder(tmp_path, name)))
        skills.editor.save.click()
        assert tab._cards[0].name == name and not tab._cards[0].isHidden()
        assert not tab.search.text() and tab.availability.currentIndex() == 0
        tab.search.setText("unknown")
        tab.availability.setCurrentIndex(1)
    skills.sources_link.click()
    catalog = skills.sources
    catalog.search.setText("second")
    assert catalog.rows[0].isHidden() and not catalog.rows[1].isHidden()
    for cancel in (True, False):
        QTest.keyClick(catalog.rows[1].manage, Qt.Key_Space)
        assert skills.editor.name.text() == "second"
        assert skills.editor.save.text() == "Save changes"
        skills.editor.name.setText("Revised")
        if cancel:
            skills.editor.cancel.click()
            assert catalog.rows[1].title.text() == "second"
        else:
            skills.editor.save.click()
            assert catalog.rows[1].title.text() == "Revised"
    catalog.rows[1].remove_button.click()
    assert len(catalog.rows) == 1 and catalog.rows[0].title.text() == "first"


def _git_editor(skills, name):
    skills._add_source()
    editor = skills.editor
    editor.kind.setCurrentIndex(editor.kind.findData("git"))
    editor.url.setText(f"https://example.org/repo/{name}.git")
    assert editor.save.text() == "Download and add"
    return editor


async def test_git_add_requires_success_and_update_refreshes_the_installed_source(
    skills, monkeypatch, tmp_path
):
    monkeypatch.setattr(skill_manager, "get_repos_dir", lambda: tmp_path)
    editor = _git_editor(skills, "notes")

    async def fail(_):
        raise RuntimeError("Unavailable")

    async def run(button):
        before = asyncio.all_tasks()
        button.click()
        await asyncio.gather(*(asyncio.all_tasks() - before))

    monkeypatch.setattr(skill_git, "clone_repo", fail)
    await run(editor.save)
    assert editor.save.isEnabled() and "Unavailable" in editor.feedback.text()
    assert not skills._sources

    async def clone(url):
        return _folder(tmp_path, skill_manager.repo_dir_name(url))

    monkeypatch.setattr(skill_git, "clone_repo", clone)
    await run(editor.save)
    assert skills.editor is None and len(skills.sources.rows) == 1
    assert skills._my_skills_tab._cards[0].name == "repo--notes"
    skills.sources_link.click()
    skills.sources.rows[0].manage.click()

    async def pull(path):
        assert path == tmp_path / "repo--notes"
        return True

    monkeypatch.setattr(skill_git, "pull_repo", pull)
    editor = skills.editor
    assert editor.update_button.isVisible()
    await run(editor.update_button)
    assert "updated" in editor.feedback.text()
    editor.save.click()
    assert len(skills.sources.rows) == 1


async def test_git_completion_cannot_commit_a_cancelled_source_or_change_another_draft(
    skills, monkeypatch, tmp_path
):
    gate = asyncio.Event()
    monkeypatch.setattr(skill_manager, "get_repos_dir", lambda: tmp_path)

    async def clone(url):
        await gate.wait()
        return _folder(tmp_path, skill_manager.repo_dir_name(url))

    monkeypatch.setattr(skill_git, "clone_repo", clone)
    first = _git_editor(skills, "first")
    before = asyncio.all_tasks()
    first.save.click()
    tasks = asyncio.all_tasks() - before
    assert tasks and not first.save.isEnabled()
    first.cancel.click()
    second = _git_editor(skills, "second")
    gate.set()
    await asyncio.gather(*tasks)
    assert not skills._sources
    assert second.feedback.text() == "" and second.save.isEnabled()
    assert second.url.text().endswith("second.git")


def test_success_is_visible_when_a_long_skills_list_was_scrolled(skills, tmp_path, qtbot):
    panel = skills.window()
    tab = skills._my_skills_tab
    collection = tmp_path / "collection"
    collection.mkdir()
    for i in range(12):
        _folder(collection, f"entry-{i}")
    skills._add_source()
    skills.editor.path.setText(str(collection))
    skills.editor.save.click()
    scroll = panel._scrolls["integrations"]
    bar = scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 1000)
    bar.setValue(bar.maximum())
    tab.add_source.click()
    skills.editor.path.setText(str(_folder(tmp_path, "notes")))
    skills.editor.save.click()
    viewport = scroll.viewport()
    qtbot.waitUntil(
        lambda: viewport.rect().contains(
            tab._feedback.mapTo(viewport, tab._feedback.rect().topLeft())
        )
    )
    assert "notes" in tab._feedback.text()
