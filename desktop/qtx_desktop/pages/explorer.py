from PySide6.QtWidgets import QLabel
from .overview import BasePage


class ExplorerPage(BasePage):
    def __init__(self, client, runner, handle_error, title, path):
        super().__init__(client, runner, handle_error)
        self.title = title
        self.path = path
        header = QLabel(f"{title} ({path})")
        header.setObjectName("h2")
        self.layout.addWidget(header)
        self.layout.addStretch()
