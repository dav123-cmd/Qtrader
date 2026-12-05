from django.urls import path
from . import api

urlpatterns = [
    path("message/", api.send_message, name="chat-message"),
    path("conversations/", api.conversations, name="chat-conversations"),
    path("conversations/<int:pk>/", api.conversation_detail, name="chat-conversation"),
]