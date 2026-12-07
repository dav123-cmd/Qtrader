from PySide6.QtWidgets import QLabel
from .overview import BasePage


class ChatPage(BasePage):
    def __init__(self, client, runner, handle_error):
        super().__init__(client, runner, handle_error)
        title = QLabel("Chat")
        title.setObjectName("h2")
        self.layout.addWidget(title)
        self.layout.addStretch()
