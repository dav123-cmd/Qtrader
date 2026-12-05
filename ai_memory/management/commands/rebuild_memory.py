from django.core.management.base import BaseCommand

from ai_chatbot.models import Conversation
from ai_memory.services import refresh_summary


class Command(BaseCommand):
    help = "Build memory summaries for all existing conversations."

    def handle(self, *args, **options):
        count = 0
        for conversation in Conversation.objects.all():
            refresh_summary(conversation)
            count += 1
        self.stdout.write(self.style.SUCCESS(f"Rebuilt {count} conversation summaries."))