import { api, createI18n, el, toast, confirmDialog } from "./ui.js";
import { STRINGS } from "./strings.js";

const i18n = await createI18n(STRINGS);
const { t } = i18n;
const token = new URLSearchParams(location.search).get("t") ?? "";
const mediaUrl = (id) => `/media/${id}?t=${token}`;

let viewData = null;
let tab = "watch";
let showConnect = false;
let showAdd = false;
let connectInput = "";
let appInput = "";
let telegramToken = "";
let telegramChat = "";
let apiKeyInput = "";
let pollTimer = null;

function errorText(error) {
  const code = String(error?.message ?? "");
  const text = t(code);
  return text === code ? t("job_failed") : text;
}

function money(minor, currency, exponent) {
  const settings = viewData?.settings ?? {};
  const locale = settings.locale && settings.currency === currency ? settings.locale : undefined;
  try {
    return new Intl.NumberFormat(locale ?? (i18n.lang === "ru" ? "ru-RU" : "en-US"), {
      style: "currency",
      currency: currency || "USD",
      minimumFractionDigits: exponent ?? 2,
      maximumFractionDigits: exponent ?? 2,
    }).format((minor ?? 0) / 10 ** (exponent ?? 2));
  } catch {
    return `${currency} ${minor}`;
  }
}

function moneyFor(game, minor) {
  const settings = viewData?.settings ?? {};
  return money(minor, game.price?.currency ?? settings.currency, settings.exponent ?? 2);
}

function dateText(ts) {
  if (!ts) return t("never_checked");
  const locale = i18n.lang === "ru" ? "ru-RU" : "en-US";
  return new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(ts * 1000));
}

async function refresh(appid) {
  viewData = await api("view", appid ? { appid } : {});
  render();
  schedulePoll();
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (viewData?.job && !viewData.job.done) {
    pollTimer = setTimeout(() => refresh().catch(() => {}), 1200);
  }
}

async function connectWishlist() {
  const value = document.querySelector("#connect-input")?.value ?? connectInput;
  try {
    await api("connect_wishlist", { input: value.trim() });
    showConnect = false;
    await refresh();
  } catch (error) {
    toast(errorText(error), true);
    if (String(error?.message) === "wishlist_private") {
      viewData = await api("view", {}).catch(() => viewData);
      render();
    }
  }
}

async function addGame() {
  const value = document.querySelector("#app-input")?.value ?? appInput;
  try {
    await api("add_game", { input: value.trim() });
    appInput = "";
    showAdd = false;
    toast(t("game_added"));
    await refresh();
  } catch (error) {
    toast(errorText(error), true);
  }
}

function renderSidebar() {
  const games = viewData?.games ?? [];
  const items = games.map((game) => {
    const badge = game.below_target
      ? el("span", { class: "badge ok" }, t("below_badge"))
      : game.wrong_currency
        ? el("span", { class: "badge warn" }, t("wrong_badge"))
        : "";
    return el("button", {
      class: "watch-item" + (viewData.selected?.appid === game.appid ? " on" : ""),
      onclick: () => { tab = "watch"; refresh(game.appid); },
    },
      el("img", { src: mediaUrl(game.cover), alt: "" }),
      el("span", { class: "watch-meta" },
        el("span", { class: "watch-name", title: game.name }, game.name),
        el("span", { class: "watch-sub" },
          el("span", { class: "watch-price" },
            game.price ? moneyFor(game, game.price.final_minor) : t("no_price")),
          badge)));
  });
  const connectForm = showConnect
    ? el("div", { class: "side-form" },
        el("input", {
          type: "text", id: "connect-input", placeholder: t("profile_ph"),
          value: connectInput, oninput: (e) => { connectInput = e.target.value; },
          onkeydown: (e) => { if (e.key === "Enter") connectWishlist(); },
        }),
        el("p", { class: "hint" }, t("profile_hint")),
        el("button", { class: "btn primary", onclick: connectWishlist }, t("connect")))
    : null;
  const addForm = showAdd
    ? el("div", { class: "side-form" },
        el("input", {
          type: "text", id: "app-input", placeholder: t("app_input_ph"),
          value: appInput, oninput: (e) => { appInput = e.target.value; },
          onkeydown: (e) => { if (e.key === "Enter") addGame(); },
        }),
        el("button", { class: "btn primary", onclick: addGame }, t("add")))
    : null;
  return el("aside", { class: "side" },
    el("div", { class: "brand" }, el("i", {}, "S"), t("app_title")),
    el("div", { class: "side-actions" },
      el("button", { class: "btn", onclick: () => { showConnect = !showConnect; render(); } }, t("connect_wishlist")),
      el("button", { class: "btn", onclick: () => { showAdd = !showAdd; render(); } }, t("add_game"))),
    connectForm ?? "",
    addForm ?? "",
    el("div", { class: "side-title" }, `${t("watchlist")} (${games.length})`),
    el("div", { class: "side-list" }, items),
    i18n.switcher(async () => { await refresh(); }),
    el("div", { class: "promo" },
      el("small", {}, t("promo_title")),
      el("a", { href: "https://modvault.space", target: "_blank", rel: "noopener" },
        el("b", {}, "ModVault"), el("span", {}, t("promo_modvault"))),
      el("a", { href: "https://vault3d.app", target: "_blank", rel: "noopener" },
        el("b", {}, "Vault 3D"), el("span", {}, t("promo_vault")))));
}

