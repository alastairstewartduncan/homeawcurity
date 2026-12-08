// Dates and numbers in UK style everywhere (6 Dec, 06/12/2026, 13:05), whatever language the phone
// or browser is set to. Code that asks for "the device's format" (no locale, or []) gets en-GB.
(function () {
  const UK = 'en-GB';
  const pick = (l) => (l === undefined || l === null || (Array.isArray(l) && !l.length)) ? UK : l;
  const wrap = (proto, name) => {
    const orig = proto[name];
    if (!orig || orig.__uk) return;
    const f = function (locales, options) { return orig.call(this, pick(locales), options); };
    f.__uk = true;
    proto[name] = f;
  };
  ['toLocaleString', 'toLocaleDateString', 'toLocaleTimeString'].forEach(n => wrap(Date.prototype, n));
  wrap(Number.prototype, 'toLocaleString');
  if (window.Intl && Intl.DateTimeFormat) {
    const DTF = Intl.DateTimeFormat;
    const UKDTF = function (locales, options) { return new DTF(pick(locales), options); };
    UKDTF.prototype = DTF.prototype;
    UKDTF.supportedLocalesOf = DTF.supportedLocalesOf;
    Intl.DateTimeFormat = UKDTF;
  }
})();
