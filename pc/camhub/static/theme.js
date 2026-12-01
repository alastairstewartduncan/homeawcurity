// Loaded first, before the page draws, so it never flashes the wrong colours.
// The look follows the phone or PC (light by day, dark at night if it's set up that way)
// unless Settings > Updates and look picks Dark or Light for this device.
(function () {
  var KEY = 'asd-theme';
  var media = window.matchMedia ? matchMedia('(prefers-color-scheme: light)') : null;
  function get() {
    var t = null;
    try { t = localStorage.getItem(KEY); } catch (e) { /* private window */ }
    return t === 'dark' || t === 'light' || t === 'auto' ? t : 'auto';
  }
  function isLight(t) { return t === 'light' || (t === 'auto' && !!(media && media.matches)); }
  function apply(t) {
    var root = document.documentElement;
    var light = isLight(t);
    root.setAttribute('data-theme', t);
    // The colours actually showing, for CSS and scripts that need to know (charts, canvases).
    root.setAttribute('data-look', light ? 'light' : 'dark');
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', light ? '#F3F6FB' : '#0B1020');
    // The Android app colours the status and gesture bars to match.
    try { if (window.HomeCamera && window.HomeCamera.setBars) window.HomeCamera.setBars(light); } catch (e) { /* older app */ }
    try { window.dispatchEvent(new CustomEvent('asd-theme', {detail: {theme: t, light: light}})); } catch (e) { /* old browser */ }
  }
  window.asdTheme = {
    get: get,
    isLight: function () { return isLight(get()); },
    set: function (t) { try { localStorage.setItem(KEY, t); } catch (e) { /* private window */ } apply(t); }
  };
  apply(get());
  // Follow the device when it switches between light and dark (for example at sunset).
  if (media) {
    var onChange = function () { if (get() === 'auto') apply('auto'); };
    if (media.addEventListener) media.addEventListener('change', onChange);
    else if (media.addListener) media.addListener(onChange);
  }
  // Inside the Android app, which keeps the page clear of the phone's status and gesture bars.
  if (window.HomeCamera) document.documentElement.classList.add('in-app');
})();
