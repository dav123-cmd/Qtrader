from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import StrategyVersion
from .service import latest_versions


def _dict(v):
    dev = (v.metrics or {}).get("dev") or {}
    return {"key": v.key, "variant": v.variant, "name": v.name, "status": v.status, "reason": v.reason,
            "dev_trades": v.dev_trades, "holdout_trades": v.holdout_trades,
            "hit_rate": dev.get("hit_rate"), "break_even_hit_rate": dev.get("break_even_hit_rate"),
            "mean_r": dev.get("mean_r"), "t_stat": dev.get("t_stat"), "target_rr": v.target_rr,
            "evaluated_at": v.created_at.isoformat()}


@api_view(["GET"])
def strategies(request):
    return Response({"strategies": [_dict(v) for v in latest_versions()],
                     "attempts": StrategyVersion.objects.count()})