from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from notifications.rules import alert_model_retired
from prediction_engine.dataset import DatasetConfig, build_dataset
from prediction_engine.models import ModelVersion
from prediction_engine.monitoring import check_model


class Command(BaseCommand):
    help = "Check each validated model on data that arrived after its hold-out. Run it after collect_history."

    def handle(self, *args, **options):
        versions = list(ModelVersion.objects.filter(status=ModelVersion.Status.VALIDATED))
        if not versions:
            self.stdout.write("No validated models to monitor.")
            return

        owner = get_user_model().objects.filter(is_superuser=True).order_by("id").first()
        datasets = {}
        for version in versions:
            key = (version.timeframe, version.horizon, version.stop_mult, version.target_rr)
            if key not in datasets:
                config = DatasetConfig(timeframe=key[0], horizon=key[1], stop_mult=key[2], target_rr=key[3])
                datasets[key] = build_dataset(config)[0]
            df = datasets[key]
            if df.empty:
                self.stdout.write(f"#{version.id}: no data available, skipped")
                continue

            check = check_model(version, df)
            version.refresh_from_db()
            auc = "n/a" if check.auc is None else f"{check.auc:.3f}"
            self.stdout.write(f"#{version.id} {version.algorithm}/{version.side}: {check.rows:,} new rows, "
                              f"AUC {auc}, {check.detail} -> {version.status.upper()}")
            if version.status == ModelVersion.Status.RETIRED:
                alert_model_retired(owner, version)  # a bell notification, sent once per model