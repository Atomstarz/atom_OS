"""Run only on the nested smoke test's private session bus, via Sway exec."""
import os
from pathlib import Path
import sys
import time
import traceback

sys.path.insert(0, str(Path(os.environ["ATOM_ROOT"]) / "desktop"))
marker = Path(os.environ["ATOM_RUNTIME"]) / "notification-check"


def check():
    from gi.repository import GLib
    import control_backend as backend

    assert os.environ["ATOM_KIND"] == "nested"
    deadline = time.monotonic() + 5
    while True:
        try:
            backend.notifications()
            break
        except GLib.Error:
            if time.monotonic() > deadline:
                raise
            time.sleep(.1)
    assert backend.operate("notifications", "switch", True).enabled
    args = GLib.Variant("(susssasa{sv}i)", ("Atom test", 0, "", "Test summary", "Body",
                                             [], {"urgency": GLib.Variant("y", 2)}, 0))
    ident = backend.bus("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                        "org.freedesktop.Notifications", "Notify", args, session=True)
    found = [n for n in backend.notifications().messages if n.ident == ident]
    assert found == [backend.Notice(ident, "Atom test", "Test summary", "Body", True, True)], found
    state = backend.operate("notifications", "dismiss", ident)
    assert any(n.ident == ident and not n.active for n in state.messages), state
    assert not backend.operate("notifications", "switch", False).enabled


try:
    check()
except Exception:
    marker.write_text(traceback.format_exc())
else:
    marker.write_text("ok")
