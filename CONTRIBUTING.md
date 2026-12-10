# Contributing

## Set up

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
make check          # lint + tests, the same as CI
```

## Rules for changes

- **Every Gate rule cites its source.** A new or changed limit in `config/rules.yaml` needs a
  `source:` that points into `docs/engineering/` (datasheet, mini-HAZOP or rule sources).
  `python -m gate.rules.check` must report 0 errors.
- **Fail closed.** When the Gate cannot decide (stale plant data, an approval that times out,
  an unknown address), it refuses the write. Keep it that way, and add a test for the
  refusal.
- **No AI inside the Gate.** Decisions must stay reproducible from the rules, the model and
  the audit log.
- **Tests with the change.** Rules need a pass and a fail test per rule id
  (`tests/test_rules.py`). Protocol changes need an integration test that goes through a
  real socket.
- **Lab only for attacks.** Attack scenarios and direct-to-PLC runs target the simulator or
  owned equipment on an isolated network.

## Before opening a pull request

```bash
make check
python -m gate.rules.check
```
