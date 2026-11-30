"""Constants for Coffee Recipe Manager."""

DOMAIN = "coffee_recipe_manager"

# Config keys
CONF_MACHINE_DRINK_SELECT = "machine_drink_select"
CONF_MACHINE_START_SWITCH = "machine_start_switch"
CONF_MACHINE_DOUBLE_SWITCH = "machine_double_switch"
CONF_FAULT_SENSORS = "fault_sensors"
CONF_NOTIFY_SERVICE = "notify_service"
CONF_RECIPES_FILE = "recipes_file"
CONF_DRINK_OPTIONS = "drink_options"
CONF_AUXILIARY_SWITCHES = "auxiliary_switches"
CONF_MAX_FAULT_WAIT = "max_fault_wait"
CONF_FAULT_ACTION = "fault_action"
CONF_MAX_FAULT_RETRIES = "max_fault_retries"

# What to do when a fault interrupts an action that was already started
FAULT_ACTION_RETRY = "retry"  # wait for the fault to clear, then repeat the action
FAULT_ACTION_SKIP = "skip"  # wait for the fault to clear, then go on with the next action
FAULT_ACTION_FAIL = "fail"  # fail the recipe immediately
FAULT_ACTIONS = [FAULT_ACTION_RETRY, FAULT_ACTION_SKIP, FAULT_ACTION_FAIL]

# Defaults
DEFAULT_DRINK_SELECT = "select.coffee_machine_drink_set"
DEFAULT_START_SWITCH = "switch.coffee_machine_start"
DEFAULT_STEP_TIMEOUT = 300  # seconds, per drink / per switch run
DEFAULT_MAX_FAULT_WAIT = 30  # minutes to wait for a fault to clear; 0 = wait forever
DEFAULT_RECIPES_FILE = "coffee_recipes.yaml"
DEFAULT_FAULT_ACTION = FAULT_ACTION_RETRY
DEFAULT_MAX_FAULT_RETRIES = 3  # repeats of one action after faults; 0 = unlimited

# Limits
MIN_STEP_TIMEOUT = 10  # seconds
MAX_STEP_TIMEOUT = 3600  # seconds
MAX_SWITCH_COUNT = 10  # max repeats of one auxiliary switch in a step
MAX_AUX_SWITCHES = 20  # switch count fields the step form can label (translations)
MAX_FAULT_RETRIES = 10  # upper bound of the "max fault retries" field

DEFAULT_AUXILIARY_SWITCHES: list[str] = [
    "switch.coffee_machine_milkfrothing",
    "switch.coffee_machine_hotwaterdispensing",
    "switch.coffee_machine_espressoshot",
]

DEFAULT_FAULT_SENSORS = [
    "binary_sensor.coffee_machine_fault_water_empty",
    "binary_sensor.coffee_machine_fault_residual_full",
    "binary_sensor.coffee_machine_fault_milkcup_missing",
    "binary_sensor.coffee_machine_fault_trashcan_misplaced",
    "binary_sensor.coffee_machine_fault_watertank_misplaced",
    "binary_sensor.coffee_machine_fault_blocking",
    "binary_sensor.coffee_machine_fault_heating_fault",
    "binary_sensor.coffee_machine_fault_nic_fault",
]

DRINK_OPTIONS = [
    "Espresso",
    "Americano",
    "CafeLatte",
    "LatteMacchiato",
    "Ristretto",
    "Doppio",
    "EspressoMacchiato",
    "RistrettoBianco",
    "FlatWhite",
    "Cortado",
    "IcedAmericano",
    "IcedLatte",
    "Hotwater",
    "HotMilk",
    "TravelMug",
    "Cappuccino",
]

# Recipe executor states
EXECUTOR_IDLE = "idle"
EXECUTOR_RUNNING = "running"
EXECUTOR_WAITING_FAULT_CLEAR = "waiting_fault_clear"
EXECUTOR_ERROR = "error"
EXECUTOR_COMPLETED = "completed"

# Services
SERVICE_BREW_RECIPE = "brew_recipe"
SERVICE_ABORT_RECIPE = "abort_recipe"
SERVICE_RELOAD_RECIPES = "reload_recipes"
SERVICE_ADD_RECIPE = "add_recipe"
SERVICE_DELETE_RECIPE = "delete_recipe"
SERVICE_LIST_RECIPES = "list_recipes"
SERVICE_GET_RECIPE = "get_recipe"

# Events
EVENT_RECIPE_STARTED = f"{DOMAIN}_recipe_started"
EVENT_RECIPE_COMPLETED = f"{DOMAIN}_recipe_completed"
EVENT_RECIPE_FAILED = f"{DOMAIN}_recipe_failed"
EVENT_STEP_STARTED = f"{DOMAIN}_step_started"
EVENT_RECIPE_ABORTED = f"{DOMAIN}_recipe_aborted"

# Attributes
ATTR_RECIPE_NAME = "recipe_name"
ATTR_RECIPE_KEY = "recipe_key"
ATTR_CURRENT_STEP = "current_step"
ATTR_TOTAL_STEPS = "total_steps"
ATTR_ERROR = "error"
ATTR_LAST_RECIPE = "last_recipe"
ATTR_CURRENT_STEP_DRINK = "current_step_drink"
ATTR_LAST_COMPLETED_AT = "last_completed_at"
ATTR_BREW_COUNT = "brew_count"

# Persistent storage
BREW_STATS_STORE_KEY = f"{DOMAIN}.brew_stats"
BREW_STATS_STORE_VERSION = 1
