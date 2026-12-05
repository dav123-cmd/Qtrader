import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


class Channel:
    """Add a channel (for example Telegram) by subclassing this and calling register_channel."""
    name = ""

    def enabled_for(self, user, preferences):
        return True

    def send(self, notification):
        raise NotImplementedError


class EmailChannel(Channel):
    name = "email"

    def enabled_for(self, user, preferences):
        return bool(user.email) and preferences.email_enabled

    def send(self, notification):
        send_mail(subject=f"[QuantumTrader X] {notification.title}",
                  message=notification.body or notification.title,
                  from_email=None, recipient_list=[notification.user.email], fail_silently=False)


REGISTRY = {"email": EmailChannel()}


def register_channel(channel):
    REGISTRY[channel.name] = channel


def dispatch(notification, preferences):
    """Send to the extra channels. A channel failing never loses the in-app notification."""
    for name in getattr(settings, "NOTIFICATIONS", {}).get("EXTRA_CHANNELS", []):
        channel = REGISTRY.get(name)
        if channel is None or not channel.enabled_for(notification.user, preferences):
            continue
        try:
            channel.send(notification)
        except Exception:
            logger.exception("Notification channel %s failed", name)