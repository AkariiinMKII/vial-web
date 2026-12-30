# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout,
    QSlider, QWidget,
)
from editor.basic_editor import BasicEditor
from editor.minimi_protocol import CUSTOM, MiniMiProtocol, supports_akt

PANEL_WIDTH = 740


def note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def caption(text):
    label = QLabel(text)
    font = label.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(max(10, font.pointSizeF() - 1))
    label.setFont(font)
    return label


def indicator_grid(group):
    grid = QGridLayout(group)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(6)
    grid.setColumnMinimumWidth(0, 86)
    for col in range(1, 4):
        grid.setColumnStretch(col, 1)
    return grid


# Let wheel gestures reach the panel even when a field passes under the pointer.
# An open combo popup has its own item view to handle scrolling.
class PanelComboBox(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


class PanelSlider(QSlider):
    def wheelEvent(self, event):
        event.ignore()


class MiniMiPanel(BasicEditor):
    def __init__(self):
        super().__init__()
        self.protocol = MiniMiProtocol()
        self.panel = QScrollArea()
        self.panel.setFrameShape(QFrame.NoFrame)
        self.panel.setWidgetResizable(True)
        self.panel.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.addWidget(self.panel, 1)
        content = QWidget()
        content.setMaximumWidth(PANEL_WIDTH)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        sections = QVBoxLayout(content)
        sections.setSpacing(12)
        self.panel.setWidget(content)

        self.sections = sections

    def section(self, title):
        group = QGroupBox(title)
        self.sections.addWidget(group)
        return group

    def footer(self):
        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 0, 8, 0)
        self.status = note("")
        footer_layout.addWidget(self.status)
        actions = QHBoxLayout()
        footer_layout.addLayout(actions)
        actions.addStretch()
        self.addWidget(footer)
        return actions

    capability = CUSTOM

    def valid(self):
        return supports_akt(self.device, self.capability)

    def request(self, action, payload=b""):
        if not self.valid():
            raise ValueError("This keyboard does not support the requested AKT feature.")
        return self.protocol.request(self.device.keyboard, action, payload)
