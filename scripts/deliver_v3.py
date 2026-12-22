"""English Excel + Word delivery for the v3 pipeline.

Implements references/delivery-and-schema.md: Overview/Prospects/Evidence/Excluded
stable IDs, core columns,
constant-column disclosure, zero/one/many-row behaviour, formula-safe text, styling,
and a visit guide with priority cards, a compact B/C table, building groups, local
verification steps, questions and follow-up space.

This module only renders validated rows. It does not rate, merge or research.
"""
from __future__ import annotations
from collections import Counter
import math
import os
from pathlib import Path
import re

from premise_fields import visible_columns, is_blank, MISSING
import v334_checks as checks

CORE = ['No.', 'Premise ID', 'Company', 'Grade', 'Distance (m)', 'Operating address']

PROSPECT_COLUMNS = [
    'No.', 'Premise ID', 'Company', 'Customer type(s)', 'Grade', 'Score', 'Check status',
    'Grade reasons', 'Visit reason', 'Distance (m)', 'Building group', 'Operating address', 'District',
    'Preferred contact route', 'Phone', 'Business messaging', 'Email', 'Website', 'Public enquiry form',
    'Contact or department', 'Contact source', 'Industry', 'Main business',
    'Other-city/overseas offices or clients', 'Demand signals', 'Scale clue', 'Verification',
    'Lead source', 'Collected on', 'Coordinates', 'Coordinate source',
    'Identity status', 'Evidence',
]

ALL_PROSPECT_COLUMNS = PROSPECT_COLUMNS + ["Visit hold"]
PROSPECT_COLUMNS = ["No.","Premise ID","Company","Customer type(s)","Grade","Score","Check status","Distance (m)","Building group","Operating address","Industry","Scale clue","Demand signals","Visit reason","Preferred contact route","Phone","Email","Business messaging","Website","Visit hold"]
RELOCATED_COLUMNS = [h for h in ALL_PROSPECT_COLUMNS if h not in PROSPECT_COLUMNS and h != "Evidence"]
INTERNAL_COLUMNS = list(dict.fromkeys(ALL_PROSPECT_COLUMNS + ['Source ID', 'Raw distance', 'Target industry', 'Source URL', 'Source provider', 'Source collected on', 'Scale basis', 'Provisional scale clue', 'Public contact verified', '_demand_facts']))

EVIDENCE_COLUMNS = ['Premise ID', 'Company', 'Field', 'Evidence', 'Source', 'Collected on', 'Evidence class']
EXCLUDED_COLUMNS = ['Premise ID', 'Company', 'Reason', 'Effective date', 'Collected on', 'Evidence ID/source']


NAVY = '1F3864'
BAND = 'F2F2F2'
GRADE_COLOURS = {'A': '2E7D32', 'B': 'B26A00', 'C': '546E7A'}
PLACEHOLDER = re.compile(r'^(unknown|not available|not published|not deep-checked|none established|none|n/a|not applicable)$', re.I)
DEEP_FIELDS = ['Industry', 'Website', 'Business messaging', 'Email', 'Contact or department', 'Contact source',
               'Main business', 'Other-city/overseas offices or clients', 'Demand signals', 'Scale clue', 'Verification']


def clean(value):
    """Normalize NaN/blank to the controlled 'Unknown', never to a fake zero/Yes."""
    if value is None:
        return 'Unknown'
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return 'Unknown'
    if isinstance(value, str):
        value = value.strip()
        return value if value else 'Unknown'
    return value


def supported(value):
    return checks.supported(value)


def relocated_evidence(rows):
    return [dict(zip(EVIDENCE_COLUMNS, [r['Premise ID'], r['Company'], h, r.get(h), 'See field-level evidence / initial premise ID', r.get('Collected on'), 'Derived sales detail'])) for r in rows for h in RELOCATED_COLUMNS if supported(r.get(h))]


def priority_rows(rows):
    eligible = [r for r in rows if r.get('Check status') == 'Deep-checked' and not supported(r.get('Visit hold')) and supported(r.get('Visit reason'))]
    return [r for r in eligible if r.get('Grade') == 'A']


