import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from premise_fields import *
class Fields(unittest.TestCase):
    def test_postal(self):
        for country,value in [('HK','20000'),('MO','123456'),('SG','Tel +65 6123 45678 Unit 3'),('SG','Unit 123456'),('SG','12345')]:
            self.assertIsNone(postal(country,value))
        self.assertEqual(postal('SG','012345'),'012345')
        self.assertEqual(postal('JP','100-0001'),'1000001')
        self.assertEqual(postal('GB','SW1A 1AA'),'SW1A1AA')
        self.assertEqual(postal('AU','2000'),'2000')
    def test_location(self):
        a=Address('HK','Hong Kong','Queens Road Central','1',unit='10001')
        self.assertFalse(address_agreement(a,Address('HK','Hong Kong','Nathan Road','99',unit='10001')))
        self.assertFalse(address_agreement(a,Address('HK','Hong Kong','Queens Road Central','1',unit='10002')))
        self.assertFalse(address_agreement(a,Address('HK','Hong Kong','Queens Road Central','1')))
        self.assertTrue(address_agreement(a,Address('HK','Hong Kong','Queens Road Central','1',unit='10001')))
    def test_empty_single_multi(self):
        headers=['No.','Premise ID','Company','Grade','Distance (m)','Operating address','Score','Check status','Phone','Email']
        self.assertEqual(visible_columns(headers,[dict.fromkeys(headers,'')]),(headers,{}))
        row={'No.':1,'Premise ID':'P000001','Company':'A','Grade':'A','Distance (m)':20,'Operating address':'Test 1','Score':4,'Check status':'Deep-checked','Phone':'123','Email':'Unknown'}
        keep,dropped=visible_columns(headers,[row]);self.assertIn('Phone',keep);self.assertIn('Score',keep);self.assertNotIn('Email',keep);self.assertEqual(dropped,{})
        keep,dropped=visible_columns(headers,[row,{**row,'No.':2,'Premise ID':'P000002','Company':'B','Distance (m)':30}]);self.assertNotIn('Score',keep);self.assertNotIn('Phone',keep);self.assertEqual(dropped['Score'],4);self.assertIn('Grade',keep);self.assertIn('Operating address',keep)
if __name__=='__main__': unittest.main()
