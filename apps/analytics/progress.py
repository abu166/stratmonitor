from decimal import Decimal


class ProgressCalculator:
    @staticmethod
    def ratio(event, report):
        if event.is_binary:
            return Decimal(int(bool(report.actual_binary)))
        if not event.target_value or report.actual_value is None:
            return None
        return min(report.actual_value / event.target_value, Decimal(1))

    @classmethod
    def percent(cls, event, report):
        ratio = cls.ratio(event, report)
        return round(ratio * 100, 1) if ratio is not None else None
