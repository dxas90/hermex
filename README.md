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

## Bot desktop (VNC screen for agents)

Hermes has a built-in bot screen feature that runs a full GUI desktop (TigerVNC + Xfce)
inside the sandbox and streams it to the gateway UI via an authenticated WebSocket —
no manually exposed ports required.

### Enable bot screen with hermex

The default image (`nousresearch/hermes-sandbox:desktop`) already includes
TigerVNC, Xfce, headed Chromium, and `cua-driver`. All you need is to tell Hermes
to run the desktop inside the hermex sandbox instead of on the host:

```bash
# Run the desktop inside the microVM (not on the gateway host)
hermes config set bot_desktop.placement terminal

# Optional: auto-start on first computer_use / headed browser call
hermes config set bot_desktop.auto_start true
```

Then manage it with:

```bash
hermes computer-use screen status    # check status
hermes computer-use screen start     # launch
hermes computer-use screen stop      # stop
hermes computer-use screen install   # install desktop packages (if using a custom image)
```

The screen is accessible through the Hermes gateway UI — no port forwarding needed.
Hermes bridges the RFB stream through its own authenticated WebSocket (`/api/display/ws`).

### Bot desktop config reference

| Config key (`bot_desktop.*`) | Default | Description |
|------------------------------|---------|-------------|
| `placement` | `auto` | `terminal` = inside microVM, `gateway` = on host |
| `auto_start` | `false` | Auto-launch on first `computer_use` / headed browser call |
| `geometry` | `1440x900` | Screen resolution |
| `idle_stop_minutes` | `30` | Auto-stop after N minutes idle (`0` = keep running) |
| `min_free_memory_mb` | `1536` | Refuse to start if free memory is below this |

### Custom desktop image

If you use a custom image that lacks the desktop packages, install them inside the sandbox:

```bash
hermes computer-use screen install -y
```

Or pre-bake them into your image (Debian/Ubuntu):

```bash
apt-get install -y tigervnc-standalone-server xfce4-panel xfwm4 xfdesktop4 \
  xfce4-settings xfce4-terminal dbus-x11 x11-xserver-utils x11-utils xauth \
  fonts-dejavu-core
```

Minimum memory recommendation: **1.5–2 GB** (Xvnc + Xfce ≈ 220 MB; headed Chromium adds 550 MB+ per page).

```bash
hermes config set terminal.hermex_memory 2048
```

### Port forwarding (optional)

`hermex_ports` is available for forwarding arbitrary ports from the microVM to the host
(e.g. a web server the agent starts). It is **not** needed for bot screen, which routes
through Hermes' own WebSocket bridge.

```bash
# Example: expose a dev server on port 3000
hermes config set terminal.hermex_ports "3000:3000"
```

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
