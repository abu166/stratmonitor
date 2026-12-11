from datetime import date, datetime
from pathlib import Path
import os
import sys

root = Path.cwd()
scratch = root / '.codex-out/r4-fid'
sys.path.insert(0, str(root))
sys.argv = [sys.argv[0], "test"]
os.environ.update(
    DJANGO_SETTINGS_MODULE="config.settings", TEST_DB="sqlite", SQLITE_PATH=":memory:",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", DEBUG="True",
)
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import RequestFactory, override_settings
from django.utils import timezone
from openpyxl import load_workbook
from openpyxl.utils.datetime import to_excel
from docx import Document
from zipfile import ZipFile
from collections import Counter

from apps.core.enums import Role, Half, ExecutionStatus, ReportState, TargetType
from apps.core.tests.factories import (make_user, make_department, make_plan, make_direction,
    make_period, make_event, make_report, make_assignee, make_attachment)
from apps.imports.forms import ImportUploadForm, ImportMappingForm
from apps.imports.mapping import ImportMapper
from apps.imports.models import ImportMapping
from apps.imports.readers import batch_reader
from apps.imports.services import upload_batch, save_mapping, build_preview
from apps.imports.commit import ImportCommitter
from apps.exports.data import ExportData
from apps.exports.archive import EvidenceZipBuilder
from apps.exports.excel import ExcelReportBuilder
from apps.exports.word import WordReportBuilder

def get_headers(batch, idx):
    with batch_reader(batch) as (reader, src):
        return reader.table(src, idx, headers_only=True).headers

