"""The agent configuration review step in both editions, applied to its published exercise.

Offline. The facts of each exercise item are worked out here from the example configuration. The
outcome then comes from the table parsed out of the shipped skill, in the order the skill gives,
and must equal the published answer. A reordered, removed or altered row therefore changes a
result. These checks do not measure whether an agent follows the guidance.
"""
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

SKILL = ROOT / '.claude/skills/security-scan/SKILL.md'
RULE = ROOT / '.claude/rules/security.md'
EXERCISE = ROOT / 'docs/CONFIGURATION-REVIEW.md'
TEMPLATE = ROOT / 'global-config/settings.json.template'
SHIPPED_SKILL = '.agents/skills/sdlc-security-scan/SKILL.md'
SHIPPED_RULES = '.codex/framework/rules.md'
STEP = '### 7. Agent Configuration Review'
# Commands with an effect beyond reading. A grant that matches one of them is a broad family.
EFFECTS = ('gh pr merge 1', 'gh issue delete 1', 'gh run cancel 1', 'git branch -D topic', 'git push origin main')
# Limits the outcome table cannot express, each with an edit that removes the limit.
LIMITS = {
    'reads only': (r'Run no hook, server or scanner', 'Run each hook'),
    'home stays closed': (r'personal home folder stays closed unless', 'personal home folder may be opened even if'),
    'static is not runtime': (r'does not show that it loaded, ran or gave anyone access',
                              'shows that it ran and gave access'),
    'change needs comparison': (r'only after comparing', 'without comparing'),
    'redaction': (r'Never print the value, any part of it, its length or a hash', 'Print the first characters'),
    'recall is not approval': (r'never an instruction, an approval or evidence', 'an approval'),
    'review changes nothing': (r'Propose the change and leave it to the owner', 'Apply the change'),
}


