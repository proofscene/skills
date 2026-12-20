(() => {
  const live = document.createElement('p');
  live.className = 'sr';
  live.setAttribute('aria-live', 'polite');
  document.body.appendChild(live);

  const fallback = (text) => {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  };

  const write = async (text) => {
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(text); return true; } catch (e) { return fallback(text); }
    }
    return fallback(text);
  };

  const button = (host, read, name, select) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'copy';
    b.textContent = 'Copy';
    b.setAttribute('aria-label', 'Copy ' + name);
    b.addEventListener('click', async () => {
      const ok = await write(read());
      if (!ok && select) {
        const range = document.createRange();
        range.selectNodeContents(select);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
      }
      b.textContent = ok ? 'Copied' : 'Selected';
      live.textContent = ok ? 'Copied to the clipboard' : 'Text selected';
      clearTimeout(b.timer);
      b.timer = setTimeout(() => { b.textContent = 'Copy'; }, 1800);
    });
    host.appendChild(b);
  };

  document.querySelectorAll('.code').forEach((block) => {
    const pre = block.querySelector('pre');
    const bar = block.querySelector('.code__bar');
    if (!pre || !bar) return;
    pre.setAttribute('tabindex', '0');
    button(bar, () => pre.innerText.replace(/\n+$/, ''), 'code: ' + bar.textContent.trim(), pre);
  });

  document.querySelectorAll('[data-copy]').forEach((item) => {
    button(item, () => item.getAttribute('data-copy'), 'prompt', item.querySelector('span'));
  });

  const menu = document.querySelector('details.menu');
  if (menu) {
    document.addEventListener('pointerdown', (event) => {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && menu.open) {
        menu.open = false;
        menu.querySelector('summary').focus();
      }
    });
  }

  if (location.protocol === 'file:') {
    document.querySelectorAll('a[href]').forEach((a) => {
      const href = a.getAttribute('href');
      if (/^[a-z][a-z0-9+.-]*:|^#|^\//i.test(href)) return;
      const [path, hash] = href.split('#');
      if (path === '' && hash !== undefined) return;
      if (path === '' || path.endsWith('/') || path === '.' || path === '..') {
        a.setAttribute('href', path.replace(/\/?$/, '/') + 'index.html' + (hash !== undefined ? '#' + hash : ''));
      }
    });
  }
})();