def upload(name):
    f=ImportUploadForm(files={'file':SimpleUploadedFile(name.name,name.read_bytes(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    if not f.is_valid():
        print('UPLOAD ERROR', f.errors.as_json()); return
    return upload_batch(user, f.cleaned_data['file'])

def probe(batch, idx, plan, period, fix=None, census=False, commit=False):
    try:
        ImportMapping.objects.filter(user=user).delete()
        with batch_reader(batch) as (reader, src):
            headers = reader.table(src, idx, headers_only=True).headers
        mapping = ImportMapper(headers).initial(user)
        print('HEADERS', headers, 'AUTO', mapping)
        if fix:
            mapping = fix(mapping.copy())
            print('MAPPING', mapping)
        print('UNMAPPED', [(i+1,v) for i,v in enumerate(headers) if i not in mapping.values()])
        form = ImportMappingForm(dict(mapping, plan=plan.pk, period=period.pk), headers=headers)
        if not form.is_valid():
            print('MAPPING ERRORS', form.errors.as_json(escape_html=False))
            return
        save_mapping(user, batch, headers, idx, form.cleaned_data, form.mapping)
        batch.refresh_from_db()
        build_preview(user, batch, batch.summary['mapping_key'])
        batch.refresh_from_db()
        rows = list(batch.rows.order_by('row_number'))
        print('RESULT', Counter(str(row.action) for row in rows), 'unknown status rows', batch.summary['unknown_status_rows'])
        for row in rows:
            if census:
                print(row.row_number, row.raw, row.action, row.errors, 'status', row.parsed.get('status'),
                      'type', row.parsed.get('target_type'), 'target', row.parsed.get('target'),
                      'actual', row.parsed.get('actual'), 'deadline', row.parsed.get('deadline'))
            else:
                print(row.row_number, row.raw, row.errors)
        if commit:
            req=RequestFactory().post('/'); req.user=user
            ImportCommitter(req).commit(batch, apply_statuses=True, preview_key=batch.summary['preview_key'])
            print('COMMITTED')
    except ValidationError as e:
        print('VALIDATION ERROR', e.messages)

with override_settings(STORAGE_PRIVATE_ROOT=scratch/'private'):
    call_command('migrate',verbosity=0)
    print('DB:',settings.DATABASES['default']['ENGINE'],settings.DATABASES['default']['NAME'])
    user=make_user(role=Role.DSK)
    dep=make_department(name='Департамент науки',short_name='Деп. науки')
    fin=make_department(name='Финансовый департамент',short_name='Фин. деп.')
    edu=make_department(name='Департамент образования',short_name='Деп. образования')
    official=make_user(role=Role.OFFICIAL,first_name='Айгуль',last_name='Садыкова',position='Проректор по науке')
    plan=make_plan()
    one=make_direction(strategic_plan=plan)
    two=make_direction(strategic_plan=plan,number=2,title='Наука и инновации')
    period=make_period(submission_opens_on=date(2026,9,30),submission_deadline=date(2026,10,10))
    second=make_period(half=Half.SECOND, submission_opens_on=date(2027,1,1),submission_deadline=date(2027,1,15))
    source=root/'docs/reference/Форма_заявки_СтратМонитор.xlsx'
    actual=upload(source)
    wb=load_workbook(source)
    for idx, name in enumerate(wb.sheetnames):
        print('\nORIGINAL SHEET',idx,name)
        probe(actual, idx, plan, period)
    for idx in [3,4]:
        print('\nORIGINAL MANUAL DIAGNOSTIC',idx)
        probe(actual, idx, plan, period,
              (lambda m: m | dict(code=0,title=2,executors=3,deadline=9)) if idx==3
              else (lambda m: m | dict(code=0,title=1,executors=3,comment=6)), census=False)
    real=wb.create_sheet('Тестовый реестр')
    real.merge_cells('A1:J1'); real['A1']='Отчёт об исполнении Стратплана за I период 2026 года'
    real.merge_cells('A2:J2'); real['A2']='Департамент науки'
    real.append(())
    columns=['Код мероприятия','Наименование мероприятия','Номер направления','Исполнители','Целевое значение',
             'Единица измерения','Срок исполнения','Фактическое значение','Статус исполнения','Комментарий исполнителя']
    real.append(columns)
    rows=[
        ['1.2.3','Обновить образовательные программы',1,'Деп. образования',20,'%', '30.09.2026',20,'ИСПОЛНЕНО','Обновлены программы'],
        ['2.3','Увеличить внешнее финансирование НИОКР',2,'Деп. науки; Фин. деп.; Айгуль Садыкова',500_000_000,'тг',datetime(2028,12,31),320_000_000,'ЧАСТИЧНО ИСПОЛНЕНО','2 договора'],
        ['1.2.4','Утвердить политику академической честности',1,'Деп. образования',None,None,'01.09.2026','Нет','В РАБОТЕ','Подготовлен проект'],
        [],
        ['1.2.5','Открыть новые курсы',1,'Деп. образования',5,'ед.',to_excel(datetime(2026,9,30)),0,'НЕ ИСПОЛНЕНО','Запуск отложен'],
        ['1.2.6','Утвердить стандарт',1,'Деп. образования','+','', '30.09.2026','Да','Исполнено','Есть приказ'],
        ['2.4.1','Привлечь финансирование',2,'Проректор по науке','500 млн тг','тг','31.12.2028','320 млн тг','частично исполнено','Договор'],
        ['2.4.2','Запустить лабораторию',2,'Деп. науки',None,None,'2026-09-30','−','−',''],
        ['2.4.3','Подготовить положение',2,'Деп. науки',None,None,'30.09.2026','+','Частично',''],
        ['2.4.4','Подготовить материалы',2,'Деп. науки',None,None,'30.09.2026','Да','Не оценено',''],
        ['2.4.5','Собрать архив',2,'Деп. науки',None,None,datetime(2026,9,30),'Да','+',''],
        ['2.4.6','Доля преподавателей со степенью',2,'Деп. науки',0.45,'%',datetime(2026,9,30),0.35,'Частично исполнено',''],
        ['2.4.7','Доля преподавателей со степенью',2,'Деп. науки',0.45,None,datetime(2026,9,30),0.35,'Частично исполнено',''],
    ]
    for row in rows: real.append(row)
    for r in [16,17]:
        for col in ['E','H']: real[f'{col}{r}'].number_format='0%'
    real['G9'].number_format='General'
    merged=wb.create_sheet('Два ряда заголовков')
    for coord, val in {'A1':'Код мероприятия','B1':'Наименование мероприятия','C1':'Номер направления',
                       'D1':'Исполнители','E1':'Целевой показатель','G1':'Срок исполнения',
                       'H1':'Отчёт исполнителя','E2':columns[4],'F2':columns[5],'H2':columns[7],
                       'I2':columns[8],'J2':columns[9]}.items():
        merged[coord]=val
    for rng in ['A1:A2','B1:B2','C1:C2','D1:D2','E1:F1','G1:G2','H1:J1']: merged.merge_cells(rng)
    merged.append(rows[0]); merged.append([]); merged.append(rows[1])
    mock=wb.create_sheet('Макет PDF с. 13')
    mock.append(['№ п/п','Наименование мероприятия','Ответственный','Срок исполнения',
                 'Ожидаемый результат','Отметка об исполнении','Примечание'])
    mock.append(['2.3','Увеличить внешнее финансирование НИОКР','Деп. науки',
                 '31.12.2028','500 млн тг','Частично исполнено','2 договора'])
    reordered=wb.create_sheet('Переставленные столбцы')
    for values in [columns, rows[0], rows[1]]:
        reordered.append(list(reversed(values)))
    reordered['B2']='Исполнено'
    copy_path=scratch/'reference-with-report-rows.xlsx'; wb.save(copy_path)
    print('\nFILLED COPY UPLOAD')
    sample=upload(copy_path)
    for idx in [8,9,10,11]:
        print('\nFILLED SHEET',idx)
        probe(sample, idx, plan, period, census=True)
        if idx==8:
            print('MANUAL TITLE CONTROL')
            probe(sample, idx, plan, period, lambda m: m | dict(title=1), census=True)
        if idx==10:
            probe(sample, idx, plan, period, lambda m: m | dict(code=0,title=1,executors=2,target=4,status=5), census=True)
        if idx==11:
            probe(sample, idx, plan, period, lambda m: m | dict(title=8), census=True)

    amount=make_event(direction=two,created_by=user,code='2.3',title='Увеличить внешнее финансирование НИОКР',
                      target_type=TargetType.AMOUNT,target_value=500_000_000,unit='тг',target_year=2028,
                      deadline=date(2028,12,31))
    make_assignee(amount,dep); make_assignee(amount,fin); make_assignee(amount,official)
    report=make_report(amount,period,state=ReportState.ACCEPTED,actual_value=320_000_000,
                       status_comment='Подтверждены два договора',executor_comment='Заявка и договоры направлены',
                       execution_status=ExecutionStatus.PARTIAL, deadline_override=date(2026,10,12),
                       submitted_deadline=date(2026,10,12),
                       submitted_at=timezone.make_aware(datetime(2026,10,10,12)),submitted_by=user)
    attachment=make_attachment(report,original_name='Договор.pdf')
    disk_path=settings.STORAGE_PRIVATE_ROOT/attachment.path
    disk_path.parent.mkdir(parents=True,exist_ok=True)
    disk_path.write_bytes(b'%PDF-1.4')
    make_report(amount,second,state=ReportState.DRAFT,actual_value=400_000_000,executor_comment='Следующий период')
    b=make_event(direction=one,created_by=user,code='1.2.4',title='Утвердить внутренний регламент')
    make_assignee(b,edu)
    make_report(b,period,state=ReportState.DRAFT,actual_binary=False,executor_comment='На согласовании')
    e=make_event(direction=one,created_by=user,code='1.2.3',title='Обновить образовательные программы',
                 target_type=TargetType.PERCENT,target_value=30,unit='%',deadline=date(2026,9,30))
    make_assignee(e,edu)
    make_report(e,period,state=ReportState.DRAFT,actual_value=20,executor_comment='Обновлены программы')
    unreported=make_event(direction=one,created_by=user,code='1.2.9',title='Мероприятие без отчёта');make_assignee(unreported,edu)
    def produce(name, end):
        data=ExportData(user,dict(start='2026-01-01',end=end,department=dep.pk if name=='scoped' else None))
        ExcelReportBuilder().build(data,scratch/f'{name}.xlsx')
        WordReportBuilder().build(data,scratch/f'{name}.docx')
    produce('multi-period','2026-12-31')
    produce('single-period','2026-09-30')
    produce('scoped','2026-09-30')
    from io import BytesIO
    archive_path=scratch/'evidence.zip'
    EvidenceZipBuilder().build(ExportData(user,dict(start='2026-01-01',end='2026-09-30')),archive_path)
    with ZipFile(archive_path) as z:
        print('ZIP ENTRIES',z.namelist())
        zbook=load_workbook(BytesIO(z.read('report.xlsx')))
        cell=zbook['Доказательства']['G2']
        print('ZIP PATH CELL',cell.value,'hyperlink',cell.hyperlink)
    print('ORIGINAL workbook upload accepted, batch ID',actual.pk)
    from apps.analytics.queries import DashboardQuery
    scope=ExportData(user,dict(start='2026-01-01',end='2026-09-30')).summary
    dash=DashboardQuery(user,{'period':period}).run()['summary']
    print('KPI PARITY I, same plan/period, date',timezone.localdate(),
          'dashboard total/overdue',dash.assigned,dash.timing.overdue,
          'Excel total/overdue',scope.assigned,scope.timing.overdue)
    for file in ['multi-period','single-period']:
        print('\nROUNDTRIP',file)
        book=load_workbook(scratch/f'{file}.xlsx')
        for sheet in book.worksheets:
            print(sheet.title,sheet.calculate_dimension(),sheet.freeze_panes,sheet.auto_filter.ref)
        sheet=book['Мероприятия']
        print('EXPORTED CELLS',list(sheet.values))
        for row in sheet:
            if row[0].value == '1.2.3': row[5].value=25
        edited=scratch/f'{file}-edited.xlsx';book.save(edited)
        exported=upload(edited)
        print('ACTIVE SHEET DIAGNOSTIC'); probe(exported, 0, plan, period)
        print('EVENTS DEFAULT'); probe(exported, 1, plan, period, census=True)
        print('EVENTS MANUAL DIRECTION AND COMMENT'); probe(exported, 1, plan, period,
              lambda m: m | dict(direction=1,comment=11),census=True)
        if file=='single-period':
            print('CONTROL: OMIT DIRECTION AND COMMENT ON SAME PLAN')
            probe(exported, 1, plan, period, lambda m: {k:v for k,v in m.items() if k not in {'direction','comment'}}, census=True, commit=True)
            e.refresh_from_db()
            amount.refresh_from_db()
            print('DB after commit: numeric fact',e.reports.get(reporting_period=period).actual_value,
                  'executor comment',repr(e.reports.get(reporting_period=period).executor_comment),
                  'event deadline',e.deadline,'amount event deadline',amount.deadline)
    from apps.analytics.queries import DashboardQuery
    from apps.reports.deadlines import DeadlineResolver
    from apps.reports.obligations import outstanding_obligations

    edge=date(2026,10,3)
    dashboard=DashboardQuery(user, {}, today=edge)
    print('OCTOBER CROSSOVER', 'current', DeadlineResolver.current_period(edge),
          'accepting previous', DeadlineResolver.submissions_open(period, edge),
          'dashboard urgent', [(item.code,str(due)) for item,due in dashboard.run()['urgent']],
          'due by 14 days across periods', [(item.event.code,str(item.period),str(item.deadline))
          for item in outstanding_obligations(through=date(2026,10,17),due_range=(edge,date(2026,10,17)))])
    for name in ('single-period','scoped'):
        doc=Document(scratch/f'{name}.docx')
        print('\nWORD',name)
        print('sections',[(s.orientation,s.page_width.mm,s.page_height.mm,s.left_margin.mm,s.right_margin.mm) for s in doc.sections])
        print('paragraphs',[(p.style.name,p.text) for p in doc.paragraphs if p.text.strip()])
        print('styles',[(s.name,s.font.name,s.font.size.pt if s.font.size else None) for s in doc.styles
             if s.name in ('Normal','Title','Heading 1','Heading 2','Heading 3','Light Shading Accent 1')])
        print('tables',[[c.text for c in t.rows[0].cells] for t in doc.tables])
        print('header repeat', [bool(t.rows[0]._tr.xpath('.//w:tblHeader')) for t in doc.tables])
        with ZipFile(scratch/f'{name}.docx') as z:
            from xml.etree import ElementTree as ET
            namespaces={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
                        'a':'http://schemas.openxmlformats.org/drawingml/2006/main'}
            theme=ET.fromstring(z.read('word/theme/theme1.xml'))
            print('theme fonts',[(k, theme.find('.//a:'+k+'/a:latin',namespaces).get('typeface')) for k in ('majorFont','minorFont')])
            styles=ET.fromstring(z.read('word/styles.xml'))
            for key in ('Normal','Title','Heading1','Heading2','Heading3','LightShading-Accent1'):
                el=styles.find(f'./w:style[@w:styleId="{key}"]',namespaces)
                if el is not None:
                    print('FONT XML',key,[(e.tag.split('}')[-1],e.attrib) for e in el.findall('./w:rPr/*',namespaces)])
            print('footer parts',[n for n in z.namelist() if 'footer' in n],
                  'numbered headings',[p.text for p in doc.paragraphs if p._p.xpath('./w:pPr/w:numPr')])
