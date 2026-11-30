# ☕ Coffee Recipe Manager

A Home Assistant custom integration for brewing custom multi-step coffee recipes on a smart coffee machine.

It works with any machine that Home Assistant exposes as a **drink select** entity plus a **start switch**, with an optional double-portion switch, optional auxiliary switches (milk frothing, hot water, espresso shot) and optional fault binary sensors. The default entity IDs and the example drink list come from the author's Beko machine; pick your own entities during setup.

## Features

- 🧾 Define recipes with multiple steps (e.g. Macchiato → Americano)
- 🔀 Flexible steps — each step can brew a **Drink**, run one or more **auxiliary switches** (milk frothing, hot water, espresso shot) a configurable number of times, or both at once
- 🗂️ Manage recipes directly from the HA UI — a step overview lets you add, edit, delete and reorder steps before saving
- 🛡️ Fault monitoring — pauses the recipe and **auto-resumes** after the fault is cleared, with a configurable maximum wait
- ⚙️ Fault policy — choose whether an interrupted drink or switch run is repeated, skipped, or stops the recipe, with a limit on repeats
- 🚦 Safe start — waits while the machine is busy, fails at once when it is offline, and checks that the machine accepted the selected drink
- 📱 Notifications — persistent HA notification + optional mobile push
- 🌐 English and Ukrainian — setup, entity names, notifications, failure reasons, logbook lines and service errors follow the Home Assistant language
- 🖥️ Config Flow — full UI setup, no YAML editing required for setup
- 📝 Recipes also editable via `coffee_recipes.yaml` in your HA config directory; hand edits are picked up automatically
- 🩺 Problems in the recipes file are shown under **Settings → Repairs**; diagnostics download for bug reports
- 🎛️ Device page controls — Select Recipe dropdown + Brew/Abort/View/Edit buttons
- 📊 Brew statistics — **Last Brew** and **Total Brews** sensors, persistent count per recipe
- ⏰ Blueprint for scheduled brewing
- 🔧 HACS compatible, ships its own brand images (Home Assistant 2026.3+)

## Installation via HACS

1. Open HACS in Home Assistant
2. Go to **Integrations** → click the three-dot menu → **Custom repositories**
3. Add `https://github.com/VahaC/CoffeeRecipeManager` and select category **Integration**
4. Click **Download**
5. Restart Home Assistant
6. Go to **Settings → Devices & Services → Add Integration**
7. Search for **Coffee Recipe Manager**

## Setup

Only one Coffee Recipe Manager entry can be added. The config flow will guide you through 4 steps:

