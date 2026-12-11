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
from apps.reports.exchange import COLUMNS
from apps.reports.files import MIME
from apps.core.models import RateLimitBucket
from apps.core.ratelimit import bucket_key
from apps.core.enums import ReportState,ExecutionStatus
user=User.objects.get(email='dsk@stratmonitor.test')
RateLimitBucket.objects.filter(pk__in=[bucket_key(name,user.pk) for name in ('imports','import-mapping-reads')]).delete()
rpt=EventReport.objects.select_related('event','event__direction','reporting_period').get(event_id=9,reporting_period_id=2)
e=rpt.event
book=Workbook()
s=book.active;s.title='Обмен'
s.append(list(map(str,COLUMNS.values())))
s.append([e.strategic_plan_id,e.code,'2026-II',e.direction.number,str(e.get_target_type_display()),str(e.target_value),str(rpt.actual_value),e.unit,e.deadline,rpt.deadline_override,rpt.executor_comment,'Изменение в обмене','ИСПОЛНЕНО'])
out=BytesIO();book.save(out)
r=show('exchange_select',dsk.post('/imports/',{'file':SimpleUploadedFile('Обмен.xlsx',out.getvalue(),content_type=MIME['xlsx'])},follow=True))
b=ImportBatch.objects.latest('pk')
mu=reverse('import_mapping',args=[b.pk]); bu=reverse('import_generate_preview',args=[b.pk])
r=show('exchange_preview',dsk.post(bu,{'mapping_key':b.summary['mapping_key']},follow=True))
print('exchange rows',list(b.rows.values_list('action','errors')))
rpt.status_comment='Другой сотрудник ДСК обновил комментарий.'
rpt.save(update_fields=['status_comment','updated_at'])
pu=reverse('import_preview',args=[b.pk])
r=show('exchange_stale',dsk.post(pu,{'preview_key':r.context['form']['preview_key'].value(),'apply_statuses':'on'}))
print('exchange stale form',r.context['form'].errors.get_json_data())
r=show('exchange_try_mapping',dsk.get(mu))
print('has preview form',r.context.get('preview_form') is not None)
r=show('exchange_force_build',dsk.post(bu,{'mapping_key':b.summary['mapping_key']},follow=True))
