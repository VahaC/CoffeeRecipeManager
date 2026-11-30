# Changelog

All notable changes to Coffee Recipe Manager are documented here.

---

## [0.5.0] — 2026-11-30

Brewing reliability, a new step editor, fault policy settings, runtime texts in the
Home Assistant language and a dashboard card that ships with the integration: brew,
follow the steps and edit recipes without leaving the dashboard.

### Upgrade notes

- **Stricter step validation** — a step with an unknown key (a typo such as `drnk`), a
  step that does nothing (no drink and no switch with a count of at least 1) or a switch
  id that is not `switch.<object_id>` now makes the whole recipe invalid. Such a recipe
  is skipped, kept in the file unchanged and listed under **Settings → Repairs**. A
  recipe that loaded in 0.4.0 can show up as invalid after the upgrade.
- **Fault repeats are limited to 3 by default** — in 0.4.0 a drink or switch run
  interrupted by a fault was repeated without limit. Set **Maximum repeats after
  faults** to `0` in Machine settings to keep the old behaviour.
- **Failure reasons follow the Home Assistant language** — the status sensor's `error`
  attribute, the `reason` of the `coffee_recipe_manager_recipe_failed` event and the
  logbook are in Ukrainian on a Ukrainian instance. Reasons now quote names with double
  quotes (`Drink "Latte" not found ...`). Automations that match the reason text need
  updating.
- **Recipes-file problems moved to Repairs** — an unreadable file or invalid recipes
  are reported as Repairs issues instead of a persistent notification. The old
  notification is removed on the first start.
- **A busy or offline machine fails differently** — a recipe now waits for a drink
  started on the machine itself to finish, and fails at once when the machine's
  entities are unavailable (see Fixed).
- **Brew Selected Recipe raises an error** when there is no recipe to brew instead of
  doing nothing.
- **Starting the running recipe again is refused** — pressing Brew or calling
  `brew_recipe` for the recipe that is already running or paused raises an error. In
  0.4.0 it restarted the recipe. Starting a different recipe still replaces the
  current one.
- Service names in Developer Tools are now sentence case ("Brew recipe"), taken from
  the translations.
- **The integration now depends on `http`** and is set up after `frontend`: it serves
  the dashboard card's JavaScript file at `/coffee_recipe_manager/coffee-recipe-card.js`
  and loads it into the frontend. Both are part of a default Home Assistant
  installation, so there is nothing to configure. If the card cannot be registered, an
  error is logged and the rest of the integration works as before.
- **Reload the browser after the update** — after the restart, reload open browser tabs
  and restart the companion app; a page opened before the restart may not have the
  card yet. No Lovelace resource has to be added, also for dashboards in YAML mode.

### Fixed

- **No second brew after a fault** — a drink that finished at the same moment a fault
  sensor turned on was brewed again once the fault cleared. A completed drink now
  counts as done; the fault is handled before the next action.
- **A fault blip no longer repeats a drink the machine kept pouring** — if the start
  switch is still ON when the fault clears, the recipe waits for that drink or switch
  run to finish instead of starting it again, and no repeat is counted.
- **Unavailable double switch** — a drink step fails at once instead of silently
  brewing the wrong portion; if the configured double switch no longer exists, steps
  that ask for a double fail.
- **Abort that coincides with a failure** ends cleanly as aborted, without a failure
  notification.
- **A busy machine is no longer taken for our own step** — if the start switch is
  already ON when an action is about to start (a drink started on the machine, or a
  drink still pouring after an abort), the recipe waits for it to finish instead of
  counting that cycle as its own step. If the machine stays busy longer than the step
  timeout, the recipe fails with a "still busy" reason.
- **Offline machine fails at once** — when an entity the next action needs (drink
  select, start switch or the auxiliary switch) is unavailable or has no state, the
  recipe fails right away with a "Machine is offline" reason instead of waiting for the
  step timeout.
- **Drink selection is confirmed** — after selecting a drink the integration waits up
  to 10 s until the select entity shows it. Otherwise the recipe fails and Start is
  not pressed.
- **Hand edits of the recipes file are no longer lost** — before every write, and when
  **Manage recipes** is opened, the integration checks whether the file changed on disk
  and reloads it first. A hand edit that breaks the file blocks the write, so nothing is
  overwritten. Edits are detected by the file's content, and a file that suddenly holds
  no recipes is read again after half a second, so an editor caught in the middle of
  saving does not wipe the other recipes.
