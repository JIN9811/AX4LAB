# Serial Communication Workspace

<img src="../../runtime/web/static/workspace_icons/serial.svg" width="72" alt="Serial Communication">

Open **Device Workspaces → Serial Communication** from AX4LAB on the server PC.
Each installed device module supplies its icon, fields, defaults and parser.

![Serial Communication with the QM100T module selected before connection](assets/screenshots/2026-12-22/serial.png)

The page lives at `/serial`. Use it to register an instrument and inspect its connection. For an active experiment, first check the [workcell](../concepts/workcell.md) and selected serial profile so another connection or manual request does not interfere.

## Connect and save

1. Select **Qmesys QM100T** or **CAS MWII Plus**.
2. Enter a profile name and select **New**.
3. Select a detected **Port**, review communication settings, then press **Set**.
4. Press **Connect**. **Read once** requests/waits for a new measurement; CAS also
   supports periodic requests with **Start polling**.

**Set** saves settings without connecting. If already connected, disconnect and
reconnect to apply changed settings. Profiles persist across refresh and restart.
After an explicit connection, eligible CAS and QM100T USB profiles can reconnect
when automatic restore is enabled and the device identity and settings revision
still match. A reused port name alone cannot identify a device. Disconnect to
clear restore intent. An idle CAS stream between requests is normal.
Use **Delete** to remove a disconnected profile, with confirmation.

For CAS, **Read once** sends one `P` request. If the device does not reply before
the timeout, it reports the timeout without automatically sending again. Press
**Read once** to retry; only **Start polling** enables periodic requests. UTM
reads remain passive and transmit no command.

## Review received CAS frames

`POST /api/serial/profiles/{profile_id}/mass-window` evaluates existing records
without sending a print request. Supply `session_id`, the saved `revision`, ordered
`tare` and `gross` arrays of 3–12 positive frame sequence numbers each and a
positive `tolerance_kg`. Keep both windows in one session with tare before gross.
A rejected evidence window returns a conflict. Review the captured frames and
session identity before resubmitting.

The CAS protocol does not identify a specimen. The response marks attribution
as `not_provided_by_protocol`. Analysis needs a separately reviewed source
binding to use net mass. See [Analysis](../../system/agents/analysis_agent.md).

## Record

Press **Start recording**, then **Stop recording** when finished. Downloads include
decoded CSV/JSONL, original received bytes, receive timing, transmitted requests
and metadata. Deleting a profile does not delete its recordings.

**Activity** shows recent connection changes and errors. Expand **Raw data** only
when inspecting packets; collapsing it does not stop reception or recording.
The QM100T display shows **Load**, **DISP1**, **DISP2** and **Load Range**. On the
installed device's `observed60` format, range codes `0 / 1 / 2 / 3` map to
`1000 / 2000 / 5000 / 10000 kgf`. The code changes with the device's range
selection; the capacity table is the operator-approved configuration, not a
capacity value transmitted directly by the instrument. Unknown codes show **—**.
POT is hidden; original bytes and decoded recording data are retained.

- **Measured · time**: a completed CAS single read, with a fixed host receive time.
  It stays visible until the next measurement; elapsed time alone does not dim it.
- **Receiving**: a recent measurement during UTM streaming or CAS polling.
- **No data**: connected but no valid measurement yet.
- **Stale**: continuous reception exceeded the configured age. A disconnected
  device is shown separately as **Disconnected**.
- **Incomplete** recording: inspect metadata for storage, queue or connection errors.

The port dropdown shows OS-detected ports—not a guarantee that an instrument is
responding. **Connect** checks access and ownership. A device already used by an
experiment or another application must not be opened again.

## Scope

On this page, each CAS measurement request sends `P`. The QM100T connection listens passively. This workspace cannot move the UTM, issue a zero or tare command, change an experiment or supply the test CSV.

The experiment's CAS transfer procedure separately checks zero, tare, gross mass and specimen identity. It can send a zero command on the reviewed empty pan. Passive QM100T readings provide displacement channels. A test result requires the matching instrument export.

## QM100T model

Select **3D model** in the Qmesys QM100T toolbar to open its measured UTM model.
The selected profile is carried into the page and back to communication. The
page reads existing serial measurements without opening a port. A valid fresh DISP2 sample can move the virtual crosshead using the bundled display reference. Invalid or stale readings leave the previous pose in place.
See [QM100T model and calibration hook](qm100t_model.md).

Use **Virtual Lab ↗ → Progress** to compare recorded mass and curves across runs. Check the run ID and specimen number again after switching views.

For dependency installation, module extension, protocol sources and API contracts,
see the [serial module reference](../../runtime/device_bridges/serial_communication/README.md).
