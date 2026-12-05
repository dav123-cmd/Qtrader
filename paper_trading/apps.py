from django.apps import AppConfig


class PaperTradingConfig(AppConfig):
    name = 'paper_trading'



    def ready(self):
        from risk_management.exposure import register_position_provider
        from .service import open_exposures
        register_position_provider(open_exposures)  # the risk engine now sees paper positions