def source_text(cell):
    if cell is None:
        return ''
    if isinstance(cell, str):
        return cell
    if isinstance(cell, float) and math.isnan(cell):
        return ''
    return str(cell)


def _set_formula_safe(ws):
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = 's'
                if cell.value[:1] in ('=', '+', '-', '@', '\t', '\r'):
                    cell.quotePrefix = True


def _style_sheet(ws, widths=None, freeze=None, autofilter=False, row_band=True):
    from openpyxl.styles import Font, PatternFill, Alignment
    head_font = Font(bold=True, color='FFFFFF', size=10)
    fill = PatternFill('solid', fgColor=NAVY)
    for cell in ws[1]:
        cell.font, cell.fill = head_font, fill
        cell.alignment = Alignment(wrap_text=True, vertical='center')
    ws.row_dimensions[1].height = 30
    if row_band:
        band = PatternFill('solid', fgColor=BAND)
        for i, row in enumerate(ws.iter_rows(min_row=2), start=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical='top')
                if i % 2 == 0:
                    cell.fill = band
    for col in ws.columns:
        letter = col[0].column_letter
        want = (widths or {}).get(col[0].value, 18)
        ws.column_dimensions[letter].width = want
    import textwrap
    for i, row in enumerate(ws.iter_rows(min_row=2), start=2):
        lines = max((sum(max(1, len(textwrap.wrap(part, width=max(8, int(ws.column_dimensions[cell.column_letter].width * 0.90))))) for part in str(cell.value or "").split("\n")) for cell in row), default=1)
        ws.row_dimensions[i].height = min(409, max(18, 14 * lines + 6))
    if freeze:
        ws.freeze_panes = freeze
    if autofilter and ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def _overview_rows(data):
    hotel = data['hotel']
    rows = data['rows']
    excluded = data.get('excluded') or []
    pending = data.get('pending') or []
    grades = Counter(r.get('Grade') for r in rows)
    provisional = sum(1 for r in rows if str(r.get('Check status', '')).casefold() != 'deep-checked')
    contacts = checks.contact_counts(rows, data.get('results') or [])
    phone, email = contacts['Phone'], contacts['Email']
    industries = Counter(r.get('Industry') for r in rows if supported(r.get('Industry')))
    deep_done = 0
    for r in rows:
        if str(r.get('Check status', '')).casefold() == 'deep-checked':
            deep_done += sum(1 for f in DEEP_FIELDS if supported(r.get(f)))
    lines = [('Run', data.get('run_id', '')), ('Generated', data.get('generated', '')),
             ('Hotel', hotel.get('name', '')), ('Hotel address', hotel.get('address') or 'Not published'),
             ('Jurisdiction', f"{hotel.get('country', '')} - {data.get('profile', {}).get('country_name', '')}"),
             ('Search band', hotel.get('band_label', '0-1 km')),
             ('Hotel point', data.get('location', {}).get('status', 'Pending location')),
             ('Hotel point source', data.get('location', {}).get('source') or 'Not established'),
             ('Hotel point evidence', data.get('location', {}).get('evidence_url') or 'None'),
             ('Recall channel', data.get('recall', {}).get('channel', 'Not provided')),
             ('Recall release', data.get('recall', {}).get('release', 'Not applicable')),
             ('Discovery coverage', data.get('coverage_text') or 'Not recorded; not a census'), ('Formal prospects', len(rows)), ('A / B / C', f"A {grades.get('A', 0)}, B {grades.get('B', 0)}, C {grades.get('C', 0)}"),
             ('Provisional rows', provisional), ('Deep-checked rows', len(rows) - provisional),
             ('Excluded / withheld', len(excluded)), ('Pending location', len(pending)),
             ('Verified phone coverage', f"{phone} of {len(rows)}" if rows else 'Not applicable'),
             ('Verified email coverage', f"{email} of {len(rows)}" if rows else 'Not applicable'),
             ('Deep-field completeness (checked rows)', f"{deep_done} of {(len(rows) - provisional) * len(DEEP_FIELDS)}" if len(rows) > provisional else 'Not applicable'),
             ('Top industries', '; '.join(f'{k} ({v})' for k, v in industries.most_common(8)) or 'Not applicable')]
    if not rows:
        lines += [('Why the list is empty', data.get('empty_reason') or 'No eligible prospect in the requested scope.'),
                  ('Distance filtering', 'Not performed' if data.get('location', {}).get('status') != 'Located' else 'Performed'),
                  ('Grades', 'Not assigned')]
    constants = data.get('constants') or {}
    for field, value in constants.items():
        lines.append((f'Omitted constant - {field}', clean(value)))
    for key, value in (data.get('notes') or {}).items():
        if key != 'Channel attempts':
            lines.append((key, value))
    lines.append(('Actual channel attempts', len(data.get('channel_attempts') or [])))
    if data.get('attribution'):
        lines.append(('Source attribution', data['attribution']))
    lines.extend([('Scope and limits', x) for x in (data.get('limits') or [])])
    return lines


