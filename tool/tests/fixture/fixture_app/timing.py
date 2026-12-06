"""Waiting."""
import asyncio
import time
from time import sleep  # bound at import time, after the instrument's shim is in place


def wait(seconds):
    time.sleep(seconds)
    return seconds


def wait_imported(seconds):
    sleep(seconds)
    return seconds


def wait_async(seconds):
    async def go():
        await asyncio.sleep(seconds)
        return seconds
    return asyncio.run(go())
