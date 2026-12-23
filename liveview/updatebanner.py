"""Aviso flutuante de nova versão (canto superior esquerdo) com botão de atualizar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from .icons import icon


class UpdateBanner(QFrame):
    """Cartão de aviso de atualização exibido no canto superior esquerdo da janela."""

    updateRequested = Signal()
    dismissed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("updateBanner")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#updateBanner {"
            " background: #1f1f23; border: 1px solid #ff7a1a; border-radius: 10px; }"
            " QLabel#updateBannerTitle { color: #efeff1; font-weight: 700; font-size: 13px;"
            " background: transparent; border: none; }"
            " QLabel#updateBannerSub { color: #adadb8; font-size: 11px; background: transparent; border: none; }"
        )
        self.setMaximumWidth(460)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 8, 9)
        lay.setSpacing(10)

        badge = QLabel()
        badge.setPixmap(icon("arrow_down", "#ff7a1a", 20).pixmap(20, 20))
        badge.setStyleSheet("background: transparent; border: none;")
        badge.setFixedSize(20, 20)
        lay.addWidget(badge, 0, Qt.AlignVCenter)

        col = QHBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("Nova versão disponível")
        self.title.setObjectName("updateBannerTitle")
        col.addWidget(self.title)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("updateBannerSub")
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)

        self.update_btn = QPushButton("Atualizar")
        self.update_btn.setObjectName("accentBtn")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.setStyleSheet(
            "QPushButton { background: #ff7a1a; border: none; border-radius: 6px; padding: 5px 12px;"
            " color: #1c0d02; font-weight: 700; }"
            " QPushButton:hover { background: #ff963f; }"
            " QPushButton:disabled { background: #4a2a14; color: #e8c0a0; }"
        )
        self.update_btn.clicked.connect(self.updateRequested.emit)
        lay.addWidget(self.update_btn, 0, Qt.AlignVCenter)

        self.close_btn = QPushButton()
        self.close_btn.setObjectName("iconBtn")
        self.close_btn.setIcon(icon("close", "#adadb8", 16))
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip("Dispensar aviso")
        self.close_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 5px; padding: 0px; }"
            " QPushButton:hover { background: #303038; }"
        )
        self.close_btn.clicked.connect(self.dismissed.emit)
        lay.addWidget(self.close_btn, 0, Qt.AlignVCenter)

        self.hide()

    def show_version(self, version: str) -> None:
        self.title.setText(f"Nova versão disponível: v{version}")
        self.subtitle.setText("")
        self.update_btn.setVisible(True)
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Atualizar")
        self.close_btn.setEnabled(True)
        self.adjustSize()
        self.show()
        self.raise_()

    def set_progress(self, pct: int, message: str = "") -> None:
        self.subtitle.setText(f" {message or f'{pct}%'}")
        self.update_btn.setEnabled(False)
        self.update_btn.setText(f"{max(0, min(100, int(pct)))}%")
        self.close_btn.setEnabled(False)
        self.adjustSize()

    def set_busy(self, text: str) -> None:
        self.subtitle.setText(f" {text}" if text else "")
        self.update_btn.setEnabled(False)
        self.close_btn.setEnabled(False)
        self.adjustSize()

    def set_error(self, message: str) -> None:
        self.subtitle.setText("")
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Tentar novamente")
        self.close_btn.setEnabled(True)
        self.setToolTip(message)
        self.adjustSize()

    def reset_tooltip(self) -> None:
        self.setToolTip("")
