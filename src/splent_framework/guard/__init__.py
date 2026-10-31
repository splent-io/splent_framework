"""What a public form checks before it acts on what was posted.

A form anyone can post (contact, a comment, a job application, a password
reset) is a place for a script to fill an inbox or a table. Each one asked
the same two questions, each with a copy of the same code: may this address
post again now, and does any feature (a captcha) turn the post down. A form
asks both at once::

    contact_guard = form_guard(
        "contact", "splent_feature_contact",
        per_address=5, window_seconds=3600, setting="CONTACT_MAX_PER_HOUR",
    )

    @contact_bp.route("/contact", methods=["POST"])
    def send():
        refused = contact_guard.check()
        if refused:
            ...  # refused.reason, refused.retry_after

- **The budget** (``splent_framework.ratelimit``): ``per_address`` posts per
  ``window_seconds`` from one address, shared by every worker, read from
  ``setting`` in the app's config when it names one. 0 is no budget. A post
  past it is refused ``rate_limited`` with the seconds to wait, before
  anything else runs.
- **The veto**: the form's ``<form>-submitting`` signal, sent with the
  posted fields and the address, the one captcha and any spam filter
  listen to. A listener that answers False refuses the post
  ``not_verified``. The form knows nothing about captchas.

Every post that reaches the veto counts against the budget, refused or not,
so guessing a captcha spends it too.
"""

from __future__ import annotations

from typing import NamedTuple

from flask import current_app, has_app_context, request

from splent_framework.ratelimit import SharedThrottle, client_ip
from splent_framework.signals.registry import get_signal
from splent_framework.signals.signal_utils import define_signal

RATE_LIMITED = "rate_limited"
NOT_VERIFIED = "not_verified"


class Refused(NamedTuple):
    """Why a post was turned down, and when to try again (0: whenever)."""

    reason: str
    retry_after: int = 0


class FormGuard:
    def __init__(
        self,
        form: str,
        provider: str,
        per_address: int = 0,
        window_seconds: int = 3600,
        setting: str | None = None,
    ):
        self.form = form
        self.setting = setting
        self.default = per_address
        # The feature's own, when its signals.py defined it already: defined
        # again, the registry would forget who listens to it.
        name = f"{form}-submitting"
        self.signal = get_signal(name) or define_signal(name, provider)
        self.throttle = SharedThrottle(f"form.{form}", per_address, window_seconds)

    def _budget(self) -> int:
        if self.setting and has_app_context():
            value = current_app.config.get(self.setting, self.default)
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return self.default
        return self.default

    def check(self, posted=None, **extra) -> Refused | None:
        """None when the post may go on; otherwise why it may not.
        ``extra`` goes to the listeners with the fields (a comment's post)."""
        address = client_ip()
        self.throttle.max_attempts = self._budget()
        wait = self.throttle.retry_after(address)
        if wait:
            return Refused(RATE_LIMITED, wait)
        self.throttle.record(address)
        posted = request.form if posted is None else posted
        answers = self.signal.send(None, form=posted, remoteip=address, **extra)
        if any(value is False for _listener, value in answers):
            return Refused(NOT_VERIFIED)
        return None


def form_guard(
    form: str,
    provider: str,
    per_address: int = 0,
    window_seconds: int = 3600,
    setting: str | None = None,
) -> FormGuard:
    """The guard of ``form``, sent by the feature ``provider``."""
    return FormGuard(form, provider, per_address, window_seconds, setting)
