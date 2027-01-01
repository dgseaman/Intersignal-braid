"""Run on a loopback-enabled host. A skipped Observe browser test blocks release."""
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def qualify():
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / 'suite.xml'
        subprocess.run([sys.executable, '-m', 'pytest', 'tests', 'folio_tests', '-q', '-rs',
                        '--junitxml', str(report)], cwd=Path(__file__).resolve().parents[1], check=True)
        cases = ET.parse(report).findall('.//testcase')
        expected = {'test_live_stop_and_close', 'test_ui_four_cards_save_reopen_and_handoff',
                    'test_observe_csrf', 'test_drop_window',
                    'test_first_chat_stream_markdown_settings_and_responsive_ui'}
        passed = {c.get('name') for c in cases if c.find('skipped') is None}
        missing = expected - passed
        skipped = [c.get('name') for c in cases if c.find('skipped') is not None
                   and ('browser' in c.get('classname','') or 'browser' in c.get('name','')
                        or 'Browser unavailable' in c.find('skipped').get('message',''))]
        if missing or skipped:
            raise SystemExit('Browser qualification incomplete: '+str(sorted(missing.union(skipped))))


if __name__ == '__main__':
    qualify()
