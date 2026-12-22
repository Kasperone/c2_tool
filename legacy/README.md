# `legacy/` — the original single-file version

This is the first version of the project: one server file, one client file, one
settings module, one encryption module. It is kept **only for reading**, because it is
the shortest path to seeing the whole idea without any package structure.

**It is not supported and gets no fixes.** The supported implementation is the package
in `c2/`, driven by `run_server.py`, `run_client.py` and `config/default.yaml`.

| File | What it is |
|---|---|
| `c2_server.py` | Monolithic threaded HTTP server with a blocking operator prompt |
| `c2_client.py` | Monolithic polling implant |
| `settings.py` | Hardcoded config: paths, keys, timings, and `PORT = 80` |
| `encryption.py` | Module-level Fernet cipher built from `settings.KEY` at import time |

## Why it was moved out of the root

- `settings.py` pins `PORT = 80`. A non-root learner running `python3 c2_server.py`
  gets `PermissionError: [Errno 13] Permission denied` from `socket.bind`. That is the
  first thing anyone trying it hits, and it reads as a broken project rather than a
  privileged-port problem.
- It was a **second config source**. These files read `settings.py`; the package reads
  `config/default.yaml`. Two answers to "where is the key configured" is how a learner
  ends up editing the wrong file.
- `encryption.py` builds a cipher at import time from a hardcoded key, which is exactly
  the pattern the project's security rules forbid. `c2/crypto/encryption.py` takes the
  key as an argument instead.
- Having both at the repository root made it easy to think the legacy pair was the
  entry point.

## If you want to run it anyway

You need root for the privileged port, and the optional `inputimeout` package:

```bash
pip install inputimeout requests pyzipper cryptography
sudo python3 legacy/c2_server.py        # binds :80
python3 legacy/c2_client.py             # in another terminal
```

Editing `PORT` in `legacy/settings.py` to something above 1024 avoids the root
requirement. Python puts the script's own directory on `sys.path`, so
`python3 legacy/c2_server.py` from the repository root resolves the sibling imports
fine; the two files import each other by bare module name, so keep them side by side.

Behaviour changes belong in the package under `c2/`; this copy is frozen as a reference.
