"""Small synchronous Sway IPC client. No subprocesses, subscriptions or shell."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import struct

# sway-ipc(7): six magic bytes, then two native-endian u32s without alignment.
HEADER = struct.Struct("=6sII")
MAGIC = b"i3-ipc"
COMMAND, GET_WORKSPACES, GET_TREE, GET_VERSION = 0, 1, 4, 7
MAX_REPLY = 32 * 1024 * 1024


def _receive(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(min(count - len(data), 65536))
        if not part:
            raise ConnectionError("Sway закрыл соединение до конца ответа")
        data.extend(part)
    return data


class Sway:
    def __init__(self, sock):
        self.sock = sock

    def request(self, kind, text=""):
        payload = text.encode("utf-8")
        self.sock.sendall(HEADER.pack(MAGIC, len(payload), kind) + payload)
        magic, length, reply = HEADER.unpack(_receive(self.sock, HEADER.size))
        if magic != MAGIC or reply != kind or length > MAX_REPLY:
            raise ValueError("Неверный заголовок ответа Sway")
        return json.loads(_receive(self.sock, length))

    def guard(self, directory):
        reply = self.request(GET_VERSION)
        loaded = reply.get("loaded_config_file_name") if isinstance(reply, dict) else None
        if not isinstance(loaded, str) or not loaded or (
            Path(loaded).resolve() != (directory / "sway.conf").resolve()
        ):
            raise ValueError("Команда отменена. Активен другой сеанс Sway.")

    def command(self, text):
        results = self.request(COMMAND, text)
        if not isinstance(results, list) or not results:
            raise ValueError("Отсутствует результат команды Sway")
        for item in results:
            if not isinstance(item, dict):
                raise ValueError("Некорректный результат команды Sway")
            if item.get("success") is not True:
                raise ValueError(item.get("error") or "Sway отклонил команду")

    def apply(self, cfg, change_mode):
        # Reload has separate semantics in Sway. Wait for its reply before
        # asking for live windows, then send all per-window changes together.
        self.command("reload")
        changes = [f"gaps inner all set {cfg['gap']}"]
        if change_mode:
            changes.extend(layout_commands(self.request(GET_TREE), cfg["mode"]))
        self.command("; ".join(changes))


def layout_commands(tree, mode):
    """Emit only necessary transitions. Leave hidden scratchpad windows alone."""
    pending = [(tree, False)]
    while pending:
        node, floating = pending.pop()
        if not isinstance(node, dict):
            raise ValueError("Некорректное дерево окон Sway")
        if node.get("name") == "__i3_scratch" or node.get("sticky"):
            continue
        app_id = node.get("app_id")
        con = node.get("id")
        if (app_id or node.get("window")) and type(con) is int and con > 0:
            target = (mode == 0 or (mode == 2 and app_id == "atom-settings")
                      or app_id in ("atom-launcher", "atom-windows", "atom-logout", "atom-controls"))
            if target != floating:
                yield f"[con_id={con}] floating " + ("enable" if target else "disable")
        for key in ("floating_nodes", "nodes"):
            children = node.get(key, [])
            if not isinstance(children, list):
                raise ValueError("Некорректный список окон Sway")
            pending.extend((child, floating or key == "floating_nodes") for child in reversed(children))


@contextmanager
def session(directory):
    path = os.getenv("SWAYSOCK")
    if not path:
        raise ValueError("Сокет Atom недоступен")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(4)
        sock.connect(path)
        client = Sway(sock)
        client.guard(directory)
        yield client