function stepsCard() {
  return el("section", { class: "card steps-card" },
    el("h2", {}, t("wishlist_private_title")),
    el("p", {}, t("steps_intro")),
    el("ol", {}, el("li", {}, t("step1")), el("li", {}, t("step2")), el("li", {}, t("step3"))),
    el("button", { class: "btn primary", onclick: () => refresh() }, t("steps_retry")));
}

function chartSvg(game) {
  const points = game.history ?? [];
  const box = document.createElement("div");
  box.className = "chart-box";
  if (points.length < 2) {
    box.textContent = t("lowest_never");
    return box;
  }
  const width = 640;
  const height = 150;
  const padX = 96;
  const padY = 28;
  const values = points.map((p) => p.final_minor);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = Math.max(1, max - min);
  const coords = points.map((point, index) => {
    const x = padX + (index * (width - 2 * padX)) / (points.length - 1);
    const y = height - padY - ((point.final_minor - min) / range) * (height - 2 * padY);
    return [Math.round(x), Math.round(y)];
  });
  const line = coords.map((c) => c.join(",")).join(" ");
  const dots = coords.map((c) => `<circle cx="${c[0]}" cy="${c[1]}" r="3.5" fill="#f8d34a"/>`).join("");
  box.innerHTML =
    `<svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img">` +
    `<polyline points="${line}" fill="none" stroke="#f8d34a" stroke-width="2.5"/>${dots}` +
    `<text x="2" y="${padY + 4}" fill="#a4a4ad" font-size="12">${moneyFor(game, max)}</text>` +
    `<text x="2" y="${height - padY + 4}" fill="#a4a4ad" font-size="12">${moneyFor(game, min)}</text>` +
    `</svg>`;
  return box;
}

function targetSummary(game) {
  const settings = viewData.settings;
  const parts = [];
  if (game.target_price_minor != null) {
    parts.push(`${t("target_price")}: ${money(game.target_price_minor, game.target_currency || settings.currency, settings.exponent)}`);
  }
  if (game.effective_discount != null) {
    parts.push(`${t("target_discount")}: ${game.effective_discount}%`);
  }
  return parts.join(" · ") || t("target_global_note", { n: settings.global_discount });
}

function gameCard(game) {
  const settings = viewData.settings;
  const priceBlock = game.price
    ? el("div", {},
        el("span", { class: "price-now" }, moneyFor(game, game.price.final_minor)),
        game.price.discount_percent > 0
          ? el("span", { class: "badge discount-badge" }, `-${game.price.discount_percent}%`)
          : "")
    : el("p", {}, t("no_price"));
  const lowest = game.lowest_seen_minor != null
    ? `${t("lowest_seen")}: ${moneyFor(game, game.lowest_seen_minor)}`
    : t("lowest_never");
  return el("section", { class: "card" },
    el("div", { class: "deal-card" },
      el("img", { class: "deal-cover", src: mediaUrl(game.cover), alt: game.name }),
      el("div", {},
        el("div", { class: "deal-title" }, game.name),
        el("p", { class: "pick-meta" }, `${t(game.source === "wishlist" ? "source_wishlist" : "source_manual")} · appid ${game.appid}`),
        priceBlock,
        game.price && game.price.discount_percent > 0
          ? el("p", { class: "pick-meta" }, t("was_price", { price: moneyFor(game, game.price.initial_minor) }))
          : "",
        el("p", { class: "pick-meta" }, targetSummary(game)),
        game.wrong_currency
          ? el("p", { class: "warn-line" }, t("wrong_currency", { currency: game.target_currency, current: settings.currency }))
          : "",
        el("p", { class: "pick-meta" }, lowest),
        el("div", { class: "pick-actions" },
          el("button", {
            class: "btn primary big",
            onclick: async () => {
              try {
                await api("open_store", { appid: game.appid });
              } catch (error) { toast(errorText(error), true); }
            },
          }, t("open_store")),
          el("button", {
            class: "btn danger",
            onclick: async () => {
              const ok = await confirmDialog(t("remove_confirm_title"), t("remove_confirm_text"), t("delete"), t("cancel"));
              if (!ok) return;
              await api("remove_game", { appid: game.appid });
              await refresh();
            },
          }, t("remove_game"))))),
    el("h2", {}, t("history_title")),
    el("p", { class: "hint" }, t("history_note")),
    chartSvg(game));
}

