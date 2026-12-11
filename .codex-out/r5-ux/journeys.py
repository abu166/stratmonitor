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
e=Event.objects.get(pk=9); p=2
show('staff_tasks',staff.get('/events/tasks/'))
r=show('staff_card_initial',staff.get(card(e,p)))
print('target',e.target_type)
if e.is_binary: bad='invalid'
else: bad='три'
r=post_report(staff,'staff_bad_actual',e,p,'submit',report_data(e,p,bad,files=[evidence()]))
print('invalid report errors',r.context['draft_form'].errors.get_json_data(), 'attachments',EventReport.objects.filter(event=e,reporting_period_id=p,attachments__isnull=False).count())
r=post_report(staff,'staff_bad_file',e,p,'draft',report_data(e,p,files=[evidence(), SimpleUploadedFile("broken.pdf",b"bad")]))
print('invalid file errors',r.context['draft_form'].errors.get_json_data())
r=post_report(staff,'staff_saved',e,p,'draft',report_data(e,p,files=[evidence()]))
rpt=EventReport.objects.get(event=e,reporting_period_id=p)
print('saved',rpt.state,list(rpt.attachments.values_list('original_name',flat=True)))
post_report(staff,'staff_sent',e,p,'submit',report_data(e,p))
department = staff.session['_auth_user_id']
department = User.objects.get(pk=department).department_id
rv=reverse('review',query={'period':p,'department':department})
r=show('dsk_queue',dsk.get(rv))
from html import unescape
import re
u=next(unescape(u) for u in re.findall(r'href="([^"]+)"',r.content.decode()) if u.startswith(f'/events/{e.pk}/?'))
r=show('dsk_card',dsk.get(u))
post_report(dsk,'dsk_return_invalid',e,p,'return',{'return-revision':r.context['report'].revision,'return-comment':''},'?from='+rv.replace('&','%26'))
post_report(dsk,'dsk_returned',e,p,'return',{'return-revision':r.context['report'].revision,'return-comment':'Добавьте второй файл.'},'?from='+rv.replace('&','%26'))
show('staff_returned',staff.get(card(e,p)))
post_report(staff,'staff_resent',e,p,'submit',report_data(e,p,files=[evidence("UX2.pdf")]))
rpt.refresh_from_db()
post_report(dsk,'dsk_status_invalid',e,p,'status',{'status-revision':rpt.revision,'status-status':'partial'})
post_report(dsk,'dsk_status_no_selection',e,p,'status',{'status-revision':rpt.revision})
post_report(dsk,'dsk_status_done',e,p,'status',{'status-revision':rpt.revision,'status-status':'partial','status-comment':'Нужен остаток.'})
rpt.refresh_from_db()
post_report(dsk,'dsk_extended',e,p,'deadline',{'revision':rpt.revision,'deadline':'2027-01-15'})
show('head_home',head.get('/'))
r=show('head_overdue',head.get(reverse('plan:index',query={'period':1,'overdue':'on','department':department})))
print('overdue scoped count',r.context['page'].paginator.count)
a=e.assignees.filter(responsible_user__isnull=False).first()
u=reverse('plan:responsible',args=[e.pk,a.pk])
r=show('head_assign',head.get(u))
post={'revision':e.revision,'responsible_user':a.responsible_user_id}
show('head_assigned',head.post(u,post,follow=True))
for key,c in [('leader',leader),('rector',rector)]:
 r=show(key+'_home',c.get('/'))
 print(key+' summary',r.context['summary'].assigned,'chart dirs',[(x['label'],sum(x['counts'].values()),x['url']) for x in r.context['charts']['directions']])
 d=next(x for x in r.context['charts']['directions'] if sum(x['counts'].values())>1)
 s=show(key+'_drill',c.get(d['url']))
 print(key+' drill',d['label'],sum(d['counts'].values()),s.context['page'].paginator.count)
