# Develop

Run from a checkout against isolated configuration and state, on a port other
than 8765, so you never touch a real registry, access configuration or running
service:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
python3 -m unittest discover -s tests -t . -v
export XDG_CONFIG_HOME="$(mktemp -d)" XDG_STATE_HOME="$(mktemp -d)"
python3 -m agent_dashboard serve --port 8767
```

Use the same two variables for every CLI command in that test session. See
[AGENTS.md](../AGENTS.md) for the checks and invariants a change must keep.
