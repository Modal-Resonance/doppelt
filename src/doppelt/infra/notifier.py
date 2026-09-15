from __future__ import annotations

import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass

from doppelt.models.config import ChannelConfig, StdoutChannelConfig, WebhookChannelConfig
from doppelt.models.notifications import Notification


class Notifier(ABC):
    """Delivers notifications through one channel, such as stdout or a webhook."""

    @classmethod
    def for_channel(cls, channel_config: ChannelConfig) -> Notifier:
        """Build the notifier that delivers through the channel described by `channel_config`."""
        match channel_config:
            case StdoutChannelConfig():
                return StdoutNotifier()
            case WebhookChannelConfig(url=url, timeout=timeout):
                return WebhookNotifier(url=url, timeout=timeout)

    @abstractmethod
    def send(self, notification: Notification) -> None:
        """Deliver `notification`.

        Raises:
            Exception: If the notification can't be delivered. The exception type depends on the
                channel.
        """


@dataclass(frozen=True)
class StdoutNotifier(Notifier):
    """Prints notifications to stdout, one line each."""

    def send(self, notification: Notification) -> None:
        """Print `notification` as a single line."""
        print(notification.to_line())


@dataclass(frozen=True)
class WebhookNotifier(Notifier):
    """POSTs notifications as JSON to a webhook.

    Attributes:
        url: The webhook's URL.
        timeout: Seconds to wait for the webhook to respond.
    """

    url: str
    timeout: float

    def send(self, notification: Notification) -> None:
        """POST `notification` as JSON to the webhook.

        Raises:
            urllib.error.URLError: If the webhook can't be reached or responds with a status
                other than 2xx (as `urllib.error.HTTPError`, a subclass of `URLError`).
            TimeoutError: If the webhook doesn't respond within `timeout` seconds.
        """
        request = urllib.request.Request(
            self.url,
            data=notification.to_json().encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout):
            pass  # urlopen raises HTTPError on a non-2xx response, so reaching here means success
