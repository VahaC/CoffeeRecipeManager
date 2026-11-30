# ☕ Coffee Recipe Manager

A Home Assistant custom integration for brewing custom multi-step coffee recipes on Beko/Miele/Jura/similar smart coffee machines.

## Features

- 🧾 Define recipes with multiple steps (e.g. Macchiato → Americano)
- 🔀 Flexible steps — each step can brew a **Drink**, run one or more **auxiliary switches** (milk frothing, hot water, espresso shot) a configurable number of times, or both at once
- 🗂️ Manage recipes directly from the HA UI — no YAML editing required
- 🛡️ Fault monitoring — pauses recipe and **auto-resumes** after fault is cleared (with a configurable maximum wait)
- 📱 Notifications — persistent HA notification + optional mobile push
- 🖥️ Config Flow — full UI setup, no YAML editing required for setup (English and Ukrainian UI)
- 📝 Recipes also editable via `coffee_recipes.yaml` in your HA config directory
- 🎛️ Device page controls — Select Recipe dropdown + Brew/Abort/View/Edit buttons
- 📊 Brew statistics — persistent count per recipe + last completed timestamp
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

1. **Machine entities** — select your drink selector, start switch (used to detect when brewing starts and finishes), optional double-portion switch, and **auxiliary switches** (the switches you want available as per-step actions, e.g. milk frothing, hot water dispensing, espresso shot).
2. **Drinks** — the list of drinks offered in the recipe editor
3. **Fault sensors** — select all binary sensors that indicate machine errors, and set **Max fault wait** (how long a paused recipe waits for a fault to clear)
4. **Notifications** — optional mobile push service + recipes file name

## Managing Recipes via UI

Go to **Settings → Devices & Services → Coffee Recipe Manager → Configure**.

The options menu has three sections:

### Machine settings
Update machine entities (including the **auxiliary switches** list), fault sensors, **Max fault wait** and notification service.

### Drinks
Update the list of drinks offered in the recipe editor.

Saving one settings page keeps everything set on the other pages, and saving a recipe never touches machine settings.

### Manage recipes

Three actions are available:

#### ➕ Add new recipe

1. Click **Configure** on the integration card
2. Choose **Manage recipes → Add new recipe**
3. Fill in **Recipe name** and optional **Description**, then click **Submit**
4. For each step, fill in:
   - **Drink** — select from the dropdown (choose *— None —* to skip the drink action)
   - **Double portion** — toggle for a double dose
   - **Auxiliary switch counts** — one number field per configured auxiliary switch, labelled with the switch's friendly name; set how many times each should run (0 = skip, 1–10 = repeat that many times). The drink is brewed first, then the switches run one after another.
   - **Timeout** — max seconds to wait per action (default 300)
   - **Add another step** — enable to continue adding more steps
5. On the last step disable **Add another step** and click **Submit** — the recipe is saved immediately

> Configure the switch list once in **Machine Settings → Auxiliary switches**; every step form then shows one count field per switch.

The recipe key (used in automations) is auto-generated from the name, e.g. `Morning Boost` → `morning_boost`. Non-Latin names are transliterated: `Ранкова кава` → `rankova_kava`. If a recipe with that key already exists, the form refuses to save — pick another name, or use **Edit recipe** instead.

#### ✏️ Edit recipe

1. Choose **Manage recipes → Edit recipe**
2. Select the recipe from the dropdown
3. Modify name and description, then step through all steps one by one
   (the form pre-fills existing values, including previous switch counts and drink selection)
4. Click **Submit** on the last step

#### 🗑️ Delete recipe

1. Choose **Manage recipes → Delete recipe**
2. Select the recipe to remove
3. Click **Submit** — permanently deleted from the YAML file

---

## Recipes via YAML

Recipes are also editable directly in `<ha_config>/coffee_recipes.yaml`. An example file is created automatically on first run. After editing it by hand, call `coffee_recipe_manager.reload_recipes`.

How the file is protected:

- If the file fails to parse (YAML syntax error), the integration never overwrites it: saving from the UI or services is refused until you fix the file and reload it.
- A recipe that is individually invalid is skipped at load time but kept in the file, so a later save does not delete it.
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
| `switch_counts` | ✅ | — | Map of `{entity_id: count}` — count 0 = skip, 1+ = repeat N times |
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

Commonly used auxiliary switches:
- `switch.coffee_machine_milkfrothing`
- `switch.coffee_machine_hotwaterdispensing`
- `switch.coffee_machine_espressoshot`

### Available drink options (Miele example)
`Espresso`, `Americano`, `CafeLatte`, `LatteMacchiato`, `Ristretto`, `Doppio`, `EspressoMacchiato`, `RistrettoBianco`, `FlatWhite`, `Cortado`, `IcedAmericano`, `IcedLatte`, `Hotwater`, `HotMilk`, `TravelMug`, `Cappuccino`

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

Services fail with a visible error instead of silently doing nothing — for example an unknown recipe key, invalid step data, or a recipes file that cannot be saved. The error appears in the UI (Developer Tools, dashboard buttons) and stops an automation or script at that action, like any other failing action.

