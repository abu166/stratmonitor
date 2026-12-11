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
from apps.reports.files import MIME
from apps.core.models import RateLimitBucket
from apps.core.ratelimit import bucket_key
from apps.imports.tests.test_imports import fixture
from apps.reports.models import ReportingPeriod
from unittest.mock import patch
import re
from html import unescape
from django.core.exceptions import ValidationError
from apps.core.enums import Role
department=User.objects.get(email='staff.science@stratmonitor.test').department
dsk_user=User.objects.get(email='dsk@stratmonitor.test')
e=Event.objects.get(pk=9)
for key,c in [('leader',leader),('rector',rector)]:
 r=c.get('/')
 for x in r.context['charts']['directions']:
  rr=c.get(x['url'])
  print('drill',key,x['label'],sum(x['counts'].values()),rr.context['page'].paginator.count)
r=show('leader_pagination',leader.get('/events/?sort=-code&plan_year=2026'))
next_link=[unescape(h) for h in re.findall(r'href="([^"]+)"',r.content.decode()) if 'page=2' in h]
print('page links',next_link)
r=show('head_urgent_period',head.get('/?period=2'))
print("head current period urgent count",len(r.context['urgent']))
r=show('admin_new_user',admin.get(reverse('adminpanel:users_create')))
new=User.objects.filter(email='ux.staff@stratmonitor.test').first()
if not new:
 r=show('admin_created_user',admin.post(reverse('adminpanel:users_create'),{'email':'ux.staff@stratmonitor.test','first_name':'Мария','last_name':'Проверка','role':Role.STAFF,'department':department.pk,'is_active':'on'},follow=True))
 new=User.objects.get(email='ux.staff@stratmonitor.test')
a=e.assignees.filter(responsible_user__isnull=False).first()
link=reverse('plan:responsible',args=[e.pk,a.pk])
r=show('head_reassigned_actual',head.post(link,{'revision':e.revision,'responsible_user':new.pk},follow=True))
a.refresh_from_db()
print('reassigned',a.responsible_user_id==new.pk,'flash',bool(re.search(r'flash success',r.content.decode())))
u=reverse('adminpanel:settings')
r=admin.get(u);f=r.context['form']
payload={k:(f[k].value() if f[k].value() is not None else '') for k in f.fields}
show('admin_settings_invalid',admin.post(u,payload|{'partial_weight':'доля'}))
show('admin_settings_success',admin.post(u,payload|{'partial_weight':'0,6'},follow=True))
aud=admin.get(reverse('adminpanel:audit'),{'action':'login'})
print('audit blank filter',aud.status_code)
def reset_import_throttle():
 RateLimitBucket.objects.filter(pk__in=[bucket_key(name,dsk_user.pk) for name in ('imports','import-mapping-reads')]).delete()
reset_import_throttle()
r=show('dsk_import_bad_file',dsk.post('/imports/',{'file':SimpleUploadedFile('wrong.xlsx',b'INVALID',content_type=MIME['xlsx'])}))
rows=[[f'UX-large-{i}',f'Тест {i}',2,department.short_name,10,'чел.','31.12.2026','','',''] for i in range(201)]
r=show('dsk_import_large_select',dsk.post('/imports/',{'file':fixture('xlsx',rows)},follow=True))
b=ImportBatch.objects.latest('pk')
mu=reverse('import_mapping',args=[b.pk])
r=show('dsk_import_large_map',dsk.get(mu,{'table':1}))
m=r.context['form'].initial | {'plan': e.strategic_plan_id, 'period':2}
r=show('dsk_import_large_mapped',dsk.post(mu+'?table=1',m,follow=True))
r=show('dsk_import_large_wait_preview',dsk.post(reverse('import_generate_preview',args=[b.pk]),{'mapping_key':r.context['preview_form']['mapping_key'].value()},follow=True))
print('queued preview',r.context['pending'])
call_command('run_worker',queue='imports',once=True,stdout=StringIO())
r=show('dsk_import_large_preview',dsk.get(reverse('import_wait',args=[b.pk]),follow=True))
go=next(unescape(h) for h in re.findall(r'href="([^"]+)"',r.content.decode()) if 'page=2' in h)
r2=show('dsk_import_large_preview_page2',dsk.get(reverse('import_preview',args=[b.pk])+go))
print('second page',r2.context['page'].number,'form initial',r2.context['form'].initial)
print('rows planned',r.context['batch'].summary.get('create'),r.context['batch'].summary.get('skip'))
r=show('dsk_import_large_wait_commit',dsk.post(reverse('import_preview',args=[b.pk]),{'preview_key':r.context['form']['preview_key'].value()},follow=True))
print('queued commit',r.context['pending'])
r2=show('dsk_import_throttled_next',dsk.post('/imports/',{'file':fixture('xlsx',rows[:1])}))
print('retry-after',r2.get('Retry-After'))
call_command('run_worker',queue='imports',once=True,stdout=StringIO())
show('dsk_import_large_committed',dsk.get(reverse('import_wait',args=[b.pk]),follow=True))
from apps.exports.models import Export
from apps.core.enums import JobStatus
export=Export.objects.filter(user=dsk_user).latest('pk')
Export.objects.filter(pk=export.pk).update(status=JobStatus.FAILED,error='Не удалось сформировать выгрузку.')
show('dsk_export_failed',dsk.get('/exports/'))
