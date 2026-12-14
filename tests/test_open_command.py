import json
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import unittest

OPEN = Path(__file__).resolve().parents[1] / 'desktop/open'
XDG_OPEN = OPEN.with_name('xdg-open')


class OpenCommandTest(unittest.TestCase):
    def test_passes_paths_and_urls_without_shell_expansion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'xdg-open'
            target.write_text('#!/usr/bin/python3\nimport json,os,sys\n'
                              'with open(os.environ["SLON_TEST_LOG"],"a") as f: '
                              'f.write(json.dumps(sys.argv[1:])+"\\n")\n')
            target.chmod(0o755)
            log = root / 'calls'
            env = {**os.environ, 'PATH': str(root), 'SLON_TEST_LOG': str(log)}
            values = ['/tmp/image with spaces.png', 'https://example.invalid/a?b=1', '$(touch bad)']
            result = subprocess.run(['/bin/sh', str(OPEN), '--', *values], cwd=root, env=env, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([json.loads(line) for line in log.read_text().splitlines()], [[value] for value in values])
            self.assertFalse((root / 'bad').exists())

    def test_missing_arguments_and_unsupported_options_fail(self):
        self.assertEqual(subprocess.run(['/bin/sh', str(OPEN)], capture_output=True).returncode, 2)
        self.assertEqual(subprocess.run(['/bin/sh', str(OPEN), '-a'], capture_output=True).returncode, 2)

    def test_slon_session_refreshes_only_graphical_environment_without_evaluation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            systemctl = root / 'systemctl'
            systemctl.write_text('#!/bin/sh\n'
                                  "printf '%s\\n' 'DISPLAY=:new' 'WAYLAND_DISPLAY=wayland-new' "
                                  "'XDG_CURRENT_DESKTOP=$(touch bad)' 'OTHER=forbidden'\n")
            systemctl.chmod(0o755)
            opener = root / 'xdg-open'
            opener.write_text('#!/usr/bin/python3\nimport json,os,sys\n'
                              'with open(os.environ["SLON_TEST_LOG"],"w") as f: '
                              'json.dump({k:os.environ.get(k) for k in '
                              '["DISPLAY","WAYLAND_DISPLAY","XDG_CURRENT_DESKTOP","OTHER"]},f)\n')
            opener.chmod(0o755)
            log = root / 'env.json'
            env = {**os.environ, 'PATH': str(root), 'SLON_TEST_LOG': str(log),
                   'TMUX': '/tmp/tmux-1/agent-terminal,1,0', 'DISPLAY': ':old', 'OTHER': 'original'}
            subprocess.run(['/bin/sh', str(OPEN), 'document'], cwd=root, env=env, check=True)
            self.assertEqual(json.loads(log.read_text()), {'DISPLAY': ':new', 'WAYLAND_DISPLAY': 'wayland-new',
                             'XDG_CURRENT_DESKTOP': '$(touch bad)', 'OTHER': 'original'})
            self.assertFalse((root / 'bad').exists())
            env['TMUX'] = '/tmp/tmux-1/unrelated,1,0'
            subprocess.run(['/bin/sh', str(OPEN), 'document'], cwd=root, env=env, check=True)
            self.assertEqual(json.loads(log.read_text())['DISPLAY'], ':old')

    def test_xdg_open_wrapper_refreshes_environment_and_preserves_user_handler(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / '.local/opt/slon-flutter/runtime/bin'
            private.mkdir(parents=True)
            wrapper = private / 'xdg-open'
            shutil.copyfile(XDG_OPEN, wrapper)
            wrapper.chmod(0o755)
            user_bin = root / 'user-bin'
            user_bin.mkdir()
            systemctl = user_bin / 'systemctl'
            systemctl.write_text("#!/bin/sh\nprintf '%s\\n' 'DISPLAY=:new' 'OTHER=forbidden'\n")
            systemctl.chmod(0o755)
            handler = user_bin / 'xdg-open'
            handler.write_text('#!/usr/bin/python3\nimport json,os,sys\n'
                               'with open(os.environ["SLON_TEST_LOG"],"w") as f: '
                               'json.dump([sys.argv[1:],os.environ.get("DISPLAY"),os.environ.get("OTHER")],f)\n')
            handler.chmod(0o755)
            alias_bin = root / 'alias-bin'
            alias_bin.mkdir()
            (alias_bin / 'xdg-open').symlink_to(wrapper)
            log = root / 'result.json'
            env = {**os.environ, 'HOME': str(root), 'PATH': f'{private}:{alias_bin}:{user_bin}',
                   'SLON_TEST_LOG': str(log), 'TMUX': '/tmp/tmux-1/agent-terminal,1,0',
                   'DISPLAY': ':old', 'OTHER': 'original'}
            subprocess.run([str(wrapper), 'file name.pdf'], env=env, check=True, timeout=5)
            self.assertEqual(json.loads(log.read_text()), [['file name.pdf'], ':new', 'original'])

    def test_slon_shell_finds_private_opener_before_system_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.bashrc').write_text('')
            private = root / '.local/opt/slon-flutter/runtime/bin'
            private.mkdir(parents=True)
            shutil.copyfile(XDG_OPEN, private / 'xdg-open')
            (private / 'xdg-open').chmod(0o755)
            result = subprocess.run(['/bin/bash', '--rcfile', str(OPEN.with_name('bashrc')), '-ic',
                                     'command -v xdg-open'], env={**os.environ, 'HOME': str(root),
                                                                  'PATH': '/usr/bin:/bin'},
                                    capture_output=True, text=True, check=True, timeout=5)
            self.assertEqual(result.stdout.strip(), str(private / 'xdg-open'))


if __name__ == '__main__':
    unittest.main()
