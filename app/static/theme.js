// The theme the reader chose, applied before the page paints.
//
// Loaded synchronously in the head of every page, because a theme applied after
// the body renders is a flash of the other one. The default is the editorial
// theme the pages ship with; only an explicit choice changes it, and the choice
// lives in localStorage so it follows the reader across pages.
(function () {
  var STORAGE_KEY = "skelf-theme";
  var DEFAULT_THEME = "editorial";
  var THEMES = ["editorial", "daylight"];
  var chosen = null;
  try {
    chosen = window.localStorage.getItem(STORAGE_KEY);
  } catch (error) {
    chosen = null;
  }
  var theme = THEMES.indexOf(chosen) >= 0 ? chosen : DEFAULT_THEME;
  document.documentElement.setAttribute("data-theme", theme);
  window.skelfTheme = {
    key: STORAGE_KEY,
    themes: THEMES,
    current: function () {
      return document.documentElement.getAttribute("data-theme") || DEFAULT_THEME;
    },
    set: function (next) {
      if (THEMES.indexOf(next) < 0) return;
      document.documentElement.setAttribute("data-theme", next);
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch (error) {
        /* a browser with storage switched off keeps the choice for this page only */
      }
    },
  };
})();
