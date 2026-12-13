"""Exercise Network.framework path classification without opening any sockets."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from roomkit_assistant import macos_network as network


@pytest.mark.parametrize(
    ("status", "reason", "result"),
    [
        (1, 3, "satisfied"),
        (2, 3, "localNetworkDenied"),
        (2, 0, "unsatisfied"),
        (2, 4, "unsatisfied"),
    ],
)
def test_path_checks_status_and_releases_owned_objects(monkeypatch, status, reason, result):
    lib = Mock()
    lib.dispatch_get_global_queue.return_value = 1
    lib.nw_endpoint_create_host.return_value = 2
    lib.nw_parameters_create_secure_udp.return_value = 3
    lib.nw_connection_create.return_value = 4
    lib.nw_connection_copy_current_path.side_effect = [None, 5]
    lib.nw_path_get_status.return_value = status
    lib.nw_path_get_unsatisfied_reason.return_value = reason
    fake = Mock()
    fake.CDLL.return_value = lib
    monkeypatch.setattr(network, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(network, "ctypes", fake)
    monkeypatch.setattr(network, "time", Mock())
    assert network.discovery_path() == result
    lib.nw_connection_start.assert_called_once_with(4)
    lib.nw_connection_send.assert_not_called()
    lib.nw_connection_receive.assert_not_called()
    assert lib.mock_calls[-5:] == [
        call.nw_release(5),
        call.nw_connection_cancel(4),
        call.nw_release(4),
        call.nw_release(3),
        call.nw_release(2),
    ]


def test_diagnostic_falls_back_without_the_framework(monkeypatch):
    monkeypatch.setattr(network, "sys", SimpleNamespace(platform="darwin"))
    unavailable = SimpleNamespace(CDLL=Mock(side_effect=OSError), ArgumentError=ValueError)
    monkeypatch.setattr(network, "ctypes", unavailable)
    assert network.discovery_path() == "unknown"
    monkeypatch.setattr(network, "sys", SimpleNamespace(platform="linux"))
    assert network.discovery_path() == "unknown"
    unavailable.CDLL.assert_called_once()
