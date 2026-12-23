"""Benachrichtigungen für den täglichen Ablauf: Push-Benachrichtigung auf alle Geräte, sonst per Mail (ADR 0001).

Kritisches (Einladung, Anmeldecode, Sicherheit des Zugangs, neue Verknüpfung) geht nicht hierüber, sondern immer
direkt per Mail.

Aktionsknöpfe an Push-Benachrichtigungen tragen einen signierten Link. Was eine Aktion tut, melden die Fach-Apps über
``register_action`` an; dieses Modul kennt sie nicht.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.accounts.services import greeting
from portal.club import branding
from portal.club.models import Club, Department
from portal.club.services import mail_sender
from portal.people.models import Person
from portal.people.services import recipients

from .models import Channel, PushNotificationSubscription, SentNotification, VapidKeys

log = logging.getLogger(__name__)

ACTION_SALT = "portal.notifications.action"
ACTION_MAX_AGE = timedelta(days=7)
KEEP_DAYS = 90
PUSH_NOTIFICATION_TTL = 24 * 60 * 60
# Zeitkritisches weckt Android sofort (Urgency „high“); der Rest kommt im nächsten Wartungsfenster des Ruhemodus.
# Bewusst sparsam: Android drosselt Absender, deren dringende Nachrichten oft nicht angesehen werden.
URGENT_KINDS = frozenset({"cancelled", "changed", "promoted", "deadline", "trainer_missing"})


# Schlüsselpaar aus der Datenbank, je Prozess einmal gelesen. Es ändert sich nie (keine Rotation).
_vapid_cache: tuple[str, str] | None = None


def generate_vapid_pair() -> tuple[str, str]:
    """Neues Schlüsselpaar (öffentlich, privat) im Format für Web Push: base64url ohne Auffüllzeichen."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return _b64(public), _b64(private)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def vapid_keys() -> tuple[str, str]:
    """(öffentlicher, privater) Schlüssel: aus den Variablen, wenn beide gesetzt sind, sonst aus der Datenbank; fehlt
    das Paar dort, wird es einmalig erzeugt und gespeichert."""
    global _vapid_cache
    if settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY:
        return settings.VAPID_PUBLIC_KEY, settings.VAPID_PRIVATE_KEY
    if _vapid_cache is not None:
        return _vapid_cache
    row = VapidKeys.objects.filter(pk=1).first()
    if row is None:
        public, private = generate_vapid_pair()
        with transaction.atomic():
            # Gleichzeitige Aufrufe: get_or_create fängt die doppelte Anlage ab, alle lesen dasselbe Paar.
            row, created = VapidKeys.objects.get_or_create(
                pk=1, defaults={"public_key": public, "private_key": private}
            )
        if created:
            log.info("Schlüssel für Push-Benachrichtigungen erzeugt")
            keys = (row.public_key, row.private_key)
            # Erst nach dem Commit merken: Rollt eine äußere Transaktion zurück, gibt es das Paar nicht.
            transaction.on_commit(lambda: _remember(keys))
            return keys
    _remember((row.public_key, row.private_key))
    return row.public_key, row.private_key


def _remember(keys: tuple[str, str]) -> None:
    global _vapid_cache
    _vapid_cache = keys


def reset_vapid_cache() -> None:
    """Für Tests: das gemerkte Paar vergessen."""
    global _vapid_cache
    _vapid_cache = None


def push_notifications_enabled() -> bool:
    public, private = vapid_keys()
    return bool(public and private)


def has_push_notifications(user: User) -> bool:
    return push_notifications_enabled() and user.push_notification_subscriptions.exists()


# Aktionen


@dataclass
class ActionResult:
    """Ergebnis einer Aktion: kurze Rückmeldung als Nachricht; bei ``ok=False`` öffnet sich ``url``."""

    ok: bool
    message: str
    url: str = "/"


ActionHandler = Callable[[User, dict[str, Any]], ActionResult]
_actions: dict[str, ActionHandler] = {}


