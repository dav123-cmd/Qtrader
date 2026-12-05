from celery import shared_task

from .service import process_positions


@shared_task(name="paper_trading.process_positions")
def process_positions_task():
    return process_positions()