`add_recipe` accepts every step format described above (`drink`, `double`, `timeout`, `switch_counts`, legacy `switch` / `switches`). It adds the recipe or replaces an existing one with the same key. The key is generated from `name` unless you pass an explicit `key`.

`list_recipes` and `get_recipe` return their result as response data when called with `response_variable`; called without one, they create a persistent notification as before.

### Managing recipes via Services

Useful from **Developer Tools → Actions** or in automations/scripts:

```yaml
# 1. See all available recipe keys
service: coffee_recipe_manager.list_recipes

# 2. See full steps of a specific recipe
service: coffee_recipe_manager.get_recipe
data:
  recipe_name: morning_boost

# 3. Add or update a recipe (key auto-generated: morning_boost)
service: coffee_recipe_manager.add_recipe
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
service: coffee_recipe_manager.add_recipe
data:
  key: rankova_kava
  name: "Ранкова кава"
  steps:
    - drink: Americano

# 5. Delete a recipe
service: coffee_recipe_manager.delete_recipe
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
    trigger:
      - platform: time
        at: "07:30:00"
    action:
      - service: coffee_recipe_manager.brew_recipe
        data:
          recipe_name: macchiato_americano
```

## Entities

| Entity | Description |
|--------|-------------|
| `sensor.coffee_recipe_manager_recipe_status` | Current status: `idle`, `running`, `waiting_fault_clear`, `completed`, `error` |
| `select.coffee_recipe_manager_select_recipe` | Dropdown to pick which recipe to brew (the selection survives restarts) |
| `button.coffee_recipe_manager_brew_selected_recipe` | Brew the currently selected recipe |
| `button.coffee_recipe_manager_view_selected_recipe` | Show selected recipe details in a notification |
| `button.coffee_recipe_manager_edit_recipes` | Send a notification with a link to the recipe editor |
| `button.coffee_recipe_manager_abort_recipe` | Abort the current recipe |

Entity IDs are derived from the device name "Coffee Recipe Manager". If you renamed the device or the entities, use your IDs instead.

### Status sensor attributes
- `recipe_name` — currently running recipe
- `current_step` / `total_steps` — step progress
- `current_step_drink` — drink being prepared right now (e.g. `LatteMacchiato`)
- `last_recipe` — name of last completed recipe
- `last_completed_at` — ISO timestamp of last completion (persisted across restarts)
- `brew_count` — dict of how many times each recipe was brewed, by recipe name (persisted; stored by recipe key, so renaming a recipe keeps its count)
- `error` — error message if status is `error`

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
  **Last brew:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'last_recipe') }} at {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'last_completed_at') | as_datetime | as_local }}
  **Brew counts:** {{ state_attr('sensor.coffee_recipe_manager_recipe_status', 'brew_count') }}
```

**Option 3 — Automation condition (example):**
```yaml
condition:
  - condition: template
    value_template: >
      {{ (now() - state_attr('sensor.coffee_recipe_manager_recipe_status', 'last_completed_at') | as_datetime)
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

If any fault sensor turns `on` during brewing (e.g. water empty, tray full):

1. Recipe **pauses** immediately
2. `sensor.coffee_recipe_manager_recipe_status` → `waiting_fault_clear`
3. Persistent notification appears in HA: ⚠️ *Recipe paused — fix the issue and brewing will resume automatically*
4. Mobile push sent (if configured)

Once the fault is resolved (sensor turns `off`):

1. Integration detects the change automatically
2. Waits 2 seconds for the machine to stabilise
3. **Restarts the current step** from the beginning (re-selects drink, re-starts machine)
4. Sends a ✅ *Fault resolved. Resuming recipe...* notification
5. `sensor.coffee_recipe_manager_recipe_status` → `running`

Only an explicit `off` counts as resolved. If the sensor that reported the fault becomes `unavailable` or `unknown` (the machine lost power or Wi-Fi), the recipe stays paused until the sensor is back and reports `off`.

The wait is limited by **Max fault wait** (Configure → Machine settings; minutes, default **30**). If the fault is not cleared in time, the recipe fails: the status becomes `error` and you get a notification with the reason. Set it to `0` to wait forever.

> You can call `coffee_recipe_manager.abort_recipe` at any time to cancel instead of waiting.

## Notes

- Only one recipe can run at a time. Starting a new one aborts the current one, including a recipe paused on a fault.
- Abort is checked before every command sent to the machine, so no new drink or switch is started after you abort. A drink the machine is already pouring is **not** stopped — stop it on the machine if needed.
- The integration checks for faults **before** each step and **during** brewing.
- `timeout` per step defaults to 300s (5 min). Adjust for slow machines.
- Brew completion is tracked by monitoring the **start switch** entity (ON → OFF cycle). This is polling-independent and works uniformly for both drink and switch steps.
- **Switch steps** (direct switch activation) use the same completion logic as drink steps: the executor turns the switch ON and waits for it to turn OFF, with full fault monitoring and retry-on-fault-clear.
