/*
 * Coffee Recipe Card - Lovelace card for the Coffee Recipe Manager integration.
 *
 * One plain custom element: no build step, no imports, no external resources.
 * Layouts: compact (one row), list (all recipes), barista (ring hero + tiles).
 * https://github.com/VahaC/CoffeeRecipeManager
 */
(() => {
  "use strict";

  const CARD_VERSION = "0.5.0";
  const CARD_TAG = "coffee-recipe-card";
  const DOMAIN = "coffee_recipe_manager";
  const DOCS_URL = "https://github.com/VahaC/CoffeeRecipeManager";

  const LAYOUTS = ["compact", "list", "barista"];
  const SORTS = ["most_brewed", "name", "file"];
  const LAYOUT_CLASS = { compact: "LA", list: "LB", barista: "LC" };
  const DEFAULT_LIMITS = {
    min_timeout: 10,
    max_timeout: 3600,
    default_timeout: 300,
    max_switch_count: 10,
  };
  const ACCENT_LIGHT = "#9c561d";
  const ACCENT_DARK = "#e3a567";
  const ON_ACCENT_LIGHT = "#ffffff";
  const ON_ACCENT_DARK = "#23170c";

  // The status entity stays "completed" until the next brew; the card shows the
  // green "done" look only this long, then goes back to "ready".
  const COMPLETED_HOLD_MS = 10 * 60 * 1000;
  const RETRY_MIN_MS = 2000;
  const RETRY_MAX_MS = 60000;
  // How long an optimistic selection waits for the select entity to follow.
  const SELECT_CONFIRM_MS = 4000;
  // Reloading the config entry (e.g. saving its options) reports "not loaded"
  // for a moment; the card keeps what it shows this long before believing it.
  const UNLOAD_GRACE_MS = 8000;
  const TEXTAREA_MAX_HEIGHT = 220;

  // Language of the last hass object seen by any card; used by the static
  // config form, which gets no hass.
  let lastLanguage = "";

  // ---------------------------------------------------------------------------
  // Texts
  // ---------------------------------------------------------------------------

  const pluralUk = (n, forms) => {
    const a = n % 10;
    const b = n % 100;
    return forms[a === 1 && b !== 11 ? 0 : a >= 2 && a <= 4 && (b < 12 || b > 14) ? 1 : 2];
  };

  const I18N = {
    en: {
      title: "Coffee",
      st_idle: "Ready",
      st_running: "Brewing",
      st_fault: "Paused",
      st_error: "Error",
      st_completed: "Done",
      st_offline: "Offline",
      tabBrew: "Brew",
      tabRecipes: "Recipes",
      brew: "Brew",
      brewNamed: (name) => `Brew ${name}`,
      stop: "Stop",
      dismiss: "Dismiss",
      dismissError: "Dismiss error",
      close: "Close",
      back: "Back",
      editRecipes: "Edit recipes",
      chooseRecipe: "Choose a recipe",
      stepOf: (n, m) => `Step ${n} of ${m}`,
      stepN: (n) => `Step ${n}`,
      pausedAt: (n, fault) =>
        fault
          ? `Paused at step ${n}: ${fault}. Continues when it clears`
          : `Paused at step ${n}. Continues when the fault clears`,
      done: "Done",
      unknownError: "The recipe failed, no reason was reported.",
      machineOffline: "Machine offline",
      offlineHint: "The coffee machine is offline, brewing is not available.",
      faultNotice: (faults) => `The machine reports: ${faults}`,
      steps: (n) => `${n} ${n === 1 ? "step" : "steps"}`,
      noRecipes: "No recipes yet.",
      noRecipesTab: "Create the first one on the Recipes tab.",
      noRecipesPencil: "Create the first one with the pencil button.",
      noRecipesNoTab: "Add them in the integration settings.",
      last: "Last",
      total: "Total",
      neverBrewed: "nothing brewed yet",
      justNow: "just now",
      minAgo: (n) => `${n} min ago`,
      hoursAgo: (n) => `${n} h ago`,
      daysAgo: (n) => `${n} d ago`,
      loading: "Loading…",
      notLoaded:
        "The Coffee Recipe Manager integration is not set up. Add it under Settings → Devices & services.",
      subError: (msg) =>
        `No data from Coffee Recipe Manager${msg ? ` (${msg})` : ""}. ` +
        "Check that the integration is installed and up to date. Trying again…",
      loadError: (msg) => `The recipes file cannot be read. ${msg}`,
      loadErrorHint: "Recipes cannot be saved or deleted until the file is fixed and reloaded.",
      actionFailed: (msg) => `That did not work: ${msg}`,
      confirmBrew: (name) => `Brew “${name}”?`,
      cancel: "Cancel",
      edit: "Edit",
      duplicate: "Make a copy",
      del: "Delete",
      keep: "Keep",
      confirmDelete: (name) => `Delete “${name}”? This cannot be undone.`,
      newRecipe: "New recipe",
      copySuffix: " (copy)",
      name: "Name",
      namePlaceholder: "For example, Morning coffee",
      description: "Description (optional)",
      stepDrink: (n) => `Drink of step ${n}`,
      noDrink: "— no drink —",
      double: "Double",
      moveUp: "Move up",
      moveDown: "Move down",
      removeStep: "Remove step",
      fewer: (name) => `Fewer ${name} runs`,
      more: (name) => `More ${name} runs`,
      timeout: "Time limit, s",
      addStep: "Add step",
      save: "Save recipe",
      saving: "Saving…",
      errName: "Give the recipe a name.",
      errEmptyStep: (n) =>
        `Step ${n} does nothing. Choose a drink or add at least one switch run.`,
      errTimeout: (n, min, max) =>
        `Step ${n}: the time limit must be a whole number from ${min} to ${max} seconds.`,
      errDuplicate: "A recipe with this name already exists. Choose another name.",
      invalidNote: (n) =>
        n === 1
          ? "1 recipe in the file has errors and was skipped:"
          : `${n} recipes in the file have errors and were skipped:`,
      cfg_layout: "Layout",
      cfg_layout_compact: "Compact",
      cfg_layout_list: "List",
      cfg_layout_barista: "Barista",
      cfg_title: "Title",
      cfg_sort: "Sort recipes",
      cfg_sort_most_brewed: "Most brewed first",
      cfg_sort_name: "By name",
      cfg_sort_file: "As in the recipes file",
      cfg_show_recipes_tab: "Show the Recipes tab (create and edit recipes)",
      cfg_confirm_brew: "Ask before brewing",
      cfg_accent_color: "Accent colour",
      cfg_title_help: "Empty: “Coffee”.",
      cfg_accent_color_help:
        "Empty: coffee copper. “theme”: the theme's primary colour. Or any CSS colour, for example #7b5e57.",
    },
    uk: {
      title: "Кава",
      st_idle: "Готова",
      st_running: "Готує",
      st_fault: "Пауза",
      st_error: "Помилка",
      st_completed: "Готово",
      st_offline: "Офлайн",
      tabBrew: "Приготувати",
      tabRecipes: "Рецепти",
      brew: "Приготувати",
      brewNamed: (name) => `Приготувати ${name}`,
      stop: "Зупинити",
      dismiss: "Закрити",
      dismissError: "Закрити помилку",
      close: "Закрити",
      back: "Назад",
      editRecipes: "Редагувати рецепти",
      chooseRecipe: "Вибрати рецепт",
      stepOf: (n, m) => `Крок ${n} з ${m}`,
      stepN: (n) => `Крок ${n}`,
      pausedAt: (n, fault) =>
        fault
          ? `Пауза на кроці ${n}: ${fault}. Продовжу, коли зникне`
          : `Пауза на кроці ${n}. Продовжу, коли несправність зникне`,
      done: "Готово",
      unknownError: "Рецепт не вдався, причину не повідомлено.",
      machineOffline: "Машина офлайн",
      offlineHint: "Кавомашина офлайн, приготувати зараз не можна.",
      faultNotice: (faults) => `Машина повідомляє: ${faults}`,
      steps: (n) => `${n} ${pluralUk(n, ["крок", "кроки", "кроків"])}`,
      noRecipes: "Рецептів ще немає.",
      noRecipesTab: "Створи перший на вкладці «Рецепти».",
      noRecipesPencil: "Створи перший кнопкою з олівцем.",
      noRecipesNoTab: "Додай їх у налаштуваннях інтеграції.",
      last: "Остання",
      total: "Усього",
      neverBrewed: "ще нічого не готували",
      justNow: "щойно",
      minAgo: (n) => `${n} хв тому`,
      hoursAgo: (n) => `${n} год тому`,
      daysAgo: (n) => `${n} дн тому`,
      loading: "Завантаження…",
      notLoaded:
        "Інтеграцію Coffee Recipe Manager не налаштовано. Додай її в «Налаштування → Пристрої та служби».",
      subError: (msg) =>
        `Немає даних від Coffee Recipe Manager${msg ? ` (${msg})` : ""}. ` +
        "Перевір, що інтеграцію встановлено й оновлено. Пробую ще раз…",
      loadError: (msg) => `Файл рецептів не читається. ${msg}`,
      loadErrorHint:
        "Зберігати й видаляти рецепти не можна, доки файл не виправлено й не перезавантажено.",
      actionFailed: (msg) => `Не вдалося: ${msg}`,
      confirmBrew: (name) => `Приготувати «${name}»?`,
      cancel: "Скасувати",
      edit: "Редагувати",
      duplicate: "Зробити копію",
      del: "Видалити",
      keep: "Залишити",
      confirmDelete: (name) => `Видалити «${name}»? Це не можна скасувати.`,
      newRecipe: "Новий рецепт",
      copySuffix: " (копія)",
      name: "Назва",
      namePlaceholder: "Наприклад, Ранкова кава",
      description: "Опис (необов'язково)",
      stepDrink: (n) => `Напій кроку ${n}`,
      noDrink: "— без напою —",
      double: "Подвійна",
      moveUp: "Вище",
      moveDown: "Нижче",
      removeStep: "Прибрати крок",
      fewer: (name) => `Менше ${name}`,
      more: (name) => `Більше ${name}`,
      timeout: "Ліміт, с",
      addStep: "Додати крок",
      save: "Зберегти рецепт",
      saving: "Зберігаю…",
      errName: "Дай рецепту назву.",
      errEmptyStep: (n) =>
        `Крок ${n} нічого не робить. Вибери напій або додай хоча б один запуск перемикача.`,
      errTimeout: (n, min, max) =>
        `Крок ${n}: ліміт має бути цілим числом від ${min} до ${max} секунд.`,
      errDuplicate: "Рецепт із такою назвою вже є. Вибери іншу назву.",
      invalidNote: (n) =>
        `${n} ${pluralUk(n, ["рецепт", "рецепти", "рецептів"])} у файлі ` +
        `${n === 1 ? "має помилки, його пропущено" : "мають помилки, їх пропущено"}:`,
      cfg_layout: "Лейаут",
      cfg_layout_compact: "Компакт",
      cfg_layout_list: "Список",
      cfg_layout_barista: "Бариста",
      cfg_title: "Заголовок",
      cfg_sort: "Сортування рецептів",
      cfg_sort_most_brewed: "Найчастіші зверху",
      cfg_sort_name: "За назвою",
      cfg_sort_file: "Як у файлі рецептів",
      cfg_show_recipes_tab: "Показувати вкладку «Рецепти» (створення й редагування)",
      cfg_confirm_brew: "Питати перед запуском",
      cfg_accent_color: "Колір акценту",
      cfg_title_help: "Порожньо: «Кава».",
      cfg_accent_color_help:
        "Порожньо: кавовий мідний. «theme»: основний колір теми. Або будь-який колір CSS, наприклад #7b5e57.",
    },
  };

  const stringsCache = {};
  const stringsFor = (language) => {
    const base = String(language || "en").toLowerCase().split(/[-_]/)[0];
    const lang = I18N[base] ? base : "en";
    if (!stringsCache[lang]) stringsCache[lang] = Object.assign({ lang }, I18N.en, I18N[lang]);
    return stringsCache[lang];
  };
  const hassLanguage = (hass) =>
    (hass && ((hass.locale && hass.locale.language) || hass.language)) || "en";

  // ---------------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------------

  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (value) =>
    String(value === null || value === undefined ? "" : value).replace(
      /[&<>"']/g,
      (ch) => ESC_MAP[ch]
    );
  const ic = (name, size) =>
    `<ha-icon icon="mdi:${name}" style="--mdc-icon-size:${size || 22}px" aria-hidden="true"></ha-icon>`;
  const fmtElapsed = (ms) => {
    const s = Math.max(0, Math.floor(ms / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const errText = (err) => {
    if (!err) return "";
    if (typeof err === "string") return err;
    return String(err.message || (err.body && err.body.message) || err.code || err);
  };
  /** Grow a textarea to fit its text; it never shrinks what the user sized. */
  const autosize = (el) => {
    if (el.scrollHeight > el.clientHeight + 1) {
      el.style.height = `${Math.min(el.scrollHeight + 2, TEXTAREA_MAX_HEIGHT)}px`;
    }
  };
  const isEntityId = (value) => typeof value === "string" && /^[a-z0-9_]+\.[a-z0-9_]+$/.test(value);

  /** Identity of an interactive element, used to keep focus across re-renders. */
  const actFid = (act, k, v, i, sw, d) => {
    const part = (value) => (value === undefined || value === null ? "" : String(value));
    return `a:${act}:${part(k)}:${part(v)}:${part(i)}:${part(sw)}:${part(d)}`;
  };
  const fidOf = (node) => {
    const d = node.dataset;
    if (d.f) return `f:${d.f}:${d.i || ""}`;
    if (d.act) return actFid(d.act, d.k, d.v, d.i, d.sw, d.d);
    return null;
  };

  /** Stored step (current or legacy format) -> {drink, double, timeout, counts}. */
  function normalizeStep(raw, defaultTimeout) {
    const s = raw && typeof raw === "object" ? raw : {};
    let drink = typeof s.drink === "string" ? s.drink.trim() : "";
    if (drink.toLowerCase() === "none") drink = "";
    const counts = {};
    const add = (id, n) => {
      if (typeof id !== "string" || !id.trim() || !(n > 0)) return;
      const key = id.trim();
      counts[key] = (counts[key] || 0) + n;
    };
    // Same precedence as the executor: switch_counts, then switches, then switch.
    const sc = s.switch_counts;
    if (sc && typeof sc === "object" && Object.keys(sc).length) {
      Object.keys(sc).forEach((id) => add(id, parseInt(sc[id], 10) || 0));
    } else if (typeof s.switches === "string" && s.switches.trim()) {
      add(s.switches, 1);
    } else if (Array.isArray(s.switches) && s.switches.length) {
      s.switches.forEach((id) => add(id, 1));
    } else if (typeof s.switch === "string") {
      add(s.switch, 1);
    }
    const timeout = parseInt(s.timeout, 10);
    return {
      drink,
      double: s.double === true,
      timeout: timeout > 0 ? timeout : defaultTimeout,
      counts,
    };
  }

  const wordsOf = (name) => String(name).trim().split(/\s+/);

  /**
   * The longest leading run of words shared by all names (lowercased). A single
   * name is compared with the context names instead.
   */
  function commonPrefix(names, context) {
    const lists = names.map(wordsOf);
    const ref = lists.length > 1 ? lists : lists.concat((context || []).map(wordsOf));
    if (!lists.length || ref.length < 2) return [];
    const first = ref[0];
    let n = 0;
    while (ref.every((w) => w.length > n && w[n].toLowerCase() === first[n].toLowerCase())) n++;
    return first.slice(0, n).map((w) => w.toLowerCase());
  }

  /** Drop the prefix words from a name that starts with them; one word always stays. */
  function stripPrefix(name, prefix) {
    const words = wordsOf(name);
    if (!prefix.length || words.length <= prefix.length) return name;
    if (!prefix.every((w, i) => words[i].toLowerCase() === w)) return name;
    return words.slice(prefix.length).join(" ");
  }

  function parseColor(text) {
    const value = String(text || "");
    let m = /^rgba?\(([^)]+)\)/.exec(value);
    if (m) {
      const p = m[1].split(/[\s,/]+/).filter(Boolean).map(parseFloat);
      if (p.length >= 3 && p.slice(0, 3).every(Number.isFinite)) return p.slice(0, 3);
    }
    m = /^color\(srgb\s+([^)]+)\)/.exec(value);
    if (m) {
      const p = m[1].split(/[\s/]+/).filter(Boolean).map(parseFloat);
      if (p.length >= 3 && p.slice(0, 3).every(Number.isFinite)) {
        return p.slice(0, 3).map((x) => x * 255);
      }
    }
    return null;
  }

  function normalizeConfig(config) {
    if (!config || typeof config !== "object") {
      throw new Error("coffee-recipe-card: the configuration must be a mapping");
    }
    const pick = (value, fallback) =>
      value === undefined || value === null || value === "" ? fallback : value;
    const layout = pick(config.layout, "list");
    if (!LAYOUTS.includes(layout)) {
      throw new Error(
        `coffee-recipe-card: unknown layout "${layout}". Use one of: ${LAYOUTS.join(", ")}.`
      );
    }
    const sort = pick(config.sort, "most_brewed");
    if (!SORTS.includes(sort)) {
      throw new Error(
        `coffee-recipe-card: unknown sort "${sort}". Use one of: ${SORTS.join(", ")}.`
      );
    }
    return {
      layout,
      sort,
      showTab: config.show_recipes_tab !== false,
      confirm: config.confirm_brew === true,
      title: typeof config.title === "string" ? config.title.trim() : "",
      accent: typeof config.accent_color === "string" ? config.accent_color.trim() : "",
    };
  }

  // ---------------------------------------------------------------------------
  // Styles
  // ---------------------------------------------------------------------------

  const STYLES = `
:host{display:block}
[hidden]{display:none!important}
ha-card{overflow:hidden}
.card{
  --accent:${ACCENT_LIGHT};--on-accent:${ON_ACCENT_LIGHT};
  --fg:var(--primary-text-color,#1c1b1a);--fg2:var(--secondary-text-color,#69645e);
  --line:var(--divider-color,#dedad5);--bg:var(--card-background-color,#fff);
  --line2:color-mix(in srgb,var(--fg) 26%,transparent);
  --soft:color-mix(in srgb,var(--accent) 13%,var(--bg));
  --ok:color-mix(in srgb,var(--success-color,#43a047) 80%,var(--fg));
  --warn:color-mix(in srgb,var(--warning-color,#ffa600) 72%,var(--fg));
  --err:color-mix(in srgb,var(--error-color,#db4437) 86%,var(--fg));
  --ok-soft:color-mix(in srgb,var(--success-color,#43a047) 14%,var(--bg));
  --warn-soft:color-mix(in srgb,var(--warning-color,#ffa600) 16%,var(--bg));
  --err-soft:color-mix(in srgb,var(--error-color,#db4437) 13%,var(--bg));
  --sc:var(--accent);--sb:var(--soft);
  color:var(--fg);font-size:14px;line-height:1.45;text-align:start}
.card.dark{color-scheme:dark}
.card.st-fault{--sc:var(--warn);--sb:var(--warn-soft)}
.card.st-error{--sc:var(--err);--sb:var(--err-soft)}
.card.st-completed{--sc:var(--ok);--sb:var(--ok-soft)}
button,input,select,textarea{font:inherit;color:inherit;margin:0}
button{cursor:pointer;-webkit-tap-highlight-color:transparent}
button:disabled{cursor:default}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
ha-icon{display:inline-flex;flex:none}
.probe{display:none}

.nm{font-weight:500;font-size:15px;line-height:1.25;display:flex;align-items:center;gap:2px;min-width:0}
.nm>span{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere}
.sub{font-size:12.5px;color:var(--fg2);overflow-wrap:anywhere}
.card.st-fault .sub.live,.card.st-error .sub.live,.card.st-completed .sub.live{color:var(--sc)}
.tm{font-variant-numeric:tabular-nums}
.offl{color:var(--warn);font-weight:500}

.ico{width:40px;height:40px;border-radius:50%;background:var(--sb);color:var(--sc);display:grid;place-items:center;position:relative;flex:none}
.ico.sm{width:36px;height:36px;background:var(--soft);color:var(--accent)}
.spin{position:absolute;inset:-3px;border-radius:50%;border:2.5px solid transparent;border-top-color:var(--sc);animation:crc-rot 1s linear infinite}
@keyframes crc-rot{to{transform:rotate(360deg)}}

.go{width:40px;height:40px;padding:0;border-radius:50%;border:0;background:var(--accent);color:var(--on-accent);display:grid;place-items:center;flex:none}
.go.sm{width:36px;height:36px}
.go.alt{background:transparent;border:1.5px solid var(--line2);color:var(--fg)}
.go:disabled{opacity:.3}
.ib{width:36px;height:36px;padding:0;border-radius:50%;border:0;background:none;color:var(--fg2);display:grid;place-items:center;flex:none}
.ib:hover:not(:disabled){background:var(--soft);color:var(--accent)}
.ib:disabled{opacity:.3}

.seg{display:flex;gap:3px}
.seg i{flex:1;height:4px;border-radius:2px;background:var(--line)}
.seg i.done{background:var(--sc)}
.seg i.cur{background:linear-gradient(90deg,var(--sc) 35%,var(--sb) 50%,var(--sc) 65%);background-size:200% 100%;animation:crc-flow 1.3s linear infinite}
.card.st-fault .seg i.cur{animation:none;background:var(--sc)}
@keyframes crc-flow{from{background-position:100% 0}to{background-position:-100% 0}}

.hd{display:flex;align-items:center;gap:10px;padding:14px 16px 10px}
.ttl{font-size:17px;font-weight:500;display:flex;align-items:center;gap:8px;margin-inline-end:auto;min-width:0}
.ttl ha-icon{color:var(--accent)}
.ttl span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chip{font-size:12px;font-weight:500;padding:3px 10px 3px 8px;border-radius:99px;background:var(--sb);color:var(--sc);display:inline-flex;align-items:center;gap:6px;white-space:nowrap;flex:none}
.chip::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.chip.off{background:color-mix(in srgb,var(--fg2) 16%,var(--bg));color:var(--fg2)}
.tabs{display:flex;border-bottom:1px solid var(--line);padding:0 8px}
.tabs button{flex:1;min-width:0;padding:9px 8px;border:0;background:none;border-bottom:2px solid transparent;color:var(--fg2);font-weight:500;font-size:13.5px;margin-bottom:-1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tabs button.on{color:var(--accent);border-bottom-color:var(--accent)}
.tabs button:focus-visible{outline-offset:-2px}
.ft{display:flex;flex-wrap:wrap;gap:4px 12px;justify-content:space-between;padding:10px 16px 12px;border-top:1px solid var(--line);font-size:12.5px;color:var(--fg2)}
.ft span{min-width:0;overflow-wrap:anywhere}
.ft b{font-weight:500;color:var(--fg)}
.empty{padding:22px 16px;color:var(--fg2);text-align:center;overflow-wrap:anywhere}

.nt{display:flex;align-items:flex-start;gap:8px;margin:8px 12px 0;padding:8px 10px;border-radius:8px;font-size:13px;background:var(--warn-soft)}
.nt>span{flex:1;min-width:0;overflow-wrap:anywhere;padding-top:1px}
.nt ha-icon{color:var(--warn)}
.nt.err{background:var(--err-soft)}
.nt.err>ha-icon{color:var(--err)}
.nt .ib{margin:-8px -8px -8px 0}
.nt .ib ha-icon{color:inherit}
.r-notice:not(:empty){padding-bottom:4px}

.cf{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 12px;background:var(--soft);border-radius:8px;flex:1;min-width:0}
.cf>span{flex:1;min-width:140px;overflow-wrap:anywhere}
.LA .cf{margin:0 12px 12px}
.LC .cf{margin:0 16px 14px}

/* compact */
.a-row{display:flex;align-items:center;gap:10px;padding:12px 12px 12px 14px}
.a-pick{flex:1;min-width:0;min-height:36px;border:0;background:none;text-align:start;padding:2px 0;display:flex;flex-direction:column;justify-content:center;gap:1px;border-radius:6px}
.a-pick:disabled{color:inherit}
.LA .seg{padding:0 14px 12px}
.a-list{border-top:1px solid var(--line);padding:6px}
.a-opt{display:flex;align-items:center;gap:10px;width:100%;min-height:36px;border:0;background:none;text-align:start;padding:8px;border-radius:8px}
.a-opt:hover,.a-opt.sel{background:var(--soft)}
.a-opt>div{flex:1;min-width:0}
.cntb{font-size:12px;color:var(--fg2);font-variant-numeric:tabular-nums;flex:none}
.a-hd{display:flex;align-items:center;gap:6px;padding:8px 10px;border-bottom:1px solid var(--line);font-size:15px}
.a-hd b{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* list */
.now{margin:10px 12px 4px;padding:12px;border-radius:10px;background:var(--sb)}
.now-h{display:flex;align-items:center;gap:10px}
.now-h>div{flex:1;min-width:0}
.now .sub.live{color:var(--sc)}
.now .go.alt{border-color:var(--sc);color:var(--sc)}
.stepper{list-style:none;margin:10px 0 0;padding:0;display:flex;flex-direction:column;gap:6px}
.stepper li{display:flex;align-items:center;gap:9px;font-size:13.5px;color:var(--fg2);min-width:0}
.stepper li>span:last-child{min-width:0;overflow-wrap:anywhere}
.dot{width:20px;height:20px;border-radius:50%;border:1.5px solid var(--fg2);display:grid;place-items:center;font-size:11px;font-weight:500;flex:none;box-sizing:border-box}
.stepper li.done .dot{background:var(--sc);border-color:var(--sc);color:var(--bg)}
.stepper li.cur{color:var(--fg);font-weight:500}
.stepper li.cur .dot{border-color:var(--sc);color:var(--sc);box-shadow:0 0 0 3px var(--bg)}
.b-list{padding:6px 8px 8px}
.b-row{display:flex;align-items:center;gap:10px;padding:8px}
.b-row+.b-row{border-top:1px solid var(--line)}
.b-row>.tx{flex:1;min-width:0}

/* barista */
.hero{display:flex;flex-wrap:wrap;align-items:center;gap:16px;padding:16px}
.ring{width:104px;height:104px;position:relative;flex:none}
.ring svg{display:block;transform:rotate(-90deg)}
.ring circle{fill:none;stroke-width:7;stroke:var(--line)}
.ring circle.done{stroke:var(--sc)}
.ring circle.cur{stroke:var(--sc);animation:crc-pulse 1.2s ease-in-out infinite}
.card.st-fault .ring circle.cur{animation:none}
.card.st-completed .ring circle,.card.st-error .ring circle{stroke:var(--sc)}
@keyframes crc-pulse{50%{opacity:.35}}
.ring-c{position:absolute;inset:0;display:grid;place-items:center;color:var(--sc);font-size:24px;font-weight:700;font-variant-numeric:tabular-nums}
.hero-t{flex:1;min-width:160px;display:flex;flex-direction:column;gap:3px}
.h-st{font-size:11.5px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--sc)}
.h-nm{font-size:18px;font-weight:500;line-height:1.2;overflow-wrap:anywhere}
.chips{display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin-top:2px}
.stp{font-size:12px;padding:2px 8px;border-radius:6px;background:var(--soft);color:var(--accent);font-weight:500;overflow-wrap:anywhere}
.arr{color:var(--fg2);font-size:12px}
.big{margin-top:10px;align-self:flex-start;display:inline-flex;align-items:center;gap:8px;min-height:40px;border:0;border-radius:99px;padding:10px 20px 10px 16px;background:var(--accent);color:var(--on-accent);font-weight:500;font-size:14.5px}
.big.alt{background:transparent;border:1.5px solid var(--sc);color:var(--sc);padding:8.5px 20px 8.5px 16px}
.big:disabled{opacity:.35}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:8px;padding:0 16px 14px}
.tile{border:1px solid var(--line2);border-radius:10px;background:none;text-align:start;padding:10px 12px;display:flex;flex-direction:column;gap:3px;min-width:0}
.tile .t-n{font-weight:500;font-size:13.5px;line-height:1.25;overflow-wrap:anywhere}
.tile .t-s{font-size:12px;color:var(--fg2)}
.tile.sel{border-color:var(--accent);background:var(--soft)}
.tile:disabled{opacity:.45}

/* recipes tab */
.ed{padding:8px}
.ed-row{display:flex;align-items:center;gap:4px;padding:8px 4px 8px 8px}
.ed-row+.ed-row{border-top:1px solid var(--line)}
.ed-row>.tx{flex:1;min-width:0}
.ed-del{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 8px;background:var(--err-soft);border-radius:8px;flex:1;min-width:0}
.ed-del>span{flex:1;min-width:140px;overflow-wrap:anywhere}
.inv{margin:0 0 8px;padding:8px 10px;border-radius:8px;background:var(--warn-soft);font-size:13px;overflow-wrap:anywhere}
.inv>div{display:flex;gap:8px;align-items:flex-start}
.inv ha-icon{color:var(--warn)}
.inv ul{margin:6px 0 0;padding-inline-start:26px}
.inv li b{font-weight:500}
.add{display:flex;align-items:center;justify-content:center;gap:6px;width:100%;min-height:40px;margin-top:8px;padding:9px;border:1.5px dashed var(--line2);border-radius:10px;background:none;color:var(--accent);font-weight:500}
.btn{min-height:36px;border:1px solid var(--line2);border-radius:8px;background:none;padding:8px 14px;font-weight:500}
.btn.pri{background:var(--accent);border-color:var(--accent);color:var(--on-accent)}
.btn.dng{background:var(--err);border-color:var(--err);color:var(--bg)}
.btn:disabled{opacity:.4}
.form{display:flex;flex-direction:column;gap:10px;padding:6px}
.fl{display:flex;flex-direction:column;gap:4px;font-size:12.5px;color:var(--fg2)}
.fl input,.fl textarea,.step select,.to input{box-sizing:border-box;min-height:36px;border:1px solid var(--line2);border-radius:8px;background:var(--bg);color:var(--fg);padding:7px 10px;font-size:14px;min-width:0}
.fl input,.fl textarea{width:100%}
.fl textarea{display:block;resize:vertical;max-height:${TEXTAREA_MAX_HEIGHT}px;line-height:1.4;overflow-y:auto}
.step{border:1px solid var(--line);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:8px}
.s-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.num{width:22px;height:22px;border-radius:50%;background:var(--soft);color:var(--accent);display:grid;place-items:center;font-size:12px;font-weight:700;flex:none}
.s-top select{flex:1;min-width:120px}
.chk{display:flex;align-items:center;gap:5px;min-height:36px;font-size:13px;white-space:nowrap}
.chk input{accent-color:var(--accent);width:18px;height:18px}
.s-btns{display:flex;margin-inline-start:auto}
.s-aux{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center}
.cnt{display:flex;align-items:center;font-size:12.5px;color:var(--fg2);min-width:0}
.cnt .cn{overflow-wrap:anywhere;min-width:0;margin-inline-end:2px}
.cnt button{width:36px;height:36px;padding:0;border:0;background:none;border-radius:50%;display:grid;place-items:center;flex:none}
.cnt button span{width:26px;height:26px;box-sizing:border-box;border-radius:50%;border:1px solid var(--line2);display:grid;place-items:center;font-size:15px;line-height:1;color:var(--fg)}
.cnt button:hover span{border-color:var(--accent);color:var(--accent)}
.cnt b{min-width:16px;text-align:center;color:var(--fg);font-weight:500;font-variant-numeric:tabular-nums}
.cnt.on b{color:var(--accent);font-weight:700}
.to{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--fg2)}
.to input{width:78px;padding:5px 8px;font-size:13px}
.ferr{color:var(--err);font-size:13px;overflow-wrap:anywhere}
.hint{color:var(--fg2);font-size:12.5px}
.acts{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px}

@media (prefers-reduced-motion: reduce){.spin,.seg i.cur,.ring circle.cur{animation:none}}
`;

  // ---------------------------------------------------------------------------
  // Card
  // ---------------------------------------------------------------------------

  class CoffeeRecipeCard extends HTMLElement {
    constructor() {
      super();
      this._config = null;
      this._hass = null;
      this._watch = [];

      // Backend data
      this._data = null;
      this._recipes = [];
      this._conn = null;
      this._unsub = null;
      this._subscribing = false;
      this._subToken = 0;
      this._subError = null;
      this._retryTimer = null;
      this._retryDelay = RETRY_MIN_MS;
      this._unloadTimer = null;
      this._onConnReady = () => this._resubscribe();

      // UI state
      this._tab = "brew";
      this._picker = false;
      this._confirm = null;
      this._localSel = null;
      this._lastSel = null;
      this._pendingSel = null;
      this._selTimer = null;
      this._edit = null;
      this._del = null;
      this._formErr = null;
      this._formFor = null;
      this._formStale = false;
      this._focusHint = null;
      this._actionErr = null;
      this._pending = new Set();

      // Live nodes
      this._names = new Map();
      this._timerNodes = [];
      this._relNodes = [];
      this._timerBase = null;
      this._run = null;
      this._completedUntil = 0;
      this._tickTimer = null;

      const root = this.attachShadow({ mode: "open" });
      root.innerHTML =
        `<style>${STYLES}</style><ha-card><div class="card">` +
        '<div class="r-head"></div><div class="r-notice"></div>' +
        '<div class="r-main"></div><div class="r-foot"></div>' +
        '<span class="probe" aria-hidden="true"></span></div></ha-card>';
      this._el = {
        card: root.querySelector(".card"),
        head: root.querySelector(".r-head"),
        notice: root.querySelector(".r-notice"),
        main: root.querySelector(".r-main"),
        foot: root.querySelector(".r-foot"),
        probe: root.querySelector(".probe"),
      };
      this._html = { head: null, notice: null, main: null, foot: null };

      // Delegated listeners, added once.
      root.addEventListener("click", (ev) => this._onClick(ev));
      root.addEventListener("input", (ev) => this._onInput(ev));
      root.addEventListener("change", (ev) => this._onInput(ev));
    }

    // ----- Lovelace API ------------------------------------------------------

    static getStubConfig() {
      return { layout: "list", show_recipes_tab: true, sort: "most_brewed", confirm_brew: false };
    }

    static getConfigForm() {
      const t = stringsFor(lastLanguage || document.documentElement.lang || "en");
      const options = (field, values) =>
        values.map((value) => ({ value, label: t[`cfg_${field}_${value}`] }));
      return {
        schema: [
          {
            name: "layout",
            selector: { select: { mode: "dropdown", options: options("layout", LAYOUTS) } },
          },
          { name: "title", selector: { text: {} } },
          {
            name: "sort",
            selector: { select: { mode: "dropdown", options: options("sort", SORTS) } },
          },
          { name: "show_recipes_tab", selector: { boolean: {} } },
          { name: "confirm_brew", selector: { boolean: {} } },
          { name: "accent_color", selector: { text: {} } },
        ],
        computeLabel: (schema) => t[`cfg_${schema.name}`],
        computeHelper: (schema) => t[`cfg_${schema.name}_help`],
        assertConfig: (config) => {
          normalizeConfig(config);
        },
      };
    }

    setConfig(config) {
      const next = normalizeConfig(config);
      const prev = this._config;
      this._config = next;
      if (!next.showTab) {
        this._tab = "brew";
        this._edit = null;
        this._del = null;
        this._formErr = null;
      }
      if (prev && prev.layout !== next.layout) {
        this._picker = false;
        this._confirm = null;
      }
      this._applyAccent();
      this._update();
    }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (!hass) return;
      lastLanguage = hassLanguage(hass);
      if (first) this._subscribe();
      const watch = this._watchList(hass);
      const prev = this._watch;
      let changed = first || watch.length !== prev.length;
      for (let i = 0; !changed && i < watch.length; i++) changed = watch[i] !== prev[i];
      if (!changed) return;
      const themeChanged = watch[1] !== prev[1] || watch[2] !== prev[2] || watch[3] !== prev[3];
      this._watch = watch;
      if (first || themeChanged) this._applyAccent(true);
      this._update();
    }

    get hass() {
      return this._hass;
    }

    getCardSize() {
      const n = this._recipes.length;
      const layout = this._config ? this._config.layout : "list";
      if (layout === "compact") return 2;
      if (layout === "list") return 3 + Math.max(1, n);
      return 6 + Math.ceil(n / 2);
    }

    getGridOptions() {
      const layout = this._config ? this._config.layout : "list";
      // The height follows the content (picker, editor, progress), so rows stay "auto".
      if (layout === "barista") return { columns: 12, rows: "auto", min_columns: 12 };
      return { columns: 12, rows: "auto", min_columns: 9 };
    }

    connectedCallback() {
      if (!this._tickTimer) this._tickTimer = setInterval(() => this._tick(), 1000);
      this._subscribe();
      this._applyAccent();
      this._update();
    }

    disconnectedCallback() {
      clearInterval(this._tickTimer);
      this._tickTimer = null;
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
      clearTimeout(this._unloadTimer);
      this._unloadTimer = null;
      clearTimeout(this._selTimer);
      this._selTimer = null;
      this._pendingSel = null;
      this._dropSubscription(true);
      if (this._conn && typeof this._conn.removeEventListener === "function") {
        this._conn.removeEventListener("ready", this._onConnReady);
      }
      this._conn = null;
    }

    // ----- Data subscription -------------------------------------------------

    _subscribe() {
      if (this._unsub || this._subscribing || !this._hass || !this.isConnected) return;
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
      const conn = this._hass.connection;
      if (!conn || typeof conn.subscribeMessage !== "function") {
        this._subscribeFailed(new Error("no connection"));
        return;
      }
      if (this._conn !== conn) {
        if (this._conn && typeof this._conn.removeEventListener === "function") {
          this._conn.removeEventListener("ready", this._onConnReady);
        }
        this._conn = conn;
        // Resubscribing after a reconnect is done here (with retries), because
        // the integration may still be starting when the connection is back.
        if (typeof conn.addEventListener === "function") {
          conn.addEventListener("ready", this._onConnReady);
        }
      }
      this._subscribing = true;
      const token = ++this._subToken;
      let promise;
      try {
        promise = conn.subscribeMessage(
          (msg) => {
            if (token === this._subToken) this._onData(msg);
          },
          { type: `${DOMAIN}/subscribe_card_data` },
          { resubscribe: false }
        );
      } catch (err) {
        promise = Promise.reject(err);
      }
      Promise.resolve(promise).then(
        (unsub) => {
          if (token !== this._subToken) {
            this._callUnsub(unsub);
            return;
          }
          this._subscribing = false;
          this._unsub = typeof unsub === "function" ? unsub : () => {};
          this._retryDelay = RETRY_MIN_MS;
          if (this._subError) {
            this._subError = null;
            this._update();
          }
        },
        (err) => {
          if (token !== this._subToken) return;
          this._subscribing = false;
          this._subscribeFailed(err);
        }
      );
    }

    _subscribeFailed(err) {
      this._subError = errText(err) || "error";
      if (this.isConnected) {
        clearTimeout(this._retryTimer);
        this._retryTimer = setTimeout(() => {
          this._retryTimer = null;
          this._subscribe();
        }, this._retryDelay);
        this._retryDelay = Math.min(RETRY_MAX_MS, this._retryDelay * 2);
      }
      this._update();
    }

    _callUnsub(unsub) {
      if (typeof unsub !== "function") return;
      try {
        const result = unsub();
        if (result && typeof result.catch === "function") result.catch(() => {});
      } catch (err) {
        // The connection is gone; nothing to unsubscribe from.
      }
    }

    _dropSubscription(unsubscribe) {
      this._subToken++;
      this._subscribing = false;
      const unsub = this._unsub;
      this._unsub = null;
      if (unsubscribe) this._callUnsub(unsub);
    }

    /** The connection came back: the old subscription is gone on the server. */
    _resubscribe() {
      this._dropSubscription(false);
      this._retryDelay = RETRY_MIN_MS;
      this._subscribe();
    }

    _onData(msg) {
      const data = msg && typeof msg === "object" ? msg : { loaded: false };
      if (!data.loaded && this._data && this._data.loaded) {
        // Most likely a config entry reload: the full data follows in a moment.
        // Keep showing the last data (an open form, confirmations and the
        // selection stay untouched) and believe it only if nothing follows.
        if (!this._unloadTimer) {
          this._unloadTimer = setTimeout(() => {
            this._unloadTimer = null;
            this._applyData({ loaded: false });
          }, UNLOAD_GRACE_MS);
        }
        if (this._subError) {
          this._subError = null;
          this._update();
        }
        return;
      }
      clearTimeout(this._unloadTimer);
      this._unloadTimer = null;
      this._applyData(data);
    }

    _applyData(data) {
      this._data = data;
      const limits = Object.assign({}, DEFAULT_LIMITS, data.limits || {});
      const raw = data.loaded && Array.isArray(data.recipes) ? data.recipes : [];
      this._recipes = raw
        .filter((r) => r && r.key !== undefined && r.key !== null)
        .map((r) => {
          const key = String(r.key);
          const name = typeof r.name === "string" && r.name ? r.name : key;
          return {
            key,
            name,
            label: typeof r.label === "string" && r.label ? r.label : name,
            description: typeof r.description === "string" ? r.description : "",
            steps: (Array.isArray(r.steps) ? r.steps : []).map((s) =>
              normalizeStep(s, limits.default_timeout)
            ),
            brew_count: Number(r.brew_count) || 0,
          };
        });
      this._subError = null;
      if (this._hass) this._watch = this._watchList(this._hass);
      this._update();
    }

    // ----- Change detection --------------------------------------------------

    /** Everything from hass that the card shows; compared by identity. */
    _watchList(hass) {
      const states = hass.states || {};
      const themes = hass.themes || {};
      const list = [hassLanguage(hass), !!themes.darkMode, themes.theme, hass.selectedTheme];
      const data = this._data;
      if (data && data.loaded) {
        const e = data.entities || {};
        const m = data.machine || {};
        list.push(states[e.status], states[e.select], states[m.drink_select], states[m.start_switch]);
        (data.fault_sensors || []).forEach((id) => list.push(states[id]));
        (data.auxiliary_switches || []).forEach((id) => {
          const st = states[id];
          list.push(st && st.attributes ? st.attributes.friendly_name : undefined);
        });
      }
      return list;
    }

    // ----- Derived state -----------------------------------------------------

    _entityName(id) {
      const st = this._hass && this._hass.states ? this._hass.states[id] : null;
      const name = st && st.attributes ? st.attributes.friendly_name : null;
      if (typeof name === "string" && name.trim()) return name.trim();
      const objectId = String(id).split(".").slice(1).join(".") || String(id);
      return objectId.replace(/_/g, " ");
    }

    _switchName(id) {
      return this._names.get(id) || this._entityName(id);
    }

    _buildNames(data) {
      const names = new Map();
      const machine = data.machine || {};
      const aux = (data.auxiliary_switches || []).filter((id) => typeof id === "string");
      const faults = (data.fault_sensors || []).filter((id) => typeof id === "string");
      const machineNames = [machine.drink_select, machine.start_switch, machine.double_switch]
        .filter((id) => typeof id === "string" && id)
        .map((id) => this._entityName(id));
      const auxNames = aux.map((id) => this._entityName(id));
      const faultNames = faults.map((id) => this._entityName(id));

      // The prefix comes from the configured switches; a switch of another
      // device that a recipe happens to use must not shorten or spoil it.
      const auxPrefix = commonPrefix(auxNames, machineNames.concat(faultNames));
      aux.forEach((id, i) => names.set(id, stripPrefix(auxNames[i], auxPrefix)));
      this._recipes.forEach((r) =>
        r.steps.forEach((s) =>
          Object.keys(s.counts).forEach((id) => {
            if (!names.has(id)) names.set(id, stripPrefix(this._entityName(id), auxPrefix));
          })
        )
      );
      const faultPrefix = commonPrefix(faultNames, machineNames.concat(auxNames));
      faults.forEach((id, i) => names.set(id, stripPrefix(faultNames[i], faultPrefix)));
      this._names = names;
    }

    _selectState(c) {
      const id = c.entities.select;
      const st = id ? c.states[id] : null;
      return st && st.state !== "unavailable" ? st : null;
    }

    /** Recipe key the select entity points at, or null. */
    _entitySelection(c) {
      const st = this._selectState(c);
      if (!st) return null;
      const key = st.attributes ? st.attributes.recipe_key : null;
      if (key !== null && key !== undefined && c.byKey.has(String(key))) return String(key);
      // Older backends have no recipe_key attribute: match the option label.
      const byLabel = this._recipes.find((r) => r.label === st.state);
      return byLabel ? byLabel.key : null;
    }

    _selectedKey(c) {
      if (this._selectState(c)) {
        const fromEntity = this._entitySelection(c);
        if (this._pendingSel !== null) {
          if (fromEntity === this._pendingSel || !c.byKey.has(this._pendingSel)) {
            this._pendingSel = null;
          } else {
            return this._pendingSel;
          }
        }
        if (fromEntity !== null) {
          this._lastSel = fromEntity;
          return fromEntity;
        }
      } else {
        // No select entity: the choice is local. An entity that is only away
        // for a moment (reload) keeps its last known choice.
        const known = c.entities.select ? [this._lastSel, this._localSel] : [this._localSel];
        for (const key of known) {
          if (key !== null && c.byKey.has(key)) return key;
        }
      }
      return this._recipes.length ? this._recipes[0].key : null;
    }

    _sorted(c) {
      const list = this._recipes.slice();
      if (c.cfg.sort === "most_brewed") {
        list.sort((a, b) => b.brew_count - a.brew_count);
      } else if (c.cfg.sort === "name") {
        list.sort((a, b) => a.name.localeCompare(b.name, c.t.lang, { sensitivity: "base" }));
      }
      return list;
    }

    _ctx() {
      const hass = this._hass;
      const cfg = this._config;
      const t = stringsFor(hassLanguage(hass));
      const states = (hass && hass.states) || {};
      const data = this._data;
      const loaded = !!(data && data.loaded);
      const c = {
        t,
        cfg,
        states,
        data,
        loaded,
        dark: !!(hass && hass.themes && hass.themes.darkMode),
        title: cfg.title || t.title,
        view: cfg.showTab && this._tab === "recipes" ? "recipes" : "brew",
        entities: (loaded && data.entities) || {},
        machine: (loaded && data.machine) || {},
        limits: Object.assign({}, DEFAULT_LIMITS, (loaded && data.limits) || {}),
        drinks: loaded && Array.isArray(data.drink_options) ? data.drink_options.map(String) : [],
        aux: loaded && Array.isArray(data.auxiliary_switches) ? data.auxiliary_switches : [],
        loadError: loaded && data.load_error ? String(data.load_error) : "",
        invalid: loaded && data.invalid_recipes && typeof data.invalid_recipes === "object"
          ? data.invalid_recipes
          : {},
        byKey: new Map(this._recipes.map((r) => [r.key, r])),
        attrs: {},
        status: "idle",
        busy: false,
        offline: false,
        faults: [],
        faultText: "",
        run: null,
        timerBase: null,
        completedAt: null,
        completedUntil: 0,
      };
      if (!loaded) {
        c.recipes = [];
        c.selectedKey = null;
        c.shown = null;
        c.canBrew = false;
        return c;
      }
      this._buildNames(data);
      c.recipes = this._sorted(c);

      // Machine
      const isOffline = (id) => {
        if (!id) return false;
        const st = states[id];
        return !st || st.state === "unavailable";
      };
      c.offline = isOffline(c.machine.drink_select) || isOffline(c.machine.start_switch);
      c.faults = (Array.isArray(data.fault_sensors) ? data.fault_sensors : [])
        .filter((id) => states[id] && states[id].state === "on")
        .map((id) => this._switchName(id));
      c.faultText = c.faults.join(", ");

      // Executor status
      const stObj = c.entities.status ? states[c.entities.status] : null;
      const attrs = (stObj && stObj.attributes) || {};
      c.attrs = attrs;
      const raw = stObj ? stObj.state : "idle";
      let status =
        raw === "running" ? "running"
          : raw === "waiting_fault_clear" ? "fault"
            : raw === "error" ? "error"
              : raw === "completed" ? "completed"
                : "idle";
      const changedAt = stObj ? Date.parse(stObj.last_changed) : NaN;

      let runRecipe = null;
      if (attrs.recipe_key !== null && attrs.recipe_key !== undefined) {
        runRecipe = c.byKey.get(String(attrs.recipe_key)) || null;
      }
      if (!runRecipe && attrs.recipe_name) {
        runRecipe = this._recipes.find((r) => r.name === attrs.recipe_name) || null;
      }
      c.selectedKey = this._selectedKey(c);
      const selected = c.selectedKey !== null ? c.byKey.get(c.selectedKey) : null;

      if (status === "completed") {
        const doneAt = Date.parse(attrs.last_completed_at);
        const at = Number.isFinite(doneAt) ? doneAt : changedAt;
        const fresh = Number.isFinite(at) ? Date.now() - at < COMPLETED_HOLD_MS : false;
        // Compact and barista show one recipe: "done" belongs to that recipe only.
        const mine = cfg.layout === "list" || (runRecipe && selected && runRecipe.key === selected.key);
        if (fresh) c.completedUntil = at + COMPLETED_HOLD_MS;
        // An offline machine is the more useful thing to say than "done".
        if (fresh && mine && !c.offline) c.completedAt = at;
        else status = "idle";
      }
      c.status = status;
      c.busy = status === "running" || status === "fault";

      if (c.busy || status === "error") {
        const recipe = runRecipe || {
          key: null,
          name: attrs.recipe_name ? String(attrs.recipe_name) : "—",
          steps: [],
        };
        const total = Number(attrs.total_steps) > 0
          ? Math.floor(Number(attrs.total_steps))
          : Math.max(1, recipe.steps.length);
        // current_step is 1-based; it is 0 for a moment right after the start.
        const step = clamp(Math.floor(Number(attrs.current_step)) || 1, 1, total);
        let what = "";
        const now = attrs.current_step_drink;
        if (now) {
          what = isEntityId(now) ? this._switchName(now) : String(now);
        } else if (recipe.steps[step - 1]) {
          what = this._parts(recipe.steps[step - 1]).join(" + ");
        }
        c.run = { recipe, total, step, what };
      }
      if (c.busy) {
        // last_changed restarts on every pause and resume, so the start of the
        // run is remembered here. It is exact when the run was seen starting;
        // a card that loads mid-run can only fall back to last_changed.
        const hasKey = attrs.recipe_key !== null && attrs.recipe_key !== undefined;
        const runId = hasKey ? `k:${attrs.recipe_key}` : `n:${attrs.recipe_name}`;
        const seen = this._run;
        if (!seen || seen.id !== runId || c.run.step < seen.step) {
          this._run = {
            id: runId,
            step: c.run.step,
            start: Number.isFinite(changedAt) ? changedAt : Date.now(),
          };
        } else {
          seen.step = c.run.step;
        }
        if (status === "running") c.timerBase = this._run.start;
      } else {
        this._run = null;
      }
      c.shown = c.run ? c.run.recipe : selected;
      c.canBrew = !c.busy && status !== "error" && !c.offline && !this._pending.has("brew");
      return c;
    }

    // ----- Rendering ---------------------------------------------------------

    _update() {
      if (!this._config) return;
      const c = this._ctx();

      // Drop UI state that no longer applies.
      if (this._confirm !== null && (c.busy || c.status === "error" || !c.byKey.has(this._confirm))) {
        this._confirm = null;
      }
      if (this._del !== null && !c.byKey.has(this._del)) this._del = null;
      if (c.busy || c.status === "error") this._picker = false;

      const el = this._el;
      const cls = `card ${LAYOUT_CLASS[c.cfg.layout]} st-${c.status}${c.dark ? " dark" : ""}`;
      if (el.card.className !== cls) el.card.className = cls;

      const hints = this._focusHint;
      this._focusHint = null;
      let changed = this._setRegion("head", this._headHtml(c));
      changed = this._setRegion("notice", this._noticeHtml(c)) || changed;
      if (c.loaded && c.view === "recipes" && this._edit) {
        // The form is rendered once and then left alone: a hass update or a
        // data push must not disturb typing. Only its own actions re-render it.
        if (this._formFor !== this._edit || this._formStale) {
          this._formFor = this._edit;
          this._formStale = false;
          if (this._setRegion("main", this._formHtml(c))) {
            changed = true;
            el.main.querySelectorAll("textarea").forEach(autosize);
          }
        }
        this._syncForm(c);
      } else {
        this._formFor = null;
        changed = this._setRegion("main", this._mainHtml(c)) || changed;
      }
      changed = this._setRegion("foot", this._footHtml(c)) || changed;
      if (hints) this._focusFirst(hints);

      this._timerBase = c.timerBase;
      this._completedUntil = c.completedUntil;
      if (changed) {
        const root = this.shadowRoot;
        this._timerNodes = Array.from(root.querySelectorAll("[data-timer]"));
        this._relNodes = Array.from(root.querySelectorAll("[data-rel]"));
      }
      this._tickLive();
    }

    /** Replace a region's markup when it changed; keeps keyboard focus. */
    _setRegion(name, html) {
      if (this._html[name] === html) return false;
      const el = this._el[name];
      const active = this.shadowRoot.activeElement;
      const fid = active && el.contains(active) ? fidOf(active) : null;
      el.innerHTML = html;
      this._html[name] = html;
      if (fid) this._focusFirst([fid], el);
      return true;
    }

    /** Focus the first usable control matching one of the ids (see fidOf). */
    _focusFirst(fids, within) {
      const nodes = Array.from((within || this.shadowRoot).querySelectorAll("[data-act],[data-f]"));
      for (const fid of fids) {
        const node = nodes.find((n) => !n.disabled && !n.closest("[hidden]") && fidOf(n) === fid);
        if (node) {
          node.focus({ preventScroll: true });
          return;
        }
      }
    }

    _relative(ts, t) {
      const minutes = Math.floor((Date.now() - ts) / 60000);
      if (minutes < 1) return t.justNow;
      if (minutes < 60) return t.minAgo(minutes);
      const hours = Math.floor(minutes / 60);
      if (hours < 24) return t.hoursAgo(hours);
      return t.daysAgo(Math.floor(hours / 24));
    }

    /** Refresh the elapsed timer and the relative times in place. */
    _tickLive() {
      if (this._timerNodes.length) {
        const text = this._timerBase === null ? "0:00" : fmtElapsed(Date.now() - this._timerBase);
        for (const node of this._timerNodes) {
          if (node.textContent !== text) node.textContent = text;
        }
      }
      if (this._relNodes.length) {
        const t = stringsFor(hassLanguage(this._hass));
        for (const node of this._relNodes) {
          const text = this._relative(Number(node.dataset.rel), t);
          if (node.textContent !== text) node.textContent = text;
        }
      }
    }

    _tick() {
      if (this._completedUntil && Date.now() >= this._completedUntil) {
        this._update();
        return;
      }
      this._tickLive();
    }

    // ----- Markup: shared pieces --------------------------------------------

    _parts(step) {
      const out = [];
      if (step.drink) out.push(step.drink + (step.double ? " ×2" : ""));
      Object.keys(step.counts).forEach((id) => {
        const n = step.counts[id];
        if (n > 0) out.push(this._switchName(id) + (n > 1 ? ` ×${n}` : ""));
      });
      return out;
    }

    _chain(recipe) {
      return recipe.steps.map((s) => esc(this._parts(s).join(" + ") || "—")).join(" → ");
    }

    _statusIcon(c) {
      if (c.status === "fault" || c.status === "error") return "alert";
      return c.status === "completed" ? "check" : "coffee";
    }

    _chip(c) {
      const key = c.busy || c.status === "error" ? c.status : c.offline ? "offline" : c.status;
      return `<span class="chip${key === "offline" ? " off" : ""}">${esc(c.t[`st_${key}`])}</span>`;
    }

    _liveLine(c, recipe) {
      const t = c.t;
      if (c.status === "running") {
        const what = c.run.what ? ` · ${esc(c.run.what)}` : "";
        return (
          `${esc(t.stepOf(c.run.step, c.run.total))}${what}` +
          ' · <span class="tm" data-timer></span>'
        );
      }
      if (c.status === "fault") return esc(t.pausedAt(c.run.step, c.faultText));
      if (c.status === "error") return esc(c.attrs.error || t.unknownError);
      if (c.status === "completed") {
        return `${esc(t.done)} · <span data-rel="${Number(c.completedAt)}"></span>`;
      }
      const chain = this._chain(recipe);
      if (!c.offline) return chain;
      return `<span class="offl">${esc(t.machineOffline)}</span>${chain ? ` · ${chain}` : ""}`;
    }

    _brewLabel(c, recipe) {
      const label = c.t.brewNamed(recipe.name);
      return c.offline ? `${label}. ${c.t.offlineHint}` : label;
    }

    /** Round main button: brew the selected recipe, stop, or dismiss an error. */
    _mainBtn(c) {
      const t = c.t;
      if (c.busy) {
        return (
          `<button class="go alt" data-act="abort"${this._pending.has("abort") ? " disabled" : ""} ` +
          `aria-label="${esc(t.stop)}" title="${esc(t.stop)}">${ic("stop", 22)}</button>`
        );
      }
      if (c.status === "error") {
        return (
          `<button class="go alt" data-act="abort"${this._pending.has("abort") ? " disabled" : ""} ` +
          `aria-label="${esc(t.dismissError)}" title="${esc(t.dismissError)}">${ic("close", 22)}</button>`
        );
      }
      const recipe = c.shown;
      const label = esc(this._brewLabel(c, recipe));
      return (
        `<button class="go" data-act="brew" data-k="${esc(recipe.key)}"${c.canBrew ? "" : " disabled"} ` +
        `aria-label="${label}" title="${label}">${ic("play", 22)}</button>`
      );
    }

    _confirmBar(c, recipe) {
      const t = c.t;
      return (
        `<div class="cf"><span>${esc(t.confirmBrew(recipe.name))}</span>` +
        `<button class="btn pri" data-act="brewyes" data-k="${esc(recipe.key)}"${c.canBrew ? "" : " disabled"}>${esc(t.brew)}</button>` +
        `<button class="btn" data-act="brewno">${esc(t.cancel)}</button></div>`
      );
    }

    _segbar(c) {
      if (!c.busy) return "";
      let out = "";
      for (let i = 0; i < c.run.total; i++) {
        out += `<i class="${i < c.run.step - 1 ? "done" : i === c.run.step - 1 ? "cur" : ""}"></i>`;
      }
      return `<div class="seg" role="progressbar" aria-valuemin="0" aria-valuemax="${c.run.total}" aria-valuenow="${c.run.step}" aria-label="${esc(c.t.stepOf(c.run.step, c.run.total))}">${out}</div>`;
    }

    _emptyMsg(c) {
      const t = c.t;
      return `<div class="empty">${esc(t.noRecipes)} ${esc(c.cfg.showTab ? t.noRecipesTab : t.noRecipesNoTab)}</div>`;
    }

    /** Text shown instead of the content while there is nothing to show yet. */
    _placeholder(c) {
      if (c.loaded) return "";
      // A failed subscription is explained in the notice; older data says nothing now.
      if (this._subError) return "";
      return c.data ? c.t.notLoaded : c.t.loading;
    }

    // ----- Markup: regions ---------------------------------------------------

    _headHtml(c) {
      const t = c.t;
      if (c.cfg.layout === "compact") {
        if (c.view !== "recipes") return "";
        return (
          `<div class="a-hd"><button class="ib" data-act="tab" data-v="brew" aria-label="${esc(t.back)}" title="${esc(t.back)}">` +
          `${ic("chevron-left", 22)}</button><b>${esc(t.tabRecipes)}</b></div>`
        );
      }
      const tabs = c.cfg.showTab
        ? '<div class="tabs" role="tablist">' +
          ["brew", "recipes"]
            .map(
              (v) =>
                `<button role="tab" aria-selected="${c.view === v}" class="${c.view === v ? "on" : ""}" ` +
                `data-act="tab" data-v="${v}">${esc(v === "brew" ? t.tabBrew : t.tabRecipes)}</button>`
            )
            .join("") +
          "</div>"
        : "";
      const chip = c.loaded ? this._chip(c) : "";
      return (
        `<div class="hd"><div class="ttl">${ic("coffee", 22)}<span title="${esc(c.title)}">${esc(c.title)}</span></div>` +
        `${chip}</div>${tabs}`
      );
    }

    _noticeHtml(c) {
      const t = c.t;
      let out = "";
      if (this._subError) {
        out += `<div class="nt" role="status">${ic("alert", 18)}<span>${esc(t.subError(this._subError))}</span></div>`;
      }
      if (c.loadError) {
        const reason = t.loadError(c.loadError).trim();
        out +=
          `<div class="nt" role="status">${ic("alert", 18)}<span>${esc(reason)}${/[.!?…]$/.test(reason) ? "" : "."} ` +
          `${esc(t.loadErrorHint)}</span></div>`;
      }
      if (c.loaded && c.faults.length && c.status !== "fault" && c.status !== "error") {
        out += `<div class="nt" role="status">${ic("alert", 18)}<span>${esc(t.faultNotice(c.faultText))}</span></div>`;
      }
      if (this._actionErr) {
        out +=
          `<div class="nt err" role="alert">${ic("alert", 18)}<span>${esc(t.actionFailed(this._actionErr))}</span>` +
          `<button class="ib" data-act="clearerr" aria-label="${esc(t.close)}" title="${esc(t.close)}">${ic("close", 18)}</button></div>`;
      }
      return out;
    }

    _mainHtml(c) {
      if (!c.loaded) {
        const text = this._placeholder(c);
        if (!text) return "";
        if (c.cfg.layout === "compact") {
          return (
            `<div class="a-row"><div class="ico">${ic("coffee", 22)}</div>` +
            `<div class="a-pick"><span class="sub">${esc(text)}</span></div></div>`
          );
        }
        return `<div class="empty">${esc(text)}</div>`;
      }
      if (c.view === "recipes") return this._editorHtml(c);
      if (c.cfg.layout === "compact") return this._compactHtml(c);
      if (c.cfg.layout === "barista") return this._baristaHtml(c);
      return this._listHtml(c);
    }

    _footHtml(c) {
      if (!c.loaded || c.view !== "brew" || c.cfg.layout === "compact") return "";
      if (!c.recipes.length && !c.run) return "";
      const t = c.t;
      const name = c.attrs.last_recipe;
      const at = Date.parse(c.attrs.last_completed_at);
      const last = name
        ? `<b>${esc(name)}</b>${Number.isFinite(at) ? ` · <span data-rel="${at}"></span>` : ""}`
        : esc(t.neverBrewed);
      const total = Number.isFinite(Number(c.data.total_brews))
        ? Number(c.data.total_brews)
        : this._recipes.reduce((sum, r) => sum + r.brew_count, 0);
      return (
        `<div class="ft"><span>${esc(t.last)}: ${last}</span>` +
        `<span>${esc(t.total)}: <b>${esc(total)}</b></span></div>`
      );
    }

    // ----- Markup: layouts ---------------------------------------------------

    _compactHtml(c) {
      const t = c.t;
      const pen = c.cfg.showTab
        ? `<button class="ib" data-act="tab" data-v="recipes" aria-label="${esc(t.editRecipes)}" title="${esc(t.editRecipes)}">${ic("pencil", 20)}</button>`
        : "";
      const recipe = c.shown;
      if (!recipe) {
        const hint = esc(c.cfg.showTab ? t.noRecipesPencil : t.noRecipesNoTab);
        return (
          `<div class="a-row"><div class="ico">${ic("coffee", 22)}</div>` +
          `<div class="a-pick"><span class="sub">${esc(t.noRecipes)} ${hint}</span></div>${pen}</div>`
        );
      }
      const lock = c.busy || c.status === "error";
      const open = this._picker && !lock;
      let out =
        `<div class="a-row"><div class="ico">${c.status === "running" ? '<span class="spin"></span>' : ""}` +
        `${ic(this._statusIcon(c), 22)}</div>` +
        `<button class="a-pick" data-act="picker"${lock ? " disabled" : ""} aria-expanded="${open}" title="${esc(lock ? recipe.name : t.chooseRecipe)}">` +
        `<span class="nm"><span>${esc(recipe.name)}</span>${lock ? "" : ic(open ? "chevron-up" : "chevron-down", 18)}</span>` +
        `<span class="sub live">${this._liveLine(c, recipe)}</span></button>${pen}${this._mainBtn(c)}</div>` +
        this._segbar(c);
      if (this._confirm !== null && c.byKey.has(this._confirm)) {
        out += this._confirmBar(c, c.byKey.get(this._confirm));
      }
      if (open) {
        out +=
          '<div class="a-list">' +
          c.recipes
            .map(
              (r) =>
                `<button class="a-opt${r.key === c.selectedKey ? " sel" : ""}" data-act="select" data-k="${esc(r.key)}" aria-pressed="${r.key === c.selectedKey}">` +
                `<div><div class="nm"><span>${esc(r.name)}</span></div><div class="sub">${this._chain(r)}</div></div>` +
                `<span class="cntb">${esc(r.brew_count)}×</span></button>`
            )
            .join("") +
          "</div>";
      }
      return out;
    }

    _stepper(c) {
      let out = "";
      for (let i = 0; i < c.run.total; i++) {
        const done = i < c.run.step - 1;
        const cur = i === c.run.step - 1;
        const step = c.run.recipe.steps.length === c.run.total ? c.run.recipe.steps[i] : null;
        const label = step ? this._parts(step).join(" + ") || "—" : c.t.stepN(i + 1);
        out +=
          `<li class="${done ? "done" : cur ? "cur" : ""}"${cur ? ' aria-current="step"' : ""}>` +
          `<span class="dot">${done ? ic("check", 13) : i + 1}</span><span>${esc(label)}</span></li>`;
      }
      return `<ol class="stepper">${out}</ol>`;
    }

    _listHtml(c) {
      const t = c.t;
      let now = "";
      if (c.run) {
        const recipe = c.run.recipe;
        now =
          `<div class="now"><div class="now-h"><div><div class="nm"><span title="${esc(recipe.name)}">${esc(recipe.name)}</span></div>` +
          `<div class="sub live">${this._liveLine(c, recipe)}</div></div>${this._mainBtn(c)}</div>` +
          `${c.busy ? this._stepper(c) : ""}</div>`;
      }
      if (!c.recipes.length) return now + this._emptyMsg(c);
      const rows = c.recipes
        .map((r) => {
          if (this._confirm === r.key) return `<div class="b-row">${this._confirmBar(c, r)}</div>`;
          const label = esc(this._brewLabel(c, r));
          return (
            `<div class="b-row"><div class="ico sm">${ic("coffee", 19)}</div>` +
            `<div class="tx"${r.description ? ` title="${esc(r.description)}"` : ""}><div class="nm"><span>${esc(r.name)}</span></div>` +
            `<div class="sub">${this._chain(r)}</div></div>` +
            `<span class="cntb">${esc(r.brew_count)}×</span>` +
            `<button class="go sm" data-act="brew" data-k="${esc(r.key)}"${c.canBrew ? "" : " disabled"} aria-label="${label}" title="${label}">${ic("play", 20)}</button></div>`
          );
        })
        .join("");
      return `${now}<div class="b-list">${rows}</div>`;
    }

    _ring(c) {
      const R = 44;
      const C = 2 * Math.PI * R;
      const n = c.busy ? c.run.total : 1;
      const gap = n > 1 ? Math.min(4, C / n / 3) : 0;
      const len = C / n - gap;
      let out = "";
      for (let i = 0; i < n; i++) {
        const cls = c.busy ? (i < c.run.step - 1 ? "done" : i === c.run.step - 1 ? "cur" : "") : "";
        out +=
          `<circle cx="52" cy="52" r="${R}" class="${cls}" stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" ` +
          `stroke-dashoffset="${((-i * C) / n).toFixed(2)}"/>`;
      }
      return `<svg width="104" height="104" viewBox="0 0 104 104" aria-hidden="true">${out}</svg>`;
    }

    _baristaHtml(c) {
      const t = c.t;
      const recipe = c.shown;
      if (!recipe) return this._emptyMsg(c);
      const lock = c.busy || c.status === "error";
      const center =
        c.status === "running" ? `${c.run.step}/${c.run.total}` : ic(this._statusIcon(c), 34);
      const sub =
        c.status === "idle"
          ? '<div class="chips">' +
            recipe.steps
              .map((s) => `<span class="stp">${esc(this._parts(s).join(" + ") || "—")}</span>`)
              .join('<span class="arr">→</span>') +
            "</div>"
          : `<div class="sub live">${this._liveLine(c, recipe)}</div>`;
      let btn;
      if (c.busy) {
        btn = `<button class="big alt" data-act="abort"${this._pending.has("abort") ? " disabled" : ""}>${ic("stop", 20)}${esc(t.stop)}</button>`;
      } else if (c.status === "error") {
        btn = `<button class="big alt" data-act="abort"${this._pending.has("abort") ? " disabled" : ""}>${ic("close", 20)}${esc(t.dismiss)}</button>`;
      } else {
        btn =
          `<button class="big" data-act="brew" data-k="${esc(recipe.key)}"${c.canBrew ? "" : " disabled"}` +
          `${c.offline ? ` title="${esc(t.offlineHint)}" aria-label="${esc(this._brewLabel(c, recipe))}"` : ""}>${ic("play", 20)}${esc(t.brew)}</button>`;
      }
      const statusKey = lock ? c.status : c.offline ? "offline" : c.status;
      let out =
        `<div class="hero"><div class="ring">${this._ring(c)}<div class="ring-c">${center}</div></div>` +
        `<div class="hero-t"><span class="h-st">${esc(t[`st_${statusKey}`])}</span>` +
        `<span class="h-nm">${esc(recipe.name)}</span>${sub}${btn}</div></div>`;
      if (this._confirm !== null && c.byKey.has(this._confirm)) {
        out += this._confirmBar(c, c.byKey.get(this._confirm));
      }
      out +=
        '<div class="tiles">' +
        c.recipes
          .map(
            (r) =>
              `<button class="tile${r.key === c.selectedKey ? " sel" : ""}" data-act="select" data-k="${esc(r.key)}"${lock ? " disabled" : ""} aria-pressed="${r.key === c.selectedKey}">` +
              `<span class="t-n">${esc(r.name)}</span>` +
              `<span class="t-s">${esc(t.steps(r.steps.length))} · ${esc(r.brew_count)}×</span></button>`
          )
          .join("") +
        "</div>";
      return out;
    }

    // ----- Markup: recipes tab ----------------------------------------------

    _editorHtml(c) {
      const t = c.t;
      const readOnly = !!c.loadError;
      const deleting = this._pending.has("delete");
      const invalidKeys = Object.keys(c.invalid);
      let note = "";
      if (invalidKeys.length) {
        note =
          `<div class="inv"><div>${ic("alert", 18)}<span>${esc(t.invalidNote(invalidKeys.length))}</span></div><ul>` +
          invalidKeys
            .map((key) => `<li><b>${esc(key)}</b>: ${esc(c.invalid[key])}</li>`)
            .join("") +
          "</ul></div>";
      }
      const rows = c.recipes
        .map((r) => {
          const key = esc(r.key);
          if (this._del === r.key) {
            return (
              `<div class="ed-row"><div class="ed-del"><span>${esc(t.confirmDelete(r.name))}</span>` +
              `<button class="btn dng" data-act="delyes" data-k="${key}"${deleting || readOnly ? " disabled" : ""}>${esc(t.del)}</button>` +
              `<button class="btn" data-act="delno">${esc(t.keep)}</button></div></div>`
            );
          }
          return (
            `<div class="ed-row"><div class="tx"${r.description ? ` title="${esc(r.description)}"` : ""}>` +
            `<div class="nm"><span>${esc(r.name)}</span></div><div class="sub">${this._chain(r)}</div></div>` +
            `<button class="ib" data-act="edit" data-k="${key}" aria-label="${esc(`${t.edit}: ${r.name}`)}" title="${esc(t.edit)}">${ic("pencil", 19)}</button>` +
            `<button class="ib" data-act="dup" data-k="${key}" aria-label="${esc(`${t.duplicate}: ${r.name}`)}" title="${esc(t.duplicate)}">${ic("content-copy", 19)}</button>` +
            `<button class="ib" data-act="del" data-k="${key}"${readOnly ? " disabled" : ""} aria-label="${esc(`${t.del}: ${r.name}`)}" title="${esc(readOnly ? t.loadErrorHint : t.del)}">${ic("delete-outline", 19)}</button></div>`
          );
        })
        .join("");
      return (
        `<div class="ed">${note}${rows || `<div class="empty">${esc(t.noRecipes)}</div>`}` +
        `<button class="add" data-act="new">${ic("plus", 18)}${esc(t.newRecipe)}</button></div>`
      );
    }

    _formHtml(c) {
      const t = c.t;
      const e = this._edit;
      const L = c.limits;
      const hasDouble = !!c.machine.double_switch;
      const steps = e.steps
        .map((s, i) => {
          // A drink the machine no longer lists stays selectable.
          const drinks = c.drinks.slice();
          if (s.drink && !drinks.includes(s.drink)) drinks.push(s.drink);
          const switches = c.aux.slice();
          Object.keys(s.counts).forEach((id) => {
            if (!switches.includes(id)) switches.push(id);
          });
          const counters = switches
            .map((id) => {
              const n = s.counts[id] || 0;
              const name = this._switchName(id);
              return (
                `<div class="cnt${n ? " on" : ""}"><span class="cn">${esc(name)}</span>` +
                `<button data-act="cnt" data-i="${i}" data-sw="${esc(id)}" data-d="-1" aria-label="${esc(t.fewer(name))}"><span>−</span></button>` +
                `<b aria-live="polite">${n}</b>` +
                `<button data-act="cnt" data-i="${i}" data-sw="${esc(id)}" data-d="1" aria-label="${esc(t.more(name))}"><span>+</span></button></div>`
              );
            })
            .join("");
          return (
            `<div class="step"><div class="s-top"><span class="num">${i + 1}</span>` +
            `<select data-f="drink" data-i="${i}" aria-label="${esc(t.stepDrink(i + 1))}"><option value="">${esc(t.noDrink)}</option>` +
            drinks
              .map((d) => `<option value="${esc(d)}"${d === s.drink ? " selected" : ""}>${esc(d)}</option>`)
              .join("") +
            "</select>" +
            `<label class="chk"${hasDouble && s.drink ? "" : " hidden"}><input type="checkbox" data-f="double" data-i="${i}"${s.double ? " checked" : ""}>${esc(t.double)}</label>` +
            '<span class="s-btns">' +
            `<button class="ib" data-act="up" data-i="${i}"${i === 0 ? " disabled" : ""} aria-label="${esc(t.moveUp)}" title="${esc(t.moveUp)}">${ic("chevron-up", 20)}</button>` +
            `<button class="ib" data-act="dn" data-i="${i}"${i === e.steps.length - 1 ? " disabled" : ""} aria-label="${esc(t.moveDown)}" title="${esc(t.moveDown)}">${ic("chevron-down", 20)}</button>` +
            `<button class="ib" data-act="rm" data-i="${i}"${e.steps.length === 1 ? " disabled" : ""} aria-label="${esc(t.removeStep)}" title="${esc(t.removeStep)}">${ic("delete-outline", 19)}</button>` +
            "</span></div>" +
            `<div class="s-aux">${counters}<label class="to">${esc(t.timeout)}` +
            `<input type="number" inputmode="numeric" min="${Number(L.min_timeout)}" max="${Number(L.max_timeout)}" step="10" data-f="timeout" data-i="${i}" value="${esc(s.timeout)}"></label></div></div>`
          );
        })
        .join("");
      return (
        '<div class="ed"><div class="form">' +
        `<label class="fl">${esc(t.name)}<input type="text" data-f="name" maxlength="120" value="${esc(e.name)}" placeholder="${esc(t.namePlaceholder)}" autocomplete="off"></label>` +
        // The parser drops one newline right after <textarea>; give it one to drop.
        `<label class="fl">${esc(t.description)}<textarea data-f="description" rows="1" autocomplete="off">` +
        "\n" +
        `${esc(e.description)}</textarea></label>` +
        steps +
        `<button class="add" data-act="addstep">${ic("plus", 18)}${esc(t.addStep)}</button>` +
        '<div class="ferr" role="alert" hidden></div><div class="hint" hidden></div>' +
        `<div class="acts"><button class="btn" data-act="cancel">${esc(t.cancel)}</button>` +
        `<button class="btn pri" data-act="save">${esc(t.save)}</button></div></div></div>`
      );
    }

    /** Update the parts of the open form that depend on outside state, in place. */
    _syncForm(c) {
      const main = this._el.main;
      const saving = this._pending.has("save");
      const readOnly = !!c.loadError;
      const save = main.querySelector('[data-act="save"]');
      if (save) {
        save.disabled = saving || readOnly;
        const label = saving ? c.t.saving : c.t.save;
        if (save.textContent !== label) save.textContent = label;
      }
      const cancel = main.querySelector('[data-act="cancel"]');
      if (cancel) cancel.disabled = saving;
      const err = main.querySelector(".ferr");
      if (err) {
        const text = this._formErr || "";
        if (err.textContent !== text) err.textContent = text;
        err.hidden = !text;
      }
      const hint = main.querySelector(".hint");
      if (hint) {
        const text = readOnly ? c.t.loadErrorHint : "";
        if (hint.textContent !== text) hint.textContent = text;
        hint.hidden = !text;
      }
    }

    // ----- Events ------------------------------------------------------------

    _onClick(ev) {
      const target = ev.target instanceof Element ? ev.target.closest("[data-act]") : null;
      if (!target || target.disabled || !this.shadowRoot.contains(target)) return;
      this._act(target.dataset, target);
    }

    _onInput(ev) {
      const target = ev.target;
      const field = target && target.dataset ? target.dataset.f : null;
      const e = this._edit;
      if (!field || !e) return;
      if (field === "name") {
        e.name = target.value;
        return;
      }
      if (field === "description") {
        e.description = target.value;
        e.descriptionEdited = true;
        autosize(target);
        return;
      }
      const step = e.steps[Number(target.dataset.i)];
      if (!step) return;
      if (field === "drink") {
        step.drink = target.value;
        const box = target.closest(".step");
        const label = box ? box.querySelector(".chk") : null;
        const hasDouble = !!(this._data && this._data.machine && this._data.machine.double_switch);
        if (label) label.hidden = !(hasDouble && step.drink);
      } else if (field === "double") {
        step.double = !!target.checked;
      } else if (field === "timeout") {
        step.timeout = target.value;
      }
    }

    _act(d, node) {
      const e = this._edit;
      const i = Number(d.i);
      switch (d.act) {
        case "tab":
          this._tab = d.v === "recipes" ? "recipes" : "brew";
          this._del = null;
          this._picker = false;
          this._confirm = null;
          // A compact card swaps the whole view, so the pressed button is gone.
          if (this._config.layout === "compact") {
            this._focusHint = [actFid("tab", "", this._tab === "recipes" ? "brew" : "recipes")];
          }
          break;
        case "picker":
          this._picker = !this._picker;
          this._confirm = null;
          break;
        case "select":
          this._select(d.k);
          return;
        case "brew":
          if (this._config.confirm && this._confirm !== d.k) {
            this._confirm = d.k;
            this._picker = false;
            this._focusHint = [actFid("brewyes", d.k)];
            break;
          }
          this._brew(d.k);
          return;
        case "brewyes":
          this._brew(d.k);
          return;
        case "brewno":
          this._focusHint = [actFid("brew", this._confirm)];
          this._confirm = null;
          break;
        case "abort":
          this._call("abort", () => this._service(DOMAIN, "abort_recipe", {}));
          return;
        case "clearerr":
          this._actionErr = null;
          break;
        case "new":
          this._openForm(null, false);
          break;
        case "edit":
          this._openForm(d.k, false);
          break;
        case "dup":
          this._openForm(d.k, true);
          break;
        case "del":
          this._del = d.k;
          this._focusHint = [actFid("delno")];
          break;
        case "delno":
          this._focusHint = [actFid("del", this._del)];
          this._del = null;
          break;
        case "delyes":
          this._delete(d.k);
          return;
        case "addstep":
          if (!e) return;
          e.steps.push(this._blankStep());
          this._formStale = true;
          this._focusHint = [`f:drink:${e.steps.length - 1}`];
          break;
        case "rm":
          if (!e || e.steps.length < 2 || !e.steps[i]) return;
          e.steps.splice(i, 1);
          this._formStale = true;
          this._focusHint = [actFid("rm", "", "", Math.min(i, e.steps.length - 1)), actFid("addstep")];
          break;
        case "up":
          if (!e || i < 1 || !e.steps[i]) return;
          e.steps.splice(i - 1, 0, e.steps.splice(i, 1)[0]);
          this._formStale = true;
          this._focusHint = [actFid("up", "", "", i - 1), actFid("dn", "", "", i - 1)];
          break;
        case "dn":
          if (!e || i >= e.steps.length - 1 || !e.steps[i]) return;
          e.steps.splice(i + 1, 0, e.steps.splice(i, 1)[0]);
          this._formStale = true;
          this._focusHint = [actFid("dn", "", "", i + 1), actFid("up", "", "", i + 1)];
          break;
        case "cnt": {
          // Updated in place: no re-render, so focus and typed text stay.
          if (!e || !e.steps[i]) return;
          const step = e.steps[i];
          const max = this._limits().max_switch_count;
          const n = clamp((step.counts[d.sw] || 0) + Number(d.d), 0, max);
          if (n > 0) step.counts[d.sw] = n;
          else delete step.counts[d.sw];
          const box = node.closest(".cnt");
          if (box) {
            box.classList.toggle("on", n > 0);
            const value = box.querySelector("b");
            if (value) value.textContent = String(n);
          }
          return;
        }
        case "cancel":
          this._focusHint = e && e.key ? [actFid("edit", e.key), actFid("new")] : [actFid("new")];
          this._edit = null;
          this._formErr = null;
          break;
        case "save":
          this._save();
          return;
        default:
          return;
      }
      this._update();
    }

    // ----- Actions -----------------------------------------------------------

    _limits() {
      return Object.assign({}, DEFAULT_LIMITS, (this._data && this._data.limits) || {});
    }

    _blankStep() {
      return { drink: "", double: false, timeout: this._limits().default_timeout, counts: {} };
    }

    /** callService without the frontend's own error toast: errors are shown in the card. */
    _service(domain, service, data) {
      return this._hass.callService(domain, service, data, undefined, false);
    }

    /** Run one backend call; a second call of the same kind is ignored meanwhile. */
    _call(kind, fn) {
      if (this._pending.has(kind) || !this._hass) return Promise.resolve(false);
      this._pending.add(kind);
      this._actionErr = null;
      this._update();
      let promise;
      try {
        promise = Promise.resolve(fn());
      } catch (err) {
        promise = Promise.reject(err);
      }
      return promise
        .then(
          () => true,
          (err) => {
            this._actionErr = errText(err) || "error";
            return false;
          }
        )
        .then((ok) => {
          this._pending.delete(kind);
          this._update();
          return ok;
        });
    }

    _brew(key) {
      if (!this._recipes.some((r) => r.key === key)) return;
      this._confirm = null;
      this._picker = false;
      this._call("brew", () => this._service(DOMAIN, "brew_recipe", { recipe_name: key }));
    }

    _select(key) {
      const recipe = this._recipes.find((r) => r.key === key);
      if (!recipe || !this._hass) return;
      this._picker = false;
      this._confirm = null;
      this._localSel = key;
      this._lastSel = key;
      this._focusHint = [actFid("picker"), actFid("select", key)];
      const entityId = this._data && this._data.entities ? this._data.entities.select : null;
      const st = entityId ? this._hass.states[entityId] : null;
      if (st && st.state !== "unavailable") {
        // Optimistic: shown at once, the shared select entity follows.
        this._pendingSel = key;
        clearTimeout(this._selTimer);
        this._actionErr = null;
        this._service("select", "select_option", { entity_id: entityId, option: recipe.label }).then(
          () => {
            this._selTimer = setTimeout(() => {
              if (this._pendingSel !== key) return;
              this._pendingSel = null;
              this._update();
            }, SELECT_CONFIRM_MS);
          },
          (err) => {
            if (this._pendingSel === key) this._pendingSel = null;
            this._actionErr = errText(err) || "error";
            this._update();
          }
        );
      }
      this._update();
    }

    _delete(key) {
      this._call("delete", () => this._service(DOMAIN, "delete_recipe", { recipe_name: key })).then(
        (ok) => {
          if (ok && this._del === key) {
            this._del = null;
            this._update();
          }
        }
      );
    }

    _openForm(key, copy) {
      const t = stringsFor(hassLanguage(this._hass));
      let model;
      if (key === null) {
        model = { key: null, name: "", description: "", steps: [this._blankStep()] };
      } else {
        const recipe = this._recipes.find((r) => r.key === key);
        if (!recipe) return;
        model = {
          key: copy ? null : recipe.key,
          name: copy ? recipe.name + t.copySuffix : recipe.name,
          description: recipe.description,
          steps: recipe.steps.map((s) => ({
            drink: s.drink,
            double: s.double,
            timeout: s.timeout,
            counts: Object.assign({}, s.counts),
          })),
        };
        if (!model.steps.length) model.steps.push(this._blankStep());
      }
      this._edit = model;
      this._del = null;
      this._formErr = null;
      // A new recipe or a copy needs a name first; an edit may be about one counter.
      if (!model.key) this._focusHint = ["f:name:"];
    }

    _formError(text) {
      this._formErr = text;
      this._update();
    }

    _save() {
      const e = this._edit;
      if (!e || this._pending.has("save") || !this._hass) return;
      const t = stringsFor(hassLanguage(this._hass));
      const L = this._limits();
      const name = String(e.name || "").trim();
      if (!name) {
        this._formError(t.errName);
        return;
      }
      const steps = [];
      for (let i = 0; i < e.steps.length; i++) {
        const s = e.steps[i];
        const counts = {};
        Object.keys(s.counts).forEach((id) => {
          const n = clamp(Math.floor(Number(s.counts[id])) || 0, 0, L.max_switch_count);
          if (n >= 1) counts[id] = n;
        });
        if (!s.drink && !Object.keys(counts).length) {
          this._formError(t.errEmptyStep(i + 1));
          return;
        }
        const rawTimeout = String(s.timeout).trim();
        const timeout = Number(rawTimeout);
        if (!/^\d+$/.test(rawTimeout) || timeout < L.min_timeout || timeout > L.max_timeout) {
          this._formError(t.errTimeout(i + 1, L.min_timeout, L.max_timeout));
          return;
        }
        const out = {};
        if (s.drink) out.drink = s.drink;
        out.double = !!(s.drink && s.double);
        out.timeout = timeout;
        out.switch_counts = counts;
        steps.push(out);
      }
      // A new recipe must not reuse a name; the backend also checks the key.
      if (!e.key && this._recipes.some((r) => r.name.trim().toLowerCase() === name.toLowerCase())) {
        this._formError(t.errDuplicate);
        return;
      }
      const message = {
        type: `${DOMAIN}/save_recipe`,
        name,
        // An untouched description goes back exactly as it was stored.
        description: e.descriptionEdited ? String(e.description || "").trim() : String(e.description || ""),
        steps,
      };
      if (e.key) message.key = e.key;

      this._pending.add("save");
      this._formErr = null;
      this._update();
      let promise;
      try {
        promise = Promise.resolve(this._hass.callWS(message));
      } catch (err) {
        promise = Promise.reject(err);
      }
      promise.then(
        () => {
          this._pending.delete("save");
          if (this._edit === e) {
            this._edit = null;
            this._formErr = null;
            this._focusHint = [actFid("new")];
          }
          this._update();
        },
        (err) => {
          this._pending.delete("save");
          if (this._edit === e) this._formErr = errText(err) || "error";
          this._update();
        }
      );
    }

    // ----- Accent ------------------------------------------------------------

    /** Text colour (dark or light) readable on the given accent. */
    _contrastOn(accent) {
      const probe = this._el.probe;
      probe.style.color = "";
      probe.style.color = accent;
      const rgb = this.isConnected ? parseColor(getComputedStyle(probe).color) : null;
      if (!rgb) return ON_ACCENT_LIGHT;
      const lin = rgb.map((v) => {
        const x = clamp(v, 0, 255) / 255;
        return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
      });
      const luminance = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
      return luminance > 0.36 ? ON_ACCENT_DARK : ON_ACCENT_LIGHT;
    }

    _applyAccent(again) {
      if (!this._config) return;
      const dark = !!(this._hass && this._hass.themes && this._hass.themes.darkMode);
      const custom = this._config.accent;
      let accent = dark ? ACCENT_DARK : ACCENT_LIGHT;
      let onAccent = dark ? ON_ACCENT_DARK : ON_ACCENT_LIGHT;
      if (custom === "theme") {
        accent = "var(--primary-color, #03a9f4)";
        onAccent = this._contrastOn(accent);
      } else if (custom && typeof CSS !== "undefined" && CSS.supports && CSS.supports("color", custom)) {
        accent = custom;
        onAccent = this._contrastOn(accent);
      }
      const style = this._el.card.style;
      style.setProperty("--accent", accent);
      style.setProperty("--on-accent", onAccent);
      // Theme variables may land after this hass update: measure once more.
      if (again && custom && typeof requestAnimationFrame === "function") {
        requestAnimationFrame(() => this._applyAccent(false));
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Registration
  // ---------------------------------------------------------------------------

  if (!customElements.get(CARD_TAG)) {
    customElements.define(CARD_TAG, CoffeeRecipeCard);
  }
  window.customCards = window.customCards || [];
  if (!window.customCards.some((card) => card.type === CARD_TAG)) {
    window.customCards.push({
      type: CARD_TAG,
      name: "Coffee Recipe Card",
      description:
        "Brew, watch and edit Coffee Recipe Manager recipes: compact, list or barista layout.",
      preview: true,
      documentationURL: DOCS_URL,
    });
  }
  console.info(
    `%c COFFEE-RECIPE-CARD %c v${CARD_VERSION} `,
    "color:#fff;background:#9c561d;font-weight:700;border-radius:3px 0 0 3px",
    "color:#9c561d;background:#f4e8dc;font-weight:700;border-radius:0 3px 3px 0"
  );
})();
