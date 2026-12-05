from celery import shared_task

from .jobs import run_backtest_job
from .models import BacktestRun


@shared_task(name="backtesting.run_backtest")
def run_backtest_task(run_id):
    run = BacktestRun.objects.filter(pk=run_id).first()
    if run is None:
        return {"run_id": run_id, "status": "missing"}
    run_backtest_job(run)
    return {"run_id": run.id, "status": run.status}