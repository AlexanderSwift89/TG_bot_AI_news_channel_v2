// The channel showcase page (`/c/`, channel-showcase-v1): what went out in one
// moderator channel, read by the token in the page's address. A classic
// script loaded after `runtime-config.js`; the console script and its
// dictionary are not part of this page.
//
// Three rules shape it, each from the design (D2, D8):
// - both forms of the address are read, forever: `/c/#<slug>/<token>[/<anchor>]`
//   and `/c/<slug>/<token>[#<anchor>]`. A link in a MAX message is never
//   edited, so a form once sent has to keep opening whatever the setting
//   `CHANNEL_SHOWCASE_ADDRESSING` becomes;
// - the address is a capability and goes nowhere: the API is asked without
//   cookies and without a Referer, and nothing on the page links to it;
// - text reaches the page through `textContent` only, and a link only when
//   its scheme is http or https (`tests/test_source_url_schemes.py`).
// Russian only in v1; the words live in `TEXT`, so an English edition is a
// second table, not a rewrite.
(function () {
  "use strict";

  var COOKIE_KEY = "ainewsdesk.cookieNotice";
  var PAGE_LIMIT = 10;

  var TOKEN = /^[A-Za-z0-9_-]{22}$/;
  // `FOCUS_REGEX` of `app/channel_showcase.py`: a post's `<date>-<8 hex>`
  // (the id prefix alone is enough for the service) or a digest's
  // `digest-<week>`. Anything else is not an anchor and is dropped.
  var ANCHOR = /^(?:(?:\d{4}-\d{2}-\d{2}-)?[0-9a-f]{6,32}|digest-\d{4}-\d{2}-\d{2})$/;
  var VISIBLE_SOURCES = 3;

  var TEXT = {
    pageTitle: "Витрина канала",
    documentTitle: "{title} — витрина канала — AI News Desk",
    unavailableTitle: "Витрина недоступна — AI News Desk",
    kindMax: "Публикации канала в MAX",
    kindTelegram: "Публикации канала в Telegram",
    kindOther: "Публикации канала",
    loading: "Загружаем публикации канала…",
    unavailable: "Витрина недоступна — возможно, ссылка устарела.",
    failed: "Не удалось загрузить витрину. Проверьте соединение и попробуйте ещё раз.",
    moreFailed: "Не удалось загрузить продолжение. Попробуйте ещё раз.",
    empty: "В этом канале пока ничего не вышло.",
    focusMissing: "Публикации по этой ссылке на витрине больше нет. Ниже — всё, что вышло в канале.",
    postTitle: "Публикация дня",
    digestTitle: "Недельный дайджест",
    digestLabel: "Воскресный дайджест",
    digestWeek: "за неделю {range}",
    aiCredit: "ИИ",
    sources: "Источники",
    sourcesMissing: "Источники не указаны.",
    moreSourcesOne: "Ещё {count} источник",
    moreSourcesFew: "Ещё {count} источника",
    moreSourcesMany: "Ещё {count} источников",
    noContent: "Текст публикации недоступен.",
  };

  function say(key, params) {
    var text = TEXT[key] || key;
    Object.keys(params || {}).forEach(function (name) {
      text = text.split("{" + name + "}").join(String(params[name]));
    });
    return text;
  }

  // --- the address -----------------------------------------------------------

  function decodeSegment(value) {
    try { return decodeURIComponent(value); } catch (error) { return ""; }
  }

  function anchorOf(value) {
    var anchor = decodeSegment(String(value || ""));
    return ANCHOR.test(anchor) ? anchor : "";
  }

  // `{form, slug, token, anchor}` from the page's path and fragment, or
  // `null` when they name no showcase. The slug is decoration and any text
  // passes; the token has to be one the service could have issued.
  function parseShowcaseAddress(pathname, hash) {
    var path = String(pathname || "");
    var fragment = String(hash || "").replace(/^#/, "");
    var byPath = /^\/c\/([^/]+)\/([^/]+)\/?$/.exec(path);
    if (byPath) {
      var pathToken = decodeSegment(byPath[2]);
      if (!TOKEN.test(pathToken)) return null;
      return { form: "path", slug: decodeSegment(byPath[1]), token: pathToken, anchor: anchorOf(fragment) };
    }
    if (!/^\/c(?:\/|\/index\.html)?$/.test(path)) return null;
    var parts = fragment.split("/");
    if (parts.length < 2 || parts.length > 3) return null;
    var token = decodeSegment(parts[1]);
    if (!parts[0] || !TOKEN.test(token)) return null;
    return { form: "fragment", slug: decodeSegment(parts[0]), token: token, anchor: anchorOf(parts[2] || "") };
  }

  // The same address with the showcase's own slug, in the form it came in
  // and with its anchor: what `history.replaceState` puts in the bar.
  function canonicalAddress(address, slug, search) {
    var query = search || "";
    var name = encodeURIComponent(slug);
    if (address.form === "path") {
      return "/c/" + name + "/" + address.token + query + (address.anchor ? "#" + address.anchor : "");
    }
    return "/c/" + query + "#" + name + "/" + address.token + (address.anchor ? "/" + address.anchor : "");
  }

  // --- what is drawn ------------------------------------------------------------

  // An absolute http(s) address, or "". A relative one is refused too: the
  // API always answers absolute ones, and anything else is not ours.
  function safeHttpUrl(value) {
    if (typeof value !== "string" || !value) return "";
    var parsed;
    try { parsed = new URL(value); } catch (error) { return ""; }
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
  }

  // The one relative address that is ours: on a single-origin run (an empty
  // `apiBaseUrl`) the API has no base to prefix, so a cover comes as
  // `/api/images/<id>` and lives on this page's origin.
  var SAME_ORIGIN_COVER = /^\/api\/images\/[^/]/;

  function coverUrl(value) {
    if (!apiBaseUrl() && typeof value === "string" && SAME_ORIGIN_COVER.test(value)) {
      return safeHttpUrl(window.location.origin + value);
    }
    return safeHttpUrl(value);
  }

  // The console's reading of a stored body (`cleanDisplayText`,
  // `normalizeDisplayStructure` and `renderEditorialText` in `app.js`), so a
  // post reads the same on the showcase as on the site.
  var SUBHEADING_MAX = 70;
  var BULLET_PREFIX = /^[ \t]*(?:[-–—*•·]|\d{1,2}[.)])[ \t]+/;
  var CONCLUSION_LINE = /^что (?:это|всё это) значит(?: для [а-яё]+)?\s*[:?!.]*$/i;
  var CONCLUSION_AFTER_SENTENCE =
    /([.!?…])[ \t]+(Что (?:это|всё это) значит(?: для [а-яё]+)?)[ \t]*[:?!.]*[ \t]*(?=\n|$|[А-ЯЁ])/g;
  var CONCLUSION_AT_LINE_START =
    /^(Что (?:это|всё это) значит(?: для [а-яё]+)?)[ \t]*[:?!.]*[ \t]*(?=\n|$|[А-ЯЁ])/gm;
  var INLINE_HEADING = /^([^.!?:\n]{8,69}:)[ \t]+(\S[^\n]{40,})$/;

  function isSubheading(line) {
    var value = line.trim();
    if (!value) return false;
    if (CONCLUSION_LINE.test(value)) return true;
    return value.charAt(value.length - 1) === ":" && value.length <= SUBHEADING_MAX;
  }

  function normalizeStructure(text) {
    var source = text
      .replace(CONCLUSION_AFTER_SENTENCE, "$1\n\n$2:\n\n")
      .replace(CONCLUSION_AT_LINE_START, "$1:\n\n");
    var blocks = [];
    source.split(/\n{2,}/).forEach(function (rawBlock, blockIndex) {
      var sentences = [];
      function flush() {
        if (sentences.length) {
          blocks.push(sentences.join(" "));
          sentences = [];
        }
      }
      rawBlock.split("\n").forEach(function (rawLine) {
        var line = rawLine.trim();
        if (!line) return;
        var bullet = line.match(BULLET_PREFIX);
        if (bullet) {
          var item = line.slice(bullet[0].length).trim();
          if (item) {
            flush();
            blocks.push("— " + item);
          }
          return;
        }
        if (isSubheading(line)) {
          flush();
          blocks.push(line);
          return;
        }
        var inline = line.match(INLINE_HEADING);
        if (inline && inline[1].replace(/:$/, "").indexOf(" ") >= 0) {
          var remainder = inline[2].trim();
          var keepHeadline = blockIndex === 0 && remainder && remainder[0] === remainder[0].toUpperCase();
          if (!keepHeadline) {
            flush();
            blocks.push(inline[1].trim());
            sentences.push(remainder);
            return;
          }
        }
        sentences.push(line);
      });
      flush();
    });
    return blocks.filter(Boolean).join("\n\n");
  }

  function cleanText(value) {
    var stripped = String(value || "")
      .replace(/\r\n?/g, "\n")
      .replace(/```(?:\w+)?/g, "")
      .replace(/`/g, "")
      .replace(/^\s{0,3}#{1,6}\s*/gm, "")
      .replace(/\*\*([\s\S]+?)\*\*/g, "$1")
      .replace(/__([\s\S]+?)__/g, "$1")
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1$2")
      .replace(/(^|[^_])_([^_\n]+)_(?!_)/g, "$1$2")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    return normalizeStructure(stripped);
  }

  // The card carries the headline above the text, so the first line goes.
  function renderEditorialText(container, value, omitLeadingLines) {
    container.replaceChildren();
    var text = cleanText(value);
    if (!text) {
      var empty = document.createElement("p");
      empty.textContent = say("noContent");
      container.appendChild(empty);
      return;
    }
    for (var dropped = 0; dropped < (Number(omitLeadingLines) || 0); dropped += 1) {
      var lines = text.split("\n");
      var first = lines.findIndex(function (line) { return line.trim(); });
      if (first < 0 || lines.length <= first + 1) break;
      lines.splice(first, 1);
      text = lines.join("\n").trim();
    }
    text.split(/\n{2,}/).map(function (block) { return block.trim(); }).filter(Boolean).forEach(function (block) {
      var isHeading = block.length <= 90 && (
        block.charAt(block.length - 1) === ":"
        || /^(что это значит|почему это важно|что изменилось|главное|контекст)/i.test(block)
      );
      var node = document.createElement(isHeading ? "h3" : "p");
      if (isHeading) node.className = "text-heading";
      node.textContent = block;
      container.appendChild(node);
    });
  }

  // "10:00 · 14 сентября 2026", Moscow time: the API's moments are UTC.
  function formatMoment(value) {
    var raw = String(value || "").trim();
    if (!raw) return "";
    var hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw);
    var date = new Date(hasZone ? raw : raw.replace(/ /, "T") + "Z");
    if (isNaN(date.getTime())) return raw;
    var parts = new Intl.DateTimeFormat("ru-RU", {
      timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit",
      day: "numeric", month: "long", year: "numeric", hour12: false,
    }).formatToParts(date);
    function get(type) {
      var part = parts.find(function (entry) { return entry.type === type; });
      return part ? part.value : "";
    }
    return get("hour") + ":" + get("minute") + " · " + get("day") + " " + get("month") + " " + get("year");
  }

  function formatWeek(startValue, endValue) {
    var start = new Date(startValue + "T12:00:00Z");
    var end = new Date(endValue + "T12:00:00Z");
    if (isNaN(start.getTime()) || isNaN(end.getTime())) return startValue + " — " + endValue;
    var dayMonth = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", timeZone: "Europe/Moscow" });
    var year = new Intl.DateTimeFormat("ru-RU", { year: "numeric", timeZone: "Europe/Moscow" }).format(end);
    return dayMonth.format(start) + " — " + dayMonth.format(end) + " " + year;
  }

  function moreSourcesLabel(count) {
    var category = "many";
    try { category = new Intl.PluralRules("ru-RU").select(count); } catch (error) { /* keep the plural */ }
    var key = category === "one" ? "moreSourcesOne" : category === "few" ? "moreSourcesFew" : "moreSourcesMany";
    return say(key, { count: count });
  }

  function sourceList(links, startIndex) {
    var list = document.createElement("ol");
    list.className = "sources";
    if (startIndex > 0) list.setAttribute("start", String(startIndex + 1));
    links.forEach(function (link) {
      var item = document.createElement("li");
      var anchor = document.createElement("a");
      anchor.href = link.href;
      anchor.setAttribute("target", "_blank");
      anchor.setAttribute("rel", "noopener noreferrer");
      anchor.textContent = link.title || link.href;
      item.appendChild(anchor);
      list.appendChild(item);
    });
    return list;
  }

  function renderSources(container, links) {
    var safe = [];
    var seen = {};
    (Array.isArray(links) ? links : []).forEach(function (link) {
      var href = safeHttpUrl(link && link.url);
      if (!href || seen[href]) return;
      seen[href] = true;
      safe.push({ href: href, title: String((link && link.title) || "").trim() });
    });
    if (!safe.length) {
      var none = document.createElement("p");
      none.className = "meta";
      none.textContent = say("sourcesMissing");
      container.appendChild(none);
      return;
    }
    container.appendChild(sourceList(safe.slice(0, VISIBLE_SOURCES), 0));
    var rest = safe.slice(VISIBLE_SOURCES);
    if (!rest.length) return;
    var details = document.createElement("details");
    details.className = "sources-more";
    var summary = document.createElement("summary");
    summary.textContent = moreSourcesLabel(rest.length);
    details.appendChild(summary);
    details.appendChild(sourceList(rest, VISIBLE_SOURCES));
    container.appendChild(details);
  }

  // One material as the site's feed draws it (`createArchiveItem` in
  // `app.js`), without the share button: forwarding a link is accepted, not
  // encouraged (design D8). Its id is its anchor.
  function createItem(item) {
    var digest = item.kind === "digest";
    var article = document.createElement("article");
    article.className = digest ? "archive-item digest-item" : "archive-item";
    article.id = item.anchor;
    article.setAttribute("tabindex", "-1");
    var heading = String(item.title || "").trim() || say(digest ? "digestTitle" : "postTitle");
    var title = document.createElement("h2");
    title.className = "title";
    title.textContent = heading;
    var meta = document.createElement("div");
    meta.className = "meta";
    var parts = [];
    if (digest) {
      parts.push(say("digestLabel"));
      if (item.window_start && item.window_end) {
        parts.push(say("digestWeek", { range: formatWeek(item.window_start, item.window_end) }));
      }
    }
    var moment = formatMoment(item.published_at);
    if (moment) parts.push(moment);
    if (item.generated_by) parts.push(say("aiCredit") + ": " + item.generated_by);
    meta.textContent = parts.join(" · ");
    article.appendChild(title);
    article.appendChild(meta);
    var cover = coverUrl(item.image_url);
    if (cover) {
      var image = document.createElement("img");
      image.className = "cover";
      image.setAttribute("referrerpolicy", "no-referrer");
      image.setAttribute("loading", "lazy");
      image.setAttribute("decoding", "async");
      image.alt = heading;
      image.addEventListener("error", function () {
        image.removeAttribute("src");
        image.hidden = true;
      });
      image.src = cover;
      article.appendChild(image);
    }
    var body = document.createElement("div");
    body.className = "post-text";
    renderEditorialText(body, item.body_ru, 1);
    article.appendChild(body);
    var label = document.createElement("div");
    label.className = "label";
    label.textContent = say("sources");
    var sources = document.createElement("div");
    sources.className = "sources-block";
    renderSources(sources, item.source_links);
    article.appendChild(label);
    article.appendChild(sources);
    return article;
  }

  // --- the page ---------------------------------------------------------------

  function byId(id) { return document.getElementById(id); }

  var nodes = {
    title: byId("showcaseTitle"),
    kind: byId("showcaseKind"),
    status: byId("showcaseStatus"),
    retry: byId("showcaseRetry"),
    focus: byId("showcaseFocus"),
    feed: byId("showcaseFeed"),
    more: byId("showcaseMore"),
  };
  var state = { address: null, cursor: null, shown: {}, loading: false };

  // The API's origin, or "" for this page's own: the integrated local run
  // leaves `PUBLIC_API_BASE_URL` empty and serves `/c/` from the API itself,
  // and `app.js` reads the empty value the same way.
  function apiBaseUrl() {
    var raw = (window.SIGNAL_DESK_CONFIG || {}).apiBaseUrl;
    return typeof raw === "string" ? raw.replace(/\/+$/, "") : "";
  }

  function status(text) {
    nodes.status.textContent = text || "";
    nodes.status.hidden = !text;
  }

  function busy(on) {
    state.loading = on;
    nodes.feed.setAttribute("aria-busy", on ? "true" : "false");
    nodes.more.disabled = on;
  }

  // The API, asked the way the design says (D8): no cookie, no Referer, and
  // revalidated through its ETag rather than taken from a shared cache.
  function ask(params) {
    var query = ["limit=" + PAGE_LIMIT];
    if (params.focus) query.push("focus=" + encodeURIComponent(params.focus));
    if (params.cursor) query.push("cursor=" + encodeURIComponent(params.cursor));
    var url = apiBaseUrl() + "/api/public/showcases/" + encodeURIComponent(state.address.token) + "?" + query.join("&");
    return fetch(url, {
      method: "GET",
      credentials: "omit",
      referrerPolicy: "no-referrer",
      cache: "no-cache",
      headers: { Accept: "application/json" },
    }).then(function (response) {
      if (response.status === 404 || response.status === 422) return { missing: true };
      if (!response.ok) throw new Error("HTTP " + response.status);
      return response.json().then(function (body) { return { body: body }; });
    });
  }

  function unavailable() {
    document.title = say("unavailableTitle");
    nodes.title.textContent = say("pageTitle");
    nodes.kind.hidden = true;
    nodes.focus.hidden = true;
    nodes.feed.replaceChildren();
    nodes.more.hidden = true;
    nodes.retry.hidden = true;
    status(say("unavailable"));
  }

  function append(container, items) {
    items.forEach(function (item) {
      if (!item || !item.anchor || state.shown[item.anchor]) return;
      state.shown[item.anchor] = true;
      container.appendChild(createItem(item));
    });
  }

  function reduceMotion() {
    try { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (error) { return false; }
  }

  // The material the link named, where it stands: highlighted, scrolled to,
  // and given the focus so a screen reader starts there.
  function reveal(anchor) {
    var target = byId(anchor);
    if (!target) return;
    target.classList.add("is-shared-target");
    if (typeof target.scrollIntoView === "function") {
      target.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "start" });
    }
    if (typeof target.focus === "function") target.focus({ preventScroll: true });
  }

  function more(cursor) {
    state.cursor = cursor || null;
    nodes.more.hidden = !state.cursor;
  }

  function render(page) {
    var channel = page.channel || {};
    var address = state.address;
    if (channel.slug && channel.slug !== address.slug) {
      try {
        window.history.replaceState(null, "", canonicalAddress(address, channel.slug, window.location.search));
      } catch (error) { /* an old browser keeps the address; the page is the same */ }
    }
    document.title = say("documentTitle", { title: channel.title || say("pageTitle") });
    nodes.title.textContent = channel.title || say("pageTitle");
    nodes.kind.textContent = say(channel.kind === "max" ? "kindMax" : channel.kind === "telegram" ? "kindTelegram" : "kindOther");
    nodes.kind.hidden = false;
    nodes.retry.hidden = true;
    var items = Array.isArray(page.items) ? page.items : [];
    var focused = page.focus && page.focus.anchor ? page.focus : null;
    var onPage = Boolean(focused) && items.some(function (item) { return item && item.anchor === focused.anchor; });
    // Named by the link but further down the channel: shown first, and not
    // again when «Показать ещё» reaches it. The first page is drawn once --
    // «Попробовать ещё раз» appears only when it never came.
    if (focused && !onPage) append(nodes.focus, [focused]);
    nodes.focus.hidden = !(focused && !onPage);
    append(nodes.feed, items);
    more(page.next_cursor);
    if (address.anchor && !focused) status(say("focusMissing"));
    else if (!items.length && !focused) status(say("empty"));
    else status("");
    if (focused) reveal(focused.anchor);
  }

  function load() {
    if (state.loading) return;
    busy(true);
    status(say("loading"));
    nodes.retry.hidden = true;
    ask({ focus: state.address.anchor }).then(function (answer) {
      busy(false);
      if (answer.missing) unavailable();
      else render(answer.body || {});
    }).catch(function () {
      busy(false);
      status(say("failed"));
      nodes.retry.hidden = false;
    });
  }

  function loadMore() {
    if (state.loading || !state.cursor) return;
    busy(true);
    ask({ cursor: state.cursor }).then(function (answer) {
      busy(false);
      if (answer.missing) { unavailable(); return; }
      var page = answer.body || {};
      append(nodes.feed, Array.isArray(page.items) ? page.items : []);
      more(page.next_cursor);
      status("");
    }).catch(function () {
      busy(false);
      status(say("moreFailed"));
    });
  }

  // --- cookie notice ----------------------------------------------------------
  // The notice of every public page, under the key the site and the landing
  // share: dismissed on one, gone on all.
  function setupCookieNotice() {
    var notice = byId("cookieNotice");
    var accept = byId("cookieNoticeBtn");
    if (!notice) return;
    var seen = false;
    try { seen = window.localStorage.getItem(COOKIE_KEY) === "1"; } catch (error) { seen = false; }
    if (seen) { notice.hidden = true; return; }
    if (accept) {
      accept.addEventListener("click", function () {
        try { window.localStorage.setItem(COOKIE_KEY, "1"); } catch (error) { /* private mode */ }
        notice.hidden = true;
      });
    }
  }

  // A new link typed or opened in the same tab may differ from this one in its
  // fragment alone, and a fragment change does not load the page again: a new
  // token, or a new anchor, is a new page. `replaceState` above fires no
  // `hashchange`, and a fragment that names no showcase is left alone.
  function followAddress() {
    var next = parseShowcaseAddress(window.location.pathname, window.location.hash);
    var current = state.address;
    if (!next) return;
    if (current && next.token === current.token && (!next.anchor || next.anchor === current.anchor)) return;
    window.location.reload();
  }

  function start() {
    setupCookieNotice();
    nodes.more.addEventListener("click", loadMore);
    nodes.retry.addEventListener("click", load);
    // The skip link moves the focus, not the fragment: in the fragment form
    // the fragment is the address, and `#showcaseFeed` would take the token
    // out of the bar.
    var skip = byId("showcaseSkip");
    if (skip) {
      skip.addEventListener("click", function (event) {
        event.preventDefault();
        if (typeof nodes.feed.focus === "function") nodes.feed.focus();
      });
    }
    window.addEventListener("hashchange", followAddress);
    state.address = parseShowcaseAddress(window.location.pathname, window.location.hash);
    if (!state.address) {
      busy(false);
      unavailable();
      return;
    }
    load();
  }

  start();
})();