show('dsk_export_empty',dsk.get('/exports/'))
r=show('dsk_export_init',dsk.get('/exports/'))
post={'token':r.context['form']['token'].value(),'format':'xlsx','start':'2026-01-01','end':'2026-12-31'}
show('dsk_export_bad',dsk.post('/exports/',post|{'end':'2025-12-31'}))
show('dsk_export_queued',dsk.post('/exports/',post,follow=True))
call_command('run_worker',queue='exports',once=True,stdout=StringIO())
r=show('dsk_export_ready',dsk.get('/exports/'))
export=Export.objects.filter(user__email='dsk@stratmonitor.test').latest('pk')
print('export state',export.status, export.error)
r=show('dsk_export_download',dsk.get(reverse('export_download',args=[export.pk])))
if r.streaming:
 print('bytes',sum(map(len,r.streaming_content)))
 r.close()
show('dsk_import_empty',dsk.get('/imports/'))
book=Workbook()
sheet=book.active
sheet.append(['Код','Наименование','Направление','Исполнители','Срок'])
sheet.append(['UX.1','Тестовая задача UX',2,'Наука','2026-12-31'])
sheet.append(['UX.2','Тестовая задача UX 2',99,'Неизвестный','не дата'])
out=BytesIO();book.save(out)
r=show('dsk_import_select',dsk.post('/imports/',{'file':SimpleUploadedFile('UX.xlsx',out.getvalue())},follow=True))
b=ImportBatch.objects.latest('pk')
mu=reverse('import_mapping',args=[b.pk])
r=show('dsk_import_map',dsk.get(mu,{'table':0}))
print('headers mapping form',list(r.context['form'].fields),r.context['form'].initial)
plan=e.strategic_plan_id
m={'plan':plan,'period':p,'code':0,'title':1,'direction':2,'executors':3,'deadline':4}
r=show('dsk_import_mapped',dsk.post(mu+'?table=0',m,follow=True))
r=show('dsk_import_preview',dsk.post(reverse('import_generate_preview',args=[b.pk]),{'mapping_key':r.context['preview_form']['mapping_key'].value()},follow=True))
print('import rows',list(b.rows.values_list('action','errors')))
r=show('dsk_import_result',dsk.post(reverse('import_preview',args=[b.pk]),{'preview_key':r.context['form']['preview_key'].value()},follow=True))
show('dsk_import_repeat',dsk.post('/imports/',{'file':SimpleUploadedFile('UX.xlsx',out.getvalue())},follow=True))
r=show('admin_users',admin.get(reverse('adminpanel:users')))
user=User.objects.get(email='staff.science@stratmonitor.test')
r=show('admin_user',admin.get(reverse('adminpanel:users_edit',args=[user.pk])))
f=r.context['form']; payload={k:(getattr(f[k].value(),'pk',f[k].value()) or '') for k in f.fields};payload['last_name']=''
show('admin_user_invalid',admin.post(reverse('adminpanel:users_edit',args=[user.pk]),payload))
show('admin_user_conflict',admin.post(reverse('adminpanel:users_edit',args=[user.pk]),payload|{'last_name':user.last_name,'department':''}))
show('admin_user_saved',admin.post(reverse('adminpanel:users_edit',args=[user.pk]),payload|{'last_name':user.last_name,'position':'UX'} ,follow=True))
show('admin_periods',admin.get(reverse('adminpanel:periods')))
r=show('admin_period_confirm',admin.get(reverse('adminpanel:confirm_close_period',args=[1])))
r=show('admin_period_closed',admin.post(reverse('adminpanel:close_period',args=[1]),{'revision':r.context['form']['revision'].value()},follow=True))
r=show('admin_settings',admin.get(reverse('adminpanel:settings')))
f=r.context['form']; payload={k:(f[k].value() or '') for k in f.fields}
show('admin_settings_saved',admin.post(reverse('adminpanel:settings'),payload|{'partial_weight':'0,6'},follow=True))
