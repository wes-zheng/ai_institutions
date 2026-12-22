import os
import signal
import subprocess
import sys


def launch(command):
    if sys.platform == "win32":
        # Wait for the tunnel helper to put this process in a kill-on-close job
        if sys.stdin.buffer.read(1):
            return subprocess.call(command)
        return 1

    group = os.getpgrp()
    if group != os.getpid():
        raise RuntimeError("A tunnel requires its own process group")

    # Only the tunnel helper owns the write end. Even a crash closes it and wakes this watchdog
    if os.fork() == 0:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        os.close(1)
        os.close(2)
        os.read(0, 1)
        os.killpg(group, signal.SIGKILL)
        return 0

    # Keep the original PID and exit status, without letting the provider read the watchdog pipe
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.execvp(command[0], command)


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1:]))
