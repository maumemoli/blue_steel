"""Application-level keyboard shortcuts for the Blue Steel editor window.

Maya's own single-key hotkeys (``S``, ``W``, ``E``, ``R``) are only meaningful
while the viewport has focus, and the Qt widgets that make up the Blue Steel
editor either ignore those keys or use them for their own type-ahead search.
This module gives the window a small shortcut registry that is watched from an
installable application event filter, so a key can be claimed while the editor
holds the focus and left alone everywhere else.

The filter is registered by :mod:`blue_steel.ui.editor.mainWindow`, which also
owns the ``eventFilter`` override: Qt's base classes precede the feature mixins
in that class' method resolution order, so the override has to live on
``MainWindow`` itself while the decision logic lives here.

Example:
    >>> from blue_steel.ui.editor import shortcutMixin
    >>> class MainWindow(shortcutMixin.EditorShortcutMixin):
    ...     pass
    >>> win.set_shortcut_handler(Qt.Key_S, win.key_face_ctrl)
    >>> win.install_shortcut_filter()
"""

from __future__ import annotations

from typing import Callable, Dict, Optional

from .mainWindowMixin import MainWindowMixin
from .qt import (
    QApplication,
    QDoubleSpinBox,
    QEvent,
    QLineEdit,
    QSpinBox,
    Qt,
    QWidget,
)

#: Modifiers that turn a registered key into a different shortcut.
BLOCKING_MODIFIERS = Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier | Qt.MetaModifier

#: Widget classes that must keep receiving every printable key themselves.
TEXT_ENTRY_CLASSES = (QLineEdit, QSpinBox, QDoubleSpinBox)

#: Extra Qt class names checked through ``inherits`` so text entry stays safe
#: even when the concrete class is not imported by :mod:`.qt`.
TEXT_ENTRY_CLASS_NAMES = ("QLineEdit", "QTextEdit", "QPlainTextEdit", "QAbstractSpinBox")


