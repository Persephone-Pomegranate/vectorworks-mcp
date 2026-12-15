"""Emergency stop: tells the Vectorworks bridge to stop, from a terminal.

    .venv\\Scripts\\python.exe stop_bridge.py
"""

import json
import os
import socket

PORT = int(os.environ.get("VW_MCP_PORT", "52525"))

try:
    with socket.create_connection(("127.0.0.1", PORT), timeout=3) as s:
        s.sendall((json.dumps({"cmd": "stop"}) + "\n").encode())
        s.settimeout(10)
        print(s.recv(65536).decode().strip())
except OSError:
    print("Bridge is not running (nothing listening on port %d)." % PORT)
