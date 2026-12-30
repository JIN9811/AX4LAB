# Printer Fleet Device Bridge Package

`module.MODULE.describe()` publishes the single installed `printer_fleet@1.0.0`
shared by referring Agent Packages, provider components, existing 3DP UI/API
and storage references. It never reads connection files or creates transports.

`printer_fleet` is one Device Bridge Package. The Bambu LAN adapter is internal to this package.

```text
device_bridges/printer_fleet/
  module.py                 # Declarative package/IDE contract
  bridge.py                 # Shared manager and existing Bambu runtime
  requirements.txt          # One dependency entry point
  providers/
    bambu.py                # Internal alias to the shared runtime
    bambu_autoejection.py   # File-only G-code transformer
    bambu-requirements.txt
```

`mcp_tools.printer_tools.register_printer_tools` still owns `printer.prepare`
and `device.health`; it calls the canonical fleet manager.
Provider selection, payloads, execution gates, artifact and connection paths are
unchanged. Bambu transport classes remain with the shared manager to preserve
existing global dependencies and monkeypatch behavior; this is package
consolidation, not a rewrite of the transport runtime.

The old `bambu_bridge`, `bambu_autoejection`, `bambu/bridge`,
`bambu/autoejection` imports are compatibility aliases to
the same canonical module objects. Their former requirements files forward
to the internal provider requirements. They do not register extra packages.

| Internal provider | Dependencies | External applications |
|---|---|---|
| Bambu | paho-mqtt, Pydantic; NumPy/trimesh for placement preflight | Configured slicer and ffmpeg |

In Runtime IDE, **Device Bridges** shows Agent Package → Device Bridge contracts.
Printer Fleet appears once; its declared legacy runtime ID resolves to that same
node. Open Printer Fleet to inspect its manager and printer fleet providers inside
the bridge. Both levels reuse the standard IDE canvas, ports and Inspector.
**Package Manager** is
separate: draft membership and Experimental Package import/export live there.
Use the existing `/printer` workspace for connection setup and device operations.

Experimental Package bindings are symbolic requirements. Configure credentials
through the existing printer UI. Removing a reference neither uninstalls the
bridge nor deletes its storage.

## X2D measured bed cooling

For an X2D print, select **Lower Bed** and **Wait for measured bed temperature ≤ 35 °C**.
The per-printer default and the harness's next-run settings use
`printer.autoejection` with `{"post_print_action":"lower_bed","monitored_park":true}`.
Older profiles default to off. Direct bridge callers can still override the
default with a top-level `monitored_park` flag. An explicit reviewed run setting
takes precedence. The X2D has finished an `M190 R35` wait above
40 °C. This option replaces that wait with a single programmed cooling hold
(`M400 U1`) before the two auxiliary fans switch off and before Z256. The
printer may report a pause while cooling. The bridge sends one resume for
the observed job when an independent fresh report confirms its task ID,
name, bed heater off and a measured bed temperature at or below 35 °C.
Supported reports are stage 5 with heaters off and no errors, or X2D stage 0
with the matching file-pause event 03008013, motor-controller status 32787,
and nozzle standby at 40 °C. Monitored jobs repeat the nozzle shutdown
after resume so the standby target does not persist through the park.

Keep the bridge running through cooling. A short-lived Python launcher can
call `manager.wait_for_monitored_park(profile_id)` after submitting its job.
The result `resume_sent` confirms a publish only. Use the printer's final
status to check completion. Shutting down the monitor ends automatic
release, and a new process will not adopt a pause from a previous process.
Standalone file preparation and existing-specimen positioning are unchanged.

### Reusing an installed purge-line trial

From `runtime`, run `python -m scripts.prepare_x2d_purge_line_trial --saved-side right`
or use `left`. This reads the workstation's `memory/lerobot/x2d-purge-only/preset.json`
and checks its zero-layer plate without uploading a file or moving equipment.
The same `saved_parts(side)` function exposes separate plate, start, finish,
cooling and motion settings. Use the plate and start settings only for the
purge-only test. A specimen print uses its own slice with **Keep purge line**
(`printer.profile` setting `preserve_purge_line`, per printer or for the next run)
and may reuse the independent finish and cooling settings. Combine
`parts["finish"] | parts["cooling"]` for the scoped printer settings.
Direct callers can keep passing the cooling flag separately.
Use the saved task ID for a standalone MTC call or **During GraspNet**.
See [contact motion](../lerobot/providers/rebot/runtime/docs/contact-motion.md).
