# Slicer profiles

HeadlessSlicer slices with the same OrcaSlicer presets as your desktop. You export a preset
bundle on the desktop and import it on the phone. Related: [install](install.md),
[upgrade](upgrade.md), [troubleshooting](troubleshooting.md).

Keep the desktop OrcaSlicer on the same version as the server (`HS_ORCA_VERSION`, default
2.4.2); different versions can slice differently.

## 1. Export from OrcaSlicer

On the desktop: **File -> Export -> Export Preset Bundle**, choose the **printer config
bundle**. The result is a `<printer name>.orca_printer` file (a ZIP) containing the printer
preset (already flattened) and every *user* filament and process preset compatible with it.
System presets are not included. Printer host settings (address, API key) are removed, so
nothing secret is in the file; configure Moonraker in the app instead.

Only presets compatible with that printer are exported: a user process or filament whose
`compatible_printers` names other printers is left out.

## 2. The vendor folder (custom vendors)

User presets are stored as differences from their parent, and the parent must be found on the
server. The pinned Orca's own vendor profiles are available there. If your printer's vendor
is **not shipped with Orca** (it came from the vendor's own download), the import fails with
`unresolved_inheritance` naming the missing vendor or preset. In that case also upload the
vendor folder as a ZIP:

1. Find Orca's data folder on the desktop (Orca has a "Show Configuration Folder" entry under Help; the `system/` folder is inside it; not verified for every OS).
2. Zip `system/<Vendor>.json` together with the folder `system/<Vendor>/`.
3. Give that ZIP as the optional **Vendor folder zip** on import.

Resolution order on the server: the uploaded vendor first, then the pinned Orca's bundled
profiles.

## 3. Import on the phone

Settings -> **Slicer profiles**: pick the `.orca_printer` file (and optionally the vendor ZIP),
tap import. You get a preview: printer, process and filament names, warnings, and a diff against
the active set. Nothing is active yet. Tap **Activate** to make it the active set. Previous
sets stay on disk, so re-importing an older bundle is the way back. A staged import that is
not activated is purged after 24 hours. The import is flattened on the server, so slices do not
depend on the desktop afterwards.

## 4. Defaults

In the same section, set the defaults the New Print Job sheet starts with: quality, supports,
brim, and infill percentage (a whole number, 0 to 100). They are kept in the browser (localStorage) on that device, not on the server, and can
be changed per job.

## 5. Spoolman to Orca filament mapping

The active spool and its remaining weight come from Spoolman via Moonraker, but slicing needs
an Orca filament preset. Settings -> **Filament mapping** shows each Spoolman filament with
a dropdown of the imported Orca filament presets, pre-selected with a suggestion where one
matches (marked "Suggested, not saved yet"). Choose a preset and tap **Save** (or **Use
suggestion**); a saved mapping can be removed. A mapping whose preset no longer exists after a
new import is shown as stale and must be chosen again. The section needs a connected printer
(Moonraker with Spoolman) and activated profiles. The mapping is kept in the app database.

Per job you can still override the filament with any imported filament preset.

## If an import fails

| Message | Cause |
| --- | --- |
| `invalid_bundle` | Not a printer bundle. Export a printer config bundle, not a single preset. |
| `invalid_vendor` | The vendor ZIP does not contain `<Vendor>.json` and `<Vendor>/`. |
| `unresolved_inheritance` | A parent preset is missing: add the vendor ZIP (section 2), or align the Orca versions. |
| `unsafe_archive` / `limit_exceeded` | ZIP with unsafe paths, or too large. |
