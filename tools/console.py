"""Console helpers shared by the test scripts."""

import sys


def keep_awake() -> None:
    """Ask Windows not to idle-sleep while the script runs (a sleeping laptop stalls BLE).

    Lasts until the process exits. Closing the lid can still force sleep.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    except Exception:
        pass


def prepare() -> None:
    keep_awake()
    disable_quick_edit()


def disable_quick_edit() -> None:
    """Stop the Windows console from freezing the script when the window is clicked.

    With Quick Edit on, a click or text selection pauses all output, and because the
    scripts print from the BLE callback the whole event loop stalls until a key is pressed.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return  # not a real console (e.g. piped input)
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        kernel32.SetConsoleMode(handle, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)
    except Exception:
        pass
