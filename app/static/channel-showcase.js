// The channel showcase page (`/c/`, channel-showcase-v1): what went out in one
// moderator channel, read by the token in the page's address, one week at a
// time with «Поделиться» on every card, as the site's feed draws it
// (channel-showcase-weeks-v1). A classic script loaded after
// `runtime-config.js`; the console script and its dictionary are not part of
// this page.
//
// Four rules shape it, each from the designs (channel-showcase-v1 D2, D8;
// channel-showcase-weeks-v1 D1-D4):
// - both forms of the address are read, forever: `/c/#<slug>/<token>[/<anchor>]`
//   and `/c/<slug>/<token>[#<anchor>]`. A link in a MAX message is never
//   edited, so a form once sent has to keep opening whatever the setting
//   `CHANNEL_SHOWCASE_ADDRESSING` becomes;
// - the address is a capability and goes to no third party: the API is asked
//   without cookies and without a Referer, nothing on the page links to it,
//   and «Поделиться» hands it to the reader alone -- the device's share sheet
//   or the clipboard, never a sharing service's address;
// - a link with an anchor opens the week of its material; a week the reader
//   stepped to is kept in the query (`?week=<Sunday>`) -- a date, not a
//   secret, and Metrika is told `<origin>/c/` whatever the address holds;
// - text reaches the page through `textContent` only, and a link only when
//   its scheme is http or https (`tests/test_source_url_schemes.py`).
// Russian only in v1; the words live in `TEXT`, so an English edition is a
// second table, not a rewrite.
(function () {
  "use strict";

  var COOKIE_KEY = "ainewsdesk.cookieNotice";
  var SNACKBAR_MS = 6000;

  var TOKEN = /^[A-Za-z0-9_-]{22}$/;
  // `FOCUS_REGEX` of `app/channel_showcase.py`: a post's `<date>-<8 hex>`
  // (the id prefix alone is enough for the service) or a digest's
  // `digest-<week>`. Anything else is not an anchor and is dropped.
  var ANCHOR = /^(?:(?:\d{4}-\d{2}-\d{2}-)?[0-9a-f]{6,32}|digest-\d{4}-\d{2}-\d{2})$/;
  var WEEK = /^\d{4}-\d{2}-\d{2}$/;
  var VISIBLE_SOURCES = 3;

  var TEXT = {
    pageTitle: "Витрина канала",
    documentTitle: "{title} — витрина канала — AI News Desk",
    unavailableTitle: "Витрина недоступна — AI News Desk",
    kindMax: "Публикации канала в MAX",
    kindTelegram: "Публикации канала в Telegram",
    kindOther: "Публикации канала",
    loading: "Загружаем публикации канала…",
    loadingWeek: "Загружаем публикации недели…",
    unavailable: "Витрина недоступна — возможно, ссылка устарела.",
    failed: "Не удалось загрузить витрину. Проверьте соединение и попробуйте ещё раз.",
    weekFailed: "Не удалось загрузить неделю. Попробуйте ещё раз.",
    empty: "В этом канале пока ничего не вышло.",
    emptyWeek: "На этой неделе в канале ничего не выходило.",
    focusMissing: "Публикации по этой ссылке на витрине больше нет. Ниже — последние публикации канала.",
    weekCurrent: "Текущая неделя",
    weekArchive: "Архив недели",
    postTitle: "Публикация дня",
    digestTitle: "Недельный дайджест",
    digestLabel: "Воскресный дайджест",
    digestWeek: "за неделю {range}",
    aiDisclosureTextAndCover: "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности",
    aiDisclosureText: "Текст подготовлен с помощью ИИ и может содержать неточности",
    aiDisclosureCover: "Обложка подготовлена с помощью ИИ и может содержать неточности",
    sources: "Источники",
    sourcesMissing: "Источники не указаны.",
    moreSourcesOne: "Ещё {count} источник",
    moreSourcesFew: "Ещё {count} источника",
    moreSourcesMany: "Ещё {count} источников",
    noContent: "Текст публикации недоступен.",
    shareLabel: "Поделиться",
    shareAria: "Поделиться: {title}",
    shareCopied: "Ссылка скопирована",
    shareFailed: "Не удалось скопировать ссылку",
    close: "Закрыть",
  };

  function say(key, params) {
    var text = TEXT[key] || key;
    Object.keys(params || {}).forEach(function (name) {
      text = text.split("{" + name + "}").join(String(params[name]));
    });
    return text;
  }

  // The line a card ends with, the same line the channel's message ends with
  // (`ai-content-disclosure-v1`): the service says what a model made, this
  // page words it. An unknown kind says nothing rather than a dictionary key.
  var DISCLOSURE = { text_and_cover: "aiDisclosureTextAndCover", text: "aiDisclosureText", cover: "aiDisclosureCover" };

  function disclosureOf(item) {
    var kind = item ? item.ai_disclosure : null;
    return kind && Object.prototype.hasOwnProperty.call(DISCLOSURE, kind) ? say(DISCLOSURE[kind]) : "";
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

  // A real Sunday in `YYYY-MM-DD`: the only key a week is asked by. A day
  // the calendar rolls over (`2026-02-30`) is not one.
  function isSunday(value) {
    if (typeof value !== "string" || !WEEK.test(value)) return false;
    var day = new Date(value + "T12:00:00Z");
    return !isNaN(day.getTime()) && day.getUTCDay() === 0 && day.toISOString().slice(0, 10) === value;
  }

  // The week the query names (`?week=<Sunday>`), or "": the page writes it
  // when the reader steps to another week, so a reload stays there. Anything
  // else is dropped rather than asked -- the API would refuse it, and a
  // refusal reads as a showcase that is not there.
  function requestedWeek(search) {
    var week = "";
    try { week = new URLSearchParams(String(search || "")).get("week") || ""; } catch (error) { week = ""; }
    return isSunday(week) ? week : "";
  }

  // `search` with its `week` set, or taken out for "", every other parameter kept.
  function withWeek(search, week) {
    var params;
    try { params = new URLSearchParams(String(search || "")); } catch (error) { params = new URLSearchParams(""); }
    if (week) params.set("week", week);
    else params.delete("week");
    var query = params.toString();
    return query ? "?" + query : "";
  }

  // What «Поделиться» hands on: this showcase on this site, in the form the
  // reader came by, at one material -- the very link the channel's own
  // message carries. No query: the anchor finds the week, and a campaign mark
  // of the link the reader came by is not theirs to pass on.
  function shareAddress(origin, address, slug, anchor) {
    var at = { form: address.form, token: address.token, anchor: ANCHOR.test(String(anchor || "")) ? anchor : "" };
    return String(origin || "").replace(/\/+$/, "") + canonicalAddress(at, slug, "");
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
  var HEADLINE_MAX = 120;
  var SENTENCE_INSIDE = /[.!?…][ \t]+\S/;

  // `looksLikeDisplayHeadline` in `app.js` (`headline-title-case-v1`).
  function looksLikeHeadline(line) {
    var value = line.trim();
    return Boolean(value) && value.length <= HEADLINE_MAX
      && !/[.!…,;:]$/.test(value) && !SENTENCE_INSIDE.test(value);
  }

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
          var keepHeadline = blockIndex === 0
            && (looksLikeHeadline(line) || (remainder && remainder[0] === remainder[0].toUpperCase()));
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
  // Headings inside the text are `h4`: the page is h1 the channel, h2 the
  // week, h3 a card.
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
      var node = document.createElement(isHeading ? "h4" : "p");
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

  // "14 сентября — 20 сентября 2026": `formatWeekRange` of `app.js`, for the
  // week bar and a digest's subtitle alike.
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

  // Icons drawn node by node -- nothing on this page is written as markup.
  // The share glyph is the site's (`SHARE_ICON_SVG` in `app.js`), the close
  // glyph the snackbar's.
  var SVG_NS = "http://www.w3.org/2000/svg";
  var SHARE_GLYPH = [
    ["circle", { cx: "18", cy: "5", r: "3" }],
    ["circle", { cx: "6", cy: "12", r: "3" }],
    ["circle", { cx: "18", cy: "19", r: "3" }],
    ["path", { d: "M8.6 13.5l6.8 4M15.4 6.5l-6.8 4" }],
  ];
  var CLOSE_GLYPH = [["path", { d: "M6 6l12 12M18 6 6 18" }]];

  function icon(shapes, attributes) {
    var svg = document.createElementNS(SVG_NS, "svg");
    var own = { viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false" };
    Object.keys(attributes || {}).forEach(function (name) { own[name] = attributes[name]; });
    Object.keys(own).forEach(function (name) { svg.setAttribute(name, own[name]); });
    shapes.forEach(function (shape) {
      var node = document.createElementNS(SVG_NS, shape[0]);
      Object.keys(shape[1]).forEach(function (name) { node.setAttribute(name, shape[1][name]); });
      svg.appendChild(node);
    });
    return svg;
  }

  // The site's icon-only share control (`createShareButton` in `app.js`):
  // a 44 px circle at the right of the meta line, named for the screen
  // reader by the card's headline.
  function createShareButton(anchor, heading) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "btn share-btn";
    button.setAttribute("aria-label", say("shareAria", { title: heading }));
    button.title = say("shareLabel");
    var glyph = document.createElement("span");
    glyph.className = "share-btn-icon";
    glyph.setAttribute("aria-hidden", "true");
    glyph.appendChild(icon(SHARE_GLYPH, {
      fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round",
    }));
    button.appendChild(glyph);
    button.addEventListener("click", function () { share(anchor, heading); });
    return button;
  }

  // One material as the site's feed draws it (`createArchiveItem` in
  // `app.js`), share button included. Its id is its anchor.
  function createItem(item) {
    var digest = item.kind === "digest";
    var article = document.createElement("article");
    article.className = digest ? "archive-item digest-item" : "archive-item";
    article.id = item.anchor;
    article.setAttribute("tabindex", "-1");
    var heading = String(item.title || "").trim() || say(digest ? "digestTitle" : "postTitle");
    var title = document.createElement("h3");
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
    meta.textContent = parts.join(" · ");
    var head = document.createElement("div");
    head.className = "archive-item-head";
    head.appendChild(meta);
    head.appendChild(createShareButton(item.anchor, heading));
    article.appendChild(title);
    article.appendChild(head);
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
    var disclosure = disclosureOf(item);
    if (disclosure) {
      var note = document.createElement("p");
      note.className = "ai-disclosure";
      note.textContent = disclosure;
      article.appendChild(note);
    }
    return article;
  }

  // --- the page ---------------------------------------------------------------

  function byId(id) { return document.getElementById(id); }

  var nodes = {
    title: byId("showcaseTitle"),
    kind: byId("showcaseKind"),
    weekNav: byId("showcaseWeekNav"),
    previous: byId("showcasePrevWeek"),
    next: byId("showcaseNextWeek"),
    weekTitle: byId("showcaseWeekTitle"),
    weekRange: byId("showcaseWeekRange"),
    status: byId("showcaseStatus"),
    retry: byId("showcaseRetry"),
    feed: byId("showcaseFeed"),
    toast: byId("showcaseToast"),
  };
  var state = { address: null, slug: "", previous: null, next: null, shown: {}, loading: false, retry: null };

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

  // An arrow is live when there is a week that way and nothing is loading,
  // like the site's (`renderPublicWeek`).
  function arrows() {
    [[nodes.previous, state.previous], [nodes.next, state.next]].forEach(function (pair) {
      var off = state.loading || !pair[1];
      pair[0].disabled = off;
      pair[0].setAttribute("aria-disabled", off ? "true" : "false");
    });
  }

  function busy(on) {
    state.loading = on;
    nodes.feed.setAttribute("aria-busy", on ? "true" : "false");
    arrows();
  }

  // The API, asked the way the design says (D8): no cookie, no Referer, and
  // revalidated through its ETag rather than taken from a shared cache.
  function ask(params) {
    var query = [];
    if (params.week) query.push("week=" + encodeURIComponent(params.week));
    if (params.focus) query.push("focus=" + encodeURIComponent(params.focus));
    var url = apiBaseUrl() + "/api/public/showcases/" + encodeURIComponent(state.address.token)
      + (query.length ? "?" + query.join("&") : "");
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
    nodes.weekNav.hidden = true;
    state.previous = null;
    state.next = null;
    arrows();
    nodes.feed.replaceChildren();
    nodes.retry.hidden = true;
    status(say("unavailable"));
  }

  function append(items) {
    items.forEach(function (item) {
      if (!item || !item.anchor || state.shown[item.anchor]) return;
      state.shown[item.anchor] = true;
      nodes.feed.appendChild(createItem(item));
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

  function replaceAddress(url) {
    try {
      window.history.replaceState(null, "", url);
    } catch (error) { /* an old browser keeps the address; the page is the same */ }
  }

  // The week bar, as the site draws it: «Текущая неделя» or «Архив недели»
  // over the dates. An answer without a week -- the service before weeks,
  // after a rollback of its image -- has no bar, and its items still show.
  function renderWeek(page) {
    if (!page.week_key) {
      nodes.weekNav.hidden = true;
      state.previous = null;
      state.next = null;
      return;
    }
    state.previous = page.previous_week_key || null;
    state.next = page.next_week_key || null;
    nodes.weekTitle.textContent = say(page.is_current ? "weekCurrent" : "weekArchive");
    nodes.weekRange.textContent = formatWeek(page.window_start, page.window_end);
    nodes.weekNav.hidden = false;
  }

  function render(page, options) {
    var channel = page.channel || {};
    var address = state.address;
    state.slug = channel.slug || address.slug;
    if (options.navigated) {
      // A week the reader stepped to: kept in the query, and the anchor of
      // the link that opened the page leaves the address with its week.
      address.anchor = "";
      replaceAddress(canonicalAddress(address, state.slug, withWeek(window.location.search, page.week_key)));
    } else if (channel.slug && channel.slug !== address.slug) {
      replaceAddress(canonicalAddress(address, channel.slug, window.location.search));
    }
    address.slug = state.slug;
    document.title = say("documentTitle", { title: channel.title || say("pageTitle") });
    nodes.title.textContent = channel.title || say("pageTitle");
    nodes.kind.textContent = say(channel.kind === "max" ? "kindMax" : channel.kind === "telegram" ? "kindTelegram" : "kindOther");
    nodes.kind.hidden = false;
    nodes.retry.hidden = true;
    renderWeek(page);
    var items = Array.isArray(page.items) ? page.items.slice() : [];
    var focused = options.initial && page.focus && page.focus.anchor ? page.focus : null;
    var onPage = Boolean(focused) && items.some(function (item) { return item && item.anchor === focused.anchor; });
    // The service opens the week of the linked material, so it is on the
    // page; an answer that does not -- the service before weeks -- puts it
    // first rather than leave the reader without it.
    if (focused && !onPage) items.unshift(focused);
    state.shown = {};
    nodes.feed.replaceChildren();
    append(items);
    if (options.initial && address.anchor && !focused) status(say("focusMissing"));
    else if (!items.length) status(say(state.previous || state.next ? "emptyWeek" : "empty"));
    else status("");
    if (focused) reveal(focused.anchor);
  }

  // One request and what follows it: the first page (`initial`) or another
  // week (`navigated`). «Попробовать ещё раз» repeats the one that failed.
  function fetchPage(params, options) {
    if (state.loading) return;
    busy(true);
    status(say(options.initial ? "loading" : "loadingWeek"));
    nodes.retry.hidden = true;
    ask(params).then(function (answer) {
      if (answer.missing) {
        busy(false);
        unavailable();
        return;
      }
      render(answer.body || {}, options);
      busy(false);
      // The arrow pressed may be the last one that way: the focus goes to
      // the week it opened rather than to the page.
      if (options.from && options.from.disabled && typeof nodes.weekRange.focus === "function") {
        nodes.weekRange.focus();
      }
    }).catch(function () {
      busy(false);
      state.retry = function () { fetchPage(params, options); };
      status(say(options.initial ? "failed" : "weekFailed"));
      nodes.retry.hidden = false;
    });
  }

  function step(towardsEarlier) {
    var week = towardsEarlier ? state.previous : state.next;
    if (!week || state.loading) return;
    fetchPage({ week: week }, { navigated: true, from: towardsEarlier ? nodes.previous : nodes.next });
  }

  // --- «Поделиться» -------------------------------------------------------------
  // The site's way (`sharePublication` in `app.js`): the device's share sheet
  // on a touch screen, the clipboard elsewhere or when the sheet fails.

  function prefersNativeShare() {
    try {
      return Boolean(
        window.navigator && window.navigator.share
        && window.matchMedia && window.matchMedia("(pointer: coarse)").matches
      );
    } catch (error) {
      return false;
    }
  }

  function copyText(value) {
    var clipboard = window.navigator && window.navigator.clipboard;
    if (clipboard && clipboard.writeText && window.isSecureContext !== false) {
      return clipboard.writeText(value);
    }
    return new Promise(function (resolve, reject) {
      var field = document.createElement("textarea");
      field.value = value;
      field.setAttribute("readonly", "");
      field.style.position = "fixed";
      field.style.left = "-9999px";
      document.body.appendChild(field);
      field.select();
      var copied = false;
      try { copied = document.execCommand("copy"); } catch (error) { copied = false; }
      document.body.removeChild(field);
      if (copied) resolve();
      else reject(new Error("copy failed"));
    });
  }

  function copyAndSay(url) {
    return copyText(url).then(function () {
      toast(say("shareCopied"), "success");
    }, function () {
      toast(say("shareFailed"), "error");
    });
  }

  function share(anchor, heading) {
    var url = shareAddress(window.location.origin, state.address, state.slug || state.address.slug, anchor);
    if (prefersNativeShare()) {
      return Promise.resolve()
        .then(function () { return window.navigator.share({ title: heading, text: heading, url: url }); })
        .catch(function (error) {
          if (error && error.name === "AbortError") return undefined;
          return copyAndSay(url);
        });
    }
    return copyAndSay(url);
  }

  // The snackbar of the guide (§7.9, `showToast` in `app.js`): one at a time,
  // 6 s, held while the pointer or the focus is on it.
  var toastTimer = null;

  function toast(message, tone) {
    var region = nodes.toast;
    if (!region) return;
    if (toastTimer) {
      clearTimeout(toastTimer);
      toastTimer = null;
    }
    region.replaceChildren();
    var bar = document.createElement("div");
    bar.className = "md-snackbar" + (tone === "error" ? " is-error" : tone === "success" ? " is-success" : "");
    var text = document.createElement("p");
    text.className = "md-snackbar__text";
    text.textContent = message;
    var actions = document.createElement("span");
    actions.className = "md-snackbar__actions";
    var close = document.createElement("button");
    close.type = "button";
    close.className = "md-icon-btn";
    close.setAttribute("aria-label", say("close"));
    close.appendChild(icon(CLOSE_GLYPH, { class: "md-icon" }));
    function dismiss() {
      if (toastTimer) clearTimeout(toastTimer);
      toastTimer = null;
      region.replaceChildren();
    }
    function arm() {
      toastTimer = setTimeout(dismiss, SNACKBAR_MS);
    }
    function hold() {
      if (toastTimer) clearTimeout(toastTimer);
      toastTimer = null;
    }
    close.addEventListener("click", dismiss);
    actions.appendChild(close);
    bar.appendChild(text);
    bar.appendChild(actions);
    bar.addEventListener("mouseenter", hold);
    bar.addEventListener("focusin", hold);
    bar.addEventListener("mouseleave", function () { if (!toastTimer) arm(); });
    bar.addEventListener("focusout", function () { if (!toastTimer) arm(); });
    region.appendChild(bar);
    arm();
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
    nodes.previous.addEventListener("click", function () { step(true); });
    nodes.next.addEventListener("click", function () { step(false); });
    nodes.retry.addEventListener("click", function () { if (state.retry) state.retry(); });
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
    // A link to a material opens that material's week; otherwise the week
    // the query keeps, or the one the service opens with.
    var week = state.address.anchor ? "" : requestedWeek(window.location.search);
    state.retry = function () { fetchPage({ focus: state.address.anchor, week: week }, { initial: true }); };
    state.retry();
  }

  start();
})();
