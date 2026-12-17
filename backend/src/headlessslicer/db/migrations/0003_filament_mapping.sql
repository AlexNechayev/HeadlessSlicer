-- Spoolman filament -> Orca filament preset name (PRD F8). The key is "spoolman:<filament id>"
-- (or "name:<vendor>|<name>|<material>" when Spoolman gave no id). The preset is checked against
-- the active profile set at read time, so a mapping outliving its preset is reported as stale.
CREATE TABLE filament_mapping (
    key        TEXT PRIMARY KEY NOT NULL,
    preset     TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
