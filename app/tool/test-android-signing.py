#!/usr/bin/env python3
"""Check release signing guard without reading or changing the real key."""
import os
from pathlib import Path
import subprocess
import tempfile

android = Path(__file__).resolve().parents[1] / 'android'
env = {**os.environ, 'GRADLE_USER_HOME': str(Path.home() / '.gradle')}
with tempfile.TemporaryDirectory(prefix='slon-signing-check-') as home:
    for task in ('assembleRelease', 'bundleRelease', 'assembleDebug'):
        result = subprocess.run(['./gradlew', '--offline', '--dry-run', '-Duser.home=' + home,
                                 ':app:' + task], cwd=android, env=env, text=True,
                                capture_output=True, timeout=120)
        output = result.stdout + result.stderr
        if task.endswith('Release'):
            if result.returncode == 0 or 'Release SLON requires' not in output:
                raise RuntimeError('Release without signing configuration was not rejected')
        elif result.returncode:
            raise RuntimeError('Debug build failed without a release key: ' + output[-2000:])
print('Release without key is rejected; debug remains available.')
