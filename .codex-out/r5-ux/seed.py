from setup import *
from django.core.management import call_command
from io import StringIO
call_command("migrate", verbosity=0)
call_command("seed_demo", reset=True, stdout=StringIO())
print("Seeded", settings.DATABASES["default"]["NAME"], settings.STORAGE_PRIVATE_ROOT)
