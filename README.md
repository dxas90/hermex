# hermex

MicroSandbox microVM terminal backend plugin for Hermes Agent.

Each Hermes session gets its own isolated Linux VM (via [MicroSandbox](https://docs.microsandbox.dev)).
The VM persists across sessions — disk state is preserved when a session ends and resumed on the next one.
Destruction is always explicit.

---

## Prerequisites

- **Hermes Agent ≥ 0.21.6**
- **MicroSandbox daemon** running locally (for local mode), or an `MSB_API_KEY` set (for cloud mode)

### Start the local MicroSandbox daemon

```bash
# Install the msb CLI (see https://docs.microsandbox.dev/getting-started/quickstart)
msb server start
```

The daemon must be running before Hermes opens a session with the hermex backend.
For cloud mode, skip the daemon and export `MSB_API_KEY` instead.

---

## Install

### From GitHub (recommended)

```bash
# Shorthand (owner/repo)
hermes plugins install dxas90/hermex

# Full Git URL
hermes plugins install https://github.com/dxas90/hermex

# Profile-specific install
hermes -p myprofile plugins install dxas90/hermex
```

Hermes fetches the plugin, installs the `microsandbox` Python SDK as a dependency,
and registers the backend automatically. No separate `pip install` needed.

### From a local directory (development)

```bash
# From the repo root
hermes plugins install .

# Or enable a directory you already have
hermes plugins enable hermex
```

---

## Activate

```bash
# Default profile
hermes config set terminal.backend hermex

# Specific profile
hermes -p myprofile config set terminal.backend hermex
```

---

## Verify

```bash
# List installed plugins
hermes plugins list

# Check backend health
hermes doctor
hermes -p myprofile doctor
```

A healthy hermex entry looks like:

```
✓  microsandbox SDK    (installed)
✓  MSB credentials     (no MSB_API_KEY — local daemon mode)
```

---

## Configuration reference

| Config key (`terminal.*`) | Env var | Default | Description |
|---------------------------|---------|---------|-------------|
| `hermex_image` | `MSB_IMAGE` | `nousresearch/hermes-sandbox:desktop` | Container image for new sandboxes |
| `hermex_idle_timeout` | — | `1800` | Idle timeout in seconds |
| `hermex_home` | `MSB_HOME` | — | msb home/data directory |
| `hermex_config_path` | `MSB_CONFIG_PATH` | — | Path to msb config file |
| `hermex_ports` | — | — | Host→guest port mappings (e.g. `6080:6080`) |
| — | `MSB_API_KEY` | — | Cloud API key (omit for local daemon mode) |
| — | `MSB_BACKEND` | — | Backend URL override |

> **Custom msb home**: the MicroSandbox Rust layer normally reads `MSB_HOME` /
> `MSB_CONFIG_PATH` at process startup. Because the Hermes gateway is long-lived,
> shell exports set after launch are ignored. Use the config keys instead — they are
> read from `config.yaml` at sandbox creation time and always take effect:
>
> ```bash
> # Recommended — survives gateway restarts
> hermes config set terminal.hermex_home /home/daniel/DATA/.microsandbox
> # or
> hermes config set terminal.hermex_config_path /home/daniel/.microsandbox/config.json
> ```

```bash
# Change the image
hermes config set terminal.hermex_image nousresearch/hermes-sandbox:desktop

# Change idle timeout (seconds)
hermes config set terminal.hermex_idle_timeout 3600

# Cloud mode
export MSB_API_KEY=your-key
```

---

## Sandbox lifecycle

| Event | What happens |
|-------|-------------|
| Session start | `connect_or_create` — resumes existing VM or boots a new one |
| Session end / idle reap | VM stopped; disk state preserved |
| Next session | Same VM resumed via `connect_or_create` |
| Manual destroy | `msb sandbox rm hermes-<task_id>` |

Sandbox names follow the pattern `hermes-<task_id>` so the same Hermes task always
reconnects to the same VM.

---

## VNC desktop for bots

Agents can interact with a full GUI desktop inside the sandbox.
MicroSandbox supports VNC via [TigerVNC + noVNC](https://docs.microsandbox.dev/how-to/development/vnc-desktop).

### Quick start

Configure hermex to use a desktop-capable image with the VNC port exposed:

```bash
# Point to an image that has VNC pre-installed, or build your own (see below)
hermes config set terminal.hermex_image debian:bookworm-slim
hermes config set terminal.hermex_ports "6080:6080"
hermes config set terminal.hermex_cpu 2
hermes config set terminal.hermex_memory 2048
```

The `hermex_ports` value is `host:guest` — multiple ports use comma separation:
`"6080:6080,8080:8080"`.

### Build a desktop image

Create a `Dockerfile` based on the MicroSandbox VNC recipe:

```dockerfile
FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      tigervnc-standalone-server novnc websockify \
      openbox lxqt-core xterm dbus-x11 \
    && rm -rf /var/lib/apt/lists/*

COPY start-vnc.sh /usr/local/bin/start-vnc.sh
RUN chmod +x /usr/local/bin/start-vnc.sh
```

`start-vnc.sh`:

```bash
#!/bin/bash
mkdir -p ~/.vnc
printf '#!/bin/sh\nopenbox &\n' > ~/.vnc/xstartup
chmod +x ~/.vnc/xstartup
# Start VNC on display :1, no password, listen only on localhost
vncserver :1 -geometry 1280x800 -depth 24 -SecurityTypes None \
           -rfbport 5901 -localhost yes &
# noVNC proxy: browser → localhost:6080 → VNC :5901
websockify --web /usr/share/novnc 6080 localhost:5901 &
wait
```

Build and push the image, then set `hermex_image` to it.

### Access the desktop

Once the sandbox is running and the VNC server inside has started:

```
http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=scale
```

> **Security**: VNC auth is disabled by default. The listener is bound to
> `127.0.0.1` only — keep it that way to avoid exposing an unauthenticated
> desktop to the network.

---



### Commands fail with `builtin: not found`

The Hermes session wrapper uses bash built-ins (`builtin cd`, `builtin printf`, etc.).
Make sure the sandbox image includes bash. The default image (`hermes-sandbox:desktop`)
does; custom images must have `/usr/bin/bash`.

### Backend not listed after install

```bash
hermes plugins list   # confirm hermex appears
hermes doctor         # check for setup issues
```

If the plugin appears but the backend is missing, check for import errors:

```bash
hermes -p myprofile logs errors
```

### Changes to plugin files don't take effect

The Hermes gateway process caches Python modules in memory. Editing plugin files on disk
has no effect until the gateway is restarted:

```bash
# Find and restart the gateway
pkill -f "hermes.*gateway"
# The supervisor will restart it automatically
```

After restart, re-open your Hermes session.

### Sandbox fails to start

```bash
# Check daemon is running (local mode)
msb server status

# View sandbox list
msb sandbox list

# View daemon logs
msb server logs
```

For cloud mode, verify `MSB_API_KEY` is exported and valid.

---

## Uninstall

```bash
hermes plugins uninstall hermex
hermes config unset terminal.backend
```

Existing sandboxes are not removed. To destroy them:

```bash
msb sandbox list
msb sandbox rm hermes-<task_id>
```