def register_action(name: str, handler: ActionHandler) -> None:
    _actions[name] = handler


@dataclass
class Action:
    """Knopf an einer Push-Benachrichtigung, z. B. „Anmelden“."""

    name: str
    title: str
    data: dict[str, Any] = field(default_factory=dict)
    # Statt eine Aktion auszuführen, öffnet der Knopf diese Seite (z. B. wenn dort noch etwas auszuwählen ist).
    url: str = ""

    def token(self, user: User) -> str:
        return signing.dumps({"u": user.pk, "a": self.name, "d": self.data}, salt=ACTION_SALT, compress=True)


def run_action(token: str) -> ActionResult:
    """Führt die Aktion eines Knopfs einer Push-Benachrichtigung aus; der Token ersetzt Anmeldung und CSRF-Schutz."""
    try:
        data = signing.loads(token, salt=ACTION_SALT, max_age=ACTION_MAX_AGE)
    except signing.SignatureExpired:
        return ActionResult(False, "Der Knopf ist abgelaufen. Öffne bitte das Portal.")
    except signing.BadSignature:
        return ActionResult(False, "Das hat nicht geklappt. Öffne bitte das Portal.")
    user = User.objects.filter(pk=data.get("u"), is_active=True).first()
    handler = _actions.get(data.get("a", ""))
    if user is None or handler is None:
        return ActionResult(False, "Das hat nicht geklappt. Öffne bitte das Portal.")
    return handler(user, data.get("d") or {})


# Versand


def notify(
    user: User,
    *,
    key: str,
    kind: str,
    title: str,
    body: str,
    url: str,
    actions: Iterable[Action] = (),
    mail_prefix: str = "",
    department: Department | None = None,
) -> bool:
    """Benachrichtigt einmal je ``key``: als Push-Benachrichtigung, wenn ein Gerät sie annimmt, sonst per Mail.

    ``mail_prefix`` (z. B. der Name der Abteilung) steht bei Mails vor dem Titel; mit ``department`` trägt der Kopf
    der Mail das Branding der Abteilung.
    Gibt ``False`` zurück, wenn der Schlüssel schon vergeben war. Verschickt wird nach dem Commit.
    """
    if not user.is_active:
        return False
    try:
        with transaction.atomic():
            record = SentNotification.objects.create(key=key[:200], user=user, kind=kind, title=title[:120])
    except IntegrityError:
        return False
    action_list = list(actions)
    transaction.on_commit(lambda: _deliver(record, body, url, action_list, mail_prefix, department))
    return True


def notify_person(
    person: Person,
    key: str,
    title: str,
    body: str,
    url: str,
    *,
    department: Department | None = None,
    kind: str = "person",
    actions: Iterable[Action] = (),
    exclude: User | None = None,
) -> None:
    """Benachrichtigt eine Person: ihren eigenen Benutzer, sonst die Benutzer ihrer Vertreter.

    Der Schlüssel gilt je Empfänger (``<key>:<benutzer>``). Bei Mails steht der Name von Abteilung bzw. Verein
    (Branding) vor dem Titel, der Kopf der Mail zeigt das Branding der Abteilung. ``exclude`` (z. B. wer selbst
    gehandelt hat) bekommt nichts.
    """
    skipped = getattr(exclude, "pk", None)
    users = [user for user in recipients(person) if user.pk != skipped]
    if not users:
        return
    prefix = branding.effective(department).name
    action_list = list(actions)
    for user in users:
        notify(
            user,
            key=f"{key}:{user.pk}",
            kind=kind,
            title=title,
            body=body,
            url=url,
            mail_prefix=prefix,
            department=department,
            actions=action_list,
        )


