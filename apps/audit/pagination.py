from django.core import signing
from django.db.models import Q
from django.utils.dateparse import parse_datetime

CURSOR_SALT = "audit-pagination"


def audit_page(request, entries, *, id_field="pk", size=25):
    direction = "older"
    cursor = None
    token = request.GET.get("cursor")
    if token:
        try:
            direction, stamp, pk = signing.loads(token, salt=CURSOR_SALT)
            if direction in {"newer", "older"}:
                cursor = parse_datetime(stamp), pk
        except (signing.BadSignature, TypeError, ValueError):
            pass

    newer = direction == "newer" and cursor is not None
    if cursor is not None:
        stamp, pk = cursor
        comparison = "gt" if newer else "lt"
        entries = entries.filter(
            Q(**{f"created_at__{comparison}": stamp})
            | Q(created_at=stamp, **{f"{id_field}__{comparison}": pk}),
            **{f"created_at__{comparison}e": stamp},
        )
    ordering = "" if newer else "-"
    rows = list(entries.order_by(f"{ordering}created_at", f"{ordering}{id_field}")[:size + 1])
    more = len(rows) > size
    rows = rows[:size]
    if newer:
        rows.reverse()

    def link(direction, row):
        query = request.GET.copy()
        query["cursor"] = signing.dumps(
            (direction, row.created_at.isoformat(), getattr(row, id_field)), salt=CURSOR_SALT,
        )
        return f"?{query.urlencode()}"

    return {
        "entries": [row.audit for row in rows] if id_field == "audit_id" else rows,
        "newer_url": link("newer", rows[0]) if rows and (more if newer else cursor is not None) else None,
        "older_url": link("older", rows[-1]) if rows and (cursor is not None if newer else more) else None,
    }
