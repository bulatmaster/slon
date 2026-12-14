from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import connectivity_status


class ConnectivityStatusTest(unittest.TestCase):
    def test_local_and_relay_are_independent(self):
        connection = MagicMock()
        with patch.object(connectivity_status.socket, 'create_connection', return_value=connection), \
             patch.object(connectivity_status.relay_config, 'load', return_value={}), \
             patch.object(connectivity_status, 'probe_running_tunnel', return_value=False):
            self.assertEqual(connectivity_status.status(), {'local': True, 'relay': False})

    def test_unavailable_network_does_not_raise(self):
        with patch.object(connectivity_status.socket, 'create_connection', side_effect=OSError()), \
             patch.object(connectivity_status.relay_config, 'load', side_effect=ValueError()):
            self.assertEqual(connectivity_status.status(), {'local': False, 'relay': False})
