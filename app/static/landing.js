// The public pages (`/business/`, `/privacy/` and their English editions):
// the language switch, the page switch, the application dialog, the cookie
// notice, the top bar's shadow and the Metrika goals. A classic script loaded after
// `runtime-config.js`; the console script and its dictionary are not part of
// these pages. Every visible text lives in the markup, translated at build
// time -- this file only shows and hides nodes, it never builds markup.
(function () {
  "use strict";

  var METRIKA_ID = 112013823;
  var DRAFT_KEY = "ainewsdesk.leadDraft";
  var COOKIE_KEY = "ainewsdesk.cookieNotice";
  // The showcase's key (`LANGUAGE_STORAGE_KEY` in `app.js`): one choice of
  // language for the whole site.
  var LANGUAGE_KEY = "ainewsdesk.language";
  var DRAFT_FIELDS = ["first_name", "last_name", "email", "phone"];
  var ERROR_FIELDS = DRAFT_FIELDS.concat(["consent"]);
  // The API's own pattern (`LeadRequest.phone`), checked here so a typo is
  // marked before the request rather than after the round trip.
  var PHONE = /^[+0-9()\s-]{6,40}$/;
  var UTM_KEY = /^utm_[a-z]{1,20}$/;
  var UTM_MAX_KEYS = 8;
  var UTM_MAX_VALUE = 120;
  var LANDING_TIMEOUT_MS = 4000;

  function config() {
    var raw = window.SIGNAL_DESK_CONFIG || {};
    return {
      apiBaseUrl: typeof raw.apiBaseUrl === "string" ? raw.apiBaseUrl.replace(/\/+$/, "") : "",
    };
  }

  function goal(name, params) {
    if (typeof ym !== "function") return;
    try { ym(METRIKA_ID, "reachGoal", name, params); } catch (error) { /* analytics never breaks the page */ }
  }

  // Where a door stands, for the goal's `placement`: the top bar, or the
  // section of the page it closes (`hero`, `plans`, `lead`).
  function placementOf(node) {
    if (!node || typeof node.closest !== "function") return "page";
    if (node.closest(".topbar")) return "header";
    var section = node.closest("section[id]");
    return section ? section.id : "page";
  }

  function show(node) { if (node) node.hidden = false; }
  function hide(node) { if (node) node.hidden = true; }
  function toggle(node, visible) { if (node) node.hidden = !visible; }
  function byId(id) { return document.getElementById(id); }
  function each(nodes, callback) { Array.prototype.forEach.call(nodes, callback); }

  // --- the language --------------------------------------------------------
  // The showcase's order (`detectLanguage` in `app.js`): an explicit `?lang`,
  // then the reader's stored choice, then the address. The showcase
  // translates in place; here each language is its own document, so a
  // preference that is not the edition on screen moves the reader to the
  // other one -- `replace`, so Back does not bounce between the two -- with
  // the query (UTM, `preview`) and the anchor.
  function pathLanguage() {
    return /^\/en(\/|$)/.test(window.location.pathname) ? "en" : "ru";
  }

  function editionPath(language) {
    var base = window.location.pathname.replace(/^\/en(?=\/|$)/, "") || "/";
    return language === "en" ? "/en" + base : base;
  }

  function editionAddress(language) {
    var params = new URLSearchParams(window.location.search);
    params.delete("lang");
    var query = params.toString();
    return editionPath(language) + (query ? "?" + query : "") + window.location.hash;
  }

  function preferredLanguage() {
    var requested = new URLSearchParams(window.location.search).get("lang");
    if (requested === "ru" || requested === "en") return requested;
    try {
      var stored = window.localStorage.getItem(LANGUAGE_KEY);
      if (stored === "ru" || stored === "en") return stored;
    } catch (error) { /* storage blocked: the address decides */ }
    return null;
  }

  function followPreferredLanguage() {
    var preferred = preferredLanguage();
    // Compared by address, not by the document's `lang`: the API origin
    // serves the Russian source under `/en/` too (`app/api/web.py`), and a
    // comparison by language would send that page to itself for ever.
    if (!preferred || editionPath(preferred) === window.location.pathname) return false;
    // The query goes along whole, `lang` included: an explicit `?lang` holds
    // on the edition it leads to and is not stored, as on the showcase --
    // without it the stored choice would send the reader straight back.
    window.location.replace(editionPath(preferred) + window.location.search + window.location.hash);
    return true;
  }

  function setupLanguageSwitch() {
    var current = pathLanguage();
    each(document.querySelectorAll(".lang-btn[data-lang]"), function (link) {
      var language = link.getAttribute("data-lang");
      if (language === current) link.setAttribute("aria-current", "page");
      link.addEventListener("click", function (event) {
        // A new tab or window is the reader's own business: no choice stored.
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        // Remembered like a click on the showcase's switch, so the showcase
        // and both public pages open in the language chosen last.
        try { window.localStorage.setItem(LANGUAGE_KEY, language); } catch (error) { /* the link still leads there */ }
        event.preventDefault();
        if (language !== current) window.location.assign(editionAddress(language));
      });
    });
  }

  // --- the page switch ---------------------------------------------------
  // The administrator switches the «Для бизнеса» page on and off in the
  // console (`app/landing.py`); every public page asks the service on load.
  // Off, the landing sends a visitor to the showcase -- `replace`, so Back
  // does not return to a page that sends them away again -- unless the
  // address carries `?preview=1`, the administrator's look at a page that is
  // off. Links that lead to the landing stay hidden until the service says it
  // is on. A service that cannot be reached leaves every page as it is: this
  // is a publication switch, not an access control over public static files.
  function landingState(settings) {
    if (typeof window.fetch !== "function") return Promise.resolve(null);
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    var timer = controller ? window.setTimeout(function () { controller.abort(); }, LANDING_TIMEOUT_MS) : null;
    var done = function () { if (timer) window.clearTimeout(timer); };
    return window.fetch(settings.apiBaseUrl + "/api/public/landing", {
      credentials: "omit",
      cache: "no-store",
      signal: controller ? controller.signal : undefined,
    }).then(function (response) {
      return response.ok ? response.json() : null;
    }).then(function (state) {
      done();
      return state && typeof state.enabled === "boolean" ? state : null;
    }, function () {
      done();
      return null;
    });
  }

  // True when the page is leaving.
  function gateLanding(state) {
    if (!state || !document.querySelector("main[data-landing-page]")) return false;
    if (!state.enabled) {
      if (!new URLSearchParams(window.location.search).has("preview")) {
        window.location.replace(pathLanguage() === "en" ? "/en/" : "/");
        return true;
      }
      show(byId("landingPreview"));
    }
    return false;
  }

  function showLandingLinks(state) {
    if (!state || !state.enabled) return;
    each(document.querySelectorAll("[data-landing-link]"), show);
  }

  // --- cookie notice -----------------------------------------------------
  function setupCookieNotice() {
    var notice = byId("cookieNotice");
    var accept = byId("cookieAccept");
    if (!notice) return;
    var seen = false;
    try { seen = window.localStorage.getItem(COOKIE_KEY) === "1"; } catch (error) { seen = false; }
    if (seen) { hide(notice); return; }
    // One way out: the button (a click, or Enter on it) or Escape while the
    // focus is inside the notice. Either way the choice is remembered, so the
    // notice does not come back on the next page. The key listener sits on
    // the notice itself: an Escape that closes the application dialog
    // elsewhere on the page never reaches it.
    var dismiss = function () {
      try { window.localStorage.setItem(COOKIE_KEY, "1"); } catch (error) { /* private mode */ }
      hide(notice);
    };
    if (accept) accept.addEventListener("click", dismiss);
    notice.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !notice.hidden) dismiss();
    });
  }

  // --- the top bar -------------------------------------------------------
  // Sticky on a wide screen (`styles.css`), and with the visitor's two doors
  // in it the bar stays in view: once the page has scrolled under it, it
  // takes the showcase's shadow (`setupTopBarShadow` in `app.js`).
  function setupTopBarShadow() {
    var bar = document.querySelector(".topbar");
    if (!bar) return;
    var sync = function () { bar.classList.toggle("is-scrolled", window.scrollY > 4); };
    window.addEventListener("scroll", sync, { passive: true });
    sync();
  }

  // «Регистрация» of the top bar leads to the showcase's sign-in dialog on
  // its registration step (`/#register`); the click is the showcase's goal
  // (`presale-header-and-max-examples-v1`). «Оставить заявку» beside it is
  // a door of the dialog and counts as `lead_cta_click` with `header`.
  function setupHeaderGoals() {
    var register = byId("topbarRegisterLink");
    if (register) {
      register.addEventListener("click", function () { goal("register_nav_click", { placement: "header" }); });
    }
  }

  // --- the application dialog ----------------------------------------------
  // Every call to action (`data-lead-open`) opens the form in a modal dialog;
  // the button names the interest -- «Записаться на пилот» `pilot`, «Оставить
  // заявку» `other` -- and the title. Closed by its button, by Escape (the
  // browser's own `cancel`) or by a click on the backdrop; the focus goes
  // back to the button that opened it. Without `showModal` (a browser older
  // than the element) the dialog opens over the page without a backdrop;
  // without the script the buttons are links to the call to action, where the
  // mailbox stands in for the form.
  function setupDialog(form) {
    var dialog = byId("leadDialog");
    if (!dialog) return null;
    var modal = typeof dialog.showModal === "function";
    var opener = null;

    var restoreFocus = function () {
      if (opener && typeof opener.focus === "function") opener.focus();
      opener = null;
    };
    var close = function () {
      if (!dialog.open) return;
      if (modal) { dialog.close(); return; } // the `close` event restores the focus
      dialog.removeAttribute("open");
      restoreFocus();
    };
    var open = function (interest, from) {
      var pilot = interest === "pilot";
      if (form) prepareForm(form, pilot ? "pilot" : "other");
      toggle(byId("leadTitlePilot"), pilot);
      toggle(byId("leadTitleOther"), !pilot);
      opener = from || null;
      if (!dialog.open) {
        // The opener takes the focus first: a click does not focus a link in
        // every browser, and a closing dialog gives the focus back to what
        // held it when the dialog opened.
        if (opener && typeof opener.focus === "function") opener.focus({ preventScroll: true });
        if (modal) {
          dialog.showModal();
        } else {
          dialog.classList.add("is-fallback");
          dialog.setAttribute("open", "");
        }
      }
      var target = form && !form.hidden ? form.elements.first_name : dialog.querySelector("#leadFallback a");
      if (target) target.focus();
    };

    // After the task that fires `close`: until then the page under a modal
    // dialog can still be inert, and a focus call on it would be dropped.
    dialog.addEventListener("close", function () { window.setTimeout(restoreFocus, 0); });
    var closeButton = byId("leadCloseBtn");
    if (closeButton) closeButton.addEventListener("click", close);
    var doneButton = byId("leadDoneBtn");
    if (doneButton) doneButton.addEventListener("click", close);
    // A click that starts and ends on the backdrop closes the dialog; one
    // that starts in a field and ends outside it -- selecting text -- does not.
    var outside = function (event) {
      if (event.target !== dialog) return false;
      var box = dialog.getBoundingClientRect();
      return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
    };
    var pressedOutside = false;
    dialog.addEventListener("mousedown", function (event) { pressedOutside = outside(event); });
    dialog.addEventListener("click", function (event) {
      if (pressedOutside && outside(event)) close();
      pressedOutside = false;
    });
    if (!modal) {
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && dialog.open) close();
      });
    }

    each(document.querySelectorAll("[data-lead-open]"), function (button) {
      button.setAttribute("aria-haspopup", "dialog");
      button.setAttribute("aria-controls", "leadDialog");
      button.addEventListener("click", function (event) {
        event.preventDefault();
        goal("lead_cta_click", { placement: placementOf(button) });
        open(button.getAttribute("data-lead-open"), button);
      });
    });
    return { open: open };
  }

  // A form that was sent starts over on the next opening; one left
  // half-filled keeps its fields. The opening button sets the interest.
  function prepareForm(form, interest) {
    if (form.getAttribute("data-state") === "sent") {
      form.reset();
      clearErrors(form);
      hideStatuses();
      show(byId("leadFields"));
      hide(byId("leadDoneBtn"));
      form.removeAttribute("data-state");
    }
    form.elements.interest.value = interest;
  }

  // --- the form ----------------------------------------------------------
  function readDraft() {
    try {
      var raw = window.sessionStorage.getItem(DRAFT_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (error) { return null; }
  }

  function writeDraft(form) {
    var draft = {};
    DRAFT_FIELDS.forEach(function (name) {
      var field = form.elements[name];
      if (field && field.value) draft[name] = field.value;
    });
    try { window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft)); } catch (error) { /* full or private */ }
  }

  function clearDraft() {
    try { window.sessionStorage.removeItem(DRAFT_KEY); } catch (error) { /* nothing to clear */ }
  }

  function restoreDraft(form) {
    var draft = readDraft();
    if (!draft) return;
    DRAFT_FIELDS.forEach(function (name) {
      var field = form.elements[name];
      if (field && typeof draft[name] === "string") field.value = draft[name];
    });
  }

  function utmParameters() {
    var utm = {};
    var count = 0;
    var params = new URLSearchParams(window.location.search);
    params.forEach(function (value, key) {
      if (count >= UTM_MAX_KEYS || !UTM_KEY.test(key)) return;
      var trimmed = String(value).trim().slice(0, UTM_MAX_VALUE);
      if (!trimmed) return;
      utm[key] = trimmed;
      count += 1;
    });
    return utm;
  }

  function optional(value) {
    var trimmed = String(value || "").trim();
    return trimmed ? trimmed : null;
  }

  function collect(form) {
    var elements = form.elements;
    return {
      first_name: String(elements.first_name.value || "").trim(),
      last_name: optional(elements.last_name.value),
      email: String(elements.email.value || "").trim(),
      phone: optional(elements.phone.value),
      interest: elements.interest.value === "pilot" ? "pilot" : "other",
      language: document.documentElement.lang === "en" ? "en" : "ru",
      source_page: window.location.pathname,
      utm: utmParameters(),
      consent: elements.consent.checked,
      consent_version: form.dataset.consentVersion,
      website: String(elements.website.value || ""),
    };
  }

  function clearErrors(form) {
    ERROR_FIELDS.forEach(function (name) {
      var field = form.elements[name];
      if (field) {
        field.removeAttribute("aria-invalid");
        field.removeAttribute("aria-describedby");
      }
      hide(byId("leadError-" + name));
    });
  }

  // A field the visitor corrects loses its error at once, not at the next send.
  function clearFieldError(field) {
    if (!field || !field.name || field.getAttribute("aria-invalid") !== "true") return;
    field.removeAttribute("aria-invalid");
    field.removeAttribute("aria-describedby");
    hide(byId("leadError-" + field.name));
  }

  function markInvalid(form, names) {
    var first = null;
    names.forEach(function (name) {
      var field = form.elements[name];
      var error = byId("leadError-" + name);
      if (!field || !error) return;
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-describedby", error.id);
      show(error);
      if (!first) first = field;
    });
    if (first) first.focus();
    return first !== null;
  }

  function hideStatuses() {
    ["Sending", "Sent", "Failed", "Throttled", "Offline", "Disabled"].forEach(function (name) {
      hide(byId("leadStatus" + name));
    });
  }

  function disableForm(form) {
    hide(form);
    show(byId("leadFallback"));
  }

  function fieldsFromDetail(detail) {
    var names = [];
    if (!Array.isArray(detail)) return names;
    detail.forEach(function (item) {
      var loc = item && item.loc;
      var name = Array.isArray(loc) && loc.length > 1 ? String(loc[1]) : "";
      if (ERROR_FIELDS.indexOf(name) !== -1 && names.indexOf(name) === -1) names.push(name);
    });
    return names;
  }

  function throttle(button, seconds) {
    var status = byId("leadStatusThrottled");
    var left = Math.max(1, Math.min(3600, seconds));
    var unit = document.documentElement.lang === "en" ? " s" : " с";
    var counter = document.createTextNode(" " + left + unit);
    if (status) status.appendChild(counter);
    button.disabled = true;
    var timer = window.setInterval(function () {
      left -= 1;
      if (left > 0) { counter.nodeValue = " " + left + unit; return; }
      window.clearInterval(timer);
      if (counter.parentNode) counter.parentNode.removeChild(counter);
      button.disabled = false;
    }, 1000);
  }

  // The two required fields, the phone when there is one, and the consent;
  // the rest is the API's to judge.
  function precheck(payload) {
    var names = [];
    if (!payload.first_name) names.push("first_name");
    if (payload.email.indexOf("@") < 1) names.push("email");
    if (payload.phone && !PHONE.test(payload.phone)) names.push("phone");
    if (!payload.consent) names.push("consent");
    return names;
  }

  function submit(form, settings) {
    var button = byId("leadSubmit");
    clearErrors(form);
    hideStatuses();
    var payload = collect(form);
    var missing = precheck(payload);
    if (missing.length) { markInvalid(form, missing); return; }
    if (window.navigator.onLine === false) { show(byId("leadStatusOffline")); return; }
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    // The intake sends its notification mail before it answers, so the wait
    // can run for seconds: a visible line in the live region, not only a
    // greyed button (guide §1.5).
    show(byId("leadStatusSending"));
    var finish = function () {
      hide(byId("leadStatusSending"));
      button.removeAttribute("aria-busy");
      button.disabled = false;
    };
    var failed = function () {
      finish();
      show(byId("leadStatusFailed"));
      goal("lead_failed");
    };
    window.fetch(settings.apiBaseUrl + "/api/public/leads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "omit",
      body: JSON.stringify(payload),
    }).then(function (response) {
      if (response.status === 202) {
        finish();
        clearDraft();
        form.setAttribute("data-state", "sent");
        hide(byId("leadFields"));
        show(byId("leadStatusSent"));
        // The focused button has just been hidden; the focus moves to «Готово»,
        // which names the received message as its description.
        var done = byId("leadDoneBtn");
        show(done);
        if (done) done.focus();
        goal("lead_submitted");
        return;
      }
      if (response.status === 422) {
        return response.json().then(function (body) {
          finish();
          var names = fieldsFromDetail(body && body.detail);
          if (!markInvalid(form, names)) show(byId("leadStatusFailed"));
          goal("lead_failed");
        }, failed);
      }
      if (response.status === 429) {
        finish();
        show(byId("leadStatusThrottled"));
        throttle(button, parseInt(response.headers.get("Retry-After"), 10) || 60);
        goal("lead_failed");
        return;
      }
      // The intake is switched off (404) or the API predates it (405): the
      // mailbox stands in for the form, whatever the page was told on load.
      if (response.status === 404 || response.status === 405) {
        finish();
        disableForm(form);
        goal("lead_failed");
        return;
      }
      failed();
    }, failed);
  }

  function setupForm(settings) {
    var form = byId("leadForm");
    if (!form) return null;
    restoreDraft(form);
    form.addEventListener("input", function (event) {
      writeDraft(form);
      clearFieldError(event.target);
    });
    // The consent box: `change` is its event in every browser.
    form.addEventListener("change", function (event) { clearFieldError(event.target); });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      submit(form, settings);
    });
    return form;
  }

  function start() {
    if (followPreferredLanguage()) return;
    var settings = config();
    setupLanguageSwitch();
    setupCookieNotice();
    setupTopBarShadow();
    setupHeaderGoals();
    var form = setupForm(settings);
    var dialog = setupDialog(form);
    landingState(settings).then(function (state) {
      if (gateLanding(state)) return;
      // Closed on the service -- `LEADS_ENABLED` or the page switch -- the
      // dialog shows the mailbox instead of the form.
      if (state && !state.leads_enabled && form) disableForm(form);
      showLandingLinks(state);
      // A link to the form itself (`/business/#lead`: the offer's address in
      // the structured data, «Оставить заявку» of the showcase) opens it over
      // the top of the page: closed, the dialog leaves the visitor at the
      // offer's first screen rather than at the foot the anchor scrolled to.
      // Without a script the anchor still leads to the mailbox there.
      if (dialog && window.location.hash === "#lead") {
        window.scrollTo(0, 0);
        dialog.open("other", null);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
