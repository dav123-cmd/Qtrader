import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trade_execution", "0001_initial"),
        ("trading_bots", "0002_botdecisionlog"),
    ]

    operations = [
        migrations.AddField(
            model_name="botrules",
            name="mirror_alpaca",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="botrules",
            name="mirror_connection",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="bot_rules",
                to="trade_execution.brokerconnection",
            ),
        ),
    ]
