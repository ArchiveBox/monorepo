(() => {
  const nav = document.querySelector('.abx-header .abx-nav');
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'abx-nav-toggle';
  toggle.setAttribute('aria-label', nav.getAttribute('aria-label'));
  toggle.setAttribute('aria-expanded', 'false');
  nav.id = 'abx-nav';
  toggle.setAttribute('aria-controls', nav.id);
  nav.before(toggle);

  const expanded = () => toggle.getAttribute('aria-expanded') === 'true';
  const close = () => {
    toggle.setAttribute('aria-expanded', 'false');
    for (const menu of nav.querySelectorAll('details[open]')) menu.open = false;
  };
  toggle.addEventListener('click', () => {
    if (expanded()) close();
    else toggle.setAttribute('aria-expanded', 'true');
  });
  // Switching to the desktop links should not leave an invisible toggle handling Escape.
  matchMedia('(max-width: 1100px)').addEventListener('change', () => {
    if (expanded()) close();
  });
  document.addEventListener('click', event => {
    if (expanded() && event.target !== toggle && (!nav.contains(event.target) || event.target.closest('a'))) close();
  });
  // Let the existing Apps and language menus handle the first Escape.
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && expanded() && !nav.querySelector('details[open]')) {
      close();
      toggle.focus();
    }
  }, true);
})();
