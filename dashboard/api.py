import random
from datetime import datetime, timedelta, timezone

from rest_framework.decorators import api_view
from rest_framework.response import Response


@api_view(["GET"])
def sample_chart_data(request):
    """Deterministic SAMPLE data used only to prove the chart pipeline."""
    rng = random.Random(42)
    today = datetime.now(timezone.utc).date()

    # 60-day random walk
    labels, values, price = [], [], 100.0
    for i in range(60):
        day = today - timedelta(days=59 - i)
        price += rng.uniform(-1.5, 1.6)
        labels.append(day.isoformat())
        values.append(round(price, 2))

    # 12 weeks of sample profit/loss
    pnl_labels = [f"W{i}" for i in range(1, 13)]
    pnl_values = [round(rng.uniform(-80, 120), 2) for _ in range(12)]

    return Response({
        "data_type": "sample",
        "disclaimer": "Sample data for layout testing. Not real market data.",
        "price": {"labels": labels, "values": values},
        "pnl": {"labels": pnl_labels, "values": pnl_values},
    })