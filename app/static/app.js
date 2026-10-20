// The application script of the console and the public site: the archive,
// the editorial desk, the digest desk, settings, surfaces, the security
// console. One classic script, loaded at the end of the body after
// `i18n.js` (it reads `I18N` from the global lexical scope) and after
// `runtime-config.js` (it reads `window.SIGNAL_DESK_CONFIG`).
//
// Left the document in F4 of the front-end split (`docs/review/findings/
// stage1.1/00-registry.md`, N-33). The split into modules by area (F10) and
// a strict CSP come after; until then the file is what the inline script
// block of the document was, dedented by four spaces.

const LANGUAGE_STORAGE_KEY = "ainewsdesk.language";
const DATE_LOCALES = { ru: "ru-RU", en: "en-GB" };

function detectLanguage() {
  // An explicit query wins, then the reader's stored choice, then the path
  // the static build serves the English document from.
  try {
    const requested = new URLSearchParams(window.location.search).get("lang");
    if (requested === "ru" || requested === "en") return requested;
  } catch (error) { /* malformed query string: fall through */ }
  try {
    const stored = window.localStorage.getItem(LANGUAGE_STORAGE_KEY);
    if (stored === "ru" || stored === "en") return stored;
  } catch (error) { /* storage blocked: fall through */ }
  return /^\/en(\/|$)/.test(window.location.pathname) ? "en" : "ru";
}

let currentLanguage = detectLanguage();

function t(key, vars) {
  const table = I18N[currentLanguage] || I18N.ru;
  let value = table[key];
  if (value === undefined) value = I18N.ru[key];
  if (value === undefined) return key;
  if (!vars) return value;
  return value.replace(/\{(\w+)\}/g, (match, name) => (
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : match
  ));
}

function dateLocale() {
  return DATE_LOCALES[currentLanguage] || DATE_LOCALES.ru;
}

function applyStaticTranslations(root) {
  const scope = root || document;
  scope.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  scope.querySelectorAll("[data-i18n-aria]").forEach((node) => {
    node.setAttribute("aria-label", t(node.dataset.i18nAria));
  });
  scope.querySelectorAll("[data-i18n-alt]").forEach((node) => {
    node.setAttribute("alt", t(node.dataset.i18nAlt));
  });
  scope.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    node.setAttribute("placeholder", t(node.dataset.i18nPlaceholder));
  });
}

// Pick the reader's language edition of a post or digest, falling back to the
// other one when a legacy record carries only Russian.
function localizedBody(item) {
  if (!item) return { text: "", fallback: null };
  const ru = String(item.body_ru || "").trim();
  const en = String(item.body_en || "").trim();
  const preferred = currentLanguage === "en" ? en : ru;
  if (preferred) return { text: preferred, fallback: null };
  const other = currentLanguage === "en" ? ru : en;
  if (!other) return { text: "", fallback: null };
  return {
    text: other,
    fallback: currentLanguage === "en" ? "common.onlyRussian" : "common.onlyEnglish",
  };
}

function localizedTitle(item, fallbackKey) {
  if (!item) return t(fallbackKey);
  const preferred = currentLanguage === "en" ? item.title_en : (item.title_ru || item.title);
  const other = currentLanguage === "en" ? (item.title_ru || item.title) : item.title_en;
  return String(preferred || other || "").trim() || t(fallbackKey);
}

// Links marked `data-localized-href` -- the offer and the policy in the
// footer, the cookie notice and the administrator's preview -- lead to the
// edition of the reader's language: `/en/privacy/` for English, `/privacy/`
// for Russian. The build does the same for the English document
// (`localize_links` in `scripts/build_frontend.py`); here it follows the
// switch.
function localizedPath(href, language) {
  const base = String(href || "/").replace(/^\/en(?=\/)/, "");
  return language === "en" ? `/en${base}` : base;
}

function localizeLinks(language) {
  document.querySelectorAll("a[data-localized-href]").forEach((link) => {
    link.setAttribute("href", localizedPath(link.getAttribute("href"), language));
  });
}

function setLanguage(language, options) {
  const next = language === "en" ? "en" : "ru";
  const persist = !options || options.persist !== false;
  currentLanguage = next;
  document.documentElement.lang = next;
  if (persist) {
    try {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, next);
    } catch (error) { /* storage blocked: the choice lives for this page only */ }
  }
  document.querySelectorAll(".lang-btn").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.lang === next));
  });
  applyStaticTranslations();
  localizeLinks(next);
  rerenderForLanguage();
}

const runtimeConfig = window.SIGNAL_DESK_CONFIG || {};
const apiBaseUrl = String(runtimeConfig.apiBaseUrl || "").replace(/\/+$/, "");
const tabs = document.querySelectorAll(".tab");
const panels = document.querySelectorAll(".panel");
const restrictedTabs = document.querySelectorAll(".tab.restricted");
const primaryTabs = document.getElementById("primaryTabs");
const publicFeed = document.getElementById("public-feed");
const authForm = document.getElementById("authForm");
const authDialog = document.getElementById("authDialog");
const authState = document.getElementById("authState");
const ownerSelect = document.getElementById("ownerSelect");
const signInBtn = document.getElementById("signInBtn");
const signOutBtn = document.getElementById("signOutBtn");
const openSignInBtn = document.getElementById("openSignInBtn");
const adminLeads = document.getElementById("adminLeads");
const adminLeadsHint = document.getElementById("adminLeadsHint");
const adminLeadsFilter = document.getElementById("adminLeadsFilter");
const adminLeadsCount = document.getElementById("adminLeadsCount");
let adminLeadList = [];
let adminLeadsTotal = 0;
const cookieNotice = document.getElementById("cookieNotice");
const topbarBusinessLink = document.getElementById("topbarBusinessLink");
const footerBusinessLink = document.getElementById("footerBusinessLink");
const topbarActions = document.getElementById("topbarActions");
const topbarRegisterBtn = document.getElementById("topbarRegisterBtn");
const topbarLeadLink = document.getElementById("topbarLeadLink");
const adminLandingSwitch = document.getElementById("adminLandingSwitch");
const adminLandingState = document.getElementById("adminLandingState");
const adminLandingLeads = document.getElementById("adminLandingLeads");
const cookieNoticeBtn = document.getElementById("cookieNoticeBtn");
const closeAuthBtn = document.getElementById("closeAuthBtn");
const sessionBar = document.getElementById("sessionBar");
const topbar = document.querySelector(".topbar");
const loginInput = document.getElementById("loginInput");
const loginLabel = document.getElementById("loginLabel");
const passwordInput = document.getElementById("passwordInput");
const passwordToggleBtn = document.getElementById("passwordToggleBtn");
const passwordInputRule = document.getElementById("passwordInputRule");
const passwordInputAssist = document.getElementById("passwordInputAssist");
const forgotPasswordBtn = document.getElementById("forgotPasswordBtn");
const authResetField = document.getElementById("authResetField");
const authResetPassword = document.getElementById("authResetPassword");
const resetPasswordToggleBtn = document.getElementById("resetPasswordToggleBtn");
const authBackBtn = document.getElementById("authBackBtn");
const securityForgotHint = document.getElementById("securityForgotHint");
const dailySummary = document.getElementById("dailySummary");
const queueList = document.getElementById("queueList");
const deskDateInput = document.getElementById("deskDateInput");
const deskDateList = document.getElementById("deskDateList");
const deskDatePrevBtn = document.getElementById("deskDatePrevBtn");
const deskDateNextBtn = document.getElementById("deskDateNextBtn");
const deskDateTodayBtn = document.getElementById("deskDateTodayBtn");
const historyBox = document.getElementById("historyBox");
const promptLogsBox = document.getElementById("promptLogsBox");
const editorialReviewBox = document.getElementById("editorialReviewBox");
const pipelinePromptLogs = document.getElementById("pipelinePromptLogs");
const commentInput = document.getElementById("comment");
const pipelineList = document.getElementById("pipelineList");
const toastRegion = document.getElementById("toastRegion");
const draftImageWarning = document.getElementById("draftImageWarning");
const draftTranslationWarning = document.getElementById("draftTranslationWarning");
const regenerateTranslationBtn = document.getElementById("regenerateTranslationBtn");
const editBodyRu = document.getElementById("editBodyRu");
const editBodyEn = document.getElementById("editBodyEn");
const editTextGuidance = document.getElementById("editTextGuidance");
const editImageGuidance = document.getElementById("editImageGuidance");
const editImagePrompt = document.getElementById("editImagePrompt");
const editRunReview = document.getElementById("editRunReview");
const editRegenerateImage = document.getElementById("editRegenerateImage");
const editSaveBtn = document.getElementById("editSaveBtn");
const editRevertBtn = document.getElementById("editRevertBtn");
const editStatus = document.getElementById("editStatus");
const coverHistory = document.getElementById("coverHistory");
const coverHistoryStatus = document.getElementById("coverHistoryStatus");
const reviewAgainBtn = document.getElementById("reviewAgainBtn");
const reviewRoundsInput = document.getElementById("reviewRoundsInput");
const reviewAgainStatus = document.getElementById("reviewAgainStatus");
const archiveList = document.getElementById("archiveList");
const previousWeekBtn = document.getElementById("previousWeekBtn");
const nextWeekBtn = document.getElementById("nextWeekBtn");
const generateDraftBtn = document.getElementById("generateDraftBtn");
const scheduleAtInput = document.getElementById("scheduleAtInput");
const scheduleAtLabel = document.getElementById("scheduleAtLabel");
const scheduleBtn = document.getElementById("scheduleBtn");
const unscheduleBtn = document.getElementById("unscheduleBtn");
const scheduleStatus = document.getElementById("scheduleStatus");
const digestList = document.getElementById("digestList");
const digestPromptLogs = document.getElementById("digestPromptLogs");
const digestEditorialReview = document.getElementById("digestEditorialReview");
const digestImageWarning = document.getElementById("digestImageWarning");
const digestComment = document.getElementById("digestComment");
const digestHistoryBox = document.getElementById("digestHistoryBox");
const digestApproveBtn = document.getElementById("digestApproveBtn");
const digestPublishBtn = document.getElementById("digestPublishBtn");
const digestRejectBtn = document.getElementById("digestRejectBtn");
const digestUnpublishBtn = document.getElementById("digestUnpublishBtn");
const digestHideBtn = document.getElementById("digestHideBtn");
const digestRestoreBtn = document.getElementById("digestRestoreBtn");
const digestReopenBtn = document.getElementById("digestReopenBtn");
const digestRegenerateBtn = document.getElementById("digestRegenerateBtn");
const digestRegenerateImageBtn = document.getElementById("digestRegenerateImageBtn");
const digestRegenerateTranslationBtn = document.getElementById("digestRegenerateTranslationBtn");
const digestReviewAgainBtn = document.getElementById("digestReviewAgainBtn");
const digestReviewRoundsInput = document.getElementById("digestReviewRoundsInput");
const digestReviewAgainStatus = document.getElementById("digestReviewAgainStatus");
const digestEditBodyRu = document.getElementById("digestEditBodyRu");
const digestEditBodyEn = document.getElementById("digestEditBodyEn");
const digestEditTextGuidance = document.getElementById("digestEditTextGuidance");
const digestEditImageGuidance = document.getElementById("digestEditImageGuidance");
const digestEditImagePrompt = document.getElementById("digestEditImagePrompt");
const digestEditRunReview = document.getElementById("digestEditRunReview");
const digestEditRegenerateImage = document.getElementById("digestEditRegenerateImage");
const digestEditSaveBtn = document.getElementById("digestEditSaveBtn");
const digestEditRevertBtn = document.getElementById("digestEditRevertBtn");
const digestEditStatus = document.getElementById("digestEditStatus");
const digestCoverHistory = document.getElementById("digestCoverHistory");
const digestCoverHistoryStatus = document.getElementById("digestCoverHistoryStatus");
const contentProviderSelect = document.getElementById("contentProviderSelect");
const imageProviderSelect = document.getElementById("imageProviderSelect");
const saveProvidersBtn = document.getElementById("saveProvidersBtn");
const providerHint = document.getElementById("providerHint");
const presetSelect = document.getElementById("presetSelect");
const applyPresetBtn = document.getElementById("applyPresetBtn");
const presetActive = document.getElementById("presetActive");
const openTuningBtn = document.getElementById("openTuningBtn");
const tuningDialog = document.getElementById("tuningDialog");
const tuningPresetSelect = document.getElementById("tuningPresetSelect");
const tuningNameInput = document.getElementById("tuningNameInput");
const tuningSections = document.getElementById("tuningSections");
const tuningHint = document.getElementById("tuningHint");
const tuningSaveBtn = document.getElementById("tuningSaveBtn");
const tuningSaveAsBtn = document.getElementById("tuningSaveAsBtn");
const tuningDeleteBtn = document.getElementById("tuningDeleteBtn");
const tuningResetBtn = document.getElementById("tuningResetBtn");
const tuningActivateBtn = document.getElementById("tuningActivateBtn");
const tuningRefreshModelsBtn = document.getElementById("tuningRefreshModelsBtn");
const tuningCloseBtn = document.getElementById("tuningCloseBtn");
const tuningCancelBtn = document.getElementById("tuningCancelBtn");
const publishTimeHourSelect = document.getElementById("publishTimeHourSelect");
const publishTimeMinuteSelect = document.getElementById("publishTimeMinuteSelect");
const savePublishTimeBtn = document.getElementById("savePublishTimeBtn");
const resetPublishTimeBtn = document.getElementById("resetPublishTimeBtn");
const publishTimeHint = document.getElementById("publishTimeHint");
// Hours 00-23 and minutes 00-59: a full civil day, independent of the OS
// 12-hour clock that a native `type="time"` input would follow.
const PUBLISH_TIME_HOUR_COUNT = 24;
const PUBLISH_TIME_MINUTE_COUNT = 60;

function padTimePart(value) {
  return String(value).padStart(2, "0");
}

function fillPublishTimeSelect(select, count) {
  const fragment = document.createDocumentFragment();
  for (let value = 0; value < count; value += 1) {
    const option = document.createElement("option");
    const label = padTimePart(value);
    option.value = label;
    option.textContent = label;
    fragment.appendChild(option);
  }
  select.replaceChildren(fragment);
  select.selectedIndex = -1;
}

fillPublishTimeSelect(publishTimeHourSelect, PUBLISH_TIME_HOUR_COUNT);
fillPublishTimeSelect(publishTimeMinuteSelect, PUBLISH_TIME_MINUTE_COUNT);

function publishTimePickerBusy() {
  return document.activeElement === publishTimeHourSelect
    || document.activeElement === publishTimeMinuteSelect;
}

function readPublishTime() {
  const hour = publishTimeHourSelect.value;
  const minute = publishTimeMinuteSelect.value;
  if (!hour || !minute) return "";
  return `${hour}:${minute}`;
}

function writePublishTime(value) {
  const match = /^(\d{2}):(\d{2})$/.exec((value || "").trim());
  if (!match) {
    publishTimeHourSelect.selectedIndex = -1;
    publishTimeMinuteSelect.selectedIndex = -1;
    return;
  }
  publishTimeHourSelect.value = match[1];
  publishTimeMinuteSelect.value = match[2];
}

const quotaInput = document.getElementById("quotaInput");
const saveQuotaBtn = document.getElementById("saveQuotaBtn");
const resetQuotaBtn = document.getElementById("resetQuotaBtn");
const bodyLengthMinInput = document.getElementById("bodyLengthMinInput");
const bodyLengthMaxInput = document.getElementById("bodyLengthMaxInput");
const saveBodyLengthBtn = document.getElementById("saveBodyLengthBtn");
const resetBodyLengthBtn = document.getElementById("resetBodyLengthBtn");
const bodyLengthHint = document.getElementById("bodyLengthHint");
const generateLengthPanel = document.getElementById("generateLengthPanel");
const generateLengthSummary = document.getElementById("generateLengthSummary");
const generateMinCharsInput = document.getElementById("generateMinCharsInput");
const generateMaxCharsInput = document.getElementById("generateMaxCharsInput");
const generateRememberLength = document.getElementById("generateRememberLength");
const generateLengthHint = document.getElementById("generateLengthHint");
const quotaHint = document.getElementById("quotaHint");
const topicsRows = document.getElementById("topicsRows");
const topicsSchedule = document.getElementById("topicsSchedule");
const addTopicBtn = document.getElementById("addTopicBtn");
const templateTopicsBtn = document.getElementById("templateTopicsBtn");
const saveTopicsBtn = document.getElementById("saveTopicsBtn");
const resetTopicsBtn = document.getElementById("resetTopicsBtn");
const topicsHint = document.getElementById("topicsHint");
const adminOnlyNodes = document.querySelectorAll(".admin-only");
const securitySessions = document.getElementById("securitySessions");
const securitySessionsHint = document.getElementById("securitySessionsHint");
const securityAccount = document.getElementById("securityAccount");
const securityEvents = document.getElementById("securityEvents");
const securityEventsHint = document.getElementById("securityEventsHint");
const securityEventTypeSelect = document.getElementById("securityEventTypeSelect");
const securityOutcomeSelect = document.getElementById("securityOutcomeSelect");
const securityScopeSelect = document.getElementById("securityScopeSelect");
const securityEventsMoreBtn = document.getElementById("securityEventsMoreBtn");
const revokeOtherSessionsBtn = document.getElementById("revokeOtherSessionsBtn");
const securityEmailInput = document.getElementById("securityEmailInput");
const securityEmailSendBtn = document.getElementById("securityEmailSendBtn");
const securityEmailCodeField = document.getElementById("securityEmailCodeField");
const securityEmailCodeInput = document.getElementById("securityEmailCodeInput");
const securityEmailConfirmActions = document.getElementById("securityEmailConfirmActions");
const securityEmailConfirmBtn = document.getElementById("securityEmailConfirmBtn");
const securityEmailHint = document.getElementById("securityEmailHint");
const securityTwoFactorLabel = document.getElementById("securityTwoFactorLabel");
const securityTwoFactorToggle = document.getElementById("securityTwoFactorToggle");
const securityTwoFactorHint = document.getElementById("securityTwoFactorHint");
const securityCurrentPassword = document.getElementById("securityCurrentPassword");
const securityNewLogin = document.getElementById("securityNewLogin");
const securityNewPassword = document.getElementById("securityNewPassword");
const securityNewPasswordRepeat = document.getElementById("securityNewPasswordRepeat");
const securityCurrentPasswordToggleBtn = document.getElementById("securityCurrentPasswordToggleBtn");
const securityNewPasswordToggleBtn = document.getElementById("securityNewPasswordToggleBtn");
const securityNewPasswordRepeatToggleBtn = document.getElementById("securityNewPasswordRepeatToggleBtn");
const securityCredentialsSendBtn = document.getElementById("securityCredentialsSendBtn");
const securityCredentialsCodeField = document.getElementById("securityCredentialsCodeField");
const securityCredentialsCodeInput = document.getElementById("securityCredentialsCodeInput");
const securityCredentialsConfirmActions = document.getElementById("securityCredentialsConfirmActions");
const securityCredentialsConfirmBtn = document.getElementById("securityCredentialsConfirmBtn");
const securityCredentialsHint = document.getElementById("securityCredentialsHint");
const authCodeField = document.getElementById("authCodeField");
const authCodeInput = document.getElementById("authCodeInput");
const authCodeHint = document.getElementById("authCodeHint");
const yandexSignInBtn = document.getElementById("yandexSignInBtn");
const securityYandexHint = document.getElementById("securityYandexHint");
const securityYandexLinkBtn = document.getElementById("securityYandexLinkBtn");
const securityYandexUnlinkBtn = document.getElementById("securityYandexUnlinkBtn");
const securityYandexUnlinkField = document.getElementById("securityYandexUnlinkField");
const securityYandexPassword = document.getElementById("securityYandexPassword");
const securityYandexPasswordToggleBtn = document.getElementById("securityYandexPasswordToggleBtn");
const securityYandexConfirmActions = document.getElementById("securityYandexConfirmActions");
const securityYandexConfirmBtn = document.getElementById("securityYandexConfirmBtn");
const adminAccounts = document.getElementById("adminAccounts");
const adminAccountsHint = document.getElementById("adminAccountsHint");
const adminInviteLogin = document.getElementById("adminInviteLogin");
const adminInviteEmail = document.getElementById("adminInviteEmail");
const adminInviteRole = document.getElementById("adminInviteRole");
const adminInviteBtn = document.getElementById("adminInviteBtn");
const adminInviteHint = document.getElementById("adminInviteHint");
const securitySessionsScopeSelect = document.getElementById("securitySessionsScopeSelect");
const adminSessions = document.getElementById("adminSessions");
const adminSessionsHint = document.getElementById("adminSessionsHint");
const adminSessionStatusSelect = document.getElementById("adminSessionStatusSelect");
const adminSessionAccountSelect = document.getElementById("adminSessionAccountSelect");
const adminSessionFrom = document.getElementById("adminSessionFrom");
const adminSessionTo = document.getElementById("adminSessionTo");
const adminSessionsMoreBtn = document.getElementById("adminSessionsMoreBtn");
const adminSessionResetBtn = document.getElementById("adminSessionResetBtn");
const authInviteField = document.getElementById("authInviteField");
const authInvitePassword = document.getElementById("authInvitePassword");
const invitePasswordToggleBtn = document.getElementById("invitePasswordToggleBtn");
const authDialogTitle = document.getElementById("authDialogTitle");
const accountTabs = document.querySelectorAll(".tab.account-tab");
const guestOnlyNodes = document.querySelectorAll(".guest-only");
// Открыто всякому, кто ведёт материал: свои каналы, свой бюджет. В отличие от
// `.admin-only`, которое про платформу, а не про редакцию.
const moderatorOnlyNodes = document.querySelectorAll(".moderator-only");
const authRegisterEmailField = document.getElementById("authRegisterEmailField");
const authRegisterEmail = document.getElementById("authRegisterEmail");
// The consent of the privacy policy, where an account is created
// (`registration-consent-v1`); the box carries the policy's edition.
const authConsentField = document.getElementById("authConsentField");
const authConsent = document.getElementById("authConsent");
const toggleRegisterBtn = document.getElementById("toggleRegisterBtn");
const accessRequestNote = document.getElementById("accessRequestNote");
const accessRequestBtn = document.getElementById("accessRequestBtn");
const accessRequestHint = document.getElementById("accessRequestHint");

// Backend action names map to hyphenated endpoint paths.
const actionPaths = {
  regenerate_image: "regenerate-image",
  regenerate_translation: "regenerate-translation",
};

// Mirrors MAX_MANUAL_REVIEW_ROUNDS in app/service.py. The server stays the
// authority; this only keeps the moderator from spending a request on a value
// it will refuse.
const MAX_REVIEW_ROUNDS = 5;

let isModeratorAuthorized = false;
// Administrators additionally manage access, so a few controls are theirs
// alone. The server enforces this; the flag only decides what to draw.
let isAdmin = false;
let securityAccountData = null;
let securitySessionList = [];
let securityEventList = [];
let securityEventTotal = 0;
let securityEventsLimit = 25;
// Outstanding verification codes. Only the challenge id is kept -- the code
// itself is typed by the reader and never stored.
let emailChallenge = null;
let credentialsChallenge = null;
let pendingLoginChallenge = null;
let yandexUnlinkArmed = false;
let adminAccountList = [];
// Filled from `GET /api/admin/accounts`. The server is the authority on which
// roles it will accept, and hard-coding the list here is what let the console
// keep offering `admin` long after the service stopped granting it.
let adminAccountRoles = [];
let adminSessionList = [];
let adminSessionTotal = 0;
let adminSessionsLimit = 25;
// Set from `?invite=` in the address bar; it turns the sign-in dialog into
// the invitation step.
let pendingInvite = null;
// Вошёл ли кто-нибудь вообще. Отличается от `isModeratorAuthorized`: гость
// с учётной записью вошёл, но редакционных прав у него нет.
let hasAccount = false;
let registerMode = false;
let pendingRegistration = null;
// Password recovery (`moderator-password-recovery-v1`): whether the service
// has it switched on (`GET /api/auth/session`), whether the dialog is on the
// request step, the link being redeemed (`{challengeId, token}`, memory
// only), and the minute before another link may be asked for.
let passwordResetAvailable = false;
let forgotMode = false;
let pendingReset = null;
let forgotCooldownUntil = 0;
let forgotCooldownTimer = null;

// The service stores timestamps as naive UTC, so a bare `new Date(value)`
// would read them as local time and mis-date the journal by the reader's
// offset -- which matters more here than anywhere else in the console.
function formatUtcStamp(value) {
  if (!value) return t("security.unknown");
  const text = String(value);
  const normalized = /(Z|[+-]\d{2}:?\d{2})$/.test(text) ? text : `${text}Z`;
  const parsed = new Date(normalized);
  if (Number.isNaN(parsed.getTime())) return text;
  return parsed.toLocaleString(dateLocale());
}

// The mirror of `formatUtcStamp`. Sessions and the journal are printed in the
// reader's own zone, so a period filter has to be read in that zone too, and
// converted here rather than on the server. This is deliberately unlike
// `submitSchedule`, where the value is service local time by contract.
function localInputToUtcIso(value) {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toISOString().slice(0, 19);
}

function readerTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch (_) {
    return "UTC";
  }
}
let pendingDrafts = [];
let selectedDraftId = null;
// The desk pages by calendar day. `deskDateIndex` is the day list the sidebar
// draws, `deskSelectedDate` the single day currently loaded into the queue, and
// `deskToday` the service's own today -- never the browser's, which may sit in
// another timezone than the one the material is filed under.
let deskDateIndex = [];
let deskSelectedDate = null;
let deskToday = null;
let deskTimezone = "";
// Set when the selected day could not be read, so an unreadable day is never
// drawn as an empty one.
let deskDayError = "";
// The owner's day of the search by the topic's description, for a day of the
// queue without a draft (steps DS-3.6b, DS-3.7): `loadDeskLiveDay`.
let deskLiveDay = null;
let lastDaySummary = null;
let actionInFlight = false;
let generationInFlight = false;
let currentWeekKey = null;
let previousWeekKey = null;
let nextWeekKey = null;
let digestWeeks = [];
// The week of the digest on screen: what the digest routes, the job tracker
// and the progress speak. Which digest it is -- two owners can both have one
// for a week under «Все владельцы (обзор)» -- is `selectedDigestId`, its
// `digest_id` (`digestEntityKey`).
let selectedDigestKey = null;
let selectedDigestId = null;
let digestActionInFlight = false;
let draftEditor = null;
let digestEditor = null;
let providerSettings = null;
let publishTimeSettings = null;
let publishTimeSaveInFlight = false;
let languageQuota = null;
let quotaSaveInFlight = false;
let bodyLength = null;
let bodyLengthSaveInFlight = false;

// Mirrors MIN_RU_PERCENT / MAX_RU_PERCENT in app/dedup.py, which in turn mirror the
// `.env` bounds: a post here is bilingual by definition, so neither language can be
// switched off. The server stays the authority; this only spares a refused request.
const MIN_RU_PERCENT = 1;
const MAX_RU_PERCENT = 99;
// Mirrors MIN_BODY_CHARS_FLOOR / MAX_BODY_CHARS_CEILING / MIN_BODY_LENGTH_GAP in
// app/body_length.py: the article length an owner may choose. The server stays
// the authority; this only spares a refused request.
const BODY_LENGTH_FLOOR = 600;
const BODY_LENGTH_CEILING = 5000;
const BODY_LENGTH_GAP = 300;
let providerSaveInFlight = false;
// Working copy of the topic plan the moderator is editing, and the provenance
// of the revision it was loaded from. The copy is mutated in place by the row
// inputs, so a keystroke never costs a re-render of the field being typed in.
let topicPlanDraft = null;
let topicPlanMeta = null;
let topicsSaveInFlight = false;
// Set while the moderator is typing a moment, so a background refresh of the queue
// does not overwrite a half-entered value in the datetime input.
let scheduleInputDirty = false;
let lastWeekData = null;

function setPostFallback() {
  currentWeekKey = null;
  previousWeekKey = null;
  nextWeekKey = null;
  previousWeekBtn.disabled = true;
  nextWeekBtn.disabled = true;
  previousWeekBtn.setAttribute("aria-disabled", "true");
  nextWeekBtn.setAttribute("aria-disabled", "true");
  document.getElementById("weekTitle").textContent = t("week.archive");
  document.getElementById("weekMeta").textContent = t("week.unavailable");
  archiveList.replaceChildren();
  const notice = document.createElement("div");
  notice.className = "notice";
  notice.textContent = t("week.loadFailed");
  archiveList.appendChild(notice);
}

// What a failed request throws. `message` is still the service's `detail`,
// so every caller that shows `error.message` reads as before; `status` is
// what they lost until now -- a 401 of a dead session, a 409 of a state
// conflict and a 502 of a proxy all arrived as the same string. `fields`
// names the fields a validation refusal (a list in `detail`) is about, so a
// form can put the refusal under the right input (`setFieldError` below).
class ApiError extends Error {
  constructor(status, detail, payload) {
    const code = payload && typeof payload.code === "string" ? payload.code : "";
    super(errorMessageFor(code, detail));
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
    this.payload = payload || {};
    this.fields = validationFields(detail);
  }
}

// The service names a refusal twice: `detail`, English and specific, and
// `code`, stable. What the moderator reads is the dictionary's line for the
// code; a code the dictionary does not know (or no code at all: the auth
// routes, a proxy) reads as the detail, exactly as before. Anything that
// *decides* on an error branches on `code`, never on the text. A validation
// refusal has no code and a list for a detail -- `Error(list)` read
// "[object Object]" -- so it reads as the fields it names.
function errorMessageFor(code, detail) {
  if (Array.isArray(detail)) return validationMessage(detail);
  if (!code || typeof I18N === "undefined") return detail;
  const key = "error." + code;
  if (I18N.ru[key] === undefined) return detail;
  return t(key, { detail: detail });
}

// The service has forgotten the session: revoked in another tab, timed
// out, the cookie gone. Reset once, say it once, offer the door -- several
// loaders fire together after a tab switch, and the first 401 clears
// `hasAccount`, so the ones behind it stay quiet.
function onSessionExpired() {
  hasAccount = false;
  isModeratorAuthorized = false;
  isAdmin = false;
  refreshAuthUi();
  showToast(t("auth.sessionExpired"), "error");
  openAuthDialog();
}

// A panel that fails to load must not look like a panel with nothing in it.
// Eight loaders used to swallow the exception into their empty state, so a
// service outage, a dead session and an empty archive drew the same screen.
// Several panels load at once after a tab switch or a sign-in, so the toast
// is one per burst; a dead session has already been announced by `apiFetch`.
let loadFailureAnnouncedAt = 0;

function reportLoadFailure(error) {
  if (error && error.status === 401) return;
  // «Все владельцы (обзор)» names nobody, and a card of one owner refuses it
  // by design; «Обновите страницу» would not cure that. Checked before the
  // burst window, so the refusal cannot swallow a real failure behind it.
  if (error && error.code === "owner_required") return;
  const now = Date.now();
  if (now - loadFailureAnnouncedAt < 1000) return;
  loadFailureAnnouncedAt = now;
  // The dictionary line puts its own period after the detail.
  const detail = (error && error.message ? error.message : String(error)).replace(/[.\s]+$/, "");
  showToast(t("common.loadFailed", { detail }), "error");
}

async function apiFetch(url, options = {}) {
  let response;
  // Whose material this request is about (`owner scope` below). Added here so
  // no call site can forget it.
  url = withOwnerScope(url);
  try {
    response = await fetch(`${apiBaseUrl}${url}`, {
      credentials: "include",
      ...options,
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (error) {
    // `TypeError: Failed to fetch`: the network, CORS, a refused
    // connection. The browser's English sentence names neither the route
    // nor the cause, and it used to land in a Russian toast as is.
    throw new ApiError(0, t("common.networkFailed"), { cause: String((error && error.message) || error) });
  }
  const text = await response.text();
  let payload = {};
  try {
    payload = text ? JSON.parse(text) : {};
  } catch (_) {
    payload = { raw: text };
  }
  if (!response.ok) {
    // The sign-in routes answer 401 for a wrong password or code; the
    // form shows that itself. Anywhere else a 401 means the session is gone.
    if (response.status === 401 && hasAccount && !url.startsWith("/api/auth/")) {
      onSessionExpired();
    }
    throw new ApiError(response.status, payload.detail || payload.raw || `HTTP ${response.status}`, payload);
  }
  return payload;
}

// --- form fields: limits, parsing, errors ---
//
// What every form of the console shares (`form-input-contracts-v1`): the
// service's field limits, one reading of a typed number, and one way to say
// "this field was refused" under the field itself. The forms of the other
// steps (the monthly limit, the invite, the topics, the passwords, the channel
// showcase) use these; nothing here touches the page until a helper is called.

// The service's bounds, kept once for the whole console. Each entry is pinned
// to its server constant by `tests/test_form_limits.py`; a form reads its
// `maxlength` from here instead of carrying its own copy.
const FIELD_LIMITS = Object.freeze({
  login: 64,
  loginMin: 3,
  email: 320,
  password: 256,
  // The shortest password a person may choose (`MIN_PASSWORD_LENGTH`); the
  // password rule and the generator read it (`PASSWORD_POLICY`).
  passwordMin: 12,
  signInPassword: 1024,
  topicLabel: 80,
  topicKeyword: 60,
  topicSlug: 40,
  // The monthly limit and the USD -> RUB rate (`app/budget.py`).
  budgetMaxRub: 10000000,
  budgetFraction: 2,
  fxMin: 1,
  fxMax: 1000,
  fxFraction: 4,
  // A channel's settings and secrets (`app/api/surfaces.py`).
  surfaceConfig: 2048,
  surfaceSecret: 4096,
  // A manual price: six decimals (a micro-unit), at most a million units
  // (`app/usage_rate_sync.py`).
  priceFraction: 6,
  priceMax: 1000000,
  // How far ahead a publication can be scheduled, desk and channels alike
  // (`MAX_MANUAL_SCHEDULE_DAYS`).
  scheduleDays: 90,
  // The name in a channel showcase's address (`SLUG_MAX_CHARS`,
  // `app/channel_showcase.py`).
  channelShowcaseSlug: 40,
  // The brief of a topic (`app/discovery/brief.py`, `topic_brief_draft.v2`):
  // the description, the scope, a chip of the included and excluded aspects
  // and how many, a place and how many, an answer to a question; the comments
  // of a dispute and of the administrator's decision (`app/api/requests.py`).
  briefSourceMin: 2,
  briefSourceMax: 2000,
  briefScope: 200,
  briefAspect: 60,
  briefAspects: 15,
  briefPlace: 60,
  briefPlaces: 10,
  briefAnswer: 200,
  disputeComment: 500,
  reviewComment: 1000,
});

// `auth_accounts.LOGIN_PATTERN`. The service trims and lowercases a login
// before it matches, so the console does the same: "Editor.One" is a login the
// service accepts and stores as "editor.one", not a mistake to point at.
const CONSOLE_LOGIN_PATTERN = /^[a-z0-9._-]{3,64}$/;

function isConsoleLogin(value) {
  const text = value === null || value === undefined ? "" : String(value);
  return CONSOLE_LOGIN_PATTERN.test(text.trim().toLowerCase());
}

// `auth_accounts.EMAIL_PATTERN`: something, one @, and a domain with a dot.
const CONSOLE_EMAIL_PATTERN = /^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$/;

// A validation refusal is a list of `{loc, msg, type}`. `loc` starts with
// where the value came from and names the field next -- the reading of
// `fieldsFromDetail` in `landing.js`. A malformed body (`["body", 12]`) or a
// check of the whole body (`["body"]`) names no field.
const VALIDATION_SOURCES = ["body", "query", "path", "header", "cookie"];

function validationFields(detail) {
  const names = [];
  if (!Array.isArray(detail)) return names;
  detail.forEach((item) => {
    const loc = item && Array.isArray(item.loc) ? item.loc : [];
    const name = VALIDATION_SOURCES.includes(loc[0]) ? loc[1] : loc[0];
    if (typeof name === "string" && name && !names.includes(name)) names.push(name);
  });
  return names;
}

// `comment_text` and `monthly_budget_rub` are the API's words, not the
// reader's: a field is named only when the dictionary has a label for it, and
// a refusal that names none reads as the generic line.
function validationMessage(detail) {
  const labels = validationFields(detail)
    .filter((name) => typeof I18N !== "undefined" && I18N.ru["field." + name] !== undefined)
    .map((name) => t("field." + name));
  if (!labels.length) return t("error.validationGeneric");
  // "check the field: A" for one, "check the fields: A, B" for several.
  return t(labels.length > 1 ? "error.validationMany" : "error.validation", { fields: labels.join(", ") });
}

// A number as a person types it: grouping spaces (plain, no-break, thin --
// `\s` covers them), one currency sign before or after, a comma or a dot.
// Refused with a reason, never rounded. The value is a string, so a sum is
// never pushed through a double; `Number` only compares it with the bounds.
// Zeros at the end of a fraction are not precision -- the budget answers
// "1500.000000" -- so they are dropped before the count, as on the server.
function parseDecimalField(raw, { fraction = 2, min = null, max = null } = {}) {
  const text = String(raw === null || raw === undefined ? "" : raw)
    .replace(/\s+/g, "")
    .replace(/^[₽$]/, "")
    .replace(/[₽$]$/, "");
  if (!text) return { ok: false, error: "empty" };
  const match = /^(-?)([0-9]+)(?:[.,]([0-9]+))?$/.exec(text);
  if (!match) return { ok: false, error: "number" };
  let decimals = match[3] || "";
  if (decimals.length > fraction) decimals = decimals.replace(/0+$/, "");
  if (decimals.length > fraction) return { ok: false, error: "decimals" };
  const whole = match[2].replace(/^0+(?=[0-9])/, "");
  const value = `${match[1]}${decimals ? `${whole}.${decimals}` : whole}`;
  // A minus in a field that starts at zero is out of range, "-0" included:
  // the service refuses it as negative rather than reading it as zero.
  if (match[1] && min !== null && min >= 0) return { ok: false, error: "range" };
  const amount = Number(value);
  if ((min !== null && amount < min) || (max !== null && amount > max)) {
    return { ok: false, error: "range" };
  }
  return { ok: true, value };
}

// A whole number: digits only, so "2.5" and "1e1" are refused instead of
// being cut to 2 and 1 the way `parseInt` did.
function parseIntegerField(raw, { min = null, max = null } = {}) {
  const text = String(raw === null || raw === undefined ? "" : raw).trim();
  if (!text) return { ok: false, error: "empty" };
  if (!/^[0-9]+$/.test(text)) return { ok: false, error: "integer" };
  const value = Number(text);
  if ((min !== null && value < min) || (max !== null && value > max)) {
    return { ok: false, error: "range" };
  }
  return { ok: true, value };
}

// "300.505000" -> { whole: "300", cents: "51" }: half up on the third
// decimal, carried into the whole part, all on the digit string.
function kopecksOf(fixed) {
  const text = fixed === null || fixed === undefined ? "" : String(fixed).trim();
  const match = /^(-?)([0-9]+)(?:\.([0-9]+))?$/.exec(text);
  if (!match) return null;
  const decimals = match[3] || "";
  let digits = match[2] + decimals.padEnd(2, "0").slice(0, 2);
  if (decimals.length > 2 && decimals[2] >= "5") {
    const chars = digits.split("");
    let index = chars.length - 1;
    while (index >= 0 && chars[index] === "9") {
      chars[index] = "0";
      index -= 1;
    }
    if (index < 0) chars.unshift("1");
    else chars[index] = String(Number(chars[index]) + 1);
    digits = chars.join("");
  }
  const whole = digits.slice(0, -2).replace(/^0+(?=[0-9])/, "");
  const cents = digits.slice(-2);
  const sign = match[1] && /[1-9]/.test(whole + cents) ? "-" : "";
  return { sign, whole, cents };
}

function decimalSeparator(locale) {
  try {
    const part = new Intl.NumberFormat(locale).formatToParts(1.1).find((item) => item.type === "decimal");
    return part ? part.value : ".";
  } catch (_) {
    return ".";
  }
}

// A sum the API gives as fixed point, put back into a field to the kopeck in
// the reader's notation: "300.505000" -> "300,51". Nothing is grouped, so the
// value reads back through `parseDecimalField` in either language.
function moneyInputValue(fixed, locale) {
  const kopecks = kopecksOf(fixed);
  if (!kopecks) return "";
  const separator = decimalSeparator(locale || dateLocale());
  return `${kopecks.sign}${kopecks.whole}${separator}${kopecks.cents}`;
}

// The example a "not a number" refusal gives, in the reader's notation
// ("1500.50" -> "1500,50" in Russian). Each field names its own, inside its
// own bounds: the limit's 1500,50 under the USD->RUB rate was refused again.
function decimalExample(fixed) {
  return String(fixed).replace(".", decimalSeparator(dateLocale()));
}

// A bound a refusal names, grouped as the reader writes a number
// ("10 000 000" in Russian, "10,000,000" in English).
function fieldBound(value) {
  try {
    return new Intl.NumberFormat(dateLocale()).format(value);
  } catch (_) {
    return String(value);
  }
}

// The wall clock of a time zone as a `datetime-local` value
// ("2026-09-27T15:04"). A picker's `min` and `max` are wall-clock text, and
// the service's windows run on the material's clock, not the browser's. A zone
// the browser does not know falls back to the browser's own.
function wallClockIn(timeZone, date) {
  const options = {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  };
  let parts;
  try {
    parts = new Intl.DateTimeFormat("en-CA", { ...options, timeZone: timeZone || undefined }).formatToParts(date);
  } catch (_) {
    parts = new Intl.DateTimeFormat("en-CA", options).formatToParts(date);
  }
  const get = (type) => (parts.find((part) => part.type === type) || {}).value || "00";
  const hour = get("hour") === "24" ? "00" : get("hour");
  return `${get("year")}-${get("month")}-${get("day")}T${hour}:${get("minute")}`;
}

// The sentence for a `parse*Field` refusal: `form.error.<error>`.
function fieldProblem(error, params) {
  return t("form.error." + error, params);
}

// The refusal of one field, under that field: a `.md-field__support` line
// after the input inside its wrapper, `aria-invalid`, and the line's id added
// to `aria-describedby` next to the hint already there -- never replacing it.
// A wrapper that is a `<label>` gets the line after it: inside, the line would
// become part of the field's name. After a label that is itself a grid cell
// the line became the next cell, beside the field (the rate price), so
// a refusable field sits in a `<div>` container with `<label for>` and the
// line goes inside it; the label branch is only a fallback. Visibility is the
// `.hidden` class, not the attribute: the stylesheet has no global rule for
// `[hidden]`, and an author `display` beats it. The field takes the focus
// unless told not to, so a refusal that arrives after an await is read out,
// not only drawn.
const FIELD_ERROR_WRAPPERS =
  ".auth-field, .publish-time-unit, .publish-time-field, .review-field, .usage-chart-field, label";
let fieldErrorSerial = 0;

function fieldDescribedBy(input) {
  return String(input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
}

function fieldErrorNode(input) {
  if (!input.id) {
    do {
      fieldErrorSerial += 1;
    } while (document.getElementById(`field-${fieldErrorSerial}`));
    input.id = `field-${fieldErrorSerial}`;
  }
  const id = `${input.id}Error`;
  let node = document.getElementById(id);
  if (node) return node;
  node = document.createElement("p");
  node.className = "md-field__support field-error hidden";
  node.id = id;
  const wrapper = input.closest(FIELD_ERROR_WRAPPERS);
  if (!wrapper) input.after(node);
  else if (wrapper.tagName === "LABEL") wrapper.after(node);
  else wrapper.appendChild(node);
  return node;
}

function setFieldError(input, message, { focus = true } = {}) {
  if (!input) return null;
  const node = fieldErrorNode(input);
  node.textContent = message;
  node.classList.remove("hidden");
  input.setAttribute("aria-invalid", "true");
  const tokens = fieldDescribedBy(input);
  if (!tokens.includes(node.id)) tokens.push(node.id);
  input.setAttribute("aria-describedby", tokens.join(" "));
  if (focus && typeof input.focus === "function") input.focus();
  return node;
}

function clearFieldError(input) {
  if (!input) return;
  input.removeAttribute("aria-invalid");
  if (!input.id) return;
  const id = `${input.id}Error`;
  const tokens = fieldDescribedBy(input).filter((token) => token !== id);
  if (tokens.length) input.setAttribute("aria-describedby", tokens.join(" "));
  else input.removeAttribute("aria-describedby");
  const node = document.getElementById(id);
  if (node) {
    node.classList.add("hidden");
    node.textContent = "";
  }
}

function clearFieldErrors(root) {
  if (!root) return;
  root.querySelectorAll('[aria-invalid="true"]').forEach((input) => clearFieldError(input));
}

// A field whose refusal is said by a status line it is already described by
// (`aria-describedby`: the review cycles, the language quota, a tuning
// parameter's range). Only the field's own state changes; a second line under
// it would say the same thing twice.
function markFieldInvalid(input, invalid) {
  if (!input) return;
  if (invalid) input.setAttribute("aria-invalid", "true");
  else input.removeAttribute("aria-invalid");
}

function formatDate(value) {
  if (!value) return "n/a";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(dateLocale());
}

// A desk day label. The stored value is a bare `YYYY-MM-DD`, so it is read at
// noon UTC: any timezone the reader sits in still lands on the same calendar day.
function formatDeskDay(dateValue) {
  const text = String(dateValue || "");
  if (!text) return t("desk.draftNone");
  const parsed = new Date(`${text}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return text;
  return new Intl.DateTimeFormat(dateLocale(), {
    weekday: "short",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(parsed);
}

function formatWeekRange(startValue, endValue) {
  const start = new Date(`${startValue}T12:00:00Z`);
  const end = new Date(`${endValue}T12:00:00Z`);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return `${startValue} — ${endValue}`;
  }
  const dayMonth = new Intl.DateTimeFormat(dateLocale(), {
    day: "numeric",
    month: "long",
    timeZone: "Europe/Moscow",
  });
  const year = new Intl.DateTimeFormat(dateLocale(), {
    year: "numeric",
    timeZone: "Europe/Moscow",
  }).format(end);
  return `${dayMonth.format(start)} — ${dayMonth.format(end)} ${year}`;
}

// Subtitle fragment naming the week a digest covers. The API sends the
// window with the digest; a card from an older payload simply omits it
// rather than guessing the dates.
function digestWeekLabel(item) {
  const start = item && item.window_start;
  const end = item && item.window_end;
  if (!start || !end) return "";
  return ` · ${t("digest.weekSubtitle", { range: formatWeekRange(start, end) })}`;
}

function formatPublishStamp(value) {
  if (!value) return "n/a";
  // published_at is UTC-naive ISO from the API; interpret as UTC and render in Europe/Moscow.
  const raw = String(value).trim();
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw);
  const date = new Date(hasZone ? raw : `${raw.replace(/ /, "T")}Z`);
  if (Number.isNaN(date.getTime())) return String(value);
  const parts = new Intl.DateTimeFormat(dateLocale(), {
    timeZone: "Europe/Moscow",
    hour: "2-digit",
    minute: "2-digit",
    day: "numeric",
    month: "long",
    year: "numeric",
    hour12: false,
  }).formatToParts(date);
  const get = (type) => parts.find((part) => part.type === type)?.value || "";
  return `${get("hour")}:${get("minute")} · ${get("day")} ${get("month")} ${get("year")}`;
}

// --- Material widgets ------------------------------------------------------
//
// Expansion panels, overflow menus, tooltips and the snackbar: the four
// pieces that let the console fold twenty-odd sections into a screen. The
// markup opts in by class (`docs/design/material-guide.ru.md` §7); the
// script adds what CSS cannot -- memory, keyboard, timing.

const EXPANSION_STORAGE_PREFIX = "md-expansion:";

// A panel remembers whether the moderator left it open. Storage may be
// absent (private window, blocked site data); then the markup's default
// stands, and nothing else changes.
function readExpansionState(id) {
  try {
    return window.localStorage.getItem(EXPANSION_STORAGE_PREFIX + id);
  } catch (_) {
    return null;
  }
}

function writeExpansionState(id, open) {
  try {
    window.localStorage.setItem(EXPANSION_STORAGE_PREFIX + id, open ? "1" : "0");
  } catch (_) {
    // nothing to do: the panel simply does not remember
  }
}

function setupExpansions() {
  document.querySelectorAll("details.md-expansion[id]").forEach((panel) => {
    const remembered = readExpansionState(panel.id);
    if (remembered !== null) panel.open = remembered === "1";
    panel.addEventListener("toggle", () => writeExpansionState(panel.id, panel.open));
  });
}

// The line in a panel's header that says its state while it is closed:
// "25.09 10:00", "MAX: scheduled", "4 events". `tone` colours it.
function setExpansionState(id, text, tone) {
  const node = document.getElementById(id);
  if (!node) return;
  // Written only on change: the observer that calls the refresh watches
  // these nodes too, and rewriting an unchanged text is still a mutation
  // -- a refresh on every frame otherwise.
  const next = text || "";
  if (node.textContent !== next) node.textContent = next;
  node.classList.toggle("is-attention", tone === "attention");
  node.classList.toggle("is-error", tone === "error");
}

// A panel with work in it, an error, or unsaved edits opens itself: what
// the moderator must see is never behind a click.
function openExpansion(id) {
  const panel = document.getElementById(id);
  if (panel && !panel.open) panel.open = true;
}

// Overflow menu: the button toggles it, a click outside or `Esc` closes
// it, arrows move between items, and choosing an item closes it.
function setupMenu(buttonId, menuId) {
  const button = document.getElementById(buttonId);
  const menu = document.getElementById(menuId);
  if (!button || !menu) return;
  const items = () => Array.from(menu.querySelectorAll('[role="menuitem"]')).filter((item) => !item.disabled && !item.hidden);
  function close() {
    if (menu.hidden) return;
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
  }
  function open() {
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    // Opened low on the screen -- a phone, the decision buttons under the
    // text -- the menu drops upwards when that side has more room, instead
    // of below the fold where the first item's focus would scroll the page.
    menu.classList.remove("is-above");
    const anchor = button.getBoundingClientRect();
    const roomBelow = window.innerHeight - anchor.bottom - FLOATING_GAP;
    const roomAbove = anchor.top - FLOATING_GAP;
    menu.classList.toggle("is-above", menu.offsetHeight > roomBelow && roomAbove > roomBelow);
    const first = items()[0];
    if (first) first.focus();
  }
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (menu.hidden) open();
    else close();
  });
  menu.addEventListener("click", (event) => {
    if (event.target.closest('[role="menuitem"]')) close();
  });
  menu.addEventListener("keydown", (event) => {
    const list = items();
    const index = list.indexOf(document.activeElement);
    if (event.key === "Escape") {
      close();
      button.focus();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      (list[index + 1] || list[0])?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      (list[index - 1] || list[list.length - 1])?.focus();
    } else if (event.key === "Home") {
      list[0]?.focus();
    } else if (event.key === "End") {
      list[list.length - 1]?.focus();
    }
  });
  document.addEventListener("click", (event) => {
    if (!menu.hidden && !menu.contains(event.target) && event.target !== button) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });
}

// Where a floating box opens next to its anchor. Pure -- rectangles in, a
// position out -- so the rule runs under node (`tests/test_floating_ui.py`).
// The info icons sit at the end of section headers, and what they explain
// is the section below: above the icon comes first, so the explanation
// does not cover the controls it is about. Among the placements that stay
// inside the viewport and off the anchor, the one hiding the fewest
// controls wins -- each control counts by the share of it covered, so a
// hidden button weighs one whatever its size; a tie keeps the order below.
const FLOATING_GAP = 8;
const FLOATING_MARGIN = 16;
const FLOATING_PLACEMENTS = ["above-end", "below-end", "start", "above-start", "below-start", "end"];

function floatingRect(placement, anchor, size, viewport) {
  const clampX = (x) => Math.max(FLOATING_MARGIN, Math.min(x, viewport.width - FLOATING_MARGIN - size.width));
  const clampY = (y) => Math.max(FLOATING_MARGIN, Math.min(y, viewport.height - FLOATING_MARGIN - size.height));
  const above = anchor.top - FLOATING_GAP - size.height;
  const below = anchor.bottom + FLOATING_GAP;
  const [left, top] = {
    "above-end": [clampX(anchor.right - size.width), above],
    "below-end": [clampX(anchor.right - size.width), below],
    "above-start": [clampX(anchor.left), above],
    "below-start": [clampX(anchor.left), below],
    start: [anchor.left - FLOATING_GAP - size.width, clampY(anchor.top)],
    end: [anchor.right + FLOATING_GAP, clampY(anchor.top)],
  }[placement];
  return { left, top, right: left + size.width, bottom: top + size.height };
}

function overlapArea(a, b) {
  const width = Math.min(a.right, b.right) - Math.max(a.left, b.left);
  const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
  return width > 0 && height > 0 ? width * height : 0;
}

function floatingFits(rect, anchor, viewport) {
  return rect.left >= FLOATING_MARGIN
    && rect.top >= FLOATING_MARGIN
    && rect.right <= viewport.width - FLOATING_MARGIN
    && rect.bottom <= viewport.height - FLOATING_MARGIN
    && overlapArea(rect, anchor) === 0;
}

// `keep` is the placement already on screen: while the page scrolls under
// an open tooltip it follows its anchor on the same side instead of
// jumping between above and below. `obstacles` is a list of rectangles or
// a function returning one, asked only when the kept side no longer fits.
function chooseFloatingPlacement(anchor, size, viewport, obstacles, keep = "") {
  if (keep && FLOATING_PLACEMENTS.includes(keep)) {
    const kept = floatingRect(keep, anchor, size, viewport);
    if (floatingFits(kept, anchor, viewport)) return { placement: keep, left: kept.left, top: kept.top };
  }
  const boxes = typeof obstacles === "function" ? obstacles() : obstacles;
  let best = null;
  FLOATING_PLACEMENTS.forEach((placement) => {
    const rect = floatingRect(placement, anchor, size, viewport);
    if (!floatingFits(rect, anchor, viewport)) return;
    const cost = boxes.reduce((sum, box) => {
      const area = (box.right - box.left) * (box.bottom - box.top);
      return area > 0 ? sum + overlapArea(rect, box) / area : sum;
    }, 0);
    if (!best || cost < best.cost - 1e-6) best = { placement, rect, cost };
  });
  if (best) return { placement: best.placement, left: best.rect.left, top: best.rect.top };
  // Nothing fits -- a phone on its side, a long text: the roomier of above
  // and below, held inside the viewport; the box scrolls (`max-height`).
  const roomAbove = anchor.top - FLOATING_GAP - FLOATING_MARGIN;
  const roomBelow = viewport.height - FLOATING_MARGIN - anchor.bottom - FLOATING_GAP;
  const placement = roomAbove > roomBelow ? "above-end" : "below-end";
  const rect = floatingRect(placement, anchor, size, viewport);
  const top = Math.max(FLOATING_MARGIN, Math.min(rect.top, viewport.height - FLOATING_MARGIN - size.height));
  return { placement, left: rect.left, top };
}

const FLOATING_OBSTACLES = 'button, a[href], input:not([type="hidden"]), select, textarea, summary, [role="tab"], [role="option"], [role="menuitem"]';

// The controls on screen a floating box could hide: visible, inside the
// viewport, and neither the anchor nor anything around it.
function floatingObstacles(anchor, viewport) {
  const boxes = [];
  document.querySelectorAll(FLOATING_OBSTACLES).forEach((node) => {
    if (node.contains(anchor) || anchor.contains(node)) return;
    const rect = node.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    if (rect.bottom <= 0 || rect.top >= viewport.height || rect.right <= 0 || rect.left >= viewport.width) return;
    if (typeof node.checkVisibility === "function" && !node.checkVisibility({ visibilityProperty: true })) return;
    boxes.push(rect);
  });
  return boxes;
}

function placeTooltip(trigger, tip, keep = "") {
  const viewport = { width: document.documentElement.clientWidth, height: window.innerHeight };
  const anchor = trigger.getBoundingClientRect();
  const size = { width: tip.offsetWidth, height: tip.offsetHeight };
  const spot = chooseFloatingPlacement(anchor, size, viewport, () => floatingObstacles(trigger, viewport), keep);
  tip.style.left = `${Math.round(spot.left)}px`;
  tip.style.top = `${Math.round(spot.top)}px`;
  tip.dataset.placement = spot.placement;
}

// Rich tooltips (guide §7.12). A mouse over the icon or keyboard focus on
// it opens the tooltip, and the pointer may move onto the text (WCAG
// 1.4.13). A click or a tap pins it; a second one, a press anywhere else, a
// press on the text, `Esc`, or focus leaving the icon closes it. One is
// open at a time.
//
// Every tooltip moves to <body> once. Inside a section header it was
// painted under the next section (the header isolates its stacking), a
// tap on the text toggled the section, and a card could clip it.
const TOOLTIP_SHOW_DELAY = 120;
const TOOLTIP_HIDE_DELAY = 160;

function setupTooltips() {
  let open = null; // { trigger, tip, pinned }
  let showTimer = 0;
  let hideTimer = 0;
  let frame = 0;
  // `Esc` closes a tooltip the pointer or focus still rests on; it stays
  // closed until the pointer leaves the icon or focus moves on.
  let silenced = null;

  function cancelTimers() {
    window.clearTimeout(showTimer);
    window.clearTimeout(hideTimer);
  }
  function close() {
    cancelTimers();
    if (!open) return;
    open.tip.classList.remove("is-open");
    open = null;
  }
  function show(trigger, tip, pinned) {
    cancelTimers();
    if (open && open.tip !== tip) close();
    if (open) {
      open.pinned = open.pinned || pinned;
      return;
    }
    open = { trigger, tip, pinned };
    tip.classList.add("is-open");
    placeTooltip(trigger, tip);
  }
  function hideSoon() {
    window.clearTimeout(showTimer);
    if (!open || open.pinned) return;
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(close, TOOLTIP_HIDE_DELAY);
  }
  function follow() {
    frame = 0;
    if (!open) return;
    const anchor = open.trigger.getBoundingClientRect();
    // The icon scrolled away -- out of the window, or out of the sidebar,
    // which scrolls on its own on a wide screen -- or its tab was left:
    // nothing to point at.
    const hit = anchor.width
      ? document.elementFromPoint(anchor.left + anchor.width / 2, anchor.top + anchor.height / 2)
      : null;
    if (!hit || !(open.trigger.contains(hit) || open.tip.contains(hit))) {
      close();
      return;
    }
    placeTooltip(open.trigger, open.tip, open.tip.dataset.placement || "");
  }
  function followSoon() {
    if (open && !frame) frame = window.requestAnimationFrame(follow);
  }

  document.querySelectorAll(".md-tooltip-trigger").forEach((trigger) => {
    const tip = document.getElementById(trigger.getAttribute("aria-describedby") || "");
    if (!tip) return;
    document.body.append(tip);
    trigger.addEventListener("pointerenter", (event) => {
      if (event.pointerType !== "mouse" || silenced === trigger) return;
      window.clearTimeout(hideTimer);
      if (open && open.tip === tip) return;
      window.clearTimeout(showTimer);
      showTimer = window.setTimeout(() => show(trigger, tip, false), TOOLTIP_SHOW_DELAY);
    });
    trigger.addEventListener("pointerleave", (event) => {
      if (event.pointerType !== "mouse") return;
      if (silenced === trigger) silenced = null;
      if (open && open.tip === tip) hideSoon();
      else window.clearTimeout(showTimer);
    });
    tip.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse" && open && open.tip === tip) window.clearTimeout(hideTimer);
    });
    tip.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse" && open && open.tip === tip) hideSoon();
    });
    // Keyboard focus shows it; the focus a mouse click leaves on the icon
    // does not -- that is what kept it open over the next control.
    trigger.addEventListener("focus", () => {
      let keyboard = true;
      try {
        keyboard = trigger.matches(":focus-visible");
      } catch (_) {
        // an engine without :focus-visible: treat every focus as keyboard focus
      }
      if (keyboard && silenced !== trigger) show(trigger, tip, false);
    });
    trigger.addEventListener("blur", () => {
      if (silenced === trigger) silenced = null;
      if (open && open.tip === tip) close();
    });
    trigger.addEventListener("click", (event) => {
      // The icon may sit inside a <summary>: the click must not fold it.
      event.preventDefault();
      silenced = null;
      if (open && open.tip === tip && open.pinned) close();
      else show(trigger, tip, true);
    });
    // A press on the text dismisses it; nothing under it is activated.
    tip.addEventListener("click", (event) => {
      event.preventDefault();
      close();
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !open) return;
    silenced = open.trigger;
    close();
  });
  document.addEventListener("pointerdown", (event) => {
    if (!open) return;
    if (open.trigger.contains(event.target) || open.tip.contains(event.target)) return;
    close();
  }, true);
  window.addEventListener("scroll", followSoon, { capture: true, passive: true });
  window.addEventListener("resize", followSoon, { passive: true });
}

// The state lines of the desk's panels, read from what the panels show.
// One reader instead of a call in every renderer: the panels' contents are
// drawn by a dozen functions, and the line is a summary of the drawing.
function refreshExpansionStates() {
  function count(selector) {
    return document.querySelectorAll(selector).length;
  }
  function textOf(id) {
    const node = document.getElementById(id);
    return node ? node.textContent.trim() : "";
  }
  function historyState(id) {
    const text = textOf(id);
    if (!text || text === t("common.historyEmpty")) return "";
    if (text === t("common.historyNone")) return t("panel.historyNone");
    return t("panel.historyCount", { count: text.split("\n").filter(Boolean).length });
  }
  function promptsState(id) {
    const node = document.getElementById(id);
    if (!node) return "";
    const entries = node.querySelectorAll("details, .prompt-log, .prompt-entry").length;
    return entries ? t("panel.prompts", { count: entries }) : "";
  }
  function editorialState(id) {
    const node = document.getElementById(id);
    if (!node) return "";
    const first = node.querySelector(".review-verdict, .review-summary, .notice, p, div");
    const text = first ? first.textContent.trim() : "";
    return text.length > 90 ? text.slice(0, 87) + "…" : text;
  }
  function editState(saveBtnId, galleryId) {
    const save = document.getElementById(saveBtnId);
    if (save && !save.disabled) return [t("panel.editDirty"), "attention"];
    const covers = count("#" + galleryId + " img, #" + galleryId + " .cover-history-item");
    return [covers ? t("panel.covers", { count: covers }) : "", ""];
  }
  const sources = count("#draftSources a");
  // The sources of a draft of the search say how many are marked (step DS-4.2).
  const draftSourcesNode = document.getElementById("draftSources");
  const marked = draftSourcesNode ? Number(draftSourcesNode.getAttribute("data-marked") || 0) : 0;
  setExpansionState(
    "deskSourcesState",
    sources ? t(marked ? "panel.sourcesMarked" : "panel.sources", { count: sources, marked }) : "",
  );
  const digestSources = count("#digestSources a");
  setExpansionState("digestSourcesState", digestSources ? t("panel.sources", { count: digestSources }) : "");
  setExpansionState("deskHistoryState", historyState("historyBox"));
  setExpansionState("digestHistoryState", historyState("digestHistoryBox"));
  setExpansionState("deskPromptsState", promptsState("promptLogsBox"));
  setExpansionState("digestPromptsState", promptsState("digestPromptLogs"));
  setExpansionState("opsPromptsState", promptsState("pipelinePromptLogs"));
  setExpansionState("deskEditorialState", editorialState("editorialReviewBox"));
  setExpansionState("digestEditorialState", editorialState("digestEditorialReview"));
  const scheduleArmed = document.getElementById("scheduleStatus");
  setExpansionState(
    "deskScheduleState",
    scheduleArmed && scheduleArmed.classList.contains("is-armed")
      ? t("panel.scheduleArmed", { moment: formatScheduledMoment(scheduleAtInput.value) })
      : t("panel.scheduleCalendar"),
  );
  function reviewState(id) {
    const text = textOf(id);
    return text === t("reviewAgain.idle") ? "" : text;
  }
  setExpansionState("deskReviewState", reviewState("reviewAgainStatus"));
  setExpansionState("digestReviewState", reviewState("digestReviewAgainStatus"));
  function firstSentence(id) {
    const text = textOf(id);
    const stop = text.indexOf(". ");
    return stop > 0 ? text.slice(0, stop + 1) : text;
  }
  setExpansionState("opsPublishTimeState", firstSentence("publishTimeHint"));
  setExpansionState("opsQuotaState", firstSentence("quotaHint"));
  setExpansionState("opsSourceFeedsState", firstSentence("sourceFeedsHint"));
  setExpansionState(
    "opsBodyLengthState",
    bodyLength ? t("length.state", { min: bodyLength.min_chars, max: bodyLength.max_chars }) : "",
  );
  setExpansionState("usageChartState", textOf("usageChartSummary"));
  setExpansionState("usageRatesState", textOf("usageFreshness") || t("panel.ratesFresh"));
  setExpansionState("deskProvidersState", textOf("presetActive"));
  setExpansionState("deskEditState", ...editState("editSaveBtn", "coverHistory"));
  setExpansionState("digestEditState", ...editState("digestEditSaveBtn", "digestCoverHistory"));
  if (document.getElementById("editSaveBtn") && !document.getElementById("editSaveBtn").disabled) {
    openExpansion("deskEditPanel");
  }
  if (document.getElementById("digestEditSaveBtn") && !document.getElementById("digestEditSaveBtn").disabled) {
    openExpansion("digestEditPanel");
  }
  setExpansionState("securityEmailState", textOf("securityEmailHint"));
  setExpansionState("securityTwoFactorState", textOf("securityTwoFactorHint"));
  setExpansionState("securityYandexState", textOf("securityYandexHint"));
  setExpansionState("securityCredentialsState", textOf("securityCredentialsHint"));
  setExpansionState("securityEventsState", textOf("securityEventsHint"));
  setExpansionState("adminInviteState", textOf("adminInviteHint"));
  setExpansionState("opsSurfacesState", textOf("surfaceAdminHint"));
}

// The surface panels know their rows; their state line is one word per
// surface, and a failed or running row opens the panel.
function refreshSurfacePanelState(stateId, panelId, entries, fallbackText) {
  if (!entries || !entries.length) {
    setExpansionState(stateId, fallbackText || "");
    return;
  }
  const parts = entries.map((entry) => surfaceKindTitle(entry) + ": " + surfaceStateLabel(entry));
  const failed = entries.some((entry) => entry.state === "failed");
  setExpansionState(stateId, parts.join(" · "), failed ? "error" : "");
  if (failed) openExpansion(panelId);
}

// Redraws of the desk are many and come from a dozen functions; the state
// lines follow them through one observer, coalesced to a short timer. A
// timer rather than an animation frame: frames do not run in a hidden
// tab, and the lines would wait there until the tab is looked at.
function watchExpansionStates() {
  let scheduled = false;
  const observer = new MutationObserver(() => {
    if (scheduled) return;
    scheduled = true;
    window.setTimeout(() => {
      scheduled = false;
      refreshExpansionStates();
    }, 50);
  });
  ["moderation", "digest", "ops", "security", "usage"].forEach((id) => {
    const section = document.getElementById(id);
    if (section) {
      observer.observe(section, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled"] });
    }
  });
  refreshExpansionStates();
}

// The top app bar is sticky; the shadow says the page is under it.
function setupTopBarShadow() {
  const bar = document.querySelector(".topbar");
  if (!bar) return;
  const sync = () => bar.classList.toggle("is-scrolled", window.scrollY > 4);
  window.addEventListener("scroll", sync, { passive: true });
  sync();
}

// The snackbar: one message at a time, six seconds, a close button, paused
// while the pointer or the focus is on it. `#toastRegion` keeps its name
// and its `aria-live`; the messages themselves carry no `role` of their
// own (two live announcements of one message was UX-17).
const SNACKBAR_MS = 6000;
let snackbarTimer = null;

function showToast(message, tone = "info") {
  if (!toastRegion) return;
  if (snackbarTimer) {
    clearTimeout(snackbarTimer);
    snackbarTimer = null;
  }
  toastRegion.replaceChildren();
  const bar = document.createElement("div");
  bar.className = "md-snackbar" + (tone === "error" ? " is-error" : tone === "success" ? " is-success" : "");
  const text = document.createElement("p");
  text.className = "md-snackbar__text";
  text.textContent = message;
  const actions = document.createElement("span");
  actions.className = "md-snackbar__actions";
  const close = document.createElement("button");
  close.type = "button";
  close.className = "md-icon-btn";
  close.setAttribute("aria-label", t("common.close"));
  close.innerHTML = '<svg class="md-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>';
  close.addEventListener("click", () => bar.remove());
  actions.appendChild(close);
  bar.append(text, actions);
  toastRegion.appendChild(bar);
  let remaining = SNACKBAR_MS;
  let startedAt = Date.now();
  function arm() {
    startedAt = Date.now();
    snackbarTimer = window.setTimeout(() => { snackbarTimer = null; bar.remove(); }, remaining);
  }
  function pause() {
    if (!snackbarTimer) return;
    clearTimeout(snackbarTimer);
    snackbarTimer = null;
    remaining = Math.max(1500, remaining - (Date.now() - startedAt));
  }
  bar.addEventListener("mouseenter", pause);
  bar.addEventListener("focusin", pause);
  bar.addEventListener("mouseleave", () => { if (!snackbarTimer && bar.isConnected) arm(); });
  bar.addEventListener("focusout", () => { if (!snackbarTimer && bar.isConnected) arm(); });
  arm();
}

// Mirrors `normalize_structure()` in app/editorial_review.py. Bodies stored
// before the structure contract landed are still one wall of text, and this
// renderer splits blocks on blank lines only -- running the same repair here
// makes a legacy post read like a new one without rewriting the database.
const DISPLAY_SUBHEADING_MAX = 70;
const BULLET_PREFIX = /^[ \t]*(?:[-–—*•·]|\d{1,2}[.)])[ \t]+/;
const CONCLUSION_LINE = /^что (?:это|всё это) значит(?: для [а-яё]+)?\s*[:?!.]*$/i;
const CONCLUSION_AFTER_SENTENCE =
  /([.!?…])[ \t]+(Что (?:это|всё это) значит(?: для [а-яё]+)?)[ \t]*[:?!.]*[ \t]*(?=\n|$|[А-ЯЁ])/g;
const CONCLUSION_AT_LINE_START =
  /^(Что (?:это|всё это) значит(?: для [а-яё]+)?)[ \t]*[:?!.]*[ \t]*(?=\n|$|[А-ЯЁ])/gm;
const INLINE_HEADING = /^([^.!?:\n]{8,69}:)[ \t]+(\S[^\n]{40,})$/;
const DISPLAY_HEADLINE_MAX = 120;
const SENTENCE_INSIDE = /[.!?…][ \t]+\S/;

// Mirrors `looks_like_headline()`: one sentence within the headline budget and
// no full stop at its end, so «LLM и агенты: контроль и …» stays the headline
// in either case (`headline-title-case-v1`).
function looksLikeDisplayHeadline(line) {
  const value = line.trim();
  return Boolean(value) && value.length <= DISPLAY_HEADLINE_MAX
    && !/[.!…,;:]$/.test(value) && !SENTENCE_INSIDE.test(value);
}

function isDisplaySubheading(line) {
  const value = line.trim();
  if (!value) return false;
  if (CONCLUSION_LINE.test(value)) return true;
  return value.endsWith(":") && value.length <= DISPLAY_SUBHEADING_MAX;
}

function normalizeDisplayStructure(text) {
  const source = text
    .replace(CONCLUSION_AFTER_SENTENCE, "$1\n\n$2:\n\n")
    .replace(CONCLUSION_AT_LINE_START, "$1:\n\n");
  const blocks = [];
  source.split(/\n{2,}/).forEach((rawBlock, blockIndex) => {
    let sentences = [];
    const flush = () => {
      if (sentences.length) {
        blocks.push(sentences.join(" "));
        sentences = [];
      }
    };
    rawBlock.split("\n").forEach((rawLine) => {
      const line = rawLine.trim();
      if (!line) return;
      const bullet = line.match(BULLET_PREFIX);
      if (bullet) {
        const item = line.slice(bullet[0].length).trim();
        if (item) {
          flush();
          blocks.push(`— ${item}`);
        }
        return;
      }
      if (isDisplaySubheading(line)) {
        flush();
        blocks.push(line);
        return;
      }
      const inline = line.match(INLINE_HEADING);
      if (inline && inline[1].replace(/:$/, "").includes(" ")) {
        const remainder = inline[2].trim();
        const keepHeadline = blockIndex === 0
          && (looksLikeDisplayHeadline(line) || (remainder && remainder[0] === remainder[0].toUpperCase()));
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

function cleanDisplayText(value) {
  const stripped = String(value || "")
    .replace(/\r\n?/g, "\n")
    .replace(/```(?:\w+)?/g, "")
    .replace(/`/g, "")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/\*\*([\s\S]+?)\*\*/g, "$1")
    .replace(/__([\s\S]+?)__/g, "$1")
    .replace(/(^|[^\*])\*([^*\n]+)\*(?!\*)/g, "$1$2")
    .replace(/(^|[^_])_([^_\n]+)_(?!_)/g, "$1$2")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  return normalizeDisplayStructure(stripped);
}

// Leading lines the body renderer drops because the card already carries them
// above the text: a daily post hands over its headline, a digest hands over
// the single first line `Недельный дайджест: <название>`.
const POST_LEAD_LINES = 1;
const DIGEST_LEAD_LINES = 1;

function renderEditorialText(container, value, omitLeadingLines = 0) {
  container.replaceChildren();
  let text = cleanDisplayText(value);
  if (!text) {
    const paragraph = document.createElement("p");
    paragraph.textContent = "No content is available.";
    container.appendChild(paragraph);
    return;
  }
  const leadLines = Number(omitLeadingLines) || 0;
  for (let dropped = 0; dropped < leadLines; dropped += 1) {
    const lines = text.split("\n");
    const firstContentLine = lines.findIndex((line) => line.trim());
    // Never strip the last remaining line: a card with a title and no body
    // reads as broken content, not as a tidy card.
    if (firstContentLine < 0 || lines.length <= firstContentLine + 1) break;
    lines.splice(firstContentLine, 1);
    text = lines.join("\n").trim();
  }
  const blocks = text.split(/\n{2,}/).map((block) => block.trim()).filter(Boolean);
  blocks.forEach((block) => {
    const isHeading = block.length <= 90 && (
      block.endsWith(":")
      || /^(что это значит|почему это важно|что изменилось|главное|контекст)/i.test(block)
      || /^(what this means|why it matters|what changed|the main point|context)/i.test(block)
    );
    const node = document.createElement(isHeading ? "h3" : "p");
    if (isHeading) node.className = "text-heading";
    node.textContent = block;
    container.appendChild(node);
  });
}

function renderPromptLogs(container, logs, emptyMessage) {
  container.replaceChildren();
  const items = Array.isArray(logs) ? logs : [];
  if (!items.length) {
    const notice = document.createElement("div");
    notice.className = "notice";
    notice.textContent = emptyMessage;
    container.appendChild(notice);
    return;
  }
  items.forEach((log, index) => {
    const card = document.createElement("div");
    card.className = "prompt-log";
    const meta = document.createElement("div");
    meta.className = "prompt-log-meta";
    const parts = [`#${index + 1}`, log.kind || "unknown", log.provider || "n/a"];
    // Only the editorial review numbers its exchanges; single-shot calls
    // send an empty round and render exactly as they did before.
    if (log.round) parts.push(t("prompts.round", { round: log.round }));
    parts.push(formatDate(log.created_at));
    meta.textContent = parts.join(" · ");
    card.append(meta);
    const blocks = [
      ["prompts.system", log.system_prompt],
      ["prompts.user", log.user_prompt],
      ["prompts.response", log.response],
    ];
    blocks.forEach(([key, value]) => {
      // Drafts generated before responses were recorded have none: showing
      // an empty "response" block for them would read as a failed call.
      if (key === "prompts.response" && !value) return;
      const label = document.createElement("div");
      label.className = "label";
      label.textContent = t(key);
      const pre = document.createElement("pre");
      pre.textContent = value || t("prompts.empty");
      card.append(label, pre);
    });
    container.appendChild(card);
  });
}

function renderEditorialReview(container, review, extras) {
  container.replaceChildren();
  extras = extras || {};
  if (!review || !review.enabled) {
    const notice = document.createElement("div");
    notice.className = "notice";
    if (extras.content_generation_error) {
      notice.textContent = t("review.skippedNetwork", {
        detail: extras.content_generation_error,
      });
    } else if (extras.content_provider === "local") {
      notice.textContent = t("review.skippedLocal");
    } else {
      notice.textContent = t("review.empty");
    }
    container.appendChild(notice);
    return;
  }

  const panel = document.createElement("div");
  panel.className = "review-panel";

  const head = document.createElement("div");
  head.className = "review-head";
  const badge = document.createElement("span");
  badge.className = "review-badge";
  if (review.error && !review.rounds) {
    // The loop was started and could not read a single verdict: a failure the
    // moderator has to see, not a review that never ran (`structured-answers-v1`).
    badge.classList.add("is-attention");
    badge.textContent = t("review.failed");
  } else if (review.ready) {
    badge.classList.add("is-ready");
    badge.textContent = t("review.ready");
  } else {
    badge.classList.add("is-attention");
    badge.textContent = t("review.needsAttention");
  }
  head.appendChild(badge);
  const meta = document.createElement("span");
  meta.className = "review-meta";
  const bits = [
    t("review.rounds", { used: review.rounds || 0, max: review.max_rounds || 0 }),
    t("review.revisions", { count: review.revisions_applied || 0 }),
  ];
  if (review.fact_check_mode === "every_version") bits.push(t("review.factCheckEvery"));
  else if (review.fact_check_ran) bits.push(t("review.factCheck"));
  if (review.provider) bits.push(review.provider);
  meta.textContent = bits.join(" · ");
  head.appendChild(meta);
  panel.appendChild(head);

  if (review.summary) {
    const summary = document.createElement("div");
    summary.textContent = review.summary;
    panel.appendChild(summary);
  }

  const scores = review.scores && typeof review.scores === "object" ? review.scores : {};
  const scoreKeys = Object.keys(scores);
  if (scoreKeys.length) {
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = t("review.scores");
    const row = document.createElement("div");
    row.className = "review-scores";
    scoreKeys.forEach((key) => {
      const chip = document.createElement("span");
      chip.className = "review-score";
      if (Number(scores[key]) < 4) chip.classList.add("is-low");
      chip.textContent = `${key} ${scores[key]}/5`;
      row.appendChild(chip);
    });
    panel.append(label, row);
  }

  const issues = Array.isArray(review.unresolved_issues) ? review.unresolved_issues : [];
  if (issues.length) {
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = t("review.issues");
    const list = document.createElement("ul");
    list.className = "review-list";
    issues.forEach((issue) => {
      const item = document.createElement("li");
      const severity = document.createElement("span");
      severity.className = "review-severity";
      severity.textContent = `${issue.severity || "minor"} · ${issue.criterion || "general"}`;
      item.append(severity, document.createTextNode(issue.problem || ""));
      if (issue.fix) item.append(document.createTextNode(` → ${issue.fix}`));
      list.appendChild(item);
    });
    panel.append(label, list);
  }

  const notes = Array.isArray(review.advisory_notes) ? review.advisory_notes : [];
  if (notes.length) {
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = t("review.advisory");
    const list = document.createElement("ul");
    list.className = "review-list";
    notes.forEach((note) => {
      const item = document.createElement("li");
      item.textContent = note;
      list.appendChild(item);
    });
    panel.append(label, list);
  }

  renderReviewChain(panel, review, extras);

  if (review.unreviewed_revision_dropped) {
    const dropped = document.createElement("div");
    dropped.className = "review-meta";
    dropped.textContent = t("review.droppedRevision");
    panel.appendChild(dropped);
  }

  if (review.error) {
    const error = document.createElement("div");
    error.className = "review-meta";
    error.textContent = t("review.error", { detail: review.error });
    panel.appendChild(error);
  }

  container.appendChild(panel);
}

// The author → editor → fact-checker chain of a protocol (version 2 and
// later, `app/editorial_chain.py`): one line per round, which version will be
// published and who read it, the steps after the loop, the claims of that
// version. Model text goes in through textContent only.
function claimCounts(counts) {
  const source = counts && typeof counts === "object" ? counts : {};
  return {
    supported: Number(source.supported || 0),
    unsupported: Number(source.unsupported || 0),
    contradicted: Number(source.contradicted || 0),
    unverifiable: Number(source.unverifiable || 0),
    background: Number(source.background || 0),
  };
}

function reviewChainRoundText(entry) {
  const parts = [];
  const authorKey = `review.chain.author.${entry.author || "post_summary"}`;
  const author = t(authorKey);
  parts.push(
    `${author === authorKey ? entry.author || "" : author} (${t("review.chain.chars", { count: entry.chars || 0 })})`,
  );
  const editor = entry.editor && typeof entry.editor === "object" ? entry.editor : {};
  const editorBits = [
    editor.verdict === "approve" ? t("review.chain.editorApprove") : t("review.chain.editorRevise"),
  ];
  const issues = Array.isArray(editor.issues) ? editor.issues.length : 0;
  if (issues) editorBits.push(t("review.chain.issues", { count: issues }));
  const resolved = Array.isArray(editor.resolved) ? editor.resolved.length : 0;
  if (resolved) editorBits.push(t("review.chain.resolved", { count: resolved }));
  parts.push(editorBits.join(", "));
  const check = entry.fact_check && typeof entry.fact_check === "object" ? entry.fact_check : {};
  if (!check.ran) {
    parts.push(t("review.chain.factCheckOff"));
  } else if (!check.ok) {
    parts.push(t("review.chain.factCheckFailed", { detail: check.error || "—" }));
  } else if (check.reused) {
    parts.push(t("review.chain.factCheckReused"));
  } else {
    parts.push(t("review.chain.factCheck", claimCounts(check.counts)));
  }
  const python = Array.isArray(entry.python) ? entry.python.length : 0;
  if (python) parts.push(t("review.chain.python", { count: python }));
  if (entry.revised) parts.push(t("review.chain.revised"));
  return parts.join(" → ");
}

// The knowledge sheet the author wrote with, or why there was none
// (`structured-answers-v1`): the thesis, the facts with their source numbers,
// what the check dropped. Model text goes in through textContent only.
function renderKnowledgeSheet(panel, record) {
  if (!record || typeof record !== "object") return false;
  const details = document.createElement("details");
  details.className = "review-claims";
  const summary = document.createElement("summary");
  details.appendChild(summary);
  const sheet = record.sheet && typeof record.sheet === "object" ? record.sheet : null;
  if (!sheet) {
    const reasonKey = `review.sheet.reason.${record.reason || "no_answer"}`;
    const reason = t(reasonKey);
    summary.textContent = `${t("review.sheet.title")}: ${reason === reasonKey ? record.reason : reason}`;
    if (record.error) {
      const line = document.createElement("div");
      line.className = "review-meta";
      line.textContent = record.error;
      details.appendChild(line);
    }
    panel.appendChild(details);
    return true;
  }
  summary.textContent = `${t("review.sheet.title")}: ${
    sheet.angle ? t("review.sheet.angle", { angle: sheet.angle }) : t("review.sheet.noAngle")
  }`;
  const facts = Array.isArray(sheet.facts) ? sheet.facts : [];
  if (facts.length) {
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = t("review.sheet.facts");
    const list = document.createElement("ul");
    list.className = "review-list";
    facts.forEach((fact) => {
      const item = document.createElement("li");
      item.textContent = t("review.sheet.factLine", { source: fact.source, fact: fact.fact || "" });
      list.appendChild(item);
    });
    details.append(label, list);
  }
  const dropped = sheet.dropped && typeof sheet.dropped === "object" ? Object.entries(sheet.dropped) : [];
  if (dropped.length) {
    const line = document.createElement("div");
    line.className = "review-meta";
    const parts = dropped.map(([kind, count]) => {
      const key = `review.sheet.kind.${kind}`;
      const name = t(key);
      return `${name === key ? kind : name} ${count}`;
    });
    line.textContent = t("review.sheet.dropped", { details: parts.join(", ") });
    details.appendChild(line);
  }
  panel.appendChild(details);
  return true;
}

function renderReviewChain(panel, review, extras) {
  const chain = Array.isArray(review.chain) ? review.chain : [];
  if (!chain.length) return;

  const label = document.createElement("div");
  label.className = "label";
  label.textContent = t("review.chain.title");
  const list = document.createElement("ol");
  list.className = "review-chain";
  chain.forEach((entry) => {
    const item = document.createElement("li");
    if (entry.round === review.published_round) item.classList.add("is-published");
    const round = document.createElement("span");
    round.className = "review-severity";
    round.textContent = t("review.chain.round", { round: entry.round });
    item.append(round, document.createTextNode(reviewChainRoundText(entry)));
    list.appendChild(item);
  });
  panel.append(label, list);

  const outcome = document.createElement("div");
  outcome.className = "review-meta";
  if (review.fact_check_mode === "disabled") {
    outcome.textContent = t("review.chain.publishedNoCheck", { round: review.published_round || 0 });
  } else if (review.fact_check_complete) {
    outcome.textContent = t("review.chain.published", { round: review.published_round || 0 });
  } else {
    outcome.classList.add("is-attention");
    outcome.textContent = t("review.chain.incomplete");
  }
  panel.appendChild(outcome);

  if (review.evidence === "headlines") {
    const limited = document.createElement("div");
    limited.className = "review-meta is-attention";
    limited.textContent = t("review.chain.headlinesOnly");
    panel.appendChild(limited);
  }

  // The knowledge sheet the author wrote with (`post-knowledge-sheet-v1`).
  const knowledge = review.knowledge && typeof review.knowledge === "object" ? review.knowledge : null;
  const sheetShown = renderKnowledgeSheet(panel, extras && extras.knowledge);
  if (knowledge && !sheetShown) {
    const line = document.createElement("div");
    line.className = "review-meta";
    const numbers = {
      facts: knowledge.facts || 0,
      context: knowledge.context || 0,
      terms: knowledge.terms || 0,
      dropped: knowledge.dropped || 0,
    };
    line.textContent = knowledge.angle
      ? t("review.knowledge", { ...numbers, angle: knowledge.angle })
      : t("review.knowledgeNoAngle", numbers);
    panel.appendChild(line);
  }

  const steps = Array.isArray(review.post_loop) ? review.post_loop : [];
  steps.forEach((step) => {
    let text = "";
    if (step.step === "headline_prefix" && step.changed) text = t("review.chain.postPrefix");
    if (step.step === "length" && step.action === "trimmed") {
      text = t("review.chain.postTrimmed", { before: step.before, after: step.after });
      // How it was cut (`post-length-fit-v1`); a protocol written before has no method.
      if (["sentences", "block", "conclusion", "cut"].includes(step.method)) {
        text = `${text} ${t(`review.chain.trim.${step.method}`)}`;
      }
    }
    if (step.step === "length" && step.action === "padded") {
      text = t("review.chain.postPadded", { before: step.before, after: step.after });
    }
    if (step.step === "length" && step.action === "short") {
      text = t("review.chain.postShort", { before: step.before, after: step.after });
    }
    if (!text) return;
    const line = document.createElement("div");
    line.className = "review-meta";
    line.textContent = text;
    panel.appendChild(line);
  });

  const claims = Array.isArray(review.claims) ? review.claims : [];
  if (!claims.length) return;
  const counts = { supported: 0, unsupported: 0, contradicted: 0, unverifiable: 0, background: 0 };
  claims.forEach((claim) => {
    if (claim.status in counts) counts[claim.status] += 1;
  });
  const details = document.createElement("details");
  details.className = "review-claims";
  const summary = document.createElement("summary");
  summary.textContent = `${t("review.claims.title")}: ${t("review.claims.summary", counts)}`;
  const claimList = document.createElement("ul");
  claimList.className = "review-list";
  claims.forEach((claim) => {
    const item = document.createElement("li");
    const status = document.createElement("span");
    status.className = "review-severity";
    const statusKey = `review.claims.status.${claim.status}`;
    const statusText = t(statusKey);
    status.textContent = statusText === statusKey ? String(claim.status || "") : statusText;
    item.append(status, document.createTextNode(claim.claim || ""));
    if (claim.source) {
      item.append(document.createTextNode(` (${t("review.claims.source", { index: claim.source })})`));
    }
    if (claim.note) item.append(document.createTextNode(` — ${claim.note}`));
    claimList.appendChild(item);
  });
  details.append(summary, claimList);
  panel.appendChild(details);
}

function uniqueSourceLinks(links) {
  const unique = [];
  const seenUrls = new Set();
  const seenTitles = new Set();
  for (const link of links) {
    let href = "";
    let title = "";
    if (link && typeof link === "object") {
      href = String(link.url || "").trim();
      title = String(link.title || "").trim();
    } else {
      href = String(link || "").trim();
    }
    let urlKey = href.replace(/\/+$/, "").toLowerCase();
    try {
      const parsed = new URL(href);
      parsed.hash = "";
      urlKey = parsed.href.replace(/\/+$/, "").toLowerCase();
    } catch (_) {
      // Keep the fallback key for non-URL values.
    }
    const titleKey = title.toLowerCase().replace(/\s+/g, " ").trim();
    if (urlKey && seenUrls.has(urlKey)) continue;
    if (titleKey && titleKey !== urlKey && seenTitles.has(titleKey)) continue;
    if (urlKey) seenUrls.add(urlKey);
    if (titleKey && titleKey !== urlKey) seenTitles.add(titleKey);
    unique.push(link);
  }
  return unique;
}

const VISIBLE_SOURCE_LIMIT = 3;

function formatMoreSourcesLabel(count) {
  let category = "many";
  try {
    category = new Intl.PluralRules(dateLocale()).select(count);
  } catch (error) { /* no Intl.PluralRules: keep the generic plural */ }
  const key = `common.moreSources.${category === "one" ? "one" : category === "few" ? "few" : "many"}`;
  return t(key, { count });
}

// Headline shown for a source link, plus whether the article behind it is in
// a language the current reader does not get. The English edition shows the
// translated headline; the note tells the reader the article itself is
// still in Russian, which is true whether or not a translation was produced.
function localizedSourceLink(link) {
  if (!link || typeof link !== "object") {
    return { href: String(link || "").trim(), title: "", note: null };
  }
  const original = String(link.title || "").trim();
  const translated = String(link.title_en || "").trim();
  const language = String(link.language || "").trim().toLowerCase();
  const useEnglish = currentLanguage === "en" && Boolean(translated);
  return {
    href: String(link.url || "").trim(),
    title: useEnglish ? translated : original,
    note: currentLanguage === "en" && language === "ru" ? "sources.russianOriginal" : null,
  };
}

function appendSourceListItem(list, link) {
  const item = document.createElement("li");
  const { href, title, note } = localizedSourceLink(link);
  try {
    const url = new URL(href);
    if (!["http:", "https:"].includes(url.protocol)) throw new Error("unsupported URL scheme");
    const anchor = document.createElement("a");
    anchor.href = url.href;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    // No `aria-label`: the headline is the link's name. A fixed "Source 3"
    // hid it from a screen reader, in English on the Russian desk, and broke
    // "label in name" (WCAG 2.5.3); the ordered list already says the number.
    anchor.textContent = title || url.href;
    item.appendChild(anchor);
    if (note) {
      const badge = document.createElement("span");
      badge.className = "source-note";
      badge.textContent = t(note);
      badge.title = t("sources.russianOriginalHint");
      item.appendChild(badge);
    }
  } catch (_) {
    item.textContent = `Invalid source link: ${title || href || String(link)}`;
  }
  list.appendChild(item);
}

function renderSourceList(links, startIndex) {
  const list = document.createElement("ol");
  list.className = "sources";
  if (startIndex > 0) list.start = startIndex + 1;
  links.forEach((link) => appendSourceListItem(list, link));
  return list;
}

function renderSourceLinks(container, links, emptyMessage) {
  container.classList.add("sources-block");
  container.replaceChildren();
  const safeLinks = uniqueSourceLinks(Array.isArray(links) ? links : []);
  if (!safeLinks.length) {
    const list = renderSourceList([], 0);
    const item = document.createElement("li");
    item.textContent = emptyMessage;
    list.appendChild(item);
    container.appendChild(list);
    return;
  }
  const visible = safeLinks.slice(0, VISIBLE_SOURCE_LIMIT);
  const hidden = safeLinks.slice(VISIBLE_SOURCE_LIMIT);
  container.appendChild(renderSourceList(visible, 0));
  if (!hidden.length) return;
  const details = document.createElement("details");
  details.className = "sources-more";
  const summary = document.createElement("summary");
  summary.textContent = formatMoreSourcesLabel(hidden.length);
  details.append(summary, renderSourceList(hidden, VISIBLE_SOURCE_LIMIT));
  container.appendChild(details);
}

function updateActionButtons(draft) {
  const actions = new Set(
    draft && Array.isArray(draft.allowed_actions) ? draft.allowed_actions : [],
  );
  const approveBtn = document.getElementById("approveBtn");
  const publishBtn = document.getElementById("publishBtn");
  const unpublishBtn = document.getElementById("unpublishBtn");
  const hideBtn = document.getElementById("hideBtn");
  const restoreBtn = document.getElementById("restoreBtn");
  const reopenBtn = document.getElementById("reopenBtn");
  const rejectBtn = document.getElementById("rejectBtn");
  const requestBtn = document.getElementById("requestBtn");
  const regenerateImageBtn = document.getElementById("regenerateImageBtn");
  const actionButtons = [
    [approveBtn, "approve"],
    [publishBtn, "publish"],
    [unpublishBtn, "unpublish"],
    [hideBtn, "hide"],
    [restoreBtn, "restore"],
    [reopenBtn, "reopen"],
    [rejectBtn, "reject"],
    [requestBtn, "regenerate"],
    [regenerateImageBtn, "regenerate_image"],
    [regenerateTranslationBtn, "regenerate_translation"],
    [reviewAgainBtn, "review"],
    [scheduleBtn, "schedule"],
    [unscheduleBtn, "unschedule"],
  ];
  // «Все владельцы (обзор)» decides nothing (decision 6 of 2026-09-27): the
  // server still takes post decisions under «all», so the console holds the
  // line -- every decision, the correction form and the schedule are off.
  const overview = ownerScopeIsAll();
  actionButtons.forEach(([button, action]) => {
    const disabled = actionInFlight || overview || !actions.has(action);
    button.disabled = disabled;
    button.setAttribute("aria-disabled", String(disabled));
    button.setAttribute("aria-busy", String(actionInFlight));
  });
  const reviewDisabled = actionInFlight || overview || !actions.has("review");
  reviewRoundsInput.disabled = reviewDisabled;
  reviewRoundsInput.setAttribute("aria-disabled", String(reviewDisabled));
  // The whole correction form follows one action. A read-only draft still
  // shows its text and its cover history -- that is worth reading -- but
  // nothing in the form can be typed into or sent.
  const editDisabled = actionInFlight || overview || !actions.has("edit");
  [
    editBodyRu, editBodyEn, editTextGuidance, editImageGuidance, editImagePrompt,
    editRunReview, editRegenerateImage,
  ].forEach((node) => {
    node.disabled = editDisabled;
    node.setAttribute("aria-disabled", String(editDisabled));
  });
  syncEditSaveState(draft);
  const scheduleDisabled = actionInFlight || overview || !actions.has("schedule");
  scheduleAtInput.disabled = scheduleDisabled;
  scheduleAtInput.setAttribute("aria-disabled", String(scheduleDisabled));
  // A day's draft belongs to one owner; under the overview «Сгенерировать»
  // would have spent money on the administrator's own desk.
  generateDraftBtn.disabled = actionInFlight || ownerScopeIsAll();
  generateDraftBtn.setAttribute("aria-disabled", String(actionInFlight || ownerScopeIsAll()));
  generateDraftBtn.setAttribute("aria-busy", String(generationInFlight));
  generateDraftBtn.textContent = generationInFlight
    ? t("desk.generating")
    : t("desk.generate");
  renderSchedule(draft);
}

// `scheduled_publish_at` is naive UTC, the schema's own representation. Mark it as
// UTC explicitly, otherwise the browser would read it as its own local time.
function scheduledMomentAsDate(value) {
  if (!value) return null;
  const text = String(value);
  const utcText = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`;
  const parsed = new Date(utcText);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function formatScheduledMoment(localValue) {
  return String(localValue || "").replace("T", " ");
}

// The service schedules from now to `scheduleDays` ahead on the material's
// clock, the desk and the channels alike (`site_publisher.py`,
// `app/api/surfaces.py`). The pickers are told the same window so they do not
// offer a moment the service refuses; the service stays the gate.
function applyScheduleWindow(timezone) {
  const now = new Date();
  const min = wallClockIn(timezone, now);
  const max = wallClockIn(timezone, new Date(now.getTime() + FIELD_LIMITS.scheduleDays * 86400000));
  [
    scheduleAtInput,
    document.getElementById("surfaceBulkAt"),
    document.getElementById("digestSurfaceBulkAt"),
  ].forEach((input) => {
    if (!input) return;
    input.min = min;
    input.max = max;
  });
}

function renderSchedule(draft) {
  const actions = new Set(
    draft && Array.isArray(draft.allowed_actions) ? draft.allowed_actions : [],
  );
  const timezone = (draft && draft.timezone) || "";
  applyScheduleWindow(timezone || deskTimezone);
  scheduleAtLabel.textContent = timezone
    ? t("schedule.field", { timezone })
    : t("schedule.fieldPlain");
  ["surfaceBulkAtLabel", "digestSurfaceBulkAtLabel"].forEach((id) => {
    const surfaceBulkAtLabel = document.getElementById(id);
    if (surfaceBulkAtLabel) {
      surfaceBulkAtLabel.textContent = timezone
        ? t("surfaces.atZone", { timezone })
        : t("surfaces.at");
    }
  });
  const armedLocal = (draft && draft.scheduled_publish_at_local) || "";
  if (!scheduleInputDirty) {
    scheduleAtInput.value = armedLocal;
  }
  const moment = formatScheduledMoment(armedLocal);
  if (armedLocal) {
    const due = scheduledMomentAsDate(draft.scheduled_publish_at);
    const overdue = due !== null && due.getTime() <= Date.now();
    scheduleStatus.textContent = t(overdue ? "schedule.armedPast" : "schedule.armed", {
      moment,
      timezone,
    });
    scheduleStatus.classList.add("is-armed");
  } else {
    scheduleStatus.classList.remove("is-armed");
    if (!draft) {
      scheduleStatus.textContent = t("schedule.idle");
    } else {
      scheduleStatus.textContent = actions.has("schedule")
        ? t("schedule.ready")
        : t("schedule.unavailable");
    }
  }
}

function setActionBusy(busy) {
  actionInFlight = busy;
  const selected = pendingDrafts.find((item) => item.draft_id === selectedDraftId) || null;
  updateActionButtons(selected);
}

function openAuthDialog() {
  if (isModeratorAuthorized || typeof authDialog.showModal !== "function") return;
  // «Регистрация» of the top bar may have left the dialog on registration;
  // every other door -- the footer, `#login`, an expired session -- signs in.
  if (registerMode && typeof switchRegisterMode === "function") switchRegisterMode(false);
  if (!authDialog.open) authDialog.showModal();
  loginInput.focus();
}

function closeAuthDialog() {
  if (authDialog.open) authDialog.close();
  if (typeof resetLoginCodeStep === "function") resetLoginCodeStep();
  if (typeof setRegisterMode === "function" && registerMode) setRegisterMode(false);
  if (typeof resetAuthPasswordVisibility === "function") resetAuthPasswordVisibility();
  if (typeof resetPasswordAssists === "function") resetPasswordAssists(authDialog);
  if (forgotMode || pendingReset !== null) returnToSignIn();
}

function refreshYandexSignInButton() {
  const available = runtimeConfig.yandexLoginEnabled === true;
  yandexSignInBtn.classList.toggle(
    "hidden",
    !available || isModeratorAuthorized || pendingLoginChallenge !== null || forgotMode || pendingReset !== null,
  );
}

function refreshAuthUi() {
  authState.textContent = t(isAdmin ? "role.admin" : isModeratorAuthorized ? "auth.moderator" : "role.guest");
  topbar.classList.toggle("is-moderator", isModeratorAuthorized);
  sessionBar.classList.toggle("hidden", !hasAccount);
  openSignInBtn.classList.toggle("hidden", hasAccount);
  refreshTopbarActions();
  dailySummary.classList.toggle("hidden", !isModeratorAuthorized);
  publicFeed.classList.toggle("moderator-view", isModeratorAuthorized);
  // Панель вкладок появляется у любой учётной записи: гостю нужна вкладка
  // «Доступ», чтобы запросить права и управлять своей учёткой.
  primaryTabs.classList.toggle("hidden", !hasAccount);
  restrictedTabs.forEach((tab) => tab.classList.toggle("hidden", !isModeratorAuthorized));
  restrictedTabs.forEach((tab) => tab.setAttribute("aria-disabled", String(!isModeratorAuthorized)));
  accountTabs.forEach((tab) => tab.classList.toggle("hidden", !hasAccount));
  accountTabs.forEach((tab) => tab.setAttribute("aria-disabled", String(!hasAccount)));
  adminOnlyNodes.forEach((node) => node.classList.toggle("hidden", !isAdmin));
  moderatorOnlyNodes.forEach((node) => node.classList.toggle("hidden", !isModeratorAuthorized));
  // A moderator has one owner and no control; the administrator's choice is
  // restored from the last visit.
  ownerScope = isAdmin ? readStoredOwnerScope() : OWNER_SCOPE_OWN;
  renderOwnerSelect();
  applyOwnerScopeToForms();
  // No channel list here: the session check runs before the owner list is
  // in, so it asked for the remembered moderator's channels even when that
  // moderator had left the list. `bootstrap` and the sign-in load them with
  // the other owned views once the owner is settled (`reloadOwnedViews`).
  guestOnlyNodes.forEach((node) => node.classList.toggle("hidden", isModeratorAuthorized));
  refreshYandexSignInButton();
  refreshForgotPasswordButton();
  if (isModeratorAuthorized) closeAuthDialog();
}

// --- owner scope ---------------------------------------------------------
//
// Whose material the console is showing. A moderator has one answer and never
// sees the control; the administrator chooses between their own desk, one
// moderator's and everybody's, and the choice rides on every request about
// material as `?owner=`.
//
// Kept in one block, and applied inside `apiFetch` rather than at each call
// site: there are some sixty of those, and the one that was forgotten would be
// the one that showed somebody else's post.

const OWNER_SCOPE_KEY = "ownerScope";
const OWNER_SCOPE_OWN = "own";
const OWNER_SCOPE_ALL = "all";

// Routes whose answer depends on whose material is asked about. `/api/auth`,
// `/api/security` and `/api/admin` are about the person or the platform, so an
// owner has no meaning there.
const OWNER_SCOPED_PREFIXES = ["/api/moderation/", "/api/surfaces", "/api/pipeline/"];

let ownerScope = OWNER_SCOPE_OWN;
let ownerAccounts = [];
// Whether `ownerAccounts` came from the service. The first render of the
// selector happens in the session check, before the list has loaded; judged
// against that empty list, a remembered moderator used to be wiped.
let ownerAccountsLoaded = false;
// Whether the last attempt to load the list failed. The placeholder of a
// remembered moderator then stops saying «Загрузка…», which it used to say
// for the rest of the session; `reloadOwnedViews` asks for the list again.
let ownerAccountsFailed = false;

function readStoredOwnerScope() {
  try {
    return localStorage.getItem(OWNER_SCOPE_KEY) || OWNER_SCOPE_OWN;
  } catch (_) {
    // Private mode, blocked storage: the selector still works, it just does not
    // remember the choice.
    return OWNER_SCOPE_OWN;
  }
}

function storeOwnerScope(value) {
  try {
    localStorage.setItem(OWNER_SCOPE_KEY, value);
  } catch (_) {
    /* ignored: see `readStoredOwnerScope` */
  }
}

// «Все владельцы (обзор)»: a read-only overview of every desk. Only a
// signed-in administrator has it -- after a sign-out the scope left behind
// means nothing, and the cards must ask for a sign-in, not for an owner.
function ownerScopeIsAll() {
  return isAdmin && isModeratorAuthorized && ownerScope === OWNER_SCOPE_ALL;
}

function withOwnerScope(url) {
  if (!isAdmin || ownerScope === OWNER_SCOPE_OWN) return url;
  // A call that names its owner keeps it: the queue of level P decides on
  // a material of whoever owns it, whatever desk is on screen (step DS-4.4b).
  if (/[?&]owner=/.test(url)) return url;
  if (!OWNER_SCOPED_PREFIXES.some((prefix) => url.startsWith(prefix))) return url;
  return `${url}${url.includes("?") ? "&" : "?"}owner=${encodeURIComponent(ownerScope)}`;
}

function ownerLabel(account) {
  return account.display_name || account.login || account.account_id;
}

// The chip a card carries when the desk is showing more than one owner's
// material: without it "everybody's" is a list nobody can read.
function ownerChipText(owner) {
  if (!owner || !owner.account_id) return "";
  if (!isAdmin || ownerScope !== OWNER_SCOPE_ALL) return "";
  return ownerLabel(owner);
}

function renderOwnerSelect() {
  if (!ownerSelect) return;
  ownerSelect.replaceChildren();
  const options = [
    { value: OWNER_SCOPE_OWN, label: t("owner.own") },
    { value: OWNER_SCOPE_ALL, label: t("owner.all") },
    ...ownerAccounts.map((account) => ({ value: account.account_id, label: ownerLabel(account) })),
  ];
  if (!options.some((option) => option.value === ownerScope)) {
    if (ownerAccountsLoaded) {
      // An owner who has since been disabled leaves the list; the console
      // falls back to the administrator's own desk rather than asking for a
      // stranger.
      ownerScope = OWNER_SCOPE_OWN;
      storeOwnerScope(ownerScope);
    } else {
      // The list is not in yet: keep the remembered choice behind a
      // placeholder until it is, and store nothing.
      options.push({ value: ownerScope, label: t(ownerAccountsFailed ? "owner.remembered" : "common.loading") });
    }
  }
  options.forEach((option) => {
    const node = document.createElement("option");
    node.value = option.value;
    node.textContent = option.label;
    ownerSelect.appendChild(node);
  });
  ownerSelect.value = ownerScope;
}

// A setting and a generation belong to one owner, so "everybody" switches those
// forms off and says why instead of failing at the save with a 422.
function applyOwnerScopeToForms() {
  const single = !ownerScopeIsAll();
  document.querySelectorAll("[data-owner-single]").forEach((node) => {
    const controls = node.matches("input, select, textarea, button")
      ? [node]
      : Array.from(node.querySelectorAll("input, select, textarea, button"));
    controls.forEach((control) => {
      if (control.classList.contains("md-tooltip-trigger")) return;
      control.disabled = !single;
    });
  });
  document.querySelectorAll(".owner-scope-note").forEach((note) => {
    note.classList.toggle("hidden", single);
  });
  // The day summary is one owner's day; the overview has none to show.
  if (dailySummary) dailySummary.classList.toggle("hidden", !isModeratorAuthorized || ownerScopeIsAll());
}

// Whose desk the selector offers: an active account with the moderator role.
function ownerAccountsFrom(items) {
  return (Array.isArray(items) ? items : []).filter(
    (item) => item.role === "moderator" && item.status === "active",
  );
}

async function loadOwnerAccounts() {
  if (!isAdmin) {
    ownerAccounts = [];
    ownerAccountsLoaded = false;
    ownerAccountsFailed = false;
    return;
  }
  try {
    const payload = await apiFetch("/api/admin/accounts");
    ownerAccounts = ownerAccountsFrom(payload.items);
    ownerAccountsLoaded = true;
    ownerAccountsFailed = false;
  } catch (_) {
    // The selector is a convenience; a failed list must not stop the console.
    // Nor may it switch the desk on screen: the previous list stays, so the
    // moderator being viewed is not dropped for a request that failed.
    ownerAccountsFailed = true;
  }
}

// «Пользователи» changes who belongs in the selector: a grant adds a
// moderator, a revoke or a disable removes one. The list the action has just
// loaded is reused, and the views reload only when the desk on screen has
// left it -- then `renderOwnerSelect` falls back to the administrator's own.
async function refreshOwnerAccounts(items) {
  if (!isAdmin) return;
  const before = ownerScope;
  ownerAccounts = ownerAccountsFrom(items);
  ownerAccountsLoaded = true;
  ownerAccountsFailed = false;
  renderOwnerSelect();
  if (ownerScope !== before) {
    applyOwnerScopeToForms();
    await reloadOwnedViews();
  }
}

async function applyOwnerScope({ reload = true } = {}) {
  renderOwnerSelect();
  applyOwnerScopeToForms();
  if (reload) await reloadOwnedViews();
}

if (ownerSelect) {
  ownerSelect.addEventListener("change", async () => {
    ownerScope = ownerSelect.value || OWNER_SCOPE_OWN;
    storeOwnerScope(ownerScope);
    await applyOwnerScope();
  });
}

// --- Publication surfaces ------------------------------------------------
//
// The desk shows one row per configured surface, each with its own state,
// its own moment and its own version of the text. The website is not one of
// them: it keeps the Decision and Visibility groups above, because its
// publication means something different -- a row in `published_posts`
// rather than an outbound delivery.

let surfaceKinds = [];
let surfaceAccounts = [];
// `SURFACES_ENABLED`, as `GET /api/surfaces` reported it; `null` until it has.
// The switch is the service's, not an owner's, but it rides on one owner's
// channel list, which «Все владельцы (обзор)» does not ask for: after a
// reload there every panel used to say the channels were switched off and
// hid its rows. A flag never reported claims nothing -- and sends nothing: a
// panel draws its rows with their buttons shut until the flag is `true`.
let surfacesEnabled = null;
// Starts non-empty: the credential form must be closed until a load has
// actually reported that storage works. Starting empty means "everything is
// fine" is the state shown before anything is known, and the state left
// behind if the request fails.
let surfaceStorageProblem = "unloaded";
// The edit dialog is one for the whole console; this is the panel and the
// row it was opened from, so Save knows which material and which surface.
let surfaceEditContext = null;
let surfaceAccountContext = null;

const surfaceEditDialog = document.getElementById("surfaceEditDialog");
const surfaceEditBody = document.getElementById("surfaceEditBody");
const surfaceEditCounter = document.getElementById("surfaceEditCounter");
const surfaceEditLede = document.getElementById("surfaceEditLede");
const surfaceEditTitle = document.getElementById("surfaceEditTitle");
const surfaceEditReview = document.getElementById("surfaceEditReview");
const surfaceEditReviewGroup = document.getElementById("surfaceEditReviewGroup");
const surfaceReviewRoundsInput = document.getElementById("surfaceReviewRoundsInput");
const surfaceReviewAgainBtn = document.getElementById("surfaceReviewAgainBtn");
const surfaceReviewStatus = document.getElementById("surfaceReviewStatus");
const surfaceAccountDialog = document.getElementById("surfaceAccountDialog");
const surfaceAccountFields = document.getElementById("surfaceAccountFields");
const surfaceAccountHint = document.getElementById("surfaceAccountHint");
const surfaceAdminHint = document.getElementById("surfaceAdminHint");

function surfaceKindTitle(entry) {
  const title = currentLanguage === "en" ? entry.kind_title_en : entry.kind_title_ru;
  return title || entry.kind || "";
}

// "Telegram · Основной канал": the kind first, because that is what tells
// one row from another when an administrator named both channels alike.
// Every action, status line and confirmation names the surface this way.
function surfaceLabel(entry) {
  return surfaceKindTitle(entry) + " · " + entry.title;
}

function surfaceStateLabel(entry) {
  if (entry.state === "scheduled") {
    return t("surfaces.stateScheduled", {
      when: entry.scheduled_at_local || entry.scheduled_at,
    });
  }
  const key = {
    idle: "surfaces.stateIdle",
    claimed: "surfaces.stateClaimed",
    published: "surfaces.statePublished",
    failed: "surfaces.stateFailed",
    retracted: "surfaces.stateRetracted",
  }[entry.state];
  return key ? t(key) : entry.state;
}

function surfaceVersionLabel(entry) {
  if (entry.shared_from) {
    return t("surfaces.sharedWith", {
      surface: surfaceLabel(entry.shared_from),
    });
  }
  if (entry.has_override) {
    return t("surfaces.overridden", {
      source: entry.adapted_by === "manual"
        ? t("surfaces.sourceManual")
        : entry.adapted_by,
    });
  }
  return t("surfaces.inherited");
}

// One panel per material kind -- the daily post on the desk, the Sunday
// digest on its own tab -- built from the same markup and the same code.
// `entityKey` is the draft id or the week key; everything else is shared.
// How often the console re-reads a material while its automatic
// adaptation is running. Each surface is a model round trip of tens of
// seconds, so a few seconds between reads is enough to move the bar.
const SURFACE_ADAPT_POLL_MS = 3000;

// Kept under its old name: the surface panels and their tests read it.
function createSurfaceProgress(ids) {
  return createProgressBlock(ids);
}

// --- Job progress ----------------------------------------------------------
//
// A long action -- a day's generation, a regeneration, editorial rounds, a
// cover, a translation -- is one synchronous request that takes minutes. The
// service keeps a record of where it is (`/api/moderation/jobs/*`), and the
// console polls that record next to the request it is waiting for. What is
// drawn is a stage in words, an estimated percent (the service caps it below
// the end of the current stage; the console adds "≈") and the remaining
// time; when the request itself is lost to a proxy, the poll still sees the
// job finish and the result it carries.

const JOB_POLL_MS = 2000;

// One labelled progress block: `<p>` for the words, `<progress>` for the
// bar, an optional line for percent and remaining time. `value` of null makes
// the bar indeterminate; `state` colours the block when the work is over.
function createProgressBlock(ids) {
  const block = document.getElementById(ids.block);
  const label = document.getElementById(ids.label);
  const bar = document.getElementById(ids.bar);
  const meta = ids.meta ? document.getElementById(ids.meta) : null;
  function show(text, value, max, state, metaText) {
    if (!block) return;
    label.textContent = text;
    if (value === null || value === undefined) {
      bar.removeAttribute("value");
    } else {
      bar.max = Math.max(1, max || 1);
      bar.value = Math.min(value, bar.max);
    }
    if (meta) meta.textContent = metaText || "";
    block.classList.toggle("is-done", state === "done");
    block.classList.toggle("is-failed", state === "failed");
    block.hidden = false;
  }
  function hide() {
    if (!block) return;
    block.hidden = true;
    label.textContent = "";
    if (meta) meta.textContent = "";
    block.classList.remove("is-done", "is-failed");
  }
  function outcome() {
    if (!block || block.hidden) return null;
    return {
      text: label.textContent,
      state: block.classList.contains("is-failed") ? "failed" : "done",
    };
  }
  return { show: show, hide: hide, outcome: outcome };
}

function formatJobEta(seconds) {
  const value = Math.max(0, Number(seconds) || 0);
  if (value >= 90) return t("jobs.etaMinutes", { minutes: Math.round(value / 60) });
  return t("jobs.etaSeconds", { seconds: Math.max(5, Math.round(value / 5) * 5) });
}

function formatJobElapsed(seconds) {
  const value = Math.max(0, Number(seconds) || 0);
  if (value >= 90) return t("jobs.elapsedMinutes", { minutes: Math.round(value / 60) });
  return t("jobs.elapsedSeconds", { seconds: Math.round(value) });
}

// The words for one snapshot of a job, as the label and the meta line.
function describeJob(job) {
  if (!job) return { text: t("jobs.starting"), meta: "" };
  if (job.status === "done") {
    return { text: t("jobs.done"), meta: formatJobElapsed(job.elapsed_seconds) };
  }
  if (job.status === "failed") {
    return { text: t("jobs.failed", { error: job.error || "" }), meta: "" };
  }
  const stage = job.stage ? t("jobs.stage." + job.stage) : t("jobs.starting");
  const parts = [stage];
  if (job.rounds > 0 && job.round > 0 && job.stage === "review") {
    parts.push(t("jobs.round", { round: job.round, rounds: job.rounds }));
  }
  parts.push(t("jobs.step", { index: Math.min(job.stage_index + 1, job.stage_total), total: job.stage_total }));
  return {
    text: parts.join(" · "),
    meta: t("jobs.percent", { percent: job.percent }) + " · " + formatJobEta(job.eta_seconds),
  };
}

// Watches one job and draws it into `view` (a progress block). `kind` and
// `entityKey` name the job; a generation has no key the console knows before
// it starts, so it is found through the active list by kind instead.
function createJobTracker(view) {
  let timer = null;
  let current = null;
  let terminal = null;
  let resolveTerminal = null;
  let paused = false;

  function draw(job) {
    const words = describeJob(job);
    if (!job) {
      view.show(words.text, null, 1, undefined, "");
      return;
    }
    if (job.status === "done" || job.status === "failed") {
      view.show(words.text, 100, 100, job.status, words.meta);
      return;
    }
    view.show(words.text, job.percent, 100, undefined, words.meta);
  }

  function stopTimer() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function settle(job) {
    stopTimer();
    terminal = job;
    draw(job);
    if (resolveTerminal) {
      const done = resolveTerminal;
      resolveTerminal = null;
      done(job);
    }
  }

  async function read() {
    if (!current) return null;
    if (current.entityKey) {
      return apiFetch(
        "/api/moderation/jobs/" + encodeURIComponent(current.kind) + "/" + current.entityKey,
      );
    }
    const data = await apiFetch("/api/moderation/jobs/active?kind=" + encodeURIComponent(current.kind));
    const job = (data.jobs || [])[0] || null;
    if (job) current.entityKey = job.entity_key;
    return job;
  }

  async function tick() {
    timer = null;
    if (!current || terminal) return;
    if (document.hidden) {
      paused = true;
      return;
    }
    try {
      const job = await read();
      if (!current || terminal) return;
      if (job && (job.status === "done" || job.status === "failed")) {
        settle(job);
        return;
      }
      draw(job);
    } catch (error) {
      // A 404 before the service registered the job, or a blip: the next
      // poll answers. A dead session has been announced by `apiFetch`.
      if (error && error.status === 401) {
        settle(null);
        return;
      }
    }
    timer = setTimeout(tick, JOB_POLL_MS);
  }

  function resume() {
    if (paused && current && !terminal && !timer) {
      paused = false;
      tick();
    }
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) resume(); });

  return {
    // Start watching; the first poll goes out after one interval, which
    // gives the request time to reach the service and open the job.
    watch: function (kind, entityKey) {
      stopTimer();
      current = { kind: kind, entityKey: entityKey || "" };
      terminal = null;
      paused = false;
      draw(null);
      timer = setTimeout(tick, JOB_POLL_MS);
      return this;
    },
    // The request came back (or failed): read the record once more so the
    // block shows how the job actually ended, and stop polling. A request
    // that failed on the wire while the job is still running keeps polling
    // and resolves when the service says the job is over.
    finish: async function (requestFailed) {
      if (!current) return null;
      if (terminal) return terminal;
      stopTimer();
      let job = null;
      try {
        job = await read();
      } catch (_) {
        job = null;
      }
      if (job && (job.status === "done" || job.status === "failed")) {
        settle(job);
        return job;
      }
      if (requestFailed && job && (job.status === "running" || job.status === "pending")) {
        return new Promise((resolve) => {
          resolveTerminal = resolve;
          timer = setTimeout(tick, JOB_POLL_MS);
        });
      }
      // No record (the job never opened, or answered before the first
      // poll): the request's own outcome is the truth, and the block is
      // cleared rather than left saying "starting".
      current = null;
      view.hide();
      return null;
    },
    // A job started without a key (the day's generation) learns it from
    // the response: `finish` then reads the record by key, which the active
    // list no longer lists once the job is over.
    setKey: function (entityKey) {
      if (current && entityKey && !current.entityKey) current.entityKey = String(entityKey);
    },
    fail: function (message) {
      stopTimer();
      current = null;
      view.show(t("jobs.failed", { error: message || "" }), 100, 100, "failed", "");
    },
    clear: function () {
      stopTimer();
      current = null;
      terminal = null;
      view.hide();
    },
  };
}

function createSurfacePanel(entityKind, ids) {
  const panel = {
    entityKind: entityKind,
    entityKey: null,
    entries: [],
    adaptation: null,
    list: document.getElementById(ids.list),
    status: document.getElementById(ids.status),
    bulkAt: document.getElementById(ids.bulkAt),
    progress: createSurfaceProgress({
      block: ids.progress, label: ids.progressLabel, bar: ids.progressBar,
    }),
  };
  let pollTimer = null;
  // The material whose automatic adaptation this view has watched run.
  // A finish line is drawn only for a job the view saw in progress: a
  // material opened long after its adaptation ended shows its versions,
  // not a stale "done".
  let watchedKey = "";
  // Set by a manual "Adapt" right before the reload that follows it, so
  // the line saying how that call ended survives the reload's redraw.
  let keepNotice = false;
  // One request at a time per panel. A click that lands while the previous
  // one is still in flight used to send a second POST -- and a second
  // message into the channel, which nothing can take back.
  let busy = false;

  function setBusy(value) {
    busy = value;
    // «Все владельцы (обзор)» reads the rows and sends nothing: under «all»
    // the server would still carry «опубликовать везде» to the owner's
    // channels, where a message cannot be taken back. Nor does a panel whose
    // service switch is not known to be on: `reloadOwnedViews` used to open
    // the material before the channel list that reports SURFACES_ENABLED, and
    // the rows drawn in between kept live buttons after the switch came back
    // off -- the server's manual send does not check it.
    const locked = value || ownerScopeIsAll() || surfacesEnabled !== true;
    if (panel.list) {
      panel.list.setAttribute("aria-busy", value ? "true" : "false");
      panel.list.querySelectorAll("button").forEach((button) => { button.disabled = locked; });
    }
    [ids.publishAll, ids.scheduleAll].forEach((id) => {
      const button = document.getElementById(id);
      if (button) button.disabled = locked || !materialPublishable();
    });
  }

  // Defence in depth, as for the overview: a click that reaches an action
  // while the switch is off or not reported yet sends nothing.
  function refusedBySwitch() {
    if (surfacesEnabled === true) return false;
    setStatus(t(surfacesEnabled === false ? "surfaces.off" : "surfaces.switchUnknown"));
    return true;
  }

  // The line under the rows says why their buttons are off -- the overview,
  // or a switch the service has not reported -- and goes back to the hint
  // once neither holds. Only a line written here is replaced: the outcome of
  // an action stays.
  function explainLock() {
    const locks = [t("owner.singleOnly"), t("surfaces.switchUnknown")];
    if (ownerScopeIsAll()) setStatus(locks[0]);
    else if (surfacesEnabled === null && panel.entries.length) setStatus(locks[1]);
    else if (panel.status && locks.includes(panel.status.textContent)) setStatus(t("surfaces.hint"));
  }

  // The editorial gate, mirrored on the client: nothing goes to a channel
  // until the desk has approved it. The server enforces the same rule; the
  // mirror is here so the button is not drawn as a live, primary action on
  // a draft that is still awaiting moderation.
  function materialPublishable() {
    return panel.materialState === null || panel.materialState === undefined
      || panel.materialState === "approved" || panel.materialState === "published";
  }

  function setStatus(text) {
    if (panel.status) panel.status.textContent = text;
  }

  function stopPolling() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function adaptationLabel(job, surfaceName) {
    return job.current_surface || surfaceName || "";
  }

  // Draws the automatic adaptation the API reported for the material on
  // screen: a determinate bar while it runs, a coloured line once it is
  // over, nothing at all when the job is older than this view.
  function renderAdaptation() {
    const job = panel.adaptation;
    if (!job || !panel.entityKey || job.entity_key !== panel.entityKey) {
      if (keepNotice) keepNotice = false;
      else panel.progress.hide();
      return;
    }
    const active = job.status === "pending" || job.status === "running";
    if (active) {
      watchedKey = job.entity_key;
      openExpansion(ids.panel);
    }
    if (job.status === "pending") {
      panel.progress.show(t("surfaces.autoAdaptPending", { total: job.total }), 0, job.total);
    } else if (job.status === "running") {
      panel.progress.show(
        t("surfaces.autoAdaptRunning", {
          surface: adaptationLabel(job), done: job.done + 1, total: job.total,
        }),
        job.done,
        job.total,
      );
    } else if (watchedKey !== job.entity_key) {
      if (keepNotice) keepNotice = false;
      else panel.progress.hide();
    } else {
      const failed = Object.keys(job.errors || {}).length;
      if (failed) {
        panel.progress.show(
          t("surfaces.autoAdaptFailed", { failed: failed, total: job.total }),
          job.total, job.total, "failed",
        );
      } else {
        panel.progress.show(
          t("surfaces.autoAdaptDone", { done: job.done, total: job.total }),
          job.total, job.total, "done",
        );
      }
    }
    if (job.status === "pending" || job.status === "running") {
      stopPolling();
      const key = panel.entityKey;
      pollTimer = setTimeout(() => {
        pollTimer = null;
        if (panel.entityKey === key) load(key);
      }, SURFACE_ADAPT_POLL_MS);
    }
  }

  function render() {
    if (!panel.list) return;
    panel.list.replaceChildren();
    // Only a switch the service reported off is said to be off (`null`:
    // not reported yet, see `surfacesEnabled`).
    const switchedOff = surfacesEnabled === false;
    refreshSurfacePanelState(
      ids.stateLine, ids.panel, panel.entries,
      switchedOff ? t("surfaces.off") : (panel.entries.length ? "" : t("surfaces.none")),
    );
    if (switchedOff) {
      const note = document.createElement("p");
      note.className = "provider-hint";
      note.textContent = t("surfaces.off");
      panel.list.append(note);
      // «Опубликовать везде» sits outside the list and used to stay live here.
      setBusy(busy);
      return;
    }
    if (!panel.entries.length) {
      const note = document.createElement("p");
      note.className = "provider-hint";
      note.textContent = t("surfaces.none");
      panel.list.append(note);
      setBusy(busy);
      return;
    }

    const publishable = materialPublishable();
    if (!publishable) {
      const note = document.createElement("p");
      note.className = "provider-hint";
      note.textContent = t("surfaces.needsApproval");
      panel.list.append(note);
    }

    panel.entries.forEach((entry) => {
      const row = document.createElement("div");
      row.className = "surface-row";

      const head = document.createElement("div");
      head.className = "surface-row-head";
      const kind = document.createElement("span");
      kind.className = "surface-kind";
      kind.textContent = surfaceKindTitle(entry);
      const name = document.createElement("span");
      name.className = "surface-name";
      name.textContent = entry.title;
      const badge = document.createElement("span");
      badge.className = "surface-badge is-" + entry.state;
      badge.textContent = surfaceStateLabel(entry);
      head.append(kind, name, badge);
      if (entry.external_url) {
        const link = document.createElement("a");
        link.href = entry.external_url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = entry.external_url;
        head.append(link);
      }
      row.append(head);

      const meta = document.createElement("p");
      meta.className = "surface-meta";
      const version = surfaceVersionLabel(entry);
      // A pull surface cannot promise a minute, and this row is the only
      // place a moderator would find that out before it matters.
      meta.textContent = entry.delivery === "pull"
        ? version + " · " + t("surfaces.pullNote")
        : version;
      if (entry.stale) {
        // The site text changed after this version was made; "Adapt"
        // rewrites it from the current text.
        const stale = document.createElement("span");
        stale.className = "surface-counter is-over";
        stale.textContent = " · " + t("surfaces.stale");
        meta.append(stale);
      }
      // The limit used to be discovered at send time -- for a scheduled
      // publication, days later. The row knows the text and the budget now.
      const limit = Number(entry.adapt_budget || entry.body_limit || 0);
      const length = String(entry.effective_body || "").length;
      if (limit > 0 && length > 0) {
        const counter = document.createElement("span");
        counter.className = "surface-counter" + (length > limit ? " is-over" : "");
        counter.textContent = " · " + t("surfaces.counter", { count: length, limit: limit });
        meta.append(counter);
      }
      row.append(meta);

      if (entry.last_error) {
        const error = document.createElement("p");
        error.className = "surface-error";
        error.textContent = entry.last_error;
        row.append(error);
      }
      // The automatic adaptation could not write this row's version; the
      // row still carries the inherited text and the "Adapt" button.
      if (entry.adapt_error) {
        const error = document.createElement("p");
        error.className = "surface-error";
        error.textContent = t("surfaces.adaptError", { detail: entry.adapt_error });
        row.append(error);
      }

      const actions = document.createElement("div");
      actions.className = "surface-row-actions";
      const available = new Set(entry.actions || []);
      const buttons = [
        ["adapt", "surfaces.adapt"],
        ["edit", "surfaces.edit"],
        ["publish", "surfaces.publish"],
        ["unschedule", "surfaces.unschedule"],
        ["retract", "surfaces.retract"],
      ];
      buttons.forEach((pair) => {
        const action = pair[0];
        if (!available.has(action)) return;
        if (action === "publish" && !publishable) return;
        const button = document.createElement("button");
        button.type = "button";
        button.className = action === "publish" ? "btn approve" : "btn";
        // On a published row "publish" replaces the message in the channel,
        // and the label says so before the confirmation does.
        const labelKey = action === "publish" && entry.state === "published"
          ? "surfaces.republish"
          : pair[1];
        button.textContent = t(labelKey);
        // The visible text stays short; the surface the button acts on is
        // in the tooltip and in what a screen reader announces. Adapting
        // or editing a surface that carries another's version changes that
        // shared version, and the tooltip names both ends.
        const shared = entry.shared_from && (action === "adapt" || action === "edit");
        const bound = shared
          ? t("surfaces.actionForShared", {
              action: t(labelKey),
              holder: surfaceLabel(entry.shared_from),
              surface: surfaceLabel(entry),
            })
          : t("surfaces.actionFor", { action: t(labelKey), surface: surfaceLabel(entry) });
        button.title = bound;
        button.setAttribute("aria-label", bound);
        button.addEventListener("click", () => run(entry, action));
        actions.append(button);
      });
      row.append(actions);
      panel.list.append(row);
    });
    // `busy` as it is, not false: a redraw that lands while a send is in
    // flight (`redraw`, the adaptation poll) must not open the buttons for
    // a second one. `run` and `publishAll` clear it when they end.
    setBusy(busy);
  }

  // `loadSurfaceAccounts` calls this once it learns the switch.
  function redraw() {
    render();
    explainLock();
  }

  async function load(entityKey, materialState) {
    if (entityKey !== panel.entityKey) {
      stopPolling();
      panel.adaptation = null;
    }
    panel.entityKey = entityKey || null;
    panel.materialState = materialState === undefined ? null : materialState;
    if (!entityKey || !isModeratorAuthorized) {
      panel.entries = [];
      panel.adaptation = null;
      render();
      renderAdaptation();
      return;
    }
    try {
      const payload = await apiFetch(
        "/api/moderation/" + encodeURIComponent(entityKey)
          + "/surfaces?entity_kind=" + encodeURIComponent(entityKind),
      );
      // A slower answer for a material that is no longer on screen must
      // not overwrite the one that is.
      if (panel.entityKey !== entityKey) return;
      panel.entries = payload.surfaces || [];
      panel.adaptation = payload.adaptation || null;
      render();
      renderAdaptation();
      explainLock();
    } catch (error) {
      if (panel.entityKey !== entityKey) return;
      panel.entries = [];
      render();
      setStatus(error.message);
    }
  }

  // The row whose version this row publishes: itself, unless the version
  // is shared -- then the holder, which is where adapting and editing go.
  function versionHolder(entry) {
    if (!entry.shared_from) return entry;
    return panel.entries.find((other) => other.surface_id === entry.shared_from.surface_id) || entry;
  }

  async function run(entry, action) {
    if (!panel.entityKey) return;
    if (ownerScopeIsAll()) {
      setStatus(t("owner.singleOnly"));
      return;
    }
    if (refusedBySwitch()) return;
    const base = "/api/moderation/" + encodeURIComponent(panel.entityKey) + "/surfaces";
    const surface = surfaceLabel(entry);

    if (action === "edit") {
      openSurfaceEditor(panel, versionHolder(entry));
      return;
    }
    // Publishing reaches subscribers and a retraction is bounded by the
    // surface's own window, so both ask first. The generation buttons do not:
    // they change a draft nobody outside the desk has seen. A republication
    // is a publication with one more consequence -- the old message goes --
    // and the question says that too.
    if (action === "publish"
      && !window.confirm(t(
        entry.state === "published" ? "surfaces.confirmRepublish" : "surfaces.confirmPublish",
        { title: surface },
      ))) {
      return;
    }
    if (action === "retract"
      && !window.confirm(t("surfaces.confirmRetract", { title: surface }))) {
      return;
    }

    if (busy) return;
    setBusy(true);
    const holder = action === "adapt" ? versionHolder(entry) : entry;
    setStatus(t(action === "adapt" ? "surfaces.adaptingFor" : "surfaces.workingFor", {
      surface: surfaceLabel(holder),
    }));
    if (action === "adapt") {
      // A single adaptation has no sub-steps to count, so the bar is
      // indeterminate; it turns into a coloured line when the call ends.
      panel.progress.show(t("surfaces.adaptingFor", { surface: surfaceLabel(holder) }), null);
    }
    try {
      if (action === "adapt") {
        await apiFetch(base + "/" + encodeURIComponent(holder.surface_id) + "/adapt", {
          method: "POST",
          body: JSON.stringify({ entity_kind: entityKind }),
        });
        panel.progress.show(t("surfaces.adaptDone", { surface: surfaceLabel(holder) }), 1, 1, "done");
        keepNotice = true;
      } else if (action === "publish") {
        // One id per click: a retried request with the same id is answered
        // from the server's memory instead of sent to the channel again.
        await apiFetch(base + "/publish", {
          method: "POST",
          body: JSON.stringify({
            entity_kind: entityKind,
            surface_ids: [entry.surface_id],
            request_id: "web-surface-publish-" + Date.now(),
          }),
        });
      } else if (action === "unschedule" || action === "retract") {
        await apiFetch(
          base + "/" + encodeURIComponent(entry.surface_id) + "/" + action,
          { method: "POST", body: JSON.stringify({ entity_kind: entityKind }) },
        );
      }
      setStatus(t("surfaces.hint"));
    } catch (error) {
      if (action === "adapt") {
        panel.progress.show(
          t("surfaces.adaptFailed", { surface: surfaceLabel(holder), detail: error.message }),
          1, 1, "failed",
        );
        keepNotice = true;
      }
      setStatus(surface + ": " + error.message);
    }
    try {
      await load(panel.entityKey, panel.materialState);
    } finally {
      setBusy(false);
    }
  }

  async function publishAll(scheduled) {
    if (!panel.entityKey || !panel.entries.length || busy) return;
    if (ownerScopeIsAll()) {
      setStatus(t("owner.singleOnly"));
      return;
    }
    if (refusedBySwitch()) return;
    if (!materialPublishable()) {
      setStatus(t("surfaces.needsApproval"));
      return;
    }
    const publishAt = scheduled && panel.bulkAt ? panel.bulkAt.value : "";
    if (scheduled && !publishAt) {
      setStatus(t("schedule.missingValue"));
      return;
    }
    if (!scheduled && !window.confirm(
      t("surfaces.confirmPublishAll", {
        count: panel.entries.length,
        surfaces: panel.entries.map(surfaceLabel).join(", "),
      }),
    )) {
      return;
    }
    setBusy(true);
    setStatus(t("surfaces.working"));
    const body = {
      entity_kind: entityKind,
      surface_ids: [],
      request_id: "web-surface-publish-all-" + Date.now(),
    };
    if (publishAt) body.publish_at = publishAt;
    try {
      await apiFetch(
        "/api/moderation/" + encodeURIComponent(panel.entityKey) + "/surfaces/publish",
        { method: "POST", body: JSON.stringify(body) },
      );
      setStatus(t("surfaces.hint"));
    } catch (error) {
      setStatus(error.message);
    }
    try {
      await load(panel.entityKey, panel.materialState);
    } finally {
      setBusy(false);
    }
  }

  const publishAllBtn = document.getElementById(ids.publishAll);
  if (publishAllBtn) publishAllBtn.addEventListener("click", () => publishAll(false));
  const scheduleAllBtn = document.getElementById(ids.scheduleAll);
  if (scheduleAllBtn) scheduleAllBtn.addEventListener("click", () => publishAll(true));

  panel.load = load;
  panel.run = run;
  panel.render = render;
  panel.redraw = redraw;
  panel.setStatus = setStatus;
  return panel;
}

const postSurfaces = createSurfacePanel("post", {
  list: "surfaceList",
  status: "surfaceStatus",
  bulkAt: "surfaceBulkAt",
  progress: "surfaceProgress",
  progressLabel: "surfaceProgressLabel",
  progressBar: "surfaceProgressBar",
  panel: "deskSurfacesPanel",
  stateLine: "deskSurfacesState",
  publishAll: "surfacePublishAllBtn",
  scheduleAll: "surfaceScheduleAllBtn",
});
const digestSurfaces = createSurfacePanel("digest", {
  list: "digestSurfaceList",
  status: "digestSurfaceStatus",
  bulkAt: "digestSurfaceBulkAt",
  progress: "digestSurfaceProgress",
  progressLabel: "digestSurfaceProgressLabel",
  progressBar: "digestSurfaceProgressBar",
  panel: "digestSurfacesPanel",
  stateLine: "digestSurfacesState",
  publishAll: "digestSurfacePublishAllBtn",
  scheduleAll: "digestSurfaceScheduleAllBtn",
});
const surfacePanels = [postSurfaces, digestSurfaces];

// After credentials change, every panel that shows a material re-reads it.
async function reloadSurfacePanels() {
  for (const panel of surfacePanels) {
    if (panel.entityKey) await panel.load(panel.entityKey, panel.materialState);
  }
}

function updateSurfaceCounter() {
  if (!surfaceEditContext) return;
  const entry = surfaceEditContext.entry;
  const limit = entry.adapt_budget || entry.body_limit || 0;
  const count = surfaceEditBody.value.length;
  const over = limit > 0 && count > limit;
  surfaceEditCounter.textContent = t(over ? "surfaces.counterOver" : "surfaces.counter", {
    count: count,
    limit: limit,
  });
  surfaceEditCounter.classList.toggle("is-over", over);
  surfaceEditCounter.classList.remove("is-error");
}

function fillSurfaceEditor(entry) {
  const surface = surfaceLabel(entry);
  surfaceEditTitle.textContent = t("surfaces.editTitleFor", { surface });
  const panel = surfaceEditContext.panel;
  const followers = panel.entries
    .filter((other) => other.shared_from && other.shared_from.surface_id === entry.surface_id)
    .map(surfaceLabel);
  surfaceEditLede.textContent = followers.length
    ? t("surfaces.editLedeShared", { limit: entry.adapt_budget || entry.body_limit, surfaces: followers.join(", ") })
    : t("surfaces.editLede", { limit: entry.adapt_budget || entry.body_limit });
  surfaceEditBody.value = entry.override_body || entry.effective_body || "";
  const messenger = entry.kind === "telegram" || entry.kind === "max";
  const canReview = messenger && Boolean(entry.has_override);
  if (surfaceEditReviewGroup) surfaceEditReviewGroup.classList.toggle("hidden", !canReview);
  if (surfaceEditReview) {
    if (canReview) {
      renderEditorialReview(surfaceEditReview, entry.editorial_review, {});
    } else {
      surfaceEditReview.replaceChildren();
    }
  }
  if (surfaceReviewStatus) surfaceReviewStatus.textContent = t("surfaces.reviewHint");
  updateSurfaceCounter();
}

// The dialog's own bar: indeterminate while the adaptation runs, a
// coloured line when it ends, hidden again when the dialog is reopened.
const surfaceEditProgress = createSurfaceProgress({
  block: "surfaceEditProgress",
  label: "surfaceEditProgressLabel",
  bar: "surfaceEditProgressBar",
  meta: "surfaceEditProgressMeta",
});
const surfaceEditJobs = createJobTracker(surfaceEditProgress);
const deskJobs = createJobTracker(createProgressBlock({
  block: "deskProgress", label: "deskProgressLabel", bar: "deskProgressBar", meta: "deskProgressMeta",
}));
const digestJobs = createJobTracker(createProgressBlock({
  block: "digestProgress", label: "digestProgressLabel", bar: "digestProgressBar", meta: "digestProgressMeta",
}));
const generateJobs = createJobTracker(createProgressBlock({
  block: "generateProgress", label: "generateProgressLabel", bar: "generateProgressBar", meta: "generateProgressMeta",
}));

// Which job a desk action opens on the service, by the action's name; the
// digest desk prefixes its own. Actions not listed are quick and draw no bar.
const DESK_JOB_KINDS = {
  regenerate: "regenerate",
  regenerate_image: "regenerate_image",
  regenerate_translation: "regenerate_translation",
  review: "review",
};

// Runs `work` (the request) with `tracker` watching the job it opens. A
// request lost on the wire while the job goes on is followed to its end;
// `onRecovered` then loads what the job produced, and the caller gets null
// instead of the response it never received.
async function trackJob(tracker, kind, entityKey, work, onRecovered, keyFromResult) {
  tracker.watch(kind, entityKey);
  try {
    const result = await work();
    if (keyFromResult && result) tracker.setKey(keyFromResult(result));
    await tracker.finish(false);
    return result;
  } catch (error) {
    if (error && error.status === 0) {
      const job = await tracker.finish(true);
      if (job && job.status === "done") {
        if (onRecovered) await onRecovered(job);
        showToast(t("jobs.recovered"), "info");
        return null;
      }
      if (job && job.status === "failed") {
        throw new ApiError(0, job.error || error.message, {});
      }
    } else {
      tracker.fail(error.message);
    }
    throw error;
  }
}

function openSurfaceEditor(panel, entry) {
  surfaceEditContext = { panel: panel, entry: entry };
  surfaceEditProgress.hide();
  fillSurfaceEditor(entry);
  surfaceEditDialog.showModal();
}

async function saveSurfaceVersion(body) {
  if (!surfaceEditContext || !surfaceEditContext.panel.entityKey) return;
  const panel = surfaceEditContext.panel;
  const entry = surfaceEditContext.entry;
  const path = "/api/moderation/" + encodeURIComponent(panel.entityKey)
    + "/surfaces/" + encodeURIComponent(entry.surface_id) + "/content";
  try {
    await apiFetch(path, {
      method: "PUT",
      body: JSON.stringify({ entity_kind: panel.entityKind, body: body }),
    });
    surfaceEditDialog.close();
    panel.setStatus(t(body ? "surfaces.savedFor" : "surfaces.clearedFor", { surface: surfaceLabel(entry) }));
    await panel.load(panel.entityKey, panel.materialState);
  } catch (error) {
    // Shown where the moderator is looking -- under the field -- and on the
    // panel behind the dialog, so a refused save is not mistaken for a
    // saved one once the dialog closes.
    surfaceEditCounter.textContent = error.message;
    surfaceEditCounter.classList.add("is-error");
    panel.setStatus(surfaceLabel(entry) + ": " + error.message);
  }
}

// Kept as plain names for the callers that predate the panels.
function loadSurfaces(draftId, state) {
  return postSurfaces.load(draftId, state);
}

function loadDigestSurfaces(digestKey, state) {
  return digestSurfaces.load(digestKey, state);
}

// `digest_id` -- the key everything outside `weekly_summaries` files a digest
// under, and the one a week has per owner (`owner-digest-v1`). The week is what
// a person reads; the key is what the surfaces speak.
function digestEntityKey(item) {
  return (item && (item.digest_id || item.week_key)) || "";
}

// The digest on screen, found by its identity rather than by its week.
function selectedDigest() {
  if (!selectedDigestId) return null;
  return digestWeeks.find((item) => digestEntityKey(item) === selectedDigestId) || null;
}

// --- Surface credentials (administrator only) ---------------------------

function renderSurfaceAccounts() {
  const box = document.getElementById("surfaceAccounts");
  if (!box) return;
  box.replaceChildren();
  surfaceAccounts.forEach((account) => {
    const row = document.createElement("div");
    row.className = "surface-row";

    const head = document.createElement("div");
    head.className = "surface-row-head";
    const name = document.createElement("span");
    name.className = "surface-name";
    name.textContent = account.title + " · " + account.kind;
    const badge = document.createElement("span");
    const statusKey = {
      ok: "surfaces.statusOk",
      failed: "surfaces.statusFailed",
    }[account.status] || "surfaces.statusUnverified";
    badge.className = account.status === "ok"
      ? "surface-badge is-published"
      : account.status === "failed"
        ? "surface-badge is-failed"
        : "surface-badge";
    badge.textContent = t(statusKey);
    head.append(name, badge);
    if (!account.enabled) {
      const off = document.createElement("span");
      off.className = "surface-badge";
      off.textContent = t("surfaces.disabledBadge");
      head.append(off);
    }
    row.append(head);

    if (account.status_detail) {
      const detail = document.createElement("p");
      detail.className = "surface-meta";
      detail.textContent = account.status_detail;
      row.append(detail);
    }
    if (account.feed_url) {
      const feed = document.createElement("p");
      feed.className = "surface-meta";
      feed.textContent = t("surfaces.feedUrl", { url: account.feed_url });
      row.append(feed);
    }

    const actions = document.createElement("div");
    actions.className = "surface-row-actions";
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "btn";
    edit.textContent = t("surfaces.configure");
    edit.addEventListener("click", () => openSurfaceAccountDialog(account.kind, account));
    actions.append(edit);
    // A moderator's MAX or Telegram channel has a public page of what went
    // out in it (`channel-showcase-v1`); the list says only whether it has
    // one, and the dialog reads its address behind the named-person gate.
    if (account.showcase_eligible) {
      const showcase = document.createElement("button");
      showcase.type = "button";
      showcase.className = "btn";
      showcase.textContent = t("channelShowcase.open");
      showcase.addEventListener("click", () => openChannelShowcaseDialog(account));
      actions.append(showcase);
    }
    row.append(actions);
    box.append(row);
  });
}

function surfaceStorageMessage() {
  // The server's own wording names the setting but not the cure, and it is
  // English inside an otherwise Russian console. Wrap it rather than show
  // it raw -- the operator needs to know what to do, not only what failed.
  return surfaceStorageProblem === "unloaded"
    ? t("surfaces.storageUnknown")
    : t("surfaces.storageBlocked", { reason: surfaceStorageProblem });
}

function renderSurfaceStorageState() {
  // Credentials are sealed with SURFACE_SECRET_KEY. Without a usable one the
  // form cannot save anything, and the failure used to arrive as a network
  // error after the token had already been typed. Say so first, and take the
  // Add button away rather than letting it lead nowhere.
  const addBtn = document.getElementById("surfaceAddBtn");
  // Under the overview there is no owner to add a channel for. Not red: it
  // is not a failure, and the storage state of nobody is not known anyway.
  if (ownerScopeIsAll()) {
    if (addBtn) addBtn.disabled = true;
    if (surfaceAdminHint) {
      surfaceAdminHint.textContent = t("owner.singleOnly");
      surfaceAdminHint.classList.toggle("surface-error", false);
    }
    return;
  }
  const blocked = Boolean(surfaceStorageProblem);
  if (addBtn) addBtn.disabled = blocked;
  if (surfaceAdminHint) {
    surfaceAdminHint.textContent = blocked ? surfaceStorageMessage() : "";
    surfaceAdminHint.classList.toggle("surface-error", blocked);
  }
}

function openSurfaceAccountDialog(kind, account) {
  const spec = surfaceKinds.find((entry) => entry.kind === kind);
  if (!spec) return;
  // Guarded here as well as on the button. A disabled button is a hint, not
  // a rule: it renders enabled until the first load returns, and this is the
  // only check that holds if that load never happens.
  if (ownerScopeIsAll()) {
    renderSurfaceStorageState();
    return;
  }
  if (surfaceStorageProblem) {
    surfaceAdminHint.textContent = surfaceStorageMessage();
    surfaceAdminHint.classList.add("surface-error");
    return;
  }
  surfaceAccountContext = { kind: kind, account: account || null };
  document.getElementById("surfaceAccountName").value = account ? account.title : "";
  document.getElementById("surfaceAccountEnabled").checked = account ? account.enabled : true;
  surfaceAccountHint.textContent = "";
  surfaceAccountFields.replaceChildren();

  // Which surface is being edited. The title is generic on purpose -- there
  // is one dialog for every kind -- so without this line a Telegram form and
  // a Dzen form are told apart only by their field labels.
  const kindLine = document.getElementById("surfaceAccountKind");
  if (kindLine) {
    kindLine.textContent = currentLanguage === "en" ? spec.title_en : spec.title_ru;
  }

  spec.config_fields.concat(spec.secret_fields).forEach((field) => {
    // One `.auth-field` per control, exactly like the markup of the sign-in
    // dialog: that class is what stacks a label above its input. Appending
    // the two as flat siblings leaves them inline and they wrap into each
    // other as soon as a label is longer than the space beside its input.
    const wrapper = document.createElement("div");
    wrapper.className = "auth-field";

    const label = document.createElement("label");
    label.setAttribute("for", "surfaceField_" + field.name);
    label.textContent = currentLanguage === "en" ? field.label_en : field.label_ru;

    const input = document.createElement("input");
    input.className = "auth-input";
    input.id = "surfaceField_" + field.name;
    input.dataset.fieldName = field.name;
    input.dataset.secret = String(field.secret);
    // A secret is never sent to the browser, so the field starts empty and
    // an empty field means "keep what is stored" rather than "erase it".
    input.type = field.secret ? "password" : "text";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.maxLength = field.secret ? FIELD_LIMITS.surfaceSecret : FIELD_LIMITS.surfaceConfig;
    input.placeholder = field.placeholder || "";
    if (!field.secret && account) {
      input.value = (account.config || {})[field.name] || "";
    }
    wrapper.append(label, input);

    if (field.secret && account && account.secret_hint) {
      const hint = document.createElement("p");
      hint.className = "auth-hint";
      hint.textContent = t("surfaces.secretStored", { hint: account.secret_hint });
      wrapper.append(hint);
    }
    surfaceAccountFields.append(wrapper);
  });

  document.getElementById("surfaceAccountDeleteBtn").classList.toggle("hidden", !account);
  document.getElementById("surfaceAccountCheckBtn").classList.toggle("hidden", !account);
  surfaceAccountDialog.showModal();
}

function collectSurfaceAccountForm() {
  const config = {};
  const secrets = {};
  surfaceAccountFields.querySelectorAll("input[data-field-name]").forEach((input) => {
    const value = input.value.trim();
    if (input.dataset.secret === "true") {
      if (value) secrets[input.dataset.fieldName] = value;
    } else {
      config[input.dataset.fieldName] = value;
    }
  });
  const payload = {
    kind: surfaceAccountContext.kind,
    title: document.getElementById("surfaceAccountName").value.trim(),
    enabled: document.getElementById("surfaceAccountEnabled").checked,
    config: config,
  };
  // Omitted entirely rather than sent empty: the API reads a missing
  // `secrets` as "leave the stored credential alone".
  if (Object.keys(secrets).length) payload.secrets = secrets;
  return payload;
}

// --- The showcase of a channel (channel-showcase-v1) ---------------------
//
// A moderator's MAX or Telegram channel has a public page of what went out in
// it, read by a link that carries a token (`app/channel_showcase.py`). The
// dialog shows the link, copies it, changes the name in the address, closes
// the showcase and issues a new link. The token is the key and the name is
// decoration: a new name keeps every link sent so far, while a new token and
// a closed showcase do not -- so those two ask first, naming the channel and
// the consequence (guide §1.2). The address is shown only here, behind the
// named-person gate of `/showcase`; the channel list says only whether a
// channel has one (`showcase_eligible`).

// `SLUG_PATTERN` of `app/channel_showcase.py`, so a bad name is refused
// before the round trip; the service stays the authority.
const CHANNEL_SHOWCASE_SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$/;

const channelShowcaseDialog = document.getElementById("channelShowcaseDialog");
const channelShowcaseForm = document.getElementById("channelShowcaseForm");
const channelShowcaseChannel = document.getElementById("channelShowcaseChannel");
const channelShowcaseUrl = document.getElementById("channelShowcaseUrl");
const channelShowcaseCopyBtn = document.getElementById("channelShowcaseCopyBtn");
const channelShowcaseOpenLink = document.getElementById("channelShowcaseOpenLink");
const channelShowcaseSlug = document.getElementById("channelShowcaseSlug");
const channelShowcaseEnabled = document.getElementById("channelShowcaseEnabled");
const channelShowcaseHint = document.getElementById("channelShowcaseHint");
const channelShowcaseSaveBtn = document.getElementById("channelShowcaseSaveBtn");
const channelShowcaseRotateBtn = document.getElementById("channelShowcaseRotateBtn");

// The channel the dialog is open for and the showcase as the service last
// described it; `null` while the dialog is closed. An answer that arrives for
// a context that has gone -- the dialog closed, reopened, the owner switched
// -- is dropped rather than drawn over somebody else's channel.
let channelShowcaseContext = null;

// What is sent: the service trims but does not lowercase, and "Novosti" is a
// name it would take as "novosti" -- not a mistake to point at.
function channelShowcaseSlugValue(raw) {
  return String(raw === null || raw === undefined ? "" : raw).trim().toLowerCase();
}

// «Все владельцы (обзор)» decides nothing (decision 6 of 2026-09-27). The
// overview lists no channels, so the dialog cannot be opened there; one left
// open is closed by `reloadOwnedViews`, and this holds if it is not.
function channelShowcaseReadOnly() {
  return ownerScopeIsAll();
}

function channelShowcasePath(account) {
  return "/api/surfaces/" + encodeURIComponent(account.surface_id) + "/showcase";
}

function channelShowcaseLabel(account) {
  const spec = surfaceKinds.find((entry) => entry.kind === account.kind);
  const kind = spec ? (currentLanguage === "en" ? spec.title_en : spec.title_ru) : account.kind;
  return (kind || "") + " · " + account.title;
}

function channelShowcaseStatus(text) {
  if (channelShowcaseHint) channelShowcaseHint.textContent = text || "";
}

// An edit the service has not seen: the name or the switch.
function channelShowcaseDirty(context) {
  const shown = context && context.showcase;
  if (!shown) return false;
  return channelShowcaseSlugValue(channelShowcaseSlug.value) !== shown.slug
    || Boolean(channelShowcaseEnabled.checked) !== Boolean(shown.enabled);
}

function syncChannelShowcaseControls() {
  const context = channelShowcaseContext;
  const loaded = Boolean(context && context.showcase);
  const busy = Boolean(context && context.busy);
  const locked = !loaded || busy || channelShowcaseReadOnly();
  const dirty = channelShowcaseDirty(context);
  channelShowcaseSlug.disabled = locked;
  channelShowcaseEnabled.disabled = locked;
  // Off while the field shows a refusal: the first edit takes both away
  // (guide §7.2).
  channelShowcaseSaveBtn.disabled = locked || !dirty || Boolean(context && context.slugRefused);
  // A new link redraws the form, and an unsaved edit would silently go with
  // it: the edit is saved (or undone) first.
  channelShowcaseRotateBtn.disabled = locked || dirty;
  const url = loaded ? String(context.showcase.url || "") : "";
  channelShowcaseCopyBtn.disabled = !url || busy;
  channelShowcaseOpenLink.classList.toggle("hidden", !url);
  if (url) channelShowcaseOpenLink.setAttribute("href", url);
}

function renderChannelShowcase(context, showcase) {
  context.showcase = showcase;
  context.slugRefused = false;
  channelShowcaseUrl.textContent = showcase.url || "";
  channelShowcaseSlug.value = showcase.slug || "";
  channelShowcaseEnabled.checked = Boolean(showcase.enabled);
  clearFieldError(channelShowcaseSlug);
  syncChannelShowcaseControls();
}

// What the dialog says about the showcase itself once it is loaded.
function channelShowcaseStateNote(showcase) {
  if (!showcase.url) return t("channelShowcase.noOrigin");
  return showcase.enabled ? "" : t("channelShowcase.closedNote");
}

function channelShowcaseFailure(error) {
  // The service refuses a new token and a switch-off while a message to the
  // channel is being assembled: that message would carry a dead link.
  if (error && error.code === "publication_claimed") return t("channelShowcase.sending");
  return (error && error.message) || String(error);
}

async function openChannelShowcaseDialog(account) {
  if (!account || !account.showcase_eligible || channelShowcaseReadOnly() || !channelShowcaseDialog) return;
  const context = { account: account, showcase: null, busy: true, slugRefused: false };
  channelShowcaseContext = context;
  channelShowcaseChannel.textContent = channelShowcaseLabel(account);
  channelShowcaseUrl.textContent = "";
  channelShowcaseSlug.value = "";
  channelShowcaseEnabled.checked = true;
  clearFieldError(channelShowcaseSlug);
  channelShowcaseStatus(t("channelShowcase.loading"));
  syncChannelShowcaseControls();
  if (!channelShowcaseDialog.open) channelShowcaseDialog.showModal();
  try {
    // The first read creates the showcase, enabled (design D5).
    const showcase = await apiFetch(channelShowcasePath(account));
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    renderChannelShowcase(context, showcase);
    channelShowcaseStatus(channelShowcaseStateNote(showcase));
  } catch (error) {
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    syncChannelShowcaseControls();
    channelShowcaseStatus(t("channelShowcase.loadFailed", { detail: channelShowcaseFailure(error) }));
  }
}

function closeChannelShowcaseDialog() {
  channelShowcaseContext = null;
  if (channelShowcaseDialog && channelShowcaseDialog.open) channelShowcaseDialog.close();
}

async function saveChannelShowcase() {
  const context = channelShowcaseContext;
  if (!context || !context.showcase || context.busy || channelShowcaseReadOnly()) return;
  const slug = channelShowcaseSlugValue(channelShowcaseSlug.value);
  if (!CHANNEL_SHOWCASE_SLUG_PATTERN.test(slug)) {
    context.slugRefused = true;
    setFieldError(channelShowcaseSlug, t("error.showcase_slug_invalid"));
    syncChannelShowcaseControls();
    return;
  }
  const enabled = Boolean(channelShowcaseEnabled.checked);
  // Closing takes every link off the air until the showcase is opened again;
  // the name alone changes no link, so it is saved without a question.
  if (context.showcase.enabled && !enabled
    && !window.confirm(t("channelShowcase.confirmDisable", { title: context.account.title }))) {
    return;
  }
  context.busy = true;
  syncChannelShowcaseControls();
  channelShowcaseStatus(t("channelShowcase.saving"));
  try {
    const showcase = await apiFetch(channelShowcasePath(context.account), {
      method: "PATCH",
      body: JSON.stringify({ slug: slug, enabled: enabled }),
    });
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    renderChannelShowcase(context, showcase);
    channelShowcaseStatus(t(showcase.enabled ? "channelShowcase.saved" : "channelShowcase.savedClosed"));
  } catch (error) {
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    if (error && error.code === "showcase_slug_invalid") {
      context.slugRefused = true;
      setFieldError(channelShowcaseSlug, error.message);
      channelShowcaseStatus("");
    } else {
      channelShowcaseStatus(channelShowcaseFailure(error));
    }
    syncChannelShowcaseControls();
  }
}

async function rotateChannelShowcase() {
  const context = channelShowcaseContext;
  if (!context || !context.showcase || context.busy || channelShowcaseReadOnly()) return;
  if (channelShowcaseDirty(context)) {
    channelShowcaseStatus(t("channelShowcase.saveFirst"));
    return;
  }
  if (!window.confirm(t("channelShowcase.confirmRotate", { title: context.account.title }))) return;
  context.busy = true;
  syncChannelShowcaseControls();
  channelShowcaseStatus(t("channelShowcase.rotating"));
  try {
    const showcase = await apiFetch(channelShowcasePath(context.account) + "/rotate", { method: "POST" });
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    renderChannelShowcase(context, showcase);
    channelShowcaseStatus(t("channelShowcase.rotated"));
  } catch (error) {
    if (channelShowcaseContext !== context) return;
    context.busy = false;
    syncChannelShowcaseControls();
    channelShowcaseStatus(channelShowcaseFailure(error));
  }
}

// The outcome is said in the dialog's status line, not by a snackbar behind
// the scrim (guide §7.8).
async function copyChannelShowcaseLink() {
  const context = channelShowcaseContext;
  const url = context && context.showcase ? String(context.showcase.url || "") : "";
  if (!url) return;
  try {
    await copyText(url);
    channelShowcaseStatus(t("channelShowcase.copied"));
  } catch (_) {
    channelShowcaseStatus(t("channelShowcase.copyFailed"));
  }
}

function bindChannelShowcaseControls() {
  if (!channelShowcaseDialog) return;
  ["channelShowcaseCancelBtn", "channelShowcaseCloseBtn"].forEach((id) => {
    const node = document.getElementById(id);
    if (node) node.addEventListener("click", () => closeChannelShowcaseDialog());
  });
  // Escape closes the dialog without a button.
  channelShowcaseDialog.addEventListener("close", () => { channelShowcaseContext = null; });
  // One text field in a `method="dialog"` form: Enter submits, and that
  // would close the dialog without saving. Enter saves instead.
  if (channelShowcaseForm) {
    channelShowcaseForm.addEventListener("submit", (event) => {
      event.preventDefault();
      void saveChannelShowcase();
    });
  }
  channelShowcaseSlug.addEventListener("input", () => {
    if (channelShowcaseContext) channelShowcaseContext.slugRefused = false;
    clearFieldError(channelShowcaseSlug);
    syncChannelShowcaseControls();
  });
  channelShowcaseEnabled.addEventListener("change", () => syncChannelShowcaseControls());
  channelShowcaseSaveBtn.addEventListener("click", () => { void saveChannelShowcase(); });
  channelShowcaseRotateBtn.addEventListener("click", () => { void rotateChannelShowcase(); });
  channelShowcaseCopyBtn.addEventListener("click", () => { void copyChannelShowcaseLink(); });
}

async function loadSurfaceAccounts() {
  if (!isModeratorAuthorized) return;
  // The channels are one owner's: `GET /api/surfaces` refuses «all». The
  // previous owner's list must not stay on screen either. `surfacesEnabled`
  // stays as it was: the service's switch, not the owner's.
  if (ownerScopeIsAll()) {
    surfaceAccounts = [];
    renderSurfaceAccounts();
    renderSurfaceStorageState();
    return;
  }
  try {
    const payload = await apiFetch("/api/surfaces");
    surfaceAccounts = payload.surfaces || [];
    surfaceKinds = payload.kinds || [];
    surfacesEnabled = Boolean(payload.enabled);
    surfaceStorageProblem = payload.storage_problem || "";
    renderSurfaceAccounts();
    renderSurfaceStorageState();
    // A panel drawn before the switch was known holds its buttons shut
    // (`setBusy`); now it is known, every open panel is drawn again -- from
    // the rows it has, without asking for them twice.
    surfacePanels.forEach((panel) => { if (panel.entityKey) panel.redraw(); });
    const select = document.getElementById("surfaceKindSelect");
    if (select && !select.options.length) {
      surfaceKinds.forEach((spec) => {
        const option = document.createElement("option");
        option.value = spec.kind;
        option.textContent = currentLanguage === "en" ? spec.title_en : spec.title_ru;
        select.append(option);
      });
    }
  } catch (error) {
    // A moderator without administrator rights simply has no panel here --
    // but the form stays closed either way. Leaving the previous state in
    // place would let a failed load read as "storage is fine".
    surfaceStorageProblem = surfaceStorageProblem || "unloaded";
    renderSurfaceStorageState();
  }
}

function bindSurfaceControls() {
  // The per-panel buttons ("publish everywhere", "schedule everywhere") are
  // bound by createSurfacePanel; what is bound here is shared by both
  // panels: the edit dialog and the credential form. The channel showcase
  // dialog binds its own.
  bindChannelShowcaseControls();
  if (surfaceEditBody) surfaceEditBody.addEventListener("input", updateSurfaceCounter);

  const saveBtn = document.getElementById("surfaceEditSaveBtn");
  if (saveBtn) saveBtn.addEventListener("click", () => saveSurfaceVersion(surfaceEditBody.value));
  const clearBtn = document.getElementById("surfaceEditClearBtn");
  // Discards the adapted version and whatever is typed in the field, and
  // nothing brings either back; the other two buttons in this row save.
  if (clearBtn) clearBtn.addEventListener("click", () => {
    if (!surfaceEditContext) return;
    const entry = surfaceEditContext.entry;
    const hasSomething = Boolean(entry.has_override) || Boolean((surfaceEditBody.value || "").trim());
    if (hasSomething && !window.confirm(t("surfaces.confirmClear", { surface: surfaceLabel(entry) }))) {
      return;
    }
    void saveSurfaceVersion("");
  });
  // Both the footer button and the × in the head close the dialog; the head
   // control is what a reader reaches for, and every other dialog here has one.
  ["surfaceEditCancelBtn", "surfaceEditCloseBtn"].forEach((id) => {
    const node = document.getElementById(id);
    if (node) node.addEventListener("click", () => surfaceEditDialog.close());
  });

  const adaptBtn = document.getElementById("surfaceEditAdaptBtn");
  if (adaptBtn) {
    adaptBtn.addEventListener("click", async () => {
      if (!surfaceEditContext) return;
      const context = surfaceEditContext;
      surfaceEditCounter.textContent = t("surfaces.adaptingFor", {
        surface: surfaceLabel(context.entry),
      });
      surfaceEditProgress.show(
        t("surfaces.adaptingFor", { surface: surfaceLabel(context.entry) }), null,
      );
      adaptBtn.disabled = true;
      const jobKey = context.panel.entityKind + "/" + context.panel.entityKey + "/" + context.entry.surface_id;
      try {
        await trackJob(
          surfaceEditJobs, "surface_adapt", jobKey,
          () => context.panel.run(context.entry, "adapt"),
        );
      } catch (_) {
        // `run()` reports its own failure on the panel; the tracker drew it.
      } finally {
        adaptBtn.disabled = false;
      }
      const refreshed = context.panel.entries.find(
        (entry) => entry.surface_id === context.entry.surface_id,
      );
      if (refreshed) {
        surfaceEditContext = { panel: context.panel, entry: refreshed };
        fillSurfaceEditor(refreshed);
      }
      // The panel's bar already says how the call ended; the dialog
      // repeats it where the moderator is looking -- unless the job
      // record already drew the stages and the time it took.
      const outcome = context.panel.progress.outcome();
      const jobOutcome = surfaceEditProgress.outcome();
      if (outcome && !jobOutcome) surfaceEditProgress.show(outcome.text, 1, 1, outcome.state);
      else if (!outcome && !jobOutcome) surfaceEditProgress.hide();
      updateSurfaceCounter();
    });
  }

  if (surfaceReviewAgainBtn) {
    surfaceReviewAgainBtn.addEventListener("click", async () => {
      if (!surfaceEditContext) return;
      const context = surfaceEditContext;
      const rounds = Number(surfaceReviewRoundsInput && surfaceReviewRoundsInput.value);
      if (!Number.isInteger(rounds) || rounds < 1 || rounds > MAX_REVIEW_ROUNDS) {
        if (surfaceReviewStatus) {
          surfaceReviewStatus.textContent = t("surfaces.reviewRange", { max: MAX_REVIEW_ROUNDS });
        }
        return;
      }
      if (surfaceReviewStatus) {
        surfaceReviewStatus.textContent = t("surfaces.reviewRunning", { rounds: rounds });
      }
      const path = "/api/moderation/" + encodeURIComponent(context.panel.entityKey)
        + "/surfaces/" + encodeURIComponent(context.entry.surface_id) + "/review";
      surfaceReviewAgainBtn.disabled = true;
      surfaceReviewAgainBtn.setAttribute("aria-busy", "true");
      if (surfaceReviewRoundsInput) surfaceReviewRoundsInput.disabled = true;
      try {
        // The cycles run over the saved version. What is in the field is
        // what the moderator means, so an unsaved edit is saved first
        // rather than silently replaced by a review of the older text.
        const typed = surfaceEditBody.value;
        if (typed.trim() && typed !== (context.entry.override_body || "")) {
          await apiFetch(
            "/api/moderation/" + encodeURIComponent(context.panel.entityKey)
              + "/surfaces/" + encodeURIComponent(context.entry.surface_id) + "/content",
            {
              method: "PUT",
              body: JSON.stringify({ entity_kind: context.panel.entityKind, body: typed }),
            },
          );
        }
        const result = await apiFetch(path, {
          method: "POST",
          body: JSON.stringify({
            entity_kind: context.panel.entityKind,
            rounds: rounds,
            request_id: "web-surface-review-" + Date.now(),
          }),
        });
        await context.panel.load(context.panel.entityKey, context.panel.materialState);
        const refreshed = context.panel.entries.find(
          (entry) => entry.surface_id === context.entry.surface_id,
        );
        if (refreshed) {
          surfaceEditContext = { panel: context.panel, entry: refreshed };
          fillSurfaceEditor(refreshed);
        }
        const key = result.body_changed ? "surfaces.reviewRevised" : "surfaces.reviewUnchanged";
        if (surfaceReviewStatus) {
          surfaceReviewStatus.textContent = t(key, {
            rounds: result.rounds || rounds,
            verdict: result.verdict || "",
          });
        }
      } catch (error) {
        if (surfaceReviewStatus) {
          surfaceReviewStatus.textContent = t("surfaces.reviewFailed", { detail: error.message });
        }
      } finally {
        surfaceReviewAgainBtn.disabled = false;
        surfaceReviewAgainBtn.removeAttribute("aria-busy");
        if (surfaceReviewRoundsInput) surfaceReviewRoundsInput.disabled = false;
      }
    });
  }

  const addBtn = document.getElementById("surfaceAddBtn");
  if (addBtn) {
    addBtn.addEventListener("click", () => {
      const select = document.getElementById("surfaceKindSelect");
      if (select && select.value) openSurfaceAccountDialog(select.value, null);
    });
  }
  ["surfaceAccountCancelBtn", "surfaceAccountCloseBtn"].forEach((id) => {
    const node = document.getElementById(id);
    if (node) node.addEventListener("click", () => surfaceAccountDialog.close());
  });

  const accountSave = document.getElementById("surfaceAccountSaveBtn");
  if (accountSave) {
    accountSave.addEventListener("click", async () => {
      const payload = collectSurfaceAccountForm();
      const account = surfaceAccountContext.account;
      // Disabling cancels the scheduled publications; say how many.
      if (account && account.enabled && !payload.enabled && (account.pending_count || 0) > 0
        && !window.confirm(t("surfaces.confirmDisable", { count: account.pending_count }))) {
        return;
      }
      const path = account
        ? "/api/surfaces/" + encodeURIComponent(account.surface_id)
        : "/api/surfaces";
      try {
        await apiFetch(path, {
          method: account ? "PATCH" : "POST",
          body: JSON.stringify(payload),
        });
        surfaceAccountDialog.close();
        surfaceAdminHint.textContent = t("surfaces.saved");
        await loadSurfaceAccounts();
        await reloadSurfacePanels();
      } catch (error) {
        surfaceAccountHint.textContent = String(error.detail || error.message).includes("SURFACE_SECRET_KEY")
          ? t("surfaces.storageBlocked", { reason: error.message })
          : error.message;
      }
    });
  }

  const accountCheck = document.getElementById("surfaceAccountCheckBtn");
  if (accountCheck) {
    accountCheck.addEventListener("click", async () => {
      const account = surfaceAccountContext ? surfaceAccountContext.account : null;
      if (!account) return;
      surfaceAccountHint.textContent = t("surfaces.checking");
      try {
        const result = await apiFetch(
          "/api/surfaces/" + encodeURIComponent(account.surface_id) + "/check",
          { method: "POST" },
        );
        surfaceAccountHint.textContent = result.status_detail || t("surfaces.statusOk");
        await loadSurfaceAccounts();
      } catch (error) {
        surfaceAccountHint.textContent = error.message;
      }
    });
  }

  const accountDelete = document.getElementById("surfaceAccountDeleteBtn");
  if (accountDelete) {
    accountDelete.addEventListener("click", async () => {
      const account = surfaceAccountContext ? surfaceAccountContext.account : null;
      if (!account) return;
      // A deleted channel takes its showcase with it for good: every link to
      // it, in posts already sent included, stops opening (channel-showcase-v1).
      const question = account.showcase_eligible ? "surfaces.confirmDeleteShowcase" : "surfaces.confirmDelete";
      if (!window.confirm(t(question, { title: account.title }))) return;
      try {
        await apiFetch("/api/surfaces/" + encodeURIComponent(account.surface_id), {
          method: "DELETE",
        });
        surfaceAccountDialog.close();
        surfaceAdminHint.textContent = t("surfaces.deleted");
        await loadSurfaceAccounts();
        await reloadSurfacePanels();
      } catch (error) {
        surfaceAccountHint.textContent = error.message;
      }
    });
  }
}

async function checkAuth() {
  try {
    const session = await apiFetch("/api/auth/session");
    // An administrator holds every moderator permission, so both roles open
    // the console; only the access-management controls are narrower.
    hasAccount = session.authenticated === true;
    isModeratorAuthorized =
      hasAccount && (session.role === "moderator" || session.role === "admin");
    isAdmin = hasAccount && session.role === "admin";
    // «Забыли пароль?» exists only while `PASSWORD_RESET_ENABLED` is on: one
    // switch, read from the service, not from the static host's config.
    passwordResetAvailable = session.password_reset === true;
  } catch (_) {
    hasAccount = false;
    isModeratorAuthorized = false;
    isAdmin = false;
    passwordResetAvailable = false;
  }
  refreshAuthUi();
}

const WEEK_KEY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
const SHARE_ICON_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/></svg>';

function isWeekKey(value) {
  return typeof value === "string" && WEEK_KEY_PATTERN.test(value);
}

function requestedWeekKey() {
  try {
    const week = new URLSearchParams(window.location.search).get("week");
    return isWeekKey(week) ? week : null;
  } catch (error) {
    return null;
  }
}

function publicationAnchor(item, isDigest) {
  if (isDigest) return "digest";
  if (item && item.id != null && item.id !== "") return `post-${item.id}`;
  return "";
}

function isReservedHash(hash) {
  const key = String(hash || "").replace(/^#/, "").toLowerCase();
  return key === "desk" || key === "login" || key === "register" || key.startsWith("reset=") || key.startsWith("auth=");
}

// The address points at one publication (`#post-42`, `#digest`), not only
// at a week.
function publicationHashRequested() {
  const hash = String(window.location.hash || "").replace(/^#/, "");
  return Boolean(hash) && !isReservedHash(hash);
}

// `#digest` without `?week=` names the digest, not a week: the latest public
// one, whatever week is current. The current week holds a digest only from
// its Sunday on, so on a weekday that week has none to show. The offer's
// «Открыть дайджест недели» links here (`presale-landing-leads-v1`, D18).
function latestDigestRequested() {
  const hash = String(window.location.hash || "").replace(/^#/, "").toLowerCase();
  return hash === "digest" && !requestedWeekKey();
}

// Shareable client URL for the static REG.RU document. Do not copy API
// `public_url` (`/news/{id}`): that path is not a registered HTML route.
function shareUrlFor(item, isDigest, weekKey) {
  const origin = window.location.origin
    || `${window.location.protocol}//${window.location.host}`;
  const path = window.location.pathname || "/";
  const url = new URL(path, origin);
  const week = isWeekKey(weekKey)
    ? weekKey
    : (isDigest && item && isWeekKey(item.week_key) ? item.week_key : null);
  if (week) url.searchParams.set("week", week);
  url.hash = publicationAnchor(item, isDigest);
  return url.toString();
}

function prefersNativeShare() {
  try {
    return Boolean(
      navigator.share
      && window.matchMedia
      && window.matchMedia("(pointer: coarse)").matches
    );
  } catch (error) {
    return false;
  }
}

async function copyText(value) {
  if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext !== false) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const field = document.createElement("textarea");
  field.value = value;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.left = "-9999px";
  document.body.appendChild(field);
  field.select();
  const ok = document.execCommand("copy");
  field.remove();
  if (!ok) throw new Error("copy failed");
}

async function sharePublication(item, isDigest, weekKey) {
  const url = shareUrlFor(item, isDigest, weekKey);
  const title = localizedTitle(
    item,
    isDigest ? "digest.defaultTitle" : "desk.defaultTitle",
  );
  if (prefersNativeShare()) {
    try {
      await navigator.share({ title, text: title, url });
      return;
    } catch (error) {
      if (error && error.name === "AbortError") return;
    }
  }
  try {
    await copyText(url);
    showToast(t("share.copied"), "success");
  } catch (error) {
    showToast(t("share.failed"), "error");
  }
}

function syncWeekUrl(weekKey) {
  try {
    const url = new URL(window.location.href);
    if (isWeekKey(weekKey)) url.searchParams.set("week", weekKey);
    else url.searchParams.delete("week");
    const next = `${url.pathname}${url.search}${url.hash}`;
    const now = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (next === now || !window.history || !window.history.replaceState) return;
    window.history.replaceState(null, "", next);
  } catch (error) { /* ignore malformed location */ }
}

function clearPublicationHash() {
  if (isReservedHash(window.location.hash) || !window.location.hash) return;
  try {
    if (!window.history || !window.history.replaceState) return;
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${window.location.search}`,
    );
  } catch (error) { /* ignore */ }
}

function applyPublicDeepLink() {
  const hash = String(window.location.hash || "").replace(/^#/, "");
  if (!hash || isReservedHash(hash)) return;
  const target = document.getElementById(hash);
  // Only a node of the feed is a publication: `digest` is also the id of the
  // console's digest tab, which every visitor's document carries, hidden --
  // a week without its public digest used to find that tab and say nothing.
  if (!target || !publicFeed.contains(target)) {
    showToast(t("share.missing"), "error");
    return;
  }
  target.classList.add("is-shared-target");
  if (typeof target.scrollIntoView === "function") {
    target.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  window.setTimeout(() => target.classList.remove("is-shared-target"), 2400);
}

function createShareButton(item, isDigest, heading, weekKey) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn share-btn";
  button.setAttribute("aria-label", t("share.aria", { title: heading }));
  button.title = t("share.label");
  const icon = document.createElement("span");
  icon.className = "share-btn-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = SHARE_ICON_SVG;
  button.append(icon);
  button.addEventListener("click", () => {
    sharePublication(item, isDigest, weekKey);
  });
  return button;
}

// The line a public card ends with, the same line the channel's message ends
// with (`ai-content-disclosure-v1`): the service says what a model made --
// `ai_disclosure` -- and the dictionary words it in the reader's language. An
// unknown kind says nothing rather than a dictionary key.
const AI_DISCLOSURE_KEYS = {
  text_and_cover: "common.aiDisclosureTextAndCover",
  text: "common.aiDisclosureText",
  cover: "common.aiDisclosureCover",
};

function aiDisclosureText(item) {
  const kind = item ? item.ai_disclosure : null;
  if (!kind || !Object.prototype.hasOwnProperty.call(AI_DISCLOSURE_KEYS, kind)) return "";
  return t(AI_DISCLOSURE_KEYS[kind]);
}

function createArchiveItem(item, isDigest = false) {
  const article = document.createElement("article");
  article.className = `archive-item${isDigest ? " digest-item" : ""}`;
  const anchor = publicationAnchor(item, isDigest);
  if (anchor) article.id = anchor;
  const title = document.createElement("h2");
  title.className = "title";
  const heading = localizedTitle(item, isDigest ? "digest.defaultTitle" : "desk.defaultTitle");
  title.textContent = heading;
  const meta = document.createElement("div");
  meta.className = "meta";
  // No network names here: the card ends with the AI disclosure instead
  // (`aiDisclosureText`), and the names stay with the editors.
  const edition = localizedBody(item);
  const shown = edition.fallback ? (currentLanguage === "en" ? "RU" : "EN") : currentLanguage.toUpperCase();
  const digestWeek = isDigest ? digestWeekLabel(item) : "";
  meta.textContent = isDigest
    ? `${t("digest.label")}${digestWeek} · ${formatPublishStamp(item.published_at)}`
    : `${item.post_date} · ${formatPublishStamp(item.published_at)} · ${shown}`;
  if (edition.fallback) {
    // A record written before the bilingual feature carries one language only.
    const note = document.createElement("span");
    note.className = "lang-note";
    note.textContent = t(edition.fallback);
    meta.appendChild(note);
  }
  const weekKey = isWeekKey(currentWeekKey)
    ? currentWeekKey
    : (isDigest && item ? item.week_key : null);
  const head = document.createElement("div");
  head.className = "archive-item-head";
  head.append(meta, createShareButton(item, isDigest, heading, weekKey));
  article.append(title, head);
  if (item.image_url) {
    const cover = document.createElement("img");
    cover.className = "cover";
    cover.src = item.image_url;
    cover.alt = heading;
    bindCoverFallback(cover);
    article.appendChild(cover);
  }
  const body = document.createElement("div");
  body.className = "post-text";
  renderEditorialText(
    body,
    edition.text,
    isDigest ? DIGEST_LEAD_LINES : POST_LEAD_LINES,
  );
  article.appendChild(body);
  const sourceLabel = document.createElement("div");
  sourceLabel.className = "label";
  sourceLabel.textContent = t("common.sourceArticles");
  const sources = document.createElement("div");
  sources.className = "sources-block";
  renderSourceLinks(sources, item.source_links, t("common.sourcesMissing"));
  article.append(sourceLabel, sources);
  const disclosure = aiDisclosureText(item);
  if (disclosure) {
    const note = document.createElement("p");
    note.className = "ai-disclosure";
    note.textContent = disclosure;
    article.appendChild(note);
  }
  return article;
}

function weekArchiveEntries(data) {
  const posts = Array.isArray(data.posts) ? data.posts : [];
  const entries = [];
  if (data.digest) {
    entries.push({ item: data.digest, isDigest: true, recency: data.digest.week_key });
  }
  posts.forEach((item) => {
    entries.push({ item, isDigest: false, recency: item.post_date });
  });
  entries.sort((left, right) => String(right.recency || "").localeCompare(String(left.recency || "")));
  return entries;
}

// The week of the latest public digest, or `null` when there is none yet or
// the API cannot say -- the reader then gets the current week.
async function latestDigestWeekKey() {
  try {
    const data = await apiFetch("/api/public/digest/latest");
    const week = data && data.item ? data.item.week_key : null;
    return isWeekKey(week) ? week : null;
  } catch (_) {
    return null;
  }
}

async function loadPublicWeek(weekKey = null, options = {}) {
  // Resolved before the week is fetched, so the reader never sees the current
  // week flash by; `renderPublicWeek` then writes the week into the address,
  // and `?week=…#digest` is the digest's own shareable link.
  const week = weekKey
    || (options.applyDeepLink && latestDigestRequested() ? await latestDigestWeekKey() : null);
  try {
    const data = await apiFetch(week
      ? `/api/public/weeks/${encodeURIComponent(week)}`
      : "/api/public/weeks/current");
    lastWeekData = data;
    renderPublicWeek(data);
    if (options.applyDeepLink) {
      window.requestAnimationFrame(() => applyPublicDeepLink());
    }
  } catch (_) {
    if (week) {
      // A week with no public posts answers 404 by its key (the current week
      // answers 200 and empty) -- and the page itself writes the key into
      // the address, so a reload of an empty current week lands here too.
      // "Publication unavailable" is about a shared publication: said only
      // when the link named one.
      if (options.applyDeepLink && publicationHashRequested()) showToast(t("share.missing"), "error");
      await loadPublicWeek(null, { applyDeepLink: false });
      return;
    }
    setPostFallback();
  }
}

function renderPublicWeek(data) {
    currentWeekKey = data.week_key;
    previousWeekKey = data.previous_week_key;
    nextWeekKey = data.next_week_key;
    previousWeekBtn.disabled = !previousWeekKey;
    nextWeekBtn.disabled = !nextWeekKey;
    previousWeekBtn.setAttribute("aria-disabled", String(!previousWeekKey));
    nextWeekBtn.setAttribute("aria-disabled", String(!nextWeekKey));
    document.getElementById("weekTitle").textContent = data.is_current
      ? t("week.current")
      : t("week.archive");
    document.getElementById("weekMeta").textContent = formatWeekRange(
      data.window_start,
      data.window_end,
    );
    syncWeekUrl(currentWeekKey);
    archiveList.replaceChildren();
    const entries = weekArchiveEntries(data);
    entries.forEach(({ item, isDigest }) => {
      archiveList.appendChild(createArchiveItem(item, isDigest));
    });
    if (!entries.length) {
      const notice = document.createElement("div");
      notice.className = "notice";
      notice.textContent = t("week.empty");
      archiveList.appendChild(notice);
    }
}

function applyDaySummary(summary) {
  lastDaySummary = summary || null;
  const sourcesLine = document.getElementById("summarySources");
  sourcesLine.removeAttribute("title");
  if (!summary) {
    document.getElementById("summaryTopic").textContent = "n/a";
    sourcesLine.textContent = t("summary.sourcesPending");
    document.getElementById("summaryQuota").textContent = "n/a";
    document.getElementById("summaryModeration").textContent = t("state.awaiting_moderation");
    return;
  }
  const topicLabel = currentLanguage === "en"
    ? (summary.topic_label_en || summary.topic)
    : summary.topic;
  document.getElementById("summaryTopic").textContent = topicLabel || "n/a";
  // A draft of the search by the topic's description says its issue in words (step DS-4.3);
  // the English diagnostics stay in the line's title.
  const searchLine = typeof daySummaryDiscoveryText === "function" ? daySummaryDiscoveryText(summary.discovery) : "";
  sourcesLine.textContent = searchLine || summary.sources || t("summary.sourcesPending");
  if (searchLine && summary.sources) sourcesLine.setAttribute("title", summary.sources);
  const quota = document.getElementById("summaryQuota");
  quota.textContent = summary.quota || "n/a";
  quota.className = "value";
  if (String(summary.quota || "").toLowerCase().includes("met")) quota.classList.add("ok");
  else if (String(summary.quota || "").includes("fallback")) quota.classList.add("warn");
  const moderation = document.getElementById("summaryModeration");
  // The API sends the raw state key; the console renders its own label.
  const state = summary.moderation_state || "";
  moderation.textContent = state
    ? t(`state.${state}`)
    : (summary.moderation || t("state.awaiting_moderation"));
  moderation.className = "value";
  if (state === "approved" || state === "published") moderation.classList.add("ok");
  else if (state === "skipped" || state === "rejected" || state === "expired_sla") {
    // An outcome of the desk, not a failure: the accent, not red (guide §2.4).
    moderation.classList.add("accent");
  } else {
    moderation.classList.add("warn");
  }
}

function renderTranslationNotice(draft) {
  if (!draftTranslationWarning) return;
  let message = "";
  if (!String(draft.body_en || "").trim()) {
    message = t("desk.translationMissing");
  } else if (draft.translation_fallback === "inherited_parent_translation") {
    message = t("desk.translationInherited");
  }
  draftTranslationWarning.textContent = message;
  draftTranslationWarning.classList.toggle("hidden", !message);
}

// Switching the language never refetches: the API already returned both
// editions, so every view is rebuilt from the data already in memory.
function rerenderForLanguage() {
  if (typeof renderPublicWeek === "function" && lastWeekData) {
    renderPublicWeek(lastWeekData);
  }
  if (typeof renderDeskDateNav === "function") {
    renderDeskDateNav();
  }
  if (typeof renderTopicPlan === "function" && topicPlanDraft) {
    renderTopicPlan();
  } else if (typeof renderTopicsHint === "function") {
    // No plan on screen (signed out, the overview): the hint alone.
    renderTopicsHint();
  }
  if (typeof renderUsage === "function") {
    // Tiles, rows and the rate list are all composed in JS.
    renderUsage();
  }
  if (typeof renderLanguageQuota === "function") {
    renderLanguageQuota(languageQuota);
  }
  if (typeof renderSourceFeeds === "function") {
    renderSourceFeeds(sourceFeeds);
  }
  if (typeof renderBodyLength === "function") {
    renderBodyLength(bodyLength);
  }
  if (typeof renderPublishTime === "function") {
    // The hint is composed in JS, so `applyStaticTranslations()` would leave the
    // element showing its markup default until the next reload.
    renderPublishTime(publishTimeSettings);
  }
  if (typeof renderQueue === "function") {
    renderQueue();
  }
  if (typeof fillSecurityFilters === "function") {
    // Every label in this tab is composed in JS, so a language switch would
    // otherwise leave the journal and the sessions list in the old language.
    fillSecurityFilters();
    // `renderSecurityAccount` redraws the email, two-factor and credentials
    // panels as its last step, so they follow the language too.
    renderSecurityAccount();
    renderSecuritySessions();
    fillAdminSessionFilters();
    renderAdminSessions();
    renderSecurityEvents();
  }
  if (typeof renderAccessRequest === "function") renderAccessRequest();
  // The cabinet «Тематики» of v2, an open window of a brief (step DS-1.8) and
  // of a topic's catalogue (step DS-2.10) are drawn by script.
  if (typeof renderDiscovery === "function") renderDiscovery();
  if (typeof renderBriefDialog === "function") renderBriefDialog();
  if (typeof renderCatalogDialog === "function") renderCatalogDialog();
  if (typeof renderAdminAccounts === "function") renderAdminAccounts();
  if (typeof refreshYandexSignInButton === "function") refreshYandexSignInButton();
  // The password meters and generators are composed in JS.
  if (typeof renderPasswordAssists === "function") renderPasswordAssists();
  if (typeof applyDaySummary === "function") {
    applyDaySummary(lastDaySummary);
  }
  if (typeof renderDigestList === "function" && digestWeeks.length) {
    renderDigestList();
    const selected = selectedDigest();
    if (selected && typeof renderDigestDetails === "function") {
      renderDigestDetails(selected);
    }
  }
  if (selectedDraftId && typeof renderDraftDetails === "function") {
    renderDraftDetails(pendingDrafts.find((item) => item.draft_id === selectedDraftId) || null);
  }
  // «Моя редакция», «Все владельцы (обзор)» and the lines that say why a card
  // of one owner is shut under the overview are written by script too.
  if (typeof renderOwnerSelect === "function") renderOwnerSelect();
  if (typeof renderPresetChoice === "function") {
    renderPresetChoice();
    writeProviderHint();
  }
  if (typeof renderSurfaceStorageState === "function") renderSurfaceStorageState();
  if (ownerScopeIsAll() && typeof renderPipelineOverview === "function") renderPipelineOverview();
  // The price under «Собрать черновик дня» and the day on the release card (step DS-4.3).
  if (typeof renderTopUpPrice === "function") renderTopUpPrice();
  if (typeof rerenderOpsLiveDay === "function") rerenderOpsLiveDay();
}

function bindCoverFallback(cover) {
  cover.addEventListener("error", () => {
    // A failed URL must not pin the node hidden: the next `applyDraftCover`
    // assigns a different src, and that assignment has to be visible.
    if (!cover.getAttribute("src")) return;
    cover.removeAttribute("src");
    cover.classList.add("hidden");
  });
}

function applyDraftCover(url, alt) {
  const cover = document.getElementById("draftCover");
  if (!url) {
    cover.removeAttribute("src");
    cover.classList.add("hidden");
    return;
  }
  cover.classList.remove("hidden");
  if (alt) cover.alt = alt;
  // The hero is a single persistent <img>. Assigning a new src without
  // clearing the previous one is what left the old cover on screen until
  // the moderator switched drafts (a different URL forced a reload).
  if (cover.getAttribute("src") !== url) {
    cover.removeAttribute("src");
    cover.src = url;
  }
}

function applyDigestCover(url, alt) {
  const cover = document.getElementById("digestCover");
  if (!url) {
    cover.removeAttribute("src");
    cover.classList.add("hidden");
    return;
  }
  cover.classList.remove("hidden");
  if (alt) cover.alt = alt;
  if (cover.getAttribute("src") !== url) {
    cover.removeAttribute("src");
    cover.src = url;
  }
}

function renderDraftDetails(draft) {
  // Surfaces follow the selection. Fire-and-forget because this function is
  // synchronous and the surface rows render on their own once they arrive;
  // making the whole card wait on a network call would stall the text a
  // moderator is here to read.
  void loadSurfaces(draft ? draft.draft_id : null, draft ? draft.state : null);
  // The shadow's comparison of the draft's post date (step DS-3.8b), fire-and-forget like the surfaces.
  if (typeof loadShadow === "function") void loadShadow(draft);
  // Level P: why «Одобрить» waits, and the matches the administrator decides (step DS-4.4b).
  if (typeof renderLevelP === "function") void renderLevelP("post", draft);
  // The banner of a short or thin issue of the search (step DS-4.3).
  if (typeof renderThinDayNotice === "function") renderThinDayNotice(draft);
  if (!draft) {
    document.getElementById("draftLabel").textContent = t("desk.draftNone");
    document.getElementById("draftTitle").textContent = t("desk.draftTitle");
    document.getElementById("draftMeta").textContent = t("desk.draftMetaEmpty");
    renderEditorialText(
      document.getElementById("draftBody"),
      t("desk.selectDraft"),
    );
    const cover = document.getElementById("draftCover");
    cover.removeAttribute("src");
    cover.classList.add("hidden");
    draftImageWarning.classList.add("hidden");
    draftImageWarning.textContent = "";
    renderSourceLinks(
      document.getElementById("draftSources"),
      [],
      t("desk.selectDraftSources"),
    );
    if (typeof renderDraftSources === "function") renderDraftSources(null);
    historyBox.textContent = t("common.historyEmpty");
    renderPromptLogs(
      promptLogsBox,
      [],
      t("desk.promptsEmpty"),
    );
    renderEditorialReview(editorialReviewBox, null);
    renderDraftEditor(null);
    applyDaySummary(lastDaySummary);
    updateActionButtons(null);
    return;
  }
  document.getElementById("draftLabel").textContent = `Draft #${draft.draft_id}`;
  document.getElementById("draftTitle").textContent = localizedTitle(draft, "desk.draftTitle");
  const provider = draft.generated_by || draft.image_provider || "n/a";
  const bodyLength = Number.isFinite(draft.body_length)
    ? draft.body_length
    : String(draft.body_ru || "").length;
  const publicationMeta = draft.publication_visibility
    ? ` · site: ${draft.publication_visibility} · post date: ${draft.publication_post_date || "n/a"}`
    : "";
  const manualMeta = draft.manual_day_post ? " · manual off-schedule post" : "";
  document.getElementById("draftMeta").textContent = `${draft.state}${publicationMeta}${manualMeta} · ${bodyLength} characters · ${provider} · due ${formatDate(draft.moderation_deadline_at)}`;
  const draftEdition = localizedBody(draft);
  renderEditorialText(
    document.getElementById("draftBody"),
    draftEdition.text,
    POST_LEAD_LINES,
  );
  renderTranslationNotice(draft);
  if (draftEditor) draftEditor.ownerChanged(draft.draft_id);
  const coverUrl = draftEditor ? draftEditor.heroCoverUrl(draft) : draft.image_url;
  if (coverUrl) {
    applyDraftCover(coverUrl, localizedTitle(draft, "desk.coverAlt"));
    if (!(draftEditor && draftEditor.coverSelectionIsDirty()) && draft.image_fallback === "inherited_parent_cover") {
      const detail = draft.image_generation_error
        ? t("desk.coverInheritedReason", { reason: draft.image_generation_error })
        : "";
      draftImageWarning.textContent = t("desk.coverInherited", { detail });
      draftImageWarning.classList.remove("hidden");
    } else {
      draftImageWarning.classList.add("hidden");
      draftImageWarning.textContent = "";
    }
  } else {
    applyDraftCover("", "");
    const detail = draft.image_generation_error
      ? ` Last attempt: ${draft.image_generation_error}.`
      : "";
    draftImageWarning.textContent = `This draft has no cover. The service will retry the image provider on the next approval or publication attempt.${detail}`;
    draftImageWarning.classList.remove("hidden");
  }
  renderSourceLinks(
    document.getElementById("draftSources"),
    draft.source_links,
    t("common.sourcesMissing"),
  );
  // A draft of the search draws what each source is, with the owner's marks (step DS-4.2).
  if (typeof renderDraftSources === "function") renderDraftSources(draft);
  renderPromptLogs(
    promptLogsBox,
    draft.prompt_logs,
    t("desk.promptsEmpty"),
  );
  renderEditorialReview(editorialReviewBox, draft.editorial_review, {
    content_generation_error: draft.content_generation_error,
    content_provider: draft.content_provider,
    knowledge: draft.knowledge,
  });
  renderDraftEditor(draft);
  updateActionButtons(draft);
}

async function loadDecisionEvents(subjectId, target) {
  if (!subjectId) {
    target.textContent = t("common.historyEmpty");
    return;
  }
  try {
    const data = await apiFetch(`/api/moderation/${encodeURIComponent(subjectId)}/events`);
    const items = Array.isArray(data.items) ? data.items : [];
    if (!items.length) {
      target.textContent = t("common.historyNone");
      return;
    }
    target.textContent = items.map((item) => {
      const comment = item.comment_text ? ` · comment="${item.comment_text}"` : "";
      return `${formatDate(item.created_at)} · ${item.action} · actor=${item.actor}${comment}`;
    }).join("\n");
  } catch (error) {
    target.textContent = `Could not load decision history: ${error.message}`;
  }
}

async function loadDraftEvents(draftId) {
  return loadDecisionEvents(draftId, historyBox);
}

// Digest decisions are filed under `digest:<digest_id>` -- the bare week for
// the administrator's digest, the week and an owner for anybody else's.
// Asking by the week showed the administrator's history under another
// owner's digest of the same week.
async function loadDigestEvents(digestId) {
  const subjectId = digestId ? `digest:${digestId}` : null;
  return loadDecisionEvents(subjectId, digestHistoryBox);
}

// The step buttons walk the index, not the calendar: they land on the next day
// that actually carries material, however far back that is.
function deskNeighbourDate(direction) {
  if (!deskDateIndex.length) return null;
  const current = deskSelectedDate;
  // The index is ordered newest first.
  const candidates = direction < 0
    ? deskDateIndex.filter((item) => !current || item.date < current)
    : deskDateIndex.filter((item) => !current || item.date > current).slice().reverse();
  return candidates.length ? candidates[0].date : null;
}

function renderDeskDateNav() {
  if (!deskDateInput) return;
  deskDateInput.value = deskSelectedDate || "";
  deskDateInput.setAttribute(
    "aria-label",
    deskTimezone ? t("desk.datePick", { timezone: deskTimezone }) : t("desk.dateListAria"),
  );
  deskDatePrevBtn.disabled = deskNeighbourDate(-1) === null;
  deskDateNextBtn.disabled = deskNeighbourDate(1) === null;
  deskDateTodayBtn.disabled = !deskToday || deskSelectedDate === deskToday;

  deskDateList.replaceChildren();
  if (!deskDateIndex.length) {
    const empty = document.createElement("p");
    empty.className = "queue-date-empty";
    empty.textContent = t("desk.dateNone");
    deskDateList.appendChild(empty);
    return;
  }
  deskDateIndex.forEach((entry) => {
    const active = entry.date === deskSelectedDate;
    const item = document.createElement("button");
    item.type = "button";
    item.className = `queue-date-item ${active ? "is-active" : ""}`;
    item.dataset.deskDate = entry.date;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(active));
    const label = document.createElement("span");
    label.className = "queue-date-label";
    label.textContent = formatDeskDay(entry.date);
    const count = document.createElement("span");
    count.className = "queue-date-count";
    count.textContent = t("desk.dayCount", { count: entry.total });
    item.append(label, count);
    // The click is handled once, on the list itself: these rows are thrown away
    // and rebuilt on every render, so a listener per row is both wasteful and
    // one more thing to lose track of.
    deskDateList.appendChild(item);
  });
}

async function selectDeskDate(dateValue) {
  const next = String(dateValue || "");
  if (!next) return;
  // Picking the day that is already open reloads it rather than doing nothing:
  // a silent no-op looks exactly like a broken control, and it leaves no way
  // back when the previous load of this very day failed.
  const sameDay = next === deskSelectedDate;
  deskSelectedDate = next;
  if (!sameDay) {
    selectedDraftId = null;
    scheduleInputDirty = false;
  }
  renderDeskDateNav();
  // The day counters and the day itself are one view. Refreshing only the queue
  // left the sidebar quoting a count from whenever the index was last fetched,
  // so a change made anywhere else -- a second moderator, the scheduler, an API
  // client -- showed up in the list of posts while the chip still claimed the
  // old number. Both halves are reloaded, and `/api/moderation/dates` is built
  // to be cheap enough for exactly that.
  await Promise.all([loadDeskDates(), loadPendingDrafts()]);
}

async function loadDeskDates() {
  if (!isModeratorAuthorized) {
    deskDateIndex = [];
    deskToday = null;
    renderDeskDateNav();
    return;
  }
  try {
    const data = await apiFetch("/api/moderation/dates");
    deskDateIndex = Array.isArray(data.items) ? data.items : [];
    deskToday = data.today || deskToday;
    deskTimezone = data.timezone || deskTimezone;
  } catch (error) {
    deskDateIndex = [];
    reportLoadFailure(error);
  }
  // The desk opens on the service's today even when that day is still empty:
  // an empty group is an honest answer, a silent jump to another day is not.
  if (!deskSelectedDate) deskSelectedDate = deskToday;
  renderDeskDateNav();
}

function deskGroupHeader() {
  const header = document.createElement("div");
  header.className = "queue-group-header";
  const label = document.createElement("span");
  label.textContent = formatDeskDay(deskSelectedDate);
  header.append(label);
  if (pendingDrafts.length && !deskDayError) {
    const count = document.createElement("span");
    count.className = "queue-group-count";
    count.textContent = t("desk.dayCount", { count: pendingDrafts.length });
    header.append(count);
  }
  return header;
}

// Which version a day opens on. The list is newest first, and the newest
// version is the one still being worked on -- not the one that is on the
// site or has been cleared for it. A moderator who opens a day wants to
// see what went out (or will go out), so the public post wins, then an
// approved one, then whatever is awaiting moderation; the newest of each
// rank, since the list keeps that order.
const DESK_OPEN_RANK = ["published", "approved", "awaiting_moderation", "expired_sla"];

function defaultDraftForDay(drafts) {
  const publicPost = drafts.find((draft) => draft.publication_visibility === "public");
  if (publicPost) return publicPost;
  for (const state of DESK_OPEN_RANK) {
    const found = drafts.find((draft) => draft.state === state);
    if (found) return found;
  }
  return drafts[0];
}

function renderQueue() {
  if (!pendingDrafts.length) {
    queueList.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "notice";
    // Three different states, and they must not be confused: the day could not be
    // read, the day is genuinely empty, or the desk has nothing at all.
    if (deskDayError) {
      empty.textContent = t("desk.dayLoadFailed", {
        date: formatDeskDay(deskSelectedDate),
        detail: deskDayError,
      });
    } else {
      empty.textContent = deskSelectedDate
        ? t("desk.dayEmpty", { date: formatDeskDay(deskSelectedDate) })
        : t("desk.queueEmpty");
    }
    // A day of `live` says what the search by the topic's description did instead (`12` Д3).
    const liveDay = !deskDayError && typeof liveDayNode === "function" ? liveDayNode(deskLiveDay) : null;
    if (deskSelectedDate) queueList.appendChild(deskGroupHeader());
    queueList.appendChild(liveDay || empty);
    selectedDraftId = null;
    renderDraftDetails(null);
    return;
  }
  if (!selectedDraftId || !pendingDrafts.find((item) => item.draft_id === selectedDraftId)) {
    selectedDraftId = defaultDraftForDay(pendingDrafts).draft_id;
  }
  queueList.replaceChildren();
  if (deskSelectedDate) queueList.appendChild(deskGroupHeader());
  pendingDrafts.forEach((draft) => {
    const item = document.createElement("div");
    item.className = `queue-item ${draft.draft_id === selectedDraftId ? "active" : ""}`;
    item.dataset.draftId = draft.draft_id;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(draft.draft_id === selectedDraftId));
    item.tabIndex = draft.draft_id === selectedDraftId ? 0 : -1;
    const title = document.createElement("h4");
    title.textContent = `#${draft.draft_id} · ${localizedTitle(draft, "desk.defaultTitle")}`;
    const meta = document.createElement("div");
    meta.className = "meta";
    const visibility = draft.publication_visibility
      ? ` · site: ${draft.publication_visibility} · ${draft.publication_post_date || "n/a"}`
      : "";
    const planned = draft.scheduled_publish_at_local
      ? ` · ${t("schedule.queueBadge", { moment: formatScheduledMoment(draft.scheduled_publish_at_local) })}`
      : "";
    meta.textContent = `status: ${draft.state}${visibility}${planned} · SLA: ${formatDate(draft.moderation_deadline_at)}`;
    item.append(title, meta);
    const owner = ownerChipText(draft.owner);
    if (owner) {
      const chip = document.createElement("span");
      chip.className = "chip owner-chip";
      chip.textContent = owner;
      item.appendChild(chip);
    }
    // «нашлось N из K» of a short issue of the search (step DS-4.3).
    const thin = typeof thinDayChipText === "function" ? thinDayChipText(draft) : "";
    if (thin) {
      const chip = document.createElement("span");
      chip.className = "chip thin-day-chip";
      chip.textContent = thin;
      item.appendChild(chip);
    }
    queueList.appendChild(item);
  });
  document.querySelectorAll(".queue-item").forEach((node) => {
    const selectQueueItem = async () => {
      if (node.dataset.draftId !== selectedDraftId) scheduleInputDirty = false;
      selectedDraftId = node.dataset.draftId;
      renderQueue();
      const selected = pendingDrafts.find((item) => item.draft_id === selectedDraftId) || null;
      renderDraftDetails(selected);
      await loadDraftEvents(selectedDraftId);
    };
    node.addEventListener("click", selectQueueItem);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectQueueItem();
      }
    });
  });
  const selected = pendingDrafts.find((item) => item.draft_id === selectedDraftId) || null;
  renderDraftDetails(selected);
  loadDraftEvents(selectedDraftId);
}

async function loadPendingDrafts() {
  if (!isModeratorAuthorized) {
    pendingDrafts = [];
    deskDayError = "";
    renderQueue();
    return;
  }
  try {
    // One calendar day is the unit of loading: the queue never pulls the whole
    // archive, and material older than the endpoint's own cap stays reachable.
    const query = deskSelectedDate
      ? `?date=${encodeURIComponent(deskSelectedDate)}`
      : "";
    const data = await apiFetch(`/api/moderation/pending${query}`);
    pendingDrafts = Array.isArray(data.items) ? data.items : [];
    deskDayError = "";
  } catch (error) {
    // Drawing a failed load as an empty day is what makes the counters look
    // wrong: the chip keeps the count the server really has while the list
    // claims the day holds nothing. Say that the day could not be read.
    pendingDrafts = [];
    deskDayError = error.message || "unknown error";
  }
  // An empty day of `live` is asked what the search did (steps DS-3.6b, DS-3.7).
  if (typeof loadDeskLiveDay === "function") {
    if (!pendingDrafts.length && !deskDayError) await loadDeskLiveDay(deskSelectedDate);
    else clearDeskLiveDay();
  }
  renderQueue();
  // What «Собрать черновик дня» would spend first today, under the button (step DS-4.3).
  if (typeof loadTopUpPrice === "function") void loadTopUpPrice();
}

// --- Access tab --------------------------------------------------------

function securityRow(title, badges, metaLines, action) {
  const row = document.createElement("div");
  row.className = "security-row";
  const main = document.createElement("div");
  main.className = "security-row-main";
  const heading = document.createElement("div");
  heading.className = "security-row-title";
  const label = document.createElement("span");
  label.textContent = title;
  heading.appendChild(label);
  badges.forEach((badge) => {
    const chip = document.createElement("span");
    chip.className = `security-badge${badge.tone ? ` is-${badge.tone}` : ""}`;
    chip.textContent = badge.text;
    heading.appendChild(chip);
  });
  main.appendChild(heading);
  metaLines.filter(Boolean).forEach((line) => {
    const meta = document.createElement("div");
    meta.className = "security-meta";
    meta.textContent = line;
    main.appendChild(meta);
  });
  row.appendChild(main);
  if (action) row.appendChild(action);
  return row;
}

function securityNotice(container, message) {
  const notice = document.createElement("div");
  notice.className = "notice";
  notice.textContent = message;
  container.replaceChildren(notice);
}

function methodLabel(value) {
  const key = `method.${value || "session"}`;
  const label = t(key);
  return label === key ? String(value || "") : label;
}

function renderSecurityAccount() {
  if (!securityAccountData) {
    securityAccount.replaceChildren();
    return;
  }
  const account = securityAccountData;
  const emailState = account.email_masked
    ? `${account.email_masked} (${account.email_verified ? t("security.emailVerified") : t("security.emailUnverified")})`
    : t("security.emailMissing");
  if (!securityEmailInput.value && account.email_masked) {
    // A masked value is a placeholder, not something to submit; it is shown
    // only until the reader types a real address.
    securityEmailInput.placeholder = account.email_masked;
  }
  const entries = [
    [t("security.login"), account.login],
    [t("security.role"), account.role],
    [t("security.email"), emailState],
    [t("security.twoFactor"), account.two_factor_enabled ? t("security.on") : t("security.off")],
    [t("security.lastLogin"), formatUtcStamp(account.last_login_at)],
  ];
  securityAccount.replaceChildren();
  entries.forEach(([label, value]) => {
    const status = document.createElement("div");
    status.className = "status";
    const key = document.createElement("span");
    key.className = "label";
    key.textContent = label;
    const cell = document.createElement("div");
    cell.className = "value";
    cell.textContent = value || "\u2014";
    status.append(key, cell);
    securityAccount.appendChild(status);
  });
  renderSecurityEmail();
  renderSecurityTwoFactor();
  renderSecurityYandex();
  renderSecurityCredentials();
  renderAccessRequest();
}

function renderSecurityEmail() {
  const account = securityAccountData;
  const verified = Boolean(account && account.email_verified);
  securityEmailCodeField.classList.toggle("hidden", emailChallenge === null);
  securityEmailConfirmActions.classList.toggle("hidden", emailChallenge === null);
  if (emailChallenge) {
    securityEmailHint.textContent = t("security.emailHintPending", { email: emailChallenge.destination_masked });
  } else if (verified) {
    securityEmailHint.textContent = t("security.emailHintVerified", { email: account.email_masked });
  } else {
    securityEmailHint.textContent = t("security.emailHintUnverified");
  }
}

function renderSecurityYandex() {
  const identities = (securityAccountData && securityAccountData.identities) || [];
  const linked = identities.find((item) => item.provider === "yandex") || null;
  const available = runtimeConfig.yandexLoginEnabled === true;

  // With the provider switched off the controls would only ever produce a
  // 503, so the card says nothing rather than offering a dead button.
  securityYandexLinkBtn.classList.toggle("hidden", !available || Boolean(linked));
  securityYandexUnlinkBtn.classList.toggle("hidden", !linked);
  securityYandexUnlinkField.classList.toggle("hidden", !yandexUnlinkArmed);
  securityYandexConfirmActions.classList.toggle("hidden", !yandexUnlinkArmed);

  if (!available && !linked) {
    securityYandexHint.textContent = t("security.yandexNotLinked");
    return;
  }
  if (!linked) {
    securityYandexHint.textContent = t("security.yandexNotLinked");
    return;
  }
  securityYandexHint.textContent = linked.login_hint
    ? t("security.yandexLinked", { login: linked.login_hint })
    : t("security.yandexLinkedPlain");
}

function renderSecurityTwoFactor() {
  const account = securityAccountData;
  const verified = Boolean(account && account.email_verified);
  // The server refuses to enable the factor without a verified address, so
  // the control says why instead of offering an action that would 409.
  securityTwoFactorToggle.disabled = !verified;
  securityTwoFactorToggle.checked = Boolean(account && account.two_factor_enabled);
  securityTwoFactorLabel.classList.toggle("is-disabled", !verified);
  if (!verified) {
    securityTwoFactorHint.textContent = t("security.twoFactorNeedsEmail");
    return;
  }
  securityTwoFactorHint.textContent = securityTwoFactorToggle.checked
    ? t("security.twoFactorOn")
    : t("security.twoFactorOff");
}

function renderSecurityCredentials() {
  const account = securityAccountData;
  const verified = Boolean(account && account.email_verified);
  securityCredentialsSendBtn.disabled = !verified;
  securityCredentialsCodeField.classList.toggle("hidden", credentialsChallenge === null);
  securityCredentialsConfirmActions.classList.toggle("hidden", credentialsChallenge === null);
  if (credentialsChallenge) {
    securityCredentialsHint.textContent = t("security.credentialsSent", {
      email: credentialsChallenge.destination_masked,
    });
    return;
  }
  securityCredentialsHint.textContent = verified
    ? t("security.credentialsReady")
    : t("security.credentialsNeedsEmail");
}

function clearCredentialsForm() {
  securityCurrentPassword.value = "";
  securityNewLogin.value = "";
  securityNewPassword.value = "";
  securityNewPasswordRepeat.value = "";
  securityCredentialsCodeInput.value = "";
  credentialsChallenge = null;
  resetSecurityPasswordVisibility();
  clearFieldError(securityNewPassword);
  if (typeof resetPasswordAssists === "function") resetPasswordAssists(securityNewPassword.closest(".publish-time-settings"));
}

function renderSecuritySessions() {
  if (!hasAccount) {
    securityNotice(securitySessions, t("security.authRequired"));
    securitySessionsHint.textContent = t("security.authRequired");
    revokeOtherSessionsBtn.disabled = true;
    return;
  }
  if (!securitySessionList.length) {
    securityNotice(securitySessions, t("security.sessionsEmpty"));
    securitySessionsHint.textContent = t("security.sessionsEmpty");
    revokeOtherSessionsBtn.disabled = true;
    return;
  }
  const everyone = sessionScopeIsAll();
  securitySessions.replaceChildren();
  securitySessionList.forEach((item) => {
    const badges = [];
    if (everyone) badges.push({ text: t(`role.${item.role}`) });
    badges.push({ text: methodLabel(item.auth_method) });
    if (item.current) badges.push({ text: t("security.sessionCurrent"), tone: "current" });
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = item.current ? t("security.sessionRevokeSelf") : t("security.sessionRevoke");
    button.addEventListener("click", () =>
      everyone ? revokeUserSession(item.session_id) : revokeSession(item.session_id),
    );
    const address = `${t("security.address")}: ${item.ip || t("security.unknown")}`;
    securitySessions.appendChild(
      securityRow(
        everyone ? `${item.login || "—"} · ${item.ip || t("security.unknown")}` : address,
        badges,
        [
          `${t("security.since")}: ${formatUtcStamp(item.created_at)}`,
          `${t("security.lastSeen")}: ${formatUtcStamp(item.last_seen_at)}`,
          item.user_agent ? `${t("security.device")}: ${item.user_agent}` : "",
        ],
        button,
      ),
    );
  });
  securitySessionsHint.textContent = t("security.sessionsCount", { count: securitySessionList.length });
  // Ending "the others" is an act on one's own sessions, and the service
  // scopes it that way. Offering it over everybody else's list would promise
  // something the button cannot do.
  revokeOtherSessionsBtn.disabled = everyone || securitySessionList.length < 2;
}

function renderSecurityEvents() {
  if (!hasAccount) {
    securityNotice(securityEvents, t("security.authRequired"));
    securityEventsHint.textContent = t("security.authRequired");
    securityEventsMoreBtn.disabled = true;
    return;
  }
  if (!securityEventList.length) {
    securityNotice(securityEvents, t("security.eventsEmpty"));
    securityEventsHint.textContent = t("security.eventsEmpty");
    securityEventsMoreBtn.disabled = true;
    return;
  }
  securityEvents.replaceChildren();
  securityEventList.forEach((item) => {
    const typeKey = `event.${item.event_type}`;
    const typeLabel = t(typeKey) === typeKey ? item.event_type : t(typeKey);
    const outcomeKey = `outcome.${item.outcome}`;
    const outcomeLabel = t(outcomeKey) === outcomeKey ? item.outcome : t(outcomeKey);
    const tone = item.outcome === "failure" ? "failure" : item.outcome === "denied" ? "denied" : "";
    securityEvents.appendChild(
      securityRow(
        typeLabel,
        [{ text: outcomeLabel, tone }],
        [
          formatUtcStamp(item.created_at),
          `${t("security.address")}: ${item.ip || t("security.unknown")}`,
          item.auth_method ? `${t("security.method")}: ${methodLabel(item.auth_method)}` : "",
          item.login_attempted ? `${t("security.attemptedLogin")}: ${item.login_attempted}` : "",
          item.reason ? `${t("security.reason")}: ${item.reason}` : "",
        ],
        null,
      ),
    );
  });
  securityEventsHint.textContent = t("security.eventsCount", {
    shown: securityEventList.length,
    total: securityEventTotal,
  });
  securityEventsMoreBtn.disabled = securityEventList.length >= securityEventTotal;
}

function fillSecurityFilters() {
  // Mirrors `EVENT_TYPES` in `app/security_audit.py`; `test_security_ui.py`
  // fails the build if the two lists drift apart.
  const eventTypes = [
    "login_succeeded",
    "login_failed",
    "login_throttled",
    "logout",
    "session_revoked",
    "access_denied",
    "account_bootstrapped",
    "account_reset_from_env",
    "admin_email_changed",
    "login_2fa_challenged",
    "challenge_failed",
    "email_verification_requested",
    "email_verified",
    "credentials_change_requested",
    "credentials_changed",
    "two_factor_enabled",
    "two_factor_disabled",
    "email_send_failed",
    "oauth_started",
    "oauth_denied",
    "oauth_failed",
    "identity_linked",
    "identity_unlinked",
    "account_created",
    "account_role_changed",
    "account_disabled",
    "account_enabled",
    "invite_sent",
    "invite_accepted",
    "account_registered",
    "registration_confirmed",
    "access_requested",
    "access_granted",
    "access_declined",
    "usage_repriced",
    "usage_rate_added",
    "usage_rates_checked",
    "account_budget_set",
    "budget_fx_set",
    "lead_submitted",
    "lead_updated",
    "lead_deleted",
    "landing_toggled",
    "password_reset_requested",
    "password_reset_completed",
    "password_reset_by_operator",
    "policy_gnews_mode_set",
    "topic_brief_decided",
    "topic_disputed",
    "topic_dispute_decided",
    "discovery_mode_set",
    "discovery_switch_set",
    "policy_sync_accepted",
    "topic_input_paused",
    "topic_held_for_review",
    "policy_mention_decided",
  ];
  const selectedType = securityEventTypeSelect.value;
  const selectedOutcome = securityOutcomeSelect.value;
  const selectedScope = securityScopeSelect.value;
  securityEventTypeSelect.replaceChildren();
  securityOutcomeSelect.replaceChildren();
  securityScopeSelect.replaceChildren();
  const addOption = (select, value, label) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    select.appendChild(option);
  };
  addOption(securityEventTypeSelect, "", t("security.any"));
  eventTypes.forEach((type) => {
    const key = `event.${type}`;
    addOption(securityEventTypeSelect, type, t(key) === key ? type : t(key));
  });
  addOption(securityOutcomeSelect, "", t("security.any"));
  ["success", "failure", "denied"].forEach((outcome) => {
    addOption(securityOutcomeSelect, outcome, t(`outcome.${outcome}`));
  });
  addOption(securityScopeSelect, "self", t("security.scopeSelf"));
  addOption(securityScopeSelect, "all", t("security.scopeAll"));
  securityEventTypeSelect.value = selectedType || "";
  securityOutcomeSelect.value = selectedOutcome || "";
  securityScopeSelect.value = selectedScope || "self";
  fillSessionScopeSelect();
}

function fillSessionScopeSelect() {
  const selected = securitySessionsScopeSelect.value;
  securitySessionsScopeSelect.replaceChildren();
  [
    ["self", t("security.sessionsScopeSelf")],
    ["all", t("security.sessionsScopeAll")],
  ].forEach(([value, label]) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    securitySessionsScopeSelect.appendChild(option);
  });
  securitySessionsScopeSelect.value = selected || "self";
}

function sessionScopeIsAll() {
  // The control only exists for an administrator, and the service refuses the
  // wider listing to anyone else -- so a stale selection can never widen a
  // demoted account's view.
  return isAdmin && securitySessionsScopeSelect.value === "all";
}

function sessionStatusLabel(value) {
  const key = `sessionStatus.${value || "any"}`;
  const label = t(key);
  return label === key ? String(value || "") : label;
}

function revokeReasonLabel(value) {
  if (!value) return "";
  const key = `revokeReason.${value}`;
  const label = t(key);
  // An unlisted reason renders as itself rather than vanishing: the journal is
  // the last place to hide a value because nobody wrote a translation for it.
  return label === key ? String(value) : label;
}

function fillAdminSessionFilters() {
  const selectedStatus = adminSessionStatusSelect.value;
  const selectedAccount = adminSessionAccountSelect.value;
  const addOption = (select, value, label) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    select.appendChild(option);
  };
  adminSessionStatusSelect.replaceChildren();
  ["", "active", "revoked", "expired"].forEach((status) => {
    addOption(adminSessionStatusSelect, status, sessionStatusLabel(status || "any"));
  });
  adminSessionAccountSelect.replaceChildren();
  addOption(adminSessionAccountSelect, "", t("adminSessions.allAccounts"));
  adminAccountList.forEach((item) => {
    addOption(adminSessionAccountSelect, item.account_id, item.login);
  });
  adminSessionStatusSelect.value = selectedStatus || "";
  // The account may have gone from the list between two loads; falling back to
  // "everyone" is better than filtering by an id no option carries any more.
  adminSessionAccountSelect.value = selectedAccount || "";
  if (!adminSessionAccountSelect.value) adminSessionAccountSelect.value = "";
}

function renderAdminSessions() {
  if (!isAdmin) {
    adminSessions.replaceChildren();
    return;
  }
  if (!adminSessionList.length) {
    securityNotice(adminSessions, t("adminSessions.empty"));
    adminSessionsHint.textContent = t("adminSessions.empty");
    adminSessionsMoreBtn.disabled = true;
    return;
  }
  adminSessions.replaceChildren();
  adminSessionList.forEach((item) => {
    const tone =
      item.status === "revoked" ? "failure" : item.status === "expired" ? "denied" : "";
    const badges = [
      { text: t(`role.${item.role}`) === `role.${item.role}` ? item.role || "—" : t(`role.${item.role}`) },
      { text: sessionStatusLabel(item.status), tone },
      { text: methodLabel(item.auth_method) },
    ];
    if (item.current) badges.push({ text: t("security.sessionCurrent"), tone: "current" });

    let action = null;
    if (item.status === "active") {
      action = document.createElement("button");
      action.type = "button";
      action.className = "btn";
      action.textContent = item.current
        ? t("security.sessionRevokeSelf")
        : t("security.sessionRevoke");
      action.addEventListener("click", () => revokeUserSession(item.session_id));
    }

    const reason = revokeReasonLabel(item.revoke_reason);
    adminSessions.appendChild(
      securityRow(
        // A row whose account has gone still belongs in a security log, so it
        // renders without a login rather than being dropped from the listing.
        `${item.login || "—"} · ${item.ip || t("security.unknown")}`,
        badges,
        [
          `${t("security.since")}: ${formatUtcStamp(item.created_at)}`,
          `${t("security.lastSeen")}: ${formatUtcStamp(item.last_seen_at)}`,
          `${t("adminSessions.expires")}: ${formatUtcStamp(item.expires_at)}`,
          item.revoked_at
            ? `${t("adminSessions.revokedAt")}: ${formatUtcStamp(item.revoked_at)}`
            : "",
          item.revoked_by ? `${t("adminSessions.revokedBy")}: ${item.revoked_by}` : "",
          reason ? `${t("security.reason")}: ${reason}` : "",
          item.user_agent ? `${t("security.device")}: ${item.user_agent}` : "",
        ],
        action,
      ),
    );
  });
  adminSessionsHint.textContent = `${t("adminSessions.count", {
    shown: adminSessionList.length,
    total: adminSessionTotal,
  })} ${t("adminSessions.filterHint", { timezone: readerTimezone() })}`;
  adminSessionsMoreBtn.disabled = adminSessionList.length >= adminSessionTotal;
}

async function loadAdminSessions(options = {}) {
  if (!isAdmin) {
    adminSessionList = [];
    adminSessionTotal = 0;
    renderAdminSessions();
    return;
  }
  if (!options.append) adminSessionsLimit = 25;
  const params = new URLSearchParams({
    limit: String(adminSessionsLimit),
    status: adminSessionStatusSelect.value || "all",
  });
  if (adminSessionAccountSelect.value) params.set("account_id", adminSessionAccountSelect.value);
  const from = localInputToUtcIso(adminSessionFrom.value);
  const to = localInputToUtcIso(adminSessionTo.value);
  if (from) params.set("date_from", from);
  if (to) params.set("date_to", to);
  try {
    const data = await apiFetch(`/api/admin/security/sessions?${params.toString()}`);
    adminSessionList = Array.isArray(data.items) ? data.items : [];
    adminSessionTotal = Number(data.total) || adminSessionList.length;
    renderAdminSessions();
  } catch (error) {
    adminSessionList = [];
    adminSessionTotal = 0;
    renderAdminSessions();
    adminSessionsHint.textContent = t("security.loadFailed", { detail: error.message });
  }
}

async function loadSecurityAccount() {
  if (!hasAccount) {
    securityAccountData = null;
    renderSecurityAccount();
    return;
  }
  try {
    securityAccountData = await apiFetch("/api/security/account");
  } catch (error) {
    securityAccountData = null;
    reportLoadFailure(error);
  }
  renderSecurityAccount();
}

async function loadSecuritySessions() {
  if (!hasAccount) {
    securitySessionList = [];
    renderSecuritySessions();
    return;
  }
  try {
    // The service-wide listing is a separate, administrative route rather than
    // a flag on this one, so a moderator's console cannot ask for it at all.
    const data = await apiFetch(
      sessionScopeIsAll()
        ? "/api/admin/security/sessions?status=active&limit=200"
        : "/api/security/sessions",
    );
    securitySessionList = Array.isArray(data.items) ? data.items : [];
    renderSecuritySessions();
  } catch (error) {
    securitySessionList = [];
    renderSecuritySessions();
    securitySessionsHint.textContent = t("security.loadFailed", { detail: error.message });
  }
}

async function loadSecurityEvents(options = {}) {
  if (!hasAccount) {
    securityEventList = [];
    securityEventTotal = 0;
    renderSecurityEvents();
    return;
  }
  if (!options.append) securityEventsLimit = 25;
  const params = new URLSearchParams({ limit: String(securityEventsLimit) });
  if (securityEventTypeSelect.value) params.set("event_type", securityEventTypeSelect.value);
  if (securityOutcomeSelect.value) params.set("outcome", securityOutcomeSelect.value);
  // The server refuses `scope=all` to anyone but an administrator; asking for
  // it from a moderator's console would only turn the panel into an error.
  if (isAdmin && securityScopeSelect.value === "all") params.set("scope", "all");
  try {
    const data = await apiFetch(`/api/security/events?${params.toString()}`);
    securityEventList = Array.isArray(data.items) ? data.items : [];
    securityEventTotal = Number(data.total) || securityEventList.length;
    renderSecurityEvents();
  } catch (error) {
    securityEventList = [];
    securityEventTotal = 0;
    renderSecurityEvents();
    securityEventsHint.textContent = t("security.loadFailed", { detail: error.message });
  }
}

async function loadSecurity() {
  fillSecurityFilters();
  emailChallenge = null;
  credentialsChallenge = null;
  yandexUnlinkArmed = false;
  // A sign-in or a sign-out reloads the tab; a revealed password does not
  // outlive either.
  resetSecurityPasswordVisibility();
  await loadSecurityAccount();
  await loadSecuritySessions();
  await loadSecurityEvents();
  // The accounts come first: the history's user filter is built from them.
  await loadAdminAccounts();
  fillAdminSessionFilters();
  await loadAdminSessions();
  await loadAdminLanding();
  await loadAdminLeads();
}

async function revokeUserSession(sessionId) {
  try {
    const result = await apiFetch(
      `/api/admin/security/sessions/${encodeURIComponent(sessionId)}/revoke`,
      { method: "POST", body: "{}" },
    );
    showToast(t("adminSessions.revoked"), "success");
    if (result.self) {
      // An administrator can end their own session from this list too, and the
      // service clears the cookie when they do -- the console has to follow, or
      // it keeps drawing a signed-in view that no longer authenticates.
      isModeratorAuthorized = false;
      isAdmin = false;
      refreshAuthUi();
      activateTab(document.querySelector('.tab[data-tab="public-feed"]'));
      return;
    }
    await loadSecurity();
  } catch (error) {
    showToast(t("security.revokeFailed", { detail: error.message }), "error");
  }
}

async function revokeSession(sessionId) {
  try {
    const result = await apiFetch(`/api/security/sessions/${encodeURIComponent(sessionId)}/revoke`, {
      method: "POST",
      body: "{}",
    });
    showToast(t("security.sessionRevoked"), "success");
    if (result.self) {
      // Ending the current session signs this browser out, so the whole
      // console has to fall back to the guest view.
      isModeratorAuthorized = false;
      isAdmin = false;
      refreshAuthUi();
      activateTab(document.querySelector('.tab[data-tab="public-feed"]'));
    }
    await loadSecurity();
  } catch (error) {
    showToast(t("security.revokeFailed", { detail: error.message }), "error");
  }
}

async function sendEmailCode() {
  const email = securityEmailInput.value.trim();
  securityEmailSendBtn.disabled = true;
  try {
    emailChallenge = await apiFetch("/api/security/email/start", {
      method: "POST",
      body: JSON.stringify({ email }),
    });
    renderSecurityEmail();
    securityEmailCodeInput.focus();
  } catch (error) {
    emailChallenge = null;
    renderSecurityEmail();
    securityEmailHint.textContent = t("security.sendFailed", { detail: error.message });
  } finally {
    securityEmailSendBtn.disabled = false;
  }
}

async function confirmEmailCode() {
  if (!emailChallenge) return;
  const code = securityEmailCodeInput.value.trim();
  if (!code) {
    securityEmailHint.textContent = t("security.codeRequired");
    return;
  }
  securityEmailConfirmBtn.disabled = true;
  try {
    await apiFetch("/api/security/email/verify", {
      method: "POST",
      body: JSON.stringify({ challenge_id: emailChallenge.challenge_id, code }),
    });
    emailChallenge = null;
    securityEmailCodeInput.value = "";
    securityEmailInput.value = "";
    showToast(t("security.emailConfirmed"), "success");
    await loadSecurityAccount();
  } catch (error) {
    securityEmailHint.textContent = t("security.confirmFailed", { detail: error.message });
  } finally {
    securityEmailConfirmBtn.disabled = false;
  }
}

async function toggleTwoFactor() {
  const enabled = securityTwoFactorToggle.checked;
  securityTwoFactorToggle.disabled = true;
  try {
    await apiFetch("/api/security/2fa", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
    await loadSecurityAccount();
  } catch (error) {
    securityTwoFactorHint.textContent = t("security.twoFactorFailed", { detail: error.message });
    // Put the switch back where the server still has it.
    await loadSecurityAccount();
  }
}

async function sendCredentialsCode() {
  const currentPassword = securityCurrentPassword.value;
  const newLogin = securityNewLogin.value.trim();
  const newPassword = securityNewPassword.value;
  if (!currentPassword) {
    securityCredentialsHint.textContent = t("security.currentPasswordRequired");
    return;
  }
  if (!newLogin && !newPassword) {
    securityCredentialsHint.textContent = t("security.nothingToChange");
    return;
  }
  if (newLogin && !isConsoleLogin(newLogin)) {
    setFieldError(securityNewLogin, t("form.error.login"));
    return;
  }
  if (newPassword) {
    const refusal = checkNewPassword(newPassword, [securityAccountData ? securityAccountData.login : "", newLogin]);
    if (refusal) {
      setFieldError(securityNewPassword, t("error." + refusal));
      return;
    }
  }
  // Checked here as well as by length on the server: a typo repeated into
  // both fields is the one mistake the server cannot catch.
  if (newPassword && newPassword !== securityNewPasswordRepeat.value) {
    securityCredentialsHint.textContent = t("security.passwordMismatch");
    return;
  }
  securityCredentialsSendBtn.disabled = true;
  try {
    credentialsChallenge = await apiFetch("/api/security/credentials/start", {
      method: "POST",
      body: JSON.stringify({
        current_password: currentPassword,
        new_login: newLogin || null,
        new_password: newPassword || null,
      }),
    });
    renderSecurityCredentials();
    // Sent: the passwords stay in their fields, hidden again.
    resetSecurityPasswordVisibility();
    securityCredentialsCodeInput.focus();
  } catch (error) {
    credentialsChallenge = null;
    renderSecurityCredentials();
    if (typeof error.code === "string" && error.code.startsWith("password_")) {
      setFieldError(securityNewPassword, error.message);
    } else {
      securityCredentialsHint.textContent = t("security.sendFailed", { detail: error.message });
    }
  } finally {
    securityCredentialsSendBtn.disabled = false;
  }
}

async function confirmCredentialsCode() {
  if (!credentialsChallenge) return;
  const code = securityCredentialsCodeInput.value.trim();
  if (!code) {
    securityCredentialsHint.textContent = t("security.codeRequired");
    return;
  }
  securityCredentialsConfirmBtn.disabled = true;
  try {
    const result = await apiFetch("/api/security/credentials/verify", {
      method: "POST",
      body: JSON.stringify({ challenge_id: credentialsChallenge.challenge_id, code }),
    });
    clearCredentialsForm();
    showToast(
      t("security.credentialsChanged", { count: result.revoked_sessions }),
      "success",
    );
    await loadSecurity();
  } catch (error) {
    securityCredentialsHint.textContent = t("security.confirmFailed", { detail: error.message });
  } finally {
    securityCredentialsConfirmBtn.disabled = false;
  }
}

// What a row of «Пользователи» offers about the role. There used to be two
// buttons for one request: the guest/moderator toggle (re-pointed from the
// administrator role by `admin-session-history-v1`) and «Выдать права
// модератора» of a pending request both sent `POST .../role {"role":
// "moderator"}`; the service picks the journal event from the account's state
// itself (`access_granted` when a request was open). Now there is one grant
// and one revoke (`admin-rights-owner-overview-v1`, OR-1).
//
// A registration whose address was never confirmed gets no grant: the service
// refuses it with 409 `email_unverified` whatever the status, since «disable,
// grant, enable» would otherwise walk around the check.
//
// The grant is tonal, not filled: the list carries one per guest row, and
// material-guide §1 p.1 allows one filled button in view.
function accountRoleActions(item) {
  if (item.role === "admin") return [];
  if (item.role === "moderator") {
    return [{ key: "admin.revokeModerator", tone: "reject", kind: "revoke" }];
  }
  if (item.self_registered_unverified || item.status === "pending") return [];
  const actions = [{ key: "admin.grant", tone: "tonal", kind: "grant" }];
  if (item.access_requested_at) {
    actions.push({ key: "admin.decline", tone: "reject", kind: "decline" });
  }
  return actions;
}

// «Включить» on an unconfirmed registration returns it to `pending`, not
// `active` (`admin_set_status`): the person then confirms the address with the
// code, a live one or a new one from registering again with the same login,
// address and password. It used to be refused and hidden, and a registration
// disabled before its code had no way back at all. Disabling stays possible,
// it grants nothing.
function accountStatusAction(item) {
  if (item.status !== "disabled") return { key: "admin.disable", active: false };
  return { key: "admin.enable", active: true };
}

// Why an unconfirmed registration offers no rights, and what comes next. A
// disabled one is told apart: «after the address is confirmed» can only
// happen once «Включить» has returned it to `pending`.
function unverifiedAccountNote(item) {
  if (!item.self_registered_unverified) return "";
  return t(item.status === "disabled" ? "admin.unverifiedDisabledNote" : "admin.unverifiedNote");
}

function renderAdminAccounts() {
  if (!isAdmin) {
    adminAccounts.replaceChildren();
    return;
  }
  // `ASSIGNABLE_ROLES` as the service reports them. The list used to be
  // hard-coded and still offered `admin`, a role the service pins to one
  // configured address and refuses to grant here.
  const roles = adminAccountRoles.length ? adminAccountRoles : ["moderator", "guest"];
  const selectedRole = adminInviteRole.value;
  adminInviteRole.replaceChildren();
  roles.forEach((role) => {
    const option = document.createElement("option");
    option.value = role;
    option.textContent = t(`role.${role}`);
    adminInviteRole.appendChild(option);
  });
  adminInviteRole.value = selectedRole || "moderator";

  if (!adminAccountList.length) {
    securityNotice(adminAccounts, t("admin.accountsEmpty"));
    adminAccountsHint.textContent = t("admin.accountsEmpty");
    return;
  }
  adminAccounts.replaceChildren();
  adminAccountList.forEach((item) => {
    const self = securityAccountData && item.account_id === securityAccountData.account_id;
    const badges = [{ text: t(`role.${item.role}`) }];
    badges.push({
      text: t(`status.${item.status}`),
      tone: item.status === "disabled" ? "failure" : item.status === "invited" ? "denied" : "",
    });
    if (self) badges.push({ text: t("admin.you"), tone: "current" });

    const actions = document.createElement("div");
    actions.className = "security-actions";
    // Every row carries the same labels, so the accessible name says whose
    // row a button acts on (the `surfaces.actionFor` pattern).
    const addAction = (labelKey, handler, tone) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = tone ? `btn ${tone}` : "btn";
      button.textContent = t(labelKey);
      button.setAttribute("aria-label", t("admin.actionFor", { action: t(labelKey), login: item.login }));
      button.addEventListener("click", handler);
      actions.appendChild(button);
    };
    // The administrator's role follows ADMIN_EMAIL rather than any decision
    // made here: the service answers 422 to granting it and 409 to taking it
    // away, so `accountRoleActions` offers that row nothing.
    const roleHandlers = {
      grant: () => setModeratorRights(item, true),
      revoke: () => setModeratorRights(item, false),
      decline: () => declineAccess(item.account_id),
    };
    if (item.access_requested_at) {
      badges.push({ text: t("admin.pending"), tone: "denied" });
    }
    accountRoleActions(item).forEach((action) => {
      addAction(action.key, roleHandlers[action.kind], action.tone);
    });
    const statusAction = accountStatusAction(item);
    if (statusAction) {
      addAction(statusAction.key, () => setAccountStatus(item.account_id, statusAction.active));
    }
    addAction("admin.revokeSessions", () => revokeAccountSessions(item.account_id));
    if (item.status === "invited") {
      addAction("admin.resend", () => resendInvite(item.account_id));
    }

    adminAccounts.appendChild(
      securityRow(
        item.login,
        badges,
        [
          item.email_masked ? `${t("security.email")}: ${item.email_masked}` : "",
          // Why the row offers no rights, and what comes next. A neutral
          // line, not a red badge -- nothing failed.
          unverifiedAccountNote(item),
          item.access_request_note ? `${t("security.accessNote")}: ${item.access_request_note}` : "",
          `${t("security.lastLogin")}: ${formatUtcStamp(item.last_login_at)}`,
        ],
        actions,
      ),
    );
  });
  adminAccountsHint.textContent = t("admin.accountsCount", {
    count: adminAccountList.length,
  });
}

function renderAccessRequest() {
  const account = securityAccountData;
  if (!account) return;
  const requested = Boolean(account.access_requested_at);
  accessRequestBtn.disabled = requested;
  accessRequestNote.disabled = requested;
  accessRequestHint.textContent = requested
    ? t("security.accessPending", { stamp: formatUtcStamp(account.access_requested_at) })
    : t("security.accessReady");
}

async function requestAccess() {
  accessRequestBtn.disabled = true;
  try {
    await apiFetch("/api/security/access-request", {
      method: "POST",
      body: JSON.stringify({ note: accessRequestNote.value.trim() }),
    });
    showToast(t("security.accessSent"), "success");
    await loadSecurityAccount();
  } catch (error) {
    accessRequestHint.textContent = t("security.accessFailed", { detail: error.message });
    accessRequestBtn.disabled = false;
  }
}

async function loadAdminAccounts() {
  if (!isAdmin) {
    adminAccountList = [];
    renderAdminAccounts();
    return;
  }
  try {
    const data = await apiFetch("/api/admin/accounts");
    adminAccountList = Array.isArray(data.items) ? data.items : [];
    adminAccountRoles = Array.isArray(data.roles) ? data.roles : [];
    renderAdminAccounts();
    return true;
  } catch (error) {
    adminAccountList = [];
    renderAdminAccounts();
    // The failure used to be swallowed, so an unreachable service and an empty
    // service looked exactly alike in the one panel that grants access.
    adminAccountsHint.textContent = t("security.loadFailed", { detail: error.message });
    return false;
  }
}


// --- The switch of the «Для бизнеса» page (`presale-landing-leads-v1`) ------
//
// The page is static; the service holds the switch and every page of the site
// asks it on load (`app/landing.py`). The administrator flips it here, and the
// showcase shows its footer link to the page only while the page is on.

async function loadAdminLanding() {
  if (!isAdmin) {
    renderAdminLanding(null);
    return;
  }
  try {
    renderAdminLanding(await apiFetch("/api/admin/landing"));
  } catch (error) {
    renderAdminLanding(null);
    adminLandingState.textContent = t("security.loadFailed", { detail: error.message });
  }
}

async function saveLandingEnabled(enabled) {
  adminLandingSwitch.disabled = true;
  try {
    const data = await apiFetch("/api/admin/landing", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    });
    renderAdminLanding(data);
    applyLandingState(data);
    showToast(t(enabled ? "adminLanding.savedOn" : "adminLanding.savedOff"), "success");
  } catch (error) {
    showToast(error.message, "error");
    // Put the switch back where the service says it is.
    await loadAdminLanding();
  }
}

// The form on the page needs two things: the server's `LEADS_ENABLED` (on
// by default; `false` is the operator's hard off) and the page switched on.
// The pages ask the service on every load, so nothing in the build can keep
// an open intake from showing the form.
function landingLeadsKey(data) {
  if (!data.leads_configured) return "adminLanding.leadsServerOff";
  if (!data.enabled) return "adminLanding.leadsPageOff";
  return "adminLanding.leadsOpen";
}

function renderAdminLanding(data) {
  if (!data) {
    adminLandingSwitch.checked = false;
    adminLandingSwitch.disabled = true;
    adminLandingLeads.textContent = "";
    return;
  }
  adminLandingSwitch.disabled = false;
  adminLandingSwitch.checked = Boolean(data.enabled);
  const changed = data.updated_at
    ? t("adminLanding.changed", { when: formatUtcStamp(data.updated_at), who: data.updated_by || "—" })
    : "";
  adminLandingState.textContent = [t(data.enabled ? "adminLanding.on" : "adminLanding.off"), changed]
    .filter(Boolean)
    .join(" ");
  adminLandingLeads.textContent = t(landingLeadsKey(data));
}

// The Metrika counter the document loads in its head. A goal never breaks the
// page: without the counter (a blocker) or with a failing one it is silence.
const METRIKA_ID = 112013823;

function reachGoal(name, params) {
  if (typeof ym !== "function") return;
  try {
    ym(METRIKA_ID, "reachGoal", name, params);
  } catch (_error) {
    // Analytics is not the reader's problem.
  }
}

// The showcase's two ways to the offer, the top bar and the footer
// (`presale-landing-leads-v1`, D17). A click on either is the first step of
// the funnel, counted with the place it came from next to the landing's own
// `lead_cta_click`.
function trackBusinessLinks() {
  [[topbarBusinessLink, "header"], [footerBusinessLink, "footer"]].forEach(([link, placement]) => {
    if (link) link.addEventListener("click", () => reachGoal("business_nav_click", { placement }));
  });
}

async function loadLandingState() {
  try {
    applyLandingState(await apiFetch("/api/public/landing"));
  } catch (_error) {
    // The showcase works without the answer; the links simply stay hidden.
  }
}

// Both links lead to the page only while it is on: a page that is off sends
// its visitor straight back here. «Оставить заявку» of the top bar leads to
// the page's form, so it follows the same switch.
function applyLandingState(state) {
  const enabled = Boolean(state && state.enabled);
  [topbarBusinessLink, topbarLeadLink, footerBusinessLink].forEach((link) => {
    if (link) link.hidden = !enabled;
  });
  refreshTopbarActions();
}

// The visitor's two doors of the top bar (`presale-header-and-max-examples-v1`,
// OR-10): «Регистрация» for a reader without an account -- the rule of the
// footer's «Вход для редакции» -- and «Оставить заявку» while the offer page
// is on (`applyLandingState`). A group left with no door is hidden whole: its
// empty cell would still take a column of the bar and a gap.
function refreshTopbarActions() {
  if (topbarRegisterBtn) topbarRegisterBtn.hidden = hasAccount;
  if (topbarActions) {
    topbarActions.hidden = [topbarRegisterBtn, topbarLeadLink].every((door) => !door || door.hidden);
  }
}

// Each door is a Metrika goal next to `business_nav_click`, so the funnel
// shows which one a visitor took.
function trackTopbarActions() {
  if (topbarLeadLink) {
    topbarLeadLink.addEventListener("click", () => reachGoal("lead_nav_click", { placement: "header" }));
  }
  if (topbarRegisterBtn) {
    topbarRegisterBtn.addEventListener("click", () => reachGoal("register_nav_click", { placement: "header" }));
  }
}

adminLandingSwitch.addEventListener("change", () => {
  void saveLandingEnabled(adminLandingSwitch.checked);
});

// --- Applications from the landing page (`presale-landing-leads-v1`) --------
//
// The same rows as the accounts card: a title, chips, meta lines, actions.
// Every string a visitor typed reaches the DOM through `textContent` only.

const LEAD_STATUSES = ["new", "contacted", "closed"];
const LEAD_CLOSED_REASONS = ["pilot_started", "declined", "no_response", "spam"];

function leadStatusTone(status) {
  if (status === "new") return "current";
  if (status === "closed") return "denied";
  return "";
}

function leadStatusSelect(item) {
  const select = document.createElement("select");
  select.className = "auth-input";
  select.setAttribute("aria-label", t("adminLeads.statusAria"));
  LEAD_STATUSES.forEach((status) => {
    if (status === "closed") {
      // Closing needs a reason -- that is what makes the funnel measurable.
      LEAD_CLOSED_REASONS.forEach((reason) => {
        const option = document.createElement("option");
        option.value = `closed:${reason}`;
        option.textContent = `${t("leadStatus.closed")} — ${t(`leadReason.${reason}`)}`;
        select.appendChild(option);
      });
      return;
    }
    const option = document.createElement("option");
    option.value = status;
    option.textContent = t(`leadStatus.${status}`);
    select.appendChild(option);
  });
  select.value = item.status === "closed" ? `closed:${item.closed_reason || "declined"}` : item.status;
  select.addEventListener("change", () => updateLeadStatus(item, select.value));
  return select;
}

function renderAdminLeads() {
  if (!isAdmin) {
    adminLeads.replaceChildren();
    return;
  }
  adminLeadsCount.textContent = t("adminLeads.count", { count: adminLeadsTotal });
  if (!adminLeadList.length) {
    securityNotice(adminLeads, t("adminLeads.empty"));
    adminLeadsHint.textContent = t("adminLeads.empty");
    return;
  }
  adminLeads.replaceChildren();
  adminLeadList.forEach((item) => {
    const badges = [{ text: t(`leadStatus.${item.status}`), tone: leadStatusTone(item.status) }];
    if (item.closed_reason) badges.push({ text: t(`leadReason.${item.closed_reason}`) });
    if (item.interest) badges.push({ text: t(`leadInterest.${item.interest}`) });
    const source = item.utm && item.utm.utm_source ? item.utm.utm_source : "—";
    const meta = [
      [item.email, item.phone, item.company].filter(Boolean).join(" · "),
      item.message || "",
      t("adminLeads.meta", { created: formatUtcStamp(item.created_at), source, language: item.language || "—" }),
      item.admin_note ? t("adminLeads.note", { note: item.admin_note }) : "",
    ];
    const actions = document.createElement("div");
    actions.className = "security-actions";
    actions.appendChild(leadStatusSelect(item));
    const remove = document.createElement("button");
    remove.className = "btn reject";
    remove.type = "button";
    remove.textContent = t("adminLeads.delete");
    remove.addEventListener("click", () => deleteLead(item));
    actions.appendChild(remove);
    adminLeads.appendChild(securityRow(item.name || item.email, badges, meta, actions));
  });
  adminLeadsHint.textContent = t("adminLeads.loaded", { shown: adminLeadList.length, count: adminLeadsTotal });
}

async function loadAdminLeads() {
  if (!isAdmin) {
    adminLeadList = [];
    adminLeadsTotal = 0;
    renderAdminLeads();
    return;
  }
  const status = adminLeadsFilter.value || "all";
  try {
    const data = await apiFetch(`/api/admin/leads?status=${encodeURIComponent(status)}&limit=100`);
    adminLeadList = Array.isArray(data.items) ? data.items : [];
    adminLeadsTotal = Number(data.total) || 0;
    renderAdminLeads();
  } catch (error) {
    adminLeadList = [];
    adminLeadsTotal = 0;
    renderAdminLeads();
    adminLeadsHint.textContent = t("security.loadFailed", { detail: error.message });
  }
}

async function updateLeadStatus(item, value) {
  const [status, reason] = value.split(":");
  const body = { status, closed_reason: status === "closed" ? reason : null };
  try {
    await apiFetch(`/api/admin/leads/${encodeURIComponent(item.lead_id)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    showToast(t("adminLeads.updated"), "success");
  } catch (error) {
    showToast(error.message, "error");
  }
  await loadAdminLeads();
}

async function deleteLead(item) {
  if (!window.confirm(t("adminLeads.confirmDelete"))) return;
  try {
    await apiFetch(`/api/admin/leads/${encodeURIComponent(item.lead_id)}`, { method: "DELETE" });
    showToast(t("adminLeads.deleted"), "success");
  } catch (error) {
    showToast(error.message, "error");
  }
  await loadAdminLeads();
}

adminLeadsFilter.addEventListener("change", () => {
  loadAdminLeads();
});

async function adminAction(request, successKey, extra) {
  try {
    const result = await request();
    showToast(t(successKey, extra ? extra(result) : undefined), "success");
    // A role or a status change moves somebody in or out of the owner
    // selector. Only a list that did load is passed on: an empty one after a
    // failure would read as "every moderator is gone".
    if (await loadAdminAccounts()) await refreshOwnerAccounts(adminAccountList);
    await loadSecuritySessions();
  } catch (error) {
    showToast(t("admin.actionFailed", { detail: error.message }), "error");
  }
}

// The one handler of both role buttons. Granting is undone by the button that
// replaces it, so it does not ask; revoking closes somebody's desk at once, so
// it names the person and what follows -- only what the code does: the role
// is re-read on every request (`load_active_session`), the scheduler passes
// only active moderators (`_scheduled_owners`), and nothing but the role is
// written. Open sessions are not ended; they simply lose the rights.
async function setModeratorRights(item, grant) {
  if (!grant && !window.confirm(t("admin.confirmRevokeModerator", { login: item.login }))) return;
  await adminAction(
    () => apiFetch(`/api/admin/accounts/${encodeURIComponent(item.account_id)}/role`, {
      method: "POST",
      body: JSON.stringify({ role: grant ? "moderator" : "guest" }),
    }),
    grant ? "admin.granted" : "admin.revoked",
    () => ({ login: item.login }),
  );
}

function setAccountStatus(accountId, active) {
  return adminAction(
    () => apiFetch(`/api/admin/accounts/${encodeURIComponent(accountId)}/status`, {
      method: "POST",
      body: JSON.stringify({ active }),
    }),
    "admin.statusChanged",
  );
}

function revokeAccountSessions(accountId) {
  return adminAction(
    () => apiFetch(`/api/admin/accounts/${encodeURIComponent(accountId)}/revoke-sessions`, {
      method: "POST",
      body: "{}",
    }),
    "admin.sessionsRevoked",
    (result) => ({ count: result.revoked }),
  );
}

function declineAccess(accountId) {
  return adminAction(
    () => apiFetch(
      `/api/admin/accounts/${encodeURIComponent(accountId)}/access-request/decline`,
      { method: "POST", body: "{}" },
    ),
    "admin.declined",
  );
}

function resendInvite(accountId) {
  return adminAction(
    () => apiFetch(`/api/admin/accounts/${encodeURIComponent(accountId)}/invite`, {
      method: "POST",
      body: "{}",
    }),
    "admin.resent",
  );
}

async function inviteAccount() {
  const login = adminInviteLogin.value.trim();
  const email = adminInviteEmail.value.trim();
  if (!login || !email) {
    adminInviteHint.textContent = t("admin.inviteIncomplete");
    return;
  }
  // The service's rule, checked the way the service reads a login (trimmed,
  // lowercased): "ab" used to go out and come back as a refusal nobody could
  // place. What was typed is sent as is; the service stores it lowercased.
  if (!isConsoleLogin(login)) {
    setFieldError(adminInviteLogin, t("form.error.login"));
    return;
  }
  adminInviteBtn.disabled = true;
  try {
    const result = await apiFetch("/api/admin/accounts", {
      method: "POST",
      body: JSON.stringify({ login, email, role: adminInviteRole.value }),
    });
    adminInviteLogin.value = "";
    adminInviteEmail.value = "";
    adminInviteHint.textContent = t("admin.inviteSent", { email: result.destination_masked });
    showToast(t("admin.inviteSent", { email: result.destination_masked }), "success");
    await loadAdminAccounts();
  } catch (error) {
    adminInviteHint.textContent = t("admin.inviteFailed", { detail: error.message });
  } finally {
    adminInviteBtn.disabled = false;
  }
}

async function startYandexHandshake(mode) {
  const target = `${window.location.origin}${window.location.pathname}`;
  const query = new URLSearchParams({ mode, redirect_to: target.replace(/\/$/, "") });
  try {
    const data = await apiFetch(`/api/auth/yandex/start?${query.toString()}`);
    // The endpoint returns a URL rather than redirecting, because `fetch`
    // would swallow a redirect into an opaque response.
    window.location.assign(data.authorize_url);
  } catch (error) {
    showToast(t("security.yandexFailed", { detail: error.message }), "error");
  }
}

async function confirmYandexUnlink() {
  const password = securityYandexPassword.value;
  if (!password) {
    securityYandexHint.textContent = t("security.currentPasswordRequired");
    return;
  }
  securityYandexConfirmBtn.disabled = true;
  try {
    await apiFetch("/api/security/yandex/unlink", {
      method: "POST",
      body: JSON.stringify({ current_password: password }),
    });
    yandexUnlinkArmed = false;
    securityYandexPassword.value = "";
    resetSecurityPasswordVisibility();
    showToast(t("security.yandexUnlinked"), "success");
    await loadSecurity();
  } catch (error) {
    securityYandexHint.textContent = t("security.yandexFailed", { detail: error.message });
  } finally {
    securityYandexConfirmBtn.disabled = false;
  }
}

// The handshake comes back as a fragment so the outcome never reaches a
// server log. It is read once and then cleared from the address bar.
function consumeAuthFragment() {
  const outcome = (window.location.hash || "").replace(/^#auth=/, "");
  if (!outcome || outcome === window.location.hash) return;
  const messages = {
    ok: ["auth.signedIn", "success"],
    linked: ["security.yandexLinkedToast", "success"],
    yandex_taken: ["security.yandexTakenToast", "error"],
    yandex_not_linked: ["auth.yandexNotLinked", "error"],
    denied: ["auth.yandexDenied", "error"],
    error: ["auth.yandexError", "error"],
  };
  const entry = messages[outcome];
  try {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch (_) { /* a blocked history API must not swallow the message */ }
  if (entry) showToast(t(entry[0]), entry[1]);
}

async function loadPipeline() {
  if (!isModeratorAuthorized) {
    pipelineList.innerHTML = "<div class='status'><span class='label'>Pipeline</span><div class='value'>Moderator sign-in required</div></div>";
    renderPromptLogs(pipelinePromptLogs, [], "Moderator sign-in required");
    return;
  }
  if (ownerScopeIsAll()) {
    renderPipelineOverview();
    return;
  }
  try {
    const data = await apiFetch("/api/pipeline/status/latest");
    const stages = Array.isArray(data.stages) ? data.stages : [];
    pipelineList.replaceChildren();
    applyDaySummary(data.summary || null);
    renderPromptLogs(
      pipelinePromptLogs,
      data.prompt_logs,
      "No prompt logs are available for the latest draft.",
    );
    stages.forEach((stage) => {
      const styleClass = stage.status === "done"
        ? "ok"
        : (stage.status === "failed" ? "danger" : (stage.status === "degraded" || stage.status === "running" ? "warn" : ""));
      const extra = stage.deadline_at ? ` · deadline: ${formatDate(stage.deadline_at)}` : "";
      const item = document.createElement("div");
      item.className = "status";
      const label = document.createElement("span");
      label.className = "label";
      label.textContent = stage.name || "unknown";
      const value = document.createElement("div");
      value.className = `value ${styleClass}`;
      // A day of the search waiting for the moderator is said in words (step DS-4.3, `12` Д3).
      const words = typeof pipelineStageWords === "function" ? pipelineStageWords(stage, data) : "";
      value.textContent = words || `${stage.status || "unknown"}: ${stage.result || "n/a"}${extra}`;
      if (words) value.setAttribute("title", String(stage.result || ""));
      item.append(label, value);
      pipelineList.appendChild(item);
    });
    // The day of the search without its draft: its stages, «Собрать всё равно», «Искать заново».
    if (typeof renderOpsLiveDay === "function") renderOpsLiveDay(data);
  } catch (error) {
    if (typeof renderOpsLiveDay === "function") renderOpsLiveDay(null);
    pipelineList.replaceChildren();
    const item = document.createElement("div");
    item.className = "status";
    const label = document.createElement("span");
    label.className = "label";
    label.textContent = "Pipeline";
    const value = document.createElement("div");
    value.className = "value danger";
    value.textContent = error.message;
    item.append(label, value);
    pipelineList.appendChild(item);
    renderPromptLogs(pipelinePromptLogs, [], `Could not load prompt logs: ${error.message}`);
  }
}

// The release status is one owner's run. Under «Все владельцы (обзор)» the
// status route does not refuse -- it quietly answers with the administrator's
// run -- so the tab asks nobody and says, calmly, to pick an owner.
function renderPipelineOverview() {
  pipelineList.replaceChildren();
  const item = document.createElement("div");
  item.className = "status";
  const label = document.createElement("span");
  label.className = "label";
  label.textContent = t("owner.all");
  const value = document.createElement("div");
  value.className = "value";
  value.textContent = t("owner.pickForStatus");
  item.append(label, value);
  pipelineList.appendChild(item);
  renderPromptLogs(pipelinePromptLogs, [], t("owner.pickForStatus"));
  applyDaySummary(null);
  if (typeof renderOpsLiveDay === "function") renderOpsLiveDay(null);
}

// "DeepSeek · deepseek-v4-flash": the network and the model id the
// active preset makes it call, so switching a preset is visible in the
// field itself and not only in the hint under it. `Auto` names the
// network the configuration resolves to; Local has no model.
function providerOptionLabel(option) {
  return option.model ? option.label + " · " + option.model : option.label;
}

function fillProviderSelect(select, options, selected) {
  select.replaceChildren();
  const items = Array.isArray(options) ? options : [];
  items.forEach((option) => {
    const node = document.createElement("option");
    node.value = option.value;
    node.textContent = option.available
      ? providerOptionLabel(option)
      : t("providers.noKey", { label: providerOptionLabel(option) });
    // A provider without credentials would fail the next generation run.
    node.disabled = option.available === false;
    node.selected = option.value === selected;
    select.appendChild(node);
  });
}

// The line under the provider selects when there is nothing to show. Under
// the overview it stays empty: the preset line above already says why.
function providerUnavailableHint() {
  if (!isModeratorAuthorized) return t("providers.authRequired");
  return ownerScopeIsAll() ? "" : t("providers.loadFailed");
}

function renderProviderSettings(data) {
  // The providers are one owner's; the overview has none, whatever it is
  // handed, so no later redraw can switch the form back on.
  const overview = ownerScopeIsAll();
  providerSettings = overview ? null : data || null;
  const editable = isModeratorAuthorized && !overview && !providerSaveInFlight;
  [contentProviderSelect, imageProviderSelect, saveProvidersBtn].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  if (!providerSettings) {
    contentProviderSelect.replaceChildren();
    imageProviderSelect.replaceChildren();
    providerHint.textContent = providerUnavailableHint();
    return;
  }
  fillProviderSelect(
    contentProviderSelect,
    providerSettings.content_options,
    providerSettings.content_provider,
  );
  fillProviderSelect(
    imageProviderSelect,
    providerSettings.image_options,
    providerSettings.image_provider,
  );
  writeProviderHint();
  renderPresetChoice();
}

function renderPublishTime(data) {
  // The schedule is one owner's (see `renderProviderSettings`).
  const overview = ownerScopeIsAll();
  publishTimeSettings = overview ? null : data || null;
  const editable = isModeratorAuthorized && !overview && !publishTimeSaveInFlight;
  [publishTimeHourSelect, publishTimeMinuteSelect, savePublishTimeBtn, resetPublishTimeBtn].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  if (!publishTimeSettings) {
    writePublishTime("");
    publishTimeHint.textContent = !isModeratorAuthorized
      ? t("publishTime.authRequired")
      : overview ? t("owner.singleOnly") : t("publishTime.loadFailed");
    // The switch must not keep the previous owner's state on screen.
    renderPublishAutomation(null, false);
    return;
  }
  // Only overwrite the picker when it is not being edited, so a save that
  // re-renders mid-choice does not fight the moderator for the field.
  if (!publishTimePickerBusy()) {
    writePublishTime(publishTimeSettings.publish_time || "");
  }
  // `reset` is only meaningful once there is something to reset.
  resetPublishTimeBtn.disabled = !editable || !publishTimeSettings.is_custom;
  const common = {
    time: publishTimeSettings.publish_time || "n/a",
    tz: publishTimeSettings.timezone || "n/a",
    window: publishTimeSettings.draft_window_opens_at || "n/a",
  };
  publishTimeHint.textContent = publishTimeSettings.is_custom
    ? t("publishTime.hintCustom", {
        ...common,
        actor: publishTimeSettings.updated_by || "n/a",
        stamp: formatPlanStamp(publishTimeSettings.updated_at) || "n/a",
      })
    : t("publishTime.hintEnv", common);
  renderPublishAutomation(publishTimeSettings, editable);
}

// Whether the scheduler prepares and releases this desk's day by itself. The
// switch is the setting; the line under it says what that means here, because
// "on" means the site for the administrator and the owner's own channels for
// everybody else (`owner-scheduler-v1`).
function renderPublishAutomation(data, editable) {
  const toggle = document.getElementById("publishTimeAutomation");
  const state = document.getElementById("opsPublishTimeState");
  if (toggle) {
    toggle.checked = Boolean(data && data.daily_schedule_enabled);
    toggle.disabled = !editable || ownerScopeIsAll();
  }
  if (state) {
    if (ownerScopeIsAll()) {
      state.textContent = t("owner.singleOnly");
      return;
    }
    const owner = ownerViewingLabel();
    const status = data && data.daily_schedule_enabled
      ? t("publishTime.automationOn", { time: (data && data.publish_time) || "n/a" })
      : t("publishTime.automationOff");
    state.textContent = owner ? `${status} · ${t("owner.viewing", { owner })}` : status;
  }
}

// The name of the desk on screen, for the administrator looking at somebody
// else's. Their own desk needs no label.
function ownerViewingLabel() {
  if (!isAdmin || ownerScope === OWNER_SCOPE_OWN) return "";
  const account = ownerAccounts.find((item) => item.account_id === ownerScope);
  return account ? ownerLabel(account) : "";
}

async function savePublishAutomation(enabled) {
  try {
    const data = await apiFetch("/api/moderation/schedule/automation", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
    renderPublishTime(data);
    showToast(t(enabled ? "publishTime.automationSaved" : "publishTime.automationCleared"), "success");
  } catch (error) {
    showToast(error.message, "error");
    // Put the switch back where the service says it is.
    await loadPublishTime();
  }
}

async function loadPublishTime() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    renderPublishTime(null);
    return;
  }
  try {
    renderPublishTime(await apiFetch("/api/moderation/schedule"));
  } catch (error) {
    renderPublishTime(null);
    reportLoadFailure(error);
  }
}

async function savePublishTime() {
  if (publishTimeSaveInFlight || !publishTimeSettings) return;
  const value = readPublishTime();
  // Both selects are filled 00-23 / 00-59; an empty value means nothing is chosen.
  if (!/^\d{2}:\d{2}$/.test(value)) {
    publishTimeHint.textContent = t("publishTime.invalid");
    return;
  }
  publishTimeSaveInFlight = true;
  renderPublishTime(publishTimeSettings);
  try {
    const data = await apiFetch("/api/moderation/schedule", {
      method: "POST",
      body: JSON.stringify({ publish_time: value }),
    });
    publishTimeSaveInFlight = false;
    renderPublishTime(data);
    showToast(t("publishTime.saved", { time: data.publish_time }), "success");
    // The pipeline card states when the day's window opens, and that moved.
    await loadPipeline();
  } catch (error) {
    publishTimeSaveInFlight = false;
    // Restore the stored value so the console never shows an unsaved time.
    await loadPublishTime();
    showToast(t("publishTime.saveFailed", { detail: error.message }), "error");
  }
}

async function resetPublishTime() {
  if (publishTimeSaveInFlight) return;
  publishTimeSaveInFlight = true;
  renderPublishTime(publishTimeSettings);
  try {
    const data = await apiFetch("/api/moderation/schedule/reset", { method: "POST" });
    publishTimeSaveInFlight = false;
    renderPublishTime(data);
    showToast(t("publishTime.resetDone", { time: data.publish_time }), "success");
    await loadPipeline();
  } catch (error) {
    publishTimeSaveInFlight = false;
    await loadPublishTime();
    showToast(t("publishTime.saveFailed", { detail: error.message }), "error");
  }
}

// --- Article length «от и до» (`post-body-length-range-v1`) -------------------

// Both fields as whole numbers inside the bounds and far enough apart; marks
// the offending field. `{ok, min, max}`.
function readBodyLengthPair(minInput, maxInput) {
  const bounds = { min: BODY_LENGTH_FLOOR, max: BODY_LENGTH_CEILING };
  const low = parseIntegerField(minInput.value, bounds);
  const high = parseIntegerField(maxInput.value, bounds);
  markFieldInvalid(minInput, !low.ok);
  markFieldInvalid(maxInput, !high.ok);
  if (!low.ok || !high.ok) return { ok: false };
  if (high.value - low.value < BODY_LENGTH_GAP) {
    markFieldInvalid(maxInput, true);
    return { ok: false };
  }
  return { ok: true, min: low.value, max: high.value };
}

function bodyLengthInvalidText() {
  return t("length.invalid", {
    floor: BODY_LENGTH_FLOOR,
    ceiling: BODY_LENGTH_CEILING,
    gap: BODY_LENGTH_GAP,
  });
}

function renderBodyLength(data) {
  // The range is one owner's (see `renderProviderSettings`).
  const overview = ownerScopeIsAll();
  bodyLength = overview ? null : data || null;
  const editable = isModeratorAuthorized && !overview && !bodyLengthSaveInFlight;
  [bodyLengthMinInput, bodyLengthMaxInput, saveBodyLengthBtn, resetBodyLengthBtn].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  renderGenerateLength();
  if (!bodyLength) {
    bodyLengthMinInput.value = "";
    bodyLengthMaxInput.value = "";
    bodyLengthHint.textContent = !isModeratorAuthorized
      ? t("length.authRequired")
      : overview ? t("owner.singleOnly") : t("length.loadFailed");
    return;
  }
  if (document.activeElement !== bodyLengthMinInput) bodyLengthMinInput.value = String(bodyLength.min_chars);
  if (document.activeElement !== bodyLengthMaxInput) bodyLengthMaxInput.value = String(bodyLength.max_chars);
  resetBodyLengthBtn.disabled = !editable || !bodyLength.is_custom;
  const range = { min: bodyLength.min_chars, max: bodyLength.max_chars };
  bodyLengthHint.textContent = bodyLength.is_custom
    ? t("length.hintCustom", {
        ...range,
        actor: bodyLength.updated_by || "n/a",
        stamp: formatPlanStamp(bodyLength.updated_at) || "n/a",
      })
    : t("length.hintEnv", range);
}

// The desk's one-off fields start from the owner's range every time it loads.
// «Сгенерировать сейчас» writes the caller's own draft, so the one-off range is
// offered only on the caller's own desk, never while viewing another owner.
function renderGenerateLength() {
  if (!generateLengthPanel) return;
  generateLengthPanel.hidden = isAdmin && ownerScope !== OWNER_SCOPE_OWN;
  if (!bodyLength) {
    generateLengthSummary.textContent = t("length.generateTitle");
    return;
  }
  generateLengthSummary.textContent = t("length.generateSummary", {
    min: bodyLength.min_chars,
    max: bodyLength.max_chars,
  });
  if (document.activeElement !== generateMinCharsInput) generateMinCharsInput.value = String(bodyLength.min_chars);
  if (document.activeElement !== generateMaxCharsInput) generateMaxCharsInput.value = String(bodyLength.max_chars);
  generateLengthHint.textContent = t("length.generateHint");
}

// What «Сгенерировать сейчас» sends: nothing when the fields hold the owner's
// range and «Запомнить» is not ticked, so an untouched desk asks exactly as before.
function generateLengthChoice() {
  if (!generateLengthPanel || generateLengthPanel.hidden || !bodyLength) {
    return { ok: true, bodyLength: null, remember: false };
  }
  const remember = Boolean(generateRememberLength.checked);
  // Untouched fields send nothing before anything is checked: they hold the
  // range in force, which may be an operator's `.env` pair outside the bounds
  // an owner may choose, and refusing the button for it would block the desk.
  const changed = generateMinCharsInput.value.trim() !== String(bodyLength.min_chars)
    || generateMaxCharsInput.value.trim() !== String(bodyLength.max_chars);
  if (!changed && !remember) return { ok: true, bodyLength: null, remember: false };
  const pair = readBodyLengthPair(generateMinCharsInput, generateMaxCharsInput);
  if (!pair.ok) {
    generateLengthHint.textContent = bodyLengthInvalidText();
    return { ok: false };
  }
  return { ok: true, bodyLength: { min_chars: pair.min, max_chars: pair.max }, remember };
}

async function loadBodyLength() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    renderBodyLength(null);
    return;
  }
  try {
    renderBodyLength(await apiFetch("/api/moderation/body-length"));
  } catch (error) {
    renderBodyLength(null);
    reportLoadFailure(error);
  }
}

async function saveBodyLength() {
  if (bodyLengthSaveInFlight || !bodyLength) return;
  const pair = readBodyLengthPair(bodyLengthMinInput, bodyLengthMaxInput);
  if (!pair.ok) {
    bodyLengthHint.textContent = bodyLengthInvalidText();
    return;
  }
  bodyLengthSaveInFlight = true;
  renderBodyLength(bodyLength);
  try {
    const data = await apiFetch("/api/moderation/body-length", {
      method: "POST",
      body: JSON.stringify({ min_chars: pair.min, max_chars: pair.max }),
    });
    bodyLengthSaveInFlight = false;
    renderBodyLength(data);
    showToast(t("length.saved", { min: data.min_chars, max: data.max_chars }), "success");
  } catch (error) {
    bodyLengthSaveInFlight = false;
    // Restore the stored range so the console never shows an unsaved value.
    await loadBodyLength();
    showToast(t("length.saveFailed", { detail: error.message }), "error");
  }
}

async function resetBodyLength() {
  if (bodyLengthSaveInFlight) return;
  bodyLengthSaveInFlight = true;
  renderBodyLength(bodyLength);
  try {
    const data = await apiFetch("/api/moderation/body-length/reset", { method: "POST" });
    bodyLengthSaveInFlight = false;
    renderBodyLength(data);
    showToast(t("length.resetDone", { min: data.min_chars, max: data.max_chars }), "success");
  } catch (error) {
    bodyLengthSaveInFlight = false;
    await loadBodyLength();
    showToast(t("length.saveFailed", { detail: error.message }), "error");
  }
}

function renderLanguageQuota(data) {
  // The quota is one owner's (see `renderProviderSettings`).
  const overview = ownerScopeIsAll();
  languageQuota = overview ? null : data || null;
  const editable = isModeratorAuthorized && !overview && !quotaSaveInFlight;
  [quotaInput, saveQuotaBtn, resetQuotaBtn].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  if (!languageQuota) {
    quotaInput.value = "";
    quotaHint.textContent = !isModeratorAuthorized
      ? t("quota.authRequired")
      : overview ? t("owner.singleOnly") : t("quota.loadFailed");
    return;
  }
  if (document.activeElement !== quotaInput) {
    quotaInput.value = String(languageQuota.ru_percent);
  }
  resetQuotaBtn.disabled = !editable || !languageQuota.is_custom;
  const common = {
    ru: languageQuota.ru_percent,
    en: languageQuota.en_percent,
    items: languageQuota.items_per_post,
    ruItems: languageQuota.target_ru_items,
    enItems: languageQuota.target_en_items,
  };
  quotaHint.textContent = languageQuota.is_custom
    ? t("quota.hintCustom", {
        ...common,
        actor: languageQuota.updated_by || "n/a",
        stamp: formatPlanStamp(languageQuota.updated_at) || "n/a",
      })
    : t("quota.hintEnv", common);
}

async function loadLanguageQuota() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    renderLanguageQuota(null);
    return;
  }
  try {
    renderLanguageQuota(await apiFetch("/api/moderation/quota"));
  } catch (error) {
    renderLanguageQuota(null);
    reportLoadFailure(error);
  }
}

async function saveLanguageQuota() {
  if (quotaSaveInFlight || !languageQuota) return;
  // A whole number: `parseInt` sent "50.7" as 50.
  const parsed = parseIntegerField(quotaInput.value, { min: MIN_RU_PERCENT, max: MAX_RU_PERCENT });
  if (!parsed.ok) {
    quotaHint.textContent = t("quota.invalid", {
      min: MIN_RU_PERCENT,
      max: MAX_RU_PERCENT,
    });
    markFieldInvalid(quotaInput, true);
    return;
  }
  markFieldInvalid(quotaInput, false);
  const percent = parsed.value;
  quotaSaveInFlight = true;
  renderLanguageQuota(languageQuota);
  try {
    const data = await apiFetch("/api/moderation/quota", {
      method: "POST",
      body: JSON.stringify({ ru_percent: percent }),
    });
    quotaSaveInFlight = false;
    renderLanguageQuota(data);
    showToast(
      t("quota.saved", { ru: data.ru_percent, en: data.en_percent }),
      "success",
    );
    // The daily brief states the quota in force, and it just changed.
    await loadPipeline();
  } catch (error) {
    quotaSaveInFlight = false;
    // Restore the stored quota so the console never shows an unsaved value.
    await loadLanguageQuota();
    showToast(t("quota.saveFailed", { detail: error.message }), "error");
  }
}

async function resetLanguageQuota() {
  if (quotaSaveInFlight) return;
  quotaSaveInFlight = true;
  renderLanguageQuota(languageQuota);
  try {
    const data = await apiFetch("/api/moderation/quota/reset", { method: "POST" });
    quotaSaveInFlight = false;
    renderLanguageQuota(data);
    showToast(
      t("quota.resetDone", { ru: data.ru_percent, en: data.en_percent }),
      "success",
    );
    await loadPipeline();
  } catch (error) {
    quotaSaveInFlight = false;
    await loadLanguageQuota();
    showToast(t("quota.saveFailed", { detail: error.message }), "error");
  }
}

// --- the feeds of an owner's day (step DS-0b.1) ----------------------------
//
// The administrator lists the feeds of the owner on the selector: that owner's
// day reads them instead of `RSS_URLS`. The card is the administrator's alone
// (`admin-only` here, `admin_auth` on the route), so a moderator's console never
// asks for it. One address a line; the service checks the list as text, names
// the line it refuses (`source_feeds_invalid`) and fetches nothing at the save.
// The field is filled from the service only when a list arrives -- a load or a
// save -- so a refusal leaves what the administrator typed in place. The same
// card switches the top-up of a short day with AI material (step DS-0b.2): on
// for the administrator, off for every other owner until switched here.

let sourceFeeds = null;
let sourceFeedsSaveInFlight = false;

function sourceFeedsLines(text) {
  return String(text || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function sourceFeedsHint(data) {
  const parts = [];
  if (data.feeds_error) parts.push(t("sourceFeeds.storedError", { detail: data.feeds_error }));
  parts.push(
    data.is_custom
      ? t("sourceFeeds.hintCustom", {
          count: data.feeds.length,
          actor: data.updated_by || "n/a",
          stamp: formatPlanStamp(data.updated_at) || "n/a",
        })
      : t("sourceFeeds.hintShared", { shared: data.shared_feeds_count, max: data.max_feeds }),
  );
  parts.push(t(data.ai_top_up ? "sourceFeeds.aiTopUpOn" : "sourceFeeds.aiTopUpOff"));
  return parts.join(" ");
}

function renderSourceFeeds(data) {
  const feedsField = document.getElementById("sourceFeedsInput");
  const save = document.getElementById("saveSourceFeedsBtn");
  const reset = document.getElementById("resetSourceFeedsBtn");
  const aiTopUp = document.getElementById("sourceFeedsAiTopUp");
  const hint = document.getElementById("sourceFeedsHint");
  if (!feedsField || !save || !reset || !aiTopUp || !hint) return;
  // One owner's list, like the quota (see `renderProviderSettings`).
  const overview = ownerScopeIsAll();
  sourceFeeds = overview ? null : data || null;
  const editable = isAdmin && isModeratorAuthorized && !overview && !sourceFeedsSaveInFlight;
  [feedsField, save, reset, aiTopUp].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  aiTopUp.checked = Boolean(sourceFeeds && sourceFeeds.ai_top_up);
  if (!sourceFeeds) {
    // The previous owner's list must not stay on screen under another owner.
    feedsField.value = "";
    markFieldInvalid(feedsField, false);
    hint.textContent = !isAdmin || !isModeratorAuthorized
      ? ""
      : overview ? t("owner.singleOnly") : t("sourceFeeds.loadFailed");
    return;
  }
  reset.disabled = !editable || !sourceFeeds.is_custom;
  hint.textContent = sourceFeedsHint(sourceFeeds);
}

function fillSourceFeeds(data) {
  const feedsField = document.getElementById("sourceFeedsInput");
  if (feedsField && data) {
    feedsField.value = (data.feeds || []).join("\n");
    markFieldInvalid(feedsField, false);
  }
  renderSourceFeeds(data);
}

async function loadSourceFeeds() {
  if (!isAdmin || !isModeratorAuthorized || ownerScopeIsAll()) {
    renderSourceFeeds(null);
    return;
  }
  try {
    fillSourceFeeds(await apiFetch("/api/moderation/source-feeds"));
  } catch (error) {
    renderSourceFeeds(null);
    reportLoadFailure(error);
  }
}

// `[]` takes the owner back to `RSS_URLS`: the service removes the list.
async function saveSourceFeeds(feeds) {
  if (sourceFeedsSaveInFlight || !sourceFeeds) return;
  const feedsField = document.getElementById("sourceFeedsInput");
  const hint = document.getElementById("sourceFeedsHint");
  sourceFeedsSaveInFlight = true;
  renderSourceFeeds(sourceFeeds);
  try {
    const data = await apiFetch("/api/moderation/source-feeds", {
      method: "POST",
      body: JSON.stringify({ feeds }),
    });
    sourceFeedsSaveInFlight = false;
    fillSourceFeeds(data);
    showToast(
      data.is_custom ? t("sourceFeeds.saved", { count: data.feeds.length }) : t("sourceFeeds.resetDone"),
      "success",
    );
  } catch (error) {
    sourceFeedsSaveInFlight = false;
    if (error && error.code === "source_feeds_invalid") {
      // The list stays as typed; the line under it says which address and why.
      renderSourceFeeds(sourceFeeds);
      markFieldInvalid(feedsField, true);
      if (hint) hint.textContent = error.message;
      return;
    }
    await loadSourceFeeds();
    showToast(t("sourceFeeds.saveFailed", { detail: error.message }), "error");
  }
}

// The switch saves on change, like «Автовыпуск по расписанию»; the list being
// typed beside it stays as it is.
async function saveAiTopUp(enabled) {
  if (sourceFeedsSaveInFlight || !sourceFeeds) return;
  sourceFeedsSaveInFlight = true;
  renderSourceFeeds(sourceFeeds);
  try {
    const data = await apiFetch("/api/moderation/source-feeds/ai-top-up", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
    sourceFeedsSaveInFlight = false;
    renderSourceFeeds(data);
    showToast(t(enabled ? "sourceFeeds.aiTopUpSaved" : "sourceFeeds.aiTopUpCleared"), "success");
  } catch (error) {
    sourceFeedsSaveInFlight = false;
    // The switch goes back to where the service last said it was.
    renderSourceFeeds(sourceFeeds);
    showToast(t("sourceFeeds.saveFailed", { detail: error.message }), "error");
  }
}

function bindSourceFeedsControls() {
  const feedsField = document.getElementById("sourceFeedsInput");
  const save = document.getElementById("saveSourceFeedsBtn");
  const reset = document.getElementById("resetSourceFeedsBtn");
  const aiTopUp = document.getElementById("sourceFeedsAiTopUp");
  if (!feedsField || !save || !reset || !aiTopUp) return;
  save.addEventListener("click", () => saveSourceFeeds(sourceFeedsLines(feedsField.value)));
  reset.addEventListener("click", () => saveSourceFeeds([]));
  feedsField.addEventListener("input", () => markFieldInvalid(feedsField, false));
  aiTopUp.addEventListener("change", () => saveAiTopUp(aiTopUp.checked));
}

async function loadProviderSettings() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    renderProviderSettings(null);
    return;
  }
  try {
    renderProviderSettings(await apiFetch("/api/moderation/providers"));
  } catch (error) {
    renderProviderSettings(null);
    reportLoadFailure(error);
  }
}

async function saveProviderSettings() {
  if (providerSaveInFlight || !providerSettings) return;
  // Read the choice before the busy re-render repaints the option list.
  const selection = {
    content_provider: contentProviderSelect.value,
    image_provider: imageProviderSelect.value,
  };
  providerSaveInFlight = true;
  renderProviderSettings({ ...providerSettings, ...selection });
  try {
    const data = await apiFetch("/api/moderation/providers", {
      method: "POST",
      body: JSON.stringify(selection),
    });
    providerSaveInFlight = false;
    renderProviderSettings(data);
    showToast(t("providers.saved", { credit: data.generated_by || "n/a" }), "success");
  } catch (error) {
    providerSaveInFlight = false;
    // Restore the stored selection so the console never shows an unsaved choice.
    await loadProviderSettings();
    await loadGenerationProfile();
    showToast(t("providers.saveFailed", { detail: error.message }), "error");
  }
}


// --- Generation fine tuning ------------------------------------------
// Every bound rendered below comes from `parameter_specs` in the API
// response. The console deliberately hardcodes no minimum, maximum or step:
// the range it enforces and the range the server enforces have to be one
// table read twice, not two tables kept in step by hand.
let tuningProfile = null;
let tuningDraft = null;
let tuningSaveInFlight = false;
let tuningModelOptions = null;

function tuningEditable() {
  return isModeratorAuthorized && !tuningSaveInFlight;
}

function tuningSpecs() {
  if (!tuningProfile || !tuningProfile.parameter_specs) return { text: [], image: [] };
  return tuningProfile.parameter_specs;
}

function tuningModelsFor(provider) {
  const source = tuningModelOptions || (tuningProfile && tuningProfile.model_options) || {};
  return Array.isArray(source[provider]) ? source[provider] : [];
}

function clonePreset(preset) {
  return {
    id: preset.id,
    name: preset.name,
    content_provider: preset.content_provider,
    content_model: preset.content_model || "",
    image_provider: preset.image_provider,
    image_model: preset.image_model || "",
    text_params: { ...(preset.text_params || {}) },
    image_params: { ...(preset.image_params || {}) },
    apply_text: preset.apply_text !== false,
    apply_image: preset.apply_image !== false,
  };
}

function tuningKnobProvider(named, side) {
  if (named && named !== "auto") return named;
  if (!providerSettings) return named || "";
  return side === "text"
    ? (providerSettings.effective_content_provider || named || "")
    : (providerSettings.effective_image_provider || named || "");
}

function tuningEditorDefault(spec) {
  if (spec.editor_default !== null && spec.editor_default !== undefined && spec.editor_default !== "") {
    return spec.editor_default;
  }
  if (spec.default !== null && spec.default !== undefined) return spec.default;
  return null;
}

// `Number`, not `parseInt`/`parseFloat`: "2.5" in a whole-number parameter
// reaches `validateTuningDraft` as 2.5 and is refused there, instead of being
// saved as 2.
function tuningCoerceParam(spec, raw) {
  if (spec.kind === "int" || spec.kind === "float") return Number(raw);
  return raw;
}

function hydrateTuningDraft(draft) {
  if (!draft || !tuningProfile) return draft;
  const specs = tuningSpecs();
  const textProvider = tuningKnobProvider(draft.content_provider, "text");
  const imageProvider = tuningKnobProvider(draft.image_provider, "image");
  const models = tuningProfile.effective_models || {};
  if (!draft.content_model && textProvider && textProvider !== "local") {
    draft.content_model = models[textProvider] || "";
  }
  if (!draft.image_model && imageProvider && imageProvider !== "local") {
    draft.image_model = models[imageProvider] || "";
  }
  const fill = (specList, params, provider) => {
    (specList || []).forEach((spec) => {
      if (!provider || provider === "local") return;
      if (spec.providers && spec.providers.length && spec.providers.indexOf(provider) < 0) {
        return;
      }
      const current = params[spec.name];
      if (current === undefined || current === null || current === "") {
        const fallback = tuningEditorDefault(spec);
        if (fallback !== null && fallback !== undefined && fallback !== "") {
          params[spec.name] = tuningCoerceParam(spec, fallback);
        }
        return;
      }
      if (spec.kind === "float" || spec.kind === "int") {
        const min = tuningEffectiveMinimum(spec, provider);
        if (min !== null && min !== undefined && Number(params[spec.name]) < min) {
          params[spec.name] = spec.kind === "int" ? parseInt(min, 10) : Number(min);
        }
      }
    });
  };
  fill(specs.text, draft.text_params, textProvider);
  fill(specs.image, draft.image_params, imageProvider);
  return draft;
}

// A preset id has to satisfy `^[a-z0-9_]{2,40}$`, and the name is Cyrillic
// far more often than not, so the id is derived the way a topic slug is
// rather than asked for a second time.
function tuningPresetId(name, taken) {
  let base = slugifyTopic(name).slice(0, 40);
  if (base.length < 2) base = `preset_${base}`.slice(0, 40);
  let candidate = base;
  let index = 2;
  while (taken.has(candidate)) {
    const suffix = `_${index}`;
    candidate = `${base.slice(0, 40 - suffix.length)}${suffix}`;
    index += 1;
  }
  return candidate;
}

// GigaChat refuses an exact 0 temperature that DeepSeek accepts; the shared
// `spec.minimum` is the loosest floor across every provider a parameter can
// apply to, so the network actually selected in this section overrides it
// with its own floor when one is on record. Mirrors `ParameterSpec.minimum_for`
// on the server, which is what the saved value is actually checked against.
function tuningEffectiveMinimum(spec, provider) {
  if (spec.minimum_by_provider && Object.prototype.hasOwnProperty.call(spec.minimum_by_provider, provider)) {
    return spec.minimum_by_provider[provider];
  }
  return spec.minimum;
}

function tuningRangeText(spec, provider) {
  const parts = [];
  if (spec.providers && spec.providers.length === 1) {
    parts.push(t("tuning.onlyFor", { provider: spec.providers[0] }));
  }
  const min = tuningEffectiveMinimum(spec, provider);
  if (min !== null && spec.maximum !== null) {
    parts.push(t("tuning.rangeNumber", { min, max: spec.maximum }));
  }
  const shown = tuningEditorDefault(spec);
  if (shown !== null && shown !== undefined && shown !== "") {
    parts.push(t("tuning.rangeDefault", { value: shown }));
  }
  const hint = currentLanguage === "en" ? spec.hint_en : spec.hint_ru;
  if (hint) parts.push(hint);
  return parts.join(" · ");
}

function assignTuningParam(spec, params, provider, input) {
  const raw = input.value.trim();
  if (!raw) {
    const fallback = tuningEditorDefault(spec);
    if (fallback === null || fallback === undefined || fallback === "") return;
    params[spec.name] = tuningCoerceParam(spec, fallback);
    const min = tuningEffectiveMinimum(spec, provider);
    if ((spec.kind === "float" || spec.kind === "int") && min !== null && min !== undefined && Number(params[spec.name]) < min) {
      params[spec.name] = spec.kind === "int" ? parseInt(min, 10) : Number(min);
    }
    input.value = String(params[spec.name]);
    return;
  }
  params[spec.name] = tuningCoerceParam(spec, raw);
}

function buildTuningParamField(spec, params, provider, enabled) {
  if (enabled === undefined) enabled = tuningEditable();
  const field = document.createElement("div");
  field.className = "auth-field";
  const id = `tuningParam-${spec.name}`;
  const label = document.createElement("label");
  label.setAttribute("for", id);
  label.textContent = currentLanguage === "en" ? spec.label_en : spec.label_ru;

  let input;
  if (spec.kind === "enum") {
    input = document.createElement("select");
    (spec.choices || []).forEach((choice) => {
      const option = document.createElement("option");
      option.value = choice;
      option.textContent = choice;
      input.appendChild(option);
    });
  } else {
    input = document.createElement("input");
    input.type = spec.kind === "text" ? "text" : "number";
    // The bounds are attributes as well as a check, so the browser's own
    // spinner refuses to walk past them.
    const effectiveMin = tuningEffectiveMinimum(spec, provider);
    if (effectiveMin !== null && effectiveMin !== undefined) input.min = String(effectiveMin);
    if (spec.maximum !== null && spec.maximum !== undefined) input.max = String(spec.maximum);
    if (spec.step !== null && spec.step !== undefined) input.step = String(spec.step);
    if (spec.max_chars) input.maxLength = spec.max_chars;
    if (spec.choices && spec.choices.length) {
      const listId = `${id}-list`;
      const datalist = document.createElement("datalist");
      datalist.id = listId;
      spec.choices.forEach((choice) => {
        const option = document.createElement("option");
        option.value = choice;
        datalist.appendChild(option);
      });
      field.appendChild(datalist);
      input.setAttribute("list", listId);
    }
  }
  input.className = "auth-input";
  input.id = id;
  input.disabled = !enabled;
  const stored = params[spec.name];
  const fallback = tuningEditorDefault(spec);
  const allowed = spec.kind === "enum" ? (spec.choices || []) : null;
  const usable = stored === undefined || stored === null || stored === ""
    || (allowed && allowed.indexOf(String(stored)) < 0)
    ? fallback
    : stored;
  input.value = usable === null || usable === undefined || usable === ""
    ? ""
    : String(usable);
  if (
    (stored === undefined || stored === null || stored === "" || (allowed && allowed.indexOf(String(stored)) < 0))
    && usable !== null && usable !== undefined && usable !== ""
  ) {
    params[spec.name] = spec.kind === "enum" ? usable : tuningCoerceParam(spec, usable);
  }

  // The range line is the field's description: a refused value is only
  // marked `aria-invalid` (`markFieldInvalid`), and this line, red then, says
  // why.
  const range = document.createElement("p");
  range.className = "tuning-range";
  range.id = `${id}-range`;
  range.textContent = tuningRangeText(spec, provider);
  input.setAttribute("aria-describedby", range.id);

  input.addEventListener("input", () => {
    if (!input.value.trim()) {
      validateTuningDraft();
      return;
    }
    assignTuningParam(spec, params, provider, input);
    validateTuningDraft();
  });
  input.addEventListener("blur", () => {
    assignTuningParam(spec, params, provider, input);
    validateTuningDraft();
  });
  input.addEventListener("change", () => {
    assignTuningParam(spec, params, provider, input);
    validateTuningDraft();
  });

  field.append(label, input, range);
  return field;
}

function buildTuningModelField(provider, current, onInput, enabled) {
  if (enabled === undefined) enabled = tuningEditable();
  const field = document.createElement("div");
  field.className = "auth-field";
  const id = `tuningModel-${provider}`;
  const label = document.createElement("label");
  label.setAttribute("for", id);
  label.textContent = t("tuning.model");

  const select = document.createElement("select");
  select.className = "auth-input";
  select.id = id;
  select.disabled = !enabled;

  const known = tuningModelsFor(provider);
  known.forEach((model) => {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = model.label || model.id;
    select.appendChild(option);
  });

  // A model id the provider ships after this release must not need a
  // deploy, so anything not on the list can still be typed in.
  const custom = document.createElement("option");
  custom.value = "__custom__";
  custom.textContent = t("tuning.modelCustom");
  select.appendChild(custom);

  const manual = document.createElement("input");
  manual.className = "auth-input";
  manual.type = "text";
  manual.maxLength = 64;
  manual.placeholder = t("tuning.modelCustomLabel");
  manual.disabled = !enabled;

  const models = (tuningProfile && tuningProfile.effective_models) || {};
  const resolved = current || models[provider] || (known[0] && known[0].id) || "";
  const listed = known.some((model) => model.id === resolved);
  const isCustom = Boolean(resolved) && !listed;
  select.value = isCustom ? "__custom__" : resolved;
  manual.value = isCustom ? resolved : "";
  manual.hidden = !isCustom;
  if (!current && resolved) onInput(resolved);

  select.addEventListener("change", () => {
    if (select.value === "__custom__") {
      if (!manual.value.trim()) {
        manual.value = resolved || current || "";
      }
      manual.hidden = false;
      onInput(manual.value.trim());
    } else {
      manual.hidden = true;
      onInput(select.value);
    }
    validateTuningDraft();
  });
  manual.addEventListener("input", () => {
    onInput(manual.value.trim());
    validateTuningDraft();
  });
  manual.addEventListener("blur", () => {
    if (!manual.value.trim() && resolved) {
      manual.value = resolved;
      onInput(resolved);
    }
    validateTuningDraft();
  });

  field.append(label, select, manual);
  return field;
}

function buildTuningProviderField(provider, options, onInput, enabled) {
  if (enabled === undefined) enabled = tuningEditable();
  const field = document.createElement("div");
  field.className = "auth-field";
  const id = `tuningProvider-${provider}`;
  const label = document.createElement("label");
  label.setAttribute("for", id);
  label.textContent = t("tuning.network");
  const select = document.createElement("select");
  select.className = "auth-input";
  select.id = id;
  select.disabled = !enabled;
  fillProviderSelect(select, options, provider);
  select.addEventListener("change", () => {
    onInput(select.value);
    renderTuningSections();
  });
  field.append(label, select);
  return field;
}

function tuningSectionLocked(side) {
  if (!tuningDraft || tuningDraft.is_default) return false;
  return side === "text" ? !tuningDraft.apply_text : !tuningDraft.apply_image;
}

function buildTuningLockToggle(side) {
  const wrap = document.createElement("label");
  wrap.className = "edit-toggle";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.id = side === "text" ? "tuningLockText" : "tuningLockImage";
  input.checked = tuningSectionLocked(side);
  input.disabled = !tuningEditable() || Boolean(tuningDraft && tuningDraft.is_default);
  input.addEventListener("change", () => {
    if (!tuningDraft) return;
    if (side === "text") tuningDraft.apply_text = !input.checked;
    else tuningDraft.apply_image = !input.checked;
    renderTuningSections();
    writeTuningHint();
    writeProviderHint();
  });
  wrap.append(
    input,
    document.createTextNode(t(side === "text" ? "tuning.lockText" : "tuning.lockImage")),
  );
  return wrap;
}

function renderTuningSections() {
  tuningSections.replaceChildren();
  if (!tuningProfile || !tuningDraft) return;
  const specs = tuningSpecs();
  const editor = tuningProfile.editor_preset || tuningProfile.default_preset || {};
  const textEnabled = tuningEditable() && !tuningSectionLocked("text");
  const imageEnabled = tuningEditable() && !tuningSectionLocked("image");
  const textLocked = tuningSectionLocked("text");
  const imageLocked = tuningSectionLocked("image");
  const shownTextProvider = textLocked
    ? (editor.content_provider || tuningDraft.content_provider)
    : tuningDraft.content_provider;
  const shownImageProvider = imageLocked
    ? (editor.image_provider || tuningDraft.image_provider)
    : tuningDraft.image_provider;
  const textKnob = tuningKnobProvider(shownTextProvider, "text");
  const imageKnob = tuningKnobProvider(shownImageProvider, "image");
  const textParamsSource = textLocked ? { ...(editor.text_params || {}) } : tuningDraft.text_params;
  const imageParamsSource = imageLocked ? { ...(editor.image_params || {}) } : tuningDraft.image_params;
  const textModel = textLocked ? (editor.content_model || "") : tuningDraft.content_model;
  const imageModel = imageLocked ? (editor.image_model || "") : tuningDraft.image_model;

  const text = document.createElement("div");
  text.className = "tuning-section";
  if (textLocked) text.classList.add("is-locked");
  const textHead = document.createElement("div");
  textHead.className = "tuning-section-head";
  const textTitle = document.createElement("h3");
  textTitle.className = "tuning-section-title";
  textTitle.textContent = t("tuning.sectionText");
  textHead.append(textTitle, buildTuningLockToggle("text"));
  text.appendChild(textHead);
  if (textLocked) {
    const locked = document.createElement("p");
    locked.className = "tuning-range";
    locked.textContent = t("tuning.lockActive");
    text.appendChild(locked);
  }
  text.appendChild(
    buildTuningProviderField(
      shownTextProvider,
      providerSettings ? providerSettings.content_options : [],
      (value) => {
        tuningDraft.content_provider = value;
        hydrateTuningDraft(tuningDraft);
      },
      textEnabled,
    ),
  );
  if (!textKnob || textKnob === "local") {
    const note = document.createElement("p");
    note.className = "tuning-range";
    note.textContent = t("tuning.localNoParams");
    text.appendChild(note);
  } else {
    text.appendChild(
      buildTuningModelField(
        textKnob,
        textModel,
        (value) => {
          if (!textLocked) tuningDraft.content_model = value;
        },
        textEnabled,
      ),
    );
    const textParams = document.createElement("div");
    textParams.className = "tuning-params";
    (specs.text || []).forEach((spec) => {
      if (!spec.providers || spec.providers.indexOf(textKnob) < 0) return;
      textParams.appendChild(
        buildTuningParamField(spec, textParamsSource, textKnob, textEnabled),
      );
    });
    text.appendChild(textParams);
  }

  const image = document.createElement("div");
  image.className = "tuning-section";
  if (imageLocked) image.classList.add("is-locked");
  const imageHead = document.createElement("div");
  imageHead.className = "tuning-section-head";
  const imageTitle = document.createElement("h3");
  imageTitle.className = "tuning-section-title";
  imageTitle.textContent = t("tuning.sectionImage");
  imageHead.append(imageTitle, buildTuningLockToggle("image"));
  image.appendChild(imageHead);
  if (imageLocked) {
    const locked = document.createElement("p");
    locked.className = "tuning-range";
    locked.textContent = t("tuning.lockActive");
    image.appendChild(locked);
  }
  image.appendChild(
    buildTuningProviderField(
      shownImageProvider,
      providerSettings ? providerSettings.image_options : [],
      (value) => {
        tuningDraft.image_provider = value;
        hydrateTuningDraft(tuningDraft);
      },
      imageEnabled,
    ),
  );
  if (!imageKnob || imageKnob === "local") {
    const note = document.createElement("p");
    note.className = "tuning-range";
    note.textContent = t("tuning.localNoParams");
    image.appendChild(note);
  } else {
    image.appendChild(
      buildTuningModelField(
        imageKnob,
        imageModel,
        (value) => {
          if (!imageLocked) tuningDraft.image_model = value;
        },
        imageEnabled,
      ),
    );
    const imageParams = document.createElement("div");
    imageParams.className = "tuning-params";
    (specs.image || []).forEach((spec) => {
      if (!spec.providers || spec.providers.indexOf(imageKnob) < 0) return;
      imageParams.appendChild(
        buildTuningParamField(spec, imageParamsSource, imageKnob, imageEnabled),
      );
    });
    image.appendChild(imageParams);
  }

  tuningSections.append(text, image);
  validateTuningDraft();
}

// Runs on every keystroke rather than on submit: a value the server would
// refuse should stop being savable the moment it is typed, and the reason
// should sit under the field that caused it.
function validateTuningDraft() {
  if (!tuningDraft) return true;
  const specs = tuningSpecs();
  let ok = true;
  const check = (spec, params, provider) => {
    const node = document.getElementById(`tuningParam-${spec.name}`);
    if (!node) return;
    const value = params[spec.name];
    const range = node.parentElement.querySelector(".tuning-range");
    let bad = false;
    if (value !== undefined && value !== null && value !== "") {
      if (spec.kind === "float" || spec.kind === "int") {
        const min = tuningEffectiveMinimum(spec, provider);
        const number = Number(value);
        bad =
          !Number.isFinite(number) ||
          (spec.kind === "int" && !Number.isInteger(number)) ||
          (min !== null && min !== undefined && number < min) ||
          (spec.maximum !== null && number > spec.maximum);
      } else if (spec.pattern) {
        bad = !new RegExp(spec.pattern).test(String(value));
      }
    }
    node.classList.toggle("tuning-invalid", bad);
    markFieldInvalid(node, bad);
    if (range) range.classList.toggle("is-error", bad);
    if (bad) ok = false;
  };
  (specs.text || []).forEach((spec) => check(
    spec,
    tuningDraft.text_params,
    tuningKnobProvider(tuningDraft.content_provider, "text"),
  ));
  (specs.image || []).forEach((spec) => check(
    spec,
    tuningDraft.image_params,
    tuningKnobProvider(tuningDraft.image_provider, "image"),
  ));
  const named = Boolean(tuningNameInput.value.trim());
  tuningSaveBtn.disabled = !tuningEditable() || tuningDraft.is_default || !ok || !named;
  tuningSaveAsBtn.disabled = !tuningEditable() || !ok || !named;
  writeTuningHint();
  return ok;
}

function writeTuningHint() {
  writeTuningHintBase();
  // The stored document was not taken as saved (a preset dropped by a
  // stricter validator, an unreadable row): said before anything else,
  // because the next save would otherwise write the loss back.
  if (tuningProfile && tuningProfile.profile_error) {
    tuningHint.textContent = `${t("tuning.storedError", { detail: tuningProfile.profile_error })} ${tuningHint.textContent}`;
  }
}

function writeTuningHintBase() {
  if (!tuningProfile) {
    tuningHint.textContent = isModeratorAuthorized
      ? t("tuning.loadFailed")
      : t("tuning.authRequired");
    return;
  }
  if (!tuningDraft) {
    tuningHint.textContent = t("tuning.standardHint");
    return;
  }
  if (tuningDraft.is_default) {
    tuningHint.textContent = `${t("tuning.standardHint")}${tuningThinkingBudgetNote()}${tuningThinkingDefaultNote()}`;
    return;
  }
  if (!tuningDraft.apply_text && !tuningDraft.apply_image) {
    tuningHint.textContent = t("tuning.bothLockedHint", { name: tuningDraft.name });
    return;
  }
  let hint = t("tuning.customHint", { name: tuningDraft.name });
  if (tuningDraft.apply_text && tuningDraft.content_provider === "local") {
    hint = `${hint} ${t("tuning.localReviewHint")}`;
  }
  if (tuningStoredIsSparse(tuningDraft)) {
    hint = `${hint} ${t("tuning.sparseSaveHint")}`;
  }
  tuningHint.textContent = `${hint}${tuningThinkingBudgetNote()}${tuningThinkingDefaultNote()}`;
}

function tuningStoredIsSparse(draft) {
  if (!tuningProfile || !draft || draft.is_default) return false;
  const stored = (tuningProfile.presets || []).find((preset) => preset.id === draft.id);
  if (!stored) return false;
  const specs = tuningSpecs();
  const textProvider = tuningKnobProvider(stored.content_provider, "text");
  const imageProvider = tuningKnobProvider(stored.image_provider, "image");
  if (textProvider && textProvider !== "local" && !stored.content_model) return true;
  if (imageProvider && imageProvider !== "local" && !stored.image_model) return true;
  const missing = (specList, params, provider) =>
    (specList || []).some((spec) => {
      if (!provider || provider === "local") return false;
      if (spec.providers && spec.providers.indexOf(provider) < 0) return false;
      const value = params && params[spec.name];
      return value === undefined || value === null || value === "";
    });
  return (
    missing(specs.text, stored.text_params, textProvider)
    || missing(specs.image, stored.image_params, imageProvider)
  );
}

function tuningThinkingIsOn() {
  if (!tuningDraft) return false;
  if (tuningDraft.apply_text === false) return false;
  if (tuningKnobProvider(tuningDraft.content_provider, "text") !== "deepseek") return false;
  return String((tuningDraft.text_params && tuningDraft.text_params.thinking) || "") !== "disabled";
}

function tuningThinkingBudgetNote() {
  if (!tuningDraft || !tuningProfile) return "";
  if (!tuningThinkingIsOn()) return "";
  const maxTokens = Number(tuningDraft.text_params && tuningDraft.text_params.max_tokens);
  const floor = tuningProfile.limits && tuningProfile.limits.thinking_safe_max_tokens;
  if (floor && Number.isFinite(maxTokens) && maxTokens > 0 && maxTokens < floor) {
    return ` ${t("tuning.thinkingBudgetHint", { min: floor })}`;
  }
  return "";
}

function tuningThinkingDefaultNote() {
  if (!tuningThinkingIsOn()) return "";
  return ` ${t("tuning.thinkingDefaultOn")}`;
}

function activePresetSideHint() {
  if (!tuningProfile || !tuningProfile.active_preset) return "";
  const active = tuningProfile.active_preset;
  if (!active.id || active.id === "default") return "";
  const applyText = active.apply_text !== false;
  const applyImage = active.apply_image !== false;
  if (applyText && applyImage) return t("tuning.customHint", { name: active.name });
  if (!applyText && !applyImage) return t("tuning.bothLockedHint", { name: active.name });
  if (!applyText) return t("tuning.hintImageOnly", { name: active.name });
  return t("tuning.hintTextOnly", { name: active.name });
}

function writeProviderHint() {
  if (!providerSettings) {
    providerHint.textContent = providerUnavailableHint();
    return;
  }
  const credit = t("providers.hint", { credit: providerSettings.generated_by || "n/a" });
  const side = activePresetSideHint();
  providerHint.textContent = side ? `${credit} ${side}` : credit;
}

function renderTuningDialog() {
  if (!tuningProfile) {
    tuningHint.textContent = isModeratorAuthorized
      ? t("tuning.loadFailed")
      : t("tuning.authRequired");
    return;
  }
  const presets = [tuningProfile.default_preset, ...tuningProfile.presets];
  tuningPresetSelect.replaceChildren();
  presets.forEach((preset) => {
    const option = document.createElement("option");
    option.value = preset.id;
    option.textContent = preset.id === "default" ? t("tuning.standardName") : preset.name;
    option.selected = tuningDraft && preset.id === tuningDraft.id;
    tuningPresetSelect.appendChild(option);
  });
  tuningPresetSelect.disabled = !tuningEditable();
  // Left empty rather than filled with the standard preset's name: the
  // field is where a new preset is named, and the only route to a first
  // preset is tuning the standard one and saving it under a name.
  tuningNameInput.value = tuningDraft.is_default ? "" : tuningDraft.name;
  tuningNameInput.placeholder = t("tuning.namePlaceholder");
  tuningNameInput.disabled = !tuningEditable();
  tuningDeleteBtn.disabled = !tuningEditable() || tuningDraft.is_default;
  tuningActivateBtn.disabled =
    !tuningEditable() || tuningDraft.id === tuningProfile.active_preset_id;
  tuningResetBtn.disabled = !tuningEditable() || !tuningProfile.is_custom;
  tuningRefreshModelsBtn.disabled = !tuningEditable();
  writeTuningHint();
  renderTuningSections();
}

function selectTuningPreset(presetId) {
  if (!tuningProfile) return;
  const isDefault = !presetId || presetId === "default";
  const found = isDefault
    ? (tuningProfile.editor_preset || tuningProfile.default_preset)
    : tuningProfile.presets.find((preset) => preset.id === presetId);
  tuningDraft = hydrateTuningDraft(
    clonePreset(found || tuningProfile.editor_preset || tuningProfile.default_preset),
  );
  tuningDraft.is_default = isDefault || tuningDraft.id === "default";
  renderTuningDialog();
}

function presetDisplayName(preset) {
  if (!preset || !preset.id || preset.id === "default") return t("tuning.standardName");
  return preset.name;
}

function providerLabelFor(provider) {
  const options = providerSettings
    ? [...(providerSettings.content_options || []), ...(providerSettings.image_options || [])]
    : [];
  const found = options.find((option) => option.value === provider);
  return found ? found.label : provider;
}

// The engine a preset leaves on the standard settings is named as such;
// otherwise the network and the model id it pins.
function presetEngineLabel(preset, side) {
  const applies = side === "text" ? preset.apply_text !== false : preset.apply_image !== false;
  const provider = side === "text" ? preset.content_provider : preset.image_provider;
  const model = side === "text" ? preset.content_model : preset.image_model;
  if (!preset.id || preset.id === "default" || !applies || !provider) {
    return t("tuning.activeStandard");
  }
  const label = providerLabelFor(provider);
  return model ? label + " · " + model : label;
}

// The line under the list always names the preset that is in force; the
// list itself may hold a different, not yet applied choice, and the
// button is enabled exactly then.
function renderPresetChoice() {
  if (!tuningProfile) {
    applyPresetBtn.disabled = true;
    // The status line of the providers panel: under the overview it is the
    // line that says why the panel is shut.
    presetActive.textContent = !isModeratorAuthorized
      ? t("tuning.authRequired")
      : ownerScopeIsAll() ? t("owner.singleOnly") : t("tuning.activeUnknown");
    return;
  }
  const active = tuningProfile.active_preset || tuningProfile.default_preset || {};
  const pending = presetSelect.value && presetSelect.value !== tuningProfile.active_preset_id;
  const editable = isModeratorAuthorized && !ownerScopeIsAll() && !tuningSaveInFlight;
  applyPresetBtn.disabled = !editable || !pending;
  const line = t("tuning.activeLine", {
    name: presetDisplayName(active),
    text: presetEngineLabel(active, "text"),
    image: presetEngineLabel(active, "image"),
  });
  if (pending) {
    const chosen = [tuningProfile.default_preset, ...tuningProfile.presets]
      .find((preset) => preset.id === presetSelect.value);
    presetActive.textContent = line + " " + t("tuning.pendingChoice", {
      name: presetDisplayName(chosen),
    });
  } else {
    presetActive.textContent = line;
  }
}

function renderPresetSelect() {
  const editable = isModeratorAuthorized && !ownerScopeIsAll() && !tuningSaveInFlight;
  presetSelect.disabled = !editable;
  openTuningBtn.disabled = !editable;
  presetSelect.replaceChildren();
  if (!tuningProfile) {
    renderPresetChoice();
    return;
  }
  [tuningProfile.default_preset, ...tuningProfile.presets].forEach((preset) => {
    const option = document.createElement("option");
    option.value = preset.id;
    option.textContent = presetDisplayName(preset);
    option.selected = preset.id === tuningProfile.active_preset_id;
    presetSelect.appendChild(option);
  });
  renderPresetChoice();
}

// Switching the preset changes which network and model write the next
// post, so the choice in the list is applied only by the button, after
// a confirmation that names the preset.
async function applyChosenPreset() {
  if (!tuningProfile || applyPresetBtn.disabled) return;
  const chosen = [tuningProfile.default_preset, ...tuningProfile.presets]
    .find((preset) => preset.id === presetSelect.value);
  if (!chosen || chosen.id === tuningProfile.active_preset_id) return;
  if (!window.confirm(t("tuning.confirmActivate", { name: presetDisplayName(chosen) }))) {
    renderPresetSelect();
    return;
  }
  await activateTuningPreset(chosen.id);
}

async function loadGenerationProfile() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    tuningProfile = null;
    renderPresetSelect();
    return;
  }
  try {
    tuningProfile = await apiFetch("/api/moderation/generation/profile");
  } catch (error) {
    tuningProfile = null;
    reportLoadFailure(error);
  }
  renderPresetSelect();
  writeProviderHint();
}

function tuningDocument(extraPreset) {
  const presets = tuningProfile.presets.map(clonePreset);
  if (extraPreset) {
    const at = presets.findIndex((preset) => preset.id === extraPreset.id);
    if (at >= 0) presets[at] = extraPreset;
    else presets.push(extraPreset);
  }
  return { active_preset_id: tuningProfile.active_preset_id, presets };
}

async function submitTuningDocument(document_, successKey, vars) {
  tuningSaveInFlight = true;
  renderTuningDialog();
  try {
    tuningProfile = await apiFetch("/api/moderation/generation/profile", {
      method: "POST",
      body: JSON.stringify(document_),
    });
    tuningSaveInFlight = false;
    selectTuningPreset(tuningProfile.active_preset_id);
    renderPresetSelect();
    writeProviderHint();
    showToast(t(successKey, vars || {}), "success");
  } catch (error) {
    tuningSaveInFlight = false;
    await loadGenerationProfile();
    selectTuningPreset(tuningProfile ? tuningProfile.active_preset_id : "default");
    showToast(t("tuning.saveFailed", { detail: error.message }), "error");
  }
}

async function saveTuningPreset(asNew) {
  if (!tuningProfile || !tuningDraft) return;
  hydrateTuningDraft(tuningDraft);
  if (!validateTuningDraft()) {
    showToast(t("tuning.fixErrors"), "error");
    return;
  }
  const name = tuningNameInput.value.trim();
  if (asNew || tuningDraft.is_default) {
    if (!name || name === t("tuning.standardName")) {
      showToast(t("tuning.nameRequired"), "error");
      return;
    }
    if (tuningProfile.presets.length >= tuningProfile.limits.max_presets) {
      showToast(t("tuning.limitReached", { max: tuningProfile.limits.max_presets }), "error");
      return;
    }
    const taken = new Set(tuningProfile.presets.map((preset) => preset.id));
    const copy = clonePreset(tuningDraft);
    copy.id = tuningPresetId(name, taken);
    copy.name = name;
    await submitTuningDocument(tuningDocument(copy), "tuning.saved");
    return;
  }
  const edited = clonePreset(tuningDraft);
  edited.name = name;
  await submitTuningDocument(tuningDocument(edited), "tuning.saved");
}

async function deleteTuningPreset() {
  if (!tuningProfile || !tuningDraft || tuningDraft.is_default) return;
  if (!window.confirm(t("tuning.confirmDelete", { name: presetDisplayName(tuningDraft) }))) return;
  const remaining = tuningProfile.presets.filter((preset) => preset.id !== tuningDraft.id);
  const active =
    tuningProfile.active_preset_id === tuningDraft.id
      ? "default"
      : tuningProfile.active_preset_id;
  await submitTuningDocument({ active_preset_id: active, presets: remaining }, "tuning.deleted");
}

async function activateTuningPreset(presetId) {
  if (!tuningProfile) return;
  // The dialog renders from `tuningDraft`, which exists only once the
  // dialog has been opened. Switching from the desk card before that
  // used to throw here -- before the request was sent -- so the choice
  // in the list never reached the server and was lost on reload.
  if (!tuningDraft) selectTuningPreset(tuningProfile.active_preset_id);
  tuningSaveInFlight = true;
  renderTuningDialog();
  renderPresetSelect();
  try {
    tuningProfile = await apiFetch("/api/moderation/generation/profile/activate", {
      method: "POST",
      body: JSON.stringify({ preset_id: presetId }),
    });
    tuningSaveInFlight = false;
    selectTuningPreset(tuningProfile.active_preset_id);
    // The providers card is re-read after the switch: the option labels
    // carry the model ids the new preset pins, and the hint names it.
    await loadProviderSettings();
    renderPresetSelect();
    showToast(t("tuning.activated", { name: presetDisplayName(tuningProfile.active_preset) }), "success");
  } catch (error) {
    tuningSaveInFlight = false;
    await loadGenerationProfile();
    selectTuningPreset(tuningProfile ? tuningProfile.active_preset_id : "default");
    showToast(t("tuning.activateFailed", { detail: error.message }), "error");
  }
}

async function activateTuningDraft() {
  if (!tuningProfile || !tuningDraft) return;
  if (!window.confirm(t("tuning.confirmActivate", { name: presetDisplayName(tuningDraft) }))) {
    return;
  }
  await activateTuningPreset(tuningDraft.id);
}

async function resetTuningProfile() {
  // Drops every saved preset, not just the open one, and sits next to Close.
  const count = tuningProfile && Array.isArray(tuningProfile.presets)
    ? tuningProfile.presets.filter((preset) => !preset.is_default).length
    : 0;
  if (!window.confirm(t("tuning.confirmReset", { count: count }))) return;
  try {
    tuningProfile = await apiFetch("/api/moderation/generation/profile/reset", {
      method: "POST",
    });
    selectTuningPreset("default");
    renderPresetSelect();
    await loadProviderSettings();
    showToast(t("tuning.resetDone"), "success");
  } catch (error) {
    showToast(t("tuning.resetFailed", { detail: error.message }), "error");
  }
}

async function refreshTuningModels() {
  try {
    const data = await apiFetch("/api/moderation/generation/models/refresh", {
      method: "POST",
    });
    tuningModelOptions = data.model_options;
    renderTuningSections();
    const failures = Object.values(data.errors || {});
    if (failures.length) {
      showToast(t("tuning.modelsRefreshFailed", { detail: failures.join("; ") }), "error");
    } else {
      showToast(t("tuning.modelsRefreshed"), "success");
    }
  } catch (error) {
    showToast(t("tuning.modelsRefreshFailed", { detail: error.message }), "error");
  }
}

function openTuningDialog() {
  // The dialog is refused rather than merely hidden when the moderator is
  // not signed in, the way the surface credential dialog is: a disabled
  // button is a hint, not a gate.
  if (!isModeratorAuthorized || !tuningProfile) return;
  selectTuningPreset(tuningProfile.active_preset_id);
  if (!tuningDialog.open) tuningDialog.showModal();
}

// Cyrillic names have to become `^[a-z0-9_]+$` slugs. A topic's identifier is
// derived from its Russian name and is never typed (OR-4): it is the key a draft
// keeps in its metadata, so a new name makes a new topic and the archive keeps
// the old key (decision 13, `topic-rename-new-entity-v1`).
const SLUG_TRANSLIT = {
  "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
  "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
  "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
  "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
  "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
};

function slugifyTopic(name) {
  const source = String(name || "").toLowerCase();
  let out = "";
  for (const char of source) {
    if (Object.prototype.hasOwnProperty.call(SLUG_TRANSLIT, char)) {
      out += SLUG_TRANSLIT[char];
    } else if (/[a-z0-9]/.test(char)) {
      out += char;
    } else {
      out += "_";
    }
  }
  return out.replace(/_+/g, "_").replace(/^_|_$/g, "").slice(0, 40);
}

// Mirrors SLUG_PATTERN and RESERVED_SLUGS in app/topic_plan.py. The server stays
// the authority -- this only lets the moderator see the problem while typing
// instead of after a rejected save.
const TOPIC_SLUG_PATTERN = /^[a-z0-9_]{2,40}$/;
const RESERVED_TOPIC_SLUGS = new Set(["weekly_digest"]);

function topicSlugProblem(slug, row) {
  const value = String(slug || "");
  if (!TOPIC_SLUG_PATTERN.test(value)) return t("topics.slugInvalid");
  if (RESERVED_TOPIC_SLUGS.has(value)) {
    return t("topics.slugReserved", { slug: value });
  }
  const clash = (topicPlanDraft ? topicPlanDraft.topics : [])
    .some((other) => other !== row && other.slug === value);
  return clash ? t("topics.slugDuplicate", { slug: value }) : "";
}

function topicPlanHasSlugProblem() {
  return (topicPlanDraft ? topicPlanDraft.topics : [])
    .some((row) => topicSlugProblem(row.slug, row));
}

function uniqueTopicSlug(base, ignoreRow, alsoTaken = []) {
  // A reserved identifier is taken whatever the plan holds: «Weekly digest»
  // would otherwise derive the one slug the service refuses.
  const taken = new Set([...RESERVED_TOPIC_SLUGS, ...alsoTaken]);
  (topicPlanDraft ? topicPlanDraft.topics : [])
    .filter((row) => row !== ignoreRow)
    .forEach((row) => taken.add(row.slug));
  const limit = FIELD_LIMITS.topicSlug;
  // `topic` keeps a nameless row addressable: the slug pattern needs 2+ characters,
  // and the server would otherwise reject the row before reaching the empty-name check.
  const stem = (base && base.length >= 2 ? base : "topic").slice(0, limit);
  let candidate = stem;
  let suffix = 2;
  while (taken.has(candidate)) {
    // The suffix stays whole and the stem gives way. Cutting the joined string
    // to the limit handed a 40-character stem back unchanged, and the loop never
    // ended on a long name whose transliteration was already taken.
    const tail = `_${suffix}`;
    candidate = `${stem.slice(0, limit - tail.length).replace(/_+$/, "")}${tail}`;
    suffix += 1;
  }
  return candidate;
}

// One name in two spellings: case and runs of whitespace do not make a new
// topic. Mirrors `same_topic_name` in app/topic_plan.py, which decides whether
// an existing draft still belongs to the topic of the same identifier.
function sameTopicName(left, right) {
  const key = (name) => String(name || "").trim().split(/\s+/).join(" ").toLowerCase();
  return key(left) === key(right);
}

// The identifier of a row whose Russian name is now `name`. The saved name
// (up to case and spacing) keeps the saved identifier, so a moderator who
// changes their mind before saving gets no extra topic -- unless another row
// has derived that identifier since, which would make a duplicate nobody can
// fix by hand. Any other name is a new topic and never keeps the saved
// identifier, even when it transliterates to it («Этика ИИ.»): the service
// would read the pair as a new topic while the console showed nothing new.
function derivedTopicSlug(row, name) {
  const saved = row.saved_slug || "";
  if (saved && sameTopicName(name, row.saved_label_ru)) {
    const held = (topicPlanDraft ? topicPlanDraft.topics : [])
      .some((other) => other !== row && other.slug === saved);
    if (!held) return saved;
  }
  return uniqueTopicSlug(slugifyTopic(name), row, saved ? [saved] : []);
}

// A row takes a new identifier and exactly the weekdays that named the old
// one follow it; another topic's days stay where they are.
function setTopicRowSlug(row, next) {
  const previous = row.slug;
  if (next === previous) return;
  row.slug = next;
  Object.keys(topicPlanDraft.schedule).forEach((day) => {
    if (topicPlanDraft.schedule[day] === previous) topicPlanDraft.schedule[day] = next;
  });
}

function topicRowLabel(row) {
  if (!row) return "";
  if (currentLanguage === "en") return row.label_en || row.label_ru || t("topics.unnamed");
  return row.label_ru || t("topics.unnamed");
}

function weekdayName(weekday) {
  const table = currentLanguage === "en"
    ? (topicPlanMeta && topicPlanMeta.weekdays_en)
    : (topicPlanMeta && topicPlanMeta.weekdays);
  const found = (table || []).find((item) => Number(item.weekday) === Number(weekday));
  return found ? found.label : String(weekday);
}

function scheduledWeekdays() {
  const table = (topicPlanMeta && topicPlanMeta.weekdays) || [];
  return table.map((item) => Number(item.weekday));
}

function topicsEditable() {
  // The topic plan is one owner's; the overview reads nothing and saves nothing.
  return isModeratorAuthorized && !ownerScopeIsAll() && !topicsSaveInFlight;
}

// `maxLength` is the service's bound on the value (`FIELD_LIMITS`); the
// keywords are a comma list bounded word by word, so they pass none.
function buildTopicField(labelKey, value, placeholderKey, onInput, describedBy = "", maxLength = 0) {
  const field = document.createElement("div");
  field.className = "topic-field";
  const label = document.createElement("label");
  label.className = "label";
  label.textContent = t(labelKey);
  const input = document.createElement("input");
  input.className = "auth-input";
  input.type = "text";
  if (maxLength) input.maxLength = maxLength;
  input.value = value || "";
  if (placeholderKey) input.placeholder = t(placeholderKey);
  input.disabled = !topicsEditable();
  const id = `topicField-${Math.random().toString(36).slice(2, 10)}`;
  input.id = id;
  label.setAttribute("for", id);
  if (describedBy) input.setAttribute("aria-describedby", describedBy);
  input.addEventListener("input", () => onInput(input.value));
  field.append(label, input);
  return field;
}

function renderTopicRows() {
  topicsRows.replaceChildren();
  if (!topicPlanDraft) return;
  if (!topicPlanDraft.topics.length) {
    const empty = document.createElement("div");
    empty.className = "topics-empty";
    empty.textContent = t("topics.empty");
    topicsRows.appendChild(empty);
    return;
  }
  topicPlanDraft.topics.forEach((row) => {
    const card = document.createElement("div");
    card.className = "topic-row";

    const head = document.createElement("div");
    head.className = "topic-row-head";
    const note = buildTopicSlugNote(row);
    const remove = document.createElement("button");
    remove.className = "btn reject";
    remove.type = "button";
    remove.textContent = t("topics.remove");
    remove.disabled = !topicsEditable();
    remove.addEventListener("click", () => removeTopicRow(row));
    head.append(note.node, remove);

    const fields = document.createElement("div");
    fields.className = "topic-fields";
    fields.appendChild(buildTopicField("topics.nameRu", row.label_ru, null, (value) => {
      row.label_ru = value;
      // The identifier follows the Russian name on every change (OR-4); the
      // English name and the keywords below leave it alone.
      setTopicRowSlug(row, derivedTopicSlug(row, value));
      note.sync();
      renderTopicSchedule();
    }, note.node.id, FIELD_LIMITS.topicLabel));
    fields.appendChild(buildTopicField("topics.nameEn", row.label_en, "topics.nameEnPlaceholder", (value) => {
      row.label_en = value;
      renderTopicSchedule();
    }, "", FIELD_LIMITS.topicLabel));
    const keywords = buildTopicField("topics.keywords", row.keywords.join(", "), null, (value) => {
      row.keywords = value.split(",").map((word) => word.trim()).filter(Boolean);
    });
    keywords.classList.add("wide");
    fields.appendChild(keywords);

    card.append(head, fields);
    // A rubric the topic policy suspends (U-4): a decision, not a failure, so
    // the line is the support colour, never red -- and last, so the row keeps
    // its shape (step DS-1.8).
    const suspension = typeof topicSuspension === "function" ? topicSuspension(row.saved_slug) : null;
    if (suspension) {
      const flag = document.createElement("p");
      flag.className = "md-field__support topic-suspended-note";
      flag.textContent = t("topics.suspendedNote", {
        category: briefCategoryLabel(suspension),
        reason: briefCategoryReason(suspension),
      });
      card.appendChild(flag);
    }
    topicsRows.appendChild(card);
  });
}

// The identifier as a line of text in the row's head, described to a screen
// reader with the Russian name it follows. It says what the topic is filed
// under or, once a new Russian name made a new topic, that the saved one leaves
// the plan and keeps its archive. Neither is an error, so neither is red. Only
// an identifier the service would refuse is (a configuration topic whose slug
// breaks the pattern), and the name is what fixes it.
function buildTopicSlugNote(row) {
  const note = document.createElement("p");
  note.className = "md-field__support topic-slug-note";
  note.id = `topicSlugNote-${Math.random().toString(36).slice(2, 10)}`;

  function sync() {
    const renamed = Boolean(row.saved_slug) && row.slug !== row.saved_slug;
    const problem = topicSlugProblem(row.slug, row);
    const text = renamed
      ? t("topics.slugRenamed", { slug: row.slug, previous: row.saved_label_ru })
      : t("topics.slugNote", { slug: row.slug });
    note.textContent = problem ? `${text} ${problem}` : text;
    note.classList.toggle("is-changed", renamed && !problem);
    note.classList.toggle("is-error", Boolean(problem));
  }

  sync();
  return { node: note, sync };
}

function renderTopicSchedule() {
  topicsSchedule.replaceChildren();
  if (!topicPlanDraft) return;
  scheduledWeekdays().forEach((day) => {
    const wrapper = document.createElement("div");
    wrapper.className = "topics-schedule-row";
    const label = document.createElement("label");
    label.className = "label";
    label.textContent = weekdayName(day);
    const select = document.createElement("select");
    select.className = "auth-input";
    select.id = `topicsScheduleDay${day}`;
    label.setAttribute("for", select.id);
    select.disabled = !topicsEditable() || !topicPlanDraft.topics.length;
    topicPlanDraft.topics.forEach((row) => {
      const option = document.createElement("option");
      option.value = row.slug;
      option.textContent = topicRowLabel(row);
      option.selected = row.slug === topicPlanDraft.schedule[day];
      select.appendChild(option);
    });
    select.addEventListener("change", () => {
      topicPlanDraft.schedule[day] = select.value;
    });
    wrapper.append(label, select);
    topicsSchedule.appendChild(wrapper);
  });
}

function formatPlanStamp(value) {
  if (!value) return "";
  // `updated_at` is a naive UTC stamp, as every other timestamp the service stores.
  const parsed = new Date(`${value}Z`);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString(dateLocale(), { dateStyle: "medium", timeStyle: "short" });
}

function renderTopicsHint() {
  if (!isModeratorAuthorized) {
    topicsHint.textContent = t("topics.authRequired");
    return;
  }
  if (ownerScopeIsAll()) {
    topicsHint.textContent = t("owner.singleOnly");
    return;
  }
  if (!topicPlanMeta) {
    topicsHint.textContent = t("topics.loadFailed");
    return;
  }
  let text;
  if (topicPlanMeta.is_custom) {
    text = t("topics.hintCustom", {
      actor: topicPlanMeta.updated_by || "n/a",
      stamp: formatPlanStamp(topicPlanMeta.updated_at) || "n/a",
    });
  } else {
    // A moderator's desk starts with no topics (OR-5): the hint says that no
    // day is prepared until it has some, and where to take them from.
    text = t(topicPlanMeta.default_source === "empty" ? "topics.hintEmpty" : "topics.hintDefault");
  }
  // A stored plan the service could not read: the configuration is in force,
  // and the next save would write over the row, so the moderator is told.
  if (topicPlanMeta.plan_error) {
    text = `${t("topics.storedError", { detail: topicPlanMeta.plan_error })} ${text}`;
  }
  topicsHint.textContent = text;
}

function renderTopicPlan() {
  const editable = topicsEditable();
  [addTopicBtn, templateTopicsBtn, saveTopicsBtn, resetTopicsBtn].forEach((node) => {
    node.disabled = !editable;
    node.setAttribute("aria-disabled", String(!editable));
  });
  // A desk whose default is the configuration can go back to it; a desk that
  // starts empty takes the configuration as a template instead (OR-5,
  // `moderator-empty-topic-plan-v1`). Never both, and neither before the
  // service has said which desk this is.
  const source = topicPlanMeta ? topicPlanMeta.default_source : "";
  templateTopicsBtn.classList.toggle("hidden", source !== "empty");
  resetTopicsBtn.classList.toggle("hidden", source !== "configuration");
  renderTopicRows();
  renderTopicSchedule();
  renderTopicsHint();
  // What the policy decided about the plan, and the cabinet of v2, which
  // lists the rubrics of this plan (step DS-1.8).
  if (typeof renderTopicsPolicyNote === "function") renderTopicsPolicyNote();
  if (typeof renderDiscoveryCabinet === "function") renderDiscoveryCabinet();
}

function adoptTopicPlan(data) {
  topicPlanMeta = data || null;
  if (!data) {
    topicPlanDraft = null;
    topicsRows.replaceChildren();
    topicsSchedule.replaceChildren();
    renderTopicPlan();
    return;
  }
  topicPlanDraft = {
    topics: (data.topics || []).map((row) => ({
      slug: row.slug,
      label_ru: row.label_ru || "",
      label_en: row.label_en || "",
      keywords: Array.isArray(row.keywords) ? row.keywords.slice() : [],
      // What the service holds: typing this name back restores this identifier.
      saved_slug: row.slug,
      saved_label_ru: row.label_ru || "",
    })),
    schedule: {},
  };
  const known = new Set(topicPlanDraft.topics.map((row) => row.slug));
  const fallback = topicPlanDraft.topics.length ? topicPlanDraft.topics[0].slug : "";
  ((data.weekdays) || []).forEach((item) => {
    const day = Number(item.weekday);
    const slug = (data.schedule || {})[String(day)];
    topicPlanDraft.schedule[day] = known.has(slug) ? slug : fallback;
  });
  renderTopicPlan();
}

function addTopicRow() {
  if (!topicPlanDraft || !topicsEditable()) return;
  const row = {
    slug: uniqueTopicSlug("topic", null),
    label_ru: "",
    label_en: "",
    keywords: [],
    saved_slug: "",
    saved_label_ru: "",
  };
  const wasEmpty = topicPlanDraft.topics.length === 0;
  topicPlanDraft.topics.push(row);
  if (wasEmpty) {
    scheduledWeekdays().forEach((day) => {
      topicPlanDraft.schedule[day] = row.slug;
    });
  }
  renderTopicRows();
  renderTopicSchedule();
}

function removeTopicRow(row) {
  if (!topicPlanDraft || !topicsEditable()) return;
  if (topicPlanDraft.topics.length <= 1) {
    // A desk that has saved nothing may go back to nothing: a moderator who
    // pressed «Добавить тему» by mistake is not stuck with the row. A saved
    // plan keeps at least one topic, as the service requires.
    const savedNothing = Boolean(topicPlanMeta) && !(topicPlanMeta.topics || []).length;
    if (!savedNothing || row.saved_slug) {
      showToast(t("topics.removeLast"), "error");
      return;
    }
    topicPlanDraft.topics = [];
    topicPlanDraft.schedule = {};
    renderTopicRows();
    renderTopicSchedule();
    return;
  }
  // Removing a topic a weekday still points at would leave the plan inconsistent,
  // so the day has to be reassigned first -- and the message says which day.
  const days = scheduledWeekdays().filter((day) => topicPlanDraft.schedule[day] === row.slug);
  if (days.length) {
    showToast(
      t("topics.removeBlocked", {
        label: topicRowLabel(row),
        days: days.map((day) => weekdayName(day)).join(", "),
      }),
      "error",
    );
    return;
  }
  topicPlanDraft.topics = topicPlanDraft.topics.filter((item) => item !== row);
  renderTopicRows();
  renderTopicSchedule();
}

// «Взять темы из шаблона» (OR-5): a desk that starts empty takes the
// configuration's topics and week into the form. Nothing is sent -- the
// moderator reviews them and saves with «Сохранить план», like any other edit
// -- and a form that already holds topics asks before they are replaced.
function fillTopicsFromTemplate() {
  if (!topicPlanDraft || !topicsEditable()) return;
  const template = topicPlanMeta && topicPlanMeta.template;
  if (!template || !Array.isArray(template.topics) || !template.topics.length) return;
  if (topicPlanDraft.topics.length && !window.confirm(t("topics.templateConfirm"))) return;
  topicPlanDraft.topics = template.topics.map((row) => ({
    slug: row.slug,
    label_ru: row.label_ru || "",
    label_en: row.label_en || "",
    keywords: Array.isArray(row.keywords) ? row.keywords.slice() : [],
    // Not saved by this desk: a new name before the first save is simply the
    // name, and the identifier follows it like on any unsaved row.
    saved_slug: "",
    saved_label_ru: "",
  }));
  const known = new Set(topicPlanDraft.topics.map((row) => row.slug));
  const fallback = topicPlanDraft.topics[0].slug;
  topicPlanDraft.schedule = {};
  scheduledWeekdays().forEach((day) => {
    const slug = (template.schedule || {})[String(day)];
    topicPlanDraft.schedule[day] = known.has(slug) ? slug : fallback;
  });
  renderTopicRows();
  renderTopicSchedule();
  showToast(t("topics.templateFilled"), "success");
}

async function loadTopicPlan() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    adoptTopicPlan(null);
    return;
  }
  try {
    adoptTopicPlan(await apiFetch("/api/moderation/topics"));
  } catch (error) {
    adoptTopicPlan(null);
    reportLoadFailure(error);
  }
}

function topicPlanPayload() {
  return {
    topics: topicPlanDraft.topics.map((row) => ({
      slug: row.slug,
      label_ru: row.label_ru.trim(),
      label_en: row.label_en.trim(),
      keywords: row.keywords,
    })),
    schedule: Object.fromEntries(
      scheduledWeekdays().map((day) => [String(day), topicPlanDraft.schedule[day]]),
    ),
  };
}

async function saveTopicPlan() {
  if (topicsSaveInFlight || !topicPlanDraft) return;
  if (!topicPlanDraft.topics.length) {
    showToast(t("topics.nothingToSave"), "error");
    return;
  }
  if (topicPlanHasSlugProblem()) {
    showToast(t("topics.slugFixFirst"), "error");
    return;
  }
  const payload = topicPlanPayload();
  topicsSaveInFlight = true;
  renderTopicPlan();
  try {
    const data = await apiFetch("/api/moderation/topics", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    topicsSaveInFlight = false;
    if (typeof topicsRefusal !== "undefined") topicsRefusal = null;
    adoptTopicPlan(data);
    showToast(t("topics.saved"), "success");
  } catch (error) {
    topicsSaveInFlight = false;
    // The edits stay on screen so the moderator can fix what the server named.
    renderTopicPlan();
    // A rubric the topic policy refuses (`topic_refused`, step DS-1.5): a
    // decision -- its category, reason and number in the reader's language,
    // kept under the catalogue -- never the server's sentence in a red toast.
    if (error.code === "topic_refused" && error.payload && error.payload.refusal && typeof topicsRefusalText === "function") {
      topicsRefusal = { ...error.payload.refusal, disputed: "" };
      renderTopicsPolicyNote();
      showToast(topicsRefusalText(topicsRefusal));
      return;
    }
    showToast(t("topics.saveFailed", { detail: error.message }), "error");
  }
}

async function resetTopicPlan() {
  if (topicsSaveInFlight) return;
  topicsSaveInFlight = true;
  renderTopicPlan();
  try {
    const data = await apiFetch("/api/moderation/topics/reset", {
      method: "POST",
      body: "{}",
    });
    topicsSaveInFlight = false;
    adoptTopicPlan(data);
    showToast(t("topics.resetDone"), "success");
  } catch (error) {
    topicsSaveInFlight = false;
    renderTopicPlan();
    showToast(t("topics.resetFailed", { detail: error.message }), "error");
  }
}

// --- Discovery v2: «Тематики» — topics in the owner's words (step DS-1.8) ---
//
// `docs/discovery/12-topic-intake-ux.md` U2-U3, `docs/design/material-guide.ru.md`.
// The block is drawn only when the service says so. `GET /api/moderation/discovery`
// answers `available` for an owner whose effective mode is not `off`, and
// `409 discovery_disabled` while `DISCOVERY_ENABLED` is off: then nothing of it
// shows, and the plan of v1 below works as it always did. The administrator's
// queue shows whenever v2 is enabled, whatever their own mode; the registers of
// the policy whatever `DISCOVERY_ENABLED` says -- the policy works from wave 1.
//
// Three rules hold for every node below:
// - whatever came from a model, the open web or a moderator is text
//   (`textContent`), never markup; a link is made of an `http`/`https` address
//   alone (`safeExternalHref`), in a new tab, `noopener noreferrer`;
// - red is for a failure: a refusal, a wait for approval and a suspension are
//   decisions and states (guide §2.4);
// - one filled button in each state of a window (guide §1).

const DISCOVERY_NICHE_SLUG = "@niche";
// Refusals that only say the cabinet is not for this view.
const DISCOVERY_QUIET_CODES = new Set(["discovery_disabled", "owner_required"]);
const BRIEF_GEO_LEVELS = ["world", "macro_region", "country", "region", "city"];
const BRIEF_FRESHNESS_HOURS = [24, 48, 72];
// The fields a version of a brief is saved with (`ANSWER_KEYS`, `app/prompts/brief.py`).
const BRIEF_ANSWER_KEYS = [
  "status", "input_language", "label_ru", "label_en", "scope_ru", "scope_en", "include", "exclude",
  "entities", "languages", "geography", "freshness_hours", "expected_breadth", "source_examples", "keywords",
  "assumptions", "questions", "split", "edition_hint", "instructions_ignored",
];

let discoveryState = null;
let discoveryQueue = null;
let policyRegisters = null;
let briefContext = null;
let briefReviewContext = null;
// The last refusal of a save of the v1 plan, shown under the catalogue until the next save.
let topicsRefusal = null;

const discoveryCabinet = document.getElementById("discoveryCabinet");
const discoveryRegistersNote = document.getElementById("discoveryRegistersNote");
const discoveryQueueBlock = document.getElementById("discoveryQueueBlock");
const discoveryQueueState = document.getElementById("discoveryQueueState");
const discoveryQueueList = document.getElementById("discoveryQueue");
const discoveryOwnBlock = document.getElementById("discoveryOwnBlock");
const discoveryNiche = document.getElementById("discoveryNiche");
const discoveryTopics = document.getElementById("discoveryTopics");
const discoveryAddTopicBtn = document.getElementById("discoveryAddTopicBtn");
const discoveryDisputesBlock = document.getElementById("discoveryDisputesBlock");
const discoveryDisputes = document.getElementById("discoveryDisputes");
const discoveryHint = document.getElementById("discoveryHint");
const policyRegistersCard = document.getElementById("policyRegistersCard");
const policyRegistersList = document.getElementById("policyRegistersList");
const policyRegistersHint = document.getElementById("policyRegistersHint");
const topicsPolicyNote = document.getElementById("topicsPolicyNote");
const briefDialog = document.getElementById("briefDialog");
const briefForm = document.getElementById("briefForm");
const briefDialogTitle = document.getElementById("briefDialogTitle");
const briefNicheLine = document.getElementById("briefNicheLine");
const briefInputStep = document.getElementById("briefInputStep");
const briefSourceLabel = document.getElementById("briefSourceLabel");
const briefSourceText = document.getElementById("briefSourceText");
const briefSourceSupport = document.getElementById("briefSourceSupport");
const briefSourceCounter = document.getElementById("briefSourceCounter");
const briefProgress = document.getElementById("briefProgress");
const briefProgressLabel = document.getElementById("briefProgressLabel");
const briefStep = document.getElementById("briefStep");
const briefStatus = document.getElementById("briefStatus");
const briefActions = document.getElementById("briefActions");
const briefReviewDialog = document.getElementById("briefReviewDialog");
const briefReviewTitle = document.getElementById("briefReviewTitle");
const briefReviewBody = document.getElementById("briefReviewBody");
const briefReviewComment = document.getElementById("briefReviewComment");
const briefReviewCommentSupport = document.getElementById("briefReviewCommentSupport");
const briefReviewStatus = document.getElementById("briefReviewStatus");
const briefReviewActions = document.getElementById("briefReviewActions");

// --- pure helpers ---

// A link is made of an `http`/`https` address alone: `javascript:`, `data:` and
// anything that does not parse are no link at all.
function safeExternalHref(value) {
  const text = String(value || "").trim();
  if (!text) return "";
  let parsed;
  try {
    parsed = new URL(text);
  } catch (_) {
    return "";
  }
  return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : "";
}

function localizedField(entry, ruKey, enKey) {
  if (!entry) return "";
  const own = currentLanguage === "en" ? entry[enKey] : entry[ruKey];
  const other = currentLanguage === "en" ? entry[ruKey] : entry[enKey];
  return String(own || other || "").trim();
}

function briefCategoryLabel(category) {
  return category ? localizedField(category, "label_ru", "label_en") : "";
}

function briefCategoryReason(category) {
  return category ? localizedField(category, "reason_ru", "reason_en") : "";
}

function briefTextKey(text) {
  return String(text || "").trim().toLowerCase();
}

function cloneBriefFields(fields) {
  const source = fields || {};
  const copy = {};
  BRIEF_ANSWER_KEYS.forEach((key) => {
    copy[key] = source[key] === undefined ? null : JSON.parse(JSON.stringify(source[key]));
  });
  ["include", "exclude", "entities", "source_examples", "keywords", "assumptions", "questions", "split"].forEach((key) => {
    if (!Array.isArray(copy[key])) copy[key] = [];
  });
  if (typeof copy.instructions_ignored !== "boolean") copy.instructions_ignored = false;
  return copy;
}

// A chosen option of a question or an assumption, applied without a call
// (`topic_brief_draft.v2`): its places come with their level, so rule P-1
// reads a city chosen here as the server reads one the model wrote.
function applyBriefOption(fields, option) {
  const apply = (option && option.apply) || {};
  const next = cloneBriefFields(fields);
  if (apply.scope_ru) next.scope_ru = String(apply.scope_ru);
  if (apply.scope_en) next.scope_en = String(apply.scope_en);
  [["include", apply.add_include_ru], ["exclude", apply.add_exclude_ru]].forEach(([kind, added]) => {
    (Array.isArray(added) ? added : []).forEach((text) => {
      const value = String(text || "").trim();
      if (!value || next[kind].length >= FIELD_LIMITS.briefAspects) return;
      if (next[kind].some((entry) => briefTextKey(entry.text_ru) === briefTextKey(value))) return;
      next[kind].push({ text_ru: value, text_en: "", origin: "user", verbatim: "" });
    });
  });
  if (Array.isArray(apply.geography)) {
    next.geography = apply.geography.slice(0, FIELD_LIMITS.briefPlaces).map((place) => ({
      name_ru: String((place && place.name_ru) || ""),
      name_en: String((place && place.name_en) || ""),
      level: BRIEF_GEO_LEVELS.includes(place && place.level) ? place.level : "region",
      origin: "user",
      verbatim: "",
    }));
  }
  if (Array.isArray(apply.languages) && apply.languages.length) {
    const allowed = Array.from(new Set(apply.languages.filter((code) => code === "ru" || code === "en")));
    if (allowed.length) next.languages = { allowed, ru_share_percent: null, origin: "user", verbatim: "" };
  }
  return next;
}

// What a status chip of a brief says and how it looks: never red (guide §2.4).
function briefStatusChip(version) {
  if (!version) return { key: "topics.statusNoBrief", tone: "" };
  if (version.state === "pending_approval") return { key: "topics.statusPending", tone: "is-scheduled" };
  if (version.state === "needs_changes") return { key: "topics.statusNeedsChanges", tone: "is-scheduled" };
  if (version.state === "rejected") return { key: "topics.statusRejected", tone: "" };
  if (version.state === "stopped") return { key: "topics.statusStopped", tone: "is-scheduled" };
  if (version.state === "active" && !version.verdict_current) return { key: "topics.statusStale", tone: "is-scheduled" };
  return { key: "topics.statusDescribed", tone: "is-published" };
}

// --- nodes ---

function discoveryNode(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

// A repeated action names its item for a screen reader: «Рассмотреть — …».
function discoveryActionFor(button, title) {
  if (title) button.setAttribute("aria-label", t("discovery.actionFor", { action: button.textContent, title }));
  return button;
}

function discoveryButton(label, className, onClick) {
  const button = discoveryNode("button", className, label);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

function discoveryChip(key, tone) {
  return discoveryNode("span", `md-chip md-chip--assist${tone ? ` ${tone}` : ""}`, t(key));
}

// An address of a source example: a link only when it is `http`/`https`.
function briefSourceLink(domain) {
  const text = String(domain || "").trim();
  const href = text ? safeExternalHref(`https://${text}`) : "";
  if (!href) return discoveryNode("span", "brief-source__domain", text);
  const link = discoveryNode("a", "brief-source__domain", text);
  link.setAttribute("href", href);
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  return link;
}

// --- the cabinet ---

function discoveryQuiet(error) {
  return Boolean(error && (error.status === 401 || DISCOVERY_QUIET_CODES.has(error.code)));
}

async function loadDiscovery() {
  discoveryState = null;
  discoveryQueue = null;
  policyRegisters = null;
  if (isModeratorAuthorized && !ownerScopeIsAll()) {
    try {
      discoveryState = await apiFetch("/api/moderation/discovery");
    } catch (error) {
      if (!discoveryQuiet(error)) reportLoadFailure(error);
    }
  }
  if (isAdmin) {
    try {
      discoveryQueue = await apiFetch("/api/admin/discovery/queue");
    } catch (error) {
      if (!discoveryQuiet(error)) reportLoadFailure(error);
    }
    try {
      policyRegisters = await apiFetch("/api/admin/discovery/registers?limit=100");
    } catch (error) {
      if (!discoveryQuiet(error)) reportLoadFailure(error);
    }
  }
  renderDiscovery();
}

// POL-08: after five refusals within 24 hours the owner's topic input waits out
// a pause of 24 hours. The cabinet and the window say so, and until when; the
// service refuses a parse or a save meanwhile (`topic_input_paused`).
function discoveryPausedUntil() {
  const until = discoveryState && discoveryState.input_paused_until;
  if (!until) return "";
  const end = new Date(`${until}Z`);
  return Number.isNaN(end.getTime()) || end.getTime() > Date.now() ? String(until) : "";
}

function noteDiscoveryPause(until) {
  if (!discoveryState) return;
  discoveryState.input_paused_until = until || null;
  renderDiscoveryCabinet();
}

function discoveryPauseText(until) {
  return until
    ? `${t("topicIntake.paused")} ${t("topicIntake.pausedUntil", { date: formatPlanStamp(until) })}`
    : t("topicIntake.paused");
}

function renderDiscovery() {
  renderDiscoveryCabinet();
  renderPolicyRegisters();
  renderTopicsPolicyNote();
}

function renderDiscoveryCabinet() {
  if (!discoveryCabinet) return;
  const own = Boolean(discoveryState && discoveryState.available);
  const queue = Boolean(isAdmin && discoveryQueue);
  discoveryCabinet.classList.toggle("hidden", !own && !queue);
  discoveryOwnBlock.classList.toggle("hidden", !own);
  discoveryQueueBlock.classList.toggle("hidden", !queue);
  // I-D11: while a mandatory register is stale no topic is «разрешено» -- every
  // new one waits for the administrator, and that is a wait, not a refusal.
  discoveryRegistersNote.classList.toggle("hidden", !own || Boolean(discoveryState.registers_fresh));
  discoveryHint.textContent = "";
  if (queue) renderDiscoveryQueue();
  // The window of a catalogue belongs to the cabinet: with the cabinet gone, it closes (step DS-2.10).
  if (!own && catalogContext) closeCatalogDialog();
  if (!own) return;
  const pausedUntil = discoveryPausedUntil();
  if (pausedUntil) discoveryHint.textContent = discoveryPauseText(pausedUntil);
  discoveryAddTopicBtn.disabled = ownerScopeIsAll();
  renderDiscoveryNiche();
  renderDiscoveryTopics();
  renderDiscoveryDisputes();
}

function briefCardNode(version, fallbackLabel, actions, extraLines) {
  const card = discoveryNode("div", "discovery-item");
  const head = discoveryNode("div", "discovery-item__head");
  const brief = version ? version.brief || {} : {};
  const title = localizedField(brief, "label_ru", "label_en") || fallbackLabel || "";
  head.appendChild(discoveryNode("p", "discovery-item__title", title));
  const chip = briefStatusChip(version);
  head.appendChild(discoveryChip(chip.key, chip.tone));
  card.appendChild(head);
  const scope = localizedField(brief, "scope_ru", "scope_en");
  if (scope) card.appendChild(discoveryNode("p", "discovery-item__meta", scope));
  if (version && version.state === "pending_approval") {
    // A version in force the gates of its plan sent back (`07` §1.2): why, without the queries or the gates.
    const held = Boolean(version.verdict && version.verdict.wait === "held");
    card.appendChild(discoveryNode("p", "discovery-item__meta", t(held ? "topics.heldNote" : "topics.statusPendingNote")));
  }
  if (version && version.state === "stopped") {
    card.appendChild(discoveryNode("p", "discovery-item__meta", t("topics.stoppedNote")));
  }
  if (version && version.admin_comment && ["needs_changes", "rejected"].includes(version.state)) {
    card.appendChild(discoveryNode("p", "discovery-item__meta", t("topics.adminComment", { note: version.admin_comment })));
  }
  (extraLines || []).forEach((line) => card.appendChild(discoveryNode("p", "discovery-item__meta", line)));
  const row = discoveryNode("div", "discovery-item__actions");
  actions.forEach((action) => row.appendChild(discoveryActionFor(action, title)));
  card.appendChild(row);
  return card;
}

function renderDiscoveryNiche() {
  discoveryNiche.replaceChildren();
  const card = discoveryState.niche;
  if (!card) {
    discoveryNiche.appendChild(discoveryNode("p", "topics-empty", t("niche.empty")));
    const row = discoveryNode("div", "discovery-item__actions");
    row.appendChild(discoveryButton(t("niche.describe"), "btn", () => openBriefDialog({ level: "niche" })));
    discoveryNiche.appendChild(row);
    return;
  }
  discoveryNiche.appendChild(
    briefCardNode(card.newest, t("niche.title"), [
      discoveryButton(t("topicIntake.change"), "btn", () => openBriefDialog({ level: "niche", existing: true })),
      catalogButton(DISCOVERY_NICHE_SLUG, null),
    ]),
  );
}

function planTopicsForDiscovery() {
  return topicPlanMeta && Array.isArray(topicPlanMeta.topics) ? topicPlanMeta.topics : [];
}

function renderDiscoveryTopics() {
  discoveryTopics.replaceChildren();
  const briefs = new Map((discoveryState.topics || []).map((card) => [card.topic_slug, card]));
  const plan = planTopicsForDiscovery();
  const slugs = [...plan.map((topic) => topic.slug), ...Array.from(briefs.keys()).filter((slug) => !plan.some((topic) => topic.slug === slug))];
  if (!slugs.length) {
    discoveryTopics.appendChild(discoveryNode("p", "topics-empty", t("discovery.noTopics")));
    return;
  }
  slugs.forEach((slug) => {
    const card = briefs.get(slug) || null;
    const rubric = plan.find((topic) => topic.slug === slug) || null;
    const label = rubric ? topicRowLabel(rubric) : "";
    const actions = [
      discoveryButton(t(card ? "topicIntake.change" : "topics.describe"), "btn", () => openBriefDialog({
        level: "topic", slug, existing: Boolean(card), rubric,
      })),
    ];
    // The catalogue of sources of a described topic (step DS-2.10).
    if (card) actions.push(catalogButton(slug, catalogLabels(card, label)));
    if (!rubric && card) {
      actions.push(discoveryButton(t("discovery.addToPlan"), "btn", () => addBriefToPlan(card)));
    }
    const lines = [];
    if (card && card.newest.state === "pending_approval" && card.in_force) lines.push(t("discovery.inForce", { n: card.in_force }));
    if (!rubric && card) lines.push(t("discovery.notInPlan"));
    const suspension = rubric ? topicSuspension(slug) : null;
    if (suspension) {
      lines.push(t("topics.suspendedNote", { category: briefCategoryLabel(suspension), reason: briefCategoryReason(suspension) }));
    }
    discoveryTopics.appendChild(briefCardNode(card ? card.newest : null, label || slug, actions, lines));
  });
}

function renderDiscoveryDisputes() {
  discoveryDisputes.replaceChildren();
  const disputes = discoveryState.disputes || [];
  const usage = discoveryState.dispute_usage || {};
  discoveryDisputesBlock.classList.toggle("hidden", !disputes.length && !usage.next_from);
  disputes.forEach((dispute) => {
    const item = discoveryNode("div", "discovery-item");
    item.appendChild(discoveryNode("p", "discovery-item__title", t("discovery.disputeRow", {
      id: dispute.refusal_id, category: briefCategoryLabel(dispute.category),
    })));
    item.appendChild(discoveryNode("p", "discovery-item__meta", t(`discovery.disputeState.${dispute.state}`, {
      date: formatPlanStamp(dispute.decided_at || dispute.created_at),
    })));
    if (dispute.answer) item.appendChild(discoveryNode("p", "discovery-item__meta", t("topics.adminComment", { note: dispute.answer })));
    discoveryDisputes.appendChild(item);
  });
  if (usage.next_from) {
    discoveryDisputes.appendChild(discoveryNode("p", "discovery-item__meta", t("topicIntake.appealMonthly", { date: usage.next_from })));
  }
}

// A topic described here and missing from the catalogue goes into the form of
// the plan, as the template does: the moderator saves it with «Сохранить план»,
// and the save of v1 checks it like any rubric.
function addBriefToPlan(card) {
  if (!topicPlanDraft || !topicsEditable()) return;
  const brief = card.newest.brief || {};
  if (topicPlanDraft.topics.some((row) => row.slug === card.topic_slug)) return;
  const row = {
    slug: card.topic_slug,
    label_ru: String(brief.label_ru || "").slice(0, FIELD_LIMITS.topicLabel),
    label_en: String(brief.label_en || "").slice(0, FIELD_LIMITS.topicLabel),
    keywords: (Array.isArray(brief.keywords) ? brief.keywords : []).slice(0, 30),
    saved_slug: "",
    saved_label_ru: "",
  };
  const wasEmpty = topicPlanDraft.topics.length === 0;
  topicPlanDraft.topics.push(row);
  if (wasEmpty) scheduledWeekdays().forEach((day) => { topicPlanDraft.schedule[day] = row.slug; });
  renderTopicRows();
  renderTopicSchedule();
  showToast(t("discovery.addedToPlan", { label: row.label_ru }), "success");
}

// --- the administrator's queue ---

function renderDiscoveryQueue() {
  discoveryQueueList.replaceChildren();
  const items = (discoveryQueue && discoveryQueue.items) || [];
  discoveryQueueState.textContent = items.length ? t("adminTopics.state", { count: items.length }) : t("adminTopics.stateNone");
  if (!items.length) {
    discoveryQueueList.appendChild(discoveryNode("p", "topics-empty", t("adminTopics.empty")));
    return;
  }
  items.forEach((item) => {
    const row = discoveryNode("div", "discovery-item");
    const owner = (item.owner && (item.owner.display_name || item.owner.login)) || "";
    const head = discoveryNode("div", "discovery-item__head");
    let title = "";
    if (item.kind === "brief") {
      const version = item.version;
      title = t("adminTopics.row", {
        owner, label: localizedField(version.brief, "label_ru", "label_en") || version.topic_slug, n: version.version,
      });
      head.appendChild(discoveryNode("p", "discovery-item__title", title));
      const category = version.policy && version.policy.category;
      const why = version.hold ? t("adminTopics.whyHeld") : category ? briefCategoryLabel(category) : t("adminTopics.whyReview");
      row.append(head, discoveryNode("p", "discovery-item__meta", why));
    } else {
      const dispute = item.dispute;
      title = t("adminTopics.disputeRow", { owner, id: dispute.refusal_id });
      head.appendChild(discoveryNode("p", "discovery-item__title", title));
      row.append(head, discoveryNode("p", "discovery-item__meta", briefCategoryLabel(dispute.category)));
    }
    const actions = discoveryNode("div", "discovery-item__actions");
    actions.appendChild(discoveryActionFor(discoveryButton(t("adminTopics.review"), "btn", () => openBriefReview(item)), title));
    row.appendChild(actions);
    discoveryQueueList.appendChild(row);
  });
}

// --- the registers of the policy ---

function renderPolicyRegisters() {
  if (!policyRegistersCard) return;
  const data = policyRegisters;
  policyRegistersCard.classList.toggle("hidden", !isAdmin || !data);
  if (!data) return;
  policyRegistersList.replaceChildren();
  const runs = Array.isArray(data.runs) ? data.runs : [];
  (data.registers || []).filter((register) => register.mandatory).forEach((register) => {
    const item = discoveryNode("div", "discovery-item");
    const head = discoveryNode("div", "discovery-item__head");
    head.appendChild(discoveryNode("p", "discovery-item__title", localizedField(register, "title_ru", "title_en")));
    const fresh = (data.freshness || {})[register.code] === "ok";
    head.appendChild(discoveryChip(fresh ? "policyRegisters.fresh" : "policyRegisters.stale", fresh ? "is-published" : "is-warning"));
    item.appendChild(head);
    const success = (data.last_success || {})[register.code];
    item.appendChild(discoveryNode("p", "discovery-item__meta", success
      ? t("policyRegisters.lastSuccess", { date: formatPlanStamp(success) })
      : t("policyRegisters.never")));
    const last = runs.find((run) => run.register === register.code);
    if (last && last.status === "refused") {
      const diff = last.diff || {};
      item.appendChild(discoveryNode("p", "discovery-item__meta", t(`policyRegisters.refused.${last.error === "empty" ? "empty" : "shrunk"}`, {
        id: last.id, entries: last.entries_in_force, previous: diff.previous_in_force === undefined || diff.previous_in_force === null ? "—" : diff.previous_in_force,
      })));
      if (last.error !== "empty") {
        const actions = discoveryNode("div", "discovery-item__actions");
        if (diff.accepted) {
          actions.appendChild(discoveryNode("p", "discovery-item__meta", t("policyRegisters.accepted", { date: formatPlanStamp(diff.accepted.at) })));
        } else {
          actions.appendChild(discoveryActionFor(
            discoveryButton(t("policyRegisters.accept"), "btn", () => acceptRegisterShrink(register, last)),
            localizedField(register, "title_ru", "title_en"),
          ));
        }
        item.appendChild(actions);
      }
    }
    policyRegistersList.appendChild(item);
  });
  policyRegistersHint.textContent = data.sync_enabled ? "" : t("policyRegisters.syncOff");
}

async function acceptRegisterShrink(register, run) {
  const title = localizedField(register, "title_ru", "title_en");
  if (!window.confirm(t("policyRegisters.confirmAccept", { title, entries: run.entries_in_force, id: run.id }))) return;
  try {
    await apiFetch(`/api/admin/discovery/registers/runs/${encodeURIComponent(run.id)}/accept`, { method: "POST", body: "{}" });
    showToast(t("policyRegisters.acceptedNotice", { title }), "success");
  } catch (error) {
    showToast(t("policyRegisters.acceptFailed", { detail: error.message }), "error");
  }
  await loadDiscovery();
}

// --- the plan of v1: suspended and refused rubrics ---

function topicSuspension(slug) {
  const found = topicPlanMeta && Array.isArray(topicPlanMeta.suspended) ? topicPlanMeta.suspended : [];
  return found.find((entry) => entry.slug === slug) || null;
}

function topicsRefusalText(refusal) {
  const category = {
    label_ru: refusal.category_label_ru, label_en: refusal.category_label_en,
    reason_ru: refusal.reason_ru, reason_en: refusal.reason_en,
  };
  return t(refusal.topic_index ? "topics.refusedNotice" : "topics.refusedNoticeNoIndex", {
    index: refusal.topic_index, category: briefCategoryLabel(category), reason: briefCategoryReason(category), id: refusal.decision_id,
  });
}

function renderTopicsPolicyNote() {
  if (!topicsPolicyNote) return;
  topicsPolicyNote.replaceChildren();
  const suspended = topicPlanMeta && Array.isArray(topicPlanMeta.suspended) ? topicPlanMeta.suspended : [];
  const lines = [];
  if (topicsRefusal) lines.push(topicsRefusalText(topicsRefusal));
  suspended.forEach((entry) => {
    const rubric = planTopicsForDiscovery().find((topic) => topic.slug === entry.slug);
    lines.push(t("topics.suspendedNotice", { label: rubric ? topicRowLabel(rubric) : entry.slug, category: briefCategoryLabel(entry) }));
  });
  topicsPolicyNote.classList.toggle("hidden", !lines.length);
  lines.forEach((line) => topicsPolicyNote.appendChild(discoveryNode("span", "topics-policy-line", line)));
  if (!topicsRefusal) return;
  if (discoveryState && discoveryState.available) {
    if (topicsRefusal.disputed) {
      topicsPolicyNote.appendChild(discoveryNode("span", "topics-policy-line", t("topicIntake.appealSent", { date: topicsRefusal.disputed })));
    } else {
      topicsPolicyNote.appendChild(discoveryButton(t("topicIntake.appeal"), "btn", () => disputeTopicsRefusal()));
    }
  } else {
    topicsPolicyNote.appendChild(discoveryNode("span", "topics-policy-line", t("topics.refusedContact", { id: topicsRefusal.decision_id })));
  }
}

async function disputeTopicsRefusal() {
  const refusal = topicsRefusal;
  if (!refusal || refusal.disputed) return;
  try {
    const data = await apiFetch("/api/moderation/discovery/disputes", {
      method: "POST", body: JSON.stringify({ decision_id: refusal.decision_id }),
    });
    refusal.disputed = formatPlanStamp(data.dispute.created_at);
    showToast(t("topicIntake.appealSent", { date: refusal.disputed }), "success");
  } catch (error) {
    showToast(error.message, "error");
  }
  renderTopicsPolicyNote();
}

// --- the window of a niche or a topic ---

function openBriefDialog(options) {
  if (!briefDialog || ownerScopeIsAll()) return;
  const level = options.level === "niche" ? "niche" : "topic";
  const card = level === "niche"
    ? discoveryState && discoveryState.niche
    : (discoveryState && (discoveryState.topics || []).find((entry) => entry.topic_slug === options.slug)) || null;
  briefContext = {
    level,
    slug: level === "niche" ? DISCOVERY_NICHE_SLUG : options.slug || "",
    rubric: options.rubric || null,
    existing: Boolean(card),
    step: "input",
    sourceText: "",
    fields: null,
    verdict: null,
    notes: [],
    parsedBy: "model",
    refusal: null,
    dispute: null,
    answers: {},
    chosen: {},
    edited: false,
    busy: false,
    stage: "",
    error: "",
    inputNote: "",
    opener: document.activeElement,
  };
  clearFieldError(briefSourceText);
  briefSourceText.value = "";
  if (card) {
    // An existing brief opens on its card: no call (K5). The description comes
    // back into the field for «Изменить описание».
    const version = card.newest;
    const brief = version.brief || {};
    briefContext.sourceText = String(brief.source_text || "");
    briefSourceText.value = briefContext.sourceText;
    briefContext.fields = cloneBriefFields(brief);
    briefContext.parsedBy = brief.parsed_by === "manual" ? "manual" : "model";
    briefContext.notes = Array.isArray(brief.notes) ? brief.notes : [];
    briefContext.verdict = version.verdict;
    briefContext.step = "card";
  }
  if (discoveryPausedUntil()) briefContext.step = "paused";
  renderBriefDialog();
  if (!briefDialog.open) briefDialog.showModal();
  focusBriefHeading();
}

function closeBriefDialog(force) {
  const context = briefContext;
  if (!context) {
    if (briefDialog && briefDialog.open) briefDialog.close();
    return;
  }
  if (!force && context.busy) return;
  if (!force && context.step === "card" && context.edited && !window.confirm(t("topicIntake.closeConfirm"))) return;
  briefContext = null;
  if (briefDialog.open) briefDialog.close();
  if (context.opener && typeof context.opener.focus === "function") context.opener.focus();
}

function focusBriefHeading() {
  const heading = briefStep && briefStep.querySelector ? briefStep.querySelector("[data-brief-focus]") : null;
  const target = heading || briefDialogTitle;
  if (target && typeof target.focus === "function") target.focus();
}

function briefTitleText(context) {
  if (context.level === "niche") return t("niche.title");
  const label = context.fields && context.fields.label_ru
    ? localizedField(context.fields, "label_ru", "label_en")
    : context.rubric ? topicRowLabel(context.rubric) : "";
  return context.existing || context.rubric ? t("topicIntake.titleEdit", { label }) : t("topicIntake.titleNew");
}

function renderBriefDialog() {
  const context = briefContext;
  if (!context) return;
  briefDialogTitle.textContent = briefTitleText(context);
  const niche = discoveryState && discoveryState.niche ? discoveryState.niche.newest : null;
  const nicheLine = context.level === "topic" && niche ? localizedField(niche.brief || {}, "label_ru", "label_en") : "";
  briefNicheLine.textContent = nicheLine ? t("topicIntake.nicheLine", { niche: nicheLine }) : "";
  briefNicheLine.classList.toggle("hidden", !nicheLine);
  briefSourceLabel.textContent = t(context.level === "niche" ? "niche.fieldLabel" : "topicIntake.fieldLabel");
  briefInputStep.classList.toggle("hidden", context.step !== "input");
  briefSourceText.readOnly = context.busy;
  renderBriefCounter();
  briefProgress.classList.toggle("hidden", !context.busy);
  briefProgressLabel.textContent = context.busy ? t(`topicIntake.stage.${context.stage}`) : "";
  if (briefForm) briefForm.setAttribute("aria-busy", String(context.busy));
  briefStep.replaceChildren();
  briefStep.classList.toggle("hidden", context.step === "input" || context.busy);
  if (!context.busy) {
    if (context.step === "questions") renderBriefQuestions(context);
    else if (context.step === "card") renderBriefCard(context);
    else if (context.step === "refusal") renderBriefRefusal(context);
    else if (context.step === "paused") renderBriefPause();
  }
  briefStatus.textContent = context.error || (context.step === "input" ? context.inputNote : "");
  briefStatus.classList.toggle("is-error", Boolean(context.error));
  renderBriefActions(context);
}

function renderBriefCounter() {
  const length = briefSourceText.value.length;
  const near = length >= Math.floor(FIELD_LIMITS.briefSourceMax * 0.8);
  briefSourceCounter.textContent = near ? t("topicIntake.counter", { count: length, max: FIELD_LIMITS.briefSourceMax }) : "";
  briefSourceCounter.classList.toggle("hidden", !near);
}

function renderBriefActions(context) {
  briefActions.replaceChildren();
  if (context.busy) return;
  const close = (key) => discoveryButton(t(key), "btn", () => closeBriefDialog(false));
  if (context.step === "input") {
    briefActions.append(
      close("topicIntake.cancel"),
      discoveryButton(t(context.level === "niche" ? "niche.parse" : "topicIntake.parse"), "btn approve", () => parseBrief([])),
    );
  } else if (context.step === "questions") {
    briefActions.append(
      discoveryButton(t("topicIntake.skip"), "btn", () => { context.step = "card"; renderBriefDialog(); focusBriefHeading(); }),
      discoveryButton(t("topicIntake.continue"), "btn approve", () => answerBriefQuestions()),
    );
  } else if (context.step === "card") {
    const pending = context.verdict && context.verdict.status === "pending";
    const saveKey = pending ? "topicIntake.submit" : context.level === "niche" ? "niche.save" : "topicIntake.save";
    briefActions.append(close("topicIntake.cancel"), discoveryButton(t(saveKey), "btn approve", () => saveBrief()));
  } else if (context.step === "paused") {
    briefActions.append(close("topicIntake.close"));
  } else if (context.step === "refusal") {
    if (context.dispute && context.dispute.open) {
      briefActions.append(
        discoveryButton(t("topicIntake.cancel"), "btn", () => { context.dispute.open = false; renderBriefDialog(); }),
        discoveryButton(t("topicIntake.appealSend"), "btn approve", () => sendBriefDispute()),
      );
    } else {
      briefActions.append(
        close("topicIntake.close"),
        discoveryButton(t("topicIntake.another"), "btn approve", () => describeAnotherTopic()),
      );
    }
  }
}

function briefFailure(error) {
  if (error && error.code === "budget_exhausted") return t("topicIntake.budget", { detail: error.message });
  if (error && error.status === 0) return t("topicIntake.failed");
  return t("topicIntake.requestFailed", { detail: (error && error.message) || String(error) });
}

async function parseBrief(answers) {
  const context = briefContext;
  if (!context || context.busy) return;
  const text = briefSourceText.value.trim();
  clearFieldError(briefSourceText);
  if (text.length < FIELD_LIMITS.briefSourceMin) {
    setFieldError(briefSourceText, t("topicIntake.fieldEmpty"));
    return;
  }
  if (text.length > FIELD_LIMITS.briefSourceMax) {
    setFieldError(briefSourceText, t("topicIntake.fieldTooLong", { max: FIELD_LIMITS.briefSourceMax }));
    return;
  }
  context.sourceText = text;
  context.busy = true;
  context.stage = answers.length ? "answers" : "brief";
  context.error = "";
  context.inputNote = "";
  renderBriefDialog();
  try {
    const data = await apiFetch("/api/moderation/discovery/briefs/parse", {
      method: "POST",
      body: JSON.stringify({
        level: context.level,
        topic_slug: context.level === "topic" && context.slug ? context.slug : null,
        source_text: text,
        answers,
      }),
    });
    if (briefContext !== context) return;
    context.busy = false;
    acceptParsedBrief(context, data, answers.length > 0);
  } catch (error) {
    if (briefContext !== context) return;
    context.busy = false;
    if (error.code === "topic_refused" && error.payload && error.payload.refusal) {
      showBriefRefusal(context, error.payload.refusal);
      noteDiscoveryPause(error.payload.input_paused_until);
    } else if (error.code === "topic_input_paused") {
      noteDiscoveryPause(error.payload && error.payload.paused_until);
      context.step = "paused";
    } else {
      context.error = briefFailure(error);
    }
  }
  renderBriefDialog();
  focusBriefHeading();
}

function acceptParsedBrief(context, data, answered) {
  const draft = data.draft || {};
  const fields = cloneBriefFields(draft.fields);
  // A saved topic keeps its name: a new parse does not rename it (K6).
  const keep = context.rubric || (context.existing && context.fields);
  if (keep && context.level === "topic") {
    fields.label_ru = keep.label_ru || fields.label_ru;
    fields.label_en = keep.label_en || fields.label_en;
  }
  context.fields = fields;
  context.verdict = data.verdict || null;
  context.notes = Array.isArray(draft.notes) ? draft.notes : [];
  context.parsedBy = draft.parsed_by === "manual" ? "manual" : "model";
  context.edited = false;
  context.answers = {};
  context.chosen = {};
  if (fields.status === "not_a_topic") {
    context.step = "input";
    context.inputNote = t("topicIntake.notUnderstood");
  } else if (fields.questions.length && !answered) {
    context.step = "questions";
  } else {
    context.step = "card";
  }
}

function showBriefRefusal(context, refusal) {
  context.step = "refusal";
  context.refusal = refusal;
  context.dispute = null;
  // The refusal does not leave the words for another try (POL-02).
  briefSourceText.value = "";
  context.sourceText = "";
  context.fields = null;
}

function describeAnotherTopic() {
  const context = briefContext;
  if (!context) return;
  context.step = "input";
  context.refusal = null;
  context.dispute = null;
  context.error = "";
  context.inputNote = "";
  context.existing = false;
  if (!context.rubric && context.level === "topic") context.slug = "";
  briefSourceText.value = "";
  if (discoveryPausedUntil()) {
    context.step = "paused";
    renderBriefDialog();
    focusBriefHeading();
    return;
  }
  renderBriefDialog();
  briefSourceText.focus();
}

function renderBriefQuestions(context) {
  const heading = discoveryNode("h3", "brief-heading", t("topicIntake.questionsTitle"));
  heading.setAttribute("tabindex", "-1");
  heading.setAttribute("data-brief-focus", "true");
  briefStep.appendChild(heading);
  briefStep.appendChild(discoveryNode("p", "brief-quote", t("topicIntake.youWroteText", { text: context.sourceText })));
  context.fields.questions.forEach((question, index) => {
    const set = discoveryNode("fieldset", "brief-question");
    set.appendChild(discoveryNode("legend", "brief-question__text", localizedField(question, "text_ru", "text_en")));
    const name = `briefQuestion${index}`;
    const choose = (value) => { context.answers[index] = value; };
    (question.options || []).forEach((option) => {
      set.appendChild(briefRadio(name, `${name}-${option.id}`, localizedField(option, "label_ru", "label_en"),
        context.answers[index] === option.id, () => choose(option.id)));
    });
    const otherId = `${name}-other`;
    const other = context.answers[index] && typeof context.answers[index] === "object" ? context.answers[index] : null;
    const otherInput = document.createElement("input");
    otherInput.className = "auth-input";
    otherInput.type = "text";
    otherInput.maxLength = FIELD_LIMITS.briefAnswer;
    otherInput.id = `${otherId}-text`;
    otherInput.value = other ? other.text : "";
    otherInput.setAttribute("aria-label", t("topicIntake.otherAria"));
    otherInput.addEventListener("input", () => { context.answers[index] = { text: otherInput.value }; });
    set.appendChild(briefRadio(name, otherId, t("topicIntake.other"), Boolean(other), () => choose({ text: otherInput.value })));
    set.appendChild(otherInput);
    briefStep.appendChild(set);
  });
}

function briefRadio(name, id, label, checked, onChange) {
  const row = discoveryNode("div", "brief-radio");
  const input = document.createElement("input");
  input.type = "radio";
  input.name = name;
  input.id = id;
  input.checked = checked;
  input.addEventListener("change", onChange);
  const text = discoveryNode("label", "", label);
  text.setAttribute("for", id);
  row.append(input, text);
  return row;
}

function answerBriefQuestions() {
  const context = briefContext;
  if (!context) return;
  const questions = context.fields.questions || [];
  const missing = questions.findIndex((_, index) => {
    const answer = context.answers[index];
    return !answer || (typeof answer === "object" && !String(answer.text || "").trim());
  });
  if (missing >= 0) {
    context.error = t("topicIntake.answerMissing");
    renderBriefDialog();
    return;
  }
  const typed = [];
  let fields = context.fields;
  questions.forEach((question, index) => {
    const answer = context.answers[index];
    if (typeof answer === "object") {
      typed.push(String(answer.text).trim().slice(0, FIELD_LIMITS.briefAnswer));
    } else {
      const option = (question.options || []).find((entry) => entry.id === answer);
      if (option) fields = applyBriefOption(fields, option);
    }
  });
  context.error = "";
  if (typed.length) {
    // «Другое: …» is read by the model again, as data (`06` L1.4): a second, paid parse.
    void parseBrief(typed);
    return;
  }
  context.fields = fields;
  context.edited = true;
  context.step = "card";
  renderBriefDialog();
  focusBriefHeading();
}

function briefNoteKeys(context) {
  const keys = [];
  if (context.parsedBy === "manual") keys.push("topicIntake.manualForm");
  if (context.notes.includes("exclusions_unconfirmed")) keys.push("topicIntake.checkExclusions");
  if (context.notes.some((note) => String(note).startsWith("example_excluded"))) keys.push("topicIntake.exampleExcluded");
  return keys;
}

function renderBriefVerdict(context) {
  const verdict = context.verdict;
  if (verdict && verdict.wait === "held") {
    // Level T allowed the version; the gates of its plan sent it to the administrator.
    const held = discoveryNode("div", "notice brief-verdict");
    held.appendChild(discoveryNode("p", "brief-verdict__title", t("topicIntake.reviewTitle")));
    held.appendChild(discoveryNode("p", "", t("topicIntake.heldText")));
    return held;
  }
  if (!verdict || verdict.status !== "pending") return null;
  const box = discoveryNode("div", "notice brief-verdict");
  if (verdict.wait === "category" && verdict.category) {
    box.appendChild(discoveryNode("p", "brief-verdict__title", t("topicIntake.restrictedTitle")));
    box.appendChild(discoveryNode("p", "", t("topicIntake.restrictedText", { category: briefCategoryLabel(verdict.category) })));
  } else {
    box.appendChild(discoveryNode("p", "brief-verdict__title", t("topicIntake.reviewTitle")));
    box.appendChild(discoveryNode("p", "", t("topicIntake.reviewText")));
  }
  if (discoveryState && !discoveryState.registers_fresh) box.appendChild(discoveryNode("p", "", t("discovery.registersStale")));
  if (Array.isArray(verdict.conditions) && verdict.conditions.length) {
    box.appendChild(discoveryNode("p", "", t("topicIntake.conditions", {
      list: verdict.conditions.map((entry) => localizedField(entry, "label_ru", "label_en")).join(", "),
    })));
  }
  return box;
}

function renderBriefCard(context) {
  const fields = context.fields;
  const heading = discoveryNode("h3", "brief-heading", t(context.level === "niche" ? "niche.cardTitle" : "topicIntake.cardTitle"));
  heading.setAttribute("tabindex", "-1");
  heading.setAttribute("data-brief-focus", "true");
  briefStep.appendChild(discoveryNode("p", "brief-quote", t("topicIntake.youWroteText", { text: context.sourceText })));
  briefStep.appendChild(discoveryButton(t("topicIntake.editText"), "auth-link", () => {
    if (context.edited && !window.confirm(t("topicIntake.reparseConfirm"))) return;
    context.step = "input";
    renderBriefDialog();
    briefSourceText.focus();
  }));
  briefStep.appendChild(heading);
  briefNoteKeys(context).forEach((key) => briefStep.appendChild(discoveryNode("p", "notice brief-note", t(key))));
  const verdict = renderBriefVerdict(context);
  if (verdict) briefStep.appendChild(verdict);
  briefStep.appendChild(briefTextField(context, "label_ru", t("topicIntake.name"), FIELD_LIMITS.topicLabel));
  briefStep.appendChild(briefTextField(context, "label_en", t("topicIntake.nameEn"), FIELD_LIMITS.topicLabel));
  if (context.parsedBy === "manual") {
    briefStep.appendChild(briefTextField(context, "scope_ru", t("topicIntake.scope"), FIELD_LIMITS.briefScope));
  } else {
    const scope = discoveryNode("div", "brief-section");
    scope.append(discoveryNode("p", "label", t("topicIntake.scope")), discoveryNode("p", "brief-scope", localizedField(fields, "scope_ru", "scope_en") || "—"));
    briefStep.appendChild(scope);
  }
  briefStep.appendChild(briefAspectSection(context, "include", "topicIntake.include"));
  briefStep.appendChild(briefAspectSection(context, "exclude", "topicIntake.exclude"));
  briefStep.appendChild(briefLanguageSection(context));
  briefStep.appendChild(briefGeographySection(context));
  const assumptions = briefAssumptionSection(context);
  if (assumptions) briefStep.appendChild(assumptions);
  briefStep.appendChild(briefSourcesSection(context));
  briefStep.appendChild(briefAdvancedSection(context));
}

function briefTextField(context, key, label, maxLength) {
  const field = discoveryNode("div", "auth-field");
  const input = document.createElement("input");
  input.className = "auth-input";
  input.type = "text";
  input.id = `briefField-${key}`;
  input.maxLength = maxLength;
  input.value = String(context.fields[key] || "");
  input.addEventListener("input", () => {
    context.fields[key] = input.value;
    context.edited = true;
  });
  if (key === "label_ru") context.nameInput = input;
  const caption = discoveryNode("label", "", label);
  caption.setAttribute("for", input.id);
  field.append(caption, input);
  return field;
}

function briefChip(text, onRemove, suggested) {
  const chip = discoveryNode("span", "md-chip brief-chip");
  chip.appendChild(discoveryNode("span", "brief-chip__text", text));
  if (suggested) chip.appendChild(discoveryNode("span", "brief-chip__note", t("topicIntake.suggested")));
  if (onRemove) {
    const remove = discoveryButton("×", "brief-chip__remove", onRemove);
    remove.setAttribute("aria-label", t("topicIntake.removeAria", { term: text }));
    chip.appendChild(remove);
  }
  return chip;
}

function briefAddRow(context, id, labelKey, maxLength, onAdd, extra) {
  const row = discoveryNode("div", "brief-add");
  const input = document.createElement("input");
  input.className = "auth-input";
  input.type = "text";
  input.id = id;
  input.maxLength = maxLength;
  input.setAttribute("aria-label", t(labelKey));
  row.appendChild(input);
  if (extra) row.appendChild(extra);
  row.appendChild(discoveryButton(t("topicIntake.add"), "btn", () => {
    const value = input.value.trim();
    if (!value) return;
    onAdd(value);
    context.edited = true;
    renderBriefDialog();
  }));
  return row;
}

function briefAspectSection(context, kind, titleKey) {
  const section = discoveryNode("div", "brief-section");
  section.appendChild(discoveryNode("p", "label", t(titleKey)));
  const chips = discoveryNode("div", "brief-chips");
  const list = context.fields[kind];
  if (!list.length) chips.appendChild(discoveryNode("span", "brief-empty", t("topicIntake.nothing")));
  list.forEach((entry, index) => {
    chips.appendChild(briefChip(localizedField(entry, "text_ru", "text_en"), () => {
      list.splice(index, 1);
      context.edited = true;
      renderBriefDialog();
    }, entry.origin === "model"));
  });
  section.appendChild(chips);
  if (list.length < FIELD_LIMITS.briefAspects) {
    section.appendChild(briefAddRow(context, `briefAdd-${kind}`, `topicIntake.add.${kind}`, FIELD_LIMITS.briefAspect, (value) => {
      if (!list.some((entry) => briefTextKey(entry.text_ru) === briefTextKey(value))) {
        list.push({ text_ru: value, text_en: "", origin: "user", verbatim: "" });
      }
    }));
  }
  return section;
}

function briefLanguageSection(context) {
  const section = discoveryNode("div", "brief-section");
  section.appendChild(discoveryNode("p", "label", t("topicIntake.languages")));
  const chips = discoveryNode("div", "brief-chips");
  const allowed = context.fields.languages && Array.isArray(context.fields.languages.allowed) ? context.fields.languages.allowed : [];
  ["ru", "en"].forEach((code) => {
    const pressed = allowed.includes(code);
    const chip = discoveryButton(t(`topicIntake.language.${code}`), "md-chip md-chip--filter", () => {
      const next = pressed ? allowed.filter((item) => item !== code) : [...allowed, code];
      context.fields.languages = next.length ? { allowed: next, ru_share_percent: null, origin: "user", verbatim: "" } : null;
      context.edited = true;
      renderBriefDialog();
    });
    chip.setAttribute("aria-pressed", String(pressed));
    chips.appendChild(chip);
  });
  section.appendChild(chips);
  if (!allowed.length) {
    section.appendChild(discoveryNode("p", "md-field__support", t(context.level === "topic" ? "topicIntake.fromNiche" : "topicIntake.anyLanguage")));
  }
  return section;
}

function briefGeographySection(context) {
  const section = discoveryNode("div", "brief-section");
  section.appendChild(discoveryNode("p", "label", t("topicIntake.geo")));
  const chips = discoveryNode("div", "brief-chips");
  const places = Array.isArray(context.fields.geography) ? context.fields.geography : [];
  if (!places.length) chips.appendChild(discoveryNode("span", "brief-empty", t(context.level === "topic" ? "topicIntake.fromNiche" : "topicIntake.geoAny")));
  places.forEach((place, index) => {
    const name = localizedField(place, "name_ru", "name_en");
    chips.appendChild(briefChip(`${name} · ${t(`topicIntake.level.${place.level}`)}`, () => {
      places.splice(index, 1);
      context.fields.geography = places.length ? places : null;
      context.edited = true;
      renderBriefDialog();
    }, place.origin === "model"));
  });
  section.appendChild(chips);
  if (places.length < FIELD_LIMITS.briefPlaces) {
    const level = document.createElement("select");
    level.className = "auth-input brief-level";
    level.setAttribute("aria-label", t("topicIntake.levelAria"));
    BRIEF_GEO_LEVELS.forEach((code) => {
      const option = discoveryNode("option", "", t(`topicIntake.level.${code}`));
      option.value = code;
      option.selected = code === "region";
      level.appendChild(option);
    });
    section.appendChild(briefAddRow(context, "briefAdd-geography", "topicIntake.add.geography", FIELD_LIMITS.briefPlace, (value) => {
      places.push({ name_ru: value, name_en: "", level: level.value, origin: "user", verbatim: "" });
      context.fields.geography = places;
    }, level));
  }
  return section;
}

// The line of an assumption: «Предположили: {text}», unless the model already
// began its text with those words -- the prompt does not fix the form.
function briefAssumptionLine(assumption) {
  const text = String(localizedField(assumption, "text_ru", "text_en") || "").trim();
  const lead = t("topicIntake.assumed", { text: "" }).trim().replace(/[:\s]+$/, "").toLowerCase();
  return lead && text.toLowerCase().startsWith(lead) ? text : t("topicIntake.assumed", { text });
}

function briefAssumptionSection(context) {
  const assumptions = Array.isArray(context.fields.assumptions) ? context.fields.assumptions : [];
  if (!assumptions.length) return null;
  const section = discoveryNode("div", "brief-section");
  assumptions.forEach((assumption, index) => {
    section.appendChild(discoveryNode("p", "md-field__support", briefAssumptionLine(assumption)));
    const chips = discoveryNode("div", "brief-chips");
    (assumption.alternatives || []).forEach((option) => {
      const chosen = context.chosen[index] === option.id;
      const chip = discoveryButton(localizedField(option, "label_ru", "label_en"), "md-chip md-chip--filter", () => {
        if (chosen) return;
        context.fields = applyBriefOption(context.fields, option);
        context.chosen[index] = option.id;
        context.edited = true;
        renderBriefDialog();
      });
      chip.setAttribute("aria-pressed", String(chosen));
      chips.appendChild(chip);
    });
    section.appendChild(chips);
  });
  return section;
}

function briefSourcesSection(context) {
  const section = discoveryNode("div", "brief-section");
  section.appendChild(discoveryNode("p", "label", t("topicIntake.sources")));
  const list = Array.isArray(context.fields.source_examples) ? context.fields.source_examples : [];
  if (!list.length) section.appendChild(discoveryNode("p", "brief-empty", t("topicIntake.nothing")));
  list.forEach((example, index) => {
    const row = discoveryNode("div", "brief-source");
    row.appendChild(discoveryNode("span", "brief-source__name", example.name || ""));
    if (example.domain) row.appendChild(briefSourceLink(example.domain));
    const why = localizedField(example, "why_ru", "why_en");
    if (why) row.appendChild(discoveryNode("span", "brief-source__why", why));
    const remove = discoveryButton(t("topicIntake.sourceNotFit"), "auth-link", () => {
      list.splice(index, 1);
      context.edited = true;
      renderBriefDialog();
    });
    remove.setAttribute("aria-label", t("topicIntake.sourceNotFitAria", { name: example.name || example.domain || "" }));
    row.appendChild(remove);
    section.appendChild(row);
  });
  return section;
}

function briefAdvancedSection(context) {
  const details = discoveryNode("details", "md-expansion brief-advanced");
  const summary = discoveryNode("summary", "md-expansion__summary");
  summary.appendChild(discoveryNode("span", "md-expansion__title", t("topicIntake.advanced")));
  // The chevron is drawn by the stylesheet: the cabinet writes no markup.
  const chevron = discoveryNode("span", "md-expansion__chevron brief-chevron");
  chevron.setAttribute("aria-hidden", "true");
  summary.appendChild(chevron);
  details.appendChild(summary);
  const body = discoveryNode("div", "md-expansion__body");
  const keywords = discoveryNode("div", "auth-field");
  const input = document.createElement("input");
  input.className = "auth-input";
  input.type = "text";
  input.id = "briefField-keywords";
  input.maxLength = FIELD_LIMITS.topicKeyword * 30;
  input.value = (context.fields.keywords || []).join(", ");
  input.addEventListener("input", () => {
    context.fields.keywords = input.value.split(",").map((word) => word.trim()).filter(Boolean);
    context.edited = true;
  });
  const caption = discoveryNode("label", "", t("topicIntake.keywords"));
  caption.setAttribute("for", input.id);
  keywords.append(caption, input, discoveryNode("p", "md-field__support", t("topicIntake.keywordsAuto")));
  const freshness = discoveryNode("div", "auth-field");
  const select = document.createElement("select");
  select.className = "auth-input";
  select.id = "briefField-freshness";
  [null, ...BRIEF_FRESHNESS_HOURS].forEach((hours) => {
    const option = discoveryNode("option", "", hours === null ? t("topicIntake.windowDefault") : t("topicIntake.windowHours", { hours }));
    option.value = hours === null ? "" : String(hours);
    option.selected = (context.fields.freshness_hours || null) === hours;
    select.appendChild(option);
  });
  select.addEventListener("change", () => {
    context.fields.freshness_hours = select.value ? Number(select.value) : null;
    context.edited = true;
  });
  const freshnessCaption = discoveryNode("label", "", t("topicIntake.window"));
  freshnessCaption.setAttribute("for", select.id);
  freshness.append(freshnessCaption, select);
  body.append(keywords, freshness);
  details.appendChild(body);
  return details;
}

function newBriefSlug(label) {
  const taken = [
    ...((discoveryState && discoveryState.topics) || []).map((card) => card.topic_slug),
    ...planTopicsForDiscovery().map((topic) => topic.slug),
  ];
  return uniqueTopicSlug(slugifyTopic(label), null, taken);
}

async function saveBrief() {
  const context = briefContext;
  if (!context || context.busy || !context.fields) return;
  const label = String(context.fields.label_ru || "").trim();
  if (!label) {
    const input = context.nameInput;
    if (input) setFieldError(input, t("topicIntake.nameMissing"));
    return;
  }
  if (context.level === "topic" && !context.slug) context.slug = newBriefSlug(label);
  context.busy = true;
  context.stage = "save";
  context.error = "";
  renderBriefDialog();
  try {
    const data = await apiFetch("/api/moderation/discovery/briefs", {
      method: "POST",
      body: JSON.stringify({
        level: context.level,
        topic_slug: context.level === "topic" ? context.slug : null,
        source_text: context.sourceText,
        fields: cloneBriefFields(context.fields),
        parsed_by: context.parsedBy,
        origin: context.existing ? "edit" : "parse",
      }),
    });
    if (briefContext !== context) return;
    context.busy = false;
    const version = data.version || {};
    const pending = version.state === "pending_approval";
    closeBriefDialog(true);
    showToast(t(pending ? "topicIntake.submitted" : "topicIntake.saved", { label }), "success");
    await loadDiscovery();
  } catch (error) {
    if (briefContext !== context) return;
    context.busy = false;
    if (error.code === "topic_refused" && error.payload && error.payload.refusal) {
      showBriefRefusal(context, error.payload.refusal);
      noteDiscoveryPause(error.payload.input_paused_until);
    } else if (error.code === "topic_input_paused") {
      noteDiscoveryPause(error.payload && error.payload.paused_until);
      context.step = "paused";
    } else {
      context.error = briefFailure(error);
    }
    renderBriefDialog();
    focusBriefHeading();
  }
}

function renderBriefPause() {
  const box = discoveryNode("div", "brief-refusal");
  const line = discoveryNode("p", "brief-heading", t("topicIntake.paused"));
  line.setAttribute("tabindex", "-1");
  line.setAttribute("data-brief-focus", "true");
  box.appendChild(line);
  const until = discoveryPausedUntil();
  if (until) box.appendChild(discoveryNode("p", "", t("topicIntake.pausedUntil", { date: formatPlanStamp(until) })));
  briefStep.appendChild(box);
}

function renderBriefRefusal(context) {
  const refusal = context.refusal || {};
  const category = {
    label_ru: refusal.category_label_ru, label_en: refusal.category_label_en,
    reason_ru: refusal.reason_ru, reason_en: refusal.reason_en,
  };
  const box = discoveryNode("div", "brief-refusal");
  const heading = discoveryNode("h3", "brief-heading", t("topicIntake.refusedTitle"));
  heading.setAttribute("tabindex", "-1");
  heading.setAttribute("data-brief-focus", "true");
  box.appendChild(heading);
  box.appendChild(discoveryNode("p", "", t("topicIntake.refusedText", { category: briefCategoryLabel(category) })));
  const reason = briefCategoryReason(category);
  if (reason) box.appendChild(discoveryNode("p", "", reason));
  box.appendChild(discoveryNode("p", "md-field__support", t("topicIntake.refusalNumber", { id: refusal.decision_id || "" })));
  const dispute = context.dispute;
  if (dispute && dispute.sent) {
    box.appendChild(discoveryNode("p", "", t("topicIntake.appealSent", { date: dispute.sent })));
  } else if (dispute && dispute.open) {
    box.appendChild(discoveryNode("p", "", t("topicIntake.appealLede")));
    const field = discoveryNode("div", "auth-field");
    const input = document.createElement("textarea");
    input.id = "briefDisputeComment";
    input.rows = 3;
    input.maxLength = FIELD_LIMITS.disputeComment;
    input.value = dispute.comment || "";
    input.addEventListener("input", () => { dispute.comment = input.value; });
    const caption = discoveryNode("label", "", t("topicIntake.appealField"));
    caption.setAttribute("for", input.id);
    field.append(caption, input);
    box.appendChild(field);
  } else if (refusal.decision_id) {
    box.appendChild(discoveryNode("p", "md-field__support", t("topicIntake.disagree")));
    box.appendChild(discoveryButton(t("topicIntake.appeal"), "btn", () => {
      context.dispute = { open: true, comment: "" };
      renderBriefDialog();
      const comment = document.getElementById("briefDisputeComment");
      if (comment) comment.focus();
    }));
  }
  briefStep.appendChild(box);
}

async function sendBriefDispute() {
  const context = briefContext;
  if (!context || !context.refusal || !context.dispute || context.busy) return;
  context.busy = true;
  context.stage = "dispute";
  context.error = "";
  renderBriefDialog();
  try {
    const comment = String(context.dispute.comment || "").trim();
    const data = await apiFetch("/api/moderation/discovery/disputes", {
      method: "POST",
      body: JSON.stringify({ decision_id: context.refusal.decision_id, comment: comment || null }),
    });
    if (briefContext !== context) return;
    context.dispute = { sent: formatPlanStamp(data.dispute.created_at) };
  } catch (error) {
    if (briefContext !== context) return;
    context.error = briefFailure(error);
  }
  context.busy = false;
  renderBriefDialog();
  focusBriefHeading();
  void loadDiscovery();
}

// --- the administrator's review ---

function reviewSection(titleKey, lines) {
  const section = discoveryNode("div", "brief-section");
  section.appendChild(discoveryNode("p", "label", t(titleKey)));
  lines.filter(Boolean).forEach((line) => section.appendChild(discoveryNode("p", "brief-review-line", line)));
  return section;
}

function voteLines(decision) {
  const votes = decision && Array.isArray(decision.votes) ? decision.votes : [];
  return votes.map((vote) => t("adminTopics.vote", {
    voice: vote.voice,
    tier: vote.tier || vote.status,
    codes: (vote.codes || []).join(", ") || "—",
    rationale: vote.rationale_admin || vote.error || "—",
  }));
}

function dictionaryLines(decision) {
  const found = decision && Array.isArray(decision.dictionary) ? decision.dictionary : [];
  return found.map((entry) => t("adminTopics.dictionary", {
    code: entry.code, strength: entry.strength, terms: (entry.terms || []).join(", "),
  }));
}

function briefSummaryLines(brief) {
  const join = (list, key) => (Array.isArray(list) ? list : []).map((entry) => entry[key]).filter(Boolean).join(", ");
  return [
    t("adminTopics.scopeLine", { text: brief.scope_ru || "—" }),
    t("adminTopics.includeLine", { text: join(brief.include, "text_ru") || "—" }),
    t("adminTopics.excludeLine", { text: join(brief.exclude, "text_ru") || "—" }),
    t("adminTopics.languagesLine", {
      text: (brief.languages && (brief.languages.allowed || []).map((code) => t(`topicIntake.language.${code}`)).join(", ")) || "—",
    }),
    t("adminTopics.geographyLine", { text: join(brief.geography, "name_ru") || "—" }),
  ];
}

function changeLines(changes) {
  return (Array.isArray(changes) ? changes : []).map((change) => {
    if (Array.isArray(change.added) || Array.isArray(change.removed)) {
      return t("adminTopics.changeList", {
        field: t(`adminTopics.field.${change.field}`),
        added: (change.added || []).join(", ") || "—",
        removed: (change.removed || []).join(", ") || "—",
      });
    }
    return t("adminTopics.changeValue", {
      field: t(`adminTopics.field.${change.field}`),
      after: Array.isArray(change.after) ? change.after.join(", ") : String(change.after || "—"),
    });
  });
}

function openBriefReview(item) {
  if (!briefReviewDialog || !isAdmin) return;
  briefReviewContext = { item, busy: false, opener: document.activeElement, conditions: new Set() };
  briefReviewComment.value = "";
  clearFieldError(briefReviewComment);
  briefReviewStatus.textContent = "";
  renderBriefReview();
  if (!briefReviewDialog.open) briefReviewDialog.showModal();
  if (briefReviewTitle && typeof briefReviewTitle.focus === "function") briefReviewTitle.focus();
}

function renderBriefReview() {
  const context = briefReviewContext;
  if (!context) return;
  const item = context.item;
  const owner = (item.owner && (item.owner.display_name || item.owner.login)) || "";
  briefReviewBody.replaceChildren();
  briefReviewActions.replaceChildren();
  const close = discoveryButton(t("topicIntake.close"), "btn", () => closeBriefReview());
  if (item.kind === "brief") {
    const version = item.version;
    const brief = version.brief || {};
    const decision = version.decision || {};
    const category = version.policy && version.policy.category;
    briefReviewTitle.textContent = t("adminTopics.dialogTitle", { login: owner });
    briefReviewBody.appendChild(discoveryNode("p", "md-field__support", t("adminTopics.sentAt", {
      date: formatPlanStamp(version.created_at), n: version.version,
    })));
    briefReviewBody.appendChild(reviewSection("adminTopics.text", [brief.source_text || ""]));
    // Sent back by the gates of its plan (`07` §1.2): which gates and when -- the queries are the search journal's.
    const hold = version.hold || null;
    const held = hold
      ? [t("adminTopics.whyHeld"), t("adminTopics.heldGates", {
        gates: (hold.gates || []).join(", ") || "—", date: formatPlanStamp(hold.held_at),
      })]
      : [];
    briefReviewBody.appendChild(reviewSection("adminTopics.why", [
      ...held,
      category ? `${briefCategoryLabel(category)}: ${briefCategoryReason(category)}` : hold ? "" : t("adminTopics.whyReview"),
      decision.comment || "",
      ...voteLines(decision),
      ...dictionaryLines(decision),
    ]));
    briefReviewBody.appendChild(reviewSection("adminTopics.understood", briefSummaryLines(brief)));
    if (item.in_force) {
      briefReviewBody.appendChild(reviewSection("adminTopics.diffTitle", [
        t("adminTopics.diff", { n: item.in_force.version }), ...changeLines(item.changes),
      ]));
    }
    if (!version.verdict_current) briefReviewBody.appendChild(discoveryNode("p", "notice", t("adminTopics.stale")));
    const conditions = discoveryNode("fieldset", "brief-section");
    conditions.appendChild(discoveryNode("legend", "label", t("adminTopics.conditions")));
    const chosen = context.conditions;
    if (!context.conditionsReady) {
      ((version.policy && version.policy.conditions) || []).forEach((code) => chosen.add(code));
      context.conditionsReady = true;
    }
    ((discoveryQueue && discoveryQueue.conditions) || []).forEach((condition) => {
      const row = discoveryNode("div", "brief-radio");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.id = `briefCondition-${condition.code}`;
      box.checked = chosen.has(condition.code);
      box.addEventListener("change", () => { if (box.checked) chosen.add(condition.code); else chosen.delete(condition.code); });
      const caption = discoveryNode("label", "", localizedField(condition, "label_ru", "label_en"));
      caption.setAttribute("for", box.id);
      row.append(box, caption);
      conditions.appendChild(row);
    });
    briefReviewBody.appendChild(conditions);
    briefReviewCommentSupport.textContent = t("adminTopics.commentSupport");
    const decide = (decision) => () => decideBrief(decision);
    const approve = discoveryButton(t("adminTopics.approve"), "btn approve", decide("approve"));
    approve.disabled = !version.verdict_current;
    briefReviewActions.append(
      close,
      discoveryButton(t("adminTopics.reject"), "btn reject", decide("reject")),
      discoveryButton(t("adminTopics.requestChanges"), "btn", decide("needs_changes")),
      approve,
    );
  } else {
    const dispute = item.dispute;
    const refusal = dispute.refusal || {};
    briefReviewTitle.textContent = t("adminTopics.disputeTitle", { login: owner });
    briefReviewBody.appendChild(discoveryNode("p", "md-field__support", t("adminTopics.disputeSent", {
      id: dispute.refusal_id, date: formatPlanStamp(dispute.created_at),
    })));
    briefReviewBody.appendChild(reviewSection("adminTopics.text", [refusal.input_text || t("adminTopics.textPurged")]));
    briefReviewBody.appendChild(reviewSection("adminTopics.whyRefused", [
      dispute.category ? `${briefCategoryLabel(dispute.category)}: ${briefCategoryReason(dispute.category)}` : "",
      refusal.comment || "",
      ...voteLines(refusal),
      ...dictionaryLines(refusal),
    ]));
    if (dispute.comment) briefReviewBody.appendChild(reviewSection("adminTopics.moderatorComment", [dispute.comment]));
    if (!dispute.overturn_allowed) briefReviewBody.appendChild(discoveryNode("p", "md-field__support", t("adminTopics.finalNote")));
    briefReviewCommentSupport.textContent = t("adminTopics.answerSupport");
    briefReviewActions.appendChild(close);
    if (dispute.overturn_allowed) {
      briefReviewActions.appendChild(discoveryButton(t("adminTopics.overturn"), "btn", () => decideDispute("overturn")));
    }
    briefReviewActions.appendChild(discoveryButton(t("adminTopics.refusalStands"), "btn approve", () => decideDispute("uphold")));
  }
}

function closeBriefReview() {
  const context = briefReviewContext;
  briefReviewContext = null;
  if (briefReviewDialog && briefReviewDialog.open) briefReviewDialog.close();
  if (context && context.opener && typeof context.opener.focus === "function") context.opener.focus();
}

async function submitBriefReview(path, payload, doneKey) {
  const context = briefReviewContext;
  if (!context || context.busy) return;
  context.busy = true;
  briefReviewStatus.textContent = t("adminTopics.saving");
  briefReviewStatus.classList.remove("is-error");
  try {
    await apiFetch(path, { method: "POST", body: JSON.stringify(payload) });
    if (briefReviewContext !== context) return;
    closeBriefReview();
    showToast(t(doneKey), "success");
    await loadDiscovery();
  } catch (error) {
    if (briefReviewContext !== context) return;
    context.busy = false;
    briefReviewStatus.textContent = error.message;
    briefReviewStatus.classList.add("is-error");
  }
}

function decideBrief(decision) {
  const context = briefReviewContext;
  if (!context || context.item.kind !== "brief") return;
  const comment = briefReviewComment.value.trim();
  if (decision !== "approve" && !comment) {
    setFieldError(briefReviewComment, t("error.comment_required"));
    return;
  }
  const version = context.item.version;
  const owner = context.item.owner ? context.item.owner.account_id : "";
  const path = `/api/admin/discovery/briefs/${encodeURIComponent(owner)}/${encodeURIComponent(version.topic_slug)}/${encodeURIComponent(version.version)}/decision`;
  const payload = { decision, comment: comment || null };
  if (decision === "approve") payload.conditions = Array.from(context.conditions);
  const done = { approve: "adminTopics.approved", reject: "adminTopics.rejected", needs_changes: "adminTopics.changesRequested" };
  void submitBriefReview(path, payload, done[decision]);
}

function decideDispute(decision) {
  const context = briefReviewContext;
  if (!context || context.item.kind !== "dispute") return;
  const comment = briefReviewComment.value.trim();
  const path = `/api/admin/discovery/disputes/${encodeURIComponent(context.item.dispute.dispute_id)}/decision`;
  void submitBriefReview(path, { decision, comment: comment || null }, decision === "uphold" ? "adminTopics.upheld" : "adminTopics.overturned");
}

// --- the window of a topic's catalogue of sources (step DS-2.10) ---
//
// `docs/discovery/12-topic-intake-ux.md` (Б12, Б13, FB-04, FB-07); change
// `discovery-retrieval-v1`. `GET /api/moderation/discovery/catalog/{slug}`
// (step DS-2.8, `app/discovery/catalog.py`) answers how the build stands, the
// sources with why each is there and its feed, the sites excluded from the
// topic or from the whole niche, the limits of R-D21 and the rebuild with its
// price; every action answers with the whole catalogue again, and the window
// is drawn from that. A name, a «why», an address come from the open web or a
// model: text, and a link only for an `http`/`https` address. While the
// catalogue is being built the window asks again every half minute -- the
// interval of the `discovery` job -- and stops once it is closed. The two
// address fields stand in the markup, not drawn: a refusal goes under its
// field (`setFieldError`), and a redraw keeps what was typed.

const CATALOG_REFRESH_MS = 30000;
// The machine of a source (`app/discovery/catalog.py`): in the catalogue, on
// its way in, out of it.
const CATALOG_MEMBER_STATES = ["active", "no_feed", "failing"];
const CATALOG_PENDING_STATES = ["candidate", "probing"];
const CATALOG_OUT_STATES = ["refused", "unreachable", "rejected", "superseded"];
const CATALOG_STATES = [...CATALOG_MEMBER_STATES, ...CATALOG_PENDING_STATES, ...CATALOG_OUT_STATES];
// The chip of a row says a state, never red (guide §2.4): a feed in order is
// green, trouble is the warning tone, a check under way the primary one.
const CATALOG_STATE_TONES = {
  active: "is-published",
  failing: "is-warning",
  unreachable: "is-warning",
  candidate: "is-scheduled",
  probing: "is-scheduled",
};
// Why a source is out, by the codes of the fetcher and of the catalogue.
const CATALOG_POLICY_ERRORS = new Set(["not_web", "not_a_domain", "excluded_address"]);
const CATALOG_ADDRESS_ERRORS = new Set([
  "loopback", "private", "link_local", "unspecified", "multicast", "reserved",
  "scheme_not_allowed", "bad_url", "credentials_in_url", "port_not_allowed",
]);
// Why the search of a build waits (`BuildRecord.note`), in the window's words;
// any other code is `other`. The payer's limits are told apart -- the
// platform's day in test mode, the desk's month in live -- and a missing dollar
// rate is no spent limit: «временно недоступно» (G-S2, decision 7). `budget`,
// written before the notes told them apart, reads by the desk's mode.
const CATALOG_WAIT_NOTES = {
  budget: "budget",
  platform_limit: "platform_limit",
  month_limit: "month_limit",
  fx_missing: "fx_missing",
  search_limit: "search_limit",
  build_limit: "build_limit",
  not_configured: "not_configured",
  registers_stale: "registers_stale",
  // No rate of the search or the model, or no dollar rate: the price is not known.
  price_unknown: "price_unknown",
  topic_not_allowed: "topic",
  stale_brief_version: "topic",
  // The gates of the plan sent the topic to the administrator: no retry before their decision.
  held_for_review: "held",
  discovery_off: "off",
};
const CATALOG_REBUILD_REASONS = [
  "brief_unchanged", "build_in_progress", "first_build_pending", "limit_reached", "price_unknown",
  "topic_not_allowed", "discovery_off",
];
// A refused address is said under its field.
const CATALOG_ADDRESS_CODES = new Set(["catalog_address_invalid", "source_excluded", "catalog_site_excluded"]);
// Refusals that say the catalogue moved on -- a limit spent, a price changed, a
// row gone: the line says so, and the catalogue is read again.
const CATALOG_STALE_CODES = new Set([
  "catalog_full", "catalog_price_changed", "catalog_rebuild_unavailable", "search_limit_reached", "not_found",
  "discovery_off",
]);

let catalogContext = null;

const catalogDialog = document.getElementById("catalogDialog");
const catalogForm = document.getElementById("catalogForm");
const catalogDialogTitle = document.getElementById("catalogDialogTitle");
const catalogProgress = document.getElementById("catalogProgress");
const catalogProgressLabel = document.getElementById("catalogProgressLabel");
const catalogSummary = document.getElementById("catalogSummary");
const catalogBody = document.getElementById("catalogBody");
const catalogSourcesTitle = document.getElementById("catalogSourcesTitle");
const catalogSourcesState = document.getElementById("catalogSourcesState");
const catalogSources = document.getElementById("catalogSources");
const catalogAddInput = document.getElementById("catalogAddInput");
const catalogAddBtn = document.getElementById("catalogAddBtn");
const catalogAddSupport = document.getElementById("catalogAddSupport");
const catalogOutPanel = document.getElementById("catalogOutPanel");
const catalogOutState = document.getElementById("catalogOutState");
const catalogOut = document.getElementById("catalogOut");
const catalogExcludedPanel = document.getElementById("catalogExcludedPanel");
const catalogExcludedState = document.getElementById("catalogExcludedState");
const catalogExcluded = document.getElementById("catalogExcluded");
const catalogExcludeInput = document.getElementById("catalogExcludeInput");
const catalogExcludeScope = document.getElementById("catalogExcludeScope");
const catalogExcludeTopic = document.getElementById("catalogExcludeTopic");
const catalogExcludeNiche = document.getElementById("catalogExcludeNiche");
const catalogExcludeBtn = document.getElementById("catalogExcludeBtn");
const catalogRebuildText = document.getElementById("catalogRebuildText");
const catalogRebuildBtn = document.getElementById("catalogRebuildBtn");
const catalogStatus = document.getElementById("catalogStatus");

function catalogPath(slug) {
  return `/api/moderation/discovery/catalog/${encodeURIComponent(slug)}`;
}

// «Источники» on the card of a niche or a topic the owner has described.
function catalogButton(slug, labels) {
  return discoveryButton(t("sourceCatalog.open"), "btn", () => openCatalogDialog({ slug, labels }));
}

// The names of a described topic, for the title of its window.
function catalogLabels(card, fallback) {
  const brief = (card && card.newest && card.newest.brief) || {};
  return { label_ru: String(brief.label_ru || fallback || ""), label_en: String(brief.label_en || "") };
}

// --- pure helpers of the catalogue ---

// "https://example.ru/auto/" reads "example.ru/auto/"; a site's root, its domain alone.
function catalogAddressText(url) {
  const bare = String(url || "").trim().replace(/^https?:\/\//i, "");
  return bare.indexOf("/") === bare.length - 1 ? bare.slice(0, -1) : bare;
}

function catalogSourceName(source) {
  const title = String((source && source.title) || "").trim();
  return title || catalogAddressText(source && source.url) || String((source && source.host) || "");
}

function catalogCounts(catalog) {
  const sources = (catalog && catalog.sources) || [];
  const count = (states) => sources.filter((source) => states.includes(source.state)).length;
  return {
    members: count(CATALOG_MEMBER_STATES),
    feeds: count(["active"]),
    noFeed: count(["no_feed"]),
    failing: count(["failing"]),
    pending: count(CATALOG_PENDING_STATES),
  };
}

// A source on its way in that was never checked: the window reads the catalogue
// again until it is, whatever the state of the catalogue (G-S2 P-6).
function catalogUnchecked(catalog) {
  return ((catalog && catalog.sources) || []).some((source) => CATALOG_PENDING_STATES.includes(source.state) && !source.checked_at);
}

// A price the service writes in roubles to the kopeck ("4.56"), as the reader's language writes a sum.
function catalogRub(value) {
  const amount = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(amount)) return String(value || "");
  try {
    return new Intl.NumberFormat(dateLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount);
  } catch (_) {
    return amount.toFixed(2);
  }
}

function catalogFree(rebuild) {
  return Boolean(rebuild) && rebuild.price_rub !== null && rebuild.price_rub !== undefined && Number(rebuild.price_rub) === 0;
}

// A price above nothing: the window says it with its parts and its payer.
function catalogPaid(price) {
  return price !== null && price !== undefined && price !== "" && Number(price) > 0;
}

// Why a source is in the catalogue: where it came from (`why.code`), its tier
// and the words of the brief's example -- the factors, never a score (`12` U2 (г)).
function catalogWhyText(source) {
  const why = (source && source.why) || {};
  const code = why.code || (source && source.origin);
  const parts = [];
  if (code === "search") {
    const queries = Number(why.queries) || 0;
    const documents = Number(why.documents) || 0;
    parts.push(queries ? t("sourceCatalog.whySearch", { queries, documents }) : t("sourceCatalog.whySearchPlain"));
  } else if (code === "brief") {
    parts.push(t("sourceCatalog.whyBrief"));
  } else if (code === "model") {
    parts.push(t("sourceCatalog.whyModel"));
  } else if (code === "owner") {
    parts.push(t("sourceCatalog.whyOwner"));
  }
  if (source && source.tier === 1) parts.push(t("sourceCatalog.tier1"));
  else if (source && source.tier === 2) parts.push(t("sourceCatalog.tier2"));
  const words = localizedField(why, "ru", "en");
  if (words) parts.push(words);
  return parts.length ? t("sourceCatalog.why", { text: parts.join(" · ") }) : "";
}

// The line of a source in the catalogue or on its way in: its feed and the last entry.
function catalogFeedText(source) {
  const feed = source.feed || null;
  if (source.state === "probing") {
    // A guess of its feed that did not answer is tried again later: the row says when.
    if (source.error && source.next_check_at) return t("sourceCatalog.feedRetry", { date: formatPlanStamp(source.next_check_at) });
    return t("sourceCatalog.feedProbing");
  }
  if (source.state === "candidate") {
    if (source.error === "feed_silent" || source.error === "feed_broken") return t("sourceCatalog.feedRediscover");
    if (source.error && source.next_check_at) return t("sourceCatalog.feedRetry", { date: formatPlanStamp(source.next_check_at) });
    return t("sourceCatalog.feedCandidate");
  }
  if (source.state === "no_feed") return t("sourceCatalog.feedNone");
  if (!feed) return "";
  if (source.state === "active") {
    const key = feed.kind === "sitemap" ? "sourceCatalog.feedOkSitemap" : "sourceCatalog.feedOk";
    return t(key, { date: formatPlanStamp(feed.last_entry_at) || "—" });
  }
  if (source.state === "failing") {
    if (feed.status === "broken") return t("sourceCatalog.feedBroken");
    return feed.last_entry_at
      ? t("sourceCatalog.feedSilent", { date: formatPlanStamp(feed.last_entry_at) })
      : t("sourceCatalog.feedSilentNoDate");
  }
  return "";
}

// Why a source is out of the catalogue, in the reader's words.
function catalogOutText(source) {
  if (source.state === "rejected") return t("sourceCatalog.outRejected");
  if (source.state === "superseded") return t("sourceCatalog.outSuperseded");
  if (source.state === "unreachable") return t("sourceCatalog.outUnreachable");
  if (source.refusal === "publisher") return t("sourceCatalog.outPublisher");
  const error = String(source.error || "");
  if (error === "site_excluded") return t("sourceCatalog.outSiteExcluded");
  if (error === "not_official") return t("sourceCatalog.outNotOfficial");
  if (error === "robots_disallowed") return t("sourceCatalog.outRobots");
  if (CATALOG_POLICY_ERRORS.has(error)) return t("sourceCatalog.outPolicy");
  if (CATALOG_ADDRESS_ERRORS.has(error)) return t("sourceCatalog.outAddress");
  return t("sourceCatalog.outOther");
}

function catalogWaitText(note, limits, mode) {
  let key = CATALOG_WAIT_NOTES[note] || "other";
  if (key === "budget") key = mode === "live" ? "month_limit" : "platform_limit";
  const builds = (limits && limits.rebuilds) || {};
  return t(`sourceCatalog.wait.${key}`, { limit: builds.limit });
}

// How the catalogue stands, line by line: `[text, notice]` -- a notice is a
// condition or a wait, said in the support tone, never red.
function catalogSummaryLines(context) {
  const catalog = context.catalog;
  const build = catalog.build || null;
  const limits = catalog.limits || {};
  const counts = catalogCounts(catalog);
  const lines = [];
  // Until `live` the issues are made as before: the catalogue and its exclusions
  // act on the selection shown for comparison, never on an issue (G-S2 P-5).
  if (context.mode === "shadow") lines.push([t("sourceCatalog.testMode"), true]);
  if (catalog.state === "none") {
    lines.push([t(catalog.allowed ? "sourceCatalog.noneOff" : "sourceCatalog.noneNotAllowed"), true]);
  } else {
    if (catalog.held) lines.push([t("sourceCatalog.held"), true]);
    else if (!catalog.allowed) lines.push([t("sourceCatalog.notAllowed"), true]);
    if (catalog.state === "awaiting") {
      // The owner pays, and sees the price before the search goes (R-D48): the
      // price and the button are at the bottom, in the rebuild's section.
      lines.push([t("sourceCatalog.awaiting"), true]);
      if (counts.pending) {
        lines.push([t("sourceCatalog.stageChecking", { pending: counts.pending, total: counts.pending + counts.members }), false]);
      }
    } else if (catalog.state === "building" || catalog.state === "waiting") {
      if (!build) lines.push([t("sourceCatalog.stageStarting"), false]);
      else if (build.search === "due" && build.note) lines.push([catalogWaitText(build.note, limits, context.mode), true]);
      else if (build.search === "due") lines.push([t("sourceCatalog.stageSearchDue"), false]);
      else if (build.search === "sending") lines.push([t("sourceCatalog.stageSearchSending"), false]);
      else if (build.search === "sent") {
        lines.push([t("sourceCatalog.stageSearchSent", { date: formatPlanStamp(build.searched_at) }), false]);
      }
      // The most the build may spend: the price its owner confirmed, or the one in force when it started.
      if (build && ["due", "sending", "sent"].includes(build.search) && catalogPaid(build.price_rub)) {
        lines.push([t("sourceCatalog.buildPrice", { price: catalogRub(build.price_rub) }), false]);
      }
      // The sources a build brought, on their first check; a retry is its row's.
      if (counts.pending && catalog.state === "building") {
        lines.push([t("sourceCatalog.stageChecking", { pending: counts.pending, total: counts.pending + counts.members }), false]);
      }
    } else {
      lines.push([
        build && build.done_at ? t("sourceCatalog.ready", { date: formatPlanStamp(build.done_at) }) : t("sourceCatalog.readyNoDate"),
        false,
      ]);
    }
    if (counts.members) {
      lines.push([t("sourceCatalog.counts", {
        members: counts.members, feeds: counts.feeds, noFeed: counts.noFeed, failing: counts.failing,
      }), false]);
    }
    if (build && build.search === "done" && build.found !== null && build.found !== undefined) {
      lines.push([t("sourceCatalog.found", { found: build.found }), false]);
    }
    const places = limits.sources || {};
    lines.push([t("sourceCatalog.capacity", { counted: places.counted, limit: places.limit }), false]);
  }
  if (catalog.official_only) lines.push([t("sourceCatalog.officialOnly"), true]);
  if (!context.niche && discoveryState && discoveryState.niche) lines.push([t("sourceCatalog.nicheShared"), false]);
  return lines;
}

// Whether «Добавить свой» and «Вернуть в каталог» can go: a place in the 40 and an addition of the day.
function catalogCanAdd(catalog) {
  const limits = (catalog && catalog.limits) || {};
  const places = limits.sources || {};
  const additions = limits.additions || {};
  return !(Number(places.counted) >= Number(places.limit) || Number(additions.used) >= Number(additions.limit));
}

function catalogFailure(error) {
  if (error && error.code === "not_found") return t("sourceCatalog.notFound");
  if (error && error.code === "discovery_off") return t("sourceCatalog.off");
  return (error && error.message) || String(error);
}

// --- nodes of the catalogue ---

// An address of the open web: a link in a new tab only when it is `http`/`https`.
function catalogLink(url) {
  const text = catalogAddressText(url);
  const href = safeExternalHref(url);
  if (!href) return discoveryNode("span", "catalog-link", text);
  const link = discoveryNode("a", "catalog-link", text);
  link.setAttribute("href", href);
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  link.appendChild(discoveryNode("span", "catalog-new-tab", ` ${t("sourceCatalog.newTab")}`));
  return link;
}

// A source the owner excluded or whose publisher refused is no failed check:
// its own chip, its own line (G-S2, decision 6).
const CATALOG_REFUSAL_CHIPS = { owner: "sourceCatalog.chip.ownerExcluded", publisher: "sourceCatalog.chip.publisherRefused" };

function catalogChip(source) {
  const tone = CATALOG_STATE_TONES[source.state] || "";
  const key = CATALOG_REFUSAL_CHIPS[source.refusal] || `sourceCatalog.state.${source.state}`;
  return discoveryNode("span", `md-chip md-chip--assist${tone ? ` ${tone}` : ""}`, t(key));
}

// A text button of a row, named with its item for a screen reader; its key
// brings the focus back to it after a redraw.
function catalogRowAction(context, key, label, title, onClick) {
  const button = discoveryActionFor(discoveryButton(label, "auth-link", onClick), title);
  button.setAttribute("data-catalog-key", key);
  context.focusNodes.set(key, button);
  return button;
}

function catalogSourceRow(context, source, inCatalog) {
  const name = catalogSourceName(source);
  const row = discoveryNode("div", "discovery-item catalog-item");
  const head = discoveryNode("div", "discovery-item__head");
  head.appendChild(discoveryNode("p", "discovery-item__title", name));
  if (CATALOG_STATES.includes(source.state)) head.appendChild(catalogChip(source));
  row.appendChild(head);
  const address = discoveryNode("p", "discovery-item__meta");
  address.appendChild(catalogLink(source.url));
  if (source.language) address.appendChild(discoveryNode("span", "", ` · ${String(source.language).toUpperCase()}`));
  row.appendChild(address);
  const why = catalogWhyText(source);
  if (why) row.appendChild(discoveryNode("p", "discovery-item__meta", why));
  const detail = inCatalog ? catalogFeedText(source) : catalogOutText(source);
  if (detail) row.appendChild(discoveryNode("p", "discovery-item__meta", detail));
  const feed = source.feed || null;
  if (inCatalog && feed && feed.url && (source.state === "active" || source.state === "failing")) {
    const line = discoveryNode("p", "discovery-item__meta");
    line.appendChild(catalogLink(feed.url));
    row.appendChild(line);
  }
  const actions = discoveryNode("div", "discovery-item__actions");
  if (inCatalog) {
    actions.appendChild(catalogRowAction(context, `reject:${source.id}`, t("sourceCatalog.reject"), name, () => rejectCatalogSource(source)));
    actions.appendChild(catalogRowAction(context, `exclude:${source.id}`, t("sourceCatalog.excludeSite"), name, () => prefillCatalogExclusion(source)));
  } else if (source.state === "rejected" || source.state === "superseded") {
    const back = catalogRowAction(context, `return:${source.id}`, t("sourceCatalog.returnSource"), name, () => returnCatalogSource(source));
    back.disabled = !catalogCanAdd(context.catalog);
    actions.appendChild(back);
  }
  if (actions.children.length) row.appendChild(actions);
  return row;
}

function catalogExcludedRow(context, entry) {
  const host = String(entry.host || "") || catalogAddressText(entry.url);
  const row = discoveryNode("div", "discovery-item catalog-item");
  const head = discoveryNode("div", "discovery-item__head");
  head.appendChild(discoveryNode("p", "discovery-item__title", host));
  head.appendChild(discoveryNode("span", "md-chip md-chip--assist", t(entry.scope === "niche" ? "sourceCatalog.scope.niche" : "sourceCatalog.scope.topic")));
  row.appendChild(head);
  if (entry.added_at) row.appendChild(discoveryNode("p", "discovery-item__meta", t("sourceCatalog.excludedAt", { date: formatPlanStamp(entry.added_at) })));
  const actions = discoveryNode("div", "discovery-item__actions");
  actions.appendChild(catalogRowAction(context, `restore:${entry.id}`, t("sourceCatalog.restoreSite"), host, () => restoreCatalogSite(entry)));
  row.appendChild(actions);
  return row;
}

// --- the window ---

function openCatalogDialog(options) {
  if (!catalogDialog || ownerScopeIsAll() || !options || !options.slug) return;
  const previous = catalogContext;
  if (previous && previous.timer) window.clearTimeout(previous.timer);
  catalogContext = {
    slug: options.slug,
    niche: options.slug === DISCOVERY_NICHE_SLUG,
    labels: options.labels || {},
    catalog: null,
    mode: "",
    loading: true,
    loadError: "",
    busy: false,
    status: "",
    statusTone: "",
    refreshFailed: false,
    ticket: 0,
    timer: 0,
    focusNodes: new Map(),
    opener: previous ? previous.opener : document.activeElement,
  };
  catalogAddInput.value = "";
  catalogExcludeInput.value = "";
  clearFieldError(catalogAddInput);
  clearFieldError(catalogExcludeInput);
  catalogExcludeTopic.checked = true;
  catalogExcludeNiche.checked = false;
  renderCatalogDialog();
  if (!catalogDialog.open) catalogDialog.showModal();
  if (catalogDialogTitle && typeof catalogDialogTitle.focus === "function") catalogDialogTitle.focus();
  void loadCatalog(catalogContext);
}

function closeCatalogDialog() {
  const context = catalogContext;
  catalogContext = null;
  if (context && context.timer) window.clearTimeout(context.timer);
  if (catalogDialog && catalogDialog.open) catalogDialog.close();
  if (context && context.opener && typeof context.opener.focus === "function") context.opener.focus();
}

// Read the catalogue -- on opening, after an action the service refused as out
// of date, and every half minute while it is being built. An answer that an
// action or a later read has overtaken is dropped (`ticket`).
async function loadCatalog(context, { quiet = false } = {}) {
  context.ticket += 1;
  const ticket = context.ticket;
  try {
    const data = await apiFetch(catalogPath(context.slug));
    if (catalogContext !== context || context.ticket !== ticket) return;
    const next = (data && data.catalog) || null;
    const mode = (data && data.mode) || "";
    const changed = context.loading || JSON.stringify(next) !== JSON.stringify(context.catalog) || mode !== context.mode;
    context.catalog = next;
    context.mode = mode;
    context.loading = false;
    context.loadError = "";
    const recovered = context.refreshFailed;
    if (recovered) {
      context.status = "";
      context.statusTone = "";
      context.refreshFailed = false;
    }
    if (!quiet || changed || recovered) renderCatalogDialog();
  } catch (error) {
    if (catalogContext !== context || context.ticket !== ticket) return;
    context.loading = false;
    if (context.catalog) {
      context.status = t("sourceCatalog.refreshFailed", { detail: catalogFailure(error) });
      context.statusTone = "error";
      context.refreshFailed = true;
    } else {
      context.loadError = error && error.code === "not_found"
        ? t("sourceCatalog.notFound")
        : t("sourceCatalog.loadFailed", { detail: catalogFailure(error) });
    }
    renderCatalogDialog();
  }
  scheduleCatalogRefresh(context);
}

function scheduleCatalogRefresh(context) {
  if (!context) return;
  if (context.timer) {
    window.clearTimeout(context.timer);
    context.timer = 0;
  }
  if (catalogContext !== context || !context.catalog) return;
  // A build under way, or a new source waiting for its first check: read again
  // in half a minute. A build that waits for money, a limit or a decision is
  // no build -- the window is not refreshed for hours (G-S2 P-6). A read that
  // failed is tried again in half a minute whatever the catalogue, as its line
  // promises (G-S2 P-10).
  if (context.catalog.state !== "building" && !catalogUnchecked(context.catalog) && !context.refreshFailed) return;
  context.timer = window.setTimeout(() => {
    context.timer = 0;
    if (catalogContext !== context) return;
    if (context.busy) {
      scheduleCatalogRefresh(context);
      return;
    }
    void loadCatalog(context, { quiet: true });
  }, CATALOG_REFRESH_MS);
}

function retryCatalog() {
  const context = catalogContext;
  if (!context || context.busy) return;
  context.loading = true;
  context.loadError = "";
  renderCatalogDialog();
  // The button that was pressed is gone with the line it stood in.
  if (catalogDialogTitle && typeof catalogDialogTitle.focus === "function") catalogDialogTitle.focus();
  void loadCatalog(context);
}

function catalogFocusKey() {
  const active = document.activeElement;
  return active && typeof active.getAttribute === "function" ? active.getAttribute("data-catalog-key") : null;
}

// A redraw replaces the rows: the focus that was on an action of a row goes
// back to the same action, or -- when the row has left its list -- to the
// heading of the sources, never to the page under the window.
function renderCatalogDialog(focusKey) {
  const context = catalogContext;
  if (!context || !catalogDialog) return;
  const key = focusKey === undefined ? catalogFocusKey() : focusKey;
  context.focusNodes = new Map();
  catalogDialogTitle.textContent = context.niche
    ? t("sourceCatalog.titleNiche")
    : t("sourceCatalog.titleTopic", { label: localizedField(context.labels, "label_ru", "label_en") || context.slug });
  const catalog = context.catalog;
  const building = Boolean(catalog && catalog.state === "building");
  if (catalogForm) catalogForm.setAttribute("aria-busy", String(Boolean(context.loading || context.busy)));
  catalogProgress.classList.toggle("hidden", !(context.loading || building));
  catalogProgressLabel.textContent = context.loading ? t("sourceCatalog.loading") : building ? t("sourceCatalog.building") : "";
  renderCatalogSummary(context);
  catalogBody.classList.toggle("hidden", !catalog);
  if (catalog) {
    renderCatalogSources(context);
    renderCatalogAdd(context);
    renderCatalogOut(context);
    renderCatalogExcluded(context);
    renderCatalogRebuild(context);
  }
  renderCatalogStatus(context);
  if (key) {
    const target = context.focusNodes.get(key) || catalogSourcesTitle;
    if (target && typeof target.focus === "function") target.focus();
  }
}

function renderCatalogStatus(context) {
  catalogStatus.textContent = context.status || "";
  catalogStatus.classList.toggle("is-error", context.statusTone === "error");
  if (catalogForm) catalogForm.setAttribute("aria-busy", String(Boolean(context.loading || context.busy)));
}

function renderCatalogSummary(context) {
  catalogSummary.replaceChildren();
  if (context.loadError) {
    catalogSummary.appendChild(discoveryNode("p", "catalog-error", context.loadError));
    catalogSummary.appendChild(discoveryButton(t("sourceCatalog.retry"), "btn", () => retryCatalog()));
    return;
  }
  if (!context.catalog) return;
  catalogSummaryLines(context).forEach(([text, notice]) => {
    catalogSummary.appendChild(discoveryNode("p", notice ? "notice catalog-note" : "catalog-line", text));
  });
}

function renderCatalogSources(context) {
  catalogSources.replaceChildren();
  const sources = context.catalog.sources || [];
  const members = sources.filter((source) => CATALOG_MEMBER_STATES.includes(source.state));
  const pending = sources.filter((source) => CATALOG_PENDING_STATES.includes(source.state));
  catalogSourcesState.textContent = t("sourceCatalog.sourcesState", { members: members.length, pending: pending.length });
  if (!members.length && !pending.length) {
    const key = ["building", "waiting"].includes(context.catalog.state) ? "sourceCatalog.emptyBuilding" : "sourceCatalog.emptySources";
    catalogSources.appendChild(discoveryNode("p", "topics-empty", t(key)));
    return;
  }
  [[members, "sourceCatalog.groupMembers"], [pending, "sourceCatalog.groupPending"]].forEach(([list, key]) => {
    if (!list.length) return;
    catalogSources.appendChild(discoveryNode("p", "catalog-group-title", t(key, { count: list.length })));
    list.forEach((source) => catalogSources.appendChild(catalogSourceRow(context, source, true)));
  });
}

function renderCatalogAdd(context) {
  const limits = context.catalog.limits || {};
  const places = limits.sources || {};
  const additions = limits.additions || {};
  if (Number(places.counted) >= Number(places.limit)) {
    catalogAddSupport.textContent = t("sourceCatalog.addFull", { limit: places.limit });
  } else if (Number(additions.used) >= Number(additions.limit)) {
    catalogAddSupport.textContent = t("sourceCatalog.addSpent", { limit: additions.limit });
  } else {
    catalogAddSupport.textContent = t("sourceCatalog.addSupport", {
      left: Math.max(0, (Number(additions.limit) || 0) - (Number(additions.used) || 0)), limit: additions.limit,
    });
  }
  catalogAddBtn.disabled = context.busy || !catalogCanAdd(context.catalog);
}

function renderCatalogOut(context) {
  const out = (context.catalog.sources || []).filter((source) => CATALOG_OUT_STATES.includes(source.state));
  catalogOutPanel.classList.toggle("hidden", !out.length);
  catalogOutState.textContent = out.length ? String(out.length) : "";
  catalogOut.replaceChildren();
  out.forEach((source) => catalogOut.appendChild(catalogSourceRow(context, source, false)));
}

function renderCatalogExcluded(context) {
  const excluded = context.catalog.excluded || [];
  catalogExcludedState.textContent = excluded.length ? String(excluded.length) : "";
  catalogExcluded.replaceChildren();
  if (!excluded.length) catalogExcluded.appendChild(discoveryNode("p", "topics-empty", t("sourceCatalog.excludedEmpty")));
  excluded.forEach((entry) => catalogExcluded.appendChild(catalogExcludedRow(context, entry)));
  // The niche's own window excludes for the whole niche: nothing to choose.
  catalogExcludeScope.classList.toggle("hidden", context.niche);
  catalogExcludeBtn.disabled = context.busy;
}

// The price a confirmation starts (R-D48): the first build's in `live` -- the
// owner pays and confirms it before the search -- or a rebuild's; the price of
// the first build in the test mode too, which the platform starts by itself.
// A price is an upper bound, said with its parts and its payer.
function renderCatalogRebuild(context) {
  const catalog = context.catalog;
  const rebuild = catalog.rebuild || {};
  const builds = (catalog.limits && catalog.limits.rebuilds) || {};
  const build = catalog.build || null;
  const free = catalogFree(rebuild);
  const price = catalogRub(rebuild.price_rub);
  const initial = rebuild.kind === "initial";
  // Who pays is the owner's effective mode's (plan §2.6): the platform in the test mode, the owner in `live`.
  const payer = t(context.mode === "live" ? "sourceCatalog.rebuildPayerOwner" : "sourceCatalog.rebuildPayerPlatform");
  const lines = [];
  if (rebuild.available) {
    if (build && build.awaiting_confirmation && build.note === "price_changed") {
      lines.push(t("sourceCatalog.priceChanged", { price }));
    } else if (initial) {
      lines.push(t("sourceCatalog.firstBuildAvailable", { price }));
    } else {
      lines.push(t(free ? "sourceCatalog.rebuildAvailableFree" : "sourceCatalog.rebuildAvailable", {
        price, used: builds.used, limit: builds.limit,
      }));
    }
    if (!free) lines.push(payer, t("sourceCatalog.priceParts"));
  } else if (rebuild.reason === "first_build_pending" && catalogPaid(rebuild.price_rub)) {
    lines.push(t("sourceCatalog.firstBuildPendingPrice", { price }), payer, t("sourceCatalog.priceParts"));
  } else {
    const reason = CATALOG_REBUILD_REASONS.includes(rebuild.reason) ? rebuild.reason : "other";
    lines.push(t(`sourceCatalog.rebuildReason.${reason}`, { limit: builds.limit }));
  }
  catalogRebuildText.textContent = lines.join(" ");
  catalogRebuildBtn.classList.toggle("hidden", !rebuild.available);
  let label = t("sourceCatalog.rebuildButton", { price });
  if (free) label = t("sourceCatalog.rebuildButtonFree");
  else if (initial) label = t("sourceCatalog.firstBuildButton", { price });
  catalogRebuildBtn.textContent = label;
  catalogRebuildBtn.disabled = context.busy;
}

// --- the owner's actions ---

// One action at a time. The window says it is saving, the answer -- the whole
// catalogue -- redraws it, and the line under the lists says what happened;
// red only when something broke. `refused` takes a refusal its own field says.
async function runCatalogAction(send, done, refused) {
  const context = catalogContext;
  if (!context || context.busy || !context.catalog) return;
  const focusKey = catalogFocusKey();
  context.busy = true;
  // A read under way would answer with the catalogue before this action.
  context.ticket += 1;
  context.status = t("sourceCatalog.saving");
  context.statusTone = "";
  context.refreshFailed = false;
  renderCatalogStatus(context);
  let reload = false;
  try {
    const data = (await send(context)) || {};
    if (catalogContext !== context) return;
    if (data.catalog) context.catalog = data.catalog;
    context.status = done(data);
  } catch (error) {
    if (catalogContext !== context) return;
    if (refused && refused(error)) {
      context.status = "";
    } else if (CATALOG_STALE_CODES.has(error.code)) {
      // A source or an exclusion gone meanwhile is the catalogue moving on, not a missing catalogue.
      context.status = error.code === "not_found" ? t("sourceCatalog.changedMeanwhile") : catalogFailure(error);
      reload = true;
    } else {
      context.status = catalogFailure(error);
      context.statusTone = "error";
    }
  }
  context.busy = false;
  renderCatalogDialog(focusKey);
  if (reload) void loadCatalog(context, { quiet: true });
  else scheduleCatalogRefresh(context);
}

async function addCatalogSource() {
  const context = catalogContext;
  if (!context || context.busy || !context.catalog) return;
  const address = catalogAddInput.value.trim();
  clearFieldError(catalogAddInput);
  if (!address) {
    setFieldError(catalogAddInput, t("sourceCatalog.addressEmpty"));
    return;
  }
  await runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/sources`, { method: "POST", body: JSON.stringify({ address }) }),
    (data) => {
      catalogAddInput.value = "";
      const host = (data.source && data.source.host) || address;
      return t(data.added ? "sourceCatalog.added" : "sourceCatalog.alreadyThere", { host });
    },
    (error) => {
      if (!CATALOG_ADDRESS_CODES.has(error.code)) return false;
      setFieldError(catalogAddInput, error.message);
      return true;
    },
  );
}

function rejectCatalogSource(source) {
  const context = catalogContext;
  if (!context) return;
  const name = catalogSourceName(source);
  void runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/sources/${encodeURIComponent(source.id)}/reject`, { method: "POST", body: "{}" }),
    () => t("sourceCatalog.rejectedNotice", { name }),
  );
}

// «Вернуть в каталог»: a source marked «Не подходит», or one a rebuild did not
// find again, comes back as the owner's own -- an addition of the day.
function returnCatalogSource(source) {
  const context = catalogContext;
  if (!context) return;
  const name = catalogSourceName(source);
  void runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/sources`, { method: "POST", body: JSON.stringify({ address: source.url }) }),
    (data) => t(data.added ? "sourceCatalog.returned" : "sourceCatalog.alreadyThere", { name, host: source.host || name }),
  );
}

// «Исключить сайт…» of a row: the site goes into the field of the exclusion,
// where the owner chooses the topic or the whole niche.
function prefillCatalogExclusion(source) {
  if (!catalogContext) return;
  catalogExcludeInput.value = String(source.host || "");
  clearFieldError(catalogExcludeInput);
  catalogExcludedPanel.open = true;
  catalogExcludeInput.focus();
}

async function excludeCatalogSite() {
  const context = catalogContext;
  if (!context || context.busy || !context.catalog) return;
  const address = catalogExcludeInput.value.trim();
  clearFieldError(catalogExcludeInput);
  if (!address) {
    setFieldError(catalogExcludeInput, t("sourceCatalog.addressEmpty"));
    return;
  }
  const scope = context.niche || catalogExcludeNiche.checked ? "niche" : "topic";
  await runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/excluded`, { method: "POST", body: JSON.stringify({ address, scope }) }),
    (data) => {
      catalogExcludeInput.value = "";
      // The next exclusion starts from this topic again: a niche-wide one is chosen each time (G-S2 P-10).
      catalogExcludeTopic.checked = true;
      catalogExcludeNiche.checked = false;
      const host = (data.excluded && data.excluded.host) || address;
      const key = scope === "niche" ? "sourceCatalog.excludedNiche" : "sourceCatalog.excludedTopic";
      return t(key, { host, count: Number(data.sources_left) || 0 });
    },
    (error) => {
      if (!CATALOG_ADDRESS_CODES.has(error.code)) return false;
      setFieldError(catalogExcludeInput, error.message);
      return true;
    },
  );
}

function restoreCatalogSite(entry) {
  const context = catalogContext;
  if (!context) return;
  const host = String(entry.host || "");
  void runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/excluded/${encodeURIComponent(entry.id)}`, { method: "DELETE" }),
    (data) => t(entry.scope === "niche" ? "sourceCatalog.restoredSiteNiche" : "sourceCatalog.restoredSite", {
      host, count: Number(data.sources_back) || 0,
    }),
  );
}

// The rebuild goes at the price the window showed (R-D21): the service refuses
// one confirmed below the price in force, and the window then shows the new one.
async function rebuildCatalog() {
  const context = catalogContext;
  const rebuild = context && context.catalog && context.catalog.rebuild;
  if (!context || context.busy || !rebuild || !rebuild.available || rebuild.price_rub === null || rebuild.price_rub === undefined) return;
  const free = catalogFree(rebuild);
  // The first build in `live` goes the same way at its own price (`rebuild.kind`).
  const initial = rebuild.kind === "initial";
  const price = catalogRub(rebuild.price_rub);
  let confirmText = t("sourceCatalog.rebuildConfirm", { price });
  if (free) confirmText = t("sourceCatalog.rebuildConfirmFree");
  else if (initial) confirmText = t("sourceCatalog.firstBuildConfirm", { price });
  if (!window.confirm(confirmText)) return;
  let started = t("sourceCatalog.rebuildStarted");
  if (free) started = t("sourceCatalog.rebuildStartedFree");
  else if (initial) started = t("sourceCatalog.firstBuildStarted");
  await runCatalogAction(
    () => apiFetch(`${catalogPath(context.slug)}/rebuild`, { method: "POST", body: JSON.stringify({ price_rub: String(rebuild.price_rub) }) }),
    () => started,
  );
}

function bindCatalogControls() {
  if (!catalogDialog) return;
  document.getElementById("catalogCloseBtn").addEventListener("click", () => closeCatalogDialog());
  document.getElementById("catalogDoneBtn").addEventListener("click", () => closeCatalogDialog());
  // Escape closes the window like the cross; the reads of a closed window stop.
  catalogDialog.addEventListener("close", () => {
    const context = catalogContext;
    catalogContext = null;
    if (context && context.timer) window.clearTimeout(context.timer);
  });
  catalogForm.addEventListener("submit", (event) => event.preventDefault());
  catalogAddBtn.addEventListener("click", () => {
    void addCatalogSource();
  });
  catalogAddInput.addEventListener("input", () => clearFieldError(catalogAddInput));
  catalogAddInput.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    void addCatalogSource();
  });
  catalogExcludeBtn.addEventListener("click", () => {
    void excludeCatalogSite();
  });
  catalogExcludeInput.addEventListener("input", () => clearFieldError(catalogExcludeInput));
  catalogExcludeInput.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    void excludeCatalogSite();
  });
  catalogRebuildBtn.addEventListener("click", () => {
    void rebuildCatalog();
  });
}

function bindDiscoveryControls() {
  if (discoveryAddTopicBtn) discoveryAddTopicBtn.addEventListener("click", () => openBriefDialog({ level: "topic" }));
  if (briefDialog) {
    document.getElementById("briefCloseBtn").addEventListener("click", () => closeBriefDialog(false));
    // Escape closes the window; a busy parse keeps it open (the request runs on).
    briefDialog.addEventListener("cancel", (event) => {
      if (briefContext && briefContext.busy) event.preventDefault();
    });
    briefDialog.addEventListener("close", () => { briefContext = null; });
    briefForm.addEventListener("submit", (event) => event.preventDefault());
    briefSourceText.addEventListener("input", () => {
      clearFieldError(briefSourceText);
      renderBriefCounter();
    });
    // Ctrl+Enter is «Разобрать» (`12` А2).
    briefSourceText.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        void parseBrief([]);
      }
    });
  }
  if (briefReviewDialog) {
    document.getElementById("briefReviewCloseBtn").addEventListener("click", () => closeBriefReview());
    briefReviewDialog.addEventListener("close", () => { briefReviewContext = null; });
    document.getElementById("briefReviewForm").addEventListener("submit", (event) => event.preventDefault());
    briefReviewComment.addEventListener("input", () => clearFieldError(briefReviewComment));
  }
  bindCatalogControls();
}

function setReviewStatus(text, isError = false) {
  reviewAgainStatus.textContent = text;
  reviewAgainStatus.classList.toggle("is-error", Boolean(isError));
}

function reportReviewOutcome(data) {
  const rounds = data.rounds || 0;
  const verdict = data.verdict || "n/a";
  const parts = [
    t(data.body_changed ? "reviewAgain.revised" : "reviewAgain.unchanged", { rounds, verdict }),
  ];
  if (data.fact_check_ran) parts.push(t("reviewAgain.factCheck"));
  if (data.translation_error) {
    parts.push(t("reviewAgain.translationBehind", { detail: data.translation_error }));
  }
  const summary = parts.join(" ");
  setReviewStatus(summary, Boolean(data.translation_error));
  showToast(summary, data.translation_error ? "error" : "success");
}

async function runExtraReviewCycles() {
  // A whole number: `parseInt` sent "2.5" as 2.
  const parsed = parseIntegerField(reviewRoundsInput.value, { min: 1, max: MAX_REVIEW_ROUNDS });
  markFieldInvalid(reviewRoundsInput, !parsed.ok);
  if (!parsed.ok) {
    setReviewStatus(t("reviewAgain.range", { max: MAX_REVIEW_ROUNDS }), true);
    return;
  }
  const rounds = parsed.value;
  // Each round is two provider calls, so the wait is long enough to need saying.
  setReviewStatus(t("reviewAgain.running", { rounds }));
  try {
    await submitModeration("review", { rounds });
  } catch (error) {
    setReviewStatus(t("reviewAgain.failed", { detail: error.message }), true);
  }
}

function setEditStatus(message, isError = false) {
  if (draftEditor) draftEditor.setStatus(message, isError);
  else if (editStatus) {
    editStatus.textContent = message;
    editStatus.classList.toggle("is-error", Boolean(isError));
  }
}

function createCorrectionEditor(config) {
  const fields = config.fields;
  const hintKey = config.hintKey || "edit.hint";
  const coverHistoryKey = config.coverHistoryKey || "edit.coverHistory";
  const coverHistoryEmptyKey = config.coverHistoryEmptyKey || "edit.coverHistoryEmpty";
  let editFormSnapshot = null;
  let editFormDraftId = null;
  let editInFlight = false;
  let coverHistoryItems = null;
  let savedCoverImageId = null;
  let pendingCoverImageId = null;

  function setStatus(message, isError = false) {
    fields.status.textContent = message;
    fields.status.classList.toggle("is-error", Boolean(isError));
  }

  function editSnapshotOf(draft) {
    return {
      bodyRu: String((draft && draft.body_ru) || ""),
      bodyEn: String((draft && draft.body_en) || ""),
      textGuidance: String((draft && draft.text_guidance) || ""),
      imageGuidance: String((draft && draft.image_guidance) || ""),
      // The field is for the prompt a moderator writes, so it shows their own
      // override when there is one. Falling back to the model's prompt would
      // turn a machine-written prompt into a moderator override the moment the
      // form was saved -- silently pinning every later cover to it.
      imagePrompt: String((draft && draft.image_prompt_override) || ""),
    };
  }

  function currentEditForm() {
    return {
      bodyRu: fields.bodyRu.value,
      bodyEn: fields.bodyEn.value,
      textGuidance: fields.textGuidance.value,
      imageGuidance: fields.imageGuidance.value,
      imagePrompt: fields.imagePrompt.value,
    };
  }

  function applyEditSnapshot(snapshot) {
    fields.bodyRu.value = snapshot.bodyRu;
    fields.bodyEn.value = snapshot.bodyEn;
    fields.textGuidance.value = snapshot.textGuidance;
    fields.imageGuidance.value = snapshot.imageGuidance;
    fields.imagePrompt.value = snapshot.imagePrompt;
  }

  function coverSelectionIsDirty() {
    return pendingCoverImageId !== savedCoverImageId;
  }

  function coverItemById(imageId) {
    if (!Array.isArray(coverHistoryItems) || imageId == null) return null;
    return coverHistoryItems.find((item) => item.image_id === imageId) || null;
  }

  function editFormIsDirty() {
    if (coverSelectionIsDirty()) return true;
    if (!editFormSnapshot) return false;
    const current = currentEditForm();
    const fieldsDirty = Object.keys(editFormSnapshot).some(
      (key) => current[key] !== editFormSnapshot[key],
    );
    const togglesDirty = fields.runReview.checked || fields.regenerateImage.checked;
    return fieldsDirty || togglesDirty;
  }

  function syncEditSaveState(draft) {
    const target = draft || config.getMaterial();
    const actions = new Set(
      target && Array.isArray(target.allowed_actions) ? target.allowed_actions : [],
    );
    // Nothing is saved from «Все владельцы (обзор)».
    const canEdit = !config.isBusy() && !editInFlight && actions.has("edit") && !ownerScopeIsAll();
    const dirty = editFormIsDirty();
    const saveDisabled = !canEdit || !dirty;
    fields.saveBtn.disabled = saveDisabled;
    fields.saveBtn.setAttribute("aria-disabled", String(saveDisabled));
    fields.saveBtn.setAttribute("aria-busy", String(editInFlight));
    fields.saveBtn.title = canEdit && !dirty ? t("edit.saveIdle") : "";
    fields.revertBtn.disabled = saveDisabled;
    fields.revertBtn.setAttribute("aria-disabled", String(saveDisabled));
  }

  function renderDraftEditor(draft) {
    const snapshot = editSnapshotOf(draft);
    const draftId = draft ? config.ownerIdOf(draft) : null;
    const sameDraft = draftId !== null && draftId === editFormDraftId;
    // A different draft always reloads the form; the same draft only when the
    // reader has not started typing into it.
    if (!sameDraft) {
      savedCoverImageId = null;
      pendingCoverImageId = null;
      fields.runReview.checked = false;
      fields.regenerateImage.checked = false;
    }
    if (!sameDraft || !editFormIsDirty()) {
      applyEditSnapshot(snapshot);
      setStatus(t(hintKey));
    }
    editFormDraftId = draftId;
    editFormSnapshot = snapshot;
    // Redraw what is already known before the request goes out, so a refresh
    // after a cover switch does not blank the gallery for a round trip.
    renderCoverHistory(sameDraft ? coverHistoryItems : null, draft);
    // The gallery is asked by the material's address. For a post that is its
    // identity; a digest is addressed by its week while its identity is its
    // `digest_id`, since two owners can share a week (`addressOf`).
    void loadCoverHistory(draft ? (config.addressOf || config.ownerIdOf)(draft) : null, draft);
    syncEditSaveState(draft);
  }

  function promptSourceLabel(source) {
    const key = `edit.promptSource.${source}`;
    const label = t(key);
    return label === key ? source : source;
  }

  function renderCoverHistory(items, draft) {
    coverHistoryItems = items;
    fields.gallery.replaceChildren();
    if (items === null || !items.length) {
      fields.galleryStatus.textContent = t(coverHistoryEmptyKey);
      fields.galleryStatus.classList.remove("is-error");
      syncEditSaveState(draft);
      return;
    }
    const currentItem = items.find((item) => item.is_current);
    if (currentItem) savedCoverImageId = currentItem.image_id;
    if (pendingCoverImageId == null) pendingCoverImageId = savedCoverImageId;
    // Whether the moderator may change the cover at all. The server decides;
    // this only keeps a button off a card that would answer 409.
    const actions = new Set(
      draft && Array.isArray(draft.allowed_actions) ? draft.allowed_actions : [],
    );
    // The overview reads the gallery but chooses no cover.
    const canSelect = actions.has("select_image") && !config.isBusy() && !editInFlight
      && !ownerScopeIsAll();
    const pendingDirty = coverSelectionIsDirty();
    items.forEach((item) => {
      const card = document.createElement("div");
      card.className = "cover-history-item";
      const isPending = item.image_id === pendingCoverImageId;
      const isSaved = Boolean(item.is_current);
      if (isSaved && !pendingDirty) card.classList.add("is-current");
      if (isPending && pendingDirty) card.classList.add("is-pending");
      if (canSelect) card.classList.add("is-selectable");

      const image = document.createElement("img");
      image.src = item.image_url;
      image.loading = "lazy";
      image.alt = t(coverHistoryKey);
      card.appendChild(image);

      const meta = document.createElement("div");
      meta.className = "cover-history-meta";
      const parts = [formatDate(item.created_at)];
      if (item.provider) parts.push(item.provider);
      if (item.prompt_source) parts.push(promptSourceLabel(item.prompt_source));
      meta.textContent = parts.join(" · ");
      card.appendChild(meta);

      const prompt = document.createElement("div");
      prompt.className = "cover-history-prompt";
      prompt.textContent = item.image_prompt || t("edit.coverPromptUnknown");
      card.appendChild(prompt);

      const actionsRow = document.createElement("div");
      actionsRow.className = "cover-history-actions";
      if (isPending && pendingDirty) {
        const badge = document.createElement("span");
        badge.className = "cover-history-badge is-pending";
        badge.textContent = t("edit.coverPending");
        actionsRow.appendChild(badge);
      } else if (isSaved && !pendingDirty) {
        // A badge rather than a disabled button: the card the post is already
        // wearing has nothing to offer, and a greyed-out control would read as
        // something temporarily unavailable.
        const badge = document.createElement("span");
        badge.className = "cover-history-badge";
        badge.textContent = t("edit.coverCurrent");
        actionsRow.appendChild(badge);
      } else {
        if (isSaved) {
          const badge = document.createElement("span");
          badge.className = "cover-history-badge";
          badge.textContent = t("edit.coverCurrent");
          actionsRow.appendChild(badge);
        }
        const pick = document.createElement("button");
        pick.type = "button";
        pick.className = "btn approve";
        pick.textContent = t("edit.coverUse");
        pick.disabled = !canSelect;
        pick.setAttribute("aria-disabled", String(pick.disabled));
        pick.addEventListener("click", (event) => {
          event.stopPropagation();
          previewCover(item.image_id);
        });
        actionsRow.appendChild(pick);
      }
      if (item.image_prompt) {
        const use = document.createElement("button");
        use.type = "button";
        use.className = "btn";
        use.dataset.coverPrompt = "true";
        use.textContent = t("edit.coverUsePrompt");
        use.addEventListener("click", (event) => {
          event.stopPropagation();
          fields.imagePrompt.value = item.image_prompt;
          setStatus(t("edit.coverPromptTaken"));
          syncEditSaveState(draft);
        });
        actionsRow.appendChild(use);
      }
      card.appendChild(actionsRow);
      if (canSelect) {
        // The picture is clickable so a mouse user need not hunt for the
        // button, but the card itself is not a second button: a nested
        // control would steal the keyboard and read as two actions.
        // Keyboard users activate «Сделать обложкой»; badge-only cards
        // (saved / pending, no inner button) keep role=button.
        card.addEventListener("click", (event) => {
          if (event.target.closest("button")) return;
          previewCover(item.image_id);
        });
        if (!actionsRow.querySelector("button")) {
          card.setAttribute("role", "button");
          card.tabIndex = 0;
          card.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              previewCover(item.image_id);
            }
          });
        }
      }
      fields.gallery.appendChild(card);
    });
    const current = items.filter((item) => item.is_current).length;
    fields.galleryStatus.textContent = t(
      current ? "edit.coverHistoryCount" : "edit.coverHistoryCountNoCurrent",
      { count: items.length },
    );
    fields.galleryStatus.classList.remove("is-error");
    syncEditSaveState(draft);
  }

  function previewCover(imageId) {
    if (config.isBusy() || editInFlight || ownerScopeIsAll()) return;
    const draft = config.getMaterial();
    const actions = new Set(
      draft && Array.isArray(draft.allowed_actions) ? draft.allowed_actions : [],
    );
    if (!actions.has("select_image")) return;
    const item = coverItemById(imageId);
    if (!item) return;
    pendingCoverImageId = imageId;
    if (fields.regenerateImage.checked) fields.regenerateImage.checked = false;
    config.applyHero(item.image_url, config.coverAlt(draft));
    if (config.warningEl && coverSelectionIsDirty()) {
      config.warningEl.classList.add("hidden");
      config.warningEl.textContent = "";
    }
    renderCoverHistory(coverHistoryItems, draft);
    setStatus(
      coverSelectionIsDirty() ? t("edit.coverPreviewed") : t(hintKey),
    );
  }

  async function persistPendingCover() {
    if (!coverSelectionIsDirty()) return true;
    const selectedDraftId = config.getSelectedId();
    if (!selectedDraftId || pendingCoverImageId == null) return true;
    const imageId = pendingCoverImageId;
    const data = await apiFetch(
      `${config.apiRoot}/${encodeURIComponent(selectedDraftId)}/select-image`,
      {
        method: "POST",
        body: JSON.stringify({
          request_id: `${config.selectRequestPrefix}-${Date.now()}`,
          image_id: imageId,
          comment_text: config.commentValue(),
        }),
      },
    );
    savedCoverImageId = imageId;
    pendingCoverImageId = imageId;
    if (Array.isArray(coverHistoryItems)) {
      coverHistoryItems = coverHistoryItems.map((item) => ({
        ...item,
        is_current: item.image_id === imageId,
      }));
    }
    const selected = config.getMaterial();
    if (selected && data.image_url) selected.image_url = data.image_url;
    return true;
  }

  async function loadCoverHistory(draftId, draft) {
    if (!draftId) {
      renderCoverHistory(null, null);
      return;
    }
    // A post's gallery answers under «Все владельцы (обзор)»; a digest's
    // refuses it with 422 owner_required, so it is not asked, and the line
    // says why instead of reading as a failure.
    if (config.historyNeedsOneOwner && ownerScopeIsAll()) {
      renderCoverHistory(null, draft);
      fields.galleryStatus.textContent = t("owner.singleOnly");
      return;
    }
    try {
      const data = await apiFetch(
        `${config.apiRoot}/${encodeURIComponent(draftId)}/images`,
      );
      // The selection may have moved on while the request was in flight; a late
      // answer must not repaint the gallery of a draft nobody is looking at.
      const selectedDraftId = config.getSelectedId();
      if (draftId !== selectedDraftId) return;
      renderCoverHistory(Array.isArray(data.items) ? data.items : [], draft);
    } catch (error) {
      const selectedDraftId = config.getSelectedId();
      if (draftId !== selectedDraftId) return;
      fields.gallery.replaceChildren();
      fields.galleryStatus.textContent = t("edit.coverHistoryFailed", {
        detail: error.message,
      });
      fields.galleryStatus.classList.add("is-error");
    }
  }

  // A body is never legitimately empty, so a blank field means "not editing
  // this one"; a recommendation can be empty, and blank is how it is withdrawn.
  // The two therefore travel differently: an untouched body is omitted, an
  // emptied recommendation is sent as "".
  function bodyFieldForSave(value, stored) {
    const next = value.trim();
    if (!next || next === stored.trim()) return null;
    return next;
  }

  function noteFieldForSave(value, stored) {
    const next = value.trim();
    return next === stored.trim() ? null : next;
  }

  async function saveDraftEdits() {
    if (config.isBusy() || editInFlight) return;
    if (!config.getSelectedId()) {
      showToast(config.selectFirstMessage(), "error");
      return;
    }
    if (!editFormIsDirty()) {
      setStatus(t("edit.nothingToSave"), true);
      return;
    }
    const snapshot = editFormSnapshot || editSnapshotOf(null);
    const form = currentEditForm();
    const parsedRounds = parseIntegerField(config.roundsValue(), { min: 1, max: MAX_REVIEW_ROUNDS });
    const runReview = fields.runReview.checked;
    if (runReview && !parsedRounds.ok) {
      setStatus(t("reviewAgain.range", { max: MAX_REVIEW_ROUNDS }), true);
      return;
    }
    const payload = {
      request_id: `${config.editRequestPrefix}-${Date.now()}`,
      comment_text: config.commentValue(),
      body_ru: bodyFieldForSave(form.bodyRu, snapshot.bodyRu),
      body_en: bodyFieldForSave(form.bodyEn, snapshot.bodyEn),
      text_guidance: noteFieldForSave(form.textGuidance, snapshot.textGuidance),
      image_guidance: noteFieldForSave(form.imageGuidance, snapshot.imageGuidance),
      image_prompt: noteFieldForSave(form.imagePrompt, snapshot.imagePrompt),
      run_review: runReview,
      rounds: parsedRounds.ok ? parsedRounds.value : 1,
      regenerate_image: fields.regenerateImage.checked,
    };
    const touched = [
      payload.body_ru,
      payload.body_en,
      payload.text_guidance,
      payload.image_guidance,
      payload.image_prompt,
    ].some((value) => value !== null);
    const coverDirty = coverSelectionIsDirty();
    if (!touched && !runReview && !payload.regenerate_image && !coverDirty) {
      setStatus(t("edit.nothingToSave"), true);
      return;
    }
    const needsEdit = touched || runReview || payload.regenerate_image;
    editInFlight = true;
    config.setBusy(true);
    setStatus(
      runReview ? t("edit.savingWithReview", { rounds: payload.rounds }) : t("edit.saving"),
    );
    try {
      if (coverDirty) {
        setStatus(t("edit.coverSwitching"));
        await persistPendingCover();
      }
      let data = { ok: true, body_changed: false };
      if (needsEdit) {
        const send = () => apiFetch(
          `${config.apiRoot}/${encodeURIComponent(config.getSelectedId())}/edit`,
          { method: "POST", body: JSON.stringify(payload) },
        );
        data = config.jobs
          ? (await trackJob(config.jobs, config.jobKind, config.getSelectedId(), send)) || { ok: true, body_changed: true }
          : await send();
      }
      // The save is authoritative from here on, so the form is no longer dirty
      // relative to it and the redraw below may refill every field.
      editFormSnapshot = null;
      config.clearComment();
      fields.runReview.checked = false;
      fields.regenerateImage.checked = false;
      await config.onSaved(data, { needsEdit });
      const failed = data.ok === false;
      const summary = data.message
        || (needsEdit
          ? t(data.body_changed ? "edit.saved" : "edit.savedNoChange")
          : t("edit.coverSwitched"));
      setStatus(summary, failed);
      showToast(summary, failed ? "error" : "success");
    } catch (error) {
      const coverStillDirty = coverSelectionIsDirty();
      const coverFailed = coverStillDirty && error && /cover|image|select/i.test(String(error.message || ""));
      const message = coverStillDirty && !needsEdit
        ? t("edit.coverSwitchFailed", { detail: error.message })
        : (coverFailed
          ? t("edit.coverSwitchFailed", { detail: error.message })
          : t("edit.failed", { detail: error.message }));
      setStatus(message, true);
      showToast(message, "error");
    } finally {
      editInFlight = false;
      config.setBusy(false);
    }
  }

  function revertDraftEdits() {
    if (!editFormSnapshot && !coverSelectionIsDirty()) return;
    if (editFormSnapshot) applyEditSnapshot(editFormSnapshot);
    fields.runReview.checked = false;
    fields.regenerateImage.checked = false;
    pendingCoverImageId = savedCoverImageId;
    const draft = config.getMaterial();
    const saved = coverItemById(savedCoverImageId);
    if (saved) {
      config.applyHero(saved.image_url, config.coverAlt(draft));
    } else if (draft) {
      config.applyHero(draft.image_url, config.coverAlt(draft));
    }
    renderCoverHistory(coverHistoryItems, draft);
    setStatus(t("edit.reverted"));
    syncEditSaveState(draft);
  }

  async function flushPendingCoverForDecision() {
    if (!coverSelectionIsDirty()) return;
    setStatus(t("edit.coverSwitching"));
    await persistPendingCover();
    const draft = config.getMaterial();
    renderCoverHistory(coverHistoryItems, draft);
  }

  function disableForm(disabled) {
    [
      fields.bodyRu, fields.bodyEn, fields.textGuidance, fields.imageGuidance,
      fields.imagePrompt, fields.runReview, fields.regenerateImage,
    ].forEach((node) => {
      node.disabled = disabled;
      node.setAttribute("aria-disabled", String(disabled));
    });
  }

  function bind() {
    fields.saveBtn.addEventListener("click", () => saveDraftEdits());
    fields.revertBtn.addEventListener("click", () => revertDraftEdits());
    [
      fields.bodyRu, fields.bodyEn, fields.textGuidance, fields.imageGuidance, fields.imagePrompt,
    ].forEach((node) => {
      node.addEventListener("input", () => syncEditSaveState());
    });
    fields.runReview.addEventListener("change", () => syncEditSaveState());
    fields.regenerateImage.addEventListener("change", () => {
      if (fields.regenerateImage.checked && coverSelectionIsDirty()) {
        pendingCoverImageId = savedCoverImageId;
        const draft = config.getMaterial();
        const saved = coverItemById(savedCoverImageId);
        if (saved) {
          config.applyHero(saved.image_url, config.coverAlt(draft));
        }
        renderCoverHistory(coverHistoryItems, draft);
      }
      syncEditSaveState();
    });
  }

  function heroCoverUrl(draft) {
    const pendingItem = coverSelectionIsDirty() && Array.isArray(coverHistoryItems)
      ? coverHistoryItems.find((item) => item.image_id === pendingCoverImageId)
      : null;
    return (pendingItem && pendingItem.image_url) || (draft && draft.image_url) || "";
  }

  function ownerChanged(draftId) {
    if (draftId !== editFormDraftId) {
      savedCoverImageId = null;
      pendingCoverImageId = null;
    }
  }

  return {
    setStatus,
    syncSaveState: syncEditSaveState,
    render: renderDraftEditor,
    save: saveDraftEdits,
    revert: revertDraftEdits,
    persistPendingCover,
    flushPendingCoverForDecision,
    coverSelectionIsDirty,
    disableForm,
    bind,
    heroCoverUrl,
    ownerChanged,
    isInFlight: () => editInFlight,
  };
}

function syncEditSaveState(draft) {
  if (draftEditor) draftEditor.syncSaveState(draft);
}

function renderDraftEditor(draft) {
  if (draftEditor) draftEditor.render(draft);
}

async function flushPendingCoverForDecision() {
  if (draftEditor) await draftEditor.flushPendingCoverForDecision();
}

async function saveDraftEdits() {
  if (draftEditor) await draftEditor.save();
}

function revertDraftEdits() {
  if (draftEditor) draftEditor.revert();
}

function coverSelectionIsDirty() {
  return Boolean(draftEditor && draftEditor.coverSelectionIsDirty());
}

// Behind the disabled buttons: «Все владельцы (обзор)» decides nothing
// (decision 6 of 2026-09-27). The server still accepts post decisions under
// «all», so every sender of a decision asks here first.
function refusedByOverview() {
  if (!ownerScopeIsAll()) return false;
  showToast(t("owner.singleOnly"), "info");
  return true;
}

async function submitModeration(action, extras = null) {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  if (!selectedDraftId) {
    showToast(t("desk.selectFirst"), "error");
    return;
  }
  const payload = {
    request_id: `web-${action}-${Date.now()}`,
    comment_text: commentInput.value.trim() || null,
    ...(extras || {}),
  };
  setActionBusy(true);
  try {
    if (
      action === "approve"
      || action === "regenerate"
      || action === "regenerate_image"
      || action === "regenerate_translation"
      || action === "review"
    ) {
      await flushPendingCoverForDecision();
    }
    const path = actionPaths[action] || action;
    const send = () => apiFetch(`/api/moderation/${encodeURIComponent(selectedDraftId)}/${path}`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const jobKind = DESK_JOB_KINDS[action];
    const data = jobKind
      ? await trackJob(deskJobs, jobKind, selectedDraftId, send, async (job) => {
        if (job.result && job.result.draft_id) selectedDraftId = job.result.draft_id;
      })
      : await send();
    if (data && data.effective_draft_id && data.effective_draft_id !== selectedDraftId) {
      selectedDraftId = data.effective_draft_id;
    }
    // A decision changes the day's state counters, so the index is refreshed
    // alongside the queue. The selected day itself is deliberately kept.
    await loadDeskDates();
    await loadPendingDrafts();
    await loadPublicWeek(currentWeekKey);
    await loadPipeline();
    commentInput.value = "";
    if (data === null) {
      // Recovered through the job record: the lists above are fresh.
    } else if (action === "review") {
      reportReviewOutcome(data);
    } else {
      showToast(t(I18N.ru["desk.done." + action] ? "desk.done." + action : "desk.done.default"), "success");
    }
  } catch (error) {
    showToast(t("desk.actionFailed", { detail: error.message }), "error");
  } finally {
    setActionBusy(false);
  }
}

async function generateDraftNow(allowSkippedDay = false) {
  if (actionInFlight) return;
  // The button is off under the overview; this holds if anything else calls.
  if (ownerScopeIsAll()) {
    showToast(t("owner.singleOnly"), "info");
    return;
  }
  const lengthChoice = generateLengthChoice();
  if (!lengthChoice.ok) {
    generateLengthPanel.open = true;
    showToast(generateLengthHint.textContent, "error");
    return;
  }
  generationInFlight = true;
  setActionBusy(true);
  showToast(t("desk.generateStarted"), "info");
  try {
    const payload = { allow_skipped_day: allowSkippedDay };
    if (lengthChoice.bodyLength) {
      payload.body_length = lengthChoice.bodyLength;
      payload.remember_body_length = lengthChoice.remember;
    }
    // The job has no key the console knows before it opens: the tracker
    // finds it in the active list by kind and follows it from there.
    const data = await trackJob(
      generateJobs, "generate", "",
      () => apiFetch("/api/moderation/generate", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
      async (job) => { selectedDraftId = (job.result && job.result.draft_id) || selectedDraftId; },
      (data) => data.post_date,
    ) || {};
    selectedDraftId = data.draft_id || selectedDraftId;
    if (lengthChoice.remember) {
      generateRememberLength.checked = false;
      await loadBodyLength();
    } else if (lengthChoice.bodyLength) {
      // A one-off range was for that run: the fields go back to the owner's
      // range, or the next press would quietly repeat it.
      renderGenerateLength();
    }
    // The new draft is filed under today, so the desk follows it there rather
    // than leaving the moderator staring at the day they were browsing.
    await loadDeskDates();
    if (deskToday) deskSelectedDate = deskToday;
    renderDeskDateNav();
    await loadPendingDrafts();
    showToast(
      data.previous_draft_id
        ? "New draft generated. The previous version is kept as superseded."
        : "Draft generated and queued for moderation.",
      "success",
    );
  } catch (error) {
    // Saturday carries no scheduled post: offer the explicit manual off-schedule run.
    if (!allowSkippedDay && error.code === "day_not_scheduled") {
      generationInFlight = false;
      setActionBusy(false);
      // Not a failure of the job but a question to the moderator: the bar
      // says nothing until the answer starts a run or the run is declined.
      generateJobs.clear();
      const confirmed = window.confirm(
        `${error.message}.\n\n${t("desk.skippedDayConfirm")}`,
      );
      if (confirmed) {
        await generateDraftNow(true);
        return;
      }
      showToast(t("desk.generateCancelled"), "info");
      await loadPipeline();
      return;
    }
    showToast(t("desk.generateFailed", { detail: error.message }), "error");
  } finally {
    generationInFlight = false;
    setActionBusy(false);
  }
  await loadPipeline();
}

async function submitPublishNow() {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  if (!selectedDraftId) {
    showToast(t("desk.selectFirst"), "error");
    return;
  }
  setActionBusy(true);
  try {
    await flushPendingCoverForDecision();
    await apiFetch(`/api/moderation/${encodeURIComponent(selectedDraftId)}/publish`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    await loadDeskDates();
    await loadPendingDrafts();
    await loadPublicWeek(currentWeekKey);
    await loadPipeline();
    showToast(t("desk.published"), "success");
  } catch (error) {
    showToast(t("desk.publishFailed", { detail: error.message }), "error");
  } finally {
    setActionBusy(false);
  }
}

async function submitSchedule() {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  if (!selectedDraftId) {
    showToast(t("desk.selectFirst"), "error");
    return;
  }
  const publishAt = scheduleAtInput.value.trim();
  if (!publishAt) {
    showToast(t("schedule.missingValue"), "error");
    scheduleAtInput.focus();
    return;
  }
  setActionBusy(true);
  try {
    // The value is service local time, exactly as the label states; the backend
    // reads it in TIMEZONE, so the browser's own zone never enters the round trip.
    const data = await apiFetch(`/api/moderation/${encodeURIComponent(selectedDraftId)}/schedule`, {
      method: "POST",
      body: JSON.stringify({
        publish_at: publishAt,
        request_id: `web-schedule-${Date.now()}`,
        comment_text: commentInput.value.trim() || null,
      }),
    });
    scheduleInputDirty = false;
    commentInput.value = "";
    await loadPendingDrafts();
    await loadDraftEvents(selectedDraftId);
    await loadPipeline();
    showToast(
      t("schedule.saved", {
        moment: formatScheduledMoment(data.scheduled_publish_at_local),
        timezone: data.timezone || "",
      }),
      "success",
    );
  } catch (error) {
    showToast(t("schedule.failed", { detail: error.message }), "error");
  } finally {
    setActionBusy(false);
  }
}

async function submitUnschedule() {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  if (!selectedDraftId) {
    showToast(t("desk.selectFirst"), "error");
    return;
  }
  setActionBusy(true);
  try {
    await apiFetch(`/api/moderation/${encodeURIComponent(selectedDraftId)}/unschedule`, {
      method: "POST",
      body: JSON.stringify({
        request_id: `web-unschedule-${Date.now()}`,
        comment_text: commentInput.value.trim() || null,
      }),
    });
    scheduleInputDirty = false;
    scheduleAtInput.value = "";
    commentInput.value = "";
    await loadPendingDrafts();
    await loadDraftEvents(selectedDraftId);
    await loadPipeline();
    showToast(t("schedule.cancelled"), "success");
  } catch (error) {
    showToast(t("schedule.cancelFailed", { detail: error.message }), "error");
  } finally {
    setActionBusy(false);
  }
}

function updateDigestButtons(digest) {
  const actions = new Set(
    digest && Array.isArray(digest.allowed_actions) ? digest.allowed_actions : [],
  );
  // The overview decides nothing (`updateActionButtons`); the digest actions
  // refuse «all» with 422 owner_required anyway.
  const overview = ownerScopeIsAll();
  [
    [digestApproveBtn, "approve"],
    [digestPublishBtn, "publish"],
    [digestRejectBtn, "reject"],
    [digestUnpublishBtn, "unpublish"],
    [digestHideBtn, "hide"],
    [digestRestoreBtn, "restore"],
    [digestReopenBtn, "reopen"],
    [digestRegenerateBtn, "regenerate"],
    [digestRegenerateImageBtn, "regenerate_image"],
    [digestRegenerateTranslationBtn, "regenerate_translation"],
    [digestReviewAgainBtn, "review"],
  ].forEach(([button, action]) => {
    const disabled = digestActionInFlight || overview || !actions.has(action);
    button.disabled = disabled;
    button.setAttribute("aria-disabled", String(disabled));
    button.setAttribute("aria-busy", String(digestActionInFlight));
  });
  const editDisabled = digestActionInFlight || overview || !actions.has("edit");
  if (digestEditor) {
    digestEditor.disableForm(editDisabled);
    digestEditor.syncSaveState(digest);
  }
}

function setDigestBusy(busy) {
  digestActionInFlight = busy;
  updateDigestButtons(selectedDigest());
}

function renderDigestDetails(digest) {
  // Level P, as on the desk (step DS-4.4b).
  if (typeof renderLevelP === "function") void renderLevelP("digest", digest);
  const label = document.getElementById("digestLabel");
  const title = document.getElementById("digestTitle");
  const meta = document.getElementById("digestMeta");
  if (!digest) {
    label.textContent = t("digest.none");
    title.textContent = t("digest.title");
    meta.textContent = "week: n/a";
    applyDigestCover("", "");
    digestImageWarning.classList.add("hidden");
    digestImageWarning.textContent = "";
    renderEditorialText(
      document.getElementById("digestBody"),
      "Select a week to review its Sunday digest.",
    );
    renderSourceLinks(
      document.getElementById("digestSources"),
      [],
      "Select a week to review its sources.",
    );
    renderPromptLogs(
      digestPromptLogs,
      [],
      t("digest.promptsEmpty"),
    );
    renderEditorialReview(digestEditorialReview, null);
    digestHistoryBox.textContent = t("common.historyEmpty");
    if (digestEditor) digestEditor.render(null);
    updateDigestButtons(null);
    void loadDigestSurfaces(null);
    return;
  }
  label.textContent = `Digest ${digest.week_key}`;
  title.textContent = localizedTitle(digest, "digest.title");
  const state = digest.body_ru
    ? `${digest.state || "unknown"} · site: ${digest.visibility || "unknown"}`
    : "not built yet";
  meta.textContent = `${digest.window_start} — ${digest.window_end} · ${state} · `
    + `${digest.post_count} public posts · `
    + `${digest.generated_by || digest.image_provider || "n/a"}`;
  if (digestEditor) digestEditor.ownerChanged(digestEntityKey(digest));
  const coverUrl = digestEditor ? digestEditor.heroCoverUrl(digest) : digest.image_url;
  applyDigestCover(coverUrl, localizedTitle(digest, "digest.coverAlt"));
  if (digestEditor && digestEditor.coverSelectionIsDirty()) {
    digestImageWarning.classList.add("hidden");
    digestImageWarning.textContent = "";
  } else if (digest.image_fallback === "inherited_post_cover") {
    const detail = digest.image_generation_error
      ? t("digest.coverInheritedReason", { reason: digest.image_generation_error })
      : "";
    digestImageWarning.textContent = t("digest.coverInherited", { detail });
    digestImageWarning.classList.remove("hidden");
  } else if (digest.image_generation_error) {
    digestImageWarning.textContent = t("digest.coverFailed", { reason: digest.image_generation_error });
    digestImageWarning.classList.remove("hidden");
  } else {
    digestImageWarning.classList.add("hidden");
    digestImageWarning.textContent = "";
  }
  const digestEdition = localizedBody(digest);
  renderEditorialText(
    document.getElementById("digestBody"),
    digestEdition.text
      || (digest.post_count ? t("digest.notBuilt") : t("digest.noPosts")),
    digestEdition.text ? DIGEST_LEAD_LINES : 0,
  );
  renderSourceLinks(
    document.getElementById("digestSources"),
    digest.source_links,
    t("common.sourcesMissing"),
  );
  renderPromptLogs(
    digestPromptLogs,
    digest.prompt_logs,
    t("digest.promptsEmpty"),
  );
  renderEditorialReview(digestEditorialReview, digest.editorial_review, {
    content_generation_error: digest.content_generation_error,
    content_provider: digest.content_provider,
  });
  if (digestEditor) digestEditor.render(digest);
  updateDigestButtons(digest);
  // A week that has no digest yet has nothing to send; the panel stays
  // empty rather than offering to publish a material that does not exist.
  void loadDigestSurfaces(digest.body_ru ? digestEntityKey(digest) : null, digest.state);
}

function renderDigestList() {
  if (!digestWeeks.length) {
    digestList.replaceChildren();
    const notice = document.createElement("div");
    notice.className = "notice";
    notice.textContent = t("digest.weeksEmpty");
    digestList.appendChild(notice);
    selectedDigestKey = null;
    selectedDigestId = null;
    renderDigestDetails(null);
    return;
  }
  // Chosen by identity: under «Все владельцы (обзор)» two rows can share a
  // week, and choosing by the week could never reach the second one.
  if (!selectedDigest()) selectedDigestId = digestEntityKey(digestWeeks[0]);
  selectedDigestKey = (selectedDigest() || digestWeeks[0]).week_key;
  digestList.replaceChildren();
  digestWeeks.forEach((digest) => {
    const active = digestEntityKey(digest) === selectedDigestId;
    const item = document.createElement("div");
    item.className = `queue-item ${active ? "active" : ""}`;
    item.dataset.weekKey = digest.week_key;
    item.dataset.digestId = digestEntityKey(digest);
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(active));
    item.tabIndex = active ? 0 : -1;
    const title = document.createElement("h4");
    title.textContent = t("digest.week", { start: digest.window_start, end: digest.window_end });
    const meta = document.createElement("div");
    meta.className = "meta";
    const digestState = digest.body_ru
      ? `${digest.state || "unknown"} · site: ${digest.visibility || "unknown"}`
      : "not built";
    meta.textContent = `digest: ${digestState}`
      + ` · posts: ${digest.post_count}`
      + ` · cover: ${digest.image_url ? "yes" : "no"}`;
    item.append(title, meta);
    // Whose digest it is, when the list holds more than one owner's (the
    // chip of the desk queue).
    const owner = ownerChipText(digest.owner);
    if (owner) {
      const chip = document.createElement("span");
      chip.className = "chip owner-chip";
      chip.textContent = owner;
      item.appendChild(chip);
    }
    const select = () => {
      selectedDigestId = item.dataset.digestId;
      renderDigestList();
    };
    item.addEventListener("click", select);
    item.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select();
      }
    });
    digestList.appendChild(item);
  });
  renderDigestDetails(selectedDigest());
  loadDigestEvents(selectedDigestId);
}

async function loadDigests() {
  if (!isModeratorAuthorized) {
    digestWeeks = [];
    renderDigestList();
    return;
  }
  try {
    const data = await apiFetch("/api/moderation/digests");
    digestWeeks = Array.isArray(data.items) ? data.items : [];
  } catch (error) {
    digestWeeks = [];
    reportLoadFailure(error);
  }
  renderDigestList();
}

async function runExtraDigestReviewCycles() {
  const parsed = parseIntegerField(digestReviewRoundsInput.value, { min: 1, max: MAX_REVIEW_ROUNDS });
  markFieldInvalid(digestReviewRoundsInput, !parsed.ok);
  if (!parsed.ok) {
    digestReviewAgainStatus.textContent = t("reviewAgain.range", { max: MAX_REVIEW_ROUNDS });
    digestReviewAgainStatus.classList.add("is-error");
    return;
  }
  const rounds = parsed.value;
  digestReviewAgainStatus.classList.remove("is-error");
  digestReviewAgainStatus.textContent = t("reviewAgain.running", { rounds });
  await submitDigestAction("review", { rounds });
  // The digest list is reloaded by the submitter; the verdict itself is read from
  // the refreshed card, so the status line only reports what was spent.
  digestReviewAgainStatus.textContent = t("reviewAgain.digestDone", { rounds });
}

async function submitDigestAction(action, extras = null) {
  if (digestActionInFlight) return;
  if (refusedByOverview()) return;
  if (!selectedDigestKey) {
    showToast(t("digest.selectWeek"), "error");
    return;
  }
  const path = actionPaths[action] || action;
  setDigestBusy(true);
  if (action === "regenerate" || action === "regenerate_image") {
    showToast(t("digest.rebuildStarted"), "info");
  }
  try {
    if (
      action === "approve"
      || action === "publish"
      || action === "regenerate"
      || action === "regenerate_image"
      || action === "regenerate_translation"
      || action === "review"
    ) {
      if (digestEditor) await digestEditor.flushPendingCoverForDecision();
    }
    const send = () => apiFetch(
      `/api/moderation/digests/${encodeURIComponent(selectedDigestKey)}/${path}`,
      {
        method: "POST",
        body: JSON.stringify({
          request_id: `web-digest-${action}-${Date.now()}`,
          comment_text: digestComment.value || null,
          ...(extras || {}),
        }),
      },
    );
    const jobKind = DESK_JOB_KINDS[action];
    if (jobKind) await trackJob(digestJobs, "digest_" + jobKind, selectedDigestKey, send);
    else await send();
    await loadDigests();
    await loadPublicWeek(currentWeekKey);
    digestComment.value = "";
    showToast(t(I18N.ru["digest.done." + action] ? "digest.done." + action : "digest.done.default"), "success");
  } catch (error) {
    showToast(t("digest.actionFailed", { detail: error.message }), "error");
  } finally {
    setDigestBusy(false);
  }
}

// --- The day of the search by the topic's description in the queue (steps DS-3.6b, DS-3.7) ---
//
// `docs/discovery/12-topic-intake-ux.md` U2 (д), Д3; decisions R-D13 and R-D21;
// change `discovery-selection-v1`. For an owner whose posts the search by the
// topic's description writes (`live`), a day of the queue without a draft says
// what the search did, where the queue would say the day is empty: it is still
// running and the draft comes by its time; it found fewer than three suitable
// stories -- «Собрать всё равно» and «Искать заново»; it came up with no
// selection -- «Искать заново», and «Собрать черновик дня» runs a quick search.
// `GET /api/moderation/discovery/day?date=` answers in codes and numbers; the
// topic's name is the owner's own and stays text. Nothing is drawn in another
// mode, under the overview of every owner, or while the search is off on the
// service. A state, never red: red is an action that broke (guide §2.4).

// A day's search that stopped because its topic changed or waited for a check.
const LIVE_DAY_TOPIC_REASONS = new Set([
  "brief_changed", "policy_changed", "topic_not_allowed", "stale_brief_version", "not_allowed", "held_for_review",
]);

let deskLiveDayTicket = 0;
let deskLiveDayStatus = { text: "", tone: "" };

function liveDayPath(date) {
  return `/api/moderation/discovery/day?date=${encodeURIComponent(date)}`;
}

function liveDayRunPath(runId, action) {
  return `/api/moderation/discovery/runs/${encodeURIComponent(runId)}/${action}`;
}

function clearDeskLiveDay() {
  deskLiveDayTicket += 1;
  deskLiveDay = null;
  deskLiveDayStatus = { text: "", tone: "" };
}

// Called with every day the queue shows empty: the owner's day of `live`, read again.
async function loadDeskLiveDay(date) {
  clearDeskLiveDay();
  const ticket = deskLiveDayTicket;
  if (!date || !isModeratorAuthorized || ownerScopeIsAll()) return null;
  try {
    const data = await apiFetch(liveDayPath(date));
    if (ticket !== deskLiveDayTicket) return deskLiveDay;
    deskLiveDay = data && data.mode === "live" ? data : null;
  } catch (_) {
    // The search off on the service, a view of no one owner, a day that did not
    // load: the queue says what it always said.
    if (ticket === deskLiveDayTicket) deskLiveDay = null;
  }
  return deskLiveDay;
}

// "YYYY-MM-DDTHH:MM" in the service's time, as the service writes it, said as "HH:MM".
function liveDayTime(value) {
  const text = String(value || "");
  return text.length >= 16 ? text.slice(11, 16) : text;
}

function liveDayLabel(day) {
  return localizedField(day, "topic_label", "topic_label_en") || String(day.topic || "");
}

function liveDayReasonKey(reason) {
  if (!reason) return "";
  if (LIVE_DAY_TOPIC_REASONS.has(reason)) return "liveDay.reason.topic";
  if (reason === "search_limit") return "liveDay.reason.limit";
  if (reason === "no_results") return "liveDay.reason.nothing";
  if (reason === "discovery_off") return "liveDay.reason.off";
  return "";
}

// The block that stands in the queue for a day of `live` without a draft, or `null`.
function liveDayNode(day) {
  if (!day || day.mode !== "live" || day.has_draft) return null;
  const box = discoveryNode("div", "notice live-day");
  box.setAttribute("role", "status");
  if (day.state === "running") {
    const key = Number(day.attempt || 1) > 1 ? "liveDay.searching" : "liveDay.running";
    box.appendChild(discoveryNode("p", "live-day__line", t(key, { time: liveDayTime(day.generate_at_local) })));
    const running = typeof runStagesNode === "function" ? runStagesNode(day) : null;
    if (running) box.appendChild(running);
    return box;
  }
  if (day.state === "thin") {
    const found = Number(day.found || 0);
    box.appendChild(discoveryNode("p", "live-day__line", found
      ? t("liveDay.thin", { label: liveDayLabel(day), found, need: Number(day.need || 3) })
      : t("liveDay.empty", { label: liveDayLabel(day) })));
  } else if (day.state === "no_pool") {
    box.appendChild(discoveryNode("p", "live-day__line", t("liveDay.noPool")));
    const reason = liveDayReasonKey(day.reason);
    if (reason) box.appendChild(discoveryNode("p", "live-day__note", t(reason)));
    // The price of the quick search and who pays, before the click (step DS-4.3, R-D48).
    const price = typeof topUpHintText === "function" ? topUpHintText(day) : "";
    box.appendChild(discoveryNode("p", "live-day__note", price || t("liveDay.generateHint")));
  } else {
    return null;
  }
  // What the day's run did, stage by stage (step DS-4.3).
  const stages = typeof runStagesNode === "function" ? runStagesNode(day) : null;
  if (stages) box.appendChild(stages);
  const buildAnyway = day.state === "thin" && Boolean(day.can_build_anyway);
  const searchAgain = Boolean(day.can_search_again) && Boolean(day.run_id);
  if (buildAnyway || searchAgain) {
    const actions = discoveryNode("div", "live-day__actions");
    if (buildAnyway) actions.appendChild(discoveryButton(t("liveDay.buildAnyway"), "btn", () => liveDayBuildAnyway(day)));
    if (searchAgain) actions.appendChild(discoveryButton(t("liveDay.searchAgain"), "btn", () => liveDaySearchAgain(day)));
    box.appendChild(actions);
    if (buildAnyway) box.appendChild(discoveryNode("p", "live-day__note", t("liveDay.buildAnywayHint")));
    if (searchAgain) {
      const cap = day.limits && day.limits.search_again ? Number(day.limits.search_again.cap || 0) : 0;
      box.appendChild(discoveryNode("p", "live-day__note", t("liveDay.searchAgainHint", { cap })));
    }
  }
  const status = discoveryNode("p", "live-day__status", deskLiveDayStatus.text);
  // Red is an action that broke (guide §2.4).
  status.classList.toggle("is-error", deskLiveDayStatus.tone === "error");
  box.appendChild(status);
  return box;
}

// «Искать заново»: a later attempt of the day's run; the block then says the search is running.
async function liveDaySearchAgain(day) {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  setActionBusy(true);
  deskLiveDayStatus = { text: "", tone: "" };
  try {
    const data = await apiFetch(liveDayRunPath(day.run_id, "search-again"), { method: "POST" });
    if (data && data.day && data.day.mode === "live") deskLiveDay = data.day;
    showToast(t("liveDay.started"), "success");
  } catch (error) {
    deskLiveDayStatus = { text: t("liveDay.failed", { detail: error.message }), tone: "error" };
  } finally {
    setActionBusy(false);
  }
  renderQueue();
  // The release card shows the same day and buttons (step DS-4.3): it follows.
  if (typeof loadPipeline === "function") void loadPipeline();
}

// «Собрать всё равно»: the day's draft from what was found, followed like «Собрать черновик дня».
async function liveDayBuildAnyway(day) {
  if (actionInFlight) return;
  if (refusedByOverview()) return;
  generationInFlight = true;
  setActionBusy(true);
  deskLiveDayStatus = { text: "", tone: "" };
  showToast(t("desk.generateStarted"), "info");
  try {
    const data = await trackJob(
      generateJobs, "generate", "",
      () => apiFetch(liveDayRunPath(day.run_id, "build-anyway"), { method: "POST" }),
      async (job) => { selectedDraftId = (job.result && job.result.draft_id) || selectedDraftId; },
      (result) => result.post_date,
    ) || {};
    selectedDraftId = data.draft_id || selectedDraftId;
    await loadDeskDates();
    await loadPendingDrafts();
    showToast(t("liveDay.built"), "success");
  } catch (error) {
    deskLiveDayStatus = { text: t("liveDay.failed", { detail: error.message }), tone: "error" };
    renderQueue();
  } finally {
    generationInFlight = false;
    setActionBusy(false);
  }
  // The release card shows the same day and buttons (step DS-4.3): it follows.
  if (typeof loadPipeline === "function") void loadPipeline();
}

// --- The shadow's comparison on the desk (step DS-3.8b) ---------------------
//
// `docs/discovery/12-topic-intake-ux.md` U2 (е), `docs/design/material-guide.ru.md`;
// decisions R-D17, R-D18 and R-D48; change `discovery-modes-v1`. A folded section
// under «Источники» of a draft shows the owner's test mode for the draft's post
// date: `GET /api/moderation/discovery/shadow?date=` answers how the day stands
// and, once it is decided, two selections «А» and «Б» in an order drawn at
// random -- the draft's sources and those the search by the topic's description
// picked -- unnamed. The owner marks every source (2, 1, 0), then says which
// selection suits the channel better; the answer names them and gives the
// search's price. A title, a site and an excerpt come from the open web: text,
// and a link only for an `http`/`https` address. Nothing here acts on the draft
// (I-D5). Not drawn while `DISCOVERY_ENABLED` is off, for the overview of every
// owner, and for a day with nothing to compare.

// The marks of a source, best first (`docs/discovery/09-evaluation.md` §2.4).
const SHADOW_LABELS = [2, 1, 0];
// The choices between the selections, by the side they are shown on.
const SHADOW_CHOICES = ["A", "same", "B"];
// A day's search that stopped because its topic changed or waited for a check.
const SHADOW_TOPIC_REASONS = new Set([
  "brief_changed", "policy_changed", "topic_not_allowed", "stale_brief_version", "not_allowed", "held_for_review",
]);
// Refusals that only say the section is not for this view.
const SHADOW_QUIET_CODES = new Set(["discovery_disabled", "owner_required"]);
// Refusals that say the comparison moved on meanwhile: it is read again.
const SHADOW_STALE_CODES = new Set(["shadow_rated", "shadow_unmarked", "shadow_not_rateable", "not_found"]);

const deskShadowPanel = document.getElementById("deskShadowPanel");
const deskShadow = document.getElementById("deskShadow");
const deskShadowStatus = document.getElementById("deskShadowStatus");

let shadowContext = null;
let shadowTicket = 0;

function shadowPath(suffix) {
  return `/api/moderation/discovery/shadow${suffix || ""}`;
}

function shadowDayPath(date) {
  return `${shadowPath()}?date=${encodeURIComponent(date)}`;
}

// A price the service writes in roubles to the kopeck ("2.40"), as the reader's language writes a sum.
function shadowRub(value) {
  const amount = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(amount)) return String(value || "");
  try {
    return new Intl.NumberFormat(dateLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount);
  } catch (_) {
    return amount.toFixed(2);
  }
}

function shadowFailedKey(reason) {
  if (reason === "discovery_off") return "shadow.failedOff";
  if (SHADOW_TOPIC_REASONS.has(reason)) return "shadow.failedTopic";
  return "shadow.failed";
}

function shadowOriginText(origin) {
  return t(origin === "v1" ? "shadow.originV1" : "shadow.originV2");
}

// «Подбор А» while blind; «Подбор А — источники черновика дня…» once rated; one list alone says whose it is.
function shadowListTitle(entry) {
  if (!entry.side) return t("shadow.listSingle");
  const side = t(`shadow.side.${entry.side}`);
  return entry.origin ? t("shadow.listNamed", { side, origin: shadowOriginText(entry.origin) }) : t("shadow.list", { side });
}

function hideShadow() {
  shadowContext = null;
  if (!deskShadowPanel) return;
  deskShadowPanel.classList.add("hidden");
  deskShadow.replaceChildren();
  deskShadowStatus.textContent = "";
  deskShadowStatus.classList.remove("is-error");
  setExpansionState("deskShadowState", "");
}

// Called with every draft the desk shows: its post date's comparison, read again.
async function loadShadow(draft) {
  if (!deskShadowPanel) return;
  const date = draft && draft.scheduled_post_date ? String(draft.scheduled_post_date) : "";
  shadowTicket += 1;
  const ticket = shadowTicket;
  if (!date || !isModeratorAuthorized || ownerScopeIsAll()) {
    hideShadow();
    return;
  }
  try {
    const data = await apiFetch(shadowDayPath(date));
    if (ticket !== shadowTicket) return;
    shadowContext = { date, data, busy: false, status: "", statusTone: "", focusNodes: new Map() };
  } catch (error) {
    if (ticket !== shadowTicket) return;
    if (error && (error.status === 401 || SHADOW_QUIET_CODES.has(error.code))) {
      hideShadow();
      return;
    }
    shadowContext = {
      date, data: null, busy: false, status: t("shadow.loadFailed", { detail: error.message }), statusTone: "error",
      focusNodes: new Map(),
    };
  }
  renderShadow();
}

function renderShadow() {
  if (!deskShadowPanel) return;
  const context = shadowContext;
  const data = context && context.data;
  if (!context || (data && (data.state === "none" || (!data.comparison && ["open", "rated", "single"].includes(data.state))))) {
    hideShadow();
    return;
  }
  deskShadowPanel.classList.remove("hidden");
  context.focusNodes = new Map();
  deskShadow.replaceChildren();
  deskShadowStatus.textContent = context.status || "";
  // Red is a comparison that did not load or an action that broke (guide §2.4).
  deskShadowStatus.classList.toggle("is-error", context.statusTone === "error");
  if (!data) {
    setExpansionState("deskShadowState", t("shadow.stateLoadFailed"), "error");
    return;
  }
  if (data.state === "running" || data.state === "pending") {
    const running = data.state === "running";
    deskShadow.appendChild(discoveryNode("p", "shadow-line", t(running ? "shadow.running" : "shadow.pending")));
    setExpansionState("deskShadowState", t(running ? "shadow.stateRunning" : "shadow.statePending"));
    return;
  }
  if (data.state === "failed") {
    deskShadow.appendChild(discoveryNode("p", "shadow-line", t(shadowFailedKey(data.reason))));
    setExpansionState("deskShadowState", t("shadow.stateFailed"));
    return;
  }
  renderShadowComparison(context, data);
}

function renderShadowComparison(context, data) {
  const comparison = data.comparison;
  const state = data.state;
  const marks = comparison.marks || { done: 0, total: 0 };
  const lede = state === "single" ? "shadow.single" : state === "rated" ? "shadow.ledeRated" : "shadow.lede";
  deskShadow.appendChild(discoveryNode("p", "shadow-line", t(lede)));
  if (state !== "rated") deskShadow.appendChild(discoveryNode("p", "shadow-note", t("shadow.labelHint")));
  const lists = discoveryNode("div", "shadow-lists");
  (comparison.lists || []).forEach((entry) => lists.appendChild(shadowListNode(context, comparison, entry, state)));
  deskShadow.appendChild(lists);
  deskShadow.appendChild(discoveryNode("p", "shadow-line", t("shadow.progress", { done: marks.done, total: marks.total })));
  if (state === "open") deskShadow.appendChild(shadowRatingNode(context, comparison));
  if (state === "rated" && comparison.rating) {
    deskShadow.appendChild(discoveryNode("p", "shadow-line shadow-rated", t("shadow.ratedLine", {
      choice: t(`shadow.choice.${comparison.rating.choice}`), date: formatPlanStamp(comparison.rating.at),
    })));
  }
  // R-D48: the price comes with the names, after the rating -- or once one list alone is marked.
  if (data.price) deskShadow.appendChild(shadowPriceNode(data.price));
  if (state === "rated") setExpansionState("deskShadowState", t("shadow.stateRated"));
  else if (comparison.can_rate) setExpansionState("deskShadowState", t("shadow.stateToRate"), "attention");
  else {
    setExpansionState(
      "deskShadowState",
      t("shadow.stateToMark", { done: marks.done, total: marks.total }),
      marks.done < marks.total ? "attention" : "",
    );
  }
}

function shadowListNode(context, comparison, entry, state) {
  const section = discoveryNode("section", "shadow-list");
  section.appendChild(discoveryNode("h4", "shadow-list__title", shadowListTitle(entry)));
  const sources = entry.sources || [];
  if (!sources.length) {
    section.appendChild(discoveryNode("p", "discovery-item__meta", t("shadow.listEmpty")));
    return section;
  }
  const list = discoveryNode("ol", "shadow-sources");
  sources.forEach((source) => list.appendChild(shadowSourceNode(context, comparison, source, state)));
  section.appendChild(list);
  return section;
}

// A title of the open web: a link in a new tab only when its address is `http`/`https`.
function shadowLink(url, text) {
  const href = safeExternalHref(url);
  if (!href) return discoveryNode("span", "shadow-source__title", text);
  const link = discoveryNode("a", "shadow-source__title", text);
  link.setAttribute("href", href);
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  link.appendChild(discoveryNode("span", "shadow-new-tab", ` ${t("shadow.newTab")}`));
  return link;
}

function shadowSourceNode(context, comparison, source, state) {
  const title = String(source.title || "") || String(source.url || "");
  const item = discoveryNode("li", "discovery-item shadow-source");
  item.appendChild(shadowLink(source.url, title));
  item.appendChild(discoveryNode("p", "discovery-item__meta", String(source.host || "")));
  if (source.excerpt) item.appendChild(discoveryNode("p", "discovery-item__meta shadow-source__excerpt", String(source.excerpt)));
  // The marks stay on screen after the rating, fixed: they are not changed once the names are seen.
  const editable = (state === "open" || state === "single") && !context.busy;
  const group = discoveryNode("div", "shadow-marks");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", t("shadow.markGroup", { title }));
  SHADOW_LABELS.forEach((label) => {
    const key = `${source.id}:${label}`;
    const chip = discoveryButton(t(`shadow.label.${label}`), "md-chip md-chip--filter", () => {
      void markShadowSource(comparison, source, label, key);
    });
    chip.setAttribute("aria-pressed", source.label === label ? "true" : "false");
    chip.disabled = !editable;
    context.focusNodes.set(key, chip);
    group.appendChild(chip);
  });
  item.appendChild(group);
  return item;
}

function shadowRatingNode(context, comparison) {
  const box = discoveryNode("div", "shadow-rating");
  box.appendChild(discoveryNode("p", "shadow-rating__question", t("shadow.question")));
  const row = discoveryNode("div", "discovery-item__actions shadow-rating__choices");
  SHADOW_CHOICES.forEach((choice) => {
    const button = discoveryButton(t(`shadow.choice.${choice}`), "btn", () => {
      void rateShadow(comparison, choice);
    });
    button.disabled = !comparison.can_rate || context.busy;
    row.appendChild(button);
  });
  box.appendChild(row);
  if (!comparison.can_rate) box.appendChild(discoveryNode("p", "discovery-item__meta", t("shadow.rateLocked")));
  return box;
}

function shadowPriceNode(price) {
  const box = discoveryNode("div", "shadow-price");
  box.appendChild(discoveryNode("p", "shadow-line", price.measured ? t("shadow.price", { price: shadowRub(price.rub) }) : t("shadow.priceUnknown")));
  box.appendChild(discoveryNode("p", "discovery-item__meta", t(price.payer === "owner" ? "shadow.pricePayerOwner" : "shadow.pricePayerPlatform")));
  box.appendChild(discoveryNode("p", "discovery-item__meta", t("shadow.priceParts")));
  return box;
}

// A mark goes out at once; pressing the chosen mark again clears it.
async function markShadowSource(comparison, source, label, focusKey) {
  const context = shadowContext;
  if (!context || context.busy) return;
  const next = source.label === label ? null : label;
  await runShadowAction(
    context,
    () => apiFetch(shadowPath(`/${comparison.id}/sources/${source.id}`), { method: "PUT", body: JSON.stringify({ label: next }) }),
    "shadow.saved",
    focusKey,
  );
}

// The rating is given once and fixes the marks: the browser asks first, «Отмена» sends nothing.
async function rateShadow(comparison, choice) {
  const context = shadowContext;
  if (!context || context.busy || !comparison.can_rate) return;
  if (!window.confirm(t("shadow.rateConfirm", { choice: t(`shadow.choice.${choice}`) }))) return;
  await runShadowAction(
    context,
    () => apiFetch(shadowPath(`/${comparison.id}/rating`), { method: "POST", body: JSON.stringify({ choice }) }),
    "shadow.ratedSaved",
    "",
  );
}

async function runShadowAction(context, request, doneKey, focusKey) {
  context.busy = true;
  context.status = t("shadow.saving");
  context.statusTone = "";
  renderShadow();
  try {
    const data = await request();
    if (shadowContext !== context) return;
    context.data = data;
    context.status = t(doneKey);
  } catch (error) {
    if (shadowContext !== context) return;
    context.status = t("shadow.actionFailed", { detail: error.message });
    context.statusTone = "error";
    if (error && SHADOW_STALE_CODES.has(error.code)) {
      try {
        context.data = await apiFetch(shadowDayPath(context.date));
      } catch (_) {
        // The line says what broke; the section keeps what it showed.
      }
    }
  } finally {
    if (shadowContext === context) {
      context.busy = false;
      renderShadow();
      const node = focusKey ? context.focusNodes.get(focusKey) : null;
      if (node) node.focus();
    }
  }
}

// --- The sources of a draft of the search (step DS-4.2) ---------------------
//
// `docs/discovery/12-topic-intake-ux.md` U2 (г), `docs/design/material-guide.ru.md`;
// decision R-D24; FB-01 ... FB-09 of `docs/discovery/02-product.md`; change
// `discovery-feedback-v1`. A draft the search by the topic's description wrote
// carries `discovery` (`app/discovery/feedback.py`): for each source, the
// site, how old the news is, its language, how many more the search found on
// the same story, «Почему» from the ranking's codes and the brief's own words,
// the catalogue's word on the site and the owner's mark. «Источники» of such a
// draft draws them under each headline and offers «Не по теме…» (six reasons;
// «Другое…» takes the owner's words), «Исключить сайт…» (the topic or the
// whole niche, confirmed first), «Добавить в каталог» for a site outside the
// topic's catalogue, and «Перегенерировать без них» once something is marked.
// A headline, a site and the owner's words stay text; a link is an
// `http`/`https` address alone, in a new tab. A draft without `discovery`
// keeps the plain list. Under the overview of every owner nothing is offered.
// Red is an action that broke (guide §2.4).

// The reasons of «Не по теме…» as the service takes them, in the menu's order (FB-03).
const SOURCE_REASONS = ["off_topic", "outdated", "advertising", "duplicate", "unreliable", "other"];
const SOURCE_REASON_OTHER = "other";
// «Другое…»: the owner's words, as many as the service keeps.
const SOURCE_NOTE_MAX = 200;
// The signals of «Почему» and the grades the console has words for.
const SOURCE_SIGNALS = ["first_hand", "fresh", "top_up", "language_filled"];
const SOURCE_GRADES = ["main", "on_topic", "model_unavailable"];
// R-D24: from this many marks on its site, the site is lower in the owner's selection.
const SOURCE_TRUST_MARKS = 6;
// Refusals that say the draft moved on meanwhile: the desk is read again.
const SOURCE_STALE_CODES = new Set([
  "not_found", "discovery_not_live", "discovery_not_pool_draft", "discovery_nothing_marked", "discovery_pool_gone",
]);

// The section of the draft on screen: the draft, its sources, what is open, whether an action is going.
let draftSourcesContext = null;
let draftSourcesFormSeq = 0;

function draftSourcesPath(draftId, suffix) {
  return `/api/moderation/discovery/drafts/${encodeURIComponent(draftId)}/${suffix}`;
}

// Called with every draft the desk shows, after its plain list is drawn: a draft of the search gets its own.
function renderDraftSources(draft) {
  const container = document.getElementById("draftSources");
  if (!container) return;
  const discovery = draft && draft.discovery && Array.isArray(draft.discovery.sources) ? draft.discovery : null;
  if (!discovery) {
    draftSourcesContext = null;
    container.removeAttribute("data-marked");
    return;
  }
  const kept = draftSourcesContext && draftSourcesContext.draftId === draft.draft_id ? draftSourcesContext : null;
  draftSourcesContext = {
    draftId: draft.draft_id,
    draft,
    discovery,
    busy: kept ? kept.busy : false,
    focusNodes: new Map(),
    menu: null,
  };
  drawDraftSources();
}

function draftSourcesActionsOff(context) {
  return Boolean(context.busy || actionInFlight || ownerScopeIsAll());
}

function drawDraftSources() {
  const context = draftSourcesContext;
  const container = document.getElementById("draftSources");
  if (!context || !container) return;
  const { draft, discovery } = context;
  context.focusNodes = new Map();
  context.menu = null;
  container.classList.add("sources-block");
  container.replaceChildren();
  if (!discovery.pool) container.appendChild(discoveryNode("p", "feedback-note", t("deskSources.poolGone")));
  const byUrl = new Map(discovery.sources.map((source) => [String(source.url || ""), source]));
  const links = uniqueSourceLinks(Array.isArray(draft.source_links) ? draft.source_links : []);
  const items = links.map((link) => feedbackSourceItem(context, link, byUrl.get(String((link && link.url) || "").trim()) || null));
  const list = discoveryNode("ol", "sources feedback-sources");
  items.slice(0, VISIBLE_SOURCE_LIMIT).forEach((item) => list.appendChild(item));
  container.appendChild(list);
  const hidden = items.slice(VISIBLE_SOURCE_LIMIT);
  if (hidden.length) {
    const details = discoveryNode("details", "sources-more");
    details.appendChild(discoveryNode("summary", "", formatMoreSourcesLabel(hidden.length)));
    const rest = discoveryNode("ol", "sources feedback-sources");
    rest.start = VISIBLE_SOURCE_LIMIT + 1;
    hidden.forEach((item) => rest.appendChild(item));
    details.appendChild(rest);
    container.appendChild(details);
  }
  const marked = Number(discovery.marked || 0);
  container.setAttribute("data-marked", String(marked));
  if (marked > 0) {
    const notice = discoveryNode("div", "feedback-marked");
    notice.appendChild(discoveryNode("p", "feedback-marked__text", t("deskSources.markedNotice", { count: marked })));
    if (discovery.can_regenerate_without) {
      const button = discoveryButton(t("deskSources.regenerateWithout"), "btn tonal", () => regenerateWithoutMarked(context));
      button.disabled = draftSourcesActionsOff(context);
      context.focusNodes.set("regenerate", button);
      notice.appendChild(button);
    }
    container.appendChild(notice);
  }
}

// A headline of the open web: a link in a new tab only when its address is `http`/`https`.
function feedbackSourceLink(url, text) {
  const href = safeExternalHref(url);
  if (!href) return discoveryNode("span", "feedback-source__title", text);
  const link = discoveryNode("a", "feedback-source__title", text);
  link.setAttribute("href", href);
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  link.appendChild(discoveryNode("span", "feedback-new-tab", ` ${t("deskSources.newTab")}`));
  return link;
}

function feedbackAgeText(hours) {
  const value = Number(hours);
  if (hours === null || hours === undefined || hours === "" || !Number.isFinite(value)) return t("deskSources.ageUnknown");
  const whole = Math.max(0, Math.floor(value));
  if (whole < 1) return t("deskSources.ageNow");
  if (whole < 48) return t("deskSources.ageHours", { count: whole });
  return t("deskSources.ageDays", { count: Math.floor(whole / 24) });
}

// «домен · давность · язык», and «старше N ч» for a source past the owner's window.
function feedbackMetaText(source, discovery) {
  const parts = [];
  if (source.host) parts.push(String(source.host));
  if (discovery.pool) parts.push(feedbackAgeText(source.age_hours));
  if (source.language) parts.push(String(source.language).toUpperCase());
  if (source.why && source.why.window_extended) parts.push(t("deskSources.older", { hours: Number(discovery.window_hours || 48) }));
  return parts.join(" · ");
}

function feedbackPlural(prefix, count) {
  let category = "many";
  try {
    category = new Intl.PluralRules(dateLocale()).select(count);
  } catch (error) { /* no Intl.PluralRules: keep the generic plural */ }
  return t(`${prefix}.${category === "one" ? "one" : category === "few" ? "few" : "many"}`, { count });
}

// «Почему»: the brief's aspect (or the grade in words), then a signal or two -- never a number of the formula.
function feedbackWhyText(why) {
  if (!why) return "";
  const parts = [];
  const aspect = why.aspect ? localizedField(why.aspect, "ru", "en") : "";
  if (aspect) parts.push(aspect);
  else if (SOURCE_GRADES.includes(why.grade)) parts.push(t(`deskSources.grade.${why.grade}`));
  (Array.isArray(why.signals) ? why.signals : [])
    .filter((signal) => SOURCE_SIGNALS.includes(signal))
    .slice(0, 2)
    .forEach((signal) => parts.push(t(`deskSources.signal.${signal}`)));
  return parts.length ? t("deskSources.why", { reasons: parts.join(" · ") }) : "";
}

function feedbackMarkText(mark) {
  const reason = SOURCE_REASONS.includes(mark.reason) ? t(`deskSources.reasonShort.${mark.reason}`) : String(mark.reason || "");
  return mark.note ? t("deskSources.markedNote", { reason, note: String(mark.note) }) : t("deskSources.marked", { reason });
}

// A text button of a source, named with its item for a screen reader; its key brings the focus back after a redraw.
function feedbackButton(context, key, label, name, onClick) {
  const button = discoveryButton(label, "auth-link", onClick);
  button.setAttribute("aria-label", name);
  button.disabled = draftSourcesActionsOff(context);
  context.focusNodes.set(key, button);
  return button;
}

function feedbackSourceItem(context, link, source) {
  const item = discoveryNode("li", "feedback-source");
  const { href, title, note } = localizedSourceLink(link);
  const name = title || href;
  item.appendChild(feedbackSourceLink(href, name));
  if (note) {
    const badge = discoveryNode("span", "source-note", t(note));
    badge.title = t("sources.russianOriginalHint");
    item.appendChild(badge);
  }
  if (!source) return item;
  const meta = feedbackMetaText(source, context.discovery);
  if (meta) item.appendChild(discoveryNode("p", "feedback-source__meta", meta));
  const story = Number(source.story_more || 0);
  if (story > 0) item.appendChild(discoveryNode("p", "feedback-source__meta", feedbackPlural("deskSources.story", story)));
  const why = feedbackWhyText(source.why);
  if (why) item.appendChild(discoveryNode("p", "feedback-source__why", why));
  const lowered = Number(source.site_marks || 0);
  if (lowered >= SOURCE_TRUST_MARKS) {
    item.appendChild(discoveryNode("p", "feedback-source__meta", t("deskSources.siteLowered", { count: lowered })));
  }
  item.appendChild(feedbackActions(context, item, source, name));
  return item;
}

function feedbackActions(context, item, source, name) {
  const actions = discoveryNode("div", "feedback-source__actions");
  const url = String(source.url || "");
  const host = String(source.host || "");
  if (source.mark) {
    actions.appendChild(discoveryNode("span", "feedback-mark", feedbackMarkText(source.mark)));
    actions.appendChild(feedbackButton(
      context, `unmark:${url}`, t("deskSources.unmark"), t("deskSources.unmarkFor", { title: name }),
      () => withdrawSourceMark(context, source),
    ));
  } else {
    actions.appendChild(feedbackReasonMenu(context, item, source, name));
  }
  if (source.site_excluded) {
    actions.appendChild(discoveryNode("span", "feedback-excluded", t("deskSources.excluded")));
  } else {
    actions.appendChild(feedbackButton(
      context, `exclude:${url}`, t("deskSources.exclude"), t("deskSources.excludeFor", { host }),
      () => openExcludePanel(context, item, source),
    ));
    if (source.catalog === "out") {
      actions.appendChild(discoveryNode("span", "feedback-off-catalog", t("deskSources.offCatalog")));
      actions.appendChild(feedbackButton(
        context, `catalog:${url}`, t("deskSources.addCatalog"), t("deskSources.addCatalogFor", { host }),
        () => addSourceToCatalog(context, source),
      ));
    }
  }
  return actions;
}

// «Не по теме…»: a menu of the six reasons under its button -- arrows, `Esc`, closed by a choice or by leaving it.
function feedbackReasonMenu(context, item, source, name) {
  const anchor = discoveryNode("div", "md-menu-anchor feedback-menu");
  const url = String(source.url || "");
  const menu = discoveryNode("ul", "md-menu");
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", t("deskSources.reasons"));
  menu.hidden = true;
  const button = feedbackButton(context, `menu:${url}`, t("deskSources.offTopic"), t("deskSources.offTopicFor", { title: name }), () => {
    if (menu.hidden) openReasonMenu(context, button, menu);
    else closeReasonMenu(context, true);
  });
  button.setAttribute("aria-haspopup", "menu");
  button.setAttribute("aria-expanded", "false");
  SOURCE_REASONS.forEach((reason) => {
    const row = discoveryNode("li", "");
    row.setAttribute("role", "none");
    const choice = discoveryButton(t(`deskSources.reason.${reason}`), "md-menu__item", () => {
      closeReasonMenu(context, false);
      if (reason === SOURCE_REASON_OTHER) openOtherPanel(context, item, source);
      else void markSource(context, source, reason, null);
    });
    choice.setAttribute("role", "menuitem");
    row.appendChild(choice);
    menu.appendChild(row);
  });
  menu.addEventListener("keydown", (event) => reasonMenuKey(context, event, button, menu));
  anchor.addEventListener("focusout", (event) => {
    const next = event.relatedTarget;
    if (context.menu && context.menu.menu === menu && !(next && typeof anchor.contains === "function" && anchor.contains(next))) {
      closeReasonMenu(context, false);
    }
  });
  anchor.append(button, menu);
  return anchor;
}

function reasonMenuItems(menu) {
  return Array.from(menu.querySelectorAll('[role="menuitem"]'));
}

function openReasonMenu(context, button, menu) {
  closeReasonMenu(context, false);
  menu.hidden = false;
  button.setAttribute("aria-expanded", "true");
  context.menu = { button, menu };
  // Low on the screen -- a phone, the last sources -- the menu opens upwards when that side
  // has more room, as `setupMenu`'s menus do (guide §7.11).
  menu.classList.remove("is-above");
  if (typeof button.getBoundingClientRect === "function") {
    const anchor = button.getBoundingClientRect();
    const roomBelow = window.innerHeight - anchor.bottom - FLOATING_GAP;
    const roomAbove = anchor.top - FLOATING_GAP;
    menu.classList.toggle("is-above", menu.offsetHeight > roomBelow && roomAbove > roomBelow);
  }
  const first = reasonMenuItems(menu)[0];
  if (first) first.focus();
}

function closeReasonMenu(context, focusButton) {
  const open = context && context.menu;
  if (!open) return;
  context.menu = null;
  open.menu.hidden = true;
  open.button.setAttribute("aria-expanded", "false");
  if (focusButton) open.button.focus();
}

function reasonMenuKey(context, event, button, menu) {
  const list = reasonMenuItems(menu);
  const index = list.indexOf(document.activeElement);
  if (event.key === "Escape") {
    event.preventDefault();
    closeReasonMenu(context, true);
  } else if (event.key === "ArrowDown") {
    event.preventDefault();
    (list[index + 1] || list[0])?.focus();
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    (list[index - 1] || list[list.length - 1])?.focus();
  } else if (event.key === "Home") {
    event.preventDefault();
    list[0]?.focus();
  } else if (event.key === "End") {
    event.preventDefault();
    list[list.length - 1]?.focus();
  }
}

// One panel at a time under a source: «Другое…» and its words, or the confirmation of «Исключить сайт…».
function closeSourcePanels(item) {
  Array.from(item.querySelectorAll(".feedback-panel")).forEach((panel) => panel.remove());
}

function feedbackPanelActions(cancelLabel, confirmLabel, onCancel, onConfirm) {
  const row = discoveryNode("div", "feedback-panel__actions");
  row.append(discoveryButton(cancelLabel, "auth-link", onCancel), discoveryButton(confirmLabel, "btn", onConfirm));
  return row;
}

function openOtherPanel(context, item, source) {
  closeSourcePanels(item);
  draftSourcesFormSeq += 1;
  const id = `feedbackOther${draftSourcesFormSeq}`;
  const panel = discoveryNode("div", "feedback-panel");
  const label = discoveryNode("label", "feedback-panel__label", t("deskSources.otherField"));
  label.setAttribute("for", id);
  const input = discoveryNode("input", "auth-input feedback-panel__input");
  input.id = id;
  input.type = "text";
  input.maxLength = SOURCE_NOTE_MAX;
  input.setAttribute("maxlength", String(SOURCE_NOTE_MAX));
  input.setAttribute("aria-describedby", `${id}Hint`);
  const hint = discoveryNode("p", "feedback-panel__hint", t("deskSources.otherHint", { max: SOURCE_NOTE_MAX }));
  hint.id = `${id}Hint`;
  const close = () => {
    panel.remove();
    const back = context.focusNodes.get(`menu:${String(source.url || "")}`);
    if (back) back.focus();
  };
  panel.append(label, input, hint, feedbackPanelActions(t("deskSources.cancel"), t("deskSources.otherSave"), close, () => {
    void markSource(context, source, SOURCE_REASON_OTHER, String(input.value || "").trim().slice(0, SOURCE_NOTE_MAX) || null);
  }));
  item.appendChild(panel);
  input.focus();
}

function openExcludePanel(context, item, source) {
  closeSourcePanels(item);
  draftSourcesFormSeq += 1;
  const name = `feedbackScope${draftSourcesFormSeq}`;
  const host = String(source.host || "");
  const panel = discoveryNode("div", "feedback-panel");
  panel.setAttribute("role", "group");
  panel.setAttribute("aria-label", t("deskSources.excludeTitle", { host }));
  const heading = discoveryNode("p", "feedback-panel__title", t("deskSources.excludeTitle", { host }));
  heading.setAttribute("tabindex", "-1");
  panel.appendChild(heading);
  panel.appendChild(discoveryNode("p", "feedback-panel__text", t("deskSources.excludeText")));
  const scope = discoveryNode("fieldset", "feedback-panel__scope");
  scope.appendChild(discoveryNode("legend", "feedback-panel__label", t("deskSources.excludeScope")));
  const label = localizedField(context.draft, "topic_label", "topic_label_en") || String(context.discovery.topic || "");
  const choices = [["topic", t("deskSources.excludeTopic", { label })], ["niche", t("deskSources.excludeNiche")]].map(([value, text]) => {
    const row = discoveryNode("label", "feedback-panel__choice");
    const radio = discoveryNode("input", "");
    radio.type = "radio";
    radio.name = name;
    radio.value = value;
    radio.checked = value === "topic";
    row.append(radio, discoveryNode("span", "", text));
    scope.appendChild(row);
    return radio;
  });
  panel.appendChild(scope);
  const close = () => {
    panel.remove();
    const back = context.focusNodes.get(`exclude:${String(source.url || "")}`);
    if (back) back.focus();
  };
  panel.appendChild(feedbackPanelActions(t("deskSources.cancel"), t("deskSources.excludeConfirm"), close, () => {
    const chosen = choices.find((radio) => radio.checked);
    void excludeSourceSite(context, source, chosen ? chosen.value : "topic");
  }));
  item.appendChild(panel);
  heading.focus();
}

function applyDraftSources(context, discovery) {
  context.discovery = discovery;
  context.draft.discovery = discovery;
  const listed = pendingDrafts.find((item) => item.draft_id === context.draftId);
  if (listed && listed !== context.draft) listed.discovery = discovery;
}

// An action on a source: the answer is the draft's sources as the desk reads them now.
async function runSourceAction(context, request, focusKey, done) {
  if (!context || context.busy) return;
  if (refusedByOverview()) return;
  context.busy = true;
  drawDraftSources();
  try {
    const data = await request();
    if (draftSourcesContext !== context) return;
    if (data && data.discovery) applyDraftSources(context, data.discovery);
    const text = done ? done(data || {}) : "";
    if (text) showToast(text, "success");
  } catch (error) {
    if (draftSourcesContext !== context) return;
    showToast(t("deskSources.failed", { detail: error.message }), "error");
    if (error && SOURCE_STALE_CODES.has(error.code) && typeof loadPendingDrafts === "function") void loadPendingDrafts();
  } finally {
    if (draftSourcesContext === context) {
      context.busy = false;
      drawDraftSources();
      const node = focusKey ? context.focusNodes.get(focusKey) : null;
      if (node) node.focus();
    }
  }
}

function markSource(context, source, reason, note) {
  const url = String(source.url || "");
  return runSourceAction(
    context,
    () => apiFetch(draftSourcesPath(context.draftId, "marks"), { method: "POST", body: JSON.stringify({ url, reason, note }) }),
    `unmark:${url}`,
    () => t("deskSources.saved"),
  );
}

function withdrawSourceMark(context, source) {
  const url = String(source.url || "");
  if (!source.mark) return Promise.resolve();
  return runSourceAction(
    context,
    () => apiFetch(draftSourcesPath(context.draftId, `marks/${encodeURIComponent(source.mark.id)}`), { method: "DELETE" }),
    `menu:${url}`,
    () => t("deskSources.unmarked"),
  );
}

function excludeSourceSite(context, source, scope) {
  const url = String(source.url || "");
  return runSourceAction(
    context,
    () => apiFetch(draftSourcesPath(context.draftId, "excluded"), { method: "POST", body: JSON.stringify({ url, scope }) }),
    `menu:${url}`,
    (data) => t("deskSources.excludedDone", { host: String(data.site || source.host || "") }),
  );
}

function addSourceToCatalog(context, source) {
  const url = String(source.url || "");
  return runSourceAction(
    context,
    () => apiFetch(draftSourcesPath(context.draftId, "catalog"), { method: "POST", body: JSON.stringify({ url }) }),
    `menu:${url}`,
    (data) => t(data.added ? "deskSources.addedDone" : "deskSources.alreadyInCatalog", { host: String(data.site || source.host || "") }),
  );
}

// «Перегенерировать без них»: a new version from the same day's search, followed like «Перегенерировать».
async function regenerateWithoutMarked(context) {
  if (!context || context.busy || actionInFlight) return;
  if (refusedByOverview()) return;
  if (!window.confirm(t("deskSources.regenerateConfirm"))) return;
  setActionBusy(true);
  try {
    const send = () => apiFetch(draftSourcesPath(context.draftId, "regenerate"), {
      method: "POST",
      body: JSON.stringify({ request_id: `web-regenerate-without-${Date.now()}` }),
    });
    const data = await trackJob(deskJobs, "regenerate", context.draftId, send, async (job) => {
      if (job.result && job.result.draft_id) selectedDraftId = job.result.draft_id;
    });
    if (data && data.effective_draft_id) selectedDraftId = data.effective_draft_id;
    await loadDeskDates();
    await loadPendingDrafts();
    showToast(t("deskSources.regenerated"), "success");
  } catch (error) {
    showToast(t("deskSources.failed", { detail: error.message }), "error");
  } finally {
    setActionBusy(false);
  }
}

// --- Level P: the administrator's check of a doubtful match of a name (step DS-4.4b) -------------
//
// `docs/discovery/07-topic-policy.md` §6 finds a name in a text «с ручной
// проверкой спорных совпадений администратором». A card says why «Одобрить»
// waits -- an excluded source, a doubtful match -- to whoever reads it, and
// names nobody: the moderator gets the count of `level_p`. The administrator
// also gets the matches -- the entry of the register, where and how the text
// names it, an excerpt -- and the two answers, «Это он/она — поставить пометку»
// and «Совпадение имён — без пометки»: on the card of the material
// (`GET`/`POST /api/moderation/mentions/{kind}/{key}`, the desk's `?owner=`) and
// in the queue of the desk's side panel, every owner's
// (`GET /api/admin/discovery/mentions`, the material's own `?owner=`). The
// overview of every owner decides nothing. A name, an excerpt and a headline
// are text nodes only.

const MENTION_KINDS = new Set(["extremist", "liquidated", "terrorist", "foreign_agent", "undesirable"]);
const MENTION_PLACES = new Set(["text_ru", "text_en", "source", "version"]);
const MENTION_DECISIONS = [
  ["mark", "mentions.mark", "btn tonal"],
  ["dismiss", "mentions.dismiss", "btn"],
];
const LEVEL_P_TARGETS = {
  post: { note: "deskLevelPNote", mentions: "deskLevelPMentions" },
  digest: { note: "digestLevelPNote", mentions: "digestLevelPMentions" },
};

let mentionDecisionInFlight = false;
const levelPTickets = { post: 0, digest: 0 };
let mentionsQueueTicket = 0;

function mentionPath(kind, key, owner) {
  const path = `/api/moderation/mentions/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`;
  return owner ? `${path}?owner=${encodeURIComponent(owner)}` : path;
}

function levelPNoteText(levelP) {
  if (!levelP) return "";
  const parts = [];
  const excluded = Array.isArray(levelP.excluded_sources) ? levelP.excluded_sources.length : 0;
  if (excluded) parts.push(t("levelP.sourcesExcluded", { count: excluded }));
  const pending = Number(levelP.mentions_pending) || 0;
  if (pending) parts.push(t("levelP.mentionsPending", { count: pending }));
  return parts.join(" ");
}

// The registers of `app/discovery/policy/content/sources.py`, by code.
const MENTION_REGISTERS = new Set([
  "extremist_orgs", "extremist_materials", "undesirable", "foreign_agents", "cbr_warning", "terrorist_orgs",
  "piracy", "manual",
]);

function mentionRegisterText(code) {
  return MENTION_REGISTERS.has(code) ? t(`mentions.register.${code}`) : String(code || "");
}

function mentionKindText(kind) {
  return MENTION_KINDS.has(kind) ? t(`mentions.kind.${kind}`) : String(kind || "");
}

// The excerpt with the words the match found marked: text nodes and a `<mark>`.
function mentionExcerpt(place) {
  const line = document.createElement("p");
  line.className = "level-p-mention__place";
  const where = document.createElement("span");
  where.className = "level-p-mention__where";
  where.textContent = t(`mentions.where.${MENTION_PLACES.has(place.where) ? place.where : "text_ru"}`);
  line.append(where, " ");
  const excerpt = String(place.excerpt || "");
  const found = String(place.found || "");
  const at = found ? excerpt.indexOf(found) : -1;
  if (at < 0) {
    line.append(excerpt);
    return line;
  }
  const marked = document.createElement("mark");
  marked.textContent = found;
  line.append(excerpt.slice(0, at), marked, excerpt.slice(at + found.length));
  return line;
}

function mentionStatusText(mention) {
  if (mention.pending || !mention.decision) return t("mentions.pending");
  // The service writes naive UTC; the reader's clock shows it.
  const at = String(mention.decided_at || "");
  const utc = at && !/[zZ]$|[+-]\d{2}:?\d{2}$/.test(at) ? `${at}Z` : at;
  return t(mention.decision === "mark" ? "mentions.decidedMark" : "mentions.decidedDismiss", {
    by: mention.decided_by || "n/a",
    date: utc ? formatDate(utc) : "n/a",
  });
}

// One material's matches, each with its two answers. `owner` -- the account a
// decision goes out under (`?owner=`): the material's own from the queue,
// none on a card, which rides the desk's scope.
function renderMentionEntries(container, item, owner, onDecided) {
  container.replaceChildren();
  const readOnly = ownerScopeIsAll();
  (Array.isArray(item.mentions) ? item.mentions : []).forEach((mention) => {
    const block = document.createElement("div");
    block.className = "level-p-mention";
    const entry = document.createElement("p");
    entry.className = "level-p-mention__entry";
    entry.textContent = t("mentions.entry", { name: mention.name || "", kind: mentionKindText(mention.kind) });
    block.appendChild(entry);
    (Array.isArray(mention.places) ? mention.places : []).forEach((place) => block.appendChild(mentionExcerpt(place)));
    const status = document.createElement("p");
    status.className = "level-p-mention__status";
    status.textContent = mentionStatusText(mention);
    block.appendChild(status);
    const actions = document.createElement("div");
    actions.className = "level-p-mention__actions";
    MENTION_DECISIONS.forEach(([decision, key, className]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = className;
      button.textContent = t(key);
      const disabled = readOnly || mentionDecisionInFlight || mention.decision === decision;
      button.disabled = disabled;
      button.setAttribute("aria-disabled", String(disabled));
      button.addEventListener("click", () => void decideMention(item, mention, decision, owner, onDecided));
      actions.appendChild(button);
    });
    block.appendChild(actions);
    container.appendChild(block);
  });
}

async function decideMention(item, mention, decision, owner, onDecided) {
  if (mentionDecisionInFlight) return;
  mentionDecisionInFlight = true;
  try {
    await apiFetch(mentionPath(item.kind, item.key, owner), {
      method: "POST",
      body: JSON.stringify({ entry: mention.entry, decision }),
    });
    showToast(t("mentions.saved"), "success");
  } catch (error) {
    showToast(t("mentions.decideFailed", { detail: error.message }), "error");
  } finally {
    mentionDecisionInFlight = false;
  }
  if (typeof onDecided === "function") await onDecided();
}

// The material the desk or the digest tab shows, read again after a decision:
// its card says whether «Одобрить» is open now.
async function reloadAfterMentionDecision(kind) {
  await loadMentionsQueue();
  if (kind === "digest") {
    await loadDigests();
  } else {
    await loadPendingDrafts();
  }
}

// Called with every material a card shows: the reason line, and the matches for the administrator.
async function renderLevelP(kind, material) {
  const target = LEVEL_P_TARGETS[kind];
  if (!target) return;
  const note = document.getElementById(target.note);
  const box = document.getElementById(target.mentions);
  if (!note || !box) return;
  levelPTickets[kind] += 1;
  const ticket = levelPTickets[kind];
  const text = material ? levelPNoteText(material.level_p) : "";
  note.textContent = text;
  note.classList.toggle("hidden", !text);
  box.replaceChildren();
  box.classList.add("hidden");
  const key = !material ? "" : kind === "digest" ? (material.body_ru ? digestEntityKey(material) : "") : material.draft_id;
  if (!key || !isAdmin || !isModeratorAuthorized) return;
  let data;
  try {
    data = await apiFetch(mentionPath(kind, key));
  } catch (_) {
    // Not this desk's material any more, or the check is unavailable: the
    // reason line above stays, and the queue of the side panel has the rest.
    return;
  }
  if (ticket !== levelPTickets[kind]) return;
  const item = data && data.item;
  if (!item || !Array.isArray(item.mentions) || !item.mentions.length) return;
  const title = document.createElement("p");
  title.className = "level-p-mentions__title";
  title.textContent = t("mentions.cardTitle");
  const entries = document.createElement("div");
  entries.className = "level-p-queue";
  renderMentionEntries(entries, item, "", () => reloadAfterMentionDecision(kind));
  box.append(title, entries);
  box.classList.remove("hidden");
}

function mentionMaterialLabel(item) {
  const key = item.kind === "digest" ? "mentions.materialDigest" : "mentions.materialPost";
  return t(key, { date: item.date || "n/a", title: item.title || "—" });
}

function mentionOwnerLabel(item) {
  return t("mentions.owner", { owner: item.owner ? ownerLabel(item.owner) : "n/a" });
}

function renderMentionsQueue(data) {
  const queue = document.getElementById("mentionsQueue");
  const excludedBlock = document.getElementById("mentionsExcludedBlock");
  const excludedList = document.getElementById("mentionsExcluded");
  const status = document.getElementById("mentionsStatus");
  if (!queue || !excludedBlock || !excludedList || !status) return;
  queue.replaceChildren();
  excludedList.replaceChildren();
  const items = data && Array.isArray(data.items) ? data.items : [];
  const excluded = data && Array.isArray(data.excluded) ? data.excluded : [];
  const pending = items.reduce((sum, item) => sum + (Number(item.pending) || 0), 0);
  setExpansionState("mentionsState", pending ? t("mentions.count", { count: pending }) : "", pending ? "attention" : "");
  // Work waiting opens the panel by itself (`openExpansion`).
  if (pending || excluded.length) openExpansion("mentionsPanel");
  status.textContent = items.length ? "" : t("mentions.empty");
  status.classList.remove("is-error");
  items.forEach((item) => {
    const card = document.createElement("div");
    card.className = "level-p-material";
    const head = document.createElement("p");
    head.className = "level-p-material__head";
    head.textContent = mentionMaterialLabel(item);
    const meta = document.createElement("p");
    meta.className = "level-p-material__meta";
    meta.textContent = `${mentionOwnerLabel(item)} · ${t(`state.${item.state}`)}`;
    const entries = document.createElement("div");
    entries.className = "level-p-queue";
    const owner = item.owner && item.owner.account_id ? item.owner.account_id : "";
    renderMentionEntries(entries, item, owner, () => reloadAfterMentionDecision(item.kind));
    card.append(head, meta, entries);
    queue.appendChild(card);
  });
  excludedBlock.classList.toggle("hidden", !excluded.length);
  excluded.forEach((item) => {
    const card = document.createElement("div");
    card.className = "level-p-material";
    const head = document.createElement("p");
    head.className = "level-p-material__head";
    head.textContent = mentionMaterialLabel(item);
    const meta = document.createElement("p");
    meta.className = "level-p-material__meta";
    meta.textContent = `${mentionOwnerLabel(item)} · ${t(`state.${item.state}`)}`;
    card.append(head, meta);
    (Array.isArray(item.sources) ? item.sources : []).forEach((source) => {
      const line = document.createElement("p");
      line.className = "level-p-mention__place";
      line.textContent = t("mentions.excludedSource", { url: source.url || "", register: mentionRegisterText(source.register) });
      card.appendChild(line);
    });
    excludedList.appendChild(card);
  });
}

// The queue of the side panel: the administrator's alone, every owner's.
async function loadMentionsQueue() {
  const panel = document.getElementById("mentionsPanel");
  if (!panel) return;
  mentionsQueueTicket += 1;
  const ticket = mentionsQueueTicket;
  if (!isAdmin || !isModeratorAuthorized) {
    renderMentionsQueue(null);
    return;
  }
  let data;
  try {
    data = await apiFetch("/api/admin/discovery/mentions");
  } catch (error) {
    if (ticket !== mentionsQueueTicket) return;
    renderMentionsQueue(null);
    const status = document.getElementById("mentionsStatus");
    if (status) {
      status.textContent = t("mentions.loadFailed", { detail: error.message });
      status.classList.add("is-error");
    }
    setExpansionState("mentionsState", t("mentions.stateFailed"), "error");
    openExpansion("mentionsPanel");
    return;
  }
  if (ticket !== mentionsQueueTicket) return;
  renderMentionsQueue(data);
}

// --- Spend ----------------------------------------------------------------
//
// Four tiles for the current day, week, month and year; the blocks below
// follow the chosen granularity and can be paged into the past. Sums arrive
// as fixed-point strings per currency and are never added across currencies:
// DeepSeek bills in dollars, GigaChat, Alice AI ART, Search API and AI Studio
// in roubles.

const USAGE_GRANULARITIES = ["day", "week", "month", "year"];
const USAGE_PROVIDER_LABELS = {
  deepseek: "DeepSeek",
  gigachat: "GigaChat",
  yandexart: "Alice AI ART",
  yandexsearch: "Yandex Search API",
  yandexai: "Yandex AI Studio",
};
const USAGE_TIMELINE_PAGE_SIZES = [5, 10, 15, 20, 25];
const USAGE_TIMELINE_PAGE_SIZE_KEY = "ai-news-usage-rows";
const USAGE_CUSTOM_MODEL = "__custom__";
const usageTilesBox = document.getElementById("usageTiles");
const usageBody = document.getElementById("usageBody");
const usageRatesBox = document.getElementById("usageRates");
const usageHowBox = document.getElementById("usageHow");
const usagePeriodKind = document.getElementById("usagePeriodKind");
const usagePeriodLabel = document.getElementById("usagePeriodLabel");
const usagePrevBtn = document.getElementById("usagePrevBtn");
const usageNextBtn = document.getElementById("usageNextBtn");
const usageCurrentBtn = document.getElementById("usageCurrentBtn");
const usageLede = document.getElementById("usageLede");
const usageChartCanvas = document.getElementById("usageChartCanvas");
const usageChartTip = document.getElementById("usageChartTip");
const usageChartNotice = document.getElementById("usageChartNotice");
const usageChartSummary = document.getElementById("usageChartSummary");
const usageChartFrom = document.getElementById("usageChartFrom");
const usageChartTo = document.getElementById("usageChartTo");
const usageChartBucket = document.getElementById("usageChartBucket");
const usageChartLineBtn = document.getElementById("usageChartLineBtn");
const usageChartBarsBtn = document.getElementById("usageChartBarsBtn");
const usageChartPresets = document.getElementById("usageChartPresets");
const usageChartCurrencyBox = document.getElementById("usageChartCurrency");
const usageChartApplyBtn = document.getElementById("usageChartApplyBtn");
const usageFreshnessBox = document.getElementById("usageFreshness");
const usageRatesSyncBtn = document.getElementById("usageRatesSyncBtn");
const usageRateForm = document.getElementById("usageRateForm");
const usageRateProvider = document.getElementById("usageRateProvider");
const usageRateModel = document.getElementById("usageRateModel");
const usageRateModelCustomField = document.getElementById("usageRateModelCustomField");
const usageRateModelCustom = document.getElementById("usageRateModelCustom");
const usageRateUnit = document.getElementById("usageRateUnit");
const usageRateWindow = document.getElementById("usageRateWindow");
const usageRateCurrency = document.getElementById("usageRateCurrency");
const usageRatePrice = document.getElementById("usageRatePrice");
const usageRateFromField = document.getElementById("usageRateFrom");
const usageRateNote = document.getElementById("usageRateNote");
const usageRateSaveBtn = document.getElementById("usageRateSaveBtn");
const usageRateHint = document.getElementById("usageRateHint");

// One period drives everything under the tiles: the chart, the rows per
// bucket and the breakdowns by kind, model and initiator. It is either a
// calendar period (a tile or an arrow; `usageAnchor` null means the current
// one, resolved by the server in its own timezone) or the range the reader
// typed into the chart's from / to fields (`usageGranularity === "range"`).
// Whichever way it was named, the fields show the range actually used.
let usageGranularity = "month";
let usageAnchor = null;
let usageRangeQuery = null;
let usageOverview = null;
let usageSummary = null;
let usageRates = null;
let usageModelChoices = {};
let usageError = "";
// The tiles and the rate list load separately from the period summary; a
// failure there is remembered so the tiles say so instead of "counting".
let usageOverviewError = "";
let usageLoadSeq = 0;
let usageTimelinePage = 0;
let usageTimelinePageSize = USAGE_TIMELINE_PAGE_SIZES[0];
try {
  const stored = Number(window.localStorage.getItem(USAGE_TIMELINE_PAGE_SIZE_KEY));
  if (USAGE_TIMELINE_PAGE_SIZES.includes(stored)) usageTimelinePageSize = stored;
} catch (_) {
  // Private mode or blocked storage: the default page size is fine.
}
let usageFreshness = null;
let usageRatesBusy = false;
let usageChartType = "line";
let usageChartCurrency = "RUB";
let usageChartData = null;
let usageChartHover = -1;

function usageProviderLabel(provider) {
  return USAGE_PROVIDER_LABELS[provider] || provider || "";
}

function usageMoney(amount, currency) {
  const value = Number(amount);
  if (!Number.isFinite(value)) return "";
  // Cents for anything a person would round; four places for the sub-cent
  // sums a single dollar-priced call produces.
  const fraction = value !== 0 && Math.abs(value) < 0.01 ? 4 : 2;
  try {
    return new Intl.NumberFormat(dateLocale(), {
      style: "currency",
      currency,
      currencyDisplay: "narrowSymbol",
      minimumFractionDigits: fraction,
      maximumFractionDigits: fraction,
    }).format(value);
  } catch (_) {
    return `${value.toFixed(fraction)} ${currency}`;
  }
}

// "1 240 ₽ · $3,18"; roubles first, and a currency with nothing in it is not
// written as a zero.
function usageTotals(totals) {
  const parts = [];
  ["RUB", "USD"].forEach((currency) => {
    if (totals && totals[currency] !== undefined) parts.push(usageMoney(totals[currency], currency));
  });
  Object.keys(totals || {}).forEach((currency) => {
    if (!["RUB", "USD"].includes(currency)) parts.push(usageMoney(totals[currency], currency));
  });
  return parts.join(" · ");
}

function usageTokens(value) {
  const number = Number(value) || 0;
  const locale = dateLocale();
  if (number >= 1_000_000) return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(number / 1_000_000)}${t("usage.tokens.million")}`;
  if (number >= 1_000) return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(number / 1_000)}${t("usage.tokens.thousand")}`;
  return new Intl.NumberFormat(locale).format(number);
}

function usagePlural(count, base) {
  const rules = new Intl.PluralRules(currentLanguage === "en" ? "en" : "ru");
  return t(`${base}.${rules.select(count)}`, { count: new Intl.NumberFormat(dateLocale()).format(count) });
}

// A local wall-clock moment (`YYYY-MM-DDTHH:MM`, as the API writes them)
// formatted with UTC parts, so the browser's own timezone never shifts it.
function usageMomentLabel(value) {
  const date = new Date(`${String(value || "").slice(0, 16)}:00Z`);
  if (Number.isNaN(date.getTime())) return String(value || "");
  return new Intl.DateTimeFormat(dateLocale(), {
    timeZone: "UTC", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(date);
}

function usagePeriodTitle(period) {
  if (!period) return "";
  if (period.granularity === "range") {
    const year = new Date(`${String(period.to_at || "").slice(0, 16)}:00Z`);
    const suffix = Number.isNaN(year.getTime()) ? "" : ` · ${new Intl.DateTimeFormat(dateLocale(), { year: "numeric", timeZone: "UTC" }).format(year)}`;
    return `${usageMomentLabel(period.from_at)} — ${usageMomentLabel(period.to_at)}${suffix}`;
  }
  if (period.granularity === "day") return formatDeskDay(period.key);
  if (period.granularity === "week") return formatWeekRange(usageShiftDay(period.key, -6), period.key);
  const anchor = new Date(`${usageCalendarStart(period)}T12:00:00Z`);
  if (Number.isNaN(anchor.getTime())) return period.key || "";
  if (period.granularity === "month") {
    const text = new Intl.DateTimeFormat(dateLocale(), { month: "long", year: "numeric", timeZone: "UTC" }).format(anchor);
    return text.charAt(0).toUpperCase() + text.slice(1);
  }
  return new Intl.DateTimeFormat(dateLocale(), { year: "numeric", timeZone: "UTC" }).format(anchor);
}

// The calendar start of a period from its key: the server may have moved
// `from` forward to the day tracking began, and the previous-period arrow
// must step from the calendar boundary, not from there.
function usageCalendarStart(period) {
  if (period.granularity === "week") return usageShiftDay(period.key, -6);
  if (period.granularity === "month") return `${period.key}-01`;
  if (period.granularity === "year") return `${period.key}-01-01`;
  return period.key;
}

// "пт, 18 сентября, 12:00–13:00" for an hour; the weekday matters inside a week or a month.
function usageBucketLabel(point, bucket) {
  const start = new Date(`${point.from}:00Z`);
  if (Number.isNaN(start.getTime())) return point.key;
  const locale = dateLocale();
  const utc = { timeZone: "UTC" };
  if (bucket === "hour") {
    const end = new Date(`${point.to}:00Z`);
    const time = new Intl.DateTimeFormat(locale, { ...utc, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    const day = new Intl.DateTimeFormat(locale, { ...utc, weekday: "short", day: "numeric", month: "long" }).format(start);
    return `${day}, ${time.format(start)}–${time.format(end)}`;
  }
  if (bucket === "day") {
    return new Intl.DateTimeFormat(locale, { ...utc, weekday: "short", day: "numeric", month: "long", year: "numeric" }).format(start);
  }
  if (bucket === "month") {
    const text = new Intl.DateTimeFormat(locale, { ...utc, month: "long", year: "numeric" }).format(start);
    return text.charAt(0).toUpperCase() + text.slice(1);
  }
  return new Intl.DateTimeFormat(locale, { ...utc, year: "numeric" }).format(start);
}

function usageDateLabel(iso) {
  const parsed = new Date(`${iso}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat(dateLocale(), { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(parsed);
}

function usageShiftDay(iso, days) {
  const date = new Date(`${iso}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function renderUsageTiles() {
  usageTilesBox.replaceChildren();
  const shifted = Boolean(usageSummary && usageSummary.period && !usageSummary.period.is_current);
  USAGE_GRANULARITIES.forEach((granularity) => {
    const period = usageOverview && usageOverview.periods ? usageOverview.periods[granularity] : null;
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "usage-tile";
    const active = granularity === usageGranularity;
    tile.classList.toggle("is-active", active);
    tile.classList.toggle("is-shifted", active && shifted);
    tile.setAttribute("aria-pressed", String(active));
    tile.dataset.granularity = granularity;

    const label = document.createElement("div");
    label.className = "label";
    label.textContent = t(`usage.tile.${granularity}`);
    tile.append(label);

    const main = document.createElement("div");
    main.className = "usage-tile-main";
    const second = document.createElement("div");
    second.className = "usage-tile-second";
    const meta = document.createElement("div");
    meta.className = "usage-tile-meta";
    if (!period) {
      main.textContent = "—";
      meta.textContent = usageOverviewError ? t("usage.tile.failed") : t("usage.calculating");
    } else {
      const totals = period.totals || {};
      const rub = totals.RUB !== undefined ? usageMoney(totals.RUB, "RUB") : "";
      const usd = totals.USD !== undefined ? usageMoney(totals.USD, "USD") : "";
      // Calls without a priced sum are "no data", never a zero; a period with
      // no calls at all is a real zero.
      main.textContent = rub || usd || (Number(period.calls) > 0 ? "—" : usageMoney("0", "RUB"));
      second.textContent = rub && usd ? usd : "";
      meta.textContent = usagePlural(Number(period.calls) || 0, "usage.calls");
    }
    tile.append(main);
    if (second.textContent) tile.append(second);
    tile.append(meta);
    tile.addEventListener("click", () => {
      usageGranularity = granularity;
      usageAnchor = null;
      usageRangeQuery = null;
      usageSummary = null;
      renderUsage();
      void loadUsageSummary();
    });
    usageTilesBox.append(tile);
  });
}

// A badge is a string or `{text, tip, prefill}`: the tip opens on hover and
// focus, and `prefill` lets an administrator click the badge to have the
// rate form filled with what the tip says is missing.
function usageRow(name, totals, metaText, badges) {
  const row = document.createElement("div");
  row.className = "usage-row";
  const title = document.createElement("div");
  title.className = "usage-row-name";
  title.textContent = name;
  (badges || []).forEach((badge) => {
    const spec = typeof badge === "string" ? { text: badge } : badge;
    const chip = document.createElement(spec.prefill && isAdmin ? "button" : "span");
    chip.className = "usage-badge";
    chip.textContent = spec.text;
    if (spec.tip) {
      chip.classList.add("has-tip");
      chip.dataset.tip = spec.tip;
      chip.setAttribute("aria-describedby", "usageTipBox");
      if (chip.tagName === "BUTTON") {
        chip.type = "button";
        chip.addEventListener("click", () => prefillUsageRate(spec.prefill));
      } else {
        chip.tabIndex = 0;
      }
    }
    title.append(chip);
  });
  const money = document.createElement("div");
  money.className = "usage-row-money";
  money.textContent = usageTotals(totals) || "—";
  row.append(title, money);
  if (metaText) {
    const meta = document.createElement("div");
    meta.className = "usage-row-meta";
    meta.textContent = metaText;
    row.append(meta);
  }
  return row;
}

// One period of the spend tab as an expansion panel: the title, the number
// of rows as its state line, the rows behind the chevron. Open or closed
// is remembered like the console's other panels.
function usageGroup(titleKey, rows) {
  const group = document.createElement("details");
  group.className = "md-expansion usage-group";
  group.id = "usageGroup-" + titleKey.replace(/[^a-z0-9]+/gi, "-");
  const summary = document.createElement("summary");
  summary.className = "md-expansion__summary";
  const title = document.createElement("h3");
  title.className = "md-expansion__title";
  title.textContent = t(titleKey);
  const state = document.createElement("p");
  state.className = "md-expansion__state";
  state.textContent = rows.length ? t("panel.rows", { count: rows.length }) : "";
  summary.innerHTML = "";
  summary.append(title, state);
  summary.insertAdjacentHTML("beforeend", '<svg class="md-expansion__chevron md-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>');
  const body = document.createElement("div");
  body.className = "md-expansion__body";
  body.append(...rows);
  group.append(summary, body);
  const remembered = readExpansionState(group.id);
  group.open = remembered === null ? true : remembered === "1";
  group.addEventListener("toggle", () => writeExpansionState(group.id, group.open));
  return group;
}

function usageTokenLine(entry) {
  const parts = [usagePlural(Number(entry.calls) || 0, "usage.calls")];
  const input = Number(entry.input_tokens) || 0;
  const output = Number(entry.output_tokens) || 0;
  if (input || output) {
    const cached = Number(entry.input_cached_tokens) || 0;
    let tokens = t("usage.tokens", { in: usageTokens(input), out: usageTokens(output) });
    if (cached && input) tokens += t("usage.cacheShare", { share: Math.round((cached / input) * 100) });
    parts.push(tokens);
  }
  if (Number(entry.images) > 0) parts.push(usagePlural(Number(entry.images), "usage.images"));
  if (Number(entry.requests) > 0) parts.push(usagePlural(Number(entry.requests), "usage.requests"));
  return parts.join(" · ");
}

// --- Why a call has no price: the badge explains, the click fills the form ------

function usageUnitList(units) {
  const names = (units || []).map((unit) => t(`usage.rates.unit.${unit}`));
  if (!names.length) return "";
  try {
    return new Intl.ListFormat(dateLocale(), { type: "conjunction" }).format(names);
  } catch (_) {
    return names.join(", ");
  }
}

function usageReasonText(reason) {
  const firstDate = String(reason.first_at || "").slice(0, 10);
  const rateFrom = String(reason.rate_from || "").slice(0, 10);
  return t(`usage.unpriced.${reason.reason}`, {
    provider: usageProviderLabel(reason.provider),
    model: reason.model || "—",
    units: usageUnitList(reason.units),
    calls: usagePlural(Number(reason.calls) || 0, "usage.calls"),
    when: reason.first_at === reason.last_at
      ? usageMomentLabel(reason.first_at)
      : `${usageMomentLabel(reason.first_at)} — ${usageMomentLabel(reason.last_at)}`,
    firstDate: usageDateLabel(firstDate),
    rateFrom: rateFrom ? usageDateLabel(rateFrom) : "—",
    window: reason.window ? t(`usage.rates.window.${reason.window}`) : "",
  });
}

function usageUnpricedBadge(reasons) {
  const lines = [t("usage.unpriced.title")];
  if (!reasons.length) {
    lines.push(t("usage.unpriced.generic"));
  } else {
    reasons.slice(0, 3).forEach((reason) => lines.push(`• ${usageReasonText(reason)}`));
    if (reasons.length > 3) lines.push(t("usage.unpriced.more", { count: reasons.length - 3 }));
    if (isAdmin) lines.push(t("usage.unpriced.prefill"));
  }
  const first = reasons[0];
  const prefill = first && first.reason !== "no_tokens" ? {
    provider: first.provider,
    model: first.model,
    unit: (first.units && first.units[0]) || usageDefaultUnit(first.provider),
    window: first.window || "any",
    effective_from: String(first.first_at || "").slice(0, 10),
  } : null;
  return { text: t("usage.badge.unpriced"), tip: lines.join("\n"), prefill };
}

function usageReasons() {
  return usageSummary && Array.isArray(usageSummary.unpriced_reasons) ? usageSummary.unpriced_reasons : [];
}

function usageBadgesFor(entry, match) {
  const badges = [];
  if (Number(entry.no_usage) > 0) badges.push(t("usage.badge.noUsage"));
  if (Number(entry.unpriced) > 0) badges.push(usageUnpricedBadge(usageReasons().filter(match)));
  if (Number(entry.failed) > 0) badges.push(t("usage.badge.failed", { count: entry.failed }));
  return badges;
}

// One tooltip box for every badge, fixed to the viewport so no card clips it.
const usageTipBox = document.createElement("div");
usageTipBox.id = "usageTipBox";
usageTipBox.className = "usage-tip hidden";
usageTipBox.setAttribute("role", "tooltip");
document.body.append(usageTipBox);

function showUsageTip(badge) {
  usageTipBox.textContent = badge.dataset.tip || "";
  usageTipBox.classList.remove("hidden");
  const rect = badge.getBoundingClientRect();
  const width = Math.min(360, window.innerWidth - 24);
  usageTipBox.style.width = `${width}px`;
  usageTipBox.style.left = `${Math.max(12, Math.min(rect.left, window.innerWidth - width - 12))}px`;
  const below = rect.bottom + 8;
  const height = usageTipBox.offsetHeight;
  usageTipBox.style.top = `${below + height > window.innerHeight - 8 ? Math.max(8, rect.top - height - 8) : below}px`;
}

function hideUsageTip() {
  usageTipBox.classList.add("hidden");
}

usageBody.addEventListener("mouseover", (event) => {
  const badge = event.target.closest(".usage-badge.has-tip");
  if (badge) showUsageTip(badge);
});
usageBody.addEventListener("mouseout", (event) => {
  const badge = event.target.closest(".usage-badge.has-tip");
  if (badge && !badge.contains(event.relatedTarget)) hideUsageTip();
});
usageBody.addEventListener("focusin", (event) => {
  const badge = event.target.closest(".usage-badge.has-tip");
  if (badge) showUsageTip(badge);
});
usageBody.addEventListener("focusout", (event) => {
  if (event.target.closest(".usage-badge.has-tip")) hideUsageTip();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") hideUsageTip();
});
window.addEventListener("scroll", hideUsageTip, { passive: true });

function usageActorLabel(entry) {
  if (entry.actor === "scheduler") return t("usage.actor.scheduler");
  if (entry.actor === "moderator_api_user") return t("usage.actor.token");
  if (entry.actor === "unknown") return t("usage.actor.unknown");
  return entry.label || entry.actor;
}

// The rows per bucket -- hours, days, months or years, whichever the
// aggregation select says -- newest first, a page at a time.
function renderUsageTimeline() {
  const period = usageSummary.period || {};
  const bucket = period.bucket || "day";
  const points = (Array.isArray(usageSummary.by_period) ? usageSummary.by_period : []).slice().reverse();
  if (!points.length) return null;
  const size = usageTimelinePageSize;
  const pages = Math.max(1, Math.ceil(points.length / size));
  usageTimelinePage = Math.min(Math.max(0, usageTimelinePage), pages - 1);
  const start = usageTimelinePage * size;
  const slice = points.slice(start, start + size);
  const rows = slice.map((point) => {
    const badges = Number(point.unpriced) > 0
      ? [usageUnpricedBadge(usageReasons().filter((r) => r.first_at < point.to && r.last_at >= point.from))]
      : [];
    const meta = Number(point.calls) > 0 ? usagePlural(Number(point.calls), "usage.calls") : t("usage.timeline.idle");
    const row = usageRow(usageBucketLabel(point, bucket), point.totals, meta, badges);
    if (!Number(point.calls)) row.classList.add("usage-row-idle");
    return row;
  });
  const group = usageGroup(`usage.chart.bucket.${bucket}`, rows);

  const pager = document.createElement("div");
  pager.className = "usage-pager";
  const sizeLabel = document.createElement("label");
  sizeLabel.className = "usage-pager-size";
  const sizeText = document.createElement("span");
  sizeText.textContent = t("usage.timeline.pageSize");
  const sizeSelect = document.createElement("select");
  sizeSelect.className = "auth-input";
  USAGE_TIMELINE_PAGE_SIZES.forEach((value) => {
    const option = document.createElement("option");
    option.value = String(value);
    option.textContent = String(value);
    option.selected = value === size;
    sizeSelect.append(option);
  });
  sizeSelect.addEventListener("change", () => {
    usageTimelinePageSize = Number(sizeSelect.value) || USAGE_TIMELINE_PAGE_SIZES[0];
    usageTimelinePage = 0;
    try {
      window.localStorage.setItem(USAGE_TIMELINE_PAGE_SIZE_KEY, String(usageTimelinePageSize));
    } catch (_) {
      // Storage is a convenience; the choice still holds for this page.
    }
    renderUsageSummary();
  });
  sizeLabel.append(sizeText, sizeSelect);

  const nav = document.createElement("div");
  nav.className = "usage-pager-nav";
  const newer = document.createElement("button");
  newer.type = "button";
  newer.className = "btn usage-chip";
  newer.textContent = t("usage.timeline.newer");
  newer.disabled = usageTimelinePage === 0;
  newer.addEventListener("click", () => { usageTimelinePage -= 1; renderUsageSummary(); });
  const older = document.createElement("button");
  older.type = "button";
  older.className = "btn usage-chip";
  older.textContent = t("usage.timeline.older");
  older.disabled = usageTimelinePage >= pages - 1;
  older.addEventListener("click", () => { usageTimelinePage += 1; renderUsageSummary(); });
  const position = document.createElement("span");
  position.className = "usage-pager-position";
  position.setAttribute("role", "status");
  position.textContent = t("usage.timeline.pageOf", {
    from: start + 1, to: Math.min(start + size, points.length), total: points.length,
  });
  nav.append(newer, position, older);
  pager.append(sizeLabel, nav);
  group.insertBefore(pager, group.children[1]);
  return group;
}

function renderUsageSummary() {
  const period = usageSummary ? usageSummary.period : null;
  usagePeriodKind.textContent = t(`usage.period.${usageGranularity}`);
  usagePeriodLabel.textContent = period ? usagePeriodTitle(period) : usageError ? "—" : t("common.loading");
  usageCurrentBtn.classList.toggle("hidden", !period || usageGranularity === "range" || Boolean(period.is_current));
  usageNextBtn.disabled = !period || Boolean(period.is_current);
  // Mirrors USAGE_EARLIEST_DAY on the server: paging past it would only earn a 422.
  usagePrevBtn.disabled = !period || String(period.from) <= "2024-01-01";

  hideUsageTip();
  usageBody.replaceChildren();
  if (usageError) {
    const notice = document.createElement("div");
    notice.className = "notice usage-notice";
    notice.setAttribute("role", "alert");
    notice.textContent = t("usage.loadFailed", { detail: usageError });
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn usage-current-btn";
    retry.textContent = t("usage.retry");
    retry.addEventListener("click", () => void loadUsage());
    notice.append(document.createElement("br"), retry);
    usageBody.append(notice);
    return;
  }
  if (!usageSummary) {
    const notice = document.createElement("div");
    notice.className = "notice";
    notice.setAttribute("role", "status");
    notice.textContent = t("usage.calculating");
    usageBody.append(notice);
    return;
  }
  const calls = usageSummary.calls || {};
  if (!usageSummary.tracking_since) {
    const notice = document.createElement("div");
    notice.className = "notice";
    notice.textContent = t("usage.emptyAll");
    usageBody.append(notice);
    return;
  }
  if (!Number(calls.total)) {
    const notice = document.createElement("div");
    notice.className = "notice";
    notice.textContent = t("usage.emptyPeriod", { period: usagePeriodTitle(period) });
    usageBody.append(notice);
    return;
  }
  const partial = [];
  if (Number(calls.no_usage) > 0) partial.push(usagePlural(Number(calls.no_usage), "usage.partial.noUsage"));
  if (Number(calls.unpriced) > 0) partial.push(usagePlural(Number(calls.unpriced), "usage.partial.unpriced"));
  if (Number(calls.failed) > 0) partial.push(usagePlural(Number(calls.failed), "usage.partial.failed"));
  if (partial.length) {
    const notice = document.createElement("div");
    notice.className = "notice usage-notice";
    notice.textContent = `${partial.join(" · ")}. ${t("usage.partial.tail")}`;
    usageBody.append(notice);
  }

  const timeline = renderUsageTimeline();
  if (timeline) usageBody.append(timeline);

  // Text, covers, then what finding the news costs: the order a reader
  // expects, not the alphabet's.
  const categoryOrder = { text: 0, image: 1, search: 2, embedding: 3 };
  const categories = (usageSummary.by_category || [])
    .slice()
    .sort((a, b) => (categoryOrder[a.category] ?? 9) - (categoryOrder[b.category] ?? 9))
    .map((entry) => usageRow(
      t(`usage.category.${entry.category}`),
      entry.totals,
      usageTokenLine(entry),
      usageBadgesFor(entry, (reason) => reason.category === entry.category),
    ));
  if (categories.length) usageBody.append(usageGroup("usage.group.category", categories));
  // The search by the topic's description, a line a step it paid for (step DS-4.3, COST-04).
  const search = typeof usageDiscoveryGroup === "function" ? usageDiscoveryGroup() : null;
  if (search) usageBody.append(search);

  const models = (usageSummary.by_model || []).map((entry) => usageRow(
    `${usageProviderLabel(entry.provider)} · ${entry.model || "—"}`,
    entry.totals,
    usageTokenLine(entry),
    usageBadgesFor(entry, (reason) => reason.provider === entry.provider && reason.model === entry.model),
  ));
  if (models.length) usageBody.append(usageGroup("usage.group.model", models));

  if (Array.isArray(usageSummary.by_actor)) {
    const actors = usageSummary.by_actor
      .slice()
      .sort((a, b) => Number(b.calls) - Number(a.calls))
      .map((entry) => usageRow(usageActorLabel(entry), entry.totals, usagePlural(Number(entry.calls) || 0, "usage.calls")));
    if (actors.length) usageBody.append(usageGroup("usage.group.actor", actors));
  }
}

function usageRateUnitLabel(unit) {
  return t(`usage.rates.unit.${unit}`);
}

// The unit a provider is priced in: what the rate form opens with and what a
// "no rate" badge falls back to. A cover per image, a Search API call per
// request, the rest per token; the service reads it from the pair (provider,
// model), `price_form` in `app/usage_pricing.py`.
function usageDefaultUnit(provider) {
  if (provider === "yandexart") return "image";
  if (provider === "yandexsearch") return "request";
  return "input";
}

// The windows a rate of the pair may name, as the service reads them
// (`windows_for` in `app/usage_pricing.py`): DeepSeek's peak and off-peak
// beside "always"; Search API's day and night, and for web search nothing
// else -- it has no price for the whole day, and an "always" row beside the
// day and the night would never be read; one price round the clock for the rest.
function usageRateWindows(provider, model) {
  if (provider === "deepseek") return ["any", "peak", "offpeak"];
  if (provider === "yandexsearch") return String(model || "").startsWith("web-") ? ["day", "night"] : ["any", "day", "night"];
  return ["any"];
}

// One model's price line, in the units its rates name: tokens per million, an
// image apiece, requests per thousand -- the way each provider prints its price.
// A pair of windows is DeepSeek's peak / off-peak or Search API's day / night.
const USAGE_RATE_UNITS = ["input", "input_cached", "output", "image", "request"];
const USAGE_RATE_WINDOW_PAIRS = [["peak", "offpeak"], ["day", "night"]];

function usageRateLine(rates) {
  const pieces = [];
  USAGE_RATE_UNITS.forEach((unit) => {
    const forUnit = rates.filter((rate) => rate.unit === unit);
    if (!forUnit.length) return;
    const inWindow = (name) => forUnit.find((rate) => rate.window === name);
    const pair = USAGE_RATE_WINDOW_PAIRS
      .map(([first, second]) => [inWindow(first), inWindow(second)])
      .find(([first, second]) => first && second);
    const one = inWindow("any") || forUnit[0];
    const price = pair
      ? `${usageMoney(pair[0].price, pair[0].currency)} / ${usageMoney(pair[1].price, pair[1].currency)}`
      : usageMoney(one.price, one.currency);
    pieces.push(unit === "image" || unit === "request" ? price : `${usageRateUnitLabel(unit)} ${price}`);
  });
  let suffix = t("usage.rates.perMillion");
  if (rates.some((rate) => rate.unit === "image")) suffix = t("usage.rates.perImage");
  else if (rates.some((rate) => rate.unit === "request")) suffix = t("usage.rates.perRequests");
  if (rates.some((rate) => rate.window === "peak" || rate.window === "offpeak")) suffix += t("usage.rates.windows");
  else if (rates.some((rate) => rate.window === "day" || rate.window === "night")) suffix += t("usage.rates.windowsNight");
  return `${pieces.join(" · ")} ${suffix}`;
}

function renderUsageRates() {
  usageRatesBox.replaceChildren();
  if (!usageRates) {
    const hint = document.createElement("p");
    hint.className = "provider-hint";
    hint.textContent = usageOverviewError ? t("usage.rates.loadFailed") : t("usage.rates.loading");
    usageRatesBox.append(hint);
    return;
  }
  // Newest row per (provider, model, unit, window); the list is append-only
  // and older prices stay in it for repricing.
  const latest = new Map();
  usageRates.forEach((rate) => {
    // The provider-wide fallback prices a model id that appears tomorrow;
    // it is not a line a person needs to read.
    if (rate.model === "*") return;
    const key = `${rate.provider}|${rate.model}|${rate.unit}|${rate.window}`;
    const known = latest.get(key);
    if (!known || rate.effective_from > known.effective_from) latest.set(key, rate);
  });
  const byModel = new Map();
  latest.forEach((rate) => {
    const key = `${rate.provider}|${rate.model}`;
    if (!byModel.has(key)) byModel.set(key, []);
    byModel.get(key).push(rate);
  });
  Array.from(byModel.entries()).sort(([a], [b]) => a.localeCompare(b)).forEach(([key, rates]) => {
    const [provider, model] = key.split("|");
    const box = document.createElement("div");
    box.className = "usage-rate";
    const title = document.createElement("div");
    title.className = "usage-rate-model";
    title.textContent = `${usageProviderLabel(provider)} · ${model === "*" ? t("usage.rates.anyModel") : model}`;
    box.append(title);
    const lines = document.createElement("div");
    lines.className = "usage-rate-lines";
    lines.textContent = usageRateLine(rates);
    box.append(lines);
    const since = rates.map((rate) => rate.effective_from).sort().pop();
    const meta = document.createElement("div");
    meta.className = "usage-rate-lines";
    meta.textContent = t("usage.rates.since", { date: usageDateLabel(String(since || "").slice(0, 10)) });
    box.append(meta);
    usageRatesBox.append(box);
  });
}

function renderUsageHow() {
  usageHowBox.replaceChildren();
  const since = usageSummary && usageSummary.tracking_since
    ? usageSummary.tracking_since
    : usageOverview && usageOverview.tracking_since;
  const items = [
    since ? t("usage.how.since", { date: formatDeskDay(since) }) : t("usage.how.notYet"),
    t("usage.how.range"),
    t("usage.how.currency"),
    t("usage.how.images"),
    t("usage.how.noUsage"),
    t("usage.how.windows"),
    t("usage.how.searchWindows"),
    t("usage.how.periods", { timezone: deskTimezone || "Europe/Moscow" }),
    t("usage.how.autoCheck"),
  ];
  if (!isAdmin) items.unshift(t("usage.how.own"));
  items.forEach((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    usageHowBox.append(item);
  });
}

function renderUsage() {
  usageLede.textContent = isAdmin ? t("usage.lede") : `${t("usage.lede")} ${t("usage.ledeOwn")}`;
  renderUsageTiles();
  renderUsageSummary();
  // The owner's day limits of the search (step DS-4.3).
  if (typeof renderUsageDayLimits === "function") renderUsageDayLimits();
  renderUsageRates();
  renderUsageRateModels();
  renderUsageFreshness();
  renderUsageHow();
  renderUsageChartFrame();
}

// The fields always show the range the summary was computed for -- also
// after a tile or an arrow, which name a calendar period the server resolves.
function syncUsageRangeFields(period) {
  if (!period) return;
  usageChartFrom.value = String(period.from_at || "").slice(0, 16);
  usageChartTo.value = String(period.to_at || "").slice(0, 16);
  if (period.bucket) usageChartBucket.value = period.bucket;
  const preset = usageRangeQuery ? usageRangeQuery.preset : "";
  usageChartPresets.querySelectorAll("[data-preset]").forEach((button) => {
    const active = Boolean(preset) && button.dataset.preset === preset;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

// --- the monthly ceiling -------------------------------------------------
//
// One card per owner: what the month has cost, what is left of the limit, and
// what the total does not include -- a currency with no stored rate is money,
// not zero, so it is named rather than folded in. The administrator sets the
// limit of whoever the selector is on, and the one exchange rate the service
// converts dollars with (`app/budget.py`).

let budgetState = null;

function renderBudget() {
  const card = document.getElementById("usageBudgetCard");
  const figures = document.getElementById("usageBudgetFigures");
  const note = document.getElementById("usageBudgetNote");
  if (!card || !figures) return;
  card.classList.toggle("hidden", !budgetState);
  if (!budgetState) return;
  const limit = budgetState.limit_rub;
  figures.textContent = limit
    ? t("usage.budget.figures", {
        spent: formatMoney(budgetState.spent_rub),
        limit: formatMoney(limit),
        remaining: formatMoney(budgetState.remaining_rub),
      })
    : t("usage.budget.noLimit", { spent: formatMoney(budgetState.spent_rub) });
  const parts = [];
  if (budgetState.exhausted) parts.push(t("usage.budget.exhausted"));
  const unconverted = Object.entries(budgetState.unconverted || {});
  if (unconverted.length) {
    parts.push(
      t("usage.budget.unconverted", {
        amounts: unconverted.map(([currency, value]) => `${formatMoney(value)} ${currency}`).join(", "),
      }),
    );
  }
  if (budgetState.unpriced_calls) {
    parts.push(t("usage.budget.unpriced", { count: budgetState.unpriced_calls }));
  }
  const fx = budgetState.fx || {};
  if (fx.usd_rub) parts.push(t("usage.budget.fx", { rate: rateText(fx.usd_rub), updated: formatDate(fx.updated_at) }));
  if (note) {
    note.textContent = parts.join(" · ");
    note.classList.toggle("hidden", !parts.length);
  }
  // The field gets the limit back to the kopeck in the reader's notation
  // ("300.505000" -> "300,51"), which reads back through `parseDecimalField`;
  // a refill replaces what a refusal was about, so the refusal goes with it.
  const limitInput = document.getElementById("usageBudgetLimitInput");
  if (limitInput && document.activeElement !== limitInput) {
    limitInput.value = moneyInputValue(limit);
    acceptBudgetEdit(limitInput);
  }
  const fxInput = document.getElementById("usageBudgetFxInput");
  if (fxInput && document.activeElement !== fxInput) {
    fxInput.value = fx.usd_rub ? rateText(fx.usd_rub) : "";
    acceptBudgetEdit(fxInput);
  }
}

// The stored rate is canonical text with a dot ("92.5"); the reader sees and
// edits it with their own decimal separator.
function rateText(value) {
  return String(value).replace(".", decimalSeparator(dateLocale()));
}

// Money arrives as a fixed-point string with six decimals -- exact, and unread-
// able. The card shows it to the kopeck, rounded half up on the digit string
// (a double would read 1240.505 as 1240.50), grouped as the reader's language
// groups a sum, like the spend tiles.
function formatMoney(value, locale) {
  if (value === null || value === undefined || value === "") return "—";
  const kopecks = kopecksOf(value);
  if (!kopecks) return String(value);
  const amount = Number(`${kopecks.sign}${kopecks.whole}.${kopecks.cents}`);
  try {
    return new Intl.NumberFormat(locale || dateLocale(), {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount);
  } catch (_) {
    return amount.toFixed(2);
  }
}

async function loadBudget() {
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    budgetState = null;
    renderBudget();
    if (typeof loadUsageDayLimits === "function") void loadUsageDayLimits();
    return;
  }
  try {
    budgetState = await apiFetch("/api/moderation/budget");
  } catch (_) {
    // The tab is about spend; a budget that cannot be read must not empty it.
    budgetState = null;
  }
  renderBudget();
  // Beside the month's ceiling, the day limits of the search (step DS-4.3).
  if (typeof loadUsageDayLimits === "function") void loadUsageDayLimits();
}

function budgetOwnerId() {
  // Whose limit the administrator is editing: the owner on the selector, and
  // themselves when it says "my desk".
  return ownerScope === OWNER_SCOPE_OWN || ownerScope === OWNER_SCOPE_ALL ? "" : ownerScope;
}

// Each budget field has its own form and its own save: the limit's is the one
// filled action of the card, the rate's is outlined. While a field shows a
// refusal its save is off -- pressing it again would only repeat the refusal --
// and the first edit of the field takes both away.
const BUDGET_SAVE_BUTTONS = Object.freeze({
  usageBudgetLimitInput: "usageBudgetSaveBtn",
  usageBudgetFxInput: "usageBudgetFxSaveBtn",
});

function budgetSaveButton(input) {
  return input ? document.getElementById(BUDGET_SAVE_BUTTONS[input.id] || "") : null;
}

function refuseBudgetField(input, message) {
  if (!input) return;
  setFieldError(input, message);
  const button = budgetSaveButton(input);
  if (button) button.disabled = true;
}

function acceptBudgetEdit(input) {
  if (!input) return;
  clearFieldError(input);
  const button = budgetSaveButton(input);
  if (button) button.disabled = false;
}

// «Мой стол» names nobody: a limit on the administrator's own desk would stop
// the site's release and the production channel, and that is an owner decision
// still open (`form-input-contracts-v1` design). The form asks for an owner.
async function saveBudgetLimit(value) {
  const owner = budgetOwnerId();
  if (!owner) {
    showToast(t("usage.budget.pickOwner"), "error");
    return;
  }
  try {
    await apiFetch(`/api/admin/accounts/${owner}/budget`, {
      method: "PUT",
      body: JSON.stringify({ monthly_budget_rub: value }),
    });
    showToast(t("usage.budget.saved"), "success");
    await loadBudget();
  } catch (error) {
    const code = error && error.code;
    if (code === "budget_invalid") {
      refuseBudgetField(document.getElementById("usageBudgetLimitInput"), t("error.budget_invalid"));
    } else if (code === "budget_fx_required") {
      // The limit is fine; what is missing is the rate, so that is the field
      // that says so and takes the focus.
      refuseBudgetField(document.getElementById("usageBudgetFxInput"), t("error.budget_fx_required"));
    } else {
      showToast(error.message, "error");
    }
  }
}

async function saveBudgetFx(value) {
  try {
    await apiFetch("/api/admin/budget/fx", {
      method: "PUT",
      body: JSON.stringify({ usd_rub: value }),
    });
    showToast(t("usage.budget.fxSaved"), "success");
    await loadBudget();
  } catch (error) {
    // The service refuses a rate with the budget's code; the console knows
    // which form it sent, so the line under the field names the rate's rule.
    if (error && error.code === "budget_invalid") {
      refuseBudgetField(document.getElementById("usageBudgetFxInput"), t("usage.budget.fxInvalid"));
    } else {
      showToast(error.message, "error");
    }
  }
}

function bindBudgetControls() {
  const limitForm = document.getElementById("usageBudgetLimitForm");
  const limitInput = document.getElementById("usageBudgetLimitInput");
  const clear = document.getElementById("usageBudgetClearBtn");
  const fxForm = document.getElementById("usageBudgetFxForm");
  const fxInput = document.getElementById("usageBudgetFxInput");
  if (limitForm && limitInput) {
    limitForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const parsed = parseDecimalField(limitInput.value, {
        fraction: FIELD_LIMITS.budgetFraction,
        min: 0,
        max: FIELD_LIMITS.budgetMaxRub,
      });
      if (!parsed.ok) {
        refuseBudgetField(limitInput, fieldProblem(parsed.error, {
          digits: FIELD_LIMITS.budgetFraction,
          min: fieldBound(0),
          max: fieldBound(FIELD_LIMITS.budgetMaxRub),
          example: decimalExample("1500.50"),
        }));
        return;
      }
      await saveBudgetLimit(parsed.value);
    });
    limitInput.addEventListener("input", () => acceptBudgetEdit(limitInput));
  }
  if (clear) {
    clear.addEventListener("click", () => {
      acceptBudgetEdit(limitInput);
      void saveBudgetLimit(null);
    });
  }
  if (fxForm && fxInput) {
    fxForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const parsed = parseDecimalField(fxInput.value, {
        fraction: FIELD_LIMITS.fxFraction,
        min: FIELD_LIMITS.fxMin,
        max: FIELD_LIMITS.fxMax,
      });
      if (!parsed.ok) {
        refuseBudgetField(fxInput, fieldProblem(parsed.error, {
          digits: FIELD_LIMITS.fxFraction,
          min: fieldBound(FIELD_LIMITS.fxMin),
          max: fieldBound(FIELD_LIMITS.fxMax),
          example: decimalExample("92.5"),
        }));
        return;
      }
      await saveBudgetFx(parsed.value);
    });
    fxInput.addEventListener("input", () => acceptBudgetEdit(fxInput));
  }
}

async function loadUsageSummary() {
  const seq = ++usageLoadSeq;
  const params = new URLSearchParams();
  if (usageGranularity === "range" && usageRangeQuery) {
    if (usageRangeQuery.from) params.set("from", usageRangeQuery.from);
    if (usageRangeQuery.to) params.set("to", usageRangeQuery.to);
    if (usageRangeQuery.bucket) params.set("bucket", usageRangeQuery.bucket);
  } else {
    params.set("granularity", usageGranularity);
    if (usageAnchor) params.set("anchor", usageAnchor);
  }
  usageChartData = null;
  usageChartHover = -1;
  try {
    const summary = await apiFetch(`/api/moderation/usage/summary?${params.toString()}`);
    if (seq !== usageLoadSeq) return;
    usageSummary = summary;
    usageError = "";
    usageTimelinePage = 0;
    const period = summary.period || {};
    usageChartData = { bucket: period.bucket, points: Array.isArray(summary.by_period) ? summary.by_period : [] };
    if (usageGranularity === "range") {
      usageRangeQuery = { ...(usageRangeQuery || {}), from: period.from_at, to: period.to_at, bucket: period.bucket };
    }
    syncUsageRangeFields(period);
  } catch (error) {
    if (seq !== usageLoadSeq) return;
    usageError = error.message || String(error);
  }
  renderUsage();
}

// The chart's own fields name the range; a preset fills them first.
function loadUsageRange(preset) {
  usageGranularity = "range";
  usageAnchor = null;
  usageRangeQuery = {
    from: usageChartFrom.value,
    to: usageChartTo.value,
    bucket: usageChartBucket.value,
    preset: preset || "",
  };
  usageSummary = null;
  renderUsage();
  void loadUsageSummary();
}

async function loadUsage() {
  if (!isModeratorAuthorized) {
    usageOverview = null;
    usageSummary = null;
    usageRates = null;
    usageModelChoices = {};
    usageFreshness = null;
    usageChartData = null;
    usageError = "";
    usageOverviewError = "";
    renderUsage();
    return;
  }
  try {
    const [overview, rates] = await Promise.all([
      apiFetch("/api/moderation/usage/overview"),
      apiFetch("/api/moderation/usage/rates"),
    ]);
    usageOverview = overview;
    usageRates = rates.rates || [];
    usageModelChoices = rates.models && typeof rates.models === "object" ? rates.models : {};
    usageFreshness = Array.isArray(rates.checks) ? rates.checks : null;
    usageOverviewError = "";
  } catch (error) {
    usageOverviewError = error.message || String(error);
  }
  applyUsageDateWindow();
  await loadUsageSummary();
}

// Arrows step a calendar period by its own kind and a named range by its own length.
function usageShiftRange(direction) {
  const period = usageSummary && usageSummary.period;
  if (!period) return;
  if (usageGranularity === "range") {
    const from = new Date(`${period.from_at}:00Z`);
    const to = new Date(`${period.to_at}:00Z`);
    if (Number.isNaN(from.getTime()) || Number.isNaN(to.getTime())) return;
    const span = Math.max(60_000, to.getTime() - from.getTime());
    usageRangeQuery = {
      from: new Date(from.getTime() + direction * span).toISOString().slice(0, 16),
      to: new Date(to.getTime() + direction * span).toISOString().slice(0, 16),
      bucket: period.bucket,
      preset: "",
    };
  } else if (direction < 0) {
    usageAnchor = usageShiftDay(usageCalendarStart(period), -1);
  } else {
    if (period.is_current) return;
    usageAnchor = usageShiftDay(period.to, 1);
  }
  void loadUsageSummary();
}

usagePrevBtn.addEventListener("click", () => usageShiftRange(-1));
usageNextBtn.addEventListener("click", () => usageShiftRange(1));
usageCurrentBtn.addEventListener("click", () => {
  usageAnchor = null;
  usageSummary = null;
  renderUsage();
  void loadUsageSummary();
});
document.getElementById("tab-usage").addEventListener("click", () => {
  if (isModeratorAuthorized) void loadUsage();
  if (isModeratorAuthorized) void loadBudget();
});

// --- Spend chart ---------------------------------------------------------------
//
// A line or a histogram of the summary's buckets -- the same hours, days,
// months or years the rows under it list. One currency at a time: dollars
// and roubles are never on the same axis.

// The desk's wall clock as `YYYY-MM-DDTHH:MM`, the value a datetime-local field takes.
function usageLocalNow() {
  return wallClockIn(deskTimezone || "Europe/Moscow", new Date());
}

function usageShiftLocal(value, { days = 0, months = 0 } = {}) {
  const date = new Date(`${value}:00Z`);
  if (Number.isNaN(date.getTime())) return value;
  date.setUTCMonth(date.getUTCMonth() + months);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 16);
}

// The spend range and a price's start run from `USAGE_EARLIEST_DAY` (a static
// `min` in the markup) to tomorrow on the desk's clock (`app/api/usage.py`,
// `app/usage_rate_sync.py`). Set on every load of the tab, so a console left
// open overnight moves its window with the day.
function applyUsageDateWindow() {
  const tomorrow = usageShiftLocal(usageLocalNow(), { days: 1 });
  usageChartFrom.max = tomorrow;
  usageChartTo.max = tomorrow;
  usageRateFromField.max = tomorrow.slice(0, 10);
}

function applyUsageChartPreset(preset) {
  const now = usageLocalNow();
  const plans = {
    day: { from: usageShiftLocal(now, { days: -1 }), bucket: "hour" },
    week: { from: usageShiftLocal(now, { days: -7 }), bucket: "day" },
    month: { from: usageShiftLocal(now, { days: -30 }), bucket: "day" },
    year: { from: usageShiftLocal(now, { months: -12 }), bucket: "month" },
  };
  const plan = plans[preset] || plans.month;
  usageChartFrom.value = plan.from;
  usageChartTo.value = now;
  usageChartBucket.value = plan.bucket;
}

function usageChartValue(point) {
  const raw = point && point.totals ? point.totals[usageChartCurrency] : undefined;
  return raw === undefined ? 0 : Number(raw) || 0;
}

function usageChartLabel(point, bucket, { long = false } = {}) {
  const date = new Date(`${point.from}:00Z`);
  if (Number.isNaN(date.getTime())) return point.key;
  const locale = dateLocale();
  const utc = { timeZone: "UTC" };
  if (bucket === "hour") {
    const time = new Intl.DateTimeFormat(locale, { ...utc, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(date);
    return long ? `${new Intl.DateTimeFormat(locale, { ...utc, day: "numeric", month: "short" }).format(date)} ${time}` : time;
  }
  if (bucket === "day") return new Intl.DateTimeFormat(locale, { ...utc, day: "numeric", month: long ? "long" : "short" }).format(date);
  if (bucket === "month") return new Intl.DateTimeFormat(locale, { ...utc, month: long ? "long" : "short", year: long ? "numeric" : "2-digit" }).format(date);
  return new Intl.DateTimeFormat(locale, { ...utc, year: "numeric" }).format(date);
}

function usageChartGeometry() {
  const width = usageChartCanvas.clientWidth || 600;
  const height = usageChartCanvas.clientHeight || 260;
  return { width, height, left: 56, right: 12, top: 14, bottom: 30 };
}

function drawUsageChart() {
  const ctx = usageChartCanvas.getContext("2d");
  if (!ctx) return;
  const dpr = window.devicePixelRatio || 1;
  const { width, height, left, right, top, bottom } = usageChartGeometry();
  usageChartCanvas.width = Math.round(width * dpr);
  usageChartCanvas.height = Math.round(height * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const styles = getComputedStyle(document.documentElement);
  const ink = styles.getPropertyValue("--ink-soft").trim() || "#4f5c58";
  const accent = styles.getPropertyValue("--accent").trim() || "#1257d5";
  const border = styles.getPropertyValue("--border").trim() || "#d8d3c8";
  const points = usageChartData && Array.isArray(usageChartData.points) ? usageChartData.points : [];
  if (!points.length) return;
  const bucket = usageChartData.bucket;
  const values = points.map(usageChartValue);
  const maxValue = Math.max(...values, 0);
  const plotW = width - left - right;
  const plotH = height - top - bottom;
  // A "nice" top for the axis: 1, 2, 5 × 10^n above the maximum.
  const rough = maxValue > 0 ? maxValue / 4 : 1;
  const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
  const step = [1, 2, 5, 10].map((m) => m * magnitude).find((candidate) => candidate >= rough) || magnitude;
  const axisTop = maxValue > 0 ? Math.ceil(maxValue / step) * step : step * 4;
  const y = (value) => top + plotH - (value / axisTop) * plotH;
  const slot = plotW / points.length;
  const x = (index) => left + slot * index + slot / 2;

  ctx.font = "11px Manrope, 'Segoe UI', sans-serif";
  ctx.fillStyle = ink;
  ctx.strokeStyle = border;
  ctx.lineWidth = 1;
  for (let tick = 0; tick <= axisTop + 1e-9; tick += step) {
    const yy = y(tick);
    ctx.beginPath();
    ctx.moveTo(left, yy);
    ctx.lineTo(width - right, yy);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(usageMoney(tick, usageChartCurrency).replace(/[\s ]/g, " "), left - 6, yy);
  }
  const labelEvery = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(plotW / 70))));
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  let lastLabelAt = -Infinity;
  points.forEach((point, index) => {
    const isLast = index === points.length - 1;
    if (index % labelEvery !== 0 && !isLast) return;
    // The last label is worth drawing only when it does not sit on the previous one.
    if (isLast && index - lastLabelAt < labelEvery * 0.6) return;
    lastLabelAt = index;
    ctx.fillText(usageChartLabel(point, bucket), x(index), top + plotH + 8);
  });

  if (usageChartType === "bars") {
    const barW = Math.max(2, Math.min(slot * 0.68, 48));
    points.forEach((point, index) => {
      const value = values[index];
      const h = value > 0 ? Math.max(1, y(0) - y(value)) : 0;
      ctx.fillStyle = index === usageChartHover ? accent : `${accent}cc`;
      if (h > 0) ctx.fillRect(x(index) - barW / 2, y(value), barW, h);
      else if (point.calls > 0) {
        // Calls without a priced sum: a hairline so the gap is visibly "no data", not "nothing".
        ctx.fillStyle = border;
        ctx.fillRect(x(index) - barW / 2, y(0) - 1, barW, 1);
      }
    });
  } else {
    ctx.beginPath();
    points.forEach((point, index) => {
      const px = x(index);
      const py = y(values[index]);
      if (index === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.stroke();
    ctx.lineTo(x(points.length - 1), y(0));
    ctx.lineTo(x(0), y(0));
    ctx.closePath();
    ctx.fillStyle = `${accent}22`;
    ctx.fill();
    points.forEach((point, index) => {
      if (points.length > 120 && index !== usageChartHover) return;
      ctx.beginPath();
      ctx.arc(x(index), y(values[index]), index === usageChartHover ? 4.5 : 2.5, 0, Math.PI * 2);
      ctx.fillStyle = accent;
      ctx.fill();
    });
  }
}

function renderUsageChartFrame() {
  usageChartNotice.classList.add("hidden");
  usageChartTip.classList.add("hidden");
  const points = usageChartData && Array.isArray(usageChartData.points) ? usageChartData.points : [];
  const currencies = new Set();
  points.forEach((point) => Object.keys(point.totals || {}).forEach((code) => currencies.add(code)));
  usageChartCurrencyBox.classList.toggle("hidden", currencies.size < 2);
  if (currencies.size && !currencies.has(usageChartCurrency)) usageChartCurrency = currencies.has("RUB") ? "RUB" : Array.from(currencies)[0];
  usageChartCurrencyBox.querySelectorAll("[data-currency]").forEach((button) => {
    const active = button.dataset.currency === usageChartCurrency;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  usageChartLineBtn.classList.toggle("is-active", usageChartType === "line");
  usageChartLineBtn.setAttribute("aria-pressed", String(usageChartType === "line"));
  usageChartBarsBtn.classList.toggle("is-active", usageChartType === "bars");
  usageChartBarsBtn.setAttribute("aria-pressed", String(usageChartType === "bars"));

  if (usageError) {
    usageChartNotice.textContent = t("usage.chart.failed", { detail: usageError });
    usageChartNotice.classList.remove("hidden");
    usageChartSummary.textContent = "";
    drawUsageChart();
    return;
  }
  if (!usageChartData) {
    usageChartNotice.textContent = t("usage.calculating");
    usageChartNotice.classList.remove("hidden");
    usageChartSummary.textContent = "";
    drawUsageChart();
    return;
  }
  const calls = points.reduce((sum, point) => sum + (Number(point.calls) || 0), 0);
  if (!calls) {
    usageChartNotice.textContent = t("usage.chart.empty");
    usageChartNotice.classList.remove("hidden");
  }
  const totals = {};
  points.forEach((point) => Object.entries(point.totals || {}).forEach(([code, amount]) => {
    totals[code] = (totals[code] || 0) + (Number(amount) || 0);
  }));
  const parts = Object.keys(totals).sort((a, b) => (a === "RUB" ? -1 : b === "RUB" ? 1 : a.localeCompare(b)))
    .map((code) => usageMoney(totals[code], code));
  usageChartSummary.textContent = t("usage.chart.summary", {
    points: points.length,
    bucket: t(`usage.chart.bucket.${usageChartData.bucket}`).toLowerCase(),
    total: parts.join(" · ") || "—",
    calls: usagePlural(calls, "usage.calls"),
  });
  drawUsageChart();
}

usageChartLineBtn.addEventListener("click", () => { usageChartType = "line"; renderUsageChartFrame(); });
usageChartBarsBtn.addEventListener("click", () => { usageChartType = "bars"; renderUsageChartFrame(); });
usageChartPresets.addEventListener("click", (event) => {
  const button = event.target.closest("[data-preset]");
  if (!button) return;
  applyUsageChartPreset(button.dataset.preset);
  loadUsageRange(button.dataset.preset);
});
usageChartCurrencyBox.addEventListener("click", (event) => {
  const button = event.target.closest("[data-currency]");
  if (!button) return;
  usageChartCurrency = button.dataset.currency;
  renderUsageChartFrame();
});
usageChartApplyBtn.addEventListener("click", () => loadUsageRange(""));
usageChartCanvas.addEventListener("mousemove", (event) => {
  const points = usageChartData && Array.isArray(usageChartData.points) ? usageChartData.points : [];
  if (!points.length) return;
  const rect = usageChartCanvas.getBoundingClientRect();
  const { width, left, right } = usageChartGeometry();
  const slot = (width - left - right) / points.length;
  const index = Math.min(points.length - 1, Math.max(0, Math.floor((event.clientX - rect.left - left) / slot)));
  if (index !== usageChartHover) {
    usageChartHover = index;
    drawUsageChart();
  }
  const point = points[index];
  const money = usageTotals(point.totals) || (Number(point.calls) > 0 ? t("usage.badge.noUsage") : "—");
  usageChartTip.textContent = `${usageChartLabel(point, usageChartData.bucket, { long: true })} · ${money} · ${usagePlural(Number(point.calls) || 0, "usage.calls")}`;
  usageChartTip.style.left = `${left + slot * index + slot / 2 + 8}px`;
  usageChartTip.style.top = "14px";
  usageChartTip.classList.remove("hidden");
});
usageChartCanvas.addEventListener("mouseleave", () => {
  usageChartHover = -1;
  usageChartTip.classList.add("hidden");
  drawUsageChart();
});
window.addEventListener("resize", () => { if (usageChartData) drawUsageChart(); });
applyUsageChartPreset("month");

// --- Price list upkeep --------------------------------------------------------
//
// Per provider: when the prices were last confirmed by a source, or that
// there is none and a person entered them. A failed check is shown with
// its reason, never hidden behind a price that merely looks current.

function usageStamp(value) {
  if (!value) return "";
  return formatPublishStamp(value);
}

function renderUsageFreshness() {
  usageFreshnessBox.replaceChildren();
  if (!Array.isArray(usageFreshness)) return;
  usageFreshness.forEach((entry) => {
    const row = document.createElement("div");
    row.className = "usage-freshness-row";
    const name = document.createElement("b");
    name.textContent = usageProviderLabel(entry.provider);
    const badge = document.createElement("span");
    badge.className = `usage-freshness-badge is-${entry.status}`;
    badge.textContent = t(`usage.fresh.${entry.status}`);
    row.append(name, badge, document.createElement("br"));
    let text = "";
    if (entry.status === "fresh" || entry.status === "stale") {
      text = entry.last_ok_at
        ? t("usage.fresh.confirmed", { stamp: usageStamp(entry.last_ok_at) })
        : t("usage.fresh.never");
    } else if (entry.status === "failed") {
      text = entry.last_ok_at
        ? t("usage.fresh.lastGood", { stamp: usageStamp(entry.last_ok_at) })
        : t("usage.fresh.never");
    } else {
      text = entry.manual_at
        ? t("usage.fresh.manualAt", { stamp: usageStamp(entry.manual_at), by: entry.manual_by || "" })
        : t("usage.fresh.manualNone");
    }
    row.append(document.createTextNode(text));
    if (entry.status === "failed" && entry.detail) {
      const detail = document.createElement("span");
      detail.className = "usage-freshness-detail";
      detail.textContent = t("usage.fresh.failedDetail", { detail: entry.detail, stamp: usageStamp(entry.last_checked_at) });
      row.append(detail);
    }
    usageFreshnessBox.append(row);
  });
}

// The model list of the rate form: what the service is configured to call,
// what the ledger has billed and what the price list already names -- plus
// the provider-wide `*` and a free-text escape hatch for an id none of them know.
function renderUsageRateModels(preferred) {
  const provider = usageRateProvider.value;
  const wanted = preferred !== undefined ? preferred : usageRateModel.value;
  usageRateModel.replaceChildren();
  const known = Array.isArray(usageModelChoices[provider]) ? usageModelChoices[provider] : [];
  known.forEach((model) => {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = model;
    usageRateModel.append(option);
  });
  const any = document.createElement("option");
  any.value = "*";
  any.textContent = t("usage.rates.anyModelOption");
  const custom = document.createElement("option");
  custom.value = USAGE_CUSTOM_MODEL;
  custom.textContent = t("usage.rates.customModel");
  usageRateModel.append(any, custom);
  const values = Array.from(usageRateModel.options).map((option) => option.value);
  if (wanted && values.includes(wanted)) usageRateModel.value = wanted;
  else if (wanted && wanted !== USAGE_CUSTOM_MODEL) {
    usageRateModel.value = USAGE_CUSTOM_MODEL;
    usageRateModelCustom.value = wanted;
  } else usageRateModel.value = values[0];
  usageRateModelCustomField.classList.toggle("hidden", usageRateModel.value !== USAGE_CUSTOM_MODEL);
  applyUsageRateWindows(false);
}

// The window select offers the windows the chosen pair is sold in and no
// other. `reset` starts from the first of them, as a new provider does; a
// window the pair does not take moves there too.
function applyUsageRateWindows(reset) {
  const model = usageRateModel.value === USAGE_CUSTOM_MODEL ? usageRateModelCustom.value.trim() : usageRateModel.value;
  const offered = usageRateWindows(usageRateProvider.value, model);
  Array.from(usageRateWindow.options).forEach((option) => {
    const off = !offered.includes(option.value);
    option.hidden = off;
    option.disabled = off;
  });
  if (reset || !offered.includes(usageRateWindow.value)) usageRateWindow.value = offered[0];
}

usageRateProvider.addEventListener("change", () => {
  renderUsageRateModels("");
  // The provider says what it sells and in which currency; the reader can still override.
  usageRateUnit.value = usageDefaultUnit(usageRateProvider.value);
  usageRateCurrency.value = usageRateProvider.value === "deepseek" ? "USD" : "RUB";
  applyUsageRateWindows(true);
});
usageRateModel.addEventListener("change", () => {
  const custom = usageRateModel.value === USAGE_CUSTOM_MODEL;
  usageRateModelCustomField.classList.toggle("hidden", !custom);
  if (custom) usageRateModelCustom.focus();
  applyUsageRateWindows(false);
});
usageRateModelCustom.addEventListener("input", () => applyUsageRateWindows(false));

// Fill the form with what a "no rate" badge says is missing; the price is for the reader.
function prefillUsageRate(spec) {
  if (!spec || !isAdmin) return;
  hideUsageTip();
  usageRateProvider.value = spec.provider;
  renderUsageRateModels(spec.model);
  usageRateUnit.value = spec.unit || usageDefaultUnit(spec.provider);
  usageRateWindow.value = spec.window || "any";
  applyUsageRateWindows(false);
  usageRateCurrency.value = spec.provider === "deepseek" ? "USD" : "RUB";
  if (spec.effective_from) usageRateFromField.value = spec.effective_from;
  usageRateForm.open = true;
  usageRateHint.textContent = t("usage.rates.prefilled", {
    provider: usageProviderLabel(spec.provider),
    model: spec.model === "*" ? t("usage.rates.anyModel") : spec.model,
    unit: usageRateUnitLabel(usageRateUnit.value),
  });
  usageRateForm.scrollIntoView({ behavior: "smooth", block: "nearest" });
  usageRatePrice.focus();
}

async function syncUsageRates() {
  if (usageRatesBusy) return;
  usageRatesBusy = true;
  usageRatesSyncBtn.disabled = true;
  try {
    const result = await apiFetch("/api/moderation/usage/rates/sync", { method: "POST" });
    const failed = (result.checks || []).filter((check) => check.status === "failed");
    showToast(failed.length ? t("usage.rates.syncFailed", { count: failed.length }) : t("usage.rates.synced"), failed.length ? "error" : "success");
    await loadUsage();
  } catch (error) {
    showToast(t("usage.rates.syncError", { detail: error.message || String(error) }), "error");
  } finally {
    usageRatesBusy = false;
    usageRatesSyncBtn.disabled = false;
  }
}

async function saveUsageRate() {
  if (usageRatesBusy) return;
  const model = usageRateModel.value === USAGE_CUSTOM_MODEL ? usageRateModelCustom.value.trim() : usageRateModel.value;
  const payload = {
    provider: usageRateProvider.value,
    model,
    unit: usageRateUnit.value,
    window: usageRateWindow.value,
    currency: usageRateCurrency.value,
    price: usageRatePrice.value.trim(),
    effective_from: usageRateFromField.value,
    note: usageRateNote.value.trim(),
  };
  if (!payload.model) {
    usageRateHint.textContent = t("usage.rates.fillModel");
    usageRateModelCustom.focus();
    return;
  }
  if (!payload.price || !payload.effective_from) {
    usageRateHint.textContent = t("usage.rates.fillFields");
    return;
  }
  // Read the way the service reads a price (six decimals, a finite number up
  // to a million units), so "Infinity" or a sub-micro price is refused under
  // the field instead of after a round trip.
  const price = parseDecimalField(payload.price, {
    fraction: FIELD_LIMITS.priceFraction,
    min: 0,
    max: FIELD_LIMITS.priceMax,
  });
  if (!price.ok) {
    setFieldError(usageRatePrice, fieldProblem(price.error, {
      digits: FIELD_LIMITS.priceFraction,
      min: fieldBound(0),
      max: fieldBound(FIELD_LIMITS.priceMax),
      example: decimalExample("1380.50"),
    }));
    return;
  }
  payload.price = price.value;
  usageRatesBusy = true;
  usageRateSaveBtn.disabled = true;
  usageRateHint.textContent = "";
  try {
    const result = await apiFetch("/api/moderation/usage/rates", { method: "POST", body: JSON.stringify(payload) });
    usageRateHint.textContent = t("usage.rates.saved", { repriced: result.repriced });
    if (result.superseded_from) {
      usageRateHint.textContent += ` ${t("usage.rates.superseded", { date: usageDateLabel(String(result.superseded_from).slice(0, 10)) })}`;
    }
    showToast(t("usage.rates.saved", { repriced: result.repriced }), "success");
    usageRatePrice.value = "";
    await loadUsage();
  } catch (error) {
    usageRateHint.textContent = t("usage.rates.saveFailed", { detail: error.message || String(error) });
  } finally {
    usageRatesBusy = false;
    usageRateSaveBtn.disabled = false;
  }
}

usageRatesSyncBtn.addEventListener("click", () => void syncUsageRates());
usageRateSaveBtn.addEventListener("click", () => void saveUsageRate());
usageRatePrice.addEventListener("input", () => clearFieldError(usageRatePrice));
usageRateFromField.value = usageLocalNow().slice(0, 10);
applyUsageDateWindow();
renderUsageRateModels("");

function activateTab(tab) {
  if (tab.classList.contains("restricted") && !isModeratorAuthorized) {
    showToast(t("auth.required"), "error");
    return;
  }
  // Вкладка «Доступ» открыта любой учётной записи, но не посетителю без неё.
  if (tab.classList.contains("account-tab") && !hasAccount) {
    showToast(t("auth.required"), "error");
    return;
  }
  tabs.forEach((item) => {
    const active = item === tab;
    item.classList.toggle("active", active);
    item.setAttribute("aria-selected", String(active));
    item.tabIndex = active ? 0 : -1;
  });
  panels.forEach((panel) => {
    const active = panel.id === tab.dataset.tab;
    panel.classList.toggle("active", active);
    panel.hidden = !active;
  });
}

tabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    activateTab(tab);
  });
  tab.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const availableTabs = Array.from(tabs).filter((item) => {
      if (item.classList.contains("restricted")) return isModeratorAuthorized;
      if (item.classList.contains("account-tab")) return hasAccount;
      return true;
    });
    const currentIndex = availableTabs.indexOf(tab);
    let nextIndex = currentIndex;
    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % availableTabs.length;
    if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + availableTabs.length) % availableTabs.length;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = availableTabs.length - 1;
    availableTabs[nextIndex].focus();
    activateTab(availableTabs[nextIndex]);
  });
});

// --- Transparency of the day (step DS-4.3) ------------------------------------------------------
//
// `docs/discovery/12-topic-intake-ux.md` U2 (д), Д1-Д3; `02-product.md` FB-05 and COST-04;
// decision R-D48; change `discovery-feedback-v1`. What the search by the topic's description
// did and what it costs, in words made here from the codes and numbers the service sends:
// - the banner of a draft whose issue is short or thin (Д1) and the chip of its line in the
//   queue: «нашлось N из K», the window searched, the extra search, «материалы других тем не
//   добавлялись»; a day of the usual sources standing in for the search says why;
// - «Сводка дня» (Д2): the line of the search in words in place of the English diagnostics,
//   which stay in the line's title -- the markup of `#public-feed` is not touched;
// - the stages of the day's run -- claim, search, cutoff, issue -- in the queue's block of a
//   day without a draft and on «Контроль выпуска», where «Собрать всё равно» and «Искать
//   заново» stand in place of the scheduler's English line (Д3);
// - before «Собрать черновик дня» of a day of `live` without a pool: «до N ₽» of the quick
//   search it runs first, and who pays (R-D48);
// - «Расходы»: the lines of the search -- its requests, Wordstat, the vectors, the grades, the
//   brief -- and the owner's day limits of it.
// Never «v1» or «v2» in a word; a state, never red: red is an action that broke (guide §2.4).

// The reasons of a run, a pool or a day with words of their own; another code is said
// generically -- the service sends codes, never a sentence (I-D12).
const RUN_REASON_TOPIC_CODES = new Set([
  "brief_changed", "policy_changed", "topic_not_allowed", "not_allowed", "stale_brief_version", "held_for_review",
]);
const RUN_REASON_CODES = new Set([
  "late_operations", "lost_operations", "pages_pending", "ranking_failed", "vectors_unavailable", "grades_unavailable",
  "grades_partial", "run_cap", "platform_cap", "fx_missing", "search_limit", "registers_stale", "early_window",
  "feeds_only", "shortfall_round_held", "no_results", "discovery_off", "thin_day", "issue_empty", "no_run",
  "run_failed", "run_late", "pool_lost",
]);
// The search or the money it needs was out of reach for a while: one sentence for all of them.
const RUN_REASON_UNAVAILABLE_CODES = new Set([
  "store_missing", "breaker_open", "hourly_limit", "not_configured", "billing_refused", "ranking_billing_refused",
  "vectors_not_configured", "vectors_refused", "grades_not_configured", "not_sent", "top_up_defect",
]);
// The day limits in the order «Расходы» lists them; the ones per topic follow, by topic.
const USAGE_DAY_LIMIT_ORDER = [
  "search", "search_sync", "wordstat", "preview", "preview_sync", "brief_parse", "brief_save", "search_again", "build_anyway",
];
// The category of the ledger a line of the search's spend is billed under: whose unpriced
// reasons its badge explains.
const USAGE_DISCOVERY_CATEGORY = Object.freeze({
  search: "search", search_sync: "search", wordstat: "search", embedding: "embedding", grades: "text", topic: "text",
});

// The price of the top-up today's «Собрать черновик дня» would run first (`top_up` of today's day).
let topUpOffer = null;
let topUpTicket = 0;
// The day of `live` the release card shows (`discovery_day` of the pipeline's status).
let opsLiveDayData = null;
// The owner's day limits of the search for «Расходы» (`limits` of today's day).
let usageDayLimits = null;
let usageDayLimitsTicket = 0;

function runReasonText(code) {
  const value = String(code || "");
  if (!value) return "";
  if (RUN_REASON_TOPIC_CODES.has(value)) return t("runReason.topic");
  if (RUN_REASON_CODES.has(value)) return t(`runReason.${value}`);
  if (RUN_REASON_UNAVAILABLE_CODES.has(value)) return t("runReason.unavailable");
  return t("runReason.other");
}

function transparencyNumber(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

// --- the draft: the banner and the queue's chip (Д1) ---

// The lines of a draft's banner, from what it says of its search (`discovery_issue`):
// nothing for a full issue, or for a draft the search had no part in.
function thinDayLines(issue) {
  if (!issue) return [];
  if (issue.source === "fallback") {
    const reason = runReasonText(issue.fallback);
    return [reason ? t("thinDay.fallbackWhy", { reason }) : t("thinDay.fallback")];
  }
  const found = transparencyNumber(issue.found);
  const k = transparencyNumber(issue.k);
  const lines = [];
  if (issue.built_anyway) {
    lines.push(t("thinDay.builtAnyway", { found: found === null ? 0 : found, need: transparencyNumber(issue.need) || 3 }));
  } else if (found !== null && k !== null && found < k) {
    lines.push(t("thinDay.short", { found, k }));
  } else {
    return [];
  }
  const hours = transparencyNumber(issue.window_hours);
  if (hours) lines.push(t(issue.round === "sent" ? "thinDay.windowRound" : "thinDay.window", { hours }));
  else if (issue.round === "sent") lines.push(t("thinDay.round"));
  lines.push(t("thinDay.noOthers"));
  return lines;
}

// The banner over the draft's sources: a notice, not red (FB-05); the tip under it.
function renderThinDayNotice(draft) {
  const box = document.getElementById("draftThinDayNotice");
  if (!box) return;
  const issue = draft ? draft.discovery_issue : null;
  const lines = thinDayLines(issue);
  box.replaceChildren();
  box.classList.toggle("hidden", !lines.length);
  if (!lines.length) return;
  box.appendChild(discoveryNode("p", "thin-day-notice__line", lines.join(" ")));
  if (issue.source !== "fallback") box.appendChild(discoveryNode("p", "thin-day-notice__tip", t("thinDay.tip")));
}

// The chip of a draft's line in the queue: «нашлось N из K», nothing for a full issue.
function thinDayChipText(draft) {
  const issue = draft && draft.discovery_issue;
  if (!issue || issue.source !== "pool") return "";
  const found = transparencyNumber(issue.found);
  const k = transparencyNumber(issue.k);
  if (found === null || k === null || found >= k) return "";
  return t("thinDay.chip", { found, k });
}

// --- «Сводка дня» (Д2) ---

// The line of «Сводка дня» for a draft of the search: the issue, the window and the round of the
// ladder, a short or thin day, a pool cut short and why -- or why the usual sources wrote it.
function daySummaryDiscoveryText(issue) {
  if (!issue) return "";
  if (issue.source === "fallback") {
    const reason = runReasonText(issue.fallback);
    return reason ? t("daySummary.fallbackWhy", { reason }) : t("daySummary.fallback");
  }
  const parts = [];
  const found = transparencyNumber(issue.found);
  const k = transparencyNumber(issue.k);
  parts.push(found !== null && k !== null ? t("daySummary.issue", { found, k }) : t("daySummary.pool"));
  const hours = transparencyNumber(issue.window_hours);
  if (hours) parts.push(t(issue.window === "extended" ? "daySummary.windowExtended" : "daySummary.window", { hours }));
  if (issue.round === "sent") parts.push(t("daySummary.round"));
  if (issue.built_anyway) parts.push(t("daySummary.builtAnyway"));
  else if (issue.outcome === "short" || issue.outcome === "thin") parts.push(t("daySummary.thin"));
  if (issue.run_state === "partial") {
    const reason = runReasonText(issue.reason);
    parts.push(reason ? t("daySummary.partialWhy", { reason }) : t("daySummary.partial"));
  }
  return parts.join(" · ");
}

// --- the stages of the day's run ---

// One stage of the day's run (`stages` of the day) in words, or "" for a stage there is nothing to say of.
function runStageText(stage) {
  if (!stage) return "";
  const time = liveDayTime(stage.at_local) || "—";
  const reason = runReasonText(stage.reason);
  if (stage.code === "claim") {
    if (stage.status === "top_up") return t("runStage.claim.top_up", { time });
    if (stage.status === "search_again") return t("runStage.claim.search_again", { time, attempt: Number(stage.attempt || 2) });
    return t("runStage.claim.schedule", { time });
  }
  if (stage.code === "search") {
    if (stage.status === "top_up") return t("runStage.search.top_up", { count: Number(stage.count || 0) });
    if (stage.status === "due") return t("runStage.search.due", { time });
    if (stage.status === "sending") return t("runStage.search.sending");
    if (stage.status === "sent") return t("runStage.search.sent");
    if (stage.status === "skipped" || stage.status === "not_sent") {
      return reason ? t("runStage.search.skippedWhy", { reason }) : t("runStage.search.skipped");
    }
    if (stage.status === "none") return reason ? t("runStage.search.noneWhy", { reason }) : t("runStage.search.none");
    return "";
  }
  if (stage.code === "cutoff") {
    if (stage.status === "due") return t("runStage.cutoff.due", { time });
    if (stage.status === "ready") return t("runStage.cutoff.ready");
    if (stage.status === "partial") return reason ? t("runStage.cutoff.partialWhy", { reason }) : t("runStage.cutoff.partial");
    if (stage.status === "failed") return reason ? t("runStage.cutoff.failedWhy", { reason }) : t("runStage.cutoff.failed");
    return "";
  }
  if (stage.code === "issue") {
    const found = Number(stage.found || 0);
    if (stage.status === "thin") return t("runStage.issue.thin", { found, need: Number(stage.need || 3) });
    if (stage.status === "short") return t("runStage.issue.short", { found, k: Number(stage.k || 0) });
    if (stage.status === "full") return t("runStage.issue.full", { found, k: Number(stage.k || 0) });
  }
  return "";
}

// The stages of the day's run as a list, or `null` when there is no run to tell of.
function runStagesNode(day) {
  const stages = day && Array.isArray(day.stages) ? day.stages : [];
  const lines = stages.map(runStageText).filter(Boolean);
  if (!lines.length) return null;
  const box = discoveryNode("div", "run-stages");
  box.appendChild(discoveryNode("p", "run-stages__title", t("runStage.title")));
  const list = discoveryNode("ol", "run-stages__list");
  lines.forEach((line) => list.appendChild(discoveryNode("li", "run-stages__item", line)));
  box.appendChild(list);
  return box;
}

// --- the price of «Собрать черновик дня» (R-D48) ---

function topUpPayerText(offer) {
  if (offer.payer === "platform") return t("topUp.payer.platform");
  // The administrator on a moderator's desk does not pay for it.
  return !isAdmin || ownerScope === OWNER_SCOPE_OWN ? t("topUp.payer.own") : t("topUp.payer.owner");
}

// What «Собрать черновик дня» runs first on a day of `live` without a pool, and its price: "" for any other day.
function topUpHintText(day) {
  const offer = day && day.top_up;
  if (!offer) return "";
  const queries = Number(offer.queries || 5);
  if (offer.price_rub === null || offer.price_rub === undefined || offer.price_rub === "") {
    return t("topUp.priceUnknown", { queries });
  }
  return t("topUp.price", { queries, price: catalogRub(offer.price_rub), payer: topUpPayerText(offer) });
}

function renderTopUpPrice() {
  const hint = document.getElementById("generateTopUpPrice");
  if (!hint) return;
  const text = !ownerScopeIsAll() && topUpOffer ? topUpHintText({ top_up: topUpOffer }) : "";
  hint.textContent = text;
  // What the bound is made of, a hover away.
  if (text) hint.setAttribute("title", t("topUp.parts"));
  else hint.removeAttribute("title");
  hint.classList.toggle("hidden", !text);
}

// Today's day of the owner, read for the button «Собрать черновик дня»: it writes today's draft.
async function loadTopUpPrice() {
  topUpTicket += 1;
  const ticket = topUpTicket;
  topUpOffer = null;
  renderTopUpPrice();
  if (!isModeratorAuthorized || ownerScopeIsAll() || !deskToday) return;
  try {
    const known = deskLiveDay && deskLiveDay.date === deskToday ? deskLiveDay : null;
    const day = known || await apiFetch(liveDayPath(deskToday));
    if (ticket !== topUpTicket) return;
    topUpOffer = day && day.mode === "live" && day.top_up ? day.top_up : null;
  } catch (_) {
    // The search off on the service, a day that did not load: the button says what it always said.
    if (ticket === topUpTicket) topUpOffer = null;
  }
  renderTopUpPrice();
}

// --- «Контроль выпуска» (Д3) ---

// The scheduler's line of a day of `live` waiting for the moderator, in words: its English
// diagnostics stay in the line's title.
function pipelineStageWords(stage, data) {
  if (!stage || stage.code !== "discovery_day") return "";
  const day = data && data.discovery_day;
  if (day && day.state === "thin") {
    const found = Number(day.found || 0);
    return found
      ? t("liveDay.thin", { label: liveDayLabel(day), found, need: Number(day.need || 3) })
      : t("liveDay.empty", { label: liveDayLabel(day) });
  }
  if (day && day.state === "no_pool") return t("liveDay.noPool");
  return t("opsDay.waiting");
}

// The day of `live` without its draft on the release card: what the search did, the stages of its
// run, «Собрать всё равно» and «Искать заново» -- the block of the queue's day, the same buttons.
function renderOpsLiveDay(data) {
  opsLiveDayData = data && data.discovery_day && data.discovery_day.mode === "live" ? data.discovery_day : null;
  const box = document.getElementById("opsLiveDay");
  if (!box) return;
  box.replaceChildren();
  const day = opsLiveDayData;
  if (!day || ownerScopeIsAll()) {
    box.classList.add("hidden");
    return;
  }
  let block = liveDayNode(day);
  if (!block) {
    // A pool not yet written into a draft.
    block = discoveryNode("div", "notice live-day");
    block.setAttribute("role", "status");
    block.appendChild(discoveryNode("p", "live-day__line", t("opsDay.pool")));
    const stages = runStagesNode(day);
    if (stages) block.appendChild(stages);
  }
  box.appendChild(block);
  box.classList.remove("hidden");
}

// The language switched: the same day, its words again.
function rerenderOpsLiveDay() {
  renderOpsLiveDay(opsLiveDayData ? { discovery_day: opsLiveDayData } : null);
}

// --- «Расходы»: the lines of the search and its day limits (COST-04) ---

// The spend of the period on the search by the topic's description, a line a step it paid for.
function usageDiscoveryGroup() {
  const lines = usageSummary && Array.isArray(usageSummary.by_discovery) ? usageSummary.by_discovery : [];
  const rows = lines.map((entry) => usageRow(
    t(`usage.discovery.line.${entry.line}`),
    entry.totals,
    usageTokenLine(entry),
    usageBadgesFor(entry, (reason) => reason.category === USAGE_DISCOVERY_CATEGORY[entry.line]),
  ));
  return rows.length ? usageGroup("usage.group.discovery", rows) : null;
}

function usageDayLimitItem(label, entry) {
  const used = Number(entry.used || 0);
  const cap = Number(entry.cap || 0);
  const item = discoveryNode("li", "usage-limits__item");
  item.appendChild(discoveryNode("span", "usage-limits__name", label));
  const value = discoveryNode("span", "usage-limits__value", t("usage.limits.value", { used, cap }));
  // A limit spent is the accent, not red: nothing broke (guide §2.4).
  if (used >= cap) {
    value.classList.add("is-spent");
    value.appendChild(discoveryNode("span", "usage-limits__spent", ` · ${t("usage.limits.spent")}`));
  }
  item.appendChild(value);
  return item;
}

function renderUsageDayLimits() {
  const card = document.getElementById("usageDayLimits");
  const list = document.getElementById("usageDayLimitsList");
  if (!card || !list) return;
  const day = usageDayLimits;
  list.replaceChildren();
  card.classList.toggle("hidden", !day);
  if (!day) return;
  const lede = document.getElementById("usageDayLimitsLede");
  if (lede) lede.textContent = t("usage.limits.lede", { date: formatDeskDay(day.limits_day || day.date) });
  const limits = day.limits || {};
  USAGE_DAY_LIMIT_ORDER.forEach((name) => {
    if (limits[name]) list.appendChild(usageDayLimitItem(t(`usage.limits.${name}`), limits[name]));
  });
  (Array.isArray(day.topic_limits) ? day.topic_limits : []).forEach((entry) => {
    const label = localizedField(entry, "topic_label", "topic_label_en") || String(entry.topic || "");
    list.appendChild(usageDayLimitItem(t(`usage.limits.${entry.name}`, { label }), entry));
  });
  const note = document.getElementById("usageDayLimitsNote");
  if (note) {
    // In the shadow the platform pays for the search: its lines are not in the owner's spend.
    const shadow = day.mode === "shadow";
    note.textContent = shadow ? t("usage.limits.shadow") : "";
    note.classList.toggle("hidden", !shadow);
  }
}

// The owner's day of the search today: its limits -- spent in the shadow too -- for «Расходы».
async function loadUsageDayLimits() {
  usageDayLimitsTicket += 1;
  const ticket = usageDayLimitsTicket;
  usageDayLimits = null;
  if (!isModeratorAuthorized || ownerScopeIsAll()) {
    renderUsageDayLimits();
    return;
  }
  // The limits are always today's, whatever day the route is asked about.
  const date = deskToday || new Date().toISOString().slice(0, 10);
  try {
    const day = await apiFetch(liveDayPath(date));
    if (ticket !== usageDayLimitsTicket) return;
    usageDayLimits = day && day.mode && day.mode !== "off" && day.limits_day ? day : null;
  } catch (_) {
    // The search off on the service, or for this owner: there are no limits of it to show.
    if (ticket === usageDayLimitsTicket) usageDayLimits = null;
  }
  renderUsageDayLimits();
}

// --- new passwords: the rule, the strength meter, the generator ---
//
// Every field where a person chooses a password -- registration, an
// invitation, a change in «Доступ», a reset by link -- states the service's
// rule, rates what is typed and offers a generated password of the chosen
// complexity (`moderator-password-policy-v1`, OR-9). The service decides
// (`validate_new_password`, `app/auth_accounts.py`). The console repeats the
// parts it can check without the account -- the length, the edges, the login
// and the mailbox -- so that refusal is a sentence under the field before any
// request; the meter is advice and refuses nothing. Nothing here is stored or
// sent anywhere.

const PASSWORD_POLICY = Object.freeze({
  min: FIELD_LIMITS.passwordMin,
  max: FIELD_LIMITS.password,
  // The generator's own ceiling: past every preset, far under the rule's.
  generatedMax: 64,
});

// What a browser's or a manager's own generator reads (`passwordrules`).
const PASSWORD_RULES_HINT = `minlength: ${PASSWORD_POLICY.min}; maxlength: ${PASSWORD_POLICY.max};`;

// No look-alikes: 0 O 1 l I never appear, so a password read off a screen
// or a sheet of paper is typed back right.
const PASSWORD_SETS = Object.freeze({
  lower: "abcdefghijkmnopqrstuvwxyz",
  upper: "ABCDEFGHJKLMNPQRSTUVWXYZ",
  digits: "23456789",
  symbols: "!#$%&*+-=?@^_~",
});
const PASSWORD_SET_NAMES = Object.freeze(["lower", "upper", "digits", "symbols"]);

const PASSWORD_PRESETS = Object.freeze({
  basic: Object.freeze({ length: 12, sets: Object.freeze(["lower", "upper", "digits"]) }),
  strong: Object.freeze({ length: 16, sets: PASSWORD_SET_NAMES }),
  max: Object.freeze({ length: 24, sets: PASSWORD_SET_NAMES }),
});

// Code points, as Python's `len` counts them: an emoji is one character.
function passwordLength(value) {
  return [...String(value === null || value === undefined ? "" : value)].length;
}

// `_identity_tokens` of the service: the login and the mailbox name, whole
// and split at `.`, `_`, `-`, `+`; parts shorter than three are ignored.
function passwordIdentityTokens(identity) {
  const tokens = new Set();
  (identity || []).forEach((raw) => {
    let value = String(raw === null || raw === undefined ? "" : raw).trim().toLowerCase();
    if (value.includes("@")) value = value.slice(0, value.indexOf("@"));
    if (!value) return;
    tokens.add(value);
    value.split(/[._+-]+/).forEach((part) => {
      if (part) tokens.add(part);
    });
  });
  return [...tokens].filter((token) => passwordLength(token) >= 3);
}

// `_contains_identity`: a part of five characters or more refuses the
// password; a shorter one only when little else is left around it, so a login
// such as `news` does not forbid "the good news of today".
function passwordContainsIdentity(folded, identity) {
  return passwordIdentityTokens(identity).some((token) => {
    if (!folded.includes(token)) return false;
    if (passwordLength(token) > 4) return true;
    return passwordLength(folded.split(token).join("")) < PASSWORD_POLICY.min;
  });
}

// The code the service would refuse with, for what the console can check on
// its own, or "". A common or predictable password is the service's call.
function checkNewPassword(value, identity) {
  const text = String(value === null || value === undefined ? "" : value);
  const length = passwordLength(text);
  if (length < PASSWORD_POLICY.min) return "password_too_short";
  if (length > PASSWORD_POLICY.max) return "password_too_long";
  if (text.trim() !== text) return "password_whitespace";
  if (passwordContainsIdentity(text.toLowerCase(), identity)) return "password_contains_identity";
  return "";
}

// Runs a person types without thinking: `_RUN_SOURCES` of the service, each
// read doubled (a run may wrap past the end) and in both directions.
const PASSWORD_RUNS = [
  "abcdefghijklmnopqrstuvwxyz",
  "0123456789",
  "1234567890",
  "qwertyuiopasdfghjklzxcvbnm",
  "йцукенгшщзхъфывапролджэячсмитьбю",
  "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
  "абвгдежзийклмнопрстуфхцчшщъыьэюя",
].flatMap((source) => [source.repeat(2), [...source].reverse().join("").repeat(2)]);

function isPasswordRun(segment) {
  return new Set(segment).size === 1 || PASSWORD_RUNS.some((run) => run.includes(segment));
}

// `_is_predictable` of the service, on a lower-cased password: fewer than
// four different characters, one short unit said again, or runs of three and
// more end to end.
function isPredictablePassword(folded) {
  const chars = [...folded];
  if (new Set(chars).size < 4) return true;
  for (let size = 1; size <= 6; size += 1) {
    if (chars.length % size === 0 && chars.slice(0, size).join("").repeat(chars.length / size) === folded) {
      return true;
    }
  }
  let position = 0;
  while (position < chars.length) {
    let end = position + 3;
    if (end > chars.length || !isPasswordRun(chars.slice(position, end).join(""))) return false;
    while (end < chars.length && isPasswordRun(chars.slice(position, end + 1).join(""))) end += 1;
    position = end;
  }
  return true;
}

// Roots of the commonest long passwords (the whole ones are the service's
// list, `app/password_blocklist.txt`); the meter weighs what is left around
// them.
const PASSWORD_COMMON_ROOTS = Object.freeze([
  "password", "passw0rd", "qwerty", "iloveyou", "letmein", "welcome", "admin", "monkey",
  "dragon", "sunshine", "princess", "football", "master", "ainewsdesk", "пароль", "gfhjkm",
]);
const PASSWORD_PLACEHOLDER = "\u0001";

// Characters that count: a common root or a year is one, a run is one, the
// rest one each.
function passwordEffectiveLength(folded) {
  let text = folded;
  PASSWORD_COMMON_ROOTS.forEach((root) => {
    text = text.split(root).join(PASSWORD_PLACEHOLDER);
  });
  text = text.replace(/(19|20)[0-9]{2}/g, PASSWORD_PLACEHOLDER);
  const chars = [...text];
  let count = 0;
  let position = 0;
  while (position < chars.length) {
    let end = position + 1;
    if (position + 3 <= chars.length && isPasswordRun(chars.slice(position, position + 3).join(""))) {
      end = position + 3;
      while (end < chars.length && isPasswordRun(chars.slice(position, end + 1).join(""))) end += 1;
    }
    count += 1;
    position = end;
  }
  return count;
}

function passwordPool(text) {
  let pool = 0;
  if (/[a-z]/.test(text)) pool += 26;
  if (/[A-Z]/.test(text)) pool += 26;
  if (/[0-9]/.test(text)) pool += 10;
  if (/[ -/:-@[-`{-~]/.test(text)) pool += 33;
  // Letters of another alphabet (Cyrillic, both cases), or anything else.
  if (/[^ -~]/.test(text)) pool += 66;
  return Math.max(pool, 2);
}

// A hand-written estimate, not zxcvbn: below the minimum the meter counts the
// characters still missing; above it, bits of the characters that count over
// the alphabets used. Advice only -- the service decides.
function estimatePasswordStrength(value, identity) {
  const text = String(value === null || value === undefined ? "" : value);
  const length = passwordLength(text);
  if (!length) return { level: "empty", missing: PASSWORD_POLICY.min };
  if (length < PASSWORD_POLICY.min) return { level: "short", missing: PASSWORD_POLICY.min - length };
  const folded = text.toLowerCase();
  if (checkNewPassword(text, identity) || isPredictablePassword(folded)) return { level: "weak", missing: 0 };
  const effective = passwordEffectiveLength(folded);
  const bits = effective * Math.log2(passwordPool(text));
  let level = "strong";
  if (effective < 8 || bits < 50) level = "weak";
  else if (bits < 64) level = "fair";
  else if (bits < 80) level = "good";
  return { level, missing: 0 };
}

// An index below `size` from `crypto.getRandomValues`. A draw at or above the
// last whole multiple of `size` is thrown away: `value % size` over the whole
// 32-bit range would favour the first characters of the alphabet.
function randomIndex(size) {
  const limit = Math.floor(0x100000000 / size) * size;
  const draw = new Uint32Array(1);
  for (;;) {
    crypto.getRandomValues(draw);
    if (draw[0] < limit) return draw[0] % size;
  }
}

// A password of the chosen length (held to 12..64) from the chosen sets, with
// a character of every chosen set in it; drawn again whole until it holds one
// and passes the console's own check.
function generatePassword({ length, sets } = {}) {
  const chosen = (sets || []).filter((name) => Object.prototype.hasOwnProperty.call(PASSWORD_SETS, name));
  if (!chosen.length) throw new Error("choose at least one character set");
  const wanted = Math.round(Number(length));
  const size = Math.min(PASSWORD_POLICY.generatedMax, Math.max(PASSWORD_POLICY.min, Number.isFinite(wanted) ? wanted : 0));
  const alphabet = chosen.map((name) => PASSWORD_SETS[name]).join("");
  for (let attempt = 0; attempt < 1000; attempt += 1) {
    let value = "";
    for (let index = 0; index < size; index += 1) value += alphabet[randomIndex(alphabet.length)];
    const complete = chosen.every((name) => [...value].some((char) => PASSWORD_SETS[name].includes(char)));
    if (complete && !checkNewPassword(value) && !isPredictablePassword(value.toLowerCase())) return value;
  }
  throw new Error("could not draw a password");
}

// The assists on screen; `rerenderForLanguage` redraws them in the new language.
const passwordAssists = [];

function renderPasswordAssists() {
  passwordAssists.forEach((assist) => assist.render());
}

// Programmatic changes (a cleared form, a closed dialog) fire no `input`.
function resetPasswordAssists(scope) {
  passwordAssists
    .filter((assist) => !scope || scope.contains(assist.input))
    .forEach((assist) => assist.reset());
}

function passwordStrengthText(strength) {
  if (strength.level !== "short") return t(`password.strength.${strength.level}`);
  let category = "many";
  try {
    category = new Intl.PluralRules(dateLocale()).select(strength.missing);
  } catch (error) { /* no Intl.PluralRules: keep the generic plural */ }
  const form = category === "one" ? "one" : category === "few" ? "few" : "many";
  return t(`password.strength.short.${form}`, { count: strength.missing });
}

function passwordAssistNode(tag, className, attributes = {}) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
  return node;
}

// The meter under a new-password field and the generator behind a text button,
// built into the field's `#<id>Assist` container. Under the field, in the
// order of material-guide §7.2: the rule line (`#<id>Rule`), the refusal line
// (`setFieldError` finds it by id), the meter, the generator -- a refusal is
// read right after the rule it breaks. Options: `identity()` (the login and
// the address the password must not hold), `alsoFill` (the repeat field) and
// `reveal` (the toggles a generated password is shown with).
function createPasswordAssist(input, options = {}) {
  const container = input ? document.getElementById(`${input.id}Assist`) : null;
  if (!input || !container) return null;
  const identity = typeof options.identity === "function" ? options.identity : () => [];
  const alsoFill = options.alsoFill || [];
  const reveal = options.reveal || [];
  const anchor = document.getElementById(`${input.id}Rule`) || input.closest(".auth-password-wrap") || input;

  if (!document.getElementById(`${input.id}Error`)) {
    anchor.after(passwordAssistNode("p", "md-field__support field-error hidden", { id: `${input.id}Error` }));
  }
  const meter = passwordAssistNode("div", "password-meter hidden", { id: `${input.id}Meter` });
  const bar = passwordAssistNode("div", "password-meter__bar", { "aria-hidden": "true" });
  for (let index = 0; index < 4; index += 1) bar.appendChild(passwordAssistNode("span", "password-meter__segment"));
  const meterText = passwordAssistNode("span", "password-meter__text", { "aria-hidden": "true" });
  meter.append(bar, meterText);
  // Spoken only when the level changes, not on every character. The live
  // region stays rendered (visually hidden, never `display: none`) beside the
  // meter, not inside it: the meter is hidden while the field is empty, and a
  // region that joins the page already filled is usually not announced -- the
  // first level, «shorter than 12», was never spoken.
  const meterStatus = passwordAssistNode("span", "password-meter__status", { role: "status", "aria-live": "polite" });
  (document.getElementById(`${input.id}Error`) || anchor).after(meter);
  meter.after(meterStatus);

  const toggle = passwordAssistNode("button", "auth-link", {
    type: "button",
    "aria-expanded": "false",
    "aria-controls": `${input.id}Generator`,
  });
  const panel = passwordAssistNode("div", "password-generator hidden", { id: `${input.id}Generator` });

  const presets = passwordAssistNode("fieldset", "password-generator__presets");
  const presetsLegend = passwordAssistNode("legend", "password-generator__legend");
  presets.appendChild(presetsLegend);
  const presetInputs = {};
  const presetCaptions = {};
  ["basic", "strong", "max", "custom"].forEach((name) => {
    const label = passwordAssistNode("label", "password-option");
    const radio = passwordAssistNode("input", "", { type: "radio", name: `${input.id}Preset`, value: name });
    radio.checked = name === "strong";
    const caption = passwordAssistNode("span");
    label.append(radio, caption);
    presets.appendChild(label);
    presetInputs[name] = radio;
    presetCaptions[name] = caption;
  });

  const custom = passwordAssistNode("div", "password-generator__custom hidden");
  const lengthRow = passwordAssistNode("div", "password-generator__length");
  const lengthLabel = passwordAssistNode("label", "", { for: `${input.id}Length` });
  const lengthOutput = passwordAssistNode("output", "password-generator__length-value", { for: `${input.id}Length` });
  lengthRow.append(lengthLabel, lengthOutput);
  const range = passwordAssistNode("input", "password-generator__range", {
    type: "range",
    id: `${input.id}Length`,
    min: String(PASSWORD_POLICY.min),
    max: String(PASSWORD_POLICY.generatedMax),
    step: "1",
  });
  range.value = String(PASSWORD_PRESETS.strong.length);
  const sets = passwordAssistNode("fieldset", "password-generator__sets");
  const setsLegend = passwordAssistNode("legend", "password-generator__legend");
  sets.appendChild(setsLegend);
  const setInputs = {};
  const setCaptions = {};
  PASSWORD_SET_NAMES.forEach((name) => {
    const label = passwordAssistNode("label", "password-option");
    const box = passwordAssistNode("input", "", { type: "checkbox", value: name });
    box.checked = true;
    const caption = passwordAssistNode("span");
    label.append(box, caption);
    sets.appendChild(label);
    setInputs[name] = box;
    setCaptions[name] = caption;
  });
  custom.append(lengthRow, range, sets);

  const actions = passwordAssistNode("div", "password-generator__actions");
  const apply = passwordAssistNode("button", "btn", { type: "button" });
  const copy = passwordAssistNode("button", "auth-link", { type: "button" });
  actions.append(apply, copy);
  // The outcome inside a dialog goes to a status line in it, not to a
  // snackbar behind the scrim (guide §7.8).
  const note = passwordAssistNode("p", "md-field__support password-generator__status", { role: "status" });
  const tip = passwordAssistNode("p", "md-field__support");
  panel.append(presets, custom, actions, note, tip);
  container.append(toggle, panel);

  let active = true;
  let lastLevel = null;
  let noteKey = "";

  function setNote(key) {
    noteKey = key || "";
    note.textContent = noteKey ? t(noteKey) : "";
  }

  function choice() {
    if (!presetInputs.custom.checked) {
      const name = Object.keys(PASSWORD_PRESETS).find((key) => presetInputs[key].checked) || "strong";
      return PASSWORD_PRESETS[name];
    }
    return { length: Number(range.value), sets: PASSWORD_SET_NAMES.filter((name) => setInputs[name].checked) };
  }

  function syncControls() {
    custom.classList.toggle("hidden", !presetInputs.custom.checked);
    lengthOutput.textContent = range.value;
    const noSet = presetInputs.custom.checked && !PASSWORD_SET_NAMES.some((name) => setInputs[name].checked);
    apply.disabled = noSet;
    if (noSet) setNote("password.needSet");
    else if (noteKey === "password.needSet") setNote("");
    copy.disabled = !input.value;
  }

  function renderMeter() {
    const strength = active ? estimatePasswordStrength(input.value, identity()) : { level: "empty" };
    meter.classList.toggle("hidden", strength.level === "empty");
    ["short", "weak", "fair", "good", "strong"].forEach((level) => {
      meter.classList.toggle(`is-${level}`, strength.level === level);
    });
    meterText.textContent = strength.level === "empty" ? "" : passwordStrengthText(strength);
    if (strength.level !== lastLevel) {
      lastLevel = strength.level;
      if (strength.level === "empty") meterStatus.textContent = "";
      else if (strength.level === "short") meterStatus.textContent = t("password.strength.shortStatus", { min: PASSWORD_POLICY.min });
      else meterStatus.textContent = t("password.strength.status", { level: t(`password.strength.${strength.level}`) });
    }
    copy.disabled = !input.value;
  }

  function render() {
    toggle.textContent = t("password.generate");
    presetsLegend.textContent = t("password.presets");
    Object.keys(PASSWORD_PRESETS).forEach((name) => {
      presetCaptions[name].textContent = t(`password.preset.${name}`, { length: PASSWORD_PRESETS[name].length });
    });
    presetCaptions.custom.textContent = t("password.preset.custom");
    lengthLabel.textContent = t("password.length");
    setsLegend.textContent = t("password.sets");
    PASSWORD_SET_NAMES.forEach((name) => {
      setCaptions[name].textContent = t(`password.set.${name}`);
    });
    apply.textContent = t("password.apply");
    copy.textContent = t("password.copy");
    tip.textContent = t("password.saveReminder");
    setNote(noteKey);
    syncControls();
    lastLevel = null;
    renderMeter();
  }

  function close() {
    panel.classList.add("hidden");
    toggle.setAttribute("aria-expanded", "false");
  }

  function reset() {
    close();
    setNote("");
    lastLevel = null;
    renderMeter();
  }

  // Off: the meter says nothing and the generator is closed (the sign-in
  // field outside registration, where the password is not a new one).
  function setActive(on) {
    active = Boolean(on);
    if (!active) close();
    lastLevel = null;
    renderMeter();
  }

  toggle.addEventListener("click", () => {
    const opening = panel.classList.contains("hidden");
    panel.classList.toggle("hidden", !opening);
    toggle.setAttribute("aria-expanded", String(opening));
    if (opening) syncControls();
  });
  Object.values(presetInputs).forEach((radio) => radio.addEventListener("change", syncControls));
  Object.values(setInputs).forEach((box) => box.addEventListener("change", syncControls));
  range.addEventListener("input", syncControls);
  apply.addEventListener("click", () => {
    let value;
    try {
      value = generatePassword(choice());
    } catch (error) {
      setNote("password.needSet");
      return;
    }
    [input, ...alsoFill].forEach((field) => {
      field.value = value;
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    // Shown in clear: a generated password is read, copied or saved, not typed.
    reveal.forEach((button) => {
      if (button && button.getAttribute("aria-pressed") !== "true") button.click();
    });
    setNote("password.generated");
  });
  copy.addEventListener("click", async () => {
    if (!input.value) return;
    try {
      await copyText(input.value);
      setNote("password.copied");
    } catch (error) {
      setNote("password.copyFailed");
    }
  });
  input.addEventListener("input", () => {
    if (noteKey === "password.generated" || noteKey === "password.copied") setNote("");
    renderMeter();
  });

  const assist = { input, render, renderMeter, reset, setActive };
  passwordAssists.push(assist);
  render();
  return assist;
}

// Revealing a password is a glance, not a preference. The field returns
// to `type=password` when the dialog closes or a submit clears the value,
// so a shared screen does not keep showing the secret.
function bindPasswordVisibilityToggle(input, button) {
  if (!input || !button) {
    return function hidePassword() {};
  }
  function sync(visible) {
    input.type = visible ? "text" : "password";
    button.setAttribute("aria-pressed", String(visible));
    const key = visible ? "auth.hidePassword" : "auth.showPassword";
    button.setAttribute("data-i18n-aria", key);
    button.setAttribute("aria-label", t(key));
  }
  button.addEventListener("click", () => {
    sync(input.type === "password");
  });
  sync(false);
  return function hidePassword() {
    sync(false);
  };
}

const hidePasswordInput = bindPasswordVisibilityToggle(passwordInput, passwordToggleBtn);
const hideInvitePassword = bindPasswordVisibilityToggle(authInvitePassword, invitePasswordToggleBtn);
const hideResetPassword = bindPasswordVisibilityToggle(authResetPassword, resetPasswordToggleBtn);

function resetAuthPasswordVisibility() {
  hidePasswordInput();
  hideInvitePassword();
  hideResetPassword();
}

// The four password fields of «Доступ» carry the same control
// (`moderator-password-policy-v1`). They forget the reveal when the change is
// sent or confirmed, the Yandex ID is unlinked, or the tab reloads.
const hideSecurityYandexPassword = bindPasswordVisibilityToggle(securityYandexPassword, securityYandexPasswordToggleBtn);
const hideSecurityCurrentPassword = bindPasswordVisibilityToggle(securityCurrentPassword, securityCurrentPasswordToggleBtn);
const hideSecurityNewPassword = bindPasswordVisibilityToggle(securityNewPassword, securityNewPasswordToggleBtn);
const hideSecurityNewPasswordRepeat = bindPasswordVisibilityToggle(securityNewPasswordRepeat, securityNewPasswordRepeatToggleBtn);

function resetSecurityPasswordVisibility() {
  hideSecurityYandexPassword();
  hideSecurityCurrentPassword();
  hideSecurityNewPassword();
  hideSecurityNewPasswordRepeat();
}

// The rule, the meter and the generator of each field that takes a new
// password. The sign-in field is one only while registering (`setRegisterMode`).
const registerPasswordAssist = createPasswordAssist(passwordInput, {
  identity: () => [loginInput.value, authRegisterEmail.value],
  reveal: [passwordToggleBtn],
});
if (registerPasswordAssist) registerPasswordAssist.setActive(false);
const invitePasswordAssist = createPasswordAssist(authInvitePassword, { reveal: [invitePasswordToggleBtn] });
// The link names no login, so the login part of the rule is the service's.
const resetPasswordAssist = createPasswordAssist(authResetPassword, { reveal: [resetPasswordToggleBtn] });
const securityPasswordAssist = createPasswordAssist(securityNewPassword, {
  identity: () => [securityAccountData ? securityAccountData.login : "", securityNewLogin.value],
  alsoFill: [securityNewPasswordRepeat],
  reveal: [securityNewPasswordToggleBtn, securityNewPasswordRepeatToggleBtn],
});

// `#authForm` is `novalidate`: the browser's own bubble would speak the
// browser's language and stop the submit before anything here ran. The form
// checks what it can itself, and each refusal is a sentence under its field.
function checkAuthForm() {
  clearFieldErrors(authForm);
  const missing = [loginInput, passwordInput, authRegisterEmail, authInvitePassword, authResetPassword, authCodeInput]
    .find((field) => field.required && !field.closest(".hidden") && !String(field.value).trim());
  if (missing) {
    setFieldError(missing, t("form.error.empty"));
    return false;
  }
  if (pendingReset) {
    const refusal = checkNewPassword(authResetPassword.value, []);
    if (refusal) {
      setFieldError(authResetPassword, t("error." + refusal));
      return false;
    }
    return true;
  }
  // The request step: a login or an address, whatever the service finds.
  if (forgotMode) return true;
  if (registerMode && !pendingRegistration) {
    if (!isConsoleLogin(loginInput.value)) {
      setFieldError(loginInput, t("form.error.login"));
      return false;
    }
    if (!CONSOLE_EMAIL_PATTERN.test(authRegisterEmail.value.trim())) {
      setFieldError(authRegisterEmail, t("form.error.email"));
      return false;
    }
    const refusal = checkNewPassword(passwordInput.value, [loginInput.value, authRegisterEmail.value]);
    if (refusal) {
      setFieldError(passwordInput, t("error." + refusal));
      return false;
    }
  }
  if (!registerMode && pendingInvite) {
    // The login of an invitation is known only to the service; it checks that part.
    const refusal = checkNewPassword(authInvitePassword.value, []);
    if (refusal) {
      setFieldError(authInvitePassword, t("error." + refusal));
      return false;
    }
  }
  // Where an account is created, the consent is the last thing asked for: the
  // service refuses the request without it, so the console does not send it.
  const createsAccount = (registerMode && !pendingRegistration) || (!registerMode && pendingInvite);
  if (createsAccount && !authConsent.checked) {
    setFieldError(authConsent, t("auth.consentRequired"));
    return false;
  }
  return true;
}

// The field a `password_*` refusal of the service belongs to, or null. By the
// code, never by the English detail.
function passwordRefusalField(error) {
  if (!error || typeof error.code !== "string" || !error.code.startsWith("password_")) return null;
  // The link stays live after a refused password: the service keeps it.
  if (pendingReset) return authResetPassword;
  if (registerMode && !pendingRegistration) return passwordInput;
  if (pendingInvite) return authInvitePassword;
  return null;
}

// The dialog is one form in two steps. The password field carries `required`,
// so leaving it in the form while the code step is showing would make the
// browser refuse to submit an otherwise complete second step.
function setLoginCodeStep(active) {
  const passwordField = passwordInput.closest(".auth-field");
  authCodeField.classList.toggle("hidden", !active);
  authCodeHint.classList.toggle("hidden", !active);
  if (passwordField) passwordField.classList.toggle("hidden", active);
  passwordInput.required = !active;
  authCodeInput.required = active;
  loginInput.readOnly = active;
  refreshYandexSignInButton();
}

// An invitation is redeemed in the same dialog, but it asks for a code and a
// new password instead of a login and an existing one.
function setInviteStep(active) {
  const loginField = loginInput.closest(".auth-field");
  const passwordField = passwordInput.closest(".auth-field");
  if (loginField) loginField.classList.toggle("hidden", active);
  if (passwordField) passwordField.classList.toggle("hidden", active);
  authInviteField.classList.toggle("hidden", !active);
  authCodeField.classList.toggle("hidden", !active);
  authCodeHint.classList.toggle("hidden", !active);
  loginInput.required = !active;
  passwordInput.required = !active;
  authInvitePassword.required = active;
  authCodeInput.required = active;
  // Accepting the invitation creates the account, so the invitee consents here.
  authConsentField.classList.toggle("hidden", !active);
  authConsent.checked = false;
  if (active) {
    setI18nText(authDialogTitle, "auth.inviteTitle");
    authCodeHint.textContent = t("auth.inviteHint");
  }
  // Регистрироваться посреди принятия приглашения незачем.
  toggleRegisterBtn.classList.toggle("hidden", active);
  refreshYandexSignInButton();
}

async function submitInvite() {
  const code = authCodeInput.value.trim();
  const password = authInvitePassword.value;
  if (!code) {
    showToast(t("auth.codeRequired"), "error");
    return false;
  }
  await apiFetch("/api/auth/invite/accept", {
    method: "POST",
    body: JSON.stringify({
      challenge_id: pendingInvite,
      code,
      password,
      consent: true,
      consent_version: authConsent.dataset.consentVersion,
    }),
  });
  return true;
}

// `?invite=<challenge_id>` is half the invitation; the code from the same
// message is the other half, so a forwarded link on its own is inert. The
// script in `<head>` has already taken it off the address, before the Metrika
// counter reported the page, and left it in `window.__inviteChallengeId`; the
// query string is read only where that script could not rewrite the address.
function consumeInviteParam() {
  let challengeId = "";
  if (typeof window.__inviteChallengeId === "string") {
    challengeId = window.__inviteChallengeId;
    window.__inviteChallengeId = undefined;
  } else {
    try {
      challengeId = new URLSearchParams(window.location.search).get("invite") || "";
    } catch (_) {
      return;
    }
    if (challengeId) {
      try {
        window.history.replaceState(null, "", window.location.pathname);
      } catch (_) { /* a blocked history API must not stop the flow */ }
    }
  }
  if (!challengeId) return;
  pendingInvite = challengeId;
  setInviteStep(true);
  if (typeof authDialog.showModal === "function" && !authDialog.open) authDialog.showModal();
  authCodeInput.focus();
}

function resetLoginCodeStep() {
  pendingLoginChallenge = null;
  authCodeInput.value = "";
  setLoginCodeStep(false);
}

// Регистрация живёт в том же диалоге: те же логин и пароль плюс адрес, на
// который придёт код. Отдельная страница ради трёх полей не нужна.
function setRegisterMode(active) {
  registerMode = active;
  pendingRegistration = null;
  authRegisterEmailField.classList.toggle("hidden", !active);
  authRegisterEmail.required = active;
  // The first step creates the account: the consent is asked here, unticked.
  authConsentField.classList.toggle("hidden", !active);
  authConsent.checked = false;
  authCodeField.classList.add("hidden");
  authCodeHint.classList.toggle("hidden", !active);
  authCodeInput.required = false;
  authCodeInput.value = "";
  setI18nText(authDialogTitle, active ? "auth.registerTitle" : "auth.title");
  setI18nText(signInBtn, active ? "auth.registerSubmit" : "auth.submit");
  setI18nText(toggleRegisterBtn, active ? "auth.toSignIn" : "auth.toRegister");
  if (active) authCodeHint.textContent = t("auth.registerHint");
  passwordInput.autocomplete = active ? "new-password" : "current-password";
  // A new password: `minlength` and `passwordrules` for the browser and the
  // password manager, the rule line in `aria-describedby`, and no `maxlength`,
  // which would cut a pasted password. Signing in reads any length the service
  // reads, and says nothing about a rule.
  const describedBy = fieldDescribedBy(passwordInput).filter((id) => id !== passwordInputRule.id);
  if (active) {
    passwordInput.setAttribute("minlength", String(PASSWORD_POLICY.min));
    passwordInput.setAttribute("passwordrules", PASSWORD_RULES_HINT);
    passwordInput.removeAttribute("maxlength");
    describedBy.unshift(passwordInputRule.id);
  } else {
    passwordInput.removeAttribute("minlength");
    passwordInput.removeAttribute("passwordrules");
    passwordInput.setAttribute("maxlength", String(FIELD_LIMITS.signInPassword));
  }
  if (describedBy.length) passwordInput.setAttribute("aria-describedby", describedBy.join(" "));
  else passwordInput.removeAttribute("aria-describedby");
  passwordInputRule.classList.toggle("hidden", !active);
  passwordInputAssist.classList.toggle("hidden", !active);
  if (registerPasswordAssist) registerPasswordAssist.setActive(active);
  clearFieldErrors(authForm);
  refreshYandexSignInButton();
}

// The dialog's two modes and who switches them: the toggle inside it, and
// the doors outside -- «Вход для редакции», `#login` and an expired session
// sign in (`openAuthDialog`); «Регистрация» of the top bar and `#register`
// register (`openRegisterDialog`, `presale-header-and-max-examples-v1`).
function switchRegisterMode(active) {
  resetLoginCodeStep();
  loginInput.readOnly = false;
  passwordInput.closest(".auth-field").classList.remove("hidden");
  passwordInput.required = true;
  setRegisterMode(active);
}

// A registration left half-way, its code step included, is where the next
// «Регистрация» returns. An account holder has nothing to register; an
// invitation or a password link being redeemed keeps its own step.
function openRegisterDialog() {
  if (hasAccount || isModeratorAuthorized || typeof authDialog.showModal !== "function") return;
  if (pendingInvite || pendingReset !== null || forgotMode) {
    openAuthDialog();
    return;
  }
  if (!registerMode) switchRegisterMode(true);
  if (!authDialog.open) authDialog.showModal();
  (pendingRegistration ? authCodeInput : loginInput).focus();
}

async function submitRegistration() {
  const payload = await apiFetch("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({
      login: loginInput.value.trim(),
      email: authRegisterEmail.value.trim(),
      password: passwordInput.value,
      consent: true,
      consent_version: authConsent.dataset.consentVersion,
    }),
  });
  pendingRegistration = payload;
  // Второй шаг: адрес и пароль уже приняты, остаётся код.
  authRegisterEmailField.classList.add("hidden");
  authRegisterEmail.required = false;
  // The consent went with the first step; the code step asks nothing more.
  authConsentField.classList.add("hidden");
  passwordInput.closest(".auth-field").classList.add("hidden");
  passwordInput.required = false;
  passwordInput.value = "";
  loginInput.readOnly = true;
  authCodeField.classList.remove("hidden");
  authCodeInput.required = true;
  authCodeHint.classList.remove("hidden");
  authCodeHint.textContent = t("auth.registerCodeHint", {
    email: payload.destination_masked,
  });
  authCodeInput.focus();
  return false;
}

async function submitRegistrationCode() {
  const code = authCodeInput.value.trim();
  if (!code) {
    showToast(t("auth.codeRequired"), "error");
    return false;
  }
  await apiFetch("/api/auth/register/verify", {
    method: "POST",
    body: JSON.stringify({ challenge_id: pendingRegistration.challenge_id, code }),
  });
  return true;
}

// `apiFetch` throws on a non-2xx and returns the parsed body otherwise, so a
// 202 arrives here as an ordinary payload carrying `status`.
async function submitCredentials() {
  const payload = await apiFetch("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({
      login: loginInput.value.trim(),
      password: passwordInput.value,
    }),
  });
  if (payload && payload.status === "2fa_required") {
    pendingLoginChallenge = payload;
    passwordInput.value = "";
    setLoginCodeStep(true);
    authCodeHint.textContent = t("auth.codeHint", { email: payload.destination_masked });
    authCodeInput.focus();
    return false;
  }
  return true;
}

async function submitLoginCode() {
  const code = authCodeInput.value.trim();
  if (!code) {
    showToast(t("auth.codeRequired"), "error");
    return false;
  }
  await apiFetch("/api/auth/login/verify", {
    method: "POST",
    body: JSON.stringify({ challenge_id: pendingLoginChallenge.challenge_id, code }),
  });
  return true;
}

// --- password recovery (`moderator-password-recovery-v1`, OR-8) ---
//
// «Забыли пароль?» asks the service to mail a link; the link opens the
// «Новый пароль» step. Both live in the sign-in dialog, like registration and
// the invitation. The service answers a request the same way whatever it
// found, and so does the console: one sentence for every 202. A reset issues
// no session -- the account's second factor still stands at the next sign-in
// -- so success returns to sign-in with the login filled in. Everything the
// console decides here is decided by the status and the code of an answer,
// never by the English detail.

// The service's pause between two links for one account
// (`AUTH_CHALLENGE_RESEND_SECONDS`): the button waits as long.
const FORGOT_COOLDOWN_SECONDS = 60;
// `#reset=<challenge id>.<secret>`: 32 hex characters, a dot, and a
// `token_urlsafe(32)` secret, case-sensitive.
const RESET_FRAGMENT_PATTERN = /^([0-9a-f]{32})\.([A-Za-z0-9_-]{20,128})$/;
const RESET_FRAGMENT_PREFIX = /^#reset=/i;

// A label that follows the language switch: `applyStaticTranslations`
// rewrites every `data-i18n` node, so a step that changes a label changes
// its key as well as its text.
function setI18nText(node, key) {
  node.setAttribute("data-i18n", key);
  node.textContent = t(key);
}

function refreshForgotPasswordButton() {
  forgotPasswordBtn.classList.toggle("hidden", !passwordResetAvailable);
  // «Доступ»: the way back for someone who has forgotten the current
  // password. Not the administrator's: their way is the operator's command.
  securityForgotHint.classList.toggle("hidden", !passwordResetAvailable || !hasAccount || isAdmin);
}

// The request step keeps its button shut until the minute is up.
function refreshForgotCooldown() {
  const left = Math.ceil((forgotCooldownUntil - Date.now()) / 1000);
  if (!forgotMode || left <= 0) {
    if (forgotCooldownTimer !== null) {
      clearInterval(forgotCooldownTimer);
      forgotCooldownTimer = null;
    }
    if (forgotMode) {
      signInBtn.disabled = false;
      setI18nText(signInBtn, "auth.forgotSubmit");
    }
    return;
  }
  signInBtn.disabled = true;
  signInBtn.textContent = t("auth.forgotResendIn", { seconds: left });
  if (forgotCooldownTimer === null) forgotCooldownTimer = setInterval(refreshForgotCooldown, 1000);
}

// «Восстановление доступа»: the login field takes a login or an address, and
// nothing else of the dialog shows. The field holds 320 characters here (an
// address) and 64 again at sign-in (a login), so neither is cut.
function setForgotMode(active) {
  forgotMode = active;
  const passwordField = passwordInput.closest(".auth-field");
  if (passwordField) passwordField.classList.toggle("hidden", active);
  passwordInput.required = !active;
  authRegisterEmailField.classList.add("hidden");
  authInviteField.classList.add("hidden");
  authConsentField.classList.add("hidden");
  authCodeField.classList.add("hidden");
  authResetField.classList.add("hidden");
  loginInput.readOnly = false;
  loginInput.maxLength = active ? FIELD_LIMITS.email : FIELD_LIMITS.login;
  setI18nText(loginLabel, active ? "auth.forgotIdentifier" : "auth.login");
  setI18nText(authDialogTitle, active ? "auth.forgotTitle" : "auth.title");
  setI18nText(signInBtn, active ? "auth.forgotSubmit" : "auth.submit");
  authCodeHint.classList.toggle("hidden", !active);
  if (active) authCodeHint.textContent = t("auth.forgotHint");
  toggleRegisterBtn.classList.toggle("hidden", active);
  authBackBtn.classList.toggle("hidden", !active);
  if (!active) signInBtn.disabled = false;
  clearFieldErrors(authForm);
  refreshYandexSignInButton();
  refreshForgotCooldown();
}

// «Новый пароль»: one field, its rule and its generator.
function setResetStep(active) {
  const loginField = loginInput.closest(".auth-field");
  const passwordField = passwordInput.closest(".auth-field");
  if (loginField) loginField.classList.toggle("hidden", active);
  if (passwordField) passwordField.classList.toggle("hidden", active);
  authRegisterEmailField.classList.add("hidden");
  authInviteField.classList.add("hidden");
  authConsentField.classList.add("hidden");
  authCodeField.classList.add("hidden");
  authResetField.classList.toggle("hidden", !active);
  loginInput.required = !active;
  passwordInput.required = !active;
  authResetPassword.required = active;
  authCodeHint.classList.toggle("hidden", !active);
  if (active) authCodeHint.textContent = t("auth.resetHint");
  setI18nText(authDialogTitle, active ? "auth.resetTitle" : "auth.title");
  setI18nText(signInBtn, active ? "auth.resetSubmit" : "auth.submit");
  toggleRegisterBtn.classList.toggle("hidden", active);
  authBackBtn.classList.toggle("hidden", !active);
  if (resetPasswordAssist) resetPasswordAssist.reset();
  clearFieldErrors(authForm);
  refreshYandexSignInButton();
}

function returnToSignIn() {
  pendingReset = null;
  authResetPassword.value = "";
  setResetStep(false);
  setForgotMode(false);
}

function scrubResetHash() {
  try {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch (error) { /* a blocked history API must not stop the step */ }
}

// The link from the mail. The script in `<head>` has already taken the
// fragment off the address (before the Metrika counter read it) and left it in
// `window.__passwordResetFragment`; a link followed while the page is open
// arrives through `hashchange` as `rawHash`, and the address itself is read
// only where the `<head>` script could not rewrite it. Runs before the
// deep-link logic, which would otherwise look for a publication called
// `reset=...`. A malformed link leads to the request step, like a dead one.
function consumeResetFragment(rawHash) {
  let fragment = null;
  if (typeof rawHash === "string") {
    if (!RESET_FRAGMENT_PREFIX.test(rawHash)) return false;
    fragment = rawHash.replace(RESET_FRAGMENT_PREFIX, "");
    scrubResetHash();
  } else if (typeof window.__passwordResetFragment === "string") {
    fragment = window.__passwordResetFragment;
    window.__passwordResetFragment = undefined;
  } else {
    const hash = String(window.location.hash || "");
    if (!RESET_FRAGMENT_PREFIX.test(hash)) return false;
    fragment = hash.replace(RESET_FRAGMENT_PREFIX, "");
    scrubResetHash();
  }
  if (registerMode) setRegisterMode(false);
  resetLoginCodeStep();
  if (pendingInvite !== null) {
    pendingInvite = null;
    setInviteStep(false);
  }
  const match = RESET_FRAGMENT_PATTERN.exec(fragment);
  if (match) {
    if (forgotMode) setForgotMode(false);
    pendingReset = { challengeId: match[1], token: match[2] };
    setResetStep(true);
  } else {
    pendingReset = null;
    setResetStep(false);
    setForgotMode(true);
    authCodeHint.textContent = t("auth.resetLinkInvalid");
  }
  if (typeof authDialog.showModal === "function" && !authDialog.open) authDialog.showModal();
  (match ? authResetPassword : loginInput).focus();
  return Boolean(match);
}

async function submitForgot() {
  const result = await apiFetch("/api/auth/password/forgot", {
    method: "POST",
    body: JSON.stringify({ identifier: loginInput.value.trim() }),
  });
  // The link's lifetime is the service's (`PASSWORD_RESET_TTL_MINUTES`, 30 by
  // default); the answer carries it and is the same for every identifier.
  const minutes = Number(result && result.expires_in_minutes) > 0 ? Number(result.expires_in_minutes) : 30;
  authCodeHint.textContent = t("auth.forgotSent", { minutes });
  forgotCooldownUntil = Date.now() + FORGOT_COOLDOWN_SECONDS * 1000;
}

function failForgot(error) {
  if (error.status === 429) authCodeHint.textContent = t("auth.forgotThrottled");
  else if (error.status === 404) authCodeHint.textContent = t("auth.forgotUnavailable");
  else authCodeHint.textContent = t("auth.forgotFailed", { detail: error.message });
}

async function submitReset() {
  const reset = pendingReset;
  const result = await apiFetch("/api/auth/password/reset", {
    method: "POST",
    body: JSON.stringify({
      challenge_id: reset.challengeId,
      token: reset.token,
      new_password: authResetPassword.value,
    }),
  });
  returnToSignIn();
  loginInput.value = result && typeof result.login === "string" ? result.login : "";
  passwordInput.value = "";
  // The outcome stays in the dialog's status line, not in a snackbar behind
  // the scrim (guide §7.8).
  authCodeHint.classList.remove("hidden");
  authCodeHint.textContent = t("auth.resetDone");
  passwordInput.focus();
  // Every session of the account has ended, this browser's too.
  await checkAuth();
}

function failReset(error) {
  if (error.status === 401 || error.status === 410 || error.status === 429) {
    // Spent, expired, worn out by attempts, or mailed to an address the
    // account has since left: the link is dead, and the way on is a new one.
    returnToSignIn();
    setForgotMode(true);
    authCodeHint.textContent = t("auth.resetLinkInvalid");
    loginInput.focus();
    return;
  }
  if (error.status === 404) {
    // The switch is off (`PASSWORD_RESET_ENABLED`).
    returnToSignIn();
    authCodeHint.classList.remove("hidden");
    authCodeHint.textContent = t("auth.forgotUnavailable");
    return;
  }
  authCodeHint.textContent = t("auth.resetFailed", { detail: error.message });
}

authForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!checkAuthForm()) return;
  // A password manager saves what it sees: the fields go back to
  // `type=password` before the request, not only after it.
  resetAuthPasswordVisibility();
  signInBtn.disabled = true;
  signInBtn.setAttribute("aria-busy", "true");
  try {
    if (pendingReset) {
      await submitReset();
      return;
    }
    if (forgotMode) {
      await submitForgot();
      return;
    }
    const acceptedInvite = pendingInvite !== null;
    const registered = registerMode;
    let signedIn;
    if (registerMode) {
      signedIn = pendingRegistration
        ? await submitRegistrationCode()
        : await submitRegistration();
    } else if (pendingInvite) {
      signedIn = await submitInvite();
    } else if (pendingLoginChallenge) {
      signedIn = await submitLoginCode();
    } else {
      signedIn = await submitCredentials();
    }
    if (!signedIn) return;
    if (registered) {
      setRegisterMode(false);
      loginInput.readOnly = false;
      passwordInput.closest(".auth-field").classList.remove("hidden");
      passwordInput.required = true;
    }
    if (pendingInvite) {
      pendingInvite = null;
      setInviteStep(false);
      setI18nText(authDialogTitle, "auth.title");
      authInvitePassword.value = "";
      authCodeInput.value = "";
    }
    resetLoginCodeStep();
    // Роль читается у сервера, а не предполагается: только что
    // зарегистрировавшийся входит гостем, и редакционные разделы ему
    // показывать нельзя.
    await checkAuth();
    // The owner list, before the views that ride on the chosen owner -- as
    // `bootstrap` does; without it the selector offered no moderator after a
    // sign-in, and a remembered one was lost. Then every owned view, the
    // channel list and the budget among them, for the owner the selector has
    // settled on: a remembered moderator who has left the list falls back to
    // «Моя редакция», and their channels used to stay on screen.
    await loadOwnerAccounts();
    await applyOwnerScope({ reload: false });
    await reloadOwnedViews();
    await loadSecurity();
    passwordInput.value = "";
    showToast(
      t(registered ? "auth.registered" : acceptedInvite ? "auth.inviteAccepted" : "auth.signedIn"),
      "success",
    );
  } catch (error) {
    // The service refused the new password: said under the field, in the
    // reader's language, and the rest of the step (a code, an invitation)
    // stays as it was -- the service kept it alive.
    const refusedField = passwordRefusalField(error);
    if (refusedField) {
      setFieldError(refusedField, error.message);
      return;
    }
    if (pendingReset) {
      failReset(error);
      return;
    }
    if (forgotMode) {
      failForgot(error);
      return;
    }
    passwordInput.value = "";
    if (registerMode) {
      authCodeInput.value = "";
      showToast(t("auth.registerFailed", { detail: error.message }), "error");
    } else if (pendingInvite) {
      authCodeInput.value = "";
      showToast(t("auth.inviteFailed", { detail: error.message }), "error");
    } else if (pendingLoginChallenge) {
      // A code can be mistyped, but a spent or expired one cannot be retried:
      // fall back to the password step rather than leaving a dead field.
      authCodeInput.value = "";
      const retryable = error.message === "verification code is not valid";
      if (!retryable) resetLoginCodeStep();
      showToast(t("auth.codeFailed", { detail: error.message }), "error");
    } else {
      const detail = error.message === "invalid credentials"
        ? t("auth.badCredentials")
        : error.message;
      showToast(t("auth.failed", { detail }), "error");
    }
  } finally {
    signInBtn.disabled = false;
    signInBtn.setAttribute("aria-busy", "false");
    resetAuthPasswordVisibility();
    // Values cleared by script fire no `input`: the meters follow here.
    resetPasswordAssists(authForm);
    refreshForgotCooldown();
  }
});

accessRequestBtn.addEventListener("click", requestAccess);
adminInviteBtn.addEventListener("click", inviteAccount);
adminInviteLogin.addEventListener("input", () => clearFieldError(adminInviteLogin));
[loginInput, passwordInput, authRegisterEmail, authInvitePassword, authResetPassword, authCodeInput].forEach((field) => {
  field.addEventListener("input", () => clearFieldError(field));
});
// From sign-in or from the first step of registration: the login typed so far
// becomes the identifier.
forgotPasswordBtn.addEventListener("click", () => {
  if (registerMode) setRegisterMode(false);
  resetLoginCodeStep();
  setForgotMode(true);
  loginInput.focus();
});
authBackBtn.addEventListener("click", () => {
  returnToSignIn();
  loginInput.focus();
});
toggleRegisterBtn.addEventListener("click", () => switchRegisterMode(!registerMode));
// A ticked box takes its refusal away at once, not at the next submit.
authConsent.addEventListener("change", () => {
  if (authConsent.checked) clearFieldError(authConsent);
});

yandexSignInBtn.addEventListener("click", () => startYandexHandshake("login"));
securityYandexLinkBtn.addEventListener("click", () => startYandexHandshake("link"));
securityYandexUnlinkBtn.addEventListener("click", () => {
  yandexUnlinkArmed = true;
  renderSecurityYandex();
  securityYandexPassword.focus();
});
securityYandexConfirmBtn.addEventListener("click", confirmYandexUnlink);

securityEmailSendBtn.addEventListener("click", sendEmailCode);
securityEmailConfirmBtn.addEventListener("click", confirmEmailCode);
securityTwoFactorToggle.addEventListener("change", toggleTwoFactor);
securityCredentialsSendBtn.addEventListener("click", sendCredentialsCode);
securityNewLogin.addEventListener("input", () => clearFieldError(securityNewLogin));
securityNewPassword.addEventListener("input", () => clearFieldError(securityNewPassword));
securityCredentialsConfirmBtn.addEventListener("click", confirmCredentialsCode);

securityEventTypeSelect.addEventListener("change", () => loadSecurityEvents());
securityOutcomeSelect.addEventListener("change", () => loadSecurityEvents());
securityScopeSelect.addEventListener("change", () => loadSecurityEvents());

securityEventsMoreBtn.addEventListener("click", () => {
  securityEventsLimit += 25;
  loadSecurityEvents({ append: true });
});

securitySessionsScopeSelect.addEventListener("change", () => loadSecuritySessions());

[
  adminSessionStatusSelect,
  adminSessionAccountSelect,
  adminSessionFrom,
  adminSessionTo,
].forEach((control) => control.addEventListener("change", () => loadAdminSessions()));

adminSessionsMoreBtn.addEventListener("click", () => {
  adminSessionsLimit += 25;
  loadAdminSessions({ append: true });
});

adminSessionResetBtn.addEventListener("click", () => {
  adminSessionStatusSelect.value = "";
  adminSessionAccountSelect.value = "";
  adminSessionFrom.value = "";
  adminSessionTo.value = "";
  loadAdminSessions();
});

revokeOtherSessionsBtn.addEventListener("click", async () => {
  revokeOtherSessionsBtn.disabled = true;
  try {
    const result = await apiFetch("/api/security/sessions/revoke-others", {
      method: "POST",
      body: "{}",
    });
    showToast(t("security.revokedOthers", { count: result.revoked }), "success");
    await loadSecurity();
  } catch (error) {
    showToast(t("security.revokeFailed", { detail: error.message }), "error");
  } finally {
    revokeOtherSessionsBtn.disabled = false;
  }
});

// Every account flag goes, not only the editorial one. `hasAccount` left
// behind made the first loader of «Доступ» meet a 401 and open «сессия
// истекла» right after a deliberate sign-out; `isAdmin` left behind kept the
// owner selector and the «all» scope alive. The stored owner choice stays,
// so the administrator who signs back in finds the desk they were viewing.
async function signOut() {
  try {
    await apiFetch("/api/auth/logout", { method: "POST", body: "{}" });
  } catch (_) {}
  hasAccount = false;
  isModeratorAuthorized = false;
  isAdmin = false;
  // Not an administrator's console any more: the owner list empties.
  await loadOwnerAccounts();
  refreshAuthUi();
  deskDateIndex = [];
  deskSelectedDate = null;
  deskToday = null;
  deskDayError = "";
  activateTab(document.querySelector('.tab[data-tab="public-feed"]'));
  await loadDeskDates();
  await loadPendingDrafts();
  await loadDigests();
  // Level P's queue of doubtful matches of a name, every owner's: the administrator's (step DS-4.4b).
  if (typeof loadMentionsQueue === "function") await loadMentionsQueue();
  await loadProviderSettings();
  await loadGenerationProfile();
  await loadTopicPlan();
  await loadPublishTime();
  await loadLanguageQuota();
  await loadBodyLength();
  await loadPipeline();
  await loadSecurity();
  await loadUsage();
  await loadDiscovery();
  showToast(t("auth.signedOut"), "success");
}

signOutBtn.addEventListener("click", signOut);

deskDateInput.addEventListener("change", () => {
  // A hand-typed day that carries nothing is a valid choice: the queue answers
  // with an empty group for it instead of silently snapping elsewhere.
  if (deskDateInput.value) selectDeskDate(deskDateInput.value);
  else deskDateInput.value = deskSelectedDate || "";
});

// Pressing a row that is clipped by an edge of this scroller focuses it, the
// browser scrolls it into view, and the row leaves the pointer before the button
// comes back up -- so no `click` is ever fired and the day silently refuses to
// open. Committing on the press happens before any of that and cannot be stolen.
//
// `click` stays wired all the same, because not every activation is preceded by a
// pointer press: keyboard Enter, assistive technology and scripted clicks arrive
// as a click alone. Whichever comes first wins; `deskDatePressed` swallows the
// second so one press does not reload the day twice.
let deskDatePressedDate = "";
let deskDatePressedAt = 0;

function pickDeskDate(chip, fromPointer) {
  if (!chip) return;
  const date = chip.dataset.deskDate || "";
  const now = Date.now();
  if (!fromPointer && date === deskDatePressedDate && now - deskDatePressedAt < 700) return;
  deskDatePressedDate = fromPointer ? date : "";
  deskDatePressedAt = fromPointer ? now : 0;
  selectDeskDate(date);
}

deskDateList.addEventListener("pointerdown", (event) => {
  pickDeskDate(event.target.closest(".queue-date-item"), true);
});

deskDateList.addEventListener("click", (event) => {
  pickDeskDate(event.target.closest(".queue-date-item"), false);
});

deskDatePrevBtn.addEventListener("click", () => {
  const target = deskNeighbourDate(-1);
  if (target) selectDeskDate(target);
});

deskDateNextBtn.addEventListener("click", () => {
  const target = deskNeighbourDate(1);
  if (target) selectDeskDate(target);
});

deskDateTodayBtn.addEventListener("click", () => {
  if (deskToday) selectDeskDate(deskToday);
});

openSignInBtn.addEventListener("click", openAuthDialog);
topbarRegisterBtn.addEventListener("click", openRegisterDialog);

// The cookie notice (R-53): remembered per browser once dismissed; the
// landing page reads and writes the same key in `landing.js`. Storage can
// be blocked (private mode), in which case the notice simply shows again.
const COOKIE_NOTICE_KEY = "ainewsdesk.cookieNotice";
function dismissCookieNotice() {
  try {
    localStorage.setItem(COOKIE_NOTICE_KEY, "1");
  } catch (_error) {
    // Nothing to do: the notice is harmless.
  }
  cookieNotice.classList.add("hidden");
}
try {
  if (localStorage.getItem(COOKIE_NOTICE_KEY) === "1") cookieNotice.classList.add("hidden");
} catch (_error) {
  // Same: an unreadable storage keeps the notice visible.
}
cookieNoticeBtn.addEventListener("click", dismissCookieNotice);
closeAuthBtn.addEventListener("click", closeAuthDialog);
authDialog.addEventListener("close", () => {
  resetAuthPasswordVisibility();
  // Esc closes the dialog without `closeAuthDialog`; the next opening starts
  // at sign-in all the same.
  if (forgotMode || pendingReset !== null) returnToSignIn();
});
authDialog.addEventListener("click", (event) => {
  if (event.target === authDialog) closeAuthDialog();
});
window.addEventListener("hashchange", () => {
  // The prefix is matched without case; the secret is case-sensitive and is
  // passed on exactly as it arrived, then taken off the address.
  if (RESET_FRAGMENT_PREFIX.test(location.hash || "")) {
    consumeResetFragment(location.hash);
    return;
  }
  const hash = (location.hash || "").toLowerCase();
  if (hash === "#desk" || hash === "#login") {
    openAuthDialog();
    return;
  }
  if (hash === "#register") {
    openRegisterDialog();
    return;
  }
  applyPublicDeepLink();
});

document.getElementById("approveBtn").addEventListener("click", () => submitModeration("approve"));
document.getElementById("publishBtn").addEventListener("click", () => submitPublishNow());
scheduleBtn.addEventListener("click", () => submitSchedule());
unscheduleBtn.addEventListener("click", () => submitUnschedule());
scheduleAtInput.addEventListener("input", () => {
  scheduleInputDirty = true;
});
document.getElementById("unpublishBtn").addEventListener("click", () => submitModeration("unpublish"));
document.getElementById("hideBtn").addEventListener("click", () => submitModeration("hide"));
document.getElementById("restoreBtn").addEventListener("click", () => submitModeration("restore"));
document.getElementById("reopenBtn").addEventListener("click", () => submitModeration("reopen"));
document.getElementById("rejectBtn").addEventListener("click", () => submitModeration("reject"));
document.getElementById("requestBtn").addEventListener("click", () => submitModeration("regenerate"));
document.getElementById("regenerateImageBtn").addEventListener("click", () => submitModeration("regenerate_image"));
regenerateTranslationBtn.addEventListener("click", () => submitModeration("regenerate_translation"));
reviewAgainBtn.addEventListener("click", () => runExtraReviewCycles());
reviewRoundsInput.addEventListener("input", () => {
  setReviewStatus(t("reviewAgain.idle"));
  markFieldInvalid(reviewRoundsInput, false);
});
generateDraftBtn.addEventListener("click", () => generateDraftNow());
saveProvidersBtn.addEventListener("click", () => saveProviderSettings());
openTuningBtn.addEventListener("click", () => openTuningDialog());
presetSelect.addEventListener("change", () => renderPresetChoice());
applyPresetBtn.addEventListener("click", () => applyChosenPreset());
tuningPresetSelect.addEventListener("change", () => selectTuningPreset(tuningPresetSelect.value));
tuningNameInput.addEventListener("input", () => validateTuningDraft());
tuningSaveBtn.addEventListener("click", () => saveTuningPreset(false));
tuningSaveAsBtn.addEventListener("click", () => saveTuningPreset(true));
tuningDeleteBtn.addEventListener("click", () => deleteTuningPreset());
tuningActivateBtn.addEventListener("click", () => activateTuningDraft());
tuningResetBtn.addEventListener("click", () => resetTuningProfile());
tuningRefreshModelsBtn.addEventListener("click", () => refreshTuningModels());
tuningCloseBtn.addEventListener("click", () => tuningDialog.close());
tuningCancelBtn.addEventListener("click", () => tuningDialog.close());
savePublishTimeBtn.addEventListener("click", () => savePublishTime());
resetPublishTimeBtn.addEventListener("click", () => resetPublishTime());
saveQuotaBtn.addEventListener("click", () => saveLanguageQuota());
quotaInput.addEventListener("input", () => markFieldInvalid(quotaInput, false));
resetQuotaBtn.addEventListener("click", () => resetLanguageQuota());
saveBodyLengthBtn.addEventListener("click", () => saveBodyLength());
resetBodyLengthBtn.addEventListener("click", () => resetBodyLength());
[bodyLengthMinInput, bodyLengthMaxInput, generateMinCharsInput, generateMaxCharsInput].forEach((input) => {
  input.addEventListener("input", () => markFieldInvalid(input, false));
});
addTopicBtn.addEventListener("click", () => addTopicRow());
templateTopicsBtn.addEventListener("click", () => fillTopicsFromTemplate());
saveTopicsBtn.addEventListener("click", () => saveTopicPlan());
resetTopicsBtn.addEventListener("click", () => resetTopicPlan());
digestApproveBtn.addEventListener("click", () => submitDigestAction("approve"));
digestPublishBtn.addEventListener("click", () => submitDigestAction("publish"));
digestRejectBtn.addEventListener("click", () => submitDigestAction("reject"));
digestUnpublishBtn.addEventListener("click", () => submitDigestAction("unpublish"));
digestHideBtn.addEventListener("click", () => submitDigestAction("hide"));
digestRestoreBtn.addEventListener("click", () => submitDigestAction("restore"));
digestReopenBtn.addEventListener("click", () => submitDigestAction("reopen"));
digestRegenerateBtn.addEventListener("click", () => submitDigestAction("regenerate"));
digestRegenerateImageBtn.addEventListener("click", () => submitDigestAction("regenerate_image"));
digestRegenerateTranslationBtn.addEventListener("click", () => submitDigestAction("regenerate_translation"));
digestReviewAgainBtn.addEventListener("click", () => runExtraDigestReviewCycles());
digestReviewRoundsInput.addEventListener("input", () => {
  markFieldInvalid(digestReviewRoundsInput, false);
  digestReviewAgainStatus.textContent = t("reviewAgain.idle");
  digestReviewAgainStatus.classList.remove("is-error");
});

document.querySelectorAll(".lang-btn").forEach((button) => {
  button.addEventListener("click", () => setLanguage(button.dataset.lang));
});

draftEditor = createCorrectionEditor({
  fields: {
    bodyRu: editBodyRu,
    bodyEn: editBodyEn,
    textGuidance: editTextGuidance,
    imageGuidance: editImageGuidance,
    imagePrompt: editImagePrompt,
    runReview: editRunReview,
    regenerateImage: editRegenerateImage,
    saveBtn: editSaveBtn,
    revertBtn: editRevertBtn,
    status: editStatus,
    gallery: coverHistory,
    galleryStatus: coverHistoryStatus,
  },
  apiRoot: "/api/moderation",
  jobs: deskJobs,
  jobKind: "edit_apply",
  getMaterial: () => pendingDrafts.find((item) => item.draft_id === selectedDraftId) || null,
  getSelectedId: () => selectedDraftId,
  ownerIdOf: (draft) => (draft ? draft.draft_id : null),
  isBusy: () => actionInFlight,
  setBusy: (busy) => setActionBusy(busy),
  applyHero: applyDraftCover,
  coverAlt: (draft) => localizedTitle(draft, "desk.coverAlt"),
  warningEl: draftImageWarning,
  commentValue: () => commentInput.value.trim() || null,
  clearComment: () => { commentInput.value = ""; },
  roundsValue: () => reviewRoundsInput.value,
  selectFirstMessage: () => t("desk.selectFirst"),
  editRequestPrefix: "web-edit",
  selectRequestPrefix: "web-select-cover",
  async onSaved() {
    await loadDeskDates();
    await loadPendingDrafts();
    await loadPublicWeek(currentWeekKey);
    await loadPipeline();
    if (selectedDraftId) await loadDraftEvents(selectedDraftId);
  },
});
draftEditor.bind();

digestEditor = createCorrectionEditor({
  fields: {
    bodyRu: digestEditBodyRu,
    bodyEn: digestEditBodyEn,
    textGuidance: digestEditTextGuidance,
    imageGuidance: digestEditImageGuidance,
    imagePrompt: digestEditImagePrompt,
    runReview: digestEditRunReview,
    regenerateImage: digestEditRegenerateImage,
    saveBtn: digestEditSaveBtn,
    revertBtn: digestEditRevertBtn,
    status: digestEditStatus,
    gallery: digestCoverHistory,
    galleryStatus: digestCoverHistoryStatus,
  },
  apiRoot: "/api/moderation/digests",
  jobs: digestJobs,
  jobKind: "digest_edit_apply",
  hintKey: "digest.editHint",
  coverHistoryKey: "digest.coverHistory",
  coverHistoryEmptyKey: "digest.coverHistoryEmpty",
  getMaterial: () => selectedDigest(),
  getSelectedId: () => selectedDigestKey,
  // Two owners' digests of one week are two materials to the form and the
  // cover state; the gallery is still asked by the week.
  ownerIdOf: (digest) => (digest ? digestEntityKey(digest) : null),
  addressOf: (digest) => (digest ? digest.week_key : null),
  historyNeedsOneOwner: true,
  isBusy: () => digestActionInFlight,
  setBusy: (busy) => setDigestBusy(busy),
  applyHero: applyDigestCover,
  coverAlt: (digest) => localizedTitle(digest, "digest.coverAlt"),
  warningEl: digestImageWarning,
  commentValue: () => (digestComment.value || "").trim() || null,
  clearComment: () => { digestComment.value = ""; },
  roundsValue: () => digestReviewRoundsInput.value,
  selectFirstMessage: () => t("digest.selectWeek"),
  editRequestPrefix: "web-digest-edit",
  selectRequestPrefix: "web-digest-select-cover",
  async onSaved() {
    await loadDigests();
    await loadPublicWeek(currentWeekKey);
    if (selectedDigestId) await loadDigestEvents(selectedDigestId);
  },
});
digestEditor.bind();

updateActionButtons(null);
updateDigestButtons(null);
renderProviderSettings(null);

bindCoverFallback(document.getElementById("draftCover"));
bindCoverFallback(document.getElementById("digestCover"));

previousWeekBtn.addEventListener("click", () => {
  if (!previousWeekKey) return;
  clearPublicationHash();
  loadPublicWeek(previousWeekKey);
});
nextWeekBtn.addEventListener("click", () => {
  if (!nextWeekKey) return;
  clearPublicationHash();
  loadPublicWeek(nextWeekKey);
});

async function bootstrap() {
  // Paint the chosen language before the first request so the page never
  // flashes the Russian defaults baked into the markup.
  setLanguage(currentLanguage, { persist: false });
  refreshAuthUi();
  // Before the session check, so the controls are live by the time
  // `checkAuth` reveals the desk to a moderator who is already signed in.
  bindSurfaceControls();
  bindBudgetControls();
  bindSourceFeedsControls();
  bindDiscoveryControls();
  const automationToggle = document.getElementById("publishTimeAutomation");
  if (automationToggle) {
    automationToggle.addEventListener("change", () => {
      void savePublishAutomation(automationToggle.checked);
    });
  }
  setupExpansions();
  setupTopBarShadow();
  setupMenu("deskMoreBtn", "deskMoreMenu");
  setupMenu("digestMoreBtn", "digestMoreMenu");
  setupTooltips();
  watchExpansionStates();
  // Independent of the session: whether the showcase links to the offer.
  trackBusinessLinks();
  trackTopbarActions();
  void loadLandingState();
  // The Yandex handshake returns here carrying its outcome in the fragment,
  // and the cookie it set is already in place -- so this runs before the
  // session check, and the fragment is cleared before the deep-link test
  // below reads `location.hash`.
  await checkAuth();
  consumeAuthFragment();
  consumeInviteParam();
  // After the session check (it says whether recovery is on) and before the
  // deep-link test below, which would look for a publication `reset=...`.
  consumeResetFragment();
  const hash = (location.hash || "").toLowerCase();
  if (hash === "#desk" || hash === "#login") openAuthDialog();
  // «Регистрация» of the offer page leads here.
  if (hash === "#register") openRegisterDialog();
  await loadPublicWeek(requestedWeekKey(), { applyDeepLink: true });
  await loadOwnerAccounts();
  await applyOwnerScope({ reload: false });
  await reloadOwnedViews();
  await loadSecurity();
}

// Everything that answers "whose material": reloaded on sign-in and again
// whenever the administrator changes the owner they are looking at. The public
// feed and «Доступ» are not here -- one belongs to the reader, the other to the
// person signed in.
async function reloadOwnedViews() {
  // A channel's showcase is one owner's: left open, its Save or «Новая ссылка»
  // would go out with the next owner's `?owner=` (channel-showcase-v1).
  closeChannelShowcaseDialog();
  // So are the window of a brief and the administrator's review (step DS-1.8),
  // and the window of a topic's catalogue: its actions would go out with the
  // next owner's `?owner=` (step DS-2.10).
  closeBriefDialog(true);
  closeBriefReview();
  closeCatalogDialog();
  // An owner list that failed to load is asked for again, before the views:
  // the selector would otherwise hold a placeholder for the rest of the
  // session. Once it is in, the remembered owner is judged against it (and
  // falls back to the administrator's own desk if it has left).
  if (isAdmin && !ownerAccountsLoaded) {
    await loadOwnerAccounts();
    if (ownerAccountsLoaded) {
      renderOwnerSelect();
      applyOwnerScopeToForms();
    }
  }
  // The channel list is the owner's too; it used to keep the previous desk's.
  // First, before the material: it carries SURFACES_ENABLED, and the channel
  // panels the desk and the digests open are then drawn knowing the switch.
  await loadSurfaceAccounts();
  await loadDeskDates();
  await loadPendingDrafts();
  await loadDigests();
  // Level P's queue of doubtful matches of a name, every owner's: the administrator's (step DS-4.4b).
  if (typeof loadMentionsQueue === "function") await loadMentionsQueue();
  await loadProviderSettings();
  await loadGenerationProfile();
  await loadTopicPlan();
  await loadPublishTime();
  await loadLanguageQuota();
  await loadSourceFeeds();
  await loadBodyLength();
  await loadPipeline();
  await loadUsage();
  await loadBudget();
  // After the plan: the cabinet of v2 lists the rubrics of that plan.
  await loadDiscovery();
}

bootstrap();
