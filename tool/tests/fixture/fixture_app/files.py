"""Writing files."""
import os


def write_report(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    return os.path.getsize(path)


def write_report_osopen(path, data=b"x"):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        return os.write(fd, data)
    finally:
        os.close(fd)
