import importlib.util
import unittest
from pathlib import Path


def load():
    path = Path(__file__).with_name('find-tab.py')
    spec = importlib.util.spec_from_file_location('find_tab', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GrokTitleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load()

    def test_session_name_without_status(self):
        title = '⠋ - Waiting for response… - Проверка ВМ Windows 10 и 11 на сервере - grok'
        self.assertEqual(self.mod.grok_session_title(title, '0'), 'Проверка ВМ Windows 10 и 11 на сервере')

    def test_untitled_grok_is_empty(self):
        self.assertEqual(self.mod.grok_session_title('grok', '0'), '')

    def test_truncated_title_uses_stored_name(self):
        osc = '⠴ - Running - Fix Alacritty tab titles from Grok prog… - grok'
        full = 'Fix Alacritty tab titles from Grok programs'
        original = self.mod._grok_title_from_process
        self.mod._grok_title_from_process = lambda pid: full
        try:
            self.assertEqual(self.mod.grok_session_title(osc, '42'), full)
        finally:
            self.mod._grok_title_from_process = original


if __name__ == '__main__':
    unittest.main()