- **Editing a step keeps its other switches** — switches a step uses that are not in the
  configured **Auxiliary switches** list were dropped silently. They are now shown in the
  step form; set the count to 0 to remove one.
- **Broken file reported up front** — an unreadable recipes file is reported when
  **Manage recipes** is opened, not after a whole recipe was typed in. Adding a recipe
  whose key is used by an invalid recipe kept in the file is refused.
- **Labels for all auxiliary switch fields** — fields beyond the 10th had no label. Up to
  20 auxiliary switches are supported, all labelled; setup refuses more.
- **Abort clears the old error text** — after an abort the status sensor's `error`
  attribute is empty.
- **Select Recipe keeps the selection by key** — renaming the selected recipe keeps it
  selected, and two recipes with the same name are shown as `Name (key)` so both can be
  picked.
- **Brew Selected Recipe** shows an error when there is nothing to brew (it used to do
  nothing).
- The link in the header of a generated recipes file pointed to a non-existent
  repository.

### Added

- **Fault policy** — two new settings in setup (Fault sensors step) and in Machine
  settings: **When a fault interrupts a drink or switch** (repeat it, skip it and go on,
  or stop the recipe) and **Maximum repeats after faults** (default 3, 0 = unlimited).
  A fault that is already active before an action starts only pauses the recipe and is
  not counted as a repeat.
- **Step overview in the recipe editor** — after the name and description you see the
  list of steps and choose **Save recipe**, **Add a step at the end**, or edit, delete,
  move up or move down the selected step. Nothing is written until you save, and steps
  you do not open are saved exactly as they were.
- **Notification service dropdown** — lists the registered `notify.*` services; a
  custom value can still be typed.
- **Last Brew** (timestamp, attribute `recipe`) and **Total Brews** sensors.
- `recipe_key` attribute on Select Recipe (the key of the selected recipe) and on the
  status sensor (the key of the recipe that is running or paused on a fault, empty in
  every other state).
- `coffee_recipe_manager_recipe_aborted` event (also in the logbook); every event now
  also carries `recipe_key`.
- **Repairs issues** for an unreadable recipes file and for invalid recipes. They are
  kept in sync with the file and removed once the problem is fixed.
- **Diagnostics** download for the config entry (settings with the notify service
  redacted, recipes, recipes-file problems, executor state, brew statistics, machine
  entity states).
- **Runtime texts in the Home Assistant language** (English, Ukrainian): notifications,
  failure reasons, logbook lines, service errors, service names and descriptions.
  Entity names and the status sensor's states are translated too; entity IDs are
  unchanged.
- **Scheduled brewing blueprint**
  (`blueprints/automation/coffee_recipe_manager/scheduled_brew.yaml`): recipe key, time,
  days of the week and an optional extra condition. It replaces the built-in scheduler
  planned in the roadmap.
- **Coffee Recipe Card** (`type: custom:coffee-recipe-card`) — a Lovelace card that is
  installed with the integration and registered automatically. It appears in the card
  picker as "Coffee Recipe Card" and has a visual editor. It finds the integration's
  entities by itself, so it has no entity options.
- **Three card layouts** — `compact` (one row with the selected recipe and one brew
  button), `list` (default: every recipe with its own brew button, brew counts, last
  brew and total) and `barista` (a progress ring, a big brew button and one tile per
  recipe).
- **Live state in the card** — Ready, Brewing (step, current drink or switch, elapsed
  time, progress), Paused (with the fault that is on), Error (the failure reason, with a
  Dismiss button), Done (for 10 minutes after a recipe completed) and Offline (the drink
  select or the start switch is unavailable; brewing is disabled; it is shown instead of
  Done). The elapsed time counts from the start of the run and keeps counting through a
  fault pause. A fault sensor that is on and problems with the recipes file are shown as
  notices.
- **The card survives a reload of the integration** — after saving the integration's
  settings the card keeps showing the last data for up to 8 seconds instead of "not set
  up", and an open recipe form is not disturbed.
- **Recipes tab in the card** — create, edit, copy and delete recipes: name, multi-line
  description, drink, double portion, a counter per auxiliary switch, time limit, and
  steps that can be added, removed and reordered. A multi-line description written in
  the YAML file is kept as it is unless you change it. Without a configured drink list
  the drinks follow the machine's drink select. It writes to the same recipes file
  with the same validation rules as the options flow and the services. A new recipe
  whose generated key already exists is refused instead of overwriting the existing
  recipe. Hide the tab with `show_recipes_tab: false`.
