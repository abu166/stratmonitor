import json
import logging
from datetime import UTC, datetime


class StructuredFormatter(logging.Formatter):
    # Raw messages and tracebacks from Django, SMTP and database libraries may contain credentials.
    fields = ("event", "request_id", "route", "status_code", "duration_ms", "job_id", "kind", "outcome")

    def format(self, record):
        return json.dumps({
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            **{field: getattr(record, field) for field in self.fields if hasattr(record, field)},
        }, ensure_ascii=False)