function targetCard(game) {
  const settings = viewData.settings;
  const priceValue = game.target_price_minor != null && !game.wrong_currency
    ? String(game.target_price_minor / 10 ** settings.exponent)
    : "";
  return el("section", { class: "card" },
    el("h2", {}, t("target_title")),
    el("div", { class: "settings-grid" },
      el("label", { class: "field" },
        el("span", {}, `${t("target_price")}, ${settings.currency}`),
        el("input", { type: "text", id: "target-price", value: priceValue, inputmode: "decimal" })),
      el("label", { class: "field" },
        el("span", {}, t("target_discount")),
        el("input", { type: "number", id: "target-discount", min: "0", max: "100", value: game.target_discount != null ? String(game.target_discount) : "" }))),
    el("div", { class: "row" },
      el("button", {
        class: "btn primary",
        onclick: async () => {
          try {
            await api("set_target", {
              appid: game.appid,
              price: document.querySelector("#target-price")?.value ?? "",
              discount: document.querySelector("#target-discount")?.value ?? "",
            });
            toast(t("target_saved"));
            await refresh(game.appid);
          } catch (error) { toast(errorText(error), true); }
        },
      }, t("save_targets"))),
    el("p", { class: "hint" }, t("target_global_note", { n: settings.global_discount })));
}

function settingsCard() {
  const settings = viewData.settings;
  const countryOptions = (viewData.countries ?? []).map((c) =>
    el("option", { value: c.code, selected: c.code === settings.country || null }, `${c.code} (${c.currency})`));
  return el("section", { class: "card" },
    el("h2", {}, t("settings_title")),
    el("div", { class: "settings-grid" },
      el("label", { class: "field" },
        el("span", {}, t("country_label")),
        el("select", { id: "set-country" }, countryOptions)),
      el("label", { class: "field" },
        el("span", {}, t("interval_label")),
        el("input", { type: "number", id: "set-interval", min: "1", max: "24", value: String(settings.interval_hours) })),
      el("label", { class: "field" },
        el("span", {}, t("global_discount_label")),
        el("input", { type: "number", id: "set-global", min: "0", max: "100", value: String(settings.global_discount) })),
      el("label", { class: "field" },
        el("span", {}, t("api_key_label")),
        el("input", {
          type: "password", id: "set-apikey", placeholder: settings.has_api_key ? "••••••••" : "",
          value: apiKeyInput, autocomplete: "off",
          oninput: (e) => { apiKeyInput = e.target.value; },
        }))),
    el("button", {
      class: "btn primary",
      onclick: async () => {
        await api("set_settings", {
          country: document.querySelector("#set-country")?.value,
          interval_hours: Number(document.querySelector("#set-interval")?.value),
          global_discount: Number(document.querySelector("#set-global")?.value),
          api_key: apiKeyInput,
        });
        apiKeyInput = "";
        toast(t("key_saved"));
        await refresh();
      },
    }, t("save_settings")),
    el("h2", { style: "margin-top:18px" }, t("telegram_title")),
    el("span", { class: "badge " + (settings.has_telegram ? "ok" : "") }, settings.has_telegram ? t("telegram_on") : t("telegram_off")),
    el("div", { class: "settings-grid", style: "margin-top:10px" },
      el("label", { class: "field" },
        el("span", {}, t("telegram_token_label")),
        el("input", {
          type: "password", id: "tg-token", placeholder: settings.has_telegram ? "••••••••" : t("telegram_ph_token"),
          value: telegramToken, autocomplete: "off",
          oninput: (e) => { telegramToken = e.target.value; },
        })),
      el("label", { class: "field" },
        el("span", {}, t("telegram_chat_label")),
        el("input", {
          type: "text", id: "tg-chat", placeholder: t("telegram_ph_chat"),
          value: telegramChat,
          oninput: (e) => { telegramChat = e.target.value; },
        }))),
    el("div", { class: "row" },
      el("button", {
        class: "btn primary",
        onclick: async () => {
          await api("set_telegram", { token: telegramToken, chat_id: telegramChat });
          telegramToken = "";
          telegramChat = "";
          toast(t("telegram_saved"));
          await refresh();
        },
      }, t("save_telegram")),
      el("button", {
        class: "btn",
        onclick: async () => {
          try {
            await api("test_telegram", { lang: i18n.lang });
            toast(t("telegram_test_sent"));
          } catch (error) { toast(errorText(error), true); }
        },
      }, t("test_telegram")),
      settings.has_telegram
        ? el("button", {
            class: "btn ghost",
            onclick: async () => { await api("clear_telegram", {}); await refresh(); },
          }, t("forget_telegram"))
        : ""));
}

