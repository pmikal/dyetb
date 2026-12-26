"""Identity of the environment a test ran in: interpreter, platform, installed packages. No environment
variable values are stored: only the names a test read (recorder), and, for names the configuration declares
(`[tool.dyetb] reuse_env`), a keyed digest when DYETB_KEY is set."""
import hashlib
import hmac
import json
import os
import platform
import sys


def packages():
    from importlib import metadata
    out = set()
    for d in metadata.distributions():
        try:
            n = d.metadata["Name"]
            if n:
                direct = d.read_text("direct_url.json") or ""
                editable = '"editable": true' in direct
                out.add("%s==%s%s" % (n.lower().replace("_", "-"), "editable" if editable else d.version, ""))
        except Exception:  # noqa: BLE001
            out.add("?")
    return sorted(out)


def environment(root):
    pk = packages()
    e = {"python": platform.python_version(), "impl": sys.implementation.name, "abi": getattr(sys, "abiflags", ""),
         "platform": "%s-%s" % (sys.platform, platform.machine()), "packages": len(pk),
         "packages_sha": hashlib.sha256("\n".join(pk).encode()).hexdigest()[:20]}
    e["id"] = hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest()[:20]
    e["packages_known"] = "?" not in pk
    key = os.environ.get("DYETB_KEY")
    names = declared_env(root)
    e["vars"] = {n: hmac.new(key.encode(), ("%s=%s" % (n, os.environ.get(n))).encode(), "sha256").hexdigest()[:20]
                 for n in names} if key else {}
    return e


def declared_env(root):
    try:
        from ..config import load
        return list(getattr(load(root.rstrip(os.sep)), "raw", {}).get("reuse_env", ()))
    except Exception:  # noqa: BLE001
        return []