- **Card options** — `layout`, `title`, `sort` (`most_brewed`, `name`, `file`),
  `show_recipes_tab`, `confirm_brew` (ask before brewing) and `accent_color` (coffee
  copper by default, `theme` for the theme's primary colour, or any CSS colour).
- **Shared selection** — the recipe selected in the compact and barista layouts is the
  Select Recipe entity, so the device page and other dashboards follow it.
- **English and Ukrainian card texts**, following the language of the Home Assistant
  profile; light and dark themes.
- **Developer harness for the card** (`dev/card-harness.html`) — runs the three layouts
  against a simulated Home Assistant and machine in a plain browser page: languages,
  themes, card options, faults, an offline machine, recipes-file problems, reconnects
  and reloads of the integration.
- CI runs the tests against the minimum supported Home Assistant (2026.3.x) and the
  current one, with a 90% coverage gate; Dependabot keeps actions and test requirements
  up to date. A test checks that the version in the card's file equals the manifest
  version. Test suite: 314 tests.

### Changed

- **Pause notification says what happens next** — it names the fault and, according to
  the fault policy, whether a drink or switch run the machine stopped will be repeated
  (with the repeat count) or skipped, and the time limit. It is removed when the recipe
  resumes, completes or is aborted; the "resumed" message goes to the mobile push only.
  A failure notification stays until you dismiss it or the next recipe starts.
- **Name taken while adding a recipe** — when a new recipe's name is taken in the file
  while you are entering its steps, the editor asks for another name and keeps the
  steps instead of closing. The key is checked once more at the moment of writing, so a
  recipe that took it in the meantime (a hand edit, the card) is never overwritten.
- Workflows run on pushes to `main` and on pull requests only.
- `iot_class` is `calculated`; the manifest declares `dependencies: ["http"]` and
  `after_dependencies: ["frontend"]`.
- The duplicate `icon.png` / `icon@2x.png` in the integration folder were removed; the
  images in `brand/` are used.
- The unused `machine_work_state` constant was removed.

---

## [0.4.0] — 2026-11-30

Reliability and data-safety release. Service calls that used to fail silently now
raise errors, so automations relying on the old behaviour will see failures.

### Fixed

- **Saving a recipe no longer wipes machine settings** — adding, editing or deleting a
  recipe in the options flow replaced all stored options with an empty set, and
  "Machine settings" and "Available drinks" overwrote each other. Settings pages now
  merge into the existing options and recipe actions leave them untouched (and no
  longer reload the integration, which used to abort a running recipe).
- **Recipes file is never destroyed** — a YAML file that fails to parse is not
  overwritten: saving is refused until the file is fixed and reloaded. Recipes that
  fail validation stay in the file instead of being dropped by the next save. Writes
  are atomic, and a one-time `<file>.bak` copy is made before the integration first
  rewrites the file.
- **Non-Latin recipe names** — keys are now transliterated (`Ранкова кава` →
  `rankova_kava`). Previously every Cyrillic name produced an empty key, so such
  recipes overwrote each other. Adding a recipe whose key already exists is refused
  in the UI.
- **Two recipes running at once** — starting a recipe while another was paused on a
  fault left both running. Any unfinished run is now stopped first, and concurrent
  brew/abort calls are serialised.
- **Abort is honoured before every machine command** — a recipe aborted during the
  settle pause no longer presses Start afterwards.
- **Drink steps use the ON → OFF completion model** — the listener is registered
  before Start is pressed and a step completes only after the start switch is seen
  going ON and then OFF; an `unavailable → off` change no longer counts.
- **`add_recipe` service accepts switch steps** — `switch_counts` and the legacy
  `switch` / `switches` formats were rejected by the service schema.
- File I/O no longer blocks the Home Assistant event loop.
- Setup error `entity_not_found` now has a translation; optional entity fields can be
  left empty in "Machine settings".
- Documentation and issue tracker links in the manifest point to the real repository.
- **A paused recipe no longer resumes when a fault sensor goes unavailable** — only an
  explicit `off` from every sensor that reported the fault counts as "fault cleared".
  If the machine drops off the network during the pause, the recipe stays paused
  (until **Max fault wait** runs out) instead of sending commands to an offline machine.
- **Renaming a recipe keeps its brew count** — counts are stored by recipe key; the
  `brew_count` attribute still shows recipe names. Existing counts are converted
  automatically on the first start.

### Added

- **Max fault wait** option (minutes, default 30, 0 = wait forever) — if a fault is not
  cleared in time the recipe fails with a notification instead of waiting forever.
- `list_recipes` and `get_recipe` can return response data (`response_variable`).
- `add_recipe` takes an optional explicit `key`.
- The manifest declares the integration category (`appliances_cleaning.cooking`).
- The selected recipe survives restarts and reloads.
- A notification lists problems found in the recipes file on startup and reload.
- Recipe started / completed entries in the logbook.
- Ukrainian UI translation.
- Test suite (118 tests) and GitHub Actions for hassfest, HACS, ruff and pytest.

### Changed

- New integration icon: a cup seen from above inside a three-step progress ring,
  readable at small sizes on both light and dark themes.
- `brew_recipe`, `delete_recipe`, `get_recipe` and `add_recipe` raise an error for an
  unknown recipe key or invalid data instead of only logging it.
- The unused work state sensor field is removed from setup and options.
- Default step timeout is 300 s everywhere.
- "View Selected Recipe" and "Edit Recipes" buttons moved to the diagnostic /
  configuration sections of the device page (entity IDs unchanged).
- `hacs.json` requires Home Assistant 2026.3.0 or newer.

---

## [0.3.20] — 2026-03-05

### Added

- **Error reason in activity log** — when the recipe status changes to `error`, Home
  Assistant's logbook now shows a second entry right beneath the state change with the
  full reason (e.g. *"recipe 'CaffeLatte' failed at step 2: Timeout after 300 s
  waiting for machine to finish"*). Implemented via a new `logbook.py` platform that
  describes the existing `coffee_recipe_manager_recipe_failed` bus event.

---

## [0.3.19] — 2026-03-04

### Added

- **Brand logo images** — added `logo.png` and `logo@2x.png` to the brand folder,
  generated from the existing integration icons to satisfy HACS branding requirements.

---

## [0.3.18] — 2026-02-25

### Fixed

- **Drink is now brewed before auxiliary switch actions in a combined step** —
  Previously, when a recipe step contained both a `drink` and `switch_counts`
  (or `switches` / `switch`) fields, the auxiliary switch actions were executed
  first and only then the main drink was brewed. This caused incorrect behaviour
  for recipes such as `CaffeLatte + Double Hotmilk`, where hot-milk frothing ran
  before the espresso shot.

  The execution order inside `_execute_step` has been corrected: the drink is
  always brewed first (select option → set double → start → wait for completion),
  and only after a successful completion are the switch steps executed in sequence.
  Fault handling and abort support are preserved for both phases.

---

## [0.3.17] — 2026-02-24

### Added

- **Edit Recipes button** (`button.coffee_recipe_edit_recipes`) — pressing this button
  from the device Controls card sends a persistent HA notification that contains a
  clickable deep-link directly to the integration’s configuration page
  (`/config/integrations/integration/coffee_recipe_manager`). From there you can
  add, edit or delete recipes in one tap without navigating away from the dashboard
  manually.

  For dashboards that support Lovelace navigate actions, a zero-backend alternative
  is documented in the README:
  ```yaml
  type: button
  name: Edit Recipes
  icon: mdi:pencil-box
  tap_action:
    action: navigate
    navigation_path: /config/integrations/integration/coffee_recipe_manager
  ```

### Fixed

- **Recipe display: `drink: none` no longer shown as \u201c☕ none\u201d** — steps where the drink
  field is set to the sentinel value `none` (switch-only steps) now render without
  a drink line in both the *View Selected Recipe* notification and the `get_recipe`
  service output. The `list_recipes` service no longer raises `KeyError` on
  switch-only steps.

---

## [0.3.16] — 2026-02-24

### Fixed

- **Auxiliary switch repeat count now executes correctly for all switch types** —
  This release resolves the complete chain of issues that prevented `switch_counts`
  from reliably activating a switch more than once (e.g. `hotwaterdispensing: 2`).

  **Root causes identified and fixed:**

  1. *Race condition on fast/momentary switches* — momentary switches complete an
     ON→OFF cycle in under a second. If the state-change listener was registered
     after `turn_on` was called, both events were missed and only the first of N
     runs ever succeeded.  
     **Fix (v0.3.7):** `_run_switch_once` helper registers the listener *before*
     calling `turn_on`.

  2. *Inter-run sleep too short* — a fixed 1-second pause between repeat runs was
     shorter than the actual machine cycle, so subsequent `turn_on` commands were
     ignored.  
     **Fix (v0.3.9 → v0.3.15):** inter-run pause increased progressively; final
     value is a fixed **5-second settle pause** to ensure the machine is fully
     ready before the next activation.

  3. *Wrong completion signal* — originally the code waited only for the aux switch
     itself to go OFF. For machines that keep the aux switch ON during operation and
     signal completion via `machine_start_switch`, this never fired.  
     **Fix (v0.3.12):** completion is now detected by watching `machine_start_switch`.

  4. *False completion on idle state* — if both `aux` and `machine_start_switch`
     were already OFF when the step started (idle state), the done-event fired
     immediately before `turn_on`, causing the run to return `"ok"` without
     activating the machine.  
     **Fix (v0.3.14):** state tracking uses an `"unknown" → "on" → "done"` model.
     Only an observed ON→OFF transition counts as completion; idle-OFF at startup is
     ignored.

  5. *Single-entity done condition* — using EITHER aux OR machine_start going OFF as
     the completion signal led to spurious completions if one entity reset before the
     machine cycle was fully done.  
     **Fix (v0.3.13):** done-event fires only when **both** `aux_switch` AND
     `machine_start_switch` have completed an ON→OFF transition.

- **Diagnostic `[CRM]` log statements demoted from WARNING to DEBUG** — temporary
  warning-level diagnostic logs added in v0.3.10 for troubleshooting are now at
  DEBUG level and will no longer appear in default HA logs.

---

## [0.3.15] — 2026-02-24 *(beta)*

### Changed
- Inter-run settle pause between `switch_counts` repeat runs increased from 3s to **5s**.

---

## [0.3.14] — 2026-02-24 *(beta)*

### Fixed
- Auxiliary switch repeat runs returned immediately without activating the machine
  when both `aux_switch` and `machine_start_switch` were already OFF at step start
  (idle state). Fixed by tracking state as `unknown → on → done`; only an
  observed ON→OFF transition marks an entity as complete.
- Inter-run settle pause changed from `max(1, timeout - elapsed)` to a fixed 3s.

---

## [0.3.13] — 2026-02-24 *(beta)*

### Fixed
- Done-event fired as soon as *either* `aux_switch` or `machine_start_switch` went OFF,
  causing early completion. Fixed to require *both* entities to complete an ON→OFF
  transition before signalling done.

---

## [0.3.12] — 2026-02-24 *(beta)*

### Fixed
- `_run_switch_once` completion logic rewritten to watch `machine_start_switch`
  (the machine's own cycle-complete signal) instead of relying solely on the aux
  switch state, which may stay ON throughout the operation.
- `_wait_for_completion` updated with the same Stage 1 (5s min) / Stage 2 (timeout)
  two-phase wait logic for consistency.

---

## [0.3.11] — 2026-02-24 *(beta)*

### Fixed
- Stage 2 timeout increased by a 10-second buffer over the recipe's `timeout` value
  to prevent a race condition where the machine kept the aux switch ON for exactly
  `timeout` seconds.

---

## [0.3.10] — 2026-02-24 *(beta)*

### Added
- Temporary `[CRM]` WARNING-level diagnostic log statements added throughout the
  auxiliary switch repeat execution path to collect detailed timing and state data
  from live runs.

---

## [0.3.9] — 2026-02-24 *(beta)*

### Fixed
- **Auxiliary switch: second (and subsequent) repeat runs not executing** —
  momentary switches (e.g. `hotwaterdispensing`) return ON→OFF in under a
  second, so `_run_switch_once` returned immediately and the hard-coded 1-second
  inter-run sleep expired while the machine was still physically dispensing,
  causing the machine to ignore the next `turn_on` command.
  Fixed by tracking actual elapsed time in `_run_switch_once` and sleeping for
  `max(1, timeout − elapsed)` between runs, so the total cycle time equals the
  step's `timeout` for both momentary and state-based switches.

---

## [0.3.8] — 2026-02-24

### Bug Fixes

- **Fix: changing Drink to “None” in the recipe step UI had no effect** —
  The `— None —` drink option used `value=""` (empty string) which HA's
  `SelectSelector` does not accept as a valid submitted value — the form
  either rejected it or silently substituted the previous selection, so the
  recipe was never saved to YAML. Fixed by using the sentinel value `"none"`
  instead. The handler converts `"none"` → no drink field in the saved step.
  Prefill also maps a missing/empty drink to `"none"` so the dropdown shows
  `— None —` correctly when re-editing a switch-only step.

---

## [0.3.7] — 2026-02-24

### Bug Fixes

- **Fix: auxiliary switch repeat count — machine ran only N=1 instead of N** —
  Root cause: the state change listener for switch completion was registered
  **after** `turn_on` was called. If the machine acknowledged and completed the
  command faster than HA could attach the listener (common with fast-dispensing
  switches), the ON+OFF events were both missed. The listener would then wait
  in Stage 1 until `DEFAULT_START_TIMEOUT` (30s), fail, and stop the recipe —
  meaning only the first run ever succeeded.

  Fix: extracted a new `_run_switch_once` helper that registers the state listener
  **before** calling `turn_on`. Handles all edge cases:
  - Normal: ON → OFF sequence fully captured
  - Fast complete: switch cycles ON→OFF before Stage 2 (returned as "ok" in Stage 1)
  - Retroactive: only OFF event captured (ON was too fast), treated as fast-complete
  - Fault handling and abort event monitored throughout

  A 1-second inter-run sleep is retained to give the machine time to settle
  between successive activations.

---

## [0.3.6] — 2026-02-24

### Bug Fixes

- **View Selected Recipe + `get_recipe` service show all step types** —
  Previously the notification only rendered drink steps and would crash
  (`KeyError: 'drink'`) on switch-only steps. Now all formats are supported:
  - `switch_counts: {entity_id: N}` — shows the entity friendly name + repeat
    count (e.g. *Coffee Machine Milkfrothing ×1*)
  - Legacy `switches: [...]` and `switch: entity_id` formats
  - Combined drink + switch steps in one step
  Friendly names are resolved from `hass.states` at render time.

---

## [0.3.5] — 2026-02-24

### Bug Fixes

- **Auxiliary switch field labels now show friendly names** — The label
  of each switch count field (previously `Switch 0 (×)`, `Switch 1 (×)`, etc.)
  is now the entity's **friendly name** directly, e.g.
  `Coffee Machine Milkfrothing (×)`. Uses the same `description_placeholders`
  mechanism as the `data_description` hint below each field.

---

## [0.3.4] — 2026-02-24

### Bug Fixes

- **Auxiliary switch labels now show friendly names** — The per-switch count
  fields in the recipe step form (`Switch 0 (×)`, `Switch 1 (×)`, etc.) now
  display the entity's **friendly name** as a description below each field
  (e.g. "Coffee Machine Milkfrothing") instead of the anonymous index.
  The friendly name is taken from `hass.states` at form-render time;
  if the entity is not yet loaded, the entity ID's last segment is prettified
  as a fallback.

---

## [0.3.3] — 2026-02-24

### Improvements

- **Auxiliary switches moved to machine settings** — The list of auxiliary
  switches (milk frothing, hot water dispensing, espresso shot, etc.) is now
  configured once in **Machine Settings** (and during initial setup), and stored
  as `auxiliary_switches`. Individual recipe steps automatically show a count
  field for each configured auxiliary switch.

- **Recipe step UI redesigned** — The `Step type` selector has been removed.
  Each step now shows:
  - A **Drink** dropdown (with a `— None —` option to skip the drink action).
  - A **Double portion** toggle.
  - One **× count** number field per configured auxiliary switch (0 = skip,
    1–10 = repeat that many times). This replaces the old multi-entity picker and
    removes the confusion of the `Step type` toggle.
  - Steps can have a drink, switches, or both in a single form submission.

- **Per-switch repeat count** — Auxiliary switches can now be run multiple times
  in a single step (e.g. milk frothing × 2). Each run goes through the full
  fault-monitoring and retry loop individually.

- **Executor: `switch_counts` format** — Steps saved through the new UI use
  `switch_counts: {entity_id: N}`. Backward compatibility is kept for the old
  `switch: "entity_id"` and `switches: [...]` YAML formats.

---

## [0.3.2] — 2026-02-24

### Improvements

- **Switch entity dropdown in the recipe UI** — The `switch_entities` field in
  the recipe step form is now a proper **entity selector** (dropdown) rather than
  a plain text input. Entities are filtered to domain `switch`, so only relevant
  switches appear in the list.

- **Multiple switches per step** — The switch step now supports selecting
  **multiple switch entities** from the UI (or via `switches: [...]` in YAML).
  Switches are executed sequentially within the step, each with full fault
  monitoring and retry-on-fault-clear. The old single-entity `switch:` field
  in YAML remains supported for backward compatibility.

- **Fix: raw field labels in the step form** — Field keys `step_type` and
  `switch_entity` were displayed as raw identifiers instead of their translated
  labels. Translation strings have been cleaned up and the field renamed to
  `switch_entities` to match the new multi-select behaviour.

---

## [0.3.1] — 2026-02-24

### Improvements

- **Switch steps available in the UI** — The recipe step form now includes a
  **Step type** selector (`Drink` / `Switch`). When `Switch` is selected, a
  plain text field accepts any switch entity ID (e.g.
  `switch.coffee_machine_milkfrothing`, `switch.coffee_machine_hotwaterdispensing`,
  `switch.coffee_machine_espressoshot`). The entity is validated against
  `hass.states` before the step is saved — a descriptive inline error is shown
  if the entity is not found. The existing drink/double/timeout fields remain
  unchanged for `Drink` steps.

  Both **Add recipe** and **Edit recipe** flows support the new step type,
  including correct pre-filling when editing an existing switch step.

---

## [0.3.0] — 2026-02-24

### New Features

- **Direct switch steps in recipes** — Recipe steps can now activate a specific
  switch entity directly, without going through the drink select flow. This
  enables full control over auxiliary machine functions:

  ```yaml
  steps:
    - switch: switch.coffee_machine_milkfrothing
      timeout: 60
    - drink: Espresso
      double: true
      timeout: 180
    - switch: switch.coffee_machine_espressoshot
      timeout: 120
  ```

  Supported fields for a switch step:
  | Field | Required | Default | Description |
  |-------|----------|---------|-------------|
  | `switch` | ✅ | — | Full entity ID of the switch to activate |
  | `timeout` | ❌ | 300 s | Max time to wait for the switch to turn OFF |

  The executor turns the switch ON and waits for it to turn OFF using the same
  two-stage completion logic as drink steps, including fault monitoring and
  retry-on-fault-clear. If the entity is not found, the recipe fails
  immediately with a descriptive notification.

### Improvements

- **Brew completion now tracked via start switch** — `_wait_for_completion`
  previously monitored the `machine_work_state` sensor (standby ↔ non-standby
  transitions). It now tracks the `machine_start_switch` entity (OFF → ON →
  OFF cycle) instead.

  This is more reliable because:
  - The start switch is a first-class HA entity that changes state atomically.
  - It does not depend on polling intervals of a sensor.
  - Works uniformly for both drink steps and the new direct switch steps.

  Stage 1 waits for the tracked switch to turn **ON** (brew confirmed started).
  Stage 2 waits for it to turn **OFF** (brew finished). Fast-dispensing drinks
  that complete before HA polls the ON state are still handled correctly — if
  only the ON→OFF transition is observed, the step is immediately marked done.

- **Context-aware timeout error messages** — When Stage 1 times out, the error
  message now distinguishes between the main start switch (hints at a possible
  drink name mismatch) and a recipe-level switch entity (hints at a wrong
  entity ID).

---

## [0.2.4] — 2026-02-19

### Bug Fixes

- **Recipe failed immediately on step 2 with "Option X is not valid"** —
  When a recipe used a drink name with different capitalisation than the
  machine's select entity (e.g. `HotMilk` in the recipe vs `Hotmilk` on
  the machine), HA raised `ServiceValidationError` on the very first service
  call of that step, causing an immediate recipe failure.

  The executor now resolves drink names against the machine's select entity
  options before calling the service:
  - **Exact match** → used as-is.
  - **Case-insensitive match** → the correctly-cased option is used and a
    `WARNING` is logged advising the user to update the recipe.
  - **No match at all** → recipe fails immediately with a clear notification
    listing all valid options.

- **`machine_double_switch` not truly optional** — Initial config flow was
  pre-filling the double switch field with a default entity id, so users who
  left it blank still ended up with a potentially non-existent entity in
  their config. Now the field starts empty; empty/missing values are
  normalised to `None` before reaching the executor. The executor also
  validates entity existence via `hass.states.get()` before calling the
  switch service and logs a warning instead of failing silently.

- **Diagnostic: machine ignored start command** — If the machine never
  leaves standby within `DEFAULT_START_TIMEOUT` (15 s) after the start
  switch is turned on, the executor now calls `_fail()` with a message that
  shows the current select option value — making it easy to spot an invalid
  drink name even without debug logging enabled.

### Improvements

- **Detailed debug logging in `_wait_for_completion`** — Every `work_state`
  transition (old → new), stage entry/exit, and the current state at entry
  are now logged at `DEBUG` level. Enable with:
  ```yaml
  logger:
    logs:
      custom_components.coffee_recipe_manager: debug
  ```

---

## [0.2.3] — 2026-02-19

### Bug Fixes

- **Premature recipe completion** — After the start command was issued the
  executor immediately checked whether the machine was in standby. Because the
  machine had not yet transitioned out of standby, this check returned `"ok"`
  instantly and the recipe was marked as completed within seconds, without
  actually waiting for the drink to be prepared.

- **Subsequent steps skipped** — As a direct consequence of the above, in
  multi-step recipes (e.g. *LatteMacchiato → HotMilk*) all steps after the
  first were dispatched to the machine while it was still brewing. The commands
  were silently ignored by the machine, so only the first drink was made.

### How It Was Fixed

`RecipeExecutor._wait_for_completion` was rewritten with a **two-stage**
monitoring approach:

| Stage | Waits for | Timeout |
|-------|-----------|---------|
| 1 | Machine **leaves** standby — confirms the brew actually started | `DEFAULT_START_TIMEOUT` (15 s) |
| 2 | Machine **returns** to standby — confirms the brew finished | per-step `timeout` (default 300 s) |

A new constant `DEFAULT_START_TIMEOUT = 15` was added to `const.py`.

---

## [0.2.2] — 2026-02-15

- HACS: restore `icon.png` and `icon@2x.png`.

## [0.2.1] — 2026-02-15

- HACS: add icon reference in `hacs.json`, update features list.

## [0.2.0] — 2026-02-13

- Richer `sensor.recipe_status` attributes (`current_step_drink`,
  `current_step`, `total_steps`, `last_recipe`, `last_completed_at`,
  `brew_count`).
- Persistent brew statistics (survive HA restarts).
- Drink validation when saving a recipe via UI.

## [0.1.1] — earlier

- Add `view_selected_recipe` button entity.

## [0.1.0] — earlier

- Initial release: `brew_recipe` / `abort_recipe` services, step execution,
  fault monitoring, persistent notifications.


### Bug Fixes

- **Premature recipe completion** — After the start command was issued the
  executor immediately checked whether the machine was in standby. Because the
  machine had not yet transitioned out of standby, this check returned `"ok"`
  instantly and the recipe was marked as completed within seconds, without
  actually waiting for the drink to be prepared.

- **Subsequent steps skipped** — As a direct consequence of the above, in
  multi-step recipes (e.g. *LatteMacchiato → Hotmilk*) all steps after the
  first were dispatched to the machine while it was still brewing. The commands
  were silently ignored by the machine, so only the first drink was made.

### How It Was Fixed

`RecipeExecutor._wait_for_completion` was rewritten with a **two-stage**
monitoring approach:

| Stage | Waits for | Timeout |
|-------|-----------|---------|
| 1 | Machine **leaves** standby — confirms the brew actually started | `DEFAULT_START_TIMEOUT` (15 s) |
| 2 | Machine **returns** to standby — confirms the brew finished | per-step `timeout` (default 300 s) |

The `done_event` is now only set when the machine state changes
`working → standby`, not when it is already in standby at the moment the
method is entered.

If the machine never leaves standby within the Stage 1 window (e.g. instant
command or a missed transition), a warning is logged and the step is treated as
completed — preserving backward compatibility.

A new constant `DEFAULT_START_TIMEOUT = 15` was added to `const.py`.

---

## [0.2.2] — 2026-02-15

- HACS: restore `icon.png` and `icon@2x.png`.

## [0.2.1] — 2026-02-15

- HACS: add icon reference in `hacs.json`, update features list.

## [0.2.0] — 2026-02-13

- Richer `sensor.recipe_status` attributes (`current_step_drink`,
  `current_step`, `total_steps`, `last_recipe`, `last_completed_at`,
  `brew_count`).
- Persistent brew statistics (survive HA restarts).
- Drink validation when saving a recipe via UI.

## [0.1.1] — earlier

- Add `view_selected_recipe` button entity.

## [0.1.0] — earlier

- Initial release: `brew_recipe` / `abort_recipe` services, step execution,
  fault monitoring, persistent notifications.
