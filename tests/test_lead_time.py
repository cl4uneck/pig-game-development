import copy
import json
import re
import unittest
from pathlib import Path
from tools.lead_time import report


class LeadTimeTests(unittest.TestCase):
    def setUp(self):
        text = Path('docs/qa/m1b-lead-time-fixture.md').read_text(encoding='utf-8')
        self.data = json.loads(re.search(r'```json\s*\n(.*?)\n```', text, re.S).group(1))

    def test_independent_fixture(self):
        result = report(self.data)
        fields = ('work_minutes', 'checks_total_minutes', 'review_minutes', 'merge_minutes', 'main_minutes', 'lead_minutes')
        self.assertEqual([[row[f] for f in fields] for row in result['prs']],
                         [[30,20,40,10,10,90],[60,50,60,20,10,270],[30,30,30,10,None,None],[30,30,30,0,None,None]])
        self.assertEqual((result['accepted'], result['incomplete'], result['lead_median_minutes']), (2,2,180))
        self.assertEqual((result['interventions'], result['intervention_clicks'], result['false_ready_percent'], result['escaped_defects_percent'], result['cycle_median_seconds']), (2,4,25,25,25))
        self.assertFalse(result['signals']['false_ready_gt_25_percent'])
        self.assertEqual(result['prs'][1]['contract_to_push_minutes'], 60)

    def test_exact_sha_and_unknown(self):
        self.data['prs'][0]['main_runs'][0]['sha'] = '0' * 40
        result = report(self.data)
        self.assertIsNone(result['prs'][0]['lead_minutes'])
        del self.data['interventions']
        self.assertIsNone(report(self.data)['interventions'])

    def test_week_boundary_and_duplicate(self):
        self.data['interventions'].append({'id':'outside', 'at':self.data['week'][1]})
        self.assertEqual(report(self.data)['interventions'], 2)
        self.data['defects'].append(copy.deepcopy(self.data['defects'][0]))
        with self.assertRaises(ValueError): report(self.data)


if __name__ == '__main__': unittest.main()
