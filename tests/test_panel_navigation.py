"""Close and Escape retrace the steps taken through the conversation sidebar."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from roomkit_assistant.automations import DOWNLOAD, Rule, rules
from roomkit_assistant.conversations import Conversation
from roomkit_assistant.event_sources import Observation
from roomkit_assistant.widgets.main_window import MainWindow


@pytest.fixture
def window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    return window


def test_event_editor_returns_to_same_event_then_same_sidebar(window, qtbot, qapp, tmp_path):
    history = window._history
    drawer = history.drawer
    activity = window._agent_activity
    panel = window._automations
    Rule(DOWNLOAD, folder=str(tmp_path)).save()
    for index in range(20):
        history.store.save(
            Conversation(
                title=f"Report {index}",
                entries=[{"kind": "message", "role": "user", "text": "Hi"}],
            )
        )
    emit = window.event_sources.observed.emit
    emit(Observation(DOWNLOAD, "Download", "first.pdf", ""))
    emit(Observation(DOWNLOAD, "Download", "second.pdf", ""))
    window._header._history.click()
    drawer._search.setText("report")
    drawer._list.setCurrentRow(10)
    qapp.processEvents()
    selected = drawer._list.currentItem().data(Qt.UserRole)
    offset = drawer._list.verticalScrollBar().value()
    assert offset > 0
    drawer._activity.click()
    assert drawer.isHidden() and activity.isVisible()
    activity.inbox.items.setCurrentRow(1)
    activity.inbox.edit.click()
    assert activity.isHidden() and panel.form.isVisible()
    panel.form.pdf.setChecked(True)
    emit(Observation(DOWNLOAD, "Download", "third.pdf", ""))
    history.store.save(
        Conversation(
            title="Report 21", entries=[{"kind": "message", "role": "user", "text": "A result"}]
        )
    )
    QTest.keyClick(panel.form.when, Qt.Key_Escape)
    assert panel.isHidden() and activity.inbox.edit.hasFocus()
    assert not rules()[0].pdf_only
    assert activity.inbox.items.count() == 3
    assert "first.pdf" in activity.inbox.detail.toPlainText()
    assert not window._controls.isEnabled()
    activity.inbox.edit.click()
    panel.form.pdf.setChecked(True)
    panel.save.click()
    assert rules()[0].pdf_only and panel.isHidden()
    assert activity.inbox.edit.hasFocus() and "first.pdf" in activity.inbox.detail.toPlainText()
    activity._close.click()
    qapp.processEvents()
    assert activity.isHidden() and drawer._activity.hasFocus()
    assert drawer._search.text() == "report" and drawer._list.count() == 21
    assert drawer._list.currentItem().data(Qt.UserRole) == selected
    assert drawer._list.verticalScrollBar().value() == offset
    assert not window._controls.isEnabled()
    QTest.keyClick(drawer._activity, Qt.Key_Escape)
    qtbot.waitUntil(drawer.isHidden)
    assert window._header._history.hasFocus() and window._controls.isEnabled()


def test_forms_return_to_their_actual_entry_point(window):
    drawer = window._history.drawer
    activity = window._agent_activity
    panel = window._automations
    window._header._history.click()
    drawer._automations.click()
    panel.add_rule.click()
    panel._close.click()
    assert panel.form is None and panel.add_rule.hasFocus() and drawer.isHidden()
    QTest.keyClick(panel.add_rule, Qt.Key_Escape)
    assert panel.isHidden() and drawer._automations.hasFocus()
    drawer._activity.click()
    activity.new_rule.click()
    assert panel.form.isVisible()
    panel.cancel.click()
    assert panel.isHidden() and activity.new_rule.hasFocus()
    activity.tasks_tab.click()
    activity.new_task.click()
    assert activity.form.isVisible()
    activity.form.instruction.setPlainText("Do not run this")
    QTest.keyClick(activity.form.instruction, Qt.Key_Escape)
    assert activity.form.isHidden() and activity.new_task.hasFocus()
    assert activity.tasks_tab.isChecked() and not activity.table.topLevelItemCount()
    activity._close.click()
    assert drawer.isVisible() and drawer._activity.hasFocus()


def test_draft_exits_navigation_and_direct_activity_has_no_stale_parent(window, qtbot):
    drawer = window._history.drawer
    activity = window._agent_activity
    window.event_sources.observed.emit(Observation(DOWNLOAD, "Download", "report.pdf", ""))
    window._header._history.click()
    drawer._activity.click()
    activity.inbox.ask.click()
    assert drawer.isHidden() and activity.isHidden() and window._controls.isEnabled()
    assert "report.pdf" in window._controls._input.toPlainText()
    activity.open_activity()
    activity._close.click()
    qtbot.waitUntil(activity.isHidden)
    assert drawer.isHidden() and window._controls.isEnabled()
