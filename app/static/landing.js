// The public pages (`/business/`, `/privacy/`): the lead form, the cookie
// notice and the Metrika goals. A classic script loaded after
// `runtime-config.js`; the console script and its dictionary are not part of
// these pages. Every visible text lives in the markup, translated at build
// time -- this file only shows and hides nodes, it never builds markup.
(function () {
  "use strict";

  var METRIKA_ID = 112013823;
  var DRAFT_KEY = "ainewsdesk.leadDraft";
  var COOKIE_KEY = "ainewsdesk.cookieNotice";
  var DRAFT_FIELDS = ["name", "email", "company", "phone", "interest", "message"];
  var ERROR_FIELDS = DRAFT_FIELDS.concat(["consent"]);
  var UTM_KEY = /^utm_[a-z]{1,20}$/;
  var UTM_MAX_KEYS = 8;
  var UTM_MAX_VALUE = 120;
  var LANDING_TIMEOUT_MS = 4000;

  function config() {
    var raw = window.SIGNAL_DESK_CONFIG || {};
    return {
      apiBaseUrl: typeof raw.apiBaseUrl === "string" ? raw.apiBaseUrl.replace(/\/+$/, "") : "",
      leadsEnabled: raw.leadsEnabled !== false,
    };
  }

  function goal(name) {
    if (typeof ym !== "function") return;
    try { ym(METRIKA_ID, "reachGoal", name); } catch (error) { /* analytics never breaks the page */ }
  }

  function show(node) { if (node) node.hidden = false; }
  function hide(node) { if (node) node.hidden = true; }
  function byId(id) { return document.getElementById(id); }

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

  function gateLanding(state, form) {
    if (!state || !document.querySelector("main[data-landing-page]")) return;
    if (!state.enabled) {
      if (!new URLSearchParams(window.location.search).has("preview")) {
        window.location.replace(document.documentElement.lang === "en" ? "/en/" : "/");
        return;
      }
      show(byId("landingPreview"));
    }
    // The intake answers what the service says, whatever the static flag of
    // the build promised: closed, the mailbox stands in for the form.
    if (!state.leads_enabled && form) disableForm(form);
  }

  function showLandingLinks(state) {
    if (!state || !state.enabled) return;
    var links = document.querySelectorAll("[data-landing-link]");
    for (var i = 0; i < links.length; i += 1) show(links[i]);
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
    // the notice itself: an Escape that closes a <select> or a dialog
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

  // --- the call to action ------------------------------------------------
  function setupCta() {
    var links = document.querySelectorAll('a[href="#leadForm"]');
    for (var i = 0; i < links.length; i += 1) {
      links[i].addEventListener("click", function () { goal("lead_cta_click"); });
    }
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
      name: String(elements.name.value || "").trim(),
      email: String(elements.email.value || "").trim(),
      company: optional(elements.company.value),
      phone: optional(elements.phone.value),
      interest: elements.interest.value || "pilot",
      message: optional(elements.message.value),
      language: document.documentElement.lang || "ru",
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

  function markInvalid(form, names) {
    var first = null;
    names.forEach(function (name) {
      var field = form.elements[name];
      var error = byId("leadError-" + name);
      if (!field || !error) return;
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-describedby", error.id);
      show(error);
      // Any marked field under the closed <details> opens it, not only the
      // first one: an error on the phone must not stay folded away.
      var details = field.closest ? field.closest("details") : null;
      if (details) details.open = true;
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

  function precheck(form, payload) {
    var names = [];
    if (payload.name.length < 2) names.push("name");
    if (payload.email.indexOf("@") < 1) names.push("email");
    if (!payload.consent) names.push("consent");
    return names;
  }

  function submit(form, settings) {
    var button = byId("leadSubmit");
    clearErrors(form);
    hideStatuses();
    var payload = collect(form);
    var missing = precheck(form, payload);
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
        hide(byId("leadFields"));
        show(byId("leadStatusSent"));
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
    if (!settings.leadsEnabled) { disableForm(form); return form; }
    restoreDraft(form);
    form.addEventListener("input", function () { writeDraft(form); });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      submit(form, settings);
    });
    return form;
  }

  function start() {
    var settings = config();
    setupCookieNotice();
    setupCta();
    var form = setupForm(settings);
    landingState(settings).then(function (state) {
      gateLanding(state, form);
      showLandingLinks(state);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
