"""Stand-ins for the system keychain, shared by the tests."""
import json
import os
import stat
import sys
import textwrap


def fake_security(tmp):
    """A `security` stand-in that records its argv and stdin, and remembers added passwords."""
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir)
    path = os.path.join(bindir, "security")
    with open(path, "w") as f:
        f.write(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, os, re, sys
            calls_file = {os.path.join(tmp, "security-calls.json")!r}
            store_file = {os.path.join(tmp, "security-store.json")!r}
            calls = json.load(open(calls_file)) if os.path.exists(calls_file) else []
            store = json.load(open(store_file)) if os.path.exists(store_file) else {{}}
            stdin = sys.stdin.read() if sys.argv[1:2] == ["-i"] else ""
            calls.append({{"argv": sys.argv[1:], "stdin": stdin}})
            json.dump(calls, open(calls_file, "w"))
            if sys.argv[1:2] == ["-i"]:
                m = re.search(r'-a "([^"]+)" -s "([^"]+)" -w "([^"]+)"', stdin)
                store[m.group(1) + "/" + m.group(2)] = m.group(3)
                json.dump(store, open(store_file, "w"))
            elif sys.argv[1] == "find-generic-password":
                a = sys.argv[sys.argv.index("-a") + 1]
                s = sys.argv[sys.argv.index("-s") + 1]
                if a + "/" + s not in store:
                    sys.exit(44)
                print(store[a + "/" + s])
            """))
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return bindir


def fake_keyring_module(tmp):
    """A `keyring` module stand-in that keeps passwords in a JSON file (for the non-macOS
    command-line test), so the test doesn't need the optional keyring package."""
    moddir = os.path.join(tmp, "mods")
    os.makedirs(os.path.join(moddir, "keyring"))
    with open(os.path.join(moddir, "keyring", "__init__.py"), "w") as f:
        f.write(textwrap.dedent("""\
            import json, os
            def _load():
                p = os.environ["FAKE_KEYRING_FILE"]
                return json.load(open(p)) if os.path.exists(p) else {}
            def set_password(service, username, password):
                d = _load(); d[service + "/" + username] = password
                json.dump(d, open(os.environ["FAKE_KEYRING_FILE"], "w"))
            def get_password(service, username):
                return _load().get(service + "/" + username)
            """))
    return moddir


def fake_store(tmp, account, service, token):
    """Put a token where fake_security (macOS) or fake_keyring_module (elsewhere) will find it."""
    path = os.path.join(tmp, "security-store.json" if sys.platform == "darwin" else "keyring.json")
    data = {}
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
    data[f"{account}/{service}" if sys.platform == "darwin" else f"{service}/{account}"] = token
    with open(path, "w") as f:
        json.dump(data, f)


def keychain_env(tmp, env):
    """Env for a subprocess that uses the fake keychain in tmp."""
    env = dict(env)
    if sys.platform == "darwin":
        env["PATH"] = fake_security(tmp) + os.pathsep + env.get("PATH", "")
    else:
        env["PYTHONPATH"] = fake_keyring_module(tmp) + os.pathsep + env.get("PYTHONPATH", "")
        env["FAKE_KEYRING_FILE"] = os.path.join(tmp, "keyring.json")
    return env
