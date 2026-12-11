import os
from pathlib import Path
import sys

root=Path.cwd()
sys.path.insert(0,str(root))
sys.argv=['manage.py','test','apps.imports','apps.exports','apps.analytics','apps.notifications']
os.environ.update(DJANGO_SETTINGS_MODULE='config.settings',TEST_DB='sqlite',SQLITE_PATH=':memory:',
                  EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEBUG='True')
from django.conf import settings
from django.core.management import execute_from_command_line
settings.STORAGE_PRIVATE_ROOT=root/'.codex-out/r4-fid/test-private'
execute_from_command_line(sys.argv)
