"""Opt-in real kernel/tmux test: AGENT_MEMORY_INTEGRATION=1 python -m unittest ..."""
import importlib.util
import os
from pathlib import Path
import shlex
import subprocess
import time
import unittest

spec = importlib.util.spec_from_file_location('agent_memory', Path(__file__).with_name('memory.py'))
memory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory)


@unittest.skipUnless(os.environ.get('AGENT_MEMORY_INTEGRATION') == '1', 'requires installed pageout helper and delegated cgroup v2')
class MemoryIntegration(unittest.TestCase):
    def tm(self, *args):
        return subprocess.check_output(['tmux', '-L', self.server, *args], text=True).strip()

    def setUp(self):
        self.server = f'agent-memory-test-{os.getpid()}'
        self.previous = os.environ.get('TMUX')
        self.tm('-f', '/dev/null', 'new-session', '-d', '-s', 'test', 'bash --norc --noprofile')
        os.environ['TMUX'] = self.tm('display-message', '-p', '#{socket_path}') + ',1,0'
        self.window = self.tm('display-message', '-p', '#{window_id}')
        self.pane = int(self.tm('display-message', '-p', '#{pane_pid}'))
        code = 'x=bytearray(96*1024*1024); print("READY",flush=True); input(); print("RESUMED",flush=True)'
        command = 'exec -a codex python -c ' + shlex.quote(code)
        self.tm('send-keys', 'bash -c ' + shlex.quote(command), 'Enter')
        time.sleep(.7)
        ps = memory.processes()
        self.agent = next(pid for pid in memory.tree({self.pane}, ps) if memory.is_agent(ps[pid]))
        self.identity = memory.info(self.agent)['start']

    def tearDown(self):
        try:
            memory.operate(self.window, True)
        except Exception:
            pass
        subprocess.run(['tmux', '-L', self.server, 'kill-server'], capture_output=True)
        memory.cleanup()
        if self.previous is None:
            os.environ.pop('TMUX', None)
        else:
            os.environ['TMUX'] = self.previous

    def rss(self):
        for line in Path(f'/proc/{self.agent}/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1])

    def test_pageout_thaw_and_tty(self):
        before = self.rss()
        memory.operate(self.window)
        after = self.rss()
        self.assertLess(after, before // 2, (before, after))
        memory.operate(self.window, True)
        self.assertEqual(memory.info(self.agent)['start'], self.identity)
        self.tm('send-keys', 'Enter')
        time.sleep(.3)
        self.assertIn('\nRESUMED\n', '\n' + self.tm('capture-pane', '-p') + '\n')

    def test_exited_child_does_not_block_pageout(self):
        # Replace the test agent with one that leaves an unreaped child, as a
        # browser launched by a real Codex session can do.
        self.tm('send-keys', 'Enter')
        time.sleep(.3)
        code = ('import os,time; pid=os.fork(); '
                'os._exit(0) if pid == 0 else None; '
                'x=bytearray(16*1024*1024); print("READY",flush=True); input()')
        command = 'exec -a codex python -c ' + shlex.quote(code)
        self.tm('send-keys', 'bash -c ' + shlex.quote(command), 'Enter')
        time.sleep(.7)
        ps = memory.processes()
        descendants = memory.tree({self.pane}, ps)
        self.assertTrue(any(ps[pid]['state'] == 'Z' for pid in descendants if pid in ps))
        memory.operate(self.window)
        self.assertEqual(self.tm('show-options', '-wqv', '@agent_sleeping'), '1')
        memory.operate(self.window, True)

    def test_failed_pageout_thaws(self):
        old = memory.HELPER
        try:
            memory.HELPER = '/usr/bin/false'
            with self.assertRaises(subprocess.CalledProcessError):
                memory.operate(self.window)
        finally:
            memory.HELPER = old
        self.tm('send-keys', 'Enter')
        time.sleep(.3)
        self.assertIn('\nRESUMED\n', '\n' + self.tm('capture-pane', '-p') + '\n')
        self.assertEqual(self.tm('show-options', '-wqv', '@agent_sleeping'), '')

    def test_closed_window_is_thawed(self):
        memory.operate(self.window)
        path = Path('/sys/fs/cgroup') / Path(f'/proc/{self.agent}/cgroup').read_text().strip().split('::',1)[1].lstrip('/')
        self.tm('new-window', '-d')
        self.tm('kill-window', '-t', self.window)
        memory.cleanup()
        if path.exists():
            self.assertFalse(memory.frozen(path))


if __name__ == '__main__':
    unittest.main()
