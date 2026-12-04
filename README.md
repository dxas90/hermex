# hermex

MicroSandbox microVM terminal backend plugin for [Hermes Agent](https://hermes-agent.nousresearch.com).

Commands run inside an isolated microVM sandbox instead of the host machine. Sandboxes are named `hermes-{task_id}` and persist across sessions — the same task always reconnects to the same VM.

## Install

```bash
pip install microsandbox
```

Then install the plugin (from this directory):

```bash
hermes plugins enable hermex
```

Or symlink manually:

```bash
ln -s /path/to/hermex ~/.hermes/plugins/hermex
hermes plugins enable hermex
```

## Activate

```bash
hermes config set terminal.backend hermex
```

## Configuration reference

| Config key | Env var | Default | Description |
|---|---|---|---|
| `terminal.hermex_image` | `MSB_IMAGE` | `nousresearch/hermes-sandbox:desktop` | Container image to boot |
| `terminal.hermex_idle_timeout` | — | `1800` | Seconds of inactivity before the VM auto-stops |
| — | `MSB_API_KEY` | — | API key for MicroSandbox cloud (omit for local daemon) |
| — | `MSB_BACKEND` | — | Backend URL override (MicroSandbox SDK) |

### Examples

```bash
# Use a custom image
hermes config set terminal.hermex_image yourorg/your-sandbox:latest

# Shorter idle timeout (10 minutes)
hermes config set terminal.hermex_idle_timeout 600

# Cloud mode
export MSB_API_KEY=your_key_here
```

## Sandbox lifecycle

- **Start**: `connect_or_create` — reconnects to a running VM or boots a fresh one
- **Stop**: on session end, the VM is **stopped** (disk state preserved)
- **Restart**: next session automatically resumes the stopped VM
- **Destroy**: manual only — `msb sandbox rm hermes-<task_id>`

Background processes inside the VM are terminated when the VM stops.