def _deliver(
    record: SentNotification,
    body: str,
    url: str,
    actions: list[Action],
    mail_prefix: str = "",
    department: Department | None = None,
) -> None:
    user = record.user
    payload = {
        "title": record.title,
        "body": body,
        "url": url,
        "tag": record.key,
        "actions": [
            {"action": a.name, "title": a.title, "url": a.url}
            if a.url
            else {"action": a.name, "title": a.title, "token": a.token(user)}
            for a in actions
        ],
    }
    urgency = "high" if record.kind in URGENT_KINDS else "normal"
    channel = Channel.PUSH_NOTIFICATION if send_push_notifications(user, payload, urgency) else Channel.MAIL
    if channel == Channel.MAIL:
        send_mail(user, record.title, body, url, prefix=mail_prefix, department=department)
    SentNotification.objects.filter(pk=record.pk).update(channel=channel)


def send_push_notifications(user: User, payload: dict[str, Any], urgency: str = "normal") -> bool:
    """Push-Benachrichtigung an alle Geräte. Wahr, wenn mindestens eines die Nachricht angenommen hat."""
    if not push_notifications_enabled():
        return False
    delivered = False
    for subscription in PushNotificationSubscription.objects.filter(user=user):
        if send_push_notification(subscription, payload, urgency):
            delivered = True
    return delivered


def send_push_notification(
    subscription: PushNotificationSubscription, payload: dict[str, Any], urgency: str = "normal"
) -> bool:
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info=subscription.as_subscription_info(),
            data=json.dumps(payload),
            vapid_private_key=vapid_keys()[1],
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=PUSH_NOTIFICATION_TTL,
            headers={"Urgency": urgency},
            timeout=10,
        )
    except WebPushException as error:
        status = getattr(error.response, "status_code", None)
        if status in (404, 410):
            log.info("Abo %s für Push-Benachrichtigungen ist abgelaufen und wird entfernt", subscription.pk)
            subscription.delete()
        else:
            log.warning("Push-Benachrichtigung an Abo %s fehlgeschlagen: %s", subscription.pk, status or error)
        return False
    except Exception:
        log.exception("Push-Benachrichtigung an Abo %s fehlgeschlagen", subscription.pk)
        return False
    PushNotificationSubscription.objects.filter(pk=subscription.pk).update(last_used_at=timezone.now())
    return True


def send_mail(
    user: User, title: str, body: str, url: str, *, prefix: str = "", department: Department | None = None
) -> None:
    context = {
        "club": Club.load(),
        "department": department,
        "greeting": greeting(user.person),
        "title": title,
        "body": body,
        "url": _absolute(url),
        "base_url": settings.BASE_URL,
    }
    subject = f"{prefix}: {title}" if prefix else title
    message = EmailMultiAlternatives(
        subject=settings.EMAIL_SUBJECT_PREFIX + subject,
        body=render_to_string("notifications/email/notification.txt", context),
        from_email=mail_sender(),
        to=[user.email],
    )
    message.attach_alternative(render_to_string("notifications/email/notification.html", context), "text/html")
    message.send()


def _absolute(url: str) -> str:
    return url if url.startswith("http") else settings.BASE_URL + url


# Geräte


def subscribe(user: User, endpoint: str, p256dh: str, auth: str, device: str) -> PushNotificationSubscription:
    subscription, _ = PushNotificationSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": user, "p256dh": p256dh, "auth": auth, "device": device[:100]}
    )
    return subscription


def unsubscribe(user: User, endpoint: str) -> None:
    PushNotificationSubscription.objects.filter(user=user, endpoint=endpoint).delete()


def send_test(subscription: PushNotificationSubscription) -> bool:
    return send_push_notification(
        subscription,
        {
            "title": "Push-Benachrichtigungen funktionieren",
            "body": f"So sehen Benachrichtigungen von {Club.load().name} aus.",
            "url": reverse("security"),
            "tag": "test",
            "actions": [],
        },
        "high",
    )


def cleanup() -> None:
    """Nächtlich: altes Versandprotokoll löschen."""
    SentNotification.objects.filter(created_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()
