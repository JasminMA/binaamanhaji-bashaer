/* Click-to-see-example for tables whose cells (or rows) are <g class="xc" data-ex="ex-..."> and which are
   followed by a <div class="xpanel"> holding the examples (see sharh-alajrumiyya lectures).

   Progressive enhancement: the examples are plain HTML inside the .xpanel and are all visible without this
   file. With it, the panel shows only the example of the clicked cell/row.
   Only DOM toggling is used (classList / setAttribute); nothing is built from strings, stored, or sent
   anywhere. The target id is checked against a strict pattern and looked up among the panel's own children. */
(function () {
  'use strict';

  var ID = /^ex-[a-z0-9]{1,3}-[0-9]{1,2}(-[0-9]{1,2})?$/;

  function setUp(panel) {
    var holder = panel.previousElementSibling;
    if (!holder) { return; }
    var cells = Array.prototype.slice.call(holder.querySelectorAll('.xc[data-ex]'));
    if (cells.length === 0) { return; }
    var examples = Array.prototype.slice.call(panel.children).filter(function (el) {
      return el.classList.contains('ex');
    });
    var current = null;

    panel.classList.add('js-ex');

    function show(cell) {
      var id = cell.getAttribute('data-ex');
      if (!ID.test(id)) { return; }
      var target = examples.filter(function (el) { return el.id === id; })[0];
      if (!target) { return; }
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
  }

  Array.prototype.slice.call(document.querySelectorAll('.xpanel')).forEach(setUp);
})();