class EditorShortcutMixin(MainWindowMixin):
    """Dispatch single-key shortcuts that belong to the Blue Steel window.

    A key is registered with :meth:`set_shortcut_handler` and claimed from an
    application event filter installed by :meth:`install_shortcut_filter`. The
    key is only claimed while the focus is inside this window (docked or
    floating) and is not inside a text-entry widget, so typing into a search
    field, a rename editor or a spin box is unaffected.

    Attributes:
        _shortcut_handlers (Dict[int, Callable[[], None]]): Registered Qt key
            code to callback mapping.
        _shortcut_filter_installed (bool): Whether the application event filter
            is currently installed for this window.
    """

    _shortcut_handlers: Dict[int, Callable[[], None]] = {}
    _shortcut_filter_installed: bool = False

    def _shortcut_handler_map(self) -> Dict[int, Callable[[], None]]:
        """Return this window's own handler map, creating it on first use.

        The dictionary is created in the instance ``__dict__`` instead of
        relying on ``__init__``: Qt's base classes precede the feature mixins
        in the window's method resolution order, so a mixin constructor would
        never run. Keeping the map per instance also stops two windows from
        sharing shortcuts.

        Returns:
            Dict[int, Callable[[], None]]: The instance shortcut registry.
        """
        handlers = self.__dict__.get("_shortcut_handlers")
        if handlers is None:
            handlers = {}
            self.__dict__["_shortcut_handlers"] = handlers
        return handlers

    # ------------------------------------------------------------------
    # Registry / filter lifecycle
    # ------------------------------------------------------------------
    def set_shortcut_handler(self, key: int, handler: Callable[[], None]) -> None:
        """Register or replace the handler for a Qt key code.

        Parameters:
            key (int): The Qt key code to claim, e.g. ``Qt.Key_S``.
            handler (Callable[[], None]): Callback run when the key is pressed
                while the editor holds the focus.

        Returns:
            None
        """
        self._shortcut_handler_map()[int(key)] = handler

    def clear_shortcut_handlers(self) -> None:
        """Forget every registered shortcut handler.

        Returns:
            None
        """
        self._shortcut_handler_map().clear()

    def install_shortcut_filter(self) -> None:
        """Install the application event filter that claims the shortcuts.

        The call is idempotent so it can run from the constructor and again
        whenever the window is shown after a shutdown disposed the filter.

        Returns:
            None
        """
        if getattr(self, "_shortcut_filter_installed", False):
            return
        app = QApplication.instance()
        if app is None:
            return
        app.installEventFilter(self)
        self._shortcut_filter_installed = True

    def dispose_shortcut_filter(self) -> None:
        """Remove the application event filter installed by the mixin.

        Safe to call when the filter is not installed; shutdown paths and the
        ``destroyed`` signal can both reach it.

        Returns:
            None
        """
        if not getattr(self, "_shortcut_filter_installed", False):
            return
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._shortcut_filter_installed = False

    # ------------------------------------------------------------------
    # Event handling
    # ------------------------------------------------------------------
    def _handle_editor_shortcut_event(self, event) -> bool:
        """Claim ``event`` when it is a registered shortcut of this window.

        Only key events are inspected. The shortcut is skipped when modifiers
        are held, when the event is an auto-repeat, when the focus is outside
        the editor window, or when the focus is inside a text-entry widget. A
        registered ``ShortcutOverride`` is accepted without running the handler
        so Maya's own hotkeys and Qt's shortcut map leave the key alone; the
        handler runs once on the following ``KeyPress``.

        Parameters:
            event (QEvent): The event seen by the application event filter.

        Returns:
            bool: ``True`` when the event was consumed, ``False`` to let it
                through to the focus widget and to Maya.
        """
        event_type = event.type()
        if event_type not in (QEvent.KeyPress, QEvent.ShortcutOverride):
            return False
        handler = self._shortcut_handler_map().get(int(event.key()))
        if handler is None:
            return False
        if event.modifiers() & BLOCKING_MODIFIERS:
            return False
        if event.isAutoRepeat():
            return False
        try:
            focus_widget = QApplication.focusWidget()
        except Exception:  # noqa: BLE001 - the C++ application may be shutting down
            return False
        if not self._focus_is_in_editor(focus_widget):
            return False
        if self._is_text_entry_widget(focus_widget):
            return False

        event.accept()
        if event_type == QEvent.ShortcutOverride:
            return True
        try:
            handler()
        except Exception as error:  # noqa: BLE001 - report instead of breaking the app filter
            self._set_status(str(error), error=True)
        return True

    def _focus_is_in_editor(self, widget: Optional[QWidget]) -> bool:
        """Return True when ``widget`` is this window or a descendant of it.

        Docked and floating workspace controls both keep their content inside
        this widget, while Maya's viewport and unrelated top-level windows
        (popup menus, dialogs) are excluded.

        Parameters:
            widget (Optional[QWidget]): The currently focused widget.

        Returns:
            bool: ``True`` when the focus belongs to the editor window.
        """
        if widget is None:
            return False
        if widget is self:
            return True
        try:
            return self.isAncestorOf(widget)
        except Exception:  # noqa: BLE001 - the C++ object may already be gone
            return False

    def _is_text_entry_widget(self, widget: Optional[QWidget]) -> bool:
        """Return True when ``widget`` accepts free text input.

        Editing shortcuts must never be claimed while the user types, so line
        edits (including the internal line edit of an editable combo box), spin
        boxes and multi-line editors are excluded.

        Parameters:
            widget (Optional[QWidget]): The currently focused widget.

        Returns:
            bool: ``True`` when the widget handles printable keys itself.
        """
        if widget is None:
            return False
        if isinstance(widget, TEXT_ENTRY_CLASSES):
            return True
        for class_name in TEXT_ENTRY_CLASS_NAMES:
            try:
                if widget.inherits(class_name):
                    return True
            except Exception:  # noqa: BLE001 - the C++ object may already be gone
                return False
        return False
