import time

from celery import shared_task
from django.core.cache import cache


@shared_task
def heartbeat_task():
    cache.set("worker_heartbeat", time.time(), 600)
    return True