"""The control center and draft profile use the same shortcut picker."""
from PyQt5.QtWidgets import QComboBox

import atom_profile as prefs


def controls(action, changed):
    title = prefs.BINDINGS[action][0]
    mods = QComboBox()
    for group in prefs.MODIFIERS:
        mods.addItem(group.replace("+", " + "), group)
    mods.addItem("Отключено", "Off")
    mods.setAccessibleName(title + " · модификатор")
    combo = QComboBox()
    combo.addItems(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    combo.setAccessibleName(title + " · клавиша")
    for control in (mods, combo):
        control.activated[int].connect(lambda _: changed(action))
    return mods, combo


def display(keys, action, mod, combo):
    value = keys[action]
    group, letter = ("Off", prefs.BINDINGS[action][1]) if value == "Off" else prefs.split_shortcut(value)
    mod.setCurrentIndex(mod.findData(group))
    combo.setCurrentText(letter)
    combo.setEnabled(group != "Off")


def binding(keys, action, modifier, combo):
    mod, letter = modifier.currentData(), combo.currentText()
    if keys[action] == "Off" and mod != "Off":
        # A previously disabled letter can already be in use.
        for candidate in letter + "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            value = prefs.shortcut(mod, candidate)
            if value != "Super+L" and value not in keys.values():
                return value
    return prefs.shortcut(mod, letter)
