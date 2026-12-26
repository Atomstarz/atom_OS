import json
from pathlib import Path
import socket
import struct
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from sway_ipc import Sway, layout_commands, GET_TREE, GET_VERSION, COMMAND, MAX_REPLY


def packet(kind, result):
    raw = json.dumps(result, ensure_ascii=False).encode()
    return b"i3-ipc" + struct.pack("=II", len(raw), kind) + raw


class Protocol(unittest.TestCase):
    def setUp(self):
        client, self.peer = socket.socketpair()
        self.addCleanup(client.close)
        self.addCleanup(self.peer.close)
        client.settimeout(1)
        self.peer.settimeout(1)
        self.wm = Sway(client)

    def test_real_socket_and_byte_length(self):
        self.peer.sendall(packet(COMMAND, [{"success": True}]))
        self.wm.command("workspace тест")
        msg = "workspace тест".encode()
        self.assertEqual(self.peer.recv(1024), b"i3-ipc" + struct.pack("=II", len(msg), 0) + msg)

    def test_fragmented_frame(self):
        sock = Mock()
        sock.recv.side_effect = [bytes([v]) for v in packet(GET_TREE, {"name": "α"})]
        self.assertEqual(Sway(sock).request(GET_TREE), {"name": "α"})

    def test_short_read(self):
        self.peer.sendall(packet(GET_VERSION, {"ok": True})[:-1])
        self.peer.close()
        with self.assertRaises(ConnectionError):
            self.wm.request(GET_VERSION)

    def test_wrong_magic_kind_and_size(self):
        for magic, size, kind in [(b"badipc", 1, 0), (b"i3-ipc", 1, 4), (b"i3-ipc", MAX_REPLY+1, 0)]:
            self.peer.sendall(magic + struct.pack("=II", size, kind))
            with self.assertRaises(ValueError):
                self.wm.command("reload")

    def test_failed_command_in_batch(self):
        self.peer.sendall(packet(COMMAND, [{"success": True}, {"success": False, "error": "bad gap"}]))
        with self.assertRaisesRegex(ValueError, "bad gap"):
            self.wm.command("one; two")

    def test_noop_and_scratch(self):
        tree = {"nodes": [{"app_id": "foot", "id": 8},
                          {"name": "__i3_scratch", "nodes": [{"app_id": "atom-settings", "id": 3}]}],
                "floating_nodes": [{"app_id": "atom-settings", "id": 2}]}
        self.assertEqual(list(layout_commands(tree, 2)), [])

    def test_100_windows_in_one_batch(self):
        nodes = [{"app_id": "foot", "id": i} for i in range(1, 101)]
        self.wm.request = Mock(side_effect=[
            [{"success": True}], {"nodes": nodes}, [{"success": True}]*101])
        self.wm.apply({"mode": 0, "gap": 8}, True)
        self.assertEqual(self.wm.request.call_count, 3)
        kind, text = self.wm.request.call_args.args
        self.assertEqual(kind, COMMAND)
        self.assertEqual(text.count("floating enable"), 100)
        self.assertTrue(text.startswith("gaps inner all set 8; "))

    def test_no_layout_query_for_theme(self):
        self.wm.request = Mock(return_value=[{"success": True}])
        self.wm.apply({"mode": 2, "gap": 12}, False)
        self.assertEqual(self.wm.request.call_count, 2)

    def test_xwayland_and_transient_tools(self):
        tree = {"nodes": [{"window": 441, "id": 8}, {"app_id": "atom-logout", "id": 10}]}
        self.assertEqual(list(layout_commands(tree, 0)),
                         ["[con_id=8] floating enable", "[con_id=10] floating enable"])
        self.assertEqual(list(layout_commands(tree, 1)), ["[con_id=10] floating enable"])