def write_workbook(data, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    rows = data['rows']
    for i, r in enumerate(rows, 1):
        r['No.'] = i
    headers = list(PROSPECT_COLUMNS)
    if rows:
        visible, dropped = visible_columns(headers, rows)
    else:
        visible, dropped = headers, {}
    if not rows:
        visible = headers
    data['constants'] = dropped

    wb = Workbook()
    ws = wb.active
    ws.title = 'Overview'
    ws.append(['Item', 'Value'])
    for item, value in _overview_rows(data):
        ws.append([item, clean(value)])
    _style_sheet(ws, {'Item': 34, 'Value': 95}, freeze='A2')

    ps = wb.create_sheet('Prospects')
    ps.append(visible)
    for r in rows:
        ps.append([int(float(r[h])) if h == 'Distance (m)' and supported(r.get(h)) else clean(r.get(h)) for h in visible])
    _style_sheet(ps, {h: (12 if h in ('No.', 'Grade', 'Score') else {'Company': 36, 'Operating address': 45, 'Website': 42, 'Visit reason': 56, 'Evidence': 75, 'Grade reasons': 52, 'Preferred contact route': 45}.get(h, 26)) for h in visible},
                 freeze='C2' if rows else None, autofilter=bool(rows))
    for row in ps.iter_rows(min_row=2):
        for cell in row:
            if cell.column == 1 + visible.index('Grade') and isinstance(cell.value, str):
                colour = GRADE_COLOURS.get(cell.value)
                if colour:
                    cell.font = Font(bold=True, color=colour)

    ev = wb.create_sheet('Evidence')
    ev.append(EVIDENCE_COLUMNS)
    for item in (data.get('evidence') or []) + relocated_evidence(rows):
        ev.append([clean(item.get(h)) for h in EVIDENCE_COLUMNS])
    _style_sheet(ev, {'Premise ID': 12, 'Company': 26, 'Field': 20, 'Evidence': 70, 'Source': 46,
                      'Collected on': 13, 'Evidence class': 22}, freeze='A2')

    ex = wb.create_sheet('Excluded')
    ex.append(EXCLUDED_COLUMNS)
    for item in data.get('excluded') or []:
        ex.append([clean(item.get(h)) for h in EXCLUDED_COLUMNS])
    _style_sheet(ex, {'Premise ID': 12, 'Company': 26, 'Reason': 52, 'Effective date': 14,
                      'Collected on': 13, 'Evidence ID/source': 40}, freeze='A2')

    for sheet in wb.worksheets:
        _set_formula_safe(sheet)
        sheet.sheet_view.showGridLines = False
        sheet.page_setup.orientation = 'landscape'
        sheet.page_setup.fitToWidth = 0 if sheet.title == 'Prospects' else 1
        if sheet.title == 'Prospects':
            sheet.print_title_rows = '1:1'
            sheet.print_title_cols = 'A:C'
            sheet.page_setup.scale = 80
        sheet.sheet_properties.pageSetUpPr.fitToPage = sheet.title != 'Prospects'
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return {'rows': len(rows), 'visible_columns': len(visible), 'constants': dropped, 'path': str(path)}


# ------------------------------------------------------------------ Word
def add_page_number(paragraph):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    run = paragraph.add_run()
    for instr in ('begin', 'PAGE', 'end'):
        el = OxmlElement('w:fldChar') if instr in ('begin', 'end') else OxmlElement('w:instrText')
        if instr in ('begin', 'end'):
            el.set(qn('w:fldCharType'), instr)
        else:
            el.set(qn('xml:space'), 'preserve')
            el.text = ' PAGE '
        run._r.append(el)
    run.font.size = None


def write_visit_guide(data, path):
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    hotel = data['hotel']
    rows = data['rows']
    pending = data.get('pending') or []
    doc = Document()
    section = doc.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    for side in ('top_margin', 'bottom_margin'):
        setattr(section, side, Cm(2))
    for side in ('left_margin', 'right_margin'):
        setattr(section, side, Cm(2))
    style = doc.styles['Normal']
    style.font.name = 'Calibri'
    style.font.size = Pt(10)
    style.paragraph_format.space_after = Pt(4)
    style.paragraph_format.keep_together = True
    style.element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')

    title = doc.add_paragraph()
    run = title.add_run('Hotel Visit Guide')
    run.bold = True
    run.font.size = Pt(20)
    run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    sub = doc.add_paragraph(f"{hotel.get('name', '')}  |  {hotel.get('band_label', '0-1 km')}  |  {data.get('run_id', '')}")
    sub.runs[0].font.color.rgb = RGBColor(0x54, 0x6E, 0x7A)

    empty = not rows
    if empty or pending:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(8)
        msg = data.get('empty_reason') or 'The hotel point or the formal list is incomplete.'
        if data.get('location', {}).get('status') != 'Located':
            msg = ('The hotel point could not be verified from an official page or an independently matched '
                   'Wikidata statement, so no distance screening or grades were performed. ' + msg)
        r = p.add_run('Delivery note: ' + msg)
        r.italic = True
        if pending:
            p2 = doc.add_paragraph('Pending-location leads (no grade, verify the address and point first):')
            for item in pending:
                doc.add_paragraph(f"{item.get('Company', 'Unknown')} - {item.get('Operating address', 'address not published')}",
                                  style='List Bullet')

    table = doc.add_table(rows=0, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    for label, value in [('Hotel', hotel.get('name', '')), ('Address', hotel.get('address') or 'Not published'),
                         ('Jurisdiction', hotel.get('country', '')), ('Band', hotel.get('band_label', '0-1 km')),
                         ('Point', data.get('location', {}).get('status', 'Pending location')),
                         ('Point source', data.get('location', {}).get('source') or 'Not established')]:
        cells = table.add_row().cells
        cells[0].width, cells[1].width = Cm(3.2), Cm(14.0)
        cells[0].paragraphs[0].add_run(label).bold = True
        cells[1].paragraphs[0].add_run(str(value))

    doc.add_paragraph(data.get('coverage_text') or 'Discovery scope not recorded; not a census.')
    if data.get('limits'):
        doc.add_heading('Scope and limitations', level=2)
        for item in data['limits']: doc.add_paragraph(item, style='List Bullet')

    if rows:
        doc.add_heading('Priority visits', level=1)
        priority = priority_rows(rows)
        if not priority:
            doc.add_paragraph('No A-grade prospect is ready for a priority visit. Verify held A prospects and warm up B prospects before visiting; C prospects need further qualification.')
        for i, r in enumerate(priority, 1):
            p = doc.add_paragraph()
            run = p.add_run(f"{i}. {r.get('Company')}  ({r.get('Grade')}, {r.get('Distance (m)')} m)")
            run.bold = True
            p.paragraph_format.keep_with_next = True
            doc.add_paragraph('Why: ' + str(r.get('Visit reason') or r.get('Grade reasons') or 'None established')).paragraph_format.keep_with_next = True
            doc.add_paragraph('Contact / action: ' + str(r.get('Preferred contact route') or 'Reception / manual verification')).paragraph_format.keep_with_next = True
            details = [f"Address: {r.get('Operating address') or 'Not published'}",
                       f"Phone: {r.get('Phone') or 'Unknown'}", f"Email: {r.get('Email') or 'Unknown'}",
                       f"Website: {r.get('Website') or 'Unknown'}",
                       f"Contact: {r.get('Contact or department') or 'Unknown'}"]
            detail_p = doc.add_paragraph(' | '.join(details))
            if str(r.get('Check status', '')).casefold() != 'deep-checked':
                detail_p.paragraph_format.keep_with_next = True
                doc.add_paragraph('Verify first: this row is provisional.')

        doc.add_heading('Remaining prospects', level=1)
        others = [r for r in rows if r not in priority]
        if others:
            t = doc.add_table(rows=1, cols=6)
            t.style = 'Table Grid'
            t.autofit = False
            widths = [Cm(0.9), Cm(4.5), Cm(1.5), Cm(2.0), Cm(3.7), Cm(4.4)]
            for column, width in zip(t.columns, widths):
                column.width = width
            t.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
            for j, h in enumerate(['No.', 'Company', 'Grade', 'Distance (m)', 'Check status / visit hold', 'Phone / contact route']):
                cell = t.rows[0].cells[j]
                cell.width = widths[j]
                cell.paragraphs[0].add_run(h).bold = True
            for r in others:
                new_row = t.add_row()
                new_row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
                cells = new_row.cells
                for j, value in enumerate([r.get('No.'), r.get('Company'), r.get('Grade'), r.get('Distance (m)'),
                                           str(r.get('Check status')) + (' / ' + str(r.get('Visit hold')) if supported(r.get('Visit hold')) else ''), str(r.get('Phone') or 'Unknown') + ' / ' + str(r.get('Preferred contact route') or 'Verify first')]):
                    cells[j].width = widths[j]
                    cells[j].paragraphs[0].add_run(str(value))
        else:
            doc.add_paragraph('None beyond the priority list.')

        groups = {}
        unknown_buildings = []
        for r in rows:
            building = r.get('Building group') or 'Building not established'
            if building == 'Building not established':
                unknown_buildings.append(r)
            else:
                groups.setdefault(building, []).append(r)
        doc.add_heading('Group by building', level=1)
        for building, items in groups.items():
            heading = doc.add_paragraph(building); heading.runs[0].bold = True; heading.paragraph_format.keep_with_next = True
            for r in items:
                doc.add_paragraph(f"{r.get('Company')} - {r.get('Distance (m)')} m", style='List Bullet')
        if unknown_buildings:
            heading = doc.add_paragraph('Building not established — verify each premise separately (not a shared building)')
            heading.runs[0].bold = True
            heading.paragraph_format.keep_with_next = True
            for r in unknown_buildings:
                doc.add_paragraph(f"{r.get('Company')} - {r.get('Distance (m)')} m ({r.get('Premise ID')})", style='List Bullet')

    doc.add_heading('How to verify before a visit', level=1)
    steps = data.get('verification_steps') or []
    for step in steps:
        doc.add_paragraph(step, style='List Number')
    if not steps:
        doc.add_paragraph('Check the company website and building reception; use a lawful local registry only if helpful and accessible.')

    doc.add_heading('Questions for the meeting', level=1)
    questions = ['How often do inbound visitors or project teams need accommodation, and how many rooms per stay?',
                 'Do you hold meetings, training or events that need guest rooms and a venue?',
                 'Which hotels do you use now, and what payment or booking terms apply?',
                 'What is your seasonality, weekday pattern, booking lead time and usual room type?',
                 'Who decides or recommends the hotel, and how should we follow up?']
    for q in questions:
        doc.add_paragraph('☐  ' + q)

    doc.add_heading('Follow-up notes', level=1)
    for _ in range(8):
        doc.add_paragraph('_' * 92)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run(f"{hotel.get('name', '')} - page ").font.size = Pt(8)
    add_page_number(footer)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return {'path': str(path), 'priority': len(priority_rows(rows))}


def file_names(hotel_name, band_label, day, data=None):
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', hotel_name or 'Hotel')
    safe = re.sub(r'\s+', '_', safe).strip('._') or 'Hotel'
    room = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', (data or {}).get('customer_type', 'Corporate_accounts'))
    room = re.sub(r'\s+', '_', room).strip('._') or 'Corporate_accounts'
    tag = '' if band_label in ('0-1 km', '[0,1] km', '0-1000 m') else '_' + re.sub(r'[^A-Za-z0-9]+', '', band_label)
    base = f"{safe}_Type_{room}{tag}_{day}"
    return f"{base}_Prospects_{day}.xlsx", f"{base}_VisitGuide_{day}.docx"
