"""Sample procfs and control a user-selected client of this Atom session."""
import os
from pathlib import Path
import signal
from typing import NamedTuple

import atom_profile as prefs
import sway_ipc
import window_actions


class Stat(NamedTuple):
    parent: int
    ticks: int
    start: int
    nice: int


def proc_stat(path):
    # comm can contain spaces, line breaks and parentheses. Field 3 is state.
    fields = (path/"stat").read_bytes().rsplit(b") ", 1)[-1].split()
    if len(fields) < 20:
        raise ValueError("Не удалось прочитать состояние процесса")
    return Stat(int(fields[1]), int(fields[11]) + int(fields[12]), int(fields[19]), int(fields[16]))


def usage(previous, current, seconds):
    if not previous or previous.start != current.start or seconds <= 0 or previous.ticks > current.ticks:
        return None
    return round((current.ticks-previous.ticks) * 100 / (seconds * os.sysconf("SC_CLK_TCK")), 1)


def resolve(pid, start, tree, proc=Path("/proc")):
    """Return client IDs for the selected process, or () for a background child."""
    if type(pid) is not int or pid <= 1 or pid == os.getpid():
        raise ValueError("Защищённый процесс")
    windows = {}
    for node, _, _ in window_actions.leaves(tree):
        owner = node.get("pid")
        if type(owner) is int and owner > 1 and owner != os.getpid():
            windows.setdefault(owner, []).append(node["id"])

    current = pid
    seen = set()
    while current > 1 and current not in seen:
        seen.add(current)
        path = proc / str(current)
        if path.stat().st_uid != os.getuid() or current == os.getpid():
            break
        stat = proc_stat(path)
        if current == pid and stat.start != start:
            raise ValueError("Процесс изменился. Выбери его заново.")
        if current in windows:
            return tuple(windows[current]) if current == pid else ()
        current = stat.parent
    raise ValueError("Управление доступно только для приложений этого сеанса Atom и их дочерних процессов.")


def clients(pid, start):
    directory = prefs.runtime()
    if directory is None:
        raise ValueError("Управление доступно внутри Atom")
    with sway_ipc.session(directory) as wm:
        return resolve(pid, start, wm.request(sway_ipc.GET_TREE))


def change(pid, start, targets, lower):
    # Never carry a bare PID across a confirmation dialog. Check both the
    # process identity and the ownership of the window a second time.
    if type(pid) is not int or pid <= 1:
        raise ValueError("Защищённый процесс")
    fd = os.pidfd_open(pid)
    try:
        if clients(pid, start) != targets:
            raise ValueError("Список окон изменился. Повтори действие.")
        if lower:
            if os.getpriority(os.PRIO_PROCESS, pid) >= 10:
                raise ValueError("Приоритет уже низкий")
            signal.pidfd_send_signal(fd, 0)
            os.setpriority(os.PRIO_PROCESS, pid, 10)
            return "Приоритет снижен до nice 10"
        if len(targets) > 1:
            raise ValueError("У программы несколько окон. Выбери нужное на панели «Окна».")
        if targets:
            window_actions.perform("close", number=targets[0])
            return "Окну отправлен запрос на закрытие"
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        return "Фоновому процессу отправлен сигнал завершения"
    finally:
        os.close(fd)
