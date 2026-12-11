from setup import *
from io import BytesIO, StringIO
from html.parser import HTMLParser
from urllib.parse import urlsplit
import logging
logging.disable(logging.CRITICAL)
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client
from django.test.utils import setup_test_environment
from django.urls import reverse
from apps.accounts.models import User
from apps.core.demo_evidence import sample_pdf
from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.plan.models import Event
from apps.reports.models import EventReport
from openpyxl import Workbook
setup_test_environment()
def login(alias):
 c=Client()
 c.force_login(User.objects.get(email=alias+'@stratmonitor.test'))
 return c
def show(key,r):
 print(key,r.status_code,r.get('Location'), [t.name for t in r.templates if t.name][:2], "redirects",getattr(r,"redirect_chain",None))
 if r.get('Content-Type','').startswith('text/html') and not r.streaming and r.status_code != 302:
  (root/(key+".html")).write_bytes(r.content)
 return r
def evidence(name="UX.pdf"):
 return SimpleUploadedFile(name,sample_pdf(),content_type="application/pdf")
def report_data(e,p,actual=None,comment='Текст UX сохраняется',files=None):
 rpt=EventReport.objects.filter(event=e,reporting_period_id=p).first()
 opts={"revision":rpt.revision if rpt else 0, "executor_comment":comment, ("actual_binary" if e.is_binary else "actual_value"):actual if actual is not None else ('yes' if e.is_binary else '12,5')}
 if files: opts['attachments']=files
 return opts
def card(e,p):
 return reverse('plan:detail',args=[e.pk],query={'period':p})
def post_report(c,key,e,p,action,data,suffix=""):
 return show(key,c.post(reverse("plan:reports:"+action,args=[e.pk,p])+suffix,data,follow=True))
dsk,staff,head,leader,rector,admin=[login(a) for a in ['dsk','staff.science','head.science','leader','rector','admin']]
from apps.reports.models import ReportingPeriod
from django.test import override_settings
from datetime import date
e=Event.objects.get(pk=10)
p=2
r1=staff.get(card(e,p))
d=report_data(e,p,comment='Текст до конфликта')
r2=post_report(staff,'staff_other_tab_save',e,p,'draft',report_data(e,p,comment='Изменение из другой вкладки'))
r=post_report(staff,'staff_stale_save',e,p,'draft',d|{'attachments':[evidence()]})
form=r.context['draft_form']
print('stale values',form['executor_comment'].value(),form['revision'].value(),form.errors.get_json_data())
print('stale file persisted',EventReport.objects.get(event=e,reporting_period_id=p).attachments.filter(original_name='UX.pdf').count())
with override_settings(STRATMONITOR=settings.STRATMONITOR|{'upload_total_mb':1}, DATA_UPLOAD_MAX_MEMORY_SIZE=10240):
 r=post_report(staff,'staff_aggregate_413',e,p,'draft',report_data(e,p,files=[SimpleUploadedFile('large.pdf', b'%PDF-1.4'+b'x'*(1024**2+10240), content_type='application/pdf')]))
r=show('dsk_queue_filtered_empty',dsk.get(reverse('review',query={'period':ReportingPeriod.objects.get(year=2026,half=2).pk,'direction':5})))
print('review total vs empty',r.context['total'],r.context['page'].paginator.count)