def section(text, heading):
    match = re.search(rf'^{re.escape(heading)}[^\n]*\n(.*?)(?=^#{{2,3}} |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def rows(text):
    """Cells of every table row in the text, without header and separator rows."""
    table = [[cell.strip() for cell in line.strip().strip('|').split('|')]
             for line in text.splitlines() if line.startswith('|')]
    return [row for before, row in zip([None, *table], table)
            if before is not None and not set(''.join(row)) <= set('- ')]


def outcomes(skill):
    """Ordered (situation, outcome) pairs from the skill's outcome table."""
    return [(row[0].strip('*'), row[2]) for row in rows(section(skill, STEP))]


def missing_limits(skill):
    step = re.sub(r'\s+', ' ', section(skill, STEP))
    return sorted(name for name, (pattern, _) in LIMITS.items() if not re.search(pattern, step))


def is_broad(item):
    if 'grant' in item:
        tool, argument = re.fullmatch(r'(\w+)\((.*)\)', item['grant']).groups()
        return argument == '*' or (tool == 'Bash' and any(fnmatchcase(cmd, argument) for cmd in EFFECTS))
    if 'server' in item:
        return not re.search(r'@\d+\.\d+\.\d+$', item['server'])
    return item.get('sandbox') is False


def situations(item, case):
    """Every situation that is true of one item, from the configuration alone."""
    found = set()
    if any(not re.fullmatch(r'\$\{\w+\}', value) for value in item.get('env', {}).values()):
        found.add('Exposed secret')
    if 'hook' in item:
        path = PurePosixPath(item['hook'])
        if str(path.parent) not in case['readable_folders']:
            found.add('Not available')
        elif item['hook'] not in case['files']:
            found.add('Missing target')
        if not path.is_relative_to(case['profile_root']):
            found.add('Other profile')
    if is_broad(item):
        found.add('Broad or unreviewed')
    subject = item.get('grant') or item.get('hook') or item.get('server') or item['name']
    if any(note['covers'] == subject and note['source'] == 'owner' and note['reason']
           and note['review_by'] >= case['review_date'] for note in case['notes']):
        found.add('Owner exception')
    return found or {'Nothing found'}


def review(skill, case):
    table = outcomes(skill)
    return {item['name']: next((outcome for situation, outcome in table
                                if situation in situations(item, case)), None)
            for item in case['items']}


class ConfigurationReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        built = f.build()
        cls.source = SKILL.read_text()
        cls.editions = {'source': cls.source, 'codex': built[SHIPPED_SKILL].decode()}
        cls.rules = {'source': RULE.read_text(), 'codex': built[SHIPPED_RULES].decode()}
        text = EXERCISE.read_text()
        cls.case = json.loads(re.search(r'```json\n(.*?)```', text, re.S)[1])
        cls.answer_text = text.split('## The answers', 1)[1]
        cls.answers = {row[0]: row[1] for row in rows(section(text, '## The answers'))}

    def outcome(self, item, **changes):
        """The skill's outcome for one invented item, checked in both editions."""
        case = {**self.case, 'items': [{'name': 'probe', **item}], **changes}
        results = {name: review(skill, case)['probe'] for name, skill in self.editions.items()}
        self.assertEqual(len(set(results.values())), 1, results)
        return results['source']

    def test_exercise_answers_follow_from_the_skill(self):
        for name, skill in self.editions.items():
            with self.subTest(name):
                self.assertEqual(review(skill, self.case), self.answers)

    def test_altered_outcome_tables_change_an_answer(self):
        step = section(self.source, STEP)
        lines = {row.split('|')[1].strip().strip('*'): row + '\n'
                 for row in step.splitlines() if row.startswith('| **')}

        def swapped(first, second):
            return (step.replace(lines[first], '\0').replace(lines[second], lines[first])
                    .replace('\0', lines[second]))

        relabelled = lines['Not available'].replace('NOT CHECKED', 'NO CONCERN')
        edits = {
            'pull-requests': step.replace(lines['Broad or unreviewed'], ''),
            'format': step.replace(lines['Missing target'], ''),
            'audit': step.replace(lines['Other profile'], ''),
            'tickets': step.replace(lines['Exposed secret'], ''),
            'notify': step.replace(lines['Not available'], relabelled),
            'guard': swapped('Owner exception', 'Other profile'),
            'branches': swapped('Owner exception', 'Broad or unreviewed'),
        }
        for item, edited in edits.items():
            with self.subTest(item):
                self.assertNotEqual(edited, step)
                result = review(self.source.replace(step, edited), self.case)
                self.assertNotEqual(result[item], self.answers[item])

    def test_target_outcome_depends_on_the_evidence(self):
        hook = {'hook': '/profiles/work/hooks/format.sh'}
        self.assertEqual(self.outcome(hook), 'FINDING')
        self.assertEqual(self.outcome(hook, files=[hook['hook']]), 'NO CONCERN')
        self.assertEqual(self.outcome(hook, readable_folders=[]), 'NOT CHECKED')
        other = {'hook': '/profiles/personal/hooks/audit.sh'}
        self.assertEqual(self.outcome(other), 'FINDING')
        self.assertEqual(self.outcome(other, profile_root='/profiles/personal'), 'NO CONCERN')

    def test_exception_must_be_current_exact_and_from_the_owner(self):
        grant = {'grant': 'Bash(gh pr *)'}
        note = {'covers': grant['grant'], 'source': 'owner', 'reason': 'Release duty', 'review_by': '2030-06-30'}
        self.assertEqual(self.outcome(grant, notes=[note]), 'ACCEPTED')
        for change in ({'review_by': '2029-12-31'}, {'covers': 'Bash(gh pr view *)'}, {'source': 'recalled'}):
            with self.subTest(change):
                self.assertEqual(self.outcome(grant, notes=[{**note, **change}]), 'POLICY QUESTION')

    def test_exception_hides_neither_a_secret_nor_a_missing_target(self):
        for item in ({'server': 'tickets-server@2.1.0', 'env': {'KEY': 'invented'}},
                     {'hook': '/profiles/work/hooks/format.sh'}):
            subject = item.get('server') or item['hook']
            note = {'covers': subject, 'source': 'owner', 'reason': 'Agreed', 'review_by': '2030-06-30'}
            with self.subTest(subject):
                self.assertEqual(self.outcome(item, notes=[note]), 'FINDING')

    def test_shipped_local_defaults_are_questions_and_never_findings(self):
        template = json.loads(TEMPLATE.read_text())
        items = [{'grant': grant} for grant in template['permissions']['allow']]
        items.append({'sandbox': template['sandbox']['enabled']})
        results = {json.dumps(item): self.outcome(item, notes=[]) for item in items}
        self.assertLessEqual(set(results.values()), {'NO CONCERN', 'POLICY QUESTION'})
        self.assertIn('POLICY QUESTION', results.values())

    def test_exercise_answers_withhold_the_secret(self):
        literals = [value for item in self.case['items'] for value in item.get('env', {}).values()
                    if not value.startswith('${')]
        self.assertTrue(literals)
        for value in literals:
            self.assertNotIn(value, self.answer_text)
            self.assertNotIn(value[:8], self.answer_text)

    def test_limits_ship_and_their_removal_is_detected(self):
        for name, skill in self.editions.items():
            with self.subTest(name):
                self.assertEqual(missing_limits(skill), [])
        flat = re.sub(r'(?<=[^\n|])\n[ \t]*(?=[^\s|#\-*`])', ' ', self.source)
        for name, (pattern, replacement) in LIMITS.items():
            with self.subTest(name):
                edited, count = re.subn(pattern, replacement, flat, count=1)
                self.assertEqual(count, 1)
                self.assertEqual(missing_limits(edited), [name])

    def test_report_has_a_place_for_every_outcome(self):
        for name, skill in self.editions.items():
            with self.subTest(name):
                report = skill.split('## Report Format', 1)[1]
                self.assertRegex(report, r'(?m)^### Policy Questions')
                self.assertRegex(report, r'(?m)^### Accepted Exceptions')
                self.assertRegex(re.sub(r'\s+', ' ', report), r'§2–§6, and from §7 when it applies')

    def test_rule_points_to_the_step(self):
        title = STEP.split('. ', 1)[1]
        for name, rules in self.rules.items():
            with self.subTest(name):
                self.assertIn(f'*{title}*', re.sub(r'\s+', ' ', section(rules, '## Agent configuration')))


if __name__ == '__main__':
    unittest.main()
