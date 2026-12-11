"""Read-only service dates derived from the customer's recorded contract."""

from calendar import monthrange
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.core.value_types import clp_amount

CHILE = ZoneInfo("America/Santiago")


def parse_date(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if isinstance(value, str) and len(value) == 10:
            return result.replace(tzinfo=CHILE)
        return (result if result.tzinfo else result.replace(tzinfo=timezone.utc)).astimezone(CHILE)
    except ValueError, TypeError:
        return None


def service_renewal(payment, service, *, now=None):
    if payment.get("projectType") != "website":
        return None
    terms = payment.get("billingTerms") or (payment.get("termsAcceptance") or {}).get("billingTerms") or {}
    subscription = service.get("subscription") or {}
    published = parse_date(service.get("firstPublishedAt"))
    months = terms.get("initialMonths")
    initial_end = None
    if published and isinstance(months, int) and not isinstance(months, bool) and 0 < months <= 120:
        year, month = divmod(published.year * 12 + published.month - 1 + months, 12)
        initial_end = published.replace(
            year=year, month=month + 1, day=min(published.day, monthrange(year, month + 1)[1])
        )
    recorded_due = parse_date(subscription.get("nextRenewalAt"))
    valid_until = parse_date(subscription.get("validUntil")) or recorded_due or initial_end
    next_payment = recorded_due or valid_until
    try:
        amount = clp_amount(subscription.get("renewalAmount", terms.get("renewalAmount")))
    except ValueError, TypeError:
        amount = None
    cancelled = subscription.get("status") == "cancelled"
    today = (now or datetime.now(CHILE)).astimezone(CHILE).date()
    status = (
        "cancelled"
        if cancelled
        else "renewal_due"
        if next_payment and next_payment.date() <= today
        else "active"
        if valid_until
        else "awaiting_publication"
        if not published and service.get("publicationKnown")
        else "unknown"
    )
    return {
        "status": status,
        "startsAt": published.date().isoformat() if published else None,
        "validUntil": valid_until.date().isoformat() if valid_until else None,
        "nextPaymentAt": next_payment.date().isoformat() if next_payment and not cancelled else None,
        "renewalAmount": amount,
        "renewalPeriod": subscription.get("renewalPeriod") or terms.get("renewalPeriod"),
    }


def customer_billing(repository, owner_id, limit, skip):
    page = repository.customer_billing_page(owner_id, limit, skip)
    for payment in page["items"]:
        service = repository.customer_service_dates(payment.get("projectType"), payment.get("projectId"), owner_id)
        payment["serviceRenewal"] = service_renewal(payment, service)
        payment.pop("billingTerms", None)
        payment.pop("termsAcceptance", None)
    return page
