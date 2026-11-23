"""Calendar policy shared by the scheduled credit review and its tests.

Review timestamps are naive UTC, as stored by Odoo. Guatemala is UTC-6
throughout the year: local 12:00 and 23:59 are UTC 18:00 and 05:59.
"""
from datetime import timedelta


REVIEW_UTC_TIMES = ((5, 59), (18, 0))


def invoice_cutoff(today):
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def review_slot(now):
    candidates = [
        now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        + timedelta(days=offset)
        for hour, minute in REVIEW_UTC_TIMES for offset in (-1, 0)
    ]
    return max(value for value in candidates if value <= now)


def next_review(now):
    candidates = [
        now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        + timedelta(days=offset)
        for hour, minute in REVIEW_UTC_TIMES for offset in (0, 1)
    ]
    return min(value for value in candidates if value > now)
