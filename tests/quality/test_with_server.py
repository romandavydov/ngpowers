"""Unit tests for ngpowers.quality.with_server."""

from __future__ import annotations

import io
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from ngpowers.quality import with_server


def _reserve_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_port_closed(port: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() <= deadline:
        if not with_server._is_port_open(port, timeout=0.2):
            return True
        time.sleep(0.1)
    return False


def _tcp_server_script(port: int) -> str:
    return (
        "import socket, time; "
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); "
        "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
        f"s.bind(('127.0.0.1', {port})); "
        "s.listen(5); "
        "s.settimeout(0.2); "
        "deadline = time.time() + 30; "
        "\nwhile time.time() < deadline:\n"
        "    try:\n"
        "        c, _ = s.accept(); c.close()\n"
        "    except OSError:\n"
        "        pass\n"
    )


class TestWithServer(unittest.TestCase):
    def test_parse_server_command_valid_and_rejections(self) -> None:
        cwd, argv = with_server.parse_server_command("cd backend && python server.py --port 3000")
        self.assertEqual(cwd, "backend")
        self.assertEqual(argv[1:], ["server.py", "--port", "3000"])

        cwd2, argv2 = with_server.parse_server_command("python -m http.server 8000")
        self.assertIsNone(cwd2)
        self.assertEqual(argv2[1:], ["-m", "http.server", "8000"])

        for bad in (
            "",
            "   ",
            "python server.py; rm -rf /",
            "python server.py | cat",
            "python server.py && whoami",
            "python $(echo server.py)",
        ):
            with self.assertRaises(ValueError):
                with_server.parse_server_command(bad)

    def test_server_group_happy_path_and_cleanup(self) -> None:
        port = _reserve_free_port()
        spec = with_server.ServerSpec(
            raw_cmd="python tcp_server",
            cwd=None,
            argv=[sys.executable, "-c", _tcp_server_script(port)],
            port=port,
        )
        out = io.StringIO()
        with redirect_stdout(out):
            with with_server._ServerGroup([spec], timeout=5):
                self.assertTrue(with_server._is_port_open(port, timeout=0.5))
                res = subprocess.run([sys.executable, "-c", "import sys; sys.exit(0)"], shell=False)
                self.assertEqual(res.returncode, 0)
        self.assertTrue(_wait_port_closed(port), f"Expected port {port} to close after exit")

    def test_server_group_partial_failure_cleans_up_and_prints_log_tail(self) -> None:
        port1 = _reserve_free_port()
        port2 = _reserve_free_port()
        while port2 == port1:
            port2 = _reserve_free_port()

        spec1 = with_server.ServerSpec(
            raw_cmd="python server1",
            cwd=None,
            argv=[sys.executable, "-c", _tcp_server_script(port1)],
            port=port1,
        )
        spec2 = with_server.ServerSpec(
            raw_cmd="python server2_crash",
            cwd=None,
            argv=[sys.executable, "-c", "import sys; print('boom-startup-log', file=sys.stderr); sys.exit(2)"],
            port=port2,
        )

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(RuntimeError) as cm:
                with with_server._ServerGroup([spec1, spec2], timeout=5):
                    self.fail("Should not enter context when server 2 crashes")

        self.assertIn("exited early with code 2", str(cm.exception))
        self.assertIn("boom-startup-log", err.getvalue())
        self.assertTrue(_wait_port_closed(port1), f"Expected server 1 port {port1} to close after server 2 crash")

    def test_server_group_port_already_in_use_fails_fast(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            busy_port = int(holder.getsockname()[1])

            spec = with_server.ServerSpec(
                raw_cmd="python should_not_start",
                cwd=None,
                argv=[sys.executable, "-c", "print('should not run')"],
                port=busy_port,
            )
            with self.assertRaises(RuntimeError) as cm:
                with with_server._ServerGroup([spec], timeout=2):
                    self.fail("Should fail when port is already in use")
            self.assertIn("already in use", str(cm.exception))

    def test_read_log_tail_handles_large_file(self) -> None:
        with tempfile.TemporaryFile(mode="w+b") as tmp:
            filler = ("0123456789abcdef" * 8 + "\n").encode("utf-8")
            for _ in range(900):  # ~116 KB (> 64 KB cap)
                tmp.write(filler)
            tmp.write(b"sentinel-tail-line\n")
            tail = with_server._read_log_tail(tmp, max_lines=5, max_chars=200)
        self.assertIn("sentinel-tail-line", tail)
        self.assertLessEqual(len(tail), 200)

    def test_is_port_open_detects_ipv4_loopback(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            port = int(holder.getsockname()[1])
            self.assertTrue(with_server._is_port_open(port, timeout=0.3))
        self.assertFalse(with_server._is_port_open(port, timeout=0.2))

    def test_main_exits_cleanly_on_runtime_error(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            busy_port = int(holder.getsockname()[1])

            err = io.StringIO()
            with redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    with_server.main([
                        "--server", f"{sys.executable} -c pass",
                        "--port", str(busy_port),
                        "--", sys.executable, "-c", "pass",
                    ])
            self.assertEqual(cm.exception.code, 1)
            self.assertIn("Error:", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
