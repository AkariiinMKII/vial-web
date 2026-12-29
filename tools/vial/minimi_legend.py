# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor


def draw_legend(painter, key, rect, text):
    """Reserve a second line inside the key face without changing its hit area."""
    output = getattr(key, "output_label", None)
    if not output:
        painter.drawText(rect, Qt.AlignCenter, text)
        return

    painter.save()
    height = round(rect.height() * (0.5 if key.masked else 0.39))
    original = rect.adjusted(0, 0, 0, -height)
    badge = key.mask_rect.adjusted(1, key.mask_rect.height() - height, -1, -1)
    font = painter.font()
    if "\n" in text:
        font.setPixelSize(max(1, round(original.height() * 0.39)))
        painter.setFont(font)
    painter.drawText(original, Qt.AlignCenter, text)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#087458"))
    painter.drawRoundedRect(badge, 3, 3)
    font.setBold(True)
    font.setPixelSize(max(1, round(badge.height() * 0.74)))
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(output)
    if width > badge.width() - 2:
        font.setPixelSize(max(1, int(font.pixelSize() * (badge.width() - 2) / width)))
        painter.setFont(font)
    painter.setPen(Qt.white)
    painter.drawText(badge, Qt.AlignCenter, output)
    painter.restore()
