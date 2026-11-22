/* Click-to-see-example for tables whose cells are <g class="xc" data-ex="ex-R-C"> (see lecture2 of sharh-alajrumiyya).

   Progressive enhancement: the examples are plain HTML inside <div class="xpanel" id="ex-panel">
   and are all visible without this file. With it, the panel shows only the example of the clicked cell.
   Only DOM toggling is used (classList / setAttribute); nothing is built from strings, stored, or
   sent anywhere. The target id is checked against a strict pattern before lookup. */
(function () {
  'use strict';

  var panel = document.getElementById('ex-panel');
  if (!panel) { return; }
  var cells = Array.prototype.slice.call(document.querySelectorAll('.xc[data-ex]'));
  if (cells.length === 0) { return; }

  panel.classList.add('js-ex');
  var current = null;

  function show(cell) {
    var id = cell.getAttribute('data-ex');
    if (!/^ex-[0-9]{1,2}-[0-9]$/.test(id)) { return; }
    var target = document.getElementById(id);
    if (!target || target.parentNode !== panel) { return; }
    if (current) { current.classList.remove('on'); }
    cells.forEach(function (c) {
      c.classList.remove('sel');
      c.setAttribute('aria-pressed', 'false');
    });
    target.classList.add('on');
    cell.classList.add('sel');
    cell.setAttribute('aria-pressed', 'true');
    current = target;
    panel.classList.add('has-ex');
  }

  cells.forEach(function (cell) {
    cell.addEventListener('click', function () { show(cell); });
    cell.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        show(cell);
      }
    });
  });
})();
