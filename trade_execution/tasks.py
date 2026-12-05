from celery import shared_task

from . import service


@shared_task
def sync_brokers_task():
    return {str(k): v.get("ok") for k, v in service.sync_all().items()}