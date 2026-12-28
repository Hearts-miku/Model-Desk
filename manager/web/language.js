'use strict';

let english = null;
let formats = [];
function tr(source) {
  return english && Object.hasOwn(english, source) ? english[source] : source;
}

// Composite status labels can include live values such as GPU memory.
function uiMessage(source) {
  if (!source || !english || Object.hasOwn(english, source)) return tr(source);
  for (const [prefix, suffix, translation] of formats) {
    if (source.startsWith(prefix) && source.endsWith(suffix) && source.length > prefix.length + suffix.length) {
      const value = source.slice(prefix.length, source.length - suffix.length);
      return translation.replace('{0}', () => value);
    }
  }
  return source.split(' · ').map(tr).join(' · ');
}

async function initializeLanguage() {
  const select = $('#language');
  const preference = 'modelDesk.language';
  const labels = [];
  // Bind the static shell once, before live data or user input is inserted.
  const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!/[一-鿿]/.test(node.data) || node.parentElement.closest('select')) continue;
    const original = node.data;
    labels.push(() => { node.data = tr(original); });
  }
  for (const element of document.querySelectorAll('[aria-label]')) {
    const original = element.getAttribute('aria-label');
    labels.push(() => element.setAttribute('aria-label', tr(original)));
  }
  async function apply(language) {
    select.disabled = true;
    try {
      english = language === 'en' ? await api('/en.json') : null;
      formats = Object.entries(english || {}).filter(([key]) => key.includes('{0}'))
        .map(([key, value]) => [...key.split('{0}'), value]);
      document.documentElement.lang = language;
      select.value = language;
      labels.forEach(update => update());
    } finally {
      select.disabled = false;
    }
  }
  try {
    if (localStorage.getItem(preference) === 'en') await apply('en');
  } catch { select.value = 'zh-CN'; }

  select.onchange = async () => {
    try {
      await apply(select.value);
    } catch (error) {
      select.value = document.documentElement.lang;
      toast(error.message);
      return;
    }
    try { localStorage.setItem(preference, select.value); } catch {}
    const form = $('#settings-form');
    const draft = form && Array.from(form.elements, el => [el.name, el.value, el.checked]);
    renderedJobsKey = null;
    $('#toast').hidden = true;
    render();
    if (draft) {
      for (const [name, value, checked] of draft) {
        const input = $('#settings-form').elements.namedItem(name);
        if (input) { input.value = value; input.checked = checked; }
      }
    }
    await refresh();
  };
}
