import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from activity_observer import CleanupScheduler


class Process:
    def __init__(self):
        self.running = True

    def poll(self):
        return None if self.running else 0


class CleanupSchedulerTest(unittest.TestCase):
    def test_retries_without_overlapping_or_blocking_observer(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / '.local/state/slon'
            processes = []

            def launch(*args, **kwargs):
                process = Process()
                processes.append(process)
                return process

            scheduler = CleanupScheduler(home=directory, launch=launch, interval=60)
            scheduler.tick(0)
            self.assertEqual(len(processes), 0)
            state.mkdir(parents=True)
            (state / 'relay-removals.json').write_text('[{}]')
            scheduler.tick(59)
            self.assertEqual(len(processes), 0)
            scheduler.tick(60)
            self.assertEqual(len(processes), 1)
            scheduler.tick(180)
            self.assertEqual(len(processes), 1)
            processes[0].running = False
            scheduler.tick(181)
            self.assertEqual(len(processes), 2)

    def test_launch_failure_is_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / '.local/state/slon'
            state.mkdir(parents=True)
            (state / 'devices.json').write_text('{"devices": [{"provisional": true}]}')
            attempts = []

            def launch(*args, **kwargs):
                attempts.append(1)
                raise OSError('helper unavailable')

            scheduler = CleanupScheduler(home=directory, launch=launch, interval=60)
            scheduler.tick(0)
            scheduler.tick(59)
            scheduler.tick(60)
            self.assertEqual(len(attempts), 2)

    def test_interrupted_rotation_also_schedules_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '.config/slon/relays'
            root.mkdir(parents=True)
            (root / ('a' * 20 + '.rotation.json')).write_text('{}')
            calls = []
            scheduler = CleanupScheduler(home=directory, launch=lambda *a, **k: calls.append(a) or Process())
            scheduler.tick(0)
            self.assertEqual(len(calls), 1)

    def test_interrupted_revocation_schedules_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / '.local/state/slon'
            state.mkdir(parents=True)
            (state / ('revoke-' + 'a' * 32 + '.json')).write_text('{}')
            calls = []
            scheduler = CleanupScheduler(home=directory, launch=lambda *a, **k: calls.append(a) or Process())
            scheduler.tick(0)
            self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