1. **Coffee Machine Entities** — the **Drink select entity**, the **Start switch entity** (used to detect when brewing starts and finishes), an optional **Double shot switch**, and the **Auxiliary switches** (the switches you want available as per-step actions, e.g. milk frothing, hot water dispensing, espresso shot; at most 20).
2. **Available Drinks** — the drinks offered in the recipe editor, picked from the options of the drink select entity.
3. **Fault Sensors** — all binary sensors that indicate machine errors, plus the fault settings:
   - **Maximum wait for a fault to clear** — minutes, default **30**, `0` = wait forever
   - **When a fault interrupts a drink or switch** — *Repeat the interrupted drink or switch run* (default), *Skip it and continue with the next action*, or *Stop the recipe*
   - **Maximum repeats after faults** — default **3**, `0` = unlimited; only used with *Repeat*

   See [Fault Handling](#fault-handling) for what these do.
4. **Notifications & Storage** — the **Notification service** (pick a registered `notify.*` service from the list, type one yourself, or choose `none`) and the **Recipes YAML file name** (a bare file name ending in `.yaml` or `.yml`, stored in the HA config folder; default `coffee_recipes.yaml`).

## Managing Recipes via UI

Go to **Settings → Devices & Services → Coffee Recipe Manager → Configure**.

The options menu has three sections:

### Machine settings
Update machine entities (including the **Auxiliary switches** list), fault sensors, the three fault settings described in [Setup](#setup) and the notification service.

### Available drinks
Update the list of drinks offered in the recipe editor.

Saving one settings page keeps everything set on the other pages, and saving a recipe never touches machine settings.

### Manage recipes

Opening **Manage recipes** reads the recipes file again if it was edited by hand. If the file cannot be read, the flow stops here with an error, before you type a whole recipe; fix the file first (see [Recipes via YAML](#recipes-via-yaml)).

Three actions are available:

#### ➕ Add new recipe

1. Click **Configure** on the integration card
2. Choose **Manage recipes → Add new recipe**
3. Fill in **Recipe name** and, if you like, **Description (optional)**, then click **Submit**
4. Fill in the first step:
   - **Drink** — select from the dropdown (choose *— None —* to skip the drink action)
   - **Double portion** — toggle for a double dose
   - **Switch counts** — one number field per auxiliary switch, labelled with the switch's friendly name and `(×)`; set how many times each should run (0 = skip, 1–10 = repeat that many times). The drink is brewed first, then the switches run one after another.
   - **Timeout (seconds)** — how long to wait for each drink or switch run to finish (10–3600, default 300)
   - **Add another step after this one** — enable to go straight to the next step form
5. The **step overview** opens. It lists the steps and offers these actions:
   - **Save recipe** — writes the recipe to the recipes file
   - **Add a step at the end**
   - **Edit the selected step**, **Delete the selected step**, **Move the selected step up**, **Move the selected step down** — these apply to the step picked in the **Step** field
6. Choose **Save recipe**. Nothing is written to the file before that.

A step needs at least one action: a drink, or a switch count of at least 1.

> Configure the switch list once in **Machine settings → Auxiliary switches**; every step form then shows one count field per switch.

The recipe key (used in automations) is auto-generated from the name, e.g. `Morning Boost` → `morning_boost`. Non-Latin names are transliterated: `Ранкова кава` → `rankova_kava`. If a recipe with that key already exists, the form refuses to save — pick another name, or use **Edit recipe** instead. The same applies when the key belongs to an invalid recipe that is kept in the YAML file: fix or delete that recipe in the file first.

#### ✏️ Edit recipe

1. Choose **Manage recipes → Edit recipe**
2. Select the recipe from the dropdown
3. Change the name and description if needed and click **Submit** (the recipe key stays the same)
4. The step overview opens with the recipe's steps. Edit, add, delete or move only the steps you want to change; steps you do not open are saved exactly as they were.
5. Choose **Save recipe**

When you edit a step, the form shows the configured auxiliary switches first, then any other switches this step already uses (for example a switch you removed from the **Auxiliary switches** list, or one written in YAML). Those switches are kept; set the count to 0 to remove one.

#### 🗑️ Delete recipe

1. Choose **Manage recipes → Delete recipe**
2. Select the recipe to remove
3. Click **Submit** — permanently deleted from the YAML file

---

## Recipes via YAML

Recipes are also editable directly in `<ha_config>/coffee_recipes.yaml`. An example file is created automatically on first run.

After you edit the file by hand:

- Call `coffee_recipe_manager.reload_recipes` to apply the edit immediately (for example before brewing).
- If you do not, the integration still notices the change and reads the file again before its next write (a recipe saved or deleted from the UI or a service) and whenever **Manage recipes** is opened. Your hand edit is therefore never overwritten by a later save. Edits are detected by the file's content; a file that is found empty is read again after a short moment, so an editor caught in the middle of saving does not wipe your recipes.

How the file is protected:

- If the file cannot be read (YAML syntax error, wrong layout), the integration never overwrites it: saving and deleting recipes from the UI or services is refused until you fix the file. The recipes loaded before the error stay in use.
- A recipe that is individually invalid is skipped at load time but kept in the file unchanged, so a later save does not delete it.
- Both problems are shown under **Settings → Repairs** ("Recipes file … cannot be loaded" and "Some recipes in … are invalid") with the exact error. The issue disappears by itself once the file is fixed and read again.
- Writes are atomic (a temporary file is written, then swapped in), so a crash mid-save cannot leave a half-written file.
- The first time the integration rewrites a file, it makes a one-time copy `<file>.bak` (e.g. `coffee_recipes.yaml.bak`). Comments you wrote by hand do not survive a rewrite — the `.bak` copy keeps them.

Example:

```yaml
recipes:
  macchiato_americano:
    name: "Macchiato + Americano"
    description: "Double macchiato followed by americano"
    steps:
      - drink: LatteMacchiato
        double: false
        timeout: 300
      - drink: Americano
        double: false
        timeout: 300
```

### Validation rules

A recipe needs a `name` and at least one step; `description` is optional. Each step is checked strictly:

- Only these keys are allowed: `drink`, `double`, `timeout`, `switch_counts`, `switch`, `switches`. A typo such as `drnk` makes the recipe invalid.
- A step must do something: a `drink`, or a switch (`switch_counts` with a count of at least 1, or the legacy `switch` / `switches`). `drink: none` or an empty drink counts as no drink.
- Switch IDs must be full entity IDs of the form `switch.<object_id>`.
- `timeout` is 10–3600 seconds; a switch count is 0–10; `double` is `true` or `false`.

A recipe that breaks a rule is skipped, kept in the file unchanged, and listed under **Settings → Repairs** with the reason.

### Step types

#### Drink step
| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| `drink` | ✅ | — | Drink name from the machine's select entity |
| `double` | ❌ | `false` | Activate the double-portion switch |
| `timeout` | ❌ | `300` | Max seconds to wait for the machine to finish |

#### Switch step (auxiliary switches)

Activates auxiliary machine switches — milk frothing, hot water dispensing, raw espresso shot, etc. Each switch can be run a configurable number of times. Switches execute sequentially, each with full fault monitoring. A step can include both a drink and switches: the drink is brewed first, then the switches run.

**Preferred format (v0.3.3+, generated by the UI):**

| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| `switch_counts` | ✅ | — | Map of `{entity_id: count}` — count 0 = skip, 1–10 = repeat N times |
| `timeout` | ❌ | `300` | Max seconds to wait **per run** for the switch to turn OFF |

```yaml
steps:
  - switch_counts:
      switch.coffee_machine_milkfrothing: 2
      switch.coffee_machine_espressoshot: 1
    timeout: 120
```

Combined drink + switch step:
```yaml
steps:
  - drink: LatteMacchiato
    switch_counts:
      switch.coffee_machine_milkfrothing: 1
    timeout: 300
```

**Legacy formats (still supported for backward compatibility):**

| Field | Description |
|-------|-------------|
| `switch: entity_id` | Single switch, run once |
| `switches: [e1, e2]` | List of switches, each run once |

A step you edit in the UI is saved in the `switch_counts` format.

Auxiliary switches of the author's Beko machine (the setup defaults):
- `switch.coffee_machine_milkfrothing`
- `switch.coffee_machine_hotwaterdispensing`
- `switch.coffee_machine_espressoshot`

### Example drink list (Beko machine)
`Espresso`, `Americano`, `CafeLatte`, `LatteMacchiato`, `Ristretto`, `Doppio`, `EspressoMacchiato`, `RistrettoBianco`, `FlatWhite`, `Cortado`, `IcedAmericano`, `IcedLatte`, `Hotwater`, `HotMilk`, `TravelMug`, `Cappuccino`

Your machine's drink names are read from its drink select entity during setup; use those names in recipes.

## Services

| Service | Description |
|---------|-------------|
| `coffee_recipe_manager.brew_recipe` | Start a recipe by key name |
| `coffee_recipe_manager.abort_recipe` | Abort current recipe |
| `coffee_recipe_manager.reload_recipes` | Reload YAML after manual edits |
| `coffee_recipe_manager.add_recipe` | Add or update a recipe via service call |
| `coffee_recipe_manager.delete_recipe` | Delete a recipe by key |
| `coffee_recipe_manager.list_recipes` | List all recipes with keys (response data or notification) |
| `coffee_recipe_manager.get_recipe` | Full details of one recipe (response data or notification) |

Services fail with a visible error instead of silently doing nothing — for example an unknown recipe key, invalid step data, or a recipes file that cannot be saved. The error appears in the UI (Developer Tools, dashboard buttons) and stops an automation or script at that action, like any other failing action. Error texts follow the Home Assistant language.

`add_recipe` accepts every step format described above (`drink`, `double`, `timeout`, `switch_counts`, legacy `switch` / `switches`) and applies the same [validation rules](#validation-rules). It adds the recipe or replaces an existing one with the same key. The key is generated from `name` unless you pass an explicit `key`.

`list_recipes` and `get_recipe` return their result as response data when called with `response_variable`; called without one, they create a persistent notification. The `list_recipes` response has `recipes` (each with `key`, `name`, `description`, `steps`), `invalid_recipes` (key → reason) and `load_error`.

### Managing recipes via Services

Useful from **Developer Tools → Actions** or in automations/scripts:

```yaml
# 1. See all available recipe keys
action: coffee_recipe_manager.list_recipes

# 2. See full steps of a specific recipe
action: coffee_recipe_manager.get_recipe
data:
  recipe_name: morning_boost

# 3. Add or update a recipe (key auto-generated: morning_boost)
action: coffee_recipe_manager.add_recipe
data:
  name: "Morning Boost"
  description: "Quick start"
  steps:
    - drink: Espresso
      double: false
      timeout: 120
    - drink: LatteMacchiato
      switch_counts:
        switch.coffee_machine_milkfrothing: 1
      timeout: 300

# 4. Add a recipe with an explicit key
action: coffee_recipe_manager.add_recipe
data:
  key: rankova_kava
  name: "Ранкова кава"
  steps:
    - drink: Americano

# 5. Delete a recipe
action: coffee_recipe_manager.delete_recipe
data:
  recipe_name: morning_boost
```

Using response data in a script:

```yaml
- action: coffee_recipe_manager.get_recipe
  data:
    recipe_name: morning_boost
  response_variable: recipe
- action: notify.mobile_app_phone
  data:
    message: "{{ recipe }}"
```

### Example automation

```yaml
automation:
  - alias: "Morning coffee"
    triggers:
      - trigger: time
        at: "07:30:00"
    actions:
      - action: coffee_recipe_manager.brew_recipe
        data:
          recipe_name: macchiato_americano
```

### Scheduled brewing (blueprint)

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FVahaC%2FCoffeeRecipeManager%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fcoffee_recipe_manager%2Fscheduled_brew.yaml)

Import the blueprint, then create an automation from it with a recipe key (for example `morning_boost`), a time and the days of the week. An optional extra condition, such as "someone is home", can block the brew.

## Events

Every event carries `recipe` (the recipe name) and `recipe_key`. Use them as event triggers in automations.

| Event | Extra data | Fired when |
|-------|------------|------------|
| `coffee_recipe_manager_recipe_started` | — | A recipe starts |
| `coffee_recipe_manager_step_started` | `step`, `total` | A step starts |
| `coffee_recipe_manager_recipe_completed` | — | All steps finished |
| `coffee_recipe_manager_recipe_failed` | `step`, `reason` | The recipe failed; `reason` is in the Home Assistant language |
| `coffee_recipe_manager_recipe_aborted` | `step` | An unfinished recipe was stopped by an abort or by starting another recipe |

Started, completed, failed and aborted runs also appear in the logbook.

Example:

```yaml
triggers:
  - trigger: event
    event_type: coffee_recipe_manager_recipe_completed
    event_data:
      recipe_key: morning_boost
```

> Match on `recipe_key`, not on the `reason` text: reasons are translated, so the text differs between languages.

## Entities

| Entity | Description |
|--------|-------------|
| `sensor.coffee_recipe_manager_recipe_status` | Current status: `idle`, `running`, `waiting_fault_clear`, `completed`, `error` |
| `sensor.coffee_recipe_manager_last_brew` | Timestamp of the last completed recipe; attribute `recipe` = its name |
| `sensor.coffee_recipe_manager_total_brews` | Number of recipes completed so far, over all recipes |
| `select.coffee_recipe_manager_select_recipe` | Dropdown to pick which recipe to brew; attribute `recipe_key` = key of the selected recipe |
| `button.coffee_recipe_manager_brew_selected_recipe` | Brew the currently selected recipe (shows an error when there is no recipe to brew) |
| `button.coffee_recipe_manager_view_selected_recipe` | Show selected recipe details in a notification |
| `button.coffee_recipe_manager_edit_recipes` | Send a notification with a link to the recipe editor |
| `button.coffee_recipe_manager_abort_recipe` | Abort the current recipe |

Entity IDs are derived from the device name "Coffee Recipe Manager". If you renamed the device or the entities, use your IDs instead. Entity names and the status sensor's states are shown in the Home Assistant language; the states in templates and automations stay the values listed above.

The Select Recipe dropdown tracks the recipe by its key: renaming the selected recipe keeps it selected, and the selection survives restarts. Two recipes with the same name are shown as `Name (key)`.

### Status sensor attributes
- `recipe_name` — currently running recipe
- `current_step` / `total_steps` — step progress
- `current_step_drink` — drink or switch being run right now (e.g. `LatteMacchiato`)
- `last_recipe` — name of last completed recipe
- `last_completed_at` — ISO timestamp of last completion (persisted across restarts)
- `brew_count` — dict of how many times each recipe was brewed, by recipe name (persisted; stored by recipe key, so renaming a recipe keeps its count)
- `error` — failure reason if status is `error`, in the Home Assistant language

### How to view sensor attributes

**Option 1 — Developer Tools:**
Go to **Developer Tools → States**, search for `coffee_recipe_manager_recipe_status` — all attributes are listed there.

**Option 2 — Dashboard card:**
Add a Markdown card to any dashboard:
```yaml
type: markdown
content: |
  ## ☕ Coffee Recipe Manager
  **Status:** {{ states('sensor.coffee_recipe_manager_recipe_status') }}
  **Recipe:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'recipe_name') }}
  **Step:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'current_step') }} / {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'total_steps') }}
  **Now brewing:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'current_step_drink') }}
  **Last brew:** {{ state_attr('sensor.coffee_recipe_manager_last_brew', 'recipe') }} at {{ states('sensor.coffee_recipe_manager_last_brew') | as_datetime | as_local }}
  **Total brews:** {{ states('sensor.coffee_recipe_manager_total_brews') }}
  **Brew counts:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'brew_count') }}
```

**Option 3 — Automation condition (example):**
```yaml
conditions:
  - condition: template
    value_template: >
      {{ (now() - states('sensor.coffee_recipe_manager_last_brew') | as_datetime)
         .total_seconds() > 1800 }}
```

## Dashboard Quick-Access

Want to open the recipe editor without leaving your dashboard?

### Option A — Edit Recipes button (built-in)

Press the **Edit Recipes** button (`button.coffee_recipe_manager_edit_recipes`) from the device Controls card. It sends a persistent notification in HA with a **clickable link** that takes you directly to the integration's configuration page where you can add, edit or delete recipes.

### Option B — Lovelace navigate card (no notification)

Add a button card to any dashboard that navigates directly to the recipe editor with a single tap:

```yaml
type: button
name: Edit Recipes
icon: mdi:pencil-box
tap_action:
  action: navigate
  navigation_path: /config/integrations/integration/coffee_recipe_manager
```

This card requires no integration changes — paste it anywhere in your Lovelace YAML.

---

## Fault Handling

A recipe runs as a series of **actions**: one drink, or one run of one auxiliary switch. Before every action the integration checks the machine:

1. **Offline** — if an entity the action needs (drink select, start switch, or the auxiliary switch) is `unavailable` or has no state, the recipe fails at once with a "Machine is offline" reason. For a drink this includes the double switch, if one is configured: Home Assistant would skip the command to an unavailable switch and the machine would keep the previous portion. If the double switch no longer exists, a `double: true` step fails; a single portion is still brewed and a warning is logged.
2. **Fault** — if a fault sensor is `on`, the recipe pauses until it clears. Nothing was started yet, so this wait is not counted as a repeat.
3. **Busy** — if the start switch is already `on` (a drink started on the machine itself, or a drink still pouring after an abort), the recipe waits for it to finish instead of counting that cycle as its own. If the machine is still busy after the step timeout, the recipe fails.

For a drink, after selecting it the integration waits up to 10 seconds until the drink select shows that drink. If it does not, the recipe fails and Start is not pressed.

### A fault during an action

If a fault sensor turns `on` while a drink or switch run is in progress (e.g. water empty, tray full):

1. The recipe **pauses**: `sensor.coffee_recipe_manager_recipe_status` → `waiting_fault_clear`
2. A persistent notification names the fault and says what happens next; the same text goes to the mobile push (if configured)
3. What happens next depends on the setting **When a fault interrupts a drink or switch**:

| Option | What happens |
|--------|--------------|
| *Repeat the interrupted drink or switch run* (default) | Once the fault is cleared, an action the machine stopped runs again (the drink is selected again and Start is pressed again) |
| *Skip it and continue with the next action* | Once the fault is cleared, the recipe goes on with the next switch run or step; the action the machine stopped is not repeated |
| *Stop the recipe* | The recipe fails at once, without waiting for the fault to clear |

After a cleared fault the recipe waits 2 seconds for the machine to settle and the status goes back to `running`.

**Maximum repeats after faults** (default **3**, `0` = unlimited) limits how often one action may be repeated with *Repeat*. When a fault interrupts it again after that many repeats, the recipe fails at once ("Gave up after N repeats"). The count starts again for every action.

If the machine reports the action as finished at the same moment the fault appears, the action counts as done and is not repeated; the fault is handled before the next action.

If the machine keeps working through a short fault (for example the drip tray is touched or a sensor flickers), the start switch is still `on` when the fault clears. The recipe then waits for the interrupted drink or switch run to finish and does not repeat it; only an action the machine actually stopped is repeated or skipped. Such a blip does not count towards **Maximum repeats after faults**. If the machine finishes while the fault is still on, this cannot be told apart from a machine that stopped, so the action is repeated.

### When a fault counts as cleared

Only an explicit `off` counts as cleared, from every sensor that reported the fault. If such a sensor becomes `unavailable` or `unknown` (the machine lost power or Wi-Fi), the recipe stays paused until the sensor is back and reports `off`.

The wait is limited by **Maximum wait for a fault to clear** (minutes, default **30**). If the fault is not cleared in time, the recipe fails. Set it to `0` to wait forever.

### Notifications

- The pause notification is removed when the recipe resumes, completes or is aborted. The "✅ Fault resolved. Resuming recipe" message goes to the mobile push only.
- When a recipe fails, the status becomes `error`, the reason is stored in the `error` attribute and sent with the `coffee_recipe_manager_recipe_failed` event, and a notification with the reason is shown. It stays until you dismiss it or the next recipe starts.
- Notification texts and failure reasons are in the Home Assistant language (English or Ukrainian; other languages fall back to English).

> You can call `coffee_recipe_manager.abort_recipe` at any time to cancel instead of waiting.

## Diagnostics

**Settings → Devices & Services → Coffee Recipe Manager → ⋮ → Download diagnostics** saves a JSON file for bug reports: the settings (with the notification service redacted), the loaded recipes, recipes-file problems, the current recipe state, brew statistics and the current states of the configured machine entities.

## Notes

- Only one recipe can run at a time. Starting a different recipe aborts the current one, including a recipe paused on a fault. Starting the recipe that is already running or paused (Brew button or `brew_recipe`) is refused with an error, so a double tap does not pour a second cup: abort it first to start it again.
- Abort always ends in status `idle` and clears the old error text. It is checked before every command sent to the machine, so no new drink or switch is started after you abort. A drink the machine is already pouring is **not** stopped — stop it on the machine if needed. The next recipe waits until that drink has finished.
- The integration checks for faults **before** each drink or switch run and **during** it.
- `timeout` per step defaults to 300 s (5 min) and applies to each drink and each switch run separately. Adjust for slow machines.
- Brew completion is tracked by monitoring the **start switch** entity (ON → OFF cycle). This is polling-independent and works uniformly for both drink and switch steps.
- **Switch steps** (direct switch activation) use the same completion logic as drink steps: the integration turns the switch ON and waits for both the switch and the start switch to go ON → OFF, with the same fault handling.
