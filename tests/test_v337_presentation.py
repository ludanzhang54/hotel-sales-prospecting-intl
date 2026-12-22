"""Targeted release-patch checks; synthetic data only."""
import json
import tempfile
import unittest
from pathlib import Path
from docx import Document
from openpyxl import load_workbook
from test_v3_pipeline import row, prospect
import v334_checks as C
import deliver_v3 as D

class PresentationTests(unittest.TestCase):
    def test_scope_word_boundary_and_full_evidence(self):
        cases=['A'*94+' Example Hotel', 'A'*101, 'short scope', 'A'*99+' word']
        for value in cases:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                path=Path(temp)
                (path/'recall_coverage.json').write_text(json.dumps(dict(searched_areas=[value], keywords=['office'], unsearched_areas=['other'], stop_reason='Plan completed.')))
                m={'counts':{'recall_clues':3},'hotel':{'name':'Test Hotel'},'generated':'2026-12-21'}
                text,errors=C.scope_coverage(path,m,[{'phase':'recall','status':'Completed'}])
                self.assertFalse(errors)
                summary=text.split('Searched areas (1): ',1)[1].split('. Keywords:',1)[0]
                if len(value)<=100: self.assertEqual(summary,value)
                else:
                    self.assertIn('(details in Evidence)',summary)
                    prefix=summary.split('…')[0]
                    if '…' in summary: self.assertIn(prefix,value.split())
                evidence=C.scope_evidence(path,m)
                self.assertTrue(any(r['Field']=='Searched areas' and r['Evidence']==value for r in evidence))
                D.write_visit_guide(row(coverage_text=text),path/'out.docx')
                D.write_workbook(row(coverage_text=text),path/'out.xlsx')
                self.assertIn(text,[p.text for p in Document(path/'out.docx').paragraphs])
                self.assertTrue(any(text in r for r in load_workbook(path/'out.xlsx')['Overview'].values))

    def test_unknown_buildings_display_only(self):
        rows=[prospect(i) for i in range(1,6)]
        for r in rows[:2]: r['Building group']='Example UEM'
        for r in rows[2:]: r['Building group']='Building not established'
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            D.write_visit_guide(row(rows=rows),path/'out.docx')
            D.write_workbook(row(rows=rows),path/'out.xlsx')
            paragraphs=[p.text for p in Document(path/'out.docx').paragraphs]
            group=paragraphs[paragraphs.index('Group by building'):paragraphs.index('How to verify before a visit')]
            self.assertEqual(group.count('Example UEM'),1)
            self.assertEqual(sum(s.startswith('Building not established') for s in group),1)
            self.assertTrue(any('not a shared building' in s for s in group))
            for r in rows:
                self.assertEqual(sum(s.startswith(r['Company']+' - ') for s in group),1)
            for r in rows[2:]:
                self.assertTrue(any(r['Premise ID'] in s for s in group))
            wb=load_workbook(path/'out.xlsx')
            self.assertEqual(sum('Building not established' in r for r in wb['Prospects'].values),3)

if __name__=='__main__': unittest.main()
