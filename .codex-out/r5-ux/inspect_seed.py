from setup import *
from django.test import Client
from django.test.utils import setup_test_environment
from django.urls import reverse
from django.utils import timezone
from apps.accounts.models import User
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import ReportingPeriod, EventReport
from apps.plan.models import Event
setup_test_environment()
print("now",timezone.localtime(), "period",DeadlineResolver.current_period())
for period in ReportingPeriod.objects.all():
 print("period",period.pk,period,period.submission_opens_on,period.submission_deadline)
for alias in ('staff.science','head.science','dsk','leader','rector','admin'):
 c=Client()
 c.force_login(User.objects.get(email=alias+'@stratmonitor.test'))
 res=c.get('/')
 print(alias, res.status_code, "visible",[(e.pk,e.code) for e in Event.objects.visible_to(res.wsgi_request.user)][:12], "dashboard", res.context['summary'])
 if alias in ('staff.science','head.science','rector'):
  res=c.get('/events/tasks/')
  for name, group in res.context['groups']:
   print(name,[(t.event.pk,t.event.code,t.period.pk,t.state,str(t.deadline)) for t in group][:8])
 if alias == 'dsk':
  res=c.get('/review/')
  print([(r.event_id,r.reporting_period_id,r.state) for r in res.context['page']][:8])
