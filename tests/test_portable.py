from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from server import speech


class SpeechTests(unittest.TestCase):
    def test_settings_are_private_and_local_forgets_key(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Path, 'home', return_value=Path(directory)), \
                patch.object(speech, 'CONFIG', Path(directory) / 'speech.json'):
            self.assertEqual(speech.settings()['mode'], 'local')
            speech.save({'mode':'hybrid', 'key':'example'})
            self.assertEqual(speech.CONFIG.stat().st_mode & 0o777, 0o600)
            speech.save({'mode':'cloud'})
            self.assertEqual(speech.settings()['key'], 'example')
            speech.save({'mode':'local'})
            self.assertFalse(speech.settings()['key'])
            with self.assertRaises(ValueError):
                speech.save({'mode':'cloud', 'key':'bad\nheader'})

    def test_offline_never_uploads_and_hybrid_falls_back(self):
        with patch.object(speech, 'cloud', side_effect=OSError()) as cloud, \
                patch.object(speech, 'MODEL', Path(__file__)), \
                patch.object(speech.shutil, 'which', return_value='whisper-cli'), \
                patch.object(speech.subprocess, 'run') as command:
            command.return_value.stdout = ' тест '
            self.assertEqual(speech.recognize(None, {'mode':'local'}), 'тест')
            cloud.assert_not_called()
            self.assertEqual(speech.recognize(None, {'mode':'hybrid','key':'x'}), 'тест')
            with self.assertRaises(ValueError):
                speech.recognize(None, {'mode':'cloud','key':'x'})
            self.assertEqual(command.call_count, 2)

    def test_wrong_download_never_replaces_model(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(speech, 'MODEL', Path(directory)/'model'):
            speech.MODEL.write_bytes(b'old')
            with patch.object(speech.subprocess, 'run', side_effect=lambda args, **kw: Path(args[-1]).write_bytes(b'bad')):
                with self.assertRaises(ValueError):
                    speech.download()
            self.assertEqual(speech.MODEL.read_bytes(), b'old')
