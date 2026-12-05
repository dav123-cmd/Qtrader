from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules


class CentralIntelligenceConfig(AppConfig):
    name = 'central_intelligence'


    def ready(self):
        # Imports <app>.intelligence for every installed app, so each market module registers itself
        autodiscover_modules("intelligence")