function dealsSection() {
  const deals = viewData.deals ?? [];
  if (!deals.length) {
    return el("section", { class: "card" }, el("p", {}, t("no_deals")));
  }
  const cards = deals.map((game) => el("button", {
    class: "game-card-like card",
    style: "display:block;width:100%;text-align:left;cursor:pointer;margin-bottom:10px",
    onclick: () => { tab = "watch"; refresh(game.appid); },
  },
    el("div", { class: "row" },
      el("b", {}, game.name),
      el("span", { class: "badge ok" }, t("below_badge"))),
    el("p", { class: "pick-meta" },
      game.price
        ? `${moneyFor(game, game.price.final_minor)} (${t("was_price", { price: moneyFor(game, game.price.initial_minor) })}, -${game.price.discount_percent}%)`
        : "")));
  return el("section", {}, el("p", { class: "hint" }, t("deals_sorted_note")), cards);
}

function render() {
  document.title = t("app_title");
  const stats = viewData?.stats ?? { total: 0, below_target: 0, last_check_ts: 0 };
  const head = el("header", { class: "head" },
    el("div", {},
      el("h1", {}, t("app_title")),
      el("p", {}, viewData?.settings?.profile_label ?? "")),
    el("div", { class: "row" },
      el("button", {
        class: "btn primary big",
        onclick: async () => {
          try {
            await api("check_now", {});
            schedulePoll();
            render();
          } catch (error) { toast(errorText(error), true); }
        },
      }, t("check_now"))));
  const statRow = el("div", { class: "stats" },
    el("div", { class: "stat" }, el("b", {}, String(stats.total)), el("span", {}, t("stat_games"))),
    el("div", { class: "stat" }, el("b", { style: "color:var(--success)" }, String(stats.below_target)), el("span", {}, t("stat_below"))),
    el("div", { class: "stat" }, el("b", {}, dateText(stats.last_check_ts)), el("span", {}, t("stat_last_check"))));
  let body;
  if (!viewData) {
    body = el("div", { class: "empty" }, el("b", {}, t("empty_title")), el("p", {}, t("empty_text")));
  } else if (!viewData.games?.length && !viewData.settings?.has_profile) {
    body = el("div", { class: "empty" },
      el("b", {}, t("empty_title")),
      el("p", {}, t("empty_text")),
      el("div", { class: "row" },
        el("button", { class: "btn primary big", onclick: () => { showConnect = true; render(); document.querySelector("#connect-input")?.focus(); } }, t("empty_wishlist")),
        el("button", { class: "btn big", onclick: () => { showAdd = true; render(); document.querySelector("#app-input")?.focus(); } }, t("empty_add"))));
  } else {
    const tabs = el("div", { class: "tabs" },
      el("button", { class: "tab-btn" + (tab === "watch" ? " on" : ""), onclick: () => { tab = "watch"; render(); } }, t("tab_watch")),
      el("button", { class: "tab-btn" + (tab === "deals" ? " on" : ""), onclick: () => { tab = "deals"; render(); } }, t("tab_deals")));
    const progress = viewData.job && !viewData.job.done
      ? el("div", { class: "progress-wrap" },
          el("span", {}, t("checking")),
          el("div", { class: "progress" }, el("i", { style: `width:${viewData.job.progress ?? 0}%` })))
      : "";
    let mainpart;
    if (tab === "deals") {
      mainpart = el("div", {}, dealsSection(), settingsCard());
    } else if (viewData.load_error === "wishlist_private" && !viewData.games?.length) {
      mainpart = el("div", {}, stepsCard(), settingsCard());
    } else {
      mainpart = el("div", {},
        viewData.selected ? gameCard(viewData.selected) : "",
        viewData.selected ? targetCard(viewData.selected) : "",
        settingsCard());
    }
    body = el("div", {}, tabs, progress, mainpart);
  }
  const app = el("div", { class: "app" },
    renderSidebar(),
    el("main", { class: "main" }, head, el("div", { class: "content" }, statRow, body)));
  document.querySelector("#root").replaceChildren(app);
}

await refresh();
