from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import TimestampedModel


class ImportantContact(TimestampedModel):
    title = models.CharField(_("Название"), max_length=255)
    phone = models.CharField(_("Телефон"), max_length=40)
    note = models.TextField(_("Примечание"), blank=True)
    sort = models.IntegerField(_("Порядок"), default=0)

    class Meta:
        db_table = "important_contacts"
        ordering = ("sort", "title", "pk")

    def __str__(self):
        return self.title
