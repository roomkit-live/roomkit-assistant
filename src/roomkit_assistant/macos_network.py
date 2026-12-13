"""Check the current process's mDNS route with Apple's Network framework.

The path of an unconnected UDP flow distinguishes a local network privacy
denial from other causes of EHOSTUNREACH. No send or receive is scheduled.
"""

from __future__ import annotations

import ctypes
import sys
import time
from contextlib import ExitStack

_FRAMEWORK = "/System/Library/Frameworks/Network.framework/Network"
# Network/path.h, nw_path_status_t and nw_path_unsatisfied_reason_t.
_SATISFIED = 1
_UNSATISFIED = 2
_LOCAL_NETWORK_DENIED = 3


def discovery_path() -> str:
    """Run on a worker. Only report a denial if macOS explicitly classified it."""
    if sys.platform != "darwin":
        return "unknown"
    try:
        return _path(ctypes.CDLL(_FRAMEWORK))
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return "unknown"


def _path(lib: ctypes.CDLL) -> str:
    ptr = ctypes.c_void_p
    # C signatures from Network.framework. Explicit pointer types are essential
    # on 64-bit systems. Only the global dispatch queue is borrowed.
    for name, result, args in (
        ("nw_endpoint_create_host", ptr, (ctypes.c_char_p, ctypes.c_char_p)),
        ("nw_parameters_create_secure_udp", ptr, (ptr, ptr)),
        ("nw_connection_create", ptr, (ptr, ptr)),
        ("dispatch_get_global_queue", ptr, (ctypes.c_long, ctypes.c_ulong)),
        ("nw_connection_set_queue", None, (ptr, ptr)),
        ("nw_connection_start", None, (ptr,)),
        ("nw_connection_copy_current_path", ptr, (ptr,)),
        ("nw_path_get_status", ctypes.c_int, (ptr,)),
        ("nw_path_get_unsatisfied_reason", ctypes.c_int, (ptr,)),
        ("nw_connection_cancel", None, (ptr,)),
        ("nw_release", None, (ptr,)),
    ):
        function = getattr(lib, name)
        function.argtypes = args
        function.restype = result

    # C block constants NW_PARAMETERS_DISABLE_PROTOCOL (DTLS off) and
    # NW_PARAMETERS_DEFAULT_CONFIGURATION (UDP defaults), from parameters.h.
    disable = ptr.in_dll(lib, "_nw_parameters_configure_protocol_disable")
    defaults = ptr.in_dll(lib, "_nw_parameters_configure_protocol_default_configuration")
    queue = lib.dispatch_get_global_queue(0, 0)
    if not queue or not disable or not defaults:
        return "unknown"
    with ExitStack() as stack:
        endpoint = lib.nw_endpoint_create_host(b"224.0.0.251", b"5353")
        if not endpoint:
            return "unknown"
        stack.callback(lib.nw_release, endpoint)
        params = lib.nw_parameters_create_secure_udp(disable, defaults)
        if not params:
            return "unknown"
        stack.callback(lib.nw_release, params)
        conn = lib.nw_connection_create(endpoint, params)
        if not conn:
            return "unknown"
        stack.callback(lib.nw_release, conn)
        lib.nw_connection_set_queue(conn, queue)
        lib.nw_connection_start(conn)
        stack.callback(lib.nw_connection_cancel, conn)
        # The path is evaluated asynchronously. Avoid Python callbacks on a
        # system dispatch queue, especially during interpreter shutdown.
        for _ in range(20):
            path = lib.nw_connection_copy_current_path(conn)
            if path:
                try:
                    status = lib.nw_path_get_status(path)
                    if status == _SATISFIED:
                        return "satisfied"
                    if status == _UNSATISFIED:
                        if lib.nw_path_get_unsatisfied_reason(path) == _LOCAL_NETWORK_DENIED:
                            return "localNetworkDenied"
                        return "unsatisfied"
                finally:
                    lib.nw_release(path)
            time.sleep(0.025)
    return "unknown"


if __name__ == "__main__":
    print("macOS local network path:", discovery_